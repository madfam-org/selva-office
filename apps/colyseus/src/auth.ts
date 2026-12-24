/**
 * Who is joining the office.
 *
 * A signed-in person presents a single-use ticket from nexus-api. A guest presents
 * the token Janua gave them, verified against its JWKS; the demo presents its own.
 * Falls back to accepting any connection when DEV_AUTH_BYPASS is enabled.
 */

import { createHash } from "node:crypto";
import { createRemoteJWKSet, jwtVerify, type JWTPayload } from "jose";
import { createLogger } from "@selva/config/logging";
import { getRedisClient } from "./redis-client";

const logger = createLogger({ service: "colyseus" }).child({ component: "auth" });

const DEV_AUTH_BYPASS = process.env.DEV_AUTH_BYPASS === "true";
const JANUA_ISSUER_URL = process.env.JANUA_ISSUER_URL ?? "";

// Lazily-initialized JWKS function.
let jwks: ReturnType<typeof createRemoteJWKSet> | null = null;

function getJWKS(): ReturnType<typeof createRemoteJWKSet> {
  if (!jwks) {
    const jwksUrl = new URL("/.well-known/jwks.json", JANUA_ISSUER_URL);
    jwks = createRemoteJWKSet(jwksUrl);
  }
  return jwks;
}

/** `orgId` of a person whose session names no organization. */
export const NO_ORG = "unknown";

export const DEMO_ORG = "demo-public";

export interface AuthResult {
  sub: string;
  orgId: string;
  roles: string[];
  name: string;
  isGuest: boolean;
  isDemo: boolean;
}

/**
 * The one office a person may enter: their organization's, or one of their own
 * when their session names no organization.
 */
export function officeOf(auth: AuthResult): string {
  return auth.orgId === NO_ORG ? `user:${auth.sub}` : auth.orgId;
}

/** Contract with nexus-api, which issues the tickets (`realtime_tickets.py`). */
const TICKET_KEY_PREFIX = "selva:realtime-ticket:office:";

/** Redis answers in milliseconds; a join must not wait out a reconnect. */
const TICKET_TIMEOUT_MS = 3_000;

/** Use up a ticket from `POST /api/v1/realtime/tickets` and return its holder. */
export async function redeemTicket(ticket: string): Promise<AuthResult> {
  const key = TICKET_KEY_PREFIX + createHash("sha256").update(ticket).digest("hex");
  let timer: NodeJS.Timeout | undefined;
  const raw = await Promise.race([
    getRedisClient().then((redis) => redis.getDel(key)),
    new Promise<never>((_, reject) => {
      timer = setTimeout(() => reject(new Error("Ticket store unavailable")), TICKET_TIMEOUT_MS);
    }),
  ]).finally(() => clearTimeout(timer));
  if (!raw) {
    throw new Error("Invalid or expired ticket");
  }

  const holder = JSON.parse(raw) as {
    sub: string;
    org_id: string | null;
    roles: string[];
    name: string;
  };
  return {
    sub: holder.sub,
    orgId: holder.org_id || NO_ORG,
    roles: holder.roles,
    name: holder.name,
    isGuest: holder.roles.includes("guest"),
    isDemo: false,
  };
}

const MAX_NAME_LENGTH = 80;

/** The first readable name. A client writes its own options and demo token. */
function displayName(...names: unknown[]): string {
  const name = names.find((n): n is string => typeof n === "string" && n !== "");
  return (name ?? "Player").slice(0, MAX_NAME_LENGTH);
}

/** A Janua guest session and nothing more, as in office-ui's `verify-session.ts`. */
function isGuestGrant(claims: JWTPayload): boolean {
  const { type, roles } = claims;
  return (
    type === "guest_access" && Array.isArray(roles) && roles.length === 1 && roles[0] === "guest"
  );
}

/**
 * Verify the token of a guest or the demo from the client's join options.
 * Everyone else joins with a ticket.
 *
 * In dev mode with DEV_AUTH_BYPASS=true, returns a synthetic auth result
 * allowing any connection.
 */
export async function verifyToken(
  token: string | undefined,
  options?: { name?: string },
): Promise<AuthResult> {
  // Check for demo tokens (unsigned JWTs with org_id=demo-public)
  if (token) {
    try {
      const parts = token.split(".");
      if (parts.length >= 2) {
        const payload = JSON.parse(Buffer.from(parts[1], "base64").toString());

        // If not a demo token, require a signature
        const isDemo = payload.org_id === DEMO_ORG && Array.isArray(payload.roles) && payload.roles.includes("demo");
        if (!isDemo && (!parts[2] || parts[2] === "")) {
          throw new Error("Unsigned JWTs are not allowed for authenticated sessions");
        }

        if (isDemo) {
          return {
            sub: payload.sub ?? "demo-anon",
            orgId: DEMO_ORG,
            roles: ["demo"],
            name: displayName(options?.name, payload.name, "Visitor"),
            isGuest: false,
            isDemo: true,
          };
        }
      }
    } catch (err) {
      // Re-throw unsigned JWT rejection — must not be swallowed
      if (err instanceof Error && err.message.includes("Unsigned JWTs")) {
        throw err;
      }
      // Not a demo token — fall through to normal verification
    }
  }

  if (DEV_AUTH_BYPASS) {
    return {
      sub: "dev-user-00000000",
      orgId: "dev-org",
      roles: ["admin", "tactician"],
      name: displayName(options?.name),
      isGuest: false,
      isDemo: false,
    };
  }

  if (!token) {
    throw new Error("Missing authentication token");
  }

  try {
    const { payload } = await jwtVerify(token, getJWKS(), {
      issuer: JANUA_ISSUER_URL,
    });

    if (!isGuestGrant(payload)) {
      throw new Error("Only a guest joins with a Janua token; everyone else needs a ticket");
    }
    const orgId =
      (payload as JWTPayload & { org_id?: string; oid?: string }).org_id ||
      (payload as JWTPayload & { oid?: string }).oid ||
      NO_ORG;

    return {
      sub: payload.sub ?? "unknown",
      orgId,
      roles: ["guest"],
      name: displayName(payload.name, options?.name),
      isGuest: true,
      isDemo: false,
    };
  } catch (err) {
    logger.warn({ err }, "JWT verification failed");
    throw new Error("Invalid or expired token");
  }
}
