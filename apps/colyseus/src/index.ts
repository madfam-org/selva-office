import * as path from "node:path";
import dotenv from "dotenv";

dotenv.config({ path: path.resolve(__dirname, "../../../.env") });
dotenv.config(); // CWD fallback for Docker/production

import { createLogger } from "@selva/config/logging";
import { createRoomServer } from "./app";

const logger = createLogger({ service: "colyseus" });

const PORT = Number(process.env.COLYSEUS_PORT ?? 4303);
const NEXUS_API_URL = process.env.NEXUS_API_URL ?? "http://localhost:4300";

void createRoomServer(NEXUS_API_URL).listen(PORT).then(() => {
  logger.info({ port: PORT }, "Room server listening");
  logger.info({ url: `http://localhost:${PORT}/health` }, "Health check available");
  logger.info("Office room registered and ready for connections");
});
