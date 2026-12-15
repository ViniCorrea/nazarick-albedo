# nazarick-albedo

Central infrastructure for the private Nazarick self-hosted ecosystem: the edge reverse proxy
(Caddy, owner of host ports 80 and 443), the shared Docker network `nazarick-net`, the deploy
tools and the host. Services live in their own repositories (`nazarick-treasury`: personal
finance, with its own database and backups; `nazarick-sebas`: the household's assistant).

## Rules

- Language: code, comments, configs, docs, commit messages and this file are English.
- Privacy: never commit real data: hostnames, IP addresses of real hosts, phone numbers, names,
  tax IDs, API keys, tokens, financial figures. Use synthetic placeholders (`example.com`,
  `5511900000000`) and parameterize through `.env` with every variable documented in
  `.env.example`. `scripts/check.sh` scans tracked files for the common shapes.
- Database isolation: no albedo service may join a network that holds a database, and no
  domain database (for example `treasury-postgres`) or its backup pipeline moves here. Services
  reach a domain only through its HTTP or MCP endpoint on `nazarick-net` (ADR 0001).
- Hardening: every service is `read_only`, drops all capabilities (adding back only what it
  provably needs), sets `no-new-privileges`, and publishes no port except Caddy's 80/443.
- Pins: images are pinned by tag and multi-arch index digest; the Caddy pin matches
  nazarick-treasury. Bump with `docker buildx imagetools inspect <image:tag>` and rerun the smoke.
- Run `scripts/check.sh` before committing and `scripts/stack-smoke.sh` before merging into
  `main` or deploying. Both need Docker; neither touches the real `nazarick-net` or volumes.
- Use Conventional Commits (`feat:`, `fix:`, `docs:`, `chore:`, `refactor:`, `test:`, `ci:`;
  scope optional, for example `fix(infra): ...`).
- Decisions go in `docs/adr/NNNN-title.md`.

## Layout

- `compose.yml`: production stack (`caddy`, `nigredo`), external `nazarick-net` and `--internal`
  `nigredo-net`, compose-scoped `albedo-internal`
- `compose.smoke.yml`: smoke overrides (loopback port, stub `treasury-server`)
- `Caddyfile`: global log redaction, shared headers, `message` and `presence` routes, one block per
  site
- `nigredo/`: shared household presence service (`server.py`, Python stdlib only), `Dockerfile`,
  `mikrotik-presence.rsc.example`, and `nigredo/tests/` (ADR 0008)
- `scripts/`: `network.sh` (create/verify `nazarick-net` and `--internal` `nigredo-net`),
  `check.sh`, `stack-smoke.sh`
- `host/`: `gate.py` (deploy runner) and `message.py` (deploy webhook), Python stdlib only, with
  `host/tests/` (ADR 0003); `.nazarick/gate.env` is this repository's own Gate contract
- `host/pandora.py` (encrypted settings backup, with `scripts/pandora-*.sh` for the PC) and
  `infra/azure/backup.bicep` (VM backup), ADR 0006
- `infra/azure/main.bicep`, `infra/ansible/great-tomb.yml` (+ `templates/`): the Great Tomb host
  (ADR 0004); real `*.bicepparam` and `inventory.ini` are gitignored
- `docs/adr/`: architecture decisions; `docs/runbook/`: operational procedures

## Naming

New components take a fitting *Overlord* name (the Great Tomb, Ainz, Gate, Message, Entoma),
with the plain meaning written next to it in the docs. Well-known software keeps its name
(`caddy`, `db`, `server`) so operations stay searchable. Azure resources keep their type prefix
(`vm-`, `nsg-`).

## Working Across AIs

- `AGENTS.md` is the canonical rule file for all AI tools; edit here rather than in tool shims
  (`CLAUDE.md` imports it via `@AGENTS.md`).
- Optional mid-task handoff notes go in `.agents/HANDOFF.local.md` (gitignored; the privacy rule
  applies).
