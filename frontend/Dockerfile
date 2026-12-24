# frontend/Dockerfile

# --- STAGE 1: Install & Build ---
# Bun installs the packages, but Next.js builds with Node: in the Bun image, which
# has no Node, the build crashes
FROM node:22-slim AS builder
RUN npm install --global bun@1.3.14

WORKDIR /app

COPY package.json bun.lock ./
RUN bun install --frozen-lockfile

COPY . .
# Next.js writes this address into the browser's files, so it is needed now
ARG NEXT_PUBLIC_API_URL=http://localhost:8000/api
ENV NEXT_PUBLIC_API_URL=$NEXT_PUBLIC_API_URL
RUN bun run build

# --- STAGE 2: Run ---
FROM node:22-alpine

WORKDIR /app
ENV NODE_ENV=production HOSTNAME=0.0.0.0

COPY --from=builder /app/.next/standalone ./
COPY --from=builder /app/.next/static ./.next/static

USER node
EXPOSE 3000

CMD ["node", "server.js"]
