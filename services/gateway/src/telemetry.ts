import { OTLPTraceExporter } from "@opentelemetry/exporter-trace-otlp-http";
import { Resource } from "@opentelemetry/resources";
import { BatchSpanProcessor } from "@opentelemetry/sdk-trace-base";
import { NodeTracerProvider } from "@opentelemetry/sdk-trace-node";
import type { GatewayConfig } from "./config.js";

let provider: NodeTracerProvider | null = null;

export function setupTelemetry(config: GatewayConfig): NodeTracerProvider | null {
  if (!config.otelEnabled) {
    return null;
  }

  const spanProcessors = [];
  if (config.otelExporterOtlpEndpoint) {
    const base = config.otelExporterOtlpEndpoint.replace(/\/+$/, "");
    const url = base.endsWith("/v1/traces") ? base : `${base}/v1/traces`;
    spanProcessors.push(new BatchSpanProcessor(new OTLPTraceExporter({ url })));
  }

  provider = new NodeTracerProvider({
    resource: new Resource({
      "service.name": config.serviceName,
      "deployment.environment": config.environment,
    }),
    spanProcessors,
  });

  provider.register();
  return provider;
}

export async function shutdownTelemetry(): Promise<void> {
  if (provider) {
    await provider.shutdown();
    provider = null;
  }
}

