# Frontend image — P14-2 (CLAUDE.md §8, N8). Build context is the frontend
# folder itself (the only tree this image needs):
#   docker build -f frontend/Dockerfile -t clouddesk-frontend frontend/
# next.config.ts already sets `output: "standalone"`, so the runtime stage
# ships only the server bundle and node_modules — no source, no dev tools.

# ---- deps stage: install the lockfile -------------------------------------
FROM node:22-alpine AS deps
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --ignore-scripts

# ---- builder stage: compile the standalone bundle -------------------------
FROM node:22-alpine AS builder
WORKDIR /app
# Copy the installed modules, then the source, then build. The NEXT_PUBLIC_*
# API base is inlined at build time by Next.js; compose passes the value the
# browser should use (default: the backend service on the compose network).
ARG NEXT_PUBLIC_API_URL=http://localhost:8000
ENV NEXT_PUBLIC_API_URL=$NEXT_PUBLIC_API_URL
COPY --from=deps /app/node_modules ./node_modules
COPY . ./
RUN npm run build

# ---- runtime stage: server.js only, non-root ------------------------------
FROM node:22-alpine AS runner
ENV NODE_ENV=production
WORKDIR /app
# The standalone server needs its own node_modules subset and the static
# assets; `public/` ships in the standalone tree when present.
COPY --from=builder /app/.next/standalone ./
COPY --from=builder /app/.next/static ./.next/static
# node:22-alpine ships a `node` user (uid 1000); run as it, not root.
USER node
EXPOSE 3000
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD wget -q -O /dev/null http://127.0.0.1:3000/ || exit 1
CMD ["node", "server.js"]
