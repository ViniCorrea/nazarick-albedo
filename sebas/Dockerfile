# Sebas: the pinned Hermes Agent image plus two build-time additions (ADR 0002).
# Build context is sebas/: docker build -t sebas:local sebas
#
# 1. The WhatsApp bridge's npm dependencies, installed here from a committed lockfile. Upstream
#    runs `npm install` with semver ranges and no lockfile on every boot (and first downloads
#    npm itself), which would fetch unpinned code into RAM on each restart of a read-only
#    container. `npm ci` fails when Hermes's bridge package.json no longer matches the lockfile,
#    so a Hermes bump that changes the bridge dependencies breaks the build instead of drifting.
# 2. The cont-init hook that copies config.yaml and SOUL.md into the tmpfs home at boot.

ARG HERMES_IMAGE=nousresearch/hermes-agent:v1.0.0@sha256:0e964bd756f03328d591d12e5457259fdc494f014defc800dfe36798f9d392a8

FROM ${HERMES_IMAGE} AS hermes

FROM node:25-bookworm-slim@sha256:81db02c4b671288a03915da9534dbd54f96d0e7c24d80ccc54f5b36b2e684370 AS bridge-deps
WORKDIR /bridge
COPY --from=hermes /opt/hermes/scripts/whatsapp-bridge/package.json ./package.json
COPY whatsapp-bridge/package-lock.json ./package-lock.json
# --ignore-scripts: no package lifecycle script runs (none of the locked packages declares one).
RUN npm ci --omit=dev --ignore-scripts --no-audit --no-fund \
    # The adapter skips its own `npm install` when this stamp equals the first 16 hex chars of
    # sha256(package.json) (plugins/platforms/whatsapp/adapter.py, _ensure_bridge_deps).
    && sha256sum package.json | cut -c1-16 > node_modules/.hermes-pkg-hash

FROM hermes
COPY --from=bridge-deps /bridge/node_modules /opt/hermes/scripts/whatsapp-bridge/node_modules
COPY --chmod=0755 seed.sh /etc/cont-init.d/00-sebas-seed
