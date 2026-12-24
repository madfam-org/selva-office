import { createHash } from "node:crypto";
import { once } from "node:events";
import { createServer, type Server as HttpServer } from "node:http";
import type { AddressInfo } from "node:net";
import { getMessageBytes, matchMaker, Protocol, type Server } from "@colyseus/core";
import type { api } from "@selva/shared-types";
import { exportJWK, generateKeyPair, SignJWT } from "jose";
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import type { OfficeStateSchema } from "../schema/OfficeState";

/**
 * Who gets into which office, against the real server over real sockets. Only
 * Redis, and the two services behind HTTP (Janua's keys, nexus-api), are stand-ins.
 */

const redis = vi.hoisted(() => ({
  tickets: new Map<string, string>(),
  listeners: new Set<(message: string) => void>(),
  down: false,
}));

vi.mock("../redis-client", () => ({
  getRedisClient: async () => {
    if (redis.down) throw new Error("no redis");
    return {
      getDel: async (key: string) => {
        const value = redis.tickets.get(key) ?? null;
        redis.tickets.delete(key);
        return value;
      },
    };
  },
  getRedisSubscriber: async () => ({
    subscribe: async (_: string, listener: (message: string) => void) =>
      void redis.listeners.add(listener),
    unsubscribe: async (_: string, listener: (message: string) => void) =>
      void redis.listeners.delete(listener),
  }),
}));

interface Seat {
  roomId: string;
  processId: string;
  sessionId: string;
}

const NOW = "2026-01-01T00:00:00Z";
const department = (id: string, slug: string, name: string, x = 0, y = 0) => ({
  id, slug, name, description: "", max_agents: 6, position_x: x, position_y: y,
  created_at: NOW, updated_at: NOW,
});
/** What `GET /api/v1/departments/` answers, typed by the API's own schema. */
const departmentPage: api.components["schemas"]["DepartmentListResponse"] = {
  items: [
    department("d1", "engineering", "Engineering"),
    department("d2", "executive", "Executive", 250, 100),
    department("d3", "gone", "Closed since the list was read"),
  ],
  total: 3,
  limit: 50,
  offset: 0,
};

let services: HttpServer;
let rooms: Server;
let base: string;
let sign: (claims: Record<string, unknown>) => Promise<string>;
const signGuest = (claims: Record<string, unknown>) =>
  sign({ roles: ["guest"], type: "guest_access", ...claims });
const agentReads: string[] = [];
/** The organization each saved chat message was filed under. */
const chatSaves: string[] = [];
const sockets: WebSocket[] = [];

beforeAll(async () => {
  const { publicKey, privateKey } = await generateKeyPair("RS256");
  const jwk = { ...(await exportJWK(publicKey)), kid: "k1", alg: "RS256" };

  services = createServer((req, res) => {
    res.setHeader("Content-Type", "application/json");
    if (req.url === "/.well-known/jwks.json") {
      res.end(JSON.stringify({ keys: [jwk] }));
      return;
    }
    const org = String(req.headers["x-selva-tenant-org"]);
    // Only the worker token names the organization it acts for.
    if (req.headers.authorization !== "Bearer service") {
      res.writeHead(401).end("{}");
      return;
    }
    if (req.url === "/api/v1/departments/") {
      agentReads.push(org);
      res.end(JSON.stringify(departmentPage));
      return;
    }
    if (req.url === "/api/v1/chat/messages") {
      chatSaves.push(org);
      res.end("{}");
      return;
    }
    if (req.url === "/api/v1/departments/d1") {
      res.end(JSON.stringify({ agents: [{ id: `agent-${org}`, name: org, role: "coder" }] }));
      return;
    }
    if (req.url === "/api/v1/departments/d2") {
      const chief = { id: `chief-${org}`, name: "Chief", role: "planner", status: "working" };
      const work = { level: 9, current_task_id: "t1", effective_skills: ["research", "coding"] };
      res.end(JSON.stringify({ agents: [{ ...chief, ...work }] }));
      return;
    }
    res.writeHead(404).end("{}");
  }).listen(0, "127.0.0.1");
  await once(services, "listening");
  const servicesUrl = `http://127.0.0.1:${(services.address() as AddressInfo).port}`;

  sign = (claims) =>
    new SignJWT(claims)
      .setProtectedHeader({ alg: "RS256", kid: "k1" })
      .setIssuer(servicesUrl)
      .setExpirationTime("5m")
      .sign(privateKey);

  vi.stubEnv("DEV_AUTH_BYPASS", "false");
  vi.stubEnv("JANUA_ISSUER_URL", servicesUrl);
  vi.stubEnv("NEXUS_API_URL", servicesUrl);
  vi.stubEnv("WORKER_API_TOKEN", "service");
  // The platform's own organization must not leak into anyone else's office.
  vi.stubEnv("PLATFORM_ORG_ID", "platform");

  const { createRoomServer } = await import("../app");
  rooms = createRoomServer(servicesUrl);
  await rooms.listen(0, "127.0.0.1");
  const http = (rooms.transport as unknown as { server: HttpServer }).server;
  base = `127.0.0.1:${(http.address() as AddressInfo).port}`;
});

afterAll(async () => {
  await rooms.gracefullyShutdown(false);
  await new Promise((resolve) => services.close(resolve));
  vi.unstubAllEnvs();
});

beforeEach(async () => {
  for (const socket of sockets.splice(0)) socket.close(4000);
  await vi.waitFor(async () => expect(await matchMaker.query({})).toHaveLength(0));
  agentReads.length = 0;
  chatSaves.length = 0;
  redis.down = false;
  vi.stubEnv("CHAT_HISTORY_ENABLED", "true");
});

let issued = 0;
function ticket(org: string | null, sub = "u1", roles = ["member"], name = "Ada"): string {
  const value = `ticket-${++issued}`;
  const key = `selva:realtime-ticket:office:${createHash("sha256").update(value).digest("hex")}`;
  redis.tickets.set(key, JSON.stringify({ sub, org_id: org, roles, name }));
  return value;
}

function demoToken(): string {
  const claims = { sub: "demo-1", org_id: "demo-public", roles: ["demo"] };
  return `e30.${Buffer.from(JSON.stringify(claims)).toString("base64")}.`;
}

function stateOf(seat: Seat): OfficeStateSchema {
  return matchMaker.getLocalRoomById(seat.roomId).state as OfficeStateSchema;
}

async function ask(path: string, options: object): Promise<Response> {
  return fetch(`http://${base}/matchmake/${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(options),
  });
}

/** Take the seat; resolves true once inside, false when the room turns it away. */
async function sit(seat: Seat): Promise<boolean> {
  const socket = new WebSocket(
    `ws://${base}/${seat.processId}/${seat.roomId}?sessionId=${seat.sessionId}`,
  );
  sockets.push(socket);
  let closed = false;
  socket.addEventListener("close", () => (closed = true));
  const state = stateOf(seat);
  return vi.waitFor(() => {
    if (state.players.has(seat.sessionId)) return true;
    if (closed) return false;
    throw new Error("still joining");
  });
}

async function join(options: object): Promise<Seat> {
  const response = await ask("joinOrCreate/office", options);
  const seat = (await response.json()) as Seat;
  expect(seat.roomId, JSON.stringify(seat)).toBeTruthy();
  expect(await sit(seat)).toBe(true);
  return seat;
}

function player(seat: Seat) {
  return stateOf(seat).players.get(seat.sessionId)!;
}

describe("which office a person enters", () => {
  it("puts one organization together and keeps others out", async () => {
    const ada = await join({ ticket: ticket("org-a", "u1") });
    const ben = await join({ ticket: ticket("org-a", "u2", ["member"], "Ben") });
    const eve = await join({ ticket: ticket("org-b", "u3") });
    expect(ben.roomId).toBe(ada.roomId);
    expect(eve.roomId).not.toBe(ada.roomId);
  });

  it("ignores the office and the name a client asks for", async () => {
    const ada = await join({ ticket: ticket("org-a", "u1") });
    const eve = await join({ ticket: ticket("org-b", "u3", ["member"], "Eve"), orgId: "org-a", name: "Ada" });
    expect(eve.roomId).not.toBe(ada.roomId);
    expect(player(eve).name).toBe("Eve");
  });

  it("turns away someone who asks for another organization's room by its id", async () => {
    const ada = await join({ ticket: ticket("org-a", "u1") });
    const response = await ask(`joinById/${ada.roomId}`, { ticket: ticket("org-b", "u3") });
    const seat = (await response.json()) as Seat;
    expect(await sit(seat)).toBe(false);
    expect(stateOf(ada).players.size).toBe(1);
    // Nor do they leave a trace: only Ada's own arrival is in the chat.
    expect(stateOf(ada).chatMessages.map((m) => m.content)).toEqual(["Ada joined"]);

    const colleague = await ask(`joinById/${ada.roomId}`, { ticket: ticket("org-a", "u2") });
    expect(await sit((await colleague.json()) as Seat)).toBe(true);
  });

  it("gives people without an organization an office each", async () => {
    const one = await join({ ticket: ticket(null, "u1") });
    const two = await join({ ticket: ticket(null, "u2") });
    expect(two.roomId).not.toBe(one.roomId);
    expect(agentReads).toEqual([]);

    // Their chat stays in the room; an organization's is saved under its own name.
    await join({ ticket: ticket("org-a", "u3") });
    await vi.waitFor(() => expect(chatSaves).toEqual(["org-a"]));
  });

  it("brings a guest to their host, still as a guest", async () => {
    const host = await join({ ticket: ticket("org-a", "u1") });
    const guest = await join({ token: await signGuest({ sub: "g1", org_id: "org-a", name: "Gus" }) });
    expect(guest.roomId).toBe(host.roomId);
    expect(player(guest)).toMatchObject({ name: "Gus", isGuest: true });
    expect(player(host)).toMatchObject({ name: "Ada", isGuest: false });
  });

  it("keeps the demo to itself, without real agents", async () => {
    const host = await join({ ticket: ticket("org-a", "u1") });
    agentReads.length = 0;
    const visitor = await join({ token: demoToken(), name: "Visitor", orgId: "org-a" });
    expect(visitor.roomId).not.toBe(host.roomId);
    expect(agentReads).toEqual([]);
  });
});

describe("chat of an office", () => {
  it.each([undefined, "false", "yes"])("stays in the room when saving it is %s", async (value) => {
    vi.stubEnv("CHAT_HISTORY_ENABLED", value);
    const ada = await join({ ticket: ticket("org-a", "u1") });
    // The room reads its agents, so it can reach the API: chat is held back by choice.
    await vi.waitFor(() => expect(agentReads).toEqual(["org-a"]));
    sockets.at(-1)!.send(getMessageBytes.raw(Protocol.ROOM_DATA, "chat", { content: "Hola" }));
    await vi.waitFor(() => {
      expect(stateOf(ada).chatMessages.map((m) => m.content)).toEqual(["Ada joined", "Hola"]);
    });
    await new Promise((resolve) => setTimeout(resolve, 100));
    expect(chatSaves).toEqual([]);
  });
});

describe("the ticket", () => {
  it("opens the office once", async () => {
    const value = ticket("org-a");
    await join({ ticket: value });
    const again = await ask("joinOrCreate/office", { ticket: value });
    expect(((await again.json()) as Partial<Seat>).roomId).toBeUndefined();
  });

  it.each([
    ["unknown", { ticket: "made-up" }],
    ["not a string", { ticket: { $ne: null } }],
    ["missing, with no token either", {}],
  ])("refuses a join when it is %s", async (_, options) => {
    const response = await ask("joinOrCreate/office", options);
    expect(((await response.json()) as Partial<Seat>).roomId).toBeUndefined();
    expect(await matchMaker.query({})).toHaveLength(0);
  });

  it("refuses a join when Redis cannot answer", async () => {
    const value = ticket("org-a");
    redis.down = true;
    const response = await ask("joinOrCreate/office", { ticket: value });
    expect(((await response.json()) as Partial<Seat>).roomId).toBeUndefined();
  });

  it("survives a second look for a room within one join", async () => {
    const { OfficeRoom } = await import("../rooms/OfficeRoom");
    const options = { ticket: ticket("org-a", "u1") };
    const first = await OfficeRoom.onAuth("", options);
    expect(await OfficeRoom.onAuth("", options)).toBe(first);
  });
});

describe("the token", () => {
  const person = { sub: "u1", org_id: "org-a", type: "access", roles: ["member"], name: "Ada" };

  it.each([
    ["a guest's", { sub: "g1", org_id: "org-a", type: "guest_access", roles: ["guest"] }, true],
    ["a signed-in person's", person, false],
    ["a person's who also has the guest role", { ...person, roles: ["guest", "member"] }, false],
    ["an access token with only the guest role", { ...person, roles: ["guest"] }, false],
    ["a guest's with one more role", { ...person, type: "guest_access", roles: ["guest", "admin"] }, false],
    ["one without roles", { ...person, type: "guest_access", roles: undefined }, false],
    [
      "a service's",
      {
        sub: "service-account:reports",
        client_id: "reports",
        org_id: "org-a",
        type: "access",
        token_use: "client_credentials",
        actor_type: "service_account",
        roles: ["service_account", "reports:read"],
        aud: "reports-api",
      },
      false,
    ],
  ])("opens the office for a guest and nobody else: %s", async (_, claims, admitted) => {
    const token = await sign(claims);
    if (admitted) {
      expect(player(await join({ token })).isGuest).toBe(true);
      return;
    }
    const response = await ask("joinOrCreate/office", { token });
    expect(((await response.json()) as Partial<Seat>).roomId).toBeUndefined();
    expect(await matchMaker.query({})).toHaveLength(0);
  });
});

describe("agents of an office", () => {
  const agent = (seat: Seat) => stateOf(seat).departments.get("dept-engineering")!.agents.at(0);

  it("come from its own organization and keep updating when another office closes", async () => {
    const ada = await join({ ticket: ticket("org-a", "u1") });
    const eve = await join({ ticket: ticket("org-b", "u3") });
    await vi.waitFor(() => {
      expect(agent(ada)?.id).toBe("agent-org-a");
      expect(agent(eve)?.id).toBe("agent-org-b");
      expect(redis.listeners.size).toBe(2);
    });
    expect(agentReads.sort()).toEqual(["org-a", "org-b"]);

    sockets[1].close(4000);
    await vi.waitFor(() => expect(redis.listeners.size).toBe(1));
    for (const listener of redis.listeners) {
      listener(JSON.stringify({ agent_id: "agent-org-a", status: "working" }));
    }
    expect(agent(ada)!.status).toBe("working");
  });

  it("include those of a department the organization made itself", async () => {
    const ada = await join({ ticket: ticket("org-a", "u1") });
    const own = () => stateOf(ada).departments.get("dept-executive");
    await vi.waitFor(() => expect(own()?.agents.length).toBe(1));
    expect(own()).toMatchObject({ slug: "executive", name: "Executive", maxAgents: 6, x: 250, y: 100 });
    const chief = own()!.agents.at(0)!;
    expect(chief).toMatchObject({
      id: "chief-org-a", name: "Chief", role: "planner", status: "working", level: 9,
      currentTaskId: "t1", currentTaskDescription: "", departmentId: "dept-executive", x: 298, y: 148,
    });
    expect([...chief.skills]).toEqual(["research", "coding"]);
    // One department that cannot be read leaves the others in place.
    await vi.waitFor(() => expect(stateOf(ada).departments.get("dept-gone")?.agents.length).toBe(0));
    expect(agent(ada)?.id).toBe("agent-org-a");
  });
});

describe("what the server cannot read", () => {
  it("refuses a join that is not an object", async () => {
    const response = await ask("joinOrCreate/office", 5 as unknown as object);
    expect(((await response.json()) as Partial<Seat>).roomId).toBeUndefined();
  });

  it("costs nobody their office", async () => {
    const ada = await join({ ticket: ticket("org-a", "u1") });
    const visitor = await join({ token: demoToken(), name: { toString: null } });
    expect(player(visitor).name).toBe("Visitor");
    const keys = [
      "x", "y", "content", "type", "config", "status", "title", "requestId", "agentId", "action",
      "feedback", "targetSessionId", "signal", "boardId", "whiteboardId", "color", "width", "toX",
    ];
    const payloads = [null, 5, "text", [], {}, Object.fromEntries(keys.map((key) => [key, {}]))];
    const types = [
      "move", "interact", "approve", "deny", "chat", "emote", "avatar", "webrtc_signal", "status",
      "music_status", "meeting_title", "lock_bubble", "unlock_bubble", "megaphone_start",
      "megaphone_stop", "spotlight_start", "spotlight_stop", "companion", "teleport",
      "draw_stroke", "clear_whiteboard", "no_such_message",
    ];
    // A visitor each, or the limit on messages per second would hide most of them.
    for (const type of types) {
      await join({ token: demoToken() });
      for (const payload of payloads) {
        sockets.at(-1)!.send(getMessageBytes.raw(Protocol.ROOM_DATA, type, payload));
      }
    }
    // Long enough for the room to send its state on, unreadable values included.
    await new Promise((resolve) => setTimeout(resolve, 300));

    const ben = await join({ ticket: ticket("org-a", "u2", ["member"], "Ben") });
    expect(ben.roomId).toBe(ada.roomId);
    await join({ token: demoToken(), name: "Next visitor" });
  });
});
