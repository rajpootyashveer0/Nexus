FROM node:22-alpine AS builder

WORKDIR /app

COPY package.json package-lock.json ./
COPY services/gateway/package.json ./services/gateway/
COPY packages/shared-config ./packages/shared-config
COPY packages/api-types ./packages/api-types
COPY apps/web ./apps/web

RUN npm ci --workspace=apps/web --include-workspace-root=false
RUN npm run build --workspace=apps/web

FROM node:22-alpine

WORKDIR /app
ENV NODE_ENV=production

COPY --from=builder /app/apps/web/.next/standalone ./
COPY --from=builder /app/apps/web/.next/static ./apps/web/.next/static

EXPOSE 3000

CMD ["node", "apps/web/server.js"]

