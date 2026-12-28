export interface CollabConfig {
  port: number;
  host: string;
  serviceName: string;
  environment: string;
  logLevel: string;
  coreApiUrl: string;
  redisUrl: string;
  internalAuthSecret: string | undefined;
  compactionDebounceMs: number;
  compactionUpdateThreshold: number;
  otelExporterOtlpEndpoint: string | undefined;
  otelEnabled: boolean;
}

export function loadConfig(env: NodeJS.ProcessEnv = process.env): CollabConfig {
  return {
    port: Number(env.PORT ?? 8081),
    host: env.HOST ?? "0.0.0.0",
    serviceName: env.OTEL_SERVICE_NAME ?? "nexus-collab",
    environment: env.NODE_ENV ?? "development",
    logLevel: env.LOG_LEVEL ?? "info",
    coreApiUrl: (env.CORE_API_URL ?? "http://localhost:8000").replace(/\/+$/, ""),
    redisUrl: env.REDIS_URL ?? "redis://localhost:6379/0",
    internalAuthSecret: env.INTERNAL_AUTH_SECRET,
    compactionDebounceMs: Number(env.COMPACTION_DEBOUNCE_MS ?? 2500),
    compactionUpdateThreshold: Number(env.COMPACTION_UPDATE_THRESHOLD ?? 20),
    otelExporterOtlpEndpoint: env.OTEL_EXPORTER_OTLP_ENDPOINT,
    otelEnabled: env.OTEL_ENABLED !== "false",
  };
}
