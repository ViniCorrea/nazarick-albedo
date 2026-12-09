# ADR 0003: Gate and Message, one deploy method for every project

Status: accepted. Code: `host/gate.py`, `host/message.py`, `host/tests/`,
`infra/ansible/templates/`, `infra/ansible/great-tomb.yml`, `.nazarick/gate.env`, `Caddyfile`.

## Context

nazarick-treasury deployed itself with three treasury-only systemd units (a oneshot running
`git pull && docker compose pull && up`, a 15-minute fallback timer, and a Python webhook
listener behind Caddy at `/_deploy`). Albedo and every future project need the same thing, and a
copy per project would drift.

## Decisions

- **Gate** (the teleportation spell) is the runner: `host/gate.py <project>`, run by the
  systemd template `gate@<project>.service` as `ainz`. Under a per-project lock it checks that
  the clone at `/srv/nazarick/<project>` is on the contract's branch, fast-forwards it
  (`git fetch` + `merge --ff-only`; diverged history fails without touching Docker), re-reads the
  contract, then runs `docker compose pull` / `build` / `up -d --remove-orphans` in the compose
  directory and prunes images. It is Python, not shell, so albedo can deploy itself: the
  interpreter reads the whole file before running it, so a pull cannot change it mid-run.
- **The contract** is each repository's `.nazarick/gate.env` (no secrets): `COMPOSE_DIR`,
  `PULL_SERVICES`, `BUILD_SERVICES`, `BRANCH`. It is parsed, not sourced: only these keys, no
  quotes or shell characters, `COMPOSE_DIR` must stay inside the repository. A project joins by
  committing a contract and being added to `nazarick_projects` in the Ansible playbook.
- Gate refuses to deploy a stack whose `.env` is readable by group or others.
- **`gate@<project>.timer`** keeps the 15-minute fallback (plus a random delay of up to one
  minute) so a missed webhook only delays a deploy.
- **Message** (the remote-communication spell) is the webhook: `host/message.py` answers
  `POST /_message/<project>` with a per-project token in `X-Deploy-Token`
  (`MESSAGE_TOKEN_<PROJECT>` in `/etc/nazarick/message.env`, at least 32 characters, compared in
  constant time). Unknown projects are 404, wrong tokens 401, other methods 405; a valid call
  starts `gate@<project>.service` without waiting and returns 202.
- Message runs as **`entoma`** (the Pleiades maid who carries messages): a system user with no
  shell and no Docker access. Its only privilege is one exact sudo rule per listed project,
  `/usr/bin/systemctl start --no-block gate@<project>.service`. Treasury's listener ran as the
  admin user, who is in the `docker` group (root-equivalent); a compromised listener now gets
  only the ability to trigger a deploy.
- Caddy routes `/_message/*` (snippet `message`, imported per site) to the host through
  `host.docker.internal:9000`; ufw admits that port only from Caddy's fixed address.
- **Token in logs:** Caddy's error logs include request headers, so a webhook sent while the
  listener was down wrote `X-Deploy-Token` to Caddy's log. The global log filter now deletes
  that header, and `scripts/stack-smoke.sh` checks it with a synthetic token on a 502. The same
  gap existed in treasury's Caddyfile: tokens issued before this change are rotated on the move.

## Consequences

- Deploying any project by hand is `sudo systemctl start gate@<project>` and its log is
  `journalctl -u gate@<project>`.
- Albedo has no CI image yet: its contract builds `sebas` on the host on every Gate run (a
  cache hit when nothing changed). Moving that to GHCR later only changes the contract.
- The playbook's systemd units and sudo rule were checked with `systemd-analyze verify` and
  `visudo -c`; the playbook itself has only been syntax-checked until its first run on the
  Great Tomb.
