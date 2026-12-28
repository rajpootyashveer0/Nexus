FROM node:22-bookworm-slim AS builder

WORKDIR /app

COPY package.json ./
COPY apps/web/package.json ./apps/web/
COPY packages/api-types/package.json ./packages/api-types/
COPY packages/shared-config ./packages/shared-config
COPY services/gateway/package.json ./services/gateway/
COPY services/collab ./services/collab

RUN npm install --workspace=services/collab --no-audit --no-fund
RUN npm run build --workspace=services/collab

FROM node:22-bookworm-slim

WORKDIR /app
ENV NODE_ENV=production

COPY --from=builder /app/package.json ./
COPY --from=builder /app/node_modules ./node_modules
COPY --from=builder /app/services/collab/package.json ./services/collab/
COPY --from=builder /app/services/collab/dist ./services/collab/dist

EXPOSE 8081

CMD ["node", "services/collab/dist/index.js"]
