# Nigredo (shared household presence service): design

## Why

Nazarick services running on the Great Tomb need to know whether each household member (`"a"` and
`"b"`) is currently at home, without storing personal identifiers (MAC addresses, local IPs, names,
or SSIDs) on the server and without granting either the presence store or internal consumers a route
to the public internet.

## Goals

- Run **Nigredo** (in *Overlord*, Albedo's sister who specializes in divination and locating people;
  plainly, Nazarick's shared presence service) inside `nazarick-albedo`.
- Accept periodic HTTPS heartbeats from a home router on `POST /_presence` through Caddy on the
  existing site hostname (no new DNS record or certificate), while blocking `GET /_presence` (`405`)
  at the edge and redacting `Authorization` headers from Caddy error logs.
- Derive per-slot presence (`"home"`, `"away"`, `"unknown"`) for slots `"a"` and `"b"` with a
  5-minute heartbeat staleness window, a 10-minute unseen debounce before `"away"`, immediate
  `"home"` on sighting, and a 10-minute post-boot warm-up grace window.
- Serve `GET /presence` only on an external `--internal` Docker bridge network (`nigredo-net`) so
  authorized Nazarick services in other repositories can read presence with zero internet egress.

## Non-goals and anti-goals

- Non-goals: GPS coordinates, geofences, room-level tracking, or storing MAC addresses, local IP
  addresses, SSIDs, or display names anywhere in Nazarick.
- Failure (anti-goals): `GET /presence` reachable from the public edge; `nigredo` or an internal
  consumer gaining internet egress; any `albedo` service joining a domain's database network;
  free-form untrusted strings entering internal services through presence responses; bearer tokens,
  request bodies, or real network identifiers appearing in git, container logs, or disk.

## Constraints

- Public repository rules (`AGENTS.md`): English only; synthetic placeholders only (`example.com`,
  RFC 7042 MACs `02:00:00:00:00:01` and `02:00:00:00:00:02`); generic shared-infrastructure scope
  with no domain-specific internals.
- Container hardening: pinned `python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7`,
  Python standard library only, UID/GID `10002:10002`, `read_only: true`, `cap_drop: [ALL]`,
  `no-new-privileges:true`, `tmpfs: [/tmp:size=8m]`, `mem_limit: 64m`, `cpus: 0.25`,
  `pids_limit: 32`, Docker `local` log driver, no published ports.
- ADR `docs/adr/0008-nigredo-presence-service.md` (updating ADR 0001 and ADR 0005),
  `scripts/check.sh`, and `.env.example` land in the same commit as the implementation code.

## Approaches

- **Chosen: `ThreadingHTTPServer` stdlib service in `nigredo/` behind Caddy over `albedo-internal`,
  read by consumers over `--internal` `nigredo-net`.** Uses a `threading.Lock` around state,
  sliding-window rate limiting, and atomic `/data/presence.json` writes, with a short client socket
  timeout so a stalled edge connection cannot block internal `GET /presence` or `/healthz` reads.
  Gives `nigredo` zero internet route and survives independent deploys of `albedo` and consumer
  stacks.
- Single-threaded `HTTPServer`: one slow client socket could stall health checks and internal reads.
  Rejected.
- Third-party ASGI framework or placing consumers on `nazarick-net`: adds non-stdlib dependencies or
  exposes internal consumers to a network with internet routing. Rejected.

## Design

- **Networks (`scripts/network.sh`, `compose.yml`, `infra/ansible/great-tomb.yml`):**
  - `nazarick-net`: external bridge with internet routing (`caddy` at fixed `CADDY_IPV4`, plus
    HTTP-facing domain services). `nigredo` never joins it.
  - `albedo-internal`: compose-scoped `internal: true` network connecting only `caddy` and
    `nigredo`.
  - `nigredo-net` (`${NIGREDO_NET:-nigredo-net}`): external `--internal` bridge network created and
    verified (`Internal=true`) by `scripts/network.sh`, connecting `nigredo` and authorized presence
    readers in other compose projects.
- **Caddy (`Caddyfile`):**
  - Global `log default` filter deletes `request>headers>Authorization` alongside `X-Deploy-Token`.
  - `(presence)` snippet imported in `{$TREASURY_SITE_ADDRESS}`: `POST /_presence` enforces
    `request_body { max_size 1KB }`, rewrites to `/presence`, and proxies to
    `{$NIGREDO_UPSTREAM:nigredo:8090}`; any non-`POST` on `/_presence` answers `405`.
- **Nigredo HTTP contract (`0.0.0.0:8090`):**
  - `GET /healthz` -> `200` `ok` (`text/plain`).
  - Direction-separated tokens compared with `hmac.compare_digest`: `NIGREDO_INGEST_TOKEN` valid
    only on `POST /presence`; `NIGREDO_READ_TOKEN` valid only on `GET /presence` (`503` when unset
    or empty, `401` when missing or invalid).
  - `POST /presence`: max `256` bytes (`413` above), `12` requests per `60s` sliding window (`429`
    above), strict JSON object with required `"present"` (0..2 unique items from `{"a", "b"}`) and
    optional `"source"` (`"wifi"` only; any other key/type/value -> `400`). Updates
    `session_started_at` (when no prior heartbeat or `now - last_heartbeat_at > 300`),
    `last_heartbeat_at = now`, and `last_seen_at[m] = now` for `m` in `present`; persists
    `/data/presence.json` atomically (`temp` + `os.replace`) and returns `204`.
  - `GET /presence`: derives each slot in `("a", "b")` at `now` (`"unknown"` if no heartbeat or
    `now - last_heartbeat_at > 300`; `"home"` if `now - last_seen_at[m] <= 600`; `"unknown"` if
    `now - session_started_at < 600` and unseen in current session; `"away"` otherwise) and returns
    `200 application/json` `{"members": {"a": "...", "b": "..."}, "source": "wifi"}`.
- **Router template & docs (`nigredo/mikrotik-presence.rsc.example`, `docs/runbook/nigredo-presence.md`):**
  - 30s RouterOS scheduler mapping synthetic MACs `02:00:00:00:00:01` and `02:00:00:00:00:02` to
    `"a"` and `"b"` locally on the router via Wi-Fi registration table (with optional
    `/interface/bridge/host` + 1-packet DHCP-lease wake probe for bridged APs) and posting to
    `https://example.com/_presence` with `check-certificate=yes`, plus CA trust and token setup
    instructions.

## Left to the builder

HTTP handler decomposition, rate-limiter data structure, temporary file naming in `/data`, exact log
line wording (counts and status codes only), and unit/smoke test helpers.
