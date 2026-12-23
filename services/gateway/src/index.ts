import { Redis } from "ioredis";
import { buildApp } from "./app.js";
import { loadConfig } from "./config.js";
import { InMemoryRateLimiter, RedisRateLimiter, type RateLimiter } from "./rateLimit.js";
import { setupTelemetry, shutdownTelemetry } from "./telemetry.js";

async function main(): Promise<void> {
  const config = loadConfig();
  setupTelemetry(config);

  let rateLimiter: RateLimiter = new InMemoryRateLimiter();
  let redisClient: Redis | null = null;

  if (config.redisUrl) {
    redisClient = new Redis(config.redisUrl, {
      maxRetriesPerRequest: 1,
      lazyConnect: true,
    });
    try {
      await redisClient.connect();
      rateLimiter = new RedisRateLimiter(redisClient);
    } catch {
      redisClient.disconnect();
      redisClient = null;
    }
  }

  const app = await buildApp({ config, rateLimiter });

  const shutdown = async () => {
    await app.close();
    if (redisClient) {
      redisClient.disconnect();
    }
    await shutdownTelemetry();
    process.exit(0);
  };

  process.on("SIGINT", shutdown);
  process.on("SIGTERM", shutdown);

  await app.listen({ port: config.port, host: config.host });
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});

