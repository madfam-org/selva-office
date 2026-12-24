import { createHash } from "node:crypto";
import { once } from "node:events";
import { createServer, type Server as HttpServer } from "node:http";
import type { AddressInfo } from "node:net";
import { matchMaker, type Server } from "@colyseus/core";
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

let services: HttpServer;
let rooms: Server;
let base: string;
let signGuest: (claims: Record<string, unknown>) => Promise<string>;
const agentReads: string[] = [];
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
    if (req.url === "/api/v1/departments/") {
      agentReads.push(org);
      res.end(JSON.stringify([{ id: "d1", slug: "engineering" }]));
      return;
    }
    res.end(JSON.stringify({ agents: [{ id: `agent-${org}`, name: org, role: "coder" }] }));
  }).listen(0, "127.0.0.1");
  await once(services, "listening");
  const servicesUrl = `http://127.0.0.1:${(services.address() as AddressInfo).port}`;

  signGuest = (claims) =>
    new SignJWT({ roles: ["guest"], type: "guest_access", ...claims })
      .setProtectedHeader({ alg: "RS256", kid: "k1" })
      .setIssuer(servicesUrl)
      .setExpirationTime("5m")
      .sign(privateKey);

  vi.stubEnv("DEV_AUTH_BYPASS", "false");
  vi.stubEnv("JANUA_ISSUER_URL", servicesUrl);
  vi.stubEnv("COLYSEUS_SERVICE_TOKEN", "service");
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
  redis.down = false;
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

    const colleague = await ask(`joinById/${ada.roomId}`, { ticket: ticket("org-a", "u2") });
    expect(await sit((await colleague.json()) as Seat)).toBe(true);
  });

  it("gives people without an organization an office each", async () => {
    const one = await join({ ticket: ticket(null, "u1") });
    const two = await join({ ticket: ticket(null, "u2") });
    expect(two.roomId).not.toBe(one.roomId);
    expect(agentReads).toEqual([]);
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
});
