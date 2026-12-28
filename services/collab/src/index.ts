import { Redis } from "ioredis";
import { loadConfig } from "./config.js";
import { InMemoryPubSubAdapter, RedisPubSubAdapter, type PubSubAdapter } from "./pubsub.js";
import { createCollabServer } from "./server.js";
import { setupTelemetry, shutdownTelemetry } from "./telemetry.js";

async function main(): Promise<void> {
  const config = loadConfig();
  setupTelemetry(config);

  let pubsub: PubSubAdapter = new InMemoryPubSubAdapter();
  if (config.redisUrl) {
    const pub = new Redis(config.redisUrl, { maxRetriesPerRequest: 1, lazyConnect: true });
    const sub = new Redis(config.redisUrl, { maxRetriesPerRequest: 1, lazyConnect: true });
    try {
      await Promise.all([pub.connect(), sub.connect()]);
      pubsub = new RedisPubSubAdapter(pub, sub);
    } catch {
      pub.disconnect();
      sub.disconnect();
    }
  }

  const server = createCollabServer({ config, pubsub });
  await server.listen();

  const shutdown = async () => {
    await server.close();
    await shutdownTelemetry();
    process.exit(0);
  };

  process.on("SIGINT", shutdown);
  process.on("SIGTERM", shutdown);
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
