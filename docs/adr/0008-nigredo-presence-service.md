# ADR 0008: Nigredo, the shared household presence service

Status: accepted. Updates ADR 0001 and ADR 0005.

## Context

Nazarick services running on the Great Tomb benefit from knowing whether each household member
(slots `"a"` and `"b"`) is currently at home, based on home Wi-Fi association reported by a home
router. Storing personal identifiers (MAC addresses, local IPs, SSIDs, or names) on the server is
unnecessary, and neither the presence store nor internal consumers should gain a route to the public
internet or join a network that holds a domain database.

In *Overlord*, **Nigredo** is Albedo's older sister who specializes in divination and locating
people. Here `nigredo` is Nazarick's shared presence service in `nazarick-albedo`.

## Decisions

- **Three networks, strict isolation**:
  - `nazarick-net`: existing external bridge network with internet routing (`caddy` at fixed
    `CADDY_IPV4`, plus HTTP-facing domain services). `nigredo` does **not** join `nazarick-net`.
  - `albedo-internal`: compose-scoped `internal: true` network inside `albedo`, connecting only
    `caddy` and `nigredo`.
  - `nigredo-net` (`${NIGREDO_NET:-nigredo-net}`): external `--internal` Docker bridge network
    created and verified (`Internal=true`) by `scripts/network.sh`. Connects `nigredo` and
    authorized internal presence consumers in other compose projects, giving neither `nigredo` nor
    consumers any route to the internet while keeping domain databases on their own internal
    networks.
- **Edge route and log redaction (`Caddyfile`)**:
  - `POST /_presence` on `{$TREASURY_SITE_ADDRESS}` enforces `request_body { max_size 1KB }`,
    rewrites to `/presence`, and proxies to `{$NIGREDO_UPSTREAM:nigredo:8090}` over
    `albedo-internal` (no new DNS record or certificate).
  - Any non-`POST` method on `/_presence` answers `405` at Caddy so `GET /presence` is unreachable
    from the public edge.
  - Caddy's global `log default` filter deletes `request>headers>Authorization` alongside
    `X-Deploy-Token` so upstream `502` errors never write bearer tokens to logs.
- **Direction-separated tokens**:
  - `NIGREDO_INGEST_TOKEN` is accepted **only** on `POST /presence`; `NIGREDO_READ_TOKEN` is
    accepted **only** on `GET /presence` (constant-time `hmac.compare_digest`; `503` when unset or
    empty, `401` when missing or invalid).
- **Container hardening and host build**:
  - `nigredo` runs on pinned `python:3.13-slim` (Python standard library only, zero third-party
    packages), fixed non-root `10002:10002`, `read_only: true`, `cap_drop: [ALL]`,
    `no-new-privileges:true`, `tmpfs: [/tmp:size=8m]`, `mem_limit: 64m`, `cpus: 0.25`,
    `pids_limit: 32`, Docker `local` log driver (status codes and counts only, never tokens or
    payloads), and no published ports.
  - Built on the host by Gate via `BUILD_SERVICES=nigredo` in `.nazarick/gate.env`.
- **Closed schema, timings, and state**:
  - `POST /presence` caps bodies at `256` bytes (`413`) and rate-limits authenticated requests to
    `12` per `60s` (`429`), accepting only a strict JSON object with `"present"` (0..2 unique slots
    from `{"a", "b"}`) and optional `"source"` (`"wifi"`). The home router maps local device MACs to
    `"a"` / `"b"` before sending, so MAC addresses never leave the LAN.
  - `GET /presence` derives each slot at `now`: `"unknown"` when no heartbeat or
    `now - last_heartbeat_at > 300s` (5m staleness); `"home"` when `now - last_seen_at[m] <= 600s`
    (10m unseen debounce, immediate `"home"` on sighting); `"unknown"` when
    `now - session_started_at < 600s` and unseen in the current session (10m post-boot warm-up
    grace); `"away"` otherwise.
  - State persists atomically (`temp` + `os.replace`) to `/data/presence.json` on `nigredo_data` so
    redeploys preserve current presence. Because `/data/presence.json` holds only ephemeral UNIX
    timestamps (~120 bytes, self-healed within seconds by the next router heartbeat) while the two
    tokens live in `albedo/.env` (already backed up by Pandora, ADR 0006), Pandora needs no new
    archive target.

## Consequences

- `scripts/network.sh` must run (or `infra/ansible/great-tomb.yml` rerun) before deploying the
  updated `albedo` stack so `nigredo-net` exists with `Internal=true`.
- Until `NIGREDO_INGEST_TOKEN` and `NIGREDO_READ_TOKEN` are set in `albedo/.env`, `nigredo` starts
  cleanly (`GET /healthz` -> `200`) and answers `503` on `/presence`.
