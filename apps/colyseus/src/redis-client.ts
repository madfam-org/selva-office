/**
 * The process's two Redis connections, with reconnect backoff: one for commands
 * and one for subscriptions, because a subscribed connection takes no commands.
 * Every room shares them, so no room may close them.
 */
import { createClient, type RedisClientType } from "redis";
import { createLogger } from "@selva/config/logging";

const logger = createLogger({ service: "colyseus" }).child({ component: "redis" });

let commands: Promise<RedisClientType> | null = null;
let subscriber: Promise<RedisClientType> | null = null;

async function connect(role: string): Promise<RedisClientType> {
  const url = process.env.REDIS_URL ?? "redis://localhost:6379";
  const client: RedisClientType = createClient({ url });

  client.on("error", (err) => {
    logger.error({ err, role }, "Redis client error");
  });

  client.on("reconnecting", () => {
    logger.info({ role }, "Redis client reconnecting...");
  });

  await client.connect();
  logger.info({ role, url: url.replace(/\/\/.*@/, "//***@") }, "Redis client connected");

  return client;
}

export function getRedisClient(): Promise<RedisClientType> {
  commands ??= connect("commands").catch((err) => {
    commands = null;
    throw err;
  });
  return commands;
}

export function getRedisSubscriber(): Promise<RedisClientType> {
  subscriber ??= connect("subscriber").catch((err) => {
    subscriber = null;
    throw err;
  });
  return subscriber;
}
