export interface GatewayConfig {
  port: number;
  host: string;
  serviceName: string;
  environment: string;
  logLevel: string;
  coreApiUrl: string;
  aiServiceUrl: string;
  telemetryUrl: string;
  anomalyUrl: string;
  incidentEngineUrl: string;
  remediatorUrl: string;
  collabPublicWsUrl: string;
  redisUrl: string;
  oidcIssuerUrl: string;
  oidcJwksUrl: string;
  oidcAudience: string;
  internalAuthSecret: string | undefined;
  rateLimitMaxRpm: number;
  corsOrigin: string;
  otelExporterOtlpEndpoint: string | undefined;
  otelEnabled: boolean;
}

export function loadConfig(env: NodeJS.ProcessEnv = process.env): GatewayConfig {
  return {
    port: Number(env.PORT ?? 8080),
    host: env.HOST ?? "0.0.0.0",
    serviceName: env.OTEL_SERVICE_NAME ?? "nexus-gateway",
    environment: env.NODE_ENV ?? "development",
    logLevel: env.LOG_LEVEL ?? "info",
    coreApiUrl: (env.CORE_API_URL ?? "http://localhost:8000").replace(/\/+$/, ""),
    aiServiceUrl: (env.AI_SERVICE_URL ?? "http://localhost:8001").replace(/\/+$/, ""),
    telemetryUrl: (env.TELEMETRY_URL ?? "http://localhost:8004").replace(/\/+$/, ""),
    anomalyUrl: (env.ANOMALY_URL ?? "http://localhost:8005").replace(/\/+$/, ""),
    incidentEngineUrl: (env.INCIDENT_ENGINE_URL ?? "http://localhost:8006").replace(/\/+$/, ""),
    remediatorUrl: (env.REMEDIATOR_URL ?? "http://localhost:8007").replace(/\/+$/, ""),
    collabPublicWsUrl: (env.COLLAB_PUBLIC_WS_URL ?? "ws://localhost:8081/ws").replace(/\/+$/, ""),
    redisUrl: env.REDIS_URL ?? "redis://localhost:6379/0",
    oidcIssuerUrl: env.OIDC_ISSUER_URL ?? "http://localhost:5556/dex",
    oidcJwksUrl: env.OIDC_JWKS_URL ?? "http://localhost:5556/dex/keys",
    oidcAudience: env.OIDC_AUDIENCE ?? "nexus-web",
    internalAuthSecret: env.INTERNAL_AUTH_SECRET,
    rateLimitMaxRpm: Number(env.RATE_LIMIT_MAX_RPM ?? 120),
    corsOrigin: env.CORS_ORIGIN ?? "http://localhost:3000",
    otelExporterOtlpEndpoint: env.OTEL_EXPORTER_OTLP_ENDPOINT,
    otelEnabled: env.OTEL_ENABLED !== "false",
  };
}

