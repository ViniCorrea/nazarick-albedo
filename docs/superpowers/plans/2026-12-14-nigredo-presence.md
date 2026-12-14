# Nigredo Presence Service Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add **Nigredo** (`nigredo/`, ADR 0008) to `nazarick-albedo` as Nazarick's hardened, zero-egress shared household presence service behind Caddy's `POST /_presence` route and readable over an external `--internal` `nigredo-net` network.

**Architecture:** Caddy terminates `POST /_presence` on the existing site block (blocking non-`POST` with `405` and redacting `Authorization` from logs) and proxies over a compose-scoped `internal: true` network (`albedo-internal`) to `nigredo:8090`, a Python 3.13 stdlib `ThreadingHTTPServer` persisting timestamps atomically to `/data/presence.json`. Authorized consumers in other compose projects read `GET http://nigredo:8090/presence` over an external `--internal` bridge network (`nigredo-net`, created/verified by `scripts/network.sh`) using a separate bearer token.

**Tech Stack:** Python 3.13 stdlib (`http.server`, `hmac`, `json`, `threading`), Docker Compose, Caddy 2.11.4, Bash, RouterOS v7 scripting, Ansible.

**Spec:** `docs/superpowers/specs/2026-12-14-nigredo-presence-design.md`

## Global Constraints

- Public repository (`AGENTS.md`): English only; never commit real hostnames, IP addresses, MAC addresses, phone numbers, names, or tokens. Use only synthetic placeholders (`example.com`, RFC 7042 MACs `02:00:00:00:00:01` and `02:00:00:00:00:02`).
- Keep `nigredo`, comments, commits, and docs generic (shared household presence infrastructure for slots `"a"` and `"b"`); write nothing about downstream consumer internals.
- Pin `nigredo` base image to `python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7` with zero third-party packages, UID/GID `10002:10002`, `nigredo_data:/data`, `tmpfs: [/tmp:size=8m]`, `read_only: true`, `cap_drop: [ALL]`, `no-new-privileges:true`, `mem_limit: 64m`, `cpus: 0.25`, `pids_limit: 32`, Docker `local` log driver, no published ports.
- Attach `nigredo` **only** to `[albedo-internal, nigredo-net]` (both `internal: true`, zero route to the internet); `caddy` attaches to `[nazarick-net, albedo-internal]` keeping fixed `ipv4_address: ${CADDY_IPV4:-172.30.77.10}` on `nazarick-net`.
- Write `docs/adr/0008-nigredo-presence-service.md` first (updating ADR 0001 and ADR 0005), and commit ADRs, code, `scripts/check.sh`, and `.env.example` together in a single implementation commit after both `scripts/check.sh` and `scripts/stack-smoke.sh` pass (Tasks 1 and 2 stage/verify without creating partial commits).

## Review Focus

- Unauthenticated `POST /presence` flood from the internet must fail with `401` *before* consuming the `12` requests per `60s` sliding-window budget, so scanners cannot DoS legitimate router heartbeats into `429`.
- Early HTTP rejections (`401`, `405`, `413`, `429`, `503`) when `Content-Length > 0` has not been read must set `close_connection = True`, preventing unread body bytes from desynchronizing Caddy's pooled HTTP/1.1 keep-alive connections.
- Non-ASCII characters in `Authorization` header must return `401` rather than raising `TypeError` inside `hmac.compare_digest` (compare UTF-8 `bytes`, not `str`).
- JSON schema traps on `POST /presence`: `"present": "ab"` (a 2-char string is an iterable of `"a"` and `"b"`), `"present": ["a", "a"]` (duplicate slot), `"source": null`, missing/negative/non-integer `Content-Length`, or `Transfer-Encoding: chunked` must all return `400`.
- Corrupt or truncated `/data/presence.json` on startup must log a generic warning (without file contents) and start from empty `"unknown"` state rather than crash-looping `nigredo`.

---

### Task 1: Architecture Decision Records (ADR 0008, ADR 0001, ADR 0005)

**Files:**
- Create: `docs/adr/0008-nigredo-presence-service.md`
- Modify: `docs/adr/0001-edge-proxy-and-shared-network.md:1-36`
- Modify: `docs/adr/0005-sebas-in-its-own-repository.md:1-21`

**Interfaces:**
- Consumes: `docs/superpowers/specs/2026-12-14-nigredo-presence-design.md`
- Produces: Canonical architecture decision record `docs/adr/0008-nigredo-presence-service.md` cross-referenced from ADR 0001 and ADR 0005 (held uncommitted until Task 3's atomic commit).

- [ ] **Step 1: Write `docs/adr/0008-nigredo-presence-service.md`**

Record:
- Overlord naming: **Nigredo** (Albedo's sister who specializes in divination/locating people; plainly, Nazarick's shared household presence service for slots `"a"` and `"b"`).
- Three-network boundary: `nazarick-net` (internet-routed edge bridge, `caddy` only from `albedo`), `albedo-internal` (compose-scoped `internal: true`, `caddy` <-> `nigredo`), and `nigredo-net` (`external: true`, `--internal` bridge managed by `scripts/network.sh`, `nigredo` <-> authorized internal consumers). Neither `nigredo` nor consumers on `nigredo-net` gain internet egress, and no `albedo` service joins a domain database network.
- Edge contract: `POST /_presence` on `TREASURY_SITE_ADDRESS` (`max_size 1KB`, rewrite `/presence`, proxy `nigredo:8090`), `405` on non-`POST`, `request>headers>Authorization delete` in Caddy's global log filter.
- Service contract: stdlib Python 3.13 (`UID/GID 10002:10002`, hardened), separated `NIGREDO_INGEST_TOKEN` (`POST`) and `NIGREDO_READ_TOKEN` (`GET`), 5m staleness, 10m unseen debounce, immediate `"home"`, 10m post-boot warm-up, atomic `/data/presence.json` on `nigredo_data` (ephemeral timestamps not backed up by Pandora; `.env` tokens are already backed up by Pandora via `albedo/.env`), and `BUILD_SERVICES=nigredo` in `.nazarick/gate.env`.

- [ ] **Step 2: Update `docs/adr/0001-edge-proxy-and-shared-network.md` and `docs/adr/0005-sebas-in-its-own-repository.md`**

- In `docs/adr/0001-edge-proxy-and-shared-network.md`: update line 5 and the network/log-redaction bullets to note that since ADR 0008, `scripts/network.sh` also creates the `--internal` `nigredo-net` bridge, `caddy` also joins `albedo-internal` to reach `nigredo` without putting `nigredo` on `nazarick-net`, and Caddy's log filter also deletes `Authorization`.
- In `docs/adr/0005-sebas-in-its-own-repository.md`: add a status/update note referencing ADR 0008 (`albedo` now also builds and runs `nigredo`, reachable by authorized internal consumers over `--internal` `nigredo-net` while keeping `nazarick-net` and domain databases isolated).

- [ ] **Step 3: Run privacy/static check on ADR changes**

Run: `scripts/check.sh`
Expected: `check: ok` (do not commit yet; ADRs commit with the code in Task 3).

---

### Task 2: `nigredo` Service, Container Image, RouterOS Template, and Unit Tests

**Files:**
- Create: `nigredo/server.py`
- Create: `nigredo/Dockerfile`
- Create: `nigredo/mikrotik-presence.rsc.example`
- Create: `nigredo/tests/__init__.py`
- Create: `nigredo/tests/test_server.py`

**Interfaces:**
- Consumes: Python 3.13 standard library only.
- Produces:
  - `nigredo/server.py`:
    - Constants: `SLOTS = ("a", "b")`, `MAX_BODY_BYTES = 256`, `RATE_LIMIT_MAX = 12`, `RATE_LIMIT_WINDOW = 60.0`, `HEARTBEAT_STALE = 300.0`, `AWAY_DEBOUNCE = 600.0`, `WARMUP_GRACE = 600.0`.
    - `class PresenceStore(state_path: Path, clock: Callable[[], float] = time.time)`:
      - `record_heartbeat(present: list[str], source: str = "wifi") -> None`
      - `get_presence() -> dict[str, object]` returning `{"members": {"a": str, "b": str}, "source": "wifi"}`
    - `class SlidingWindowLimiter(limit: int, window: float, clock: Callable[[], float])`:
      - `allow() -> bool`
    - `validate_payload(raw: bytes) -> tuple[list[str], str]` (raises `ValueError` on any invalid UTF-8/JSON/schema)
    - `create_server(host: str, port: int, store: PresenceStore, ingest_token: str, read_token: str, clock: Callable[[], float] = time.time) -> ThreadingHTTPServer`
    - CLI entrypoint `main() -> int` reading `NIGREDO_HOST` (`0.0.0.0`), `NIGREDO_PORT` (`8090`), `NIGREDO_STATE_PATH` (`/data/presence.json`), `NIGREDO_INGEST_TOKEN`, `NIGREDO_READ_TOKEN`.
  - `nigredo/Dockerfile`: image running `python3 /app/server.py` on `:8090` as `10002:10002` with `/data` pre-created (`10002:10002`, mode `0700`).
  - `nigredo/mikrotik-presence.rsc.example`: RouterOS v7 30s presence heartbeat template.

- [ ] **Step 1: Write failing unit tests in `nigredo/tests/test_server.py`**

Create `nigredo/tests/__init__.py` (empty) and `nigredo/tests/test_server.py` using `unittest.TestCase`, `tempfile.TemporaryDirectory`, a mutable `FakeClock(now=1_700_000_000.0)`, and a real `create_server("127.0.0.1", 0, ...)` running on a background daemon thread (`http.client.HTTPConnection` for raw HTTP requests, including keep-alive reuse and raw header/body tests). Pin these exact test methods and assertions:

- `test_healthz_ok_without_tokens`: `GET /healthz` with `ingest_token=""`, `read_token=""` -> `200`, `Content-Type` starts with `text/plain`, body `b"ok"`; `POST /healthz` -> `405`; `GET /unknown` -> `404`.
- `test_unconfigured_tokens_return_503`: `POST /presence` when `ingest_token=""` -> `503`; `GET /presence` when `read_token=""` -> `503`.
- `test_token_separation_and_invalid_auth_401`:
  - `POST /presence` with no `Authorization`, wrong bearer token, basic auth, non-ASCII bearer `"Bearer \xff\xfe"` / `"Bearer café"`, or `read_token` -> `401`.
  - `GET /presence` with no `Authorization`, wrong bearer token, non-ASCII bearer, or `ingest_token` -> `401`.
  - Sending `POST /presence?extra=1` -> `404`.
- `test_body_limit_413_and_keepalive_recovery`:
  - `POST /presence` with `ingest_token` and a `257`-byte payload on a persistent `HTTPConnection` -> `413`, and a subsequent valid `POST /presence` (`{"present":["a"]}`) over a fresh/reconnected `HTTPConnection` succeeds with `204`.
  - Exact `256`-byte padded valid JSON `{"present":["a"]}` + spaces -> `204`.
- `test_strict_schema_validation_400`:
  - Rejects with `400`: empty body `b""`, invalid UTF-8 `b"\xff"`, malformed JSON `b"{"`, JSON array `b'["a"]'`, missing `"present"` `b'{"source":"wifi"}'`, `"present": "ab"`, `"present": ["a", "a"]`, `"present": ["c"]`, `"present": ["a", "b", "a"]`, `"present": [1]`, `"source": "gps"`, `"source": null`, unknown key `{"present":["a"],"extra":1}`, negative/non-integer `Content-Length`, and `Transfer-Encoding: chunked`.
  - Accepts with `204`: `{"present":[]}`, `{"present":["a"]}`, `{"present":["b","a"],"source":"wifi"}`.
- `test_rate_limit_429_authenticated_only`:
  - `20` unauthenticated `POST /presence` calls (`401`) at `t=0` do not consume the rate-limit window.
  - `12` authenticated `POST /presence` calls at `t=0..11` return `204`; the 13th at `t=59.9` returns `429`; advancing clock to `t=60.1` allows the next call (`204`).
- `test_warmup_debounce_immediate_home_and_staleness`:
  - Before any heartbeat: `GET /presence` -> `200`, `{"members": {"a": "unknown", "b": "unknown"}, "source": "wifi"}`.
  - First heartbeat at `t=1000` with `{"present": ["a"]}`: `GET` at `t=1000` -> `{"a": "home", "b": "unknown"}` (`"a"` immediate home, `"b"` in 10m post-boot warm-up).
  - Empty heartbeats `{"present": []}` every `60s` up to `t=1599` (`now - session_started_at == 599 < 600`, `now - last_seen_at["a"] == 599 <= 600`): `GET` at `t=1599` -> `{"a": "home", "b": "unknown"}`.
  - Heartbeat `{"present": []}` at `t=1600` (`now - session_started_at == 600`, `now - last_seen_at["a"] == 600`): `"a"` still `"home"` (`<= 600`), `"b"` now `"away"` (`now - session_started_at < 600` is false).
  - Heartbeat `{"present": []}` at `t=1601` (`now - last_seen_at["a"] == 601 > 600`): both `"a"` and `"b"` are `"away"`.
  - Sighting `{"present": ["b"]}` at `t=1610`: `"b"` transitions immediately to `"home"`, `"a"` remains `"away"`.
  - Silence past 5m (`t=1911`, `now - last_heartbeat_at == 301 > 300`): `GET` -> `{"a": "unknown", "b": "unknown"}`.
  - New heartbeat after outage at `t=2500` (`now - last_heartbeat_at > 300` resets `session_started_at = 2500`) with `{"present": []}`: both `"a"` and `"b"` had `last_seen_at < 2500` and `2500 - last_seen_at > 600`, so warm-up grace returns `{"a": "unknown", "b": "unknown"}` until `t=3100`, preventing a post-reboot false `"away"`.
- `test_atomic_persistence_across_restart_and_corrupt_file_recovery`:
  - Write heartbeat `{"present": ["a"]}` at `t=1000`, verify `/data/presence.json` exists with no leftover temporary files in `/data`.
  - Instantiate a new `PresenceStore` on the same `state_path` at `t=1100`: `get_presence()` returns `{"members": {"a": "home", "b": "unknown"}, "source": "wifi"}`.
  - Overwrite `state_path` with truncated `b"{corrupt"` and instantiate `PresenceStore`: does not raise, returns `{"members": {"a": "unknown", "b": "unknown"}, "source": "wifi"}`.
- `test_logs_never_contain_tokens_or_payload`:
  - Capture logger/stderr output across `200`, `204`, `400`, `401`, `413`, `429`, `503` responses and assert neither `ingest_token`, `read_token`, nor a malformed secret body string appears in the logs.

- [ ] **Step 2: Run unit tests to verify they fail**

Run: `python3 -m unittest discover -s nigredo/tests -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'nigredo.server'` or import error).

- [ ] **Step 3: Implement `nigredo/server.py`**

Implement `PresenceStore`, `SlidingWindowLimiter`, `validate_payload`, and `create_server` in `nigredo/server.py`:
- Client socket timeout: set `request.settimeout(5.0)` in `finish_request` (or handler `setup`).
- Constant-time auth helper `_check_bearer(header_value: Optional[str], expected: str) -> bool`: split `"Bearer "` prefix, encode both `provided.encode("utf-8")` and `expected.encode("utf-8")`, and compare with `hmac.compare_digest`.
- On `POST /presence`:
  1. Check `ingest_token` configured (`503` if empty) and `_check_bearer` (`401` if invalid), setting `self.close_connection = True` before returning when unread body may exist.
  2. Reject `Transfer-Encoding` header (`400`, `close_connection = True`); parse `Content-Length` strictly as non-negative integer (`400` if missing/invalid, `413` with `close_connection = True` if `> 256`).
  3. Check `limiter.allow()` (`429` with `close_connection = True` if exceeded).
  4. Read exact `length` bytes from `self.rfile`, run `validate_payload(raw)` (`400` on `ValueError`), call `store.record_heartbeat(present, source)`, return `204` with empty body.
- Atomic persistence in `PresenceStore._save()`: write compact JSON (`session_started_at`, `last_heartbeat_at`, `last_seen_at`) to a temporary file in `state_path.parent`, `flush()` + `os.fsync()`, `os.replace()` onto `state_path` (`0600` mode).
- Suppress default `BaseHTTPRequestHandler.log_message` (which prints client IPs and raw request lines) and emit structured, secret-free lines (`nigredo: METHOD PATH -> STATUS`) to stderr only on errors or startup/shutdown.

- [ ] **Step 4: Run unit tests to verify they pass**

Run: `python3 -m unittest discover -s nigredo/tests -v`
Expected: PASS (all 9 test methods OK).

- [ ] **Step 5: Create `nigredo/Dockerfile` and `nigredo/mikrotik-presence.rsc.example`**

- `nigredo/Dockerfile`:
  - `FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7`
  - Create group/user `10002:10002` (`groupadd -g 10002 nigredo && useradd -u 10002 -g 10002 -d /nonexistent -s /usr/sbin/nologin -M nigredo`) and `install -d -o 10002 -g 10002 -m 0700 /data`.
  - `COPY server.py /app/server.py`
  - `ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1`
  - `USER 10002:10002`, `EXPOSE 8090`, `CMD ["python3", "/app/server.py"]`.
- `nigredo/mikrotik-presence.rsc.example`:
  - Uses synthetic `https://example.com/_presence`, `REPLACE_WITH_NIGREDO_INGEST_TOKEN`, `02:00:00:00:00:01` (`"a"`), and `02:00:00:00:00:02` (`"b"`).
  - Checks `/interface/wifi/registration-table` by default; documents and implements optional `useBridgeFallback=false` mode checking `/interface/bridge/host` (with a 1-packet `/tool/ping` to the MAC's `/ip/dhcp-server/lease` `active-address` only when absent from `bridge/host` so sleeping phones behind a bridged AP stay visible without extra traffic while active).
  - Posts `{"present":[...]}` via `/tool/fetch mode=https check-certificate=yes url=$nigredoUrl http-method=post http-header-field=("Authorization: Bearer " . $nigredoToken . ",Content-Type: application/json") http-data=$payload output=none` inside a `:do { ... } on-error={ :log warning "nigredo: presence post failed" }` block, scheduled every `30s` with `policy=read,test`.
  - Includes header comments explaining disabling per-SSID randomized Wi-Fi MAC on member phones and enabling RouterOS CA trust (`/certificate/settings/set builtin-trust-anchors=trusted` on RouterOS 7.19+, or importing Let's Encrypt ISRG Root X1).

---

### Task 3: Networks, Compose, Caddy, Gate, Static Checks, Smoke Tests, Runbook, and Atomic Commit

**Files:**
- Modify: `scripts/network.sh`
- Create: `scripts/tests/test_network.sh`
- Modify: `infra/ansible/great-tomb.yml:27-31,272-280`
- Modify: `compose.yml`
- Modify: `Caddyfile`
- Modify: `.nazarick/gate.env`
- Modify: `.env.example`
- Modify: `compose.smoke.yml`
- Modify: `scripts/check.sh`
- Modify: `scripts/stack-smoke.sh`
- Create: `docs/runbook/nigredo-presence.md`
- Modify: `AGENTS.md:28-41`
- Modify: `README.md:9-73`

**Interfaces:**
- Consumes: `nigredo/server.py`, `nigredo/Dockerfile`, `nigredo/tests/test_server.py` (Task 2), ADRs (Task 1).
- Produces:
  - `scripts/network.sh`: creates/verifies `${NAZARICK_NET:-nazarick-net}` (bridge with subnet `${NAZARICK_NET_SUBNET:-172.30.77.0/24}`) and `${NIGREDO_NET:-nigredo-net}` (`--driver bridge --internal`, failing non-zero if an existing network has `Internal != true`).
  - `Caddyfile`: `request>headers>Authorization delete` in global log filter; `(presence)` snippet imported in `{$TREASURY_SITE_ADDRESS}`.
  - `compose.yml`: `caddy` on `[nazarick-net, albedo-internal]` and hardened `nigredo` on `[albedo-internal, nigredo-net]`.

- [ ] **Step 1: Write failing test `scripts/tests/test_network.sh` for `scripts/network.sh` and run it**

Create executable `scripts/tests/test_network.sh` (using a temporary `docker` wrapper on `PATH`, matching `scripts/tests/test_pandora_pull.sh`'s style so it runs fast without touching real Docker networks) testing:
1. Fresh host: creates both `nazarick-net` (`--driver bridge --subnet ...`) and `nigredo-net` (`--driver bridge --internal`) and prints `created` for each.
2. Idempotent re-run when `nazarick-net` has matching subnet and `nigredo-net` has `Internal=true`: exits `0` without calling `docker network create`.
3. Existing `nigredo-net` with `Internal=false`: prints error to stderr and exits non-zero.
4. Existing `nazarick-net` with wrong subnet: exits non-zero.

Run: `scripts/tests/test_network.sh`
Expected: FAIL (`nigredo-net` not created/checked yet).

- [ ] **Step 2: Update `scripts/network.sh` and `infra/ansible/great-tomb.yml`, then verify `test_network.sh` passes**

- Update `scripts/network.sh` to create/verify both `${NAZARICK_NET:-nazarick-net}` (removing the early `exit 0` after `nazarick-net` check!) and `${NIGREDO_NET:-nigredo-net}` (`docker network inspect "$nigredo_name" --format '{{.Internal}}'` must equal `true`, else exit `1`; when missing, `docker network create --driver bridge --internal "$nigredo_name"` and echo `network.sh: created $nigredo_name (internal)`).
- Update `infra/ansible/great-tomb.yml`: add `nigredo_net: nigredo-net` under `vars:` and `NIGREDO_NET: "{{ nigredo_net }}"` under `environment:` in `Create or verify the shared network`.

Run: `scripts/tests/test_network.sh`
Expected: PASS.

- [ ] **Step 3: Update `Caddyfile`, `compose.yml`, `.nazarick/gate.env`, and `.env.example`**

- `Caddyfile`:
  - Add `request>headers>Authorization delete` inside `log default` -> `format filter` -> `fields`.
  - Define `(presence)` snippet using `handle /_presence` with `@post method POST`, `handle @post` (`request_body { max_size 1KB }`, `rewrite * /presence`, `reverse_proxy {$NIGREDO_UPSTREAM:nigredo:8090}`), and fallback `handle { respond 405 }`; add `import presence` next to `import message` in `{$TREASURY_SITE_ADDRESS}`.
- `compose.yml`:
  - `caddy`: add `NIGREDO_UPSTREAM: ${NIGREDO_UPSTREAM:-nigredo:8090}` to `environment` and `albedo-internal: {}` to `networks` (keeping `nazarick-net` with `ipv4_address: ${CADDY_IPV4:-172.30.77.10}`).
  - `nigredo`: `build: ./nigredo`, `restart: unless-stopped`, `user: "10002:10002"`, `environment` (`NIGREDO_INGEST_TOKEN: ${NIGREDO_INGEST_TOKEN:-}`, `NIGREDO_READ_TOKEN: ${NIGREDO_READ_TOKEN:-}`), `volumes: [nigredo_data:/data]`, `networks: [albedo-internal, nigredo-net]`, `logging` (`driver: local`, `max-size: 10m`, `max-file: "3"`), `read_only: true`, `tmpfs: ["/tmp:size=8m"]`, `cap_drop: [ALL]`, `security_opt: ["no-new-privileges:true"]`, `mem_limit: 64m`, `cpus: 0.25`, `pids_limit: 32`, and `healthcheck` (`["CMD", "python3", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8090/healthz', timeout=2)"]`, `interval: 10s`, `timeout: 3s`, `retries: 3`, `start_period: 2s`).
  - `networks`: `nazarick-net` (`external: true`, `name: ${NAZARICK_NET:-nazarick-net}`), `albedo-internal` (`internal: true`), `nigredo-net` (`external: true`, `name: ${NIGREDO_NET:-nigredo-net}`).
  - `volumes`: `caddy_data:`, `caddy_config:`, `nigredo_data:`.
- `.nazarick/gate.env`: set `BUILD_SERVICES=nigredo`.
- `.env.example`: document optional `NIGREDO_UPSTREAM=nigredo:8090`, optional `NIGREDO_NET=nigredo-net`, and `NIGREDO_INGEST_TOKEN=` / `NIGREDO_READ_TOKEN=` (`openssl rand -hex 32`, distinct secrets).

- [ ] **Step 4: Update `scripts/check.sh` and verify static checks & unit tests pass**

Update `scripts/check.sh`:
- Assert `set(services) == {"caddy", "nigredo"}`.
- Assert only `caddy` publishes ports (`[("443", "tcp"), ("80", "tcp")]`) and `not services["nigredo"].get("ports")`.
- Assert `set(services["caddy"]["networks"]) == {"nazarick-net", "albedo-internal"}` (with fixed `ipv4_address` on `nazarick-net`) and `set(services["nigredo"]["networks"]) == {"albedo-internal", "nigredo-net"}` (`nigredo` never joins `nazarick-net`).
- Assert `cfg["networks"]["nazarick-net"].get("external") is True`, `cfg["networks"]["albedo-internal"].get("internal") is True`, and `cfg["networks"]["nigredo-net"].get("external") is True`.
- Assert hardening on all services (`read_only`, `cap_drop == ["ALL"]`, `no-new-privileges:true`) plus `nigredo`-specific hardening (`not cap_add`, `user == "10002:10002"`, `pids_limit == 32`, `mem_limit` == 64 MiB, `cpus` == `0.25`, `tmpfs == ["/tmp:size=8m"]`).
- Run `python3 -m unittest discover -s nigredo/tests`, `scripts/tests/test_network.sh`, and assert `.nazarick/gate.env` parses with `contract.build == ("nigredo",)`.
- Extend the real-data regex scan in `scripts/check.sh` to also catch non-synthetic MAC addresses (allowing RFC 7042 `02:00:00:00:00:01` and `02:00:00:00:00:02` and `00:00:00:00:00:00`).

Run: `scripts/check.sh`
Expected: `check: ok`.

- [ ] **Step 5: Update `compose.smoke.yml` and `scripts/stack-smoke.sh`, and update `docs/runbook/nigredo-presence.md`, `AGENTS.md`, and `README.md`**

- `compose.smoke.yml`: keep `caddy` loopback port `127.0.0.1:18080:8080` and `treasury-stub` on `nazarick-net`; no published ports on `nigredo`.
- `scripts/stack-smoke.sh`:
  - Define `NIGREDO_NET=albedo-smoke-nigredo-net`, generate random `ingest_token` and `read_token`, write `NIGREDO_NET`, `NIGREDO_INGEST_TOKEN`, and `NIGREDO_READ_TOKEN` to `$tmp/env`, and remove `$NIGREDO_NET` in `cleanup()`.
  - Pass `NIGREDO_NET=$NIGREDO_NET` to `scripts/network.sh` and assert `docker network inspect "$NIGREDO_NET" --format '{{.Internal}}'` equals `true`.
  - Start stack with `dc up -d --build --wait --wait-timeout 120`.
  - Verify `nigredo` container networks are exclusively `albedo-internal` (project-prefixed) and `$NIGREDO_NET` (both `Internal=true`).
  - Verify `GET http://127.0.0.1:18080/_presence` (even with `Authorization: Bearer $read_token`) returns `405`.
  - Verify `POST http://127.0.0.1:18080/_presence` with `$read_token` returns `401`.
  - Verify `POST http://127.0.0.1:18080/_presence` with `$ingest_token` and `'{"present":["a"]}'` returns `204`.
  - Run a one-off container on `--network "$NIGREDO_NET"` (`docker run --rm --network "$NIGREDO_NET" -e TOKEN="$read_token" python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7`) querying `GET http://nigredo:8090/presence` with `Authorization: Bearer $TOKEN` and asserting JSON `members.a == "home"`, `members.b == "unknown"`, `source == "wifi"`.
  - Stop `nigredo` (`dc stop nigredo`), `POST http://127.0.0.1:18080/_presence` with `Authorization: Bearer $ingest_token`, assert `502`, confirm Caddy logged the `/_presence` (or `/presence`) error entry, and assert neither `$ingest_token` nor `$read_token` appears in `dc logs caddy` or `dc logs nigredo`.
- Write `docs/runbook/nigredo-presence.md` (host network/token/Gate setup, Pandora backup pull reminder, phone per-SSID MAC randomization off, RouterOS CA trust, direct Wi-Fi vs bridged-AP script installation, verification commands) and update `AGENTS.md` and `README.md` layout/architecture sections generically.

- [ ] **Step 6: Run full static checks and live Docker smoke verification**

Run: `scripts/check.sh && scripts/stack-smoke.sh`
Expected: `check: ok` followed by `stack-smoke: ok`.

- [ ] **Step 7: Commit ADRs, implementation, `.env.example`, `scripts/check.sh`, smoke tests, and docs together**

```bash
git add \
  .env.example \
  .nazarick/gate.env \
  AGENTS.md \
  Caddyfile \
  README.md \
  compose.smoke.yml \
  compose.yml \
  docs/adr/0001-edge-proxy-and-shared-network.md \
  docs/adr/0005-sebas-in-its-own-repository.md \
  docs/adr/0008-nigredo-presence-service.md \
  docs/runbook/nigredo-presence.md \
  infra/ansible/great-tomb.yml \
  nigredo/Dockerfile \
  nigredo/mikrotik-presence.rsc.example \
  nigredo/server.py \
  nigredo/tests/__init__.py \
  nigredo/tests/test_server.py \
  scripts/check.sh \
  scripts/network.sh \
  scripts/stack-smoke.sh \
  scripts/tests/test_network.sh
git commit -m "feat: add Nigredo, the shared presence service"
```
