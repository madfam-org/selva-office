import { createServer } from "node:http";
import { Server } from "@colyseus/core";
import { WebSocketTransport } from "@colyseus/ws-transport";
import express from "express";
import { OfficeRoom } from "./rooms/OfficeRoom";

/**
 * The Express 4 app behind the room server's HTTP listener.
 *
 * Colyseus serves its matchmake routes first (they are bound inside
 * `server.listen()`, see index.ts) and hands everything else to this app.
 * It lives in its own module so tests can exercise the real route table
 * without starting the room server.
 */
export function createApp(): express.Express {
  const app = express();

  app.get("/health", (_req, res) => {
    res.json({ status: "healthy", service: "colyseus" });
  });

  return app;
}

/** The room server, not yet listening. */
export function createRoomServer(nexusApiUrl: string): Server {
  // The http server must NOT be pre-listened (`app.listen(...)`): the matchmake
  // HTTP routes (`/matchmake/joinOrCreate/...`) are only bound inside
  // `server.listen()`, which wraps the Express handler so Colyseus routes are
  // served first and everything else falls through to Express. Pre-listening
  // skipped that binding entirely — every join POST 404'd against Express and
  // no client could ever enter the office.
  const server = new Server({
    transport: new WebSocketTransport({
      server: createServer(createApp()),
      maxPayload: 1024 * 1024, // 1 MB — default is too small for state with agents
    }),
  });

  // One room per office. `OfficeRoom.onAuth` sets `orgId` from who is joining.
  server.define("office", OfficeRoom, { nexusApiUrl }).filterBy(["orgId"]);
  return server;
}
