FROM node:22-alpine AS builder

WORKDIR /app

COPY package.json package-lock.json ./
COPY apps/web/package.json ./apps/web/
COPY packages/api-types/package.json ./packages/api-types/
COPY packages/shared-config ./packages/shared-config
COPY services/collab/package.json ./services/collab/
COPY services/gateway ./services/gateway

RUN npm ci --workspace=services/gateway --include-workspace-root=false
RUN npm run build --workspace=services/gateway

FROM node:22-alpine

WORKDIR /app
ENV NODE_ENV=production

COPY --from=builder /app/package.json ./
COPY --from=builder /app/node_modules ./node_modules
COPY --from=builder /app/services/gateway/package.json ./services/gateway/
COPY --from=builder /app/services/gateway/dist ./services/gateway/dist

EXPOSE 8080

CMD ["node", "services/gateway/dist/index.js"]

