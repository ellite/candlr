# ── Stage 1: Build frontend ───────────────────────────────────────────────────
FROM --platform=$BUILDPLATFORM node:22-alpine AS frontend-builder
WORKDIR /app/frontend

COPY frontend/package*.json ./
RUN npm ci

# Copy only inputs required by the frontend build. In particular, never copy
# a local frontend/.env.* file into a build where Vite could embed it.
COPY frontend/astro.config.mjs frontend/tsconfig.json ./
COPY frontend/public ./public
COPY frontend/project.inlang ./project.inlang
COPY frontend/messages ./messages
COPY frontend/src ./src
RUN npm run build

# ── Stage 2: Production frontend dependencies ─────────────────────────────────
# Runs on the build platform too: Node crashes under QEMU emulation. npm is told
# the target platform so it picks the matching native optional packages.
FROM --platform=$BUILDPLATFORM node:22-alpine AS frontend-deps
ARG TARGETARCH
WORKDIR /app/frontend

COPY frontend/package*.json ./
RUN npm ci --omit=dev --os=linux --libc=musl \
      --cpu="$([ "$TARGETARCH" = amd64 ] && echo x64 || echo "$TARGETARCH")" \
    && npm cache clean --force

# ── Stage 3: Runtime (Python + Node + supervisord) ────────────────────────────
FROM python:3.12-alpine

ARG APP_VERSION=dev
ENV APP_VERSION=${APP_VERSION}

# nodejs runs the Astro server and su-exec drops privileges in the entrypoint.
# npm is not part of the nodejs package, and nothing else is installed: every
# package left in the image shows up in vulnerability scans.
RUN apk upgrade --no-cache && apk add --no-cache \
    nodejs \
    su-exec

# ── Backend ───────────────────────────────────────────────────────────────────
WORKDIR /app/backend

# supervisor comes from pip, not apk: the apk package pulls in a second Python
# interpreter that would run nothing but supervisord. pip and setuptools are
# removed afterwards since nothing installs packages at runtime, and they
# vendor libraries of their own (urllib3, msgpack) that show up in scans.
COPY backend/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt supervisor==4.3.0 \
    && pip uninstall -y pip setuptools

# Keep the runtime image limited to application and migration files. Tests,
# local databases, and any unrelated files under backend/ are not included.
COPY backend/alembic.ini ./
COPY backend/alembic ./alembic
COPY backend/app ./app
COPY backend/scripts ./scripts

# ── Frontend ──────────────────────────────────────────────────────────────────
WORKDIR /app/frontend

COPY --from=frontend-builder /app/frontend/dist ./dist
COPY frontend/package*.json ./
COPY --from=frontend-deps /app/frontend/node_modules ./node_modules

# ── Entrypoint & supervisor config ────────────────────────────────────────────
COPY entrypoint.sh /entrypoint.sh
COPY supervisord.conf /etc/supervisor/conf.d/candlr.conf
RUN chmod +x /entrypoint.sh

VOLUME ["/app/backend/data"]

EXPOSE 4258

# Exercise the public frontend-to-backend path and ensure the reminder worker
# is alive as well. Keep the syntax compatible with pre-25 Docker engines.
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:4258/api/health', timeout=4)" \
      && supervisorctl --serverurl unix:///tmp/supervisor.sock status reminders | grep -q RUNNING \
      || exit 1

ENTRYPOINT ["/entrypoint.sh"]
