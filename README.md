# nazarick-albedo

In *Overlord*, Nazarick is the organization and Albedo is the Overseer of the Floor Guardians:
she coordinates and administers while each Guardian runs a domain. This repository plays that
role for a private, self-hosted household ecosystem. It owns the shared infrastructure; each
domain (for now [nazarick-treasury](../nazarick-treasury), personal finance) keeps its own code,
database and backups.

| Component | Overlord name | What it does |
|---|---|---|
| Host | the Great Tomb (`vm-great-tomb`) | The single VM every Nazarick service runs on (ADR 0004) |
| Admin user | `ainz` | Ainz Ooal Gown, ruler of the Tomb: owns the clones under `/srv/nazarick/<project>` |
| `caddy` | | Edge reverse proxy: the only owner of host ports 80/443, TLS certificates, routing to every Nazarick service |
| `nazarick-net` | | External Docker bridge network shared by albedo and the domains' HTTP services (ADR 0001) |
| `sebas` | Sebas Tian, the butler | The couple's WhatsApp assistant (Hermes Agent), hardened and RAM-only except for approved memory notes (ADR 0002) |
| Deploy runner | Gate (the teleport spell) | `gate@<project>`: pulls a project and brings its stack up to date (ADR 0003) |
| Deploy webhook | Message (the remote-communication spell) | `POST /_message/<project>` from CI starts Gate; runs as `entoma`, the Pleiades maid who carries messages (ADR 0003) |

Everything is provider-neutral: it runs on Azure today and moves to any VPS with Ansible,
`git clone`, the `.env` files and `docker compose up -d`.

## Architecture

```
                    Internet (HTTPS 443 / HTTP 80)          WhatsApp servers, OpenRouter
                                 │                                    ▲
┌─ Great Tomb (host) ────────────┼────────────────────────────────────┼──────────────────────┐
│                                ▼                                    │ (outbound only)      │
│  ┌─ nazarick-net (external bridge, 172.30.77.0/24) ─────────────────┼───────────────────┐  │
│  │  albedo/caddy 172.30.77.10 ──► treasury-server:8080 ◄── albedo/sebas (MCP, planned)  │  │
│  │      │                              │                                                │  │
│  └──────┼──────────────────────────────┼────────────────────────────────────────────────┘  │
│         │ /_message/<project>           │                                                  │
│         ▼                         ┌─ treasury_backend (internal: true) ───────────────┐    │
│  message.service :9000 (entoma)   │  server ── db (Postgres) ── backup ──► R2 (age PQ)│    │
│   └─► gate@<project> (ainz)       └───────────────────────────────────────────────────┘    │
│       + gate@<project>.timer (every 15 min)                                                │
└────────────────────────────────────────────────────────────────────────────────────────────┘
```

- Caddy terminates TLS and proxies `TREASURY_SITE_ADDRESS` to `treasury-server:8080`, the alias
  of treasury's `server` on `nazarick-net`. Treasury trusts forwarded client addresses only from
  Caddy's fixed address.
- The treasury database, migrations and backups stay on treasury's internal network. No albedo
  container has a route to them.
- Sebas holds conversations in RAM only. It persists approved memory notes and the WhatsApp
  device keys, and nothing else.
- Every project deploys the same way. Its repository commits a `.nazarick/gate.env` contract,
  and Gate does the rest when CI calls Message or the timer fires.

## Privacy rules

- No real data in git: hostnames, IP addresses, phone numbers, names, tax IDs, keys, amounts.
  Everything real lives in `.env` (gitignored, mode 0600; Gate refuses a readable one) or
  `/etc/nazarick/`. Every variable is documented in `.env.example`. `scripts/check.sh` scans
  tracked files for the usual shapes.
- Sebas never writes conversations, logs or caches to disk. Memory writes need approval, and
  memory holds only how the couple likes to talk, never financial details.
- Every new Sebas capability (toolset, MCP server, voice, web) needs an ADR covering prompt
  injection first. `scripts/check.sh` blocks the risky toolsets until then.

## Repository layout

```
compose.yml                  production stack: caddy + sebas on external nazarick-net
compose.smoke.yml            smoke overrides (loopback :18080, stub treasury-server)
Caddyfile                    log redaction, shared headers, Message route, one block per site
.env.example                 every setting, documented; copy to .env
.nazarick/gate.env           this repository's own Gate contract
sebas/                       Dockerfile, config.yaml, SOUL.md, seed.sh, WhatsApp bridge lockfile
host/gate.py, host/message.py  deploy runner and webhook (Python stdlib), tests in host/tests/
infra/azure/main.bicep       the Great Tomb VM and network
infra/ansible/great-tomb.yml host hardening, Nazarick layout, Gate and Message units
scripts/network.sh           creates or verifies nazarick-net
scripts/check.sh             static checks (run before every commit)
scripts/stack-smoke.sh       live smoke test on a throwaway network (run before deploying)
docs/adr/                    decisions
docs/runbook/                great-tomb-migration.md: the move off the treasury-era VM
```

## Development

Commits follow [Conventional Commits](https://www.conventionalcommits.org/) (`feat:`, `fix:`,
`docs:`, `chore:`, `refactor:`, `test:`, `ci:`; for example `feat(sebas): enable voice notes`).

```sh
scripts/check.sh          # before every commit (needs Docker; runs the host tool tests)
scripts/stack-smoke.sh    # before merging to main or deploying
```

## Setting up a Great Tomb

What's still open after the 2026-12-09 migration (restore drill, Sebas pairing, decommissioning
the old VM) is in [docs/runbook/after-great-tomb.md](docs/runbook/after-great-tomb.md).

[docs/runbook/great-tomb-migration.md](docs/runbook/great-tomb-migration.md) is the full
procedure: Azure resources, Ansible, clones, secrets, data, and moving the public IP (so DNS
never changes). In short:

1. Create the VM: `infra/azure/main.bicep` on Azure, or any Ubuntu/Debian VPS with your SSH key.
2. Run `ansible-playbook infra/ansible/great-tomb.yml` (after
   `cp inventory.ini.example inventory.ini`). It hardens the host and installs Docker, `ainz`,
   `entoma` and `/srv/nazarick`.
3. As `ainz`, clone each project into `/srv/nazarick/<project>` and restore its `.env` from the
   password manager (`chmod 600`).
4. Write `/etc/nazarick/message.env`, one `MESSAGE_TOKEN_<PROJECT>=<openssl rand -hex 32>` line
   per project with CI (mode 0640, `root:entoma`). Put the same value in that repository's
   GitHub secret `DEPLOY_WEBHOOK_TOKEN`.
5. Run the playbook again. Now that the clones exist, it creates `nazarick-net` and starts
   `gate@<project>.timer` and `message.service`.

### Adding a project

1. Commit a `.nazarick/gate.env` to its repository (`COMPOSE_DIR`, `PULL_SERVICES`,
   `BUILD_SERVICES`, `BRANCH`; see ADR 0003).
2. Add it to `nazarick_projects` in `infra/ansible/great-tomb.yml`.
3. Clone it into `/srv/nazarick/<name>`.
4. Add its Message token, rerun the playbook, and add a site block to `Caddyfile` if it serves
   HTTP. Its HTTP service joins `nazarick-net` under an alias; its database never does.

### Pair Sebas with WhatsApp

Use a dedicated number for Sebas. The command below was tested in the hardened container up to
the QR code, but not yet scanned with a real phone. It needs an interactive terminal.

```sh
cd /srv/nazarick/albedo
docker compose exec -it -u hermes sebas hermes whatsapp
# The wizard asks who may message the bot: type the couple's numbers. It stores them only in
# the tmpfs copy of Hermes's .env, so .env next to compose.yml stays the real source.
# Scan the QR code from Sebas's phone: Settings → Linked Devices → Link a Device.
# Then in .env: SEBAS_WHATSAPP_ENABLED=true and SEBAS_WHATSAPP_ALLOWED_USERS=<couple's numbers>
docker compose up -d sebas
```

The pairing keys live in the `albedo_sebas_whatsapp` volume, so restarts don't need a new QR
code. To unpair, remove the linked device from the phone, then
`docker compose down sebas && docker volume rm albedo_sebas_whatsapp`.

### Operations

```sh
sudo systemctl start gate@treasury          # deploy a project now (same for albedo)
journalctl -u gate@treasury -n 50           # what the last deploy did
journalctl -u message -n 50                 # webhook calls (paths and status codes only)
systemctl list-timers 'gate@*'              # next fallback deploys
cd /srv/nazarick/albedo
docker compose logs caddy                   # Caddy (webhook secrets and deploy tokens are redacted)
docker compose exec sebas sh -c 'tail -n 100 /opt/data/logs/gateways/default/current'   # Sebas (RAM only)
docker compose exec sebas cat /opt/data/memories/USER.md /opt/data/memories/MEMORY.md   # review memory
```

Albedo deploys itself through `gate@albedo` (every 15 minutes, since it has no CI webhook yet).
Changes to `sebas/config.yaml` or `sebas/SOUL.md` reach Sebas when Gate recreates the container
or after `docker compose restart sebas`. A restart also wipes Sebas's conversation history, by
design.

## Moving to another host (Azure → any VPS)

The Great Tomb migration runbook is the template for any later move. Nothing in it is
Azure-specific except phase 1's `az` commands:

- Build the new host with the playbook (phase 1).
- Rehearse the restore (phase 2).
- Carry over the certificates (phase 3).
- Freeze the old host, stream the database, compare counts and move the traffic (phase 4). On
  Azure the public IP itself moves to the new VM. Elsewhere, switch DNS.
- Keep the old host as the rollback for a week (phases 5–6).

Albedo's small volumes can move the same way as the certificates, streamed over SSH with
nothing on disk in between:

```sh
IMG=debian:bookworm-slim@sha256:e67eeead736ff7bbe258ef088bff683635c561b1fcfefad0806c1df4ab49ce0e
for v in albedo_sebas_memories albedo_sebas_whatsapp albedo_caddy_data; do
  ssh old "docker run --rm -v $v:/v:ro $IMG tar -C /v -cz ." \
    | ssh new "docker volume create $v >/dev/null && docker run -i --rm -v $v:/v $IMG tar -C /v -xz"
done
```

Stop Sebas on the old host before starting it on the new one: two bridges on one WhatsApp
session conflict. Any volume can be skipped. Without `caddy_data`, Caddy gets new certificates
once DNS points at the new host. Without `sebas_whatsapp`, you pair again. Without
`sebas_memories`, Sebas relearns.
