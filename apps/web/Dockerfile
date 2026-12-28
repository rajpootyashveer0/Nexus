FROM node:22-bookworm-slim AS builder

WORKDIR /app
ENV NEXT_TELEMETRY_DISABLED=1

COPY package.json ./
COPY services/gateway/package.json ./services/gateway/
COPY services/collab/package.json ./services/collab/
COPY packages/shared-config ./packages/shared-config
COPY packages/api-types ./packages/api-types
COPY apps/web ./apps/web

RUN npm install --workspace=apps/web --no-audit --no-fund
RUN npm run build --workspace=apps/web

FROM node:22-bookworm-slim

WORKDIR /app
ENV NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1 \
    HOSTNAME=0.0.0.0 \
    PORT=3000

COPY --from=builder /app/apps/web/.next/standalone ./
COPY --from=builder /app/apps/web/.next/static ./apps/web/.next/static

EXPOSE 3000

CMD ["node", "apps/web/server.js"]
