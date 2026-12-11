# ADR 0006: three backups of the Great Tomb

Status: accepted (2026-12-11). Design: `docs/superpowers/specs/2026-12-11-backups-design.md`.

## Context

The treasury database already has its own nightly encrypted backup. Everything configured by hand
(secrets, `.env` files, the vault key, Sebas's memory notes) existed only on the VM or one PC.

## Decisions

- **Pandora** (Pandora's Actor, keeper of the treasury), `host/pandora.py`: packs a fixed list of
  files and encrypts them with `age` to a post-quantum key made only for this. The private key
  lives only in the owner's password manager.
- Daily upload by `pandora.timer` to a private R2 bucket of its own, with a token limited to it.
  The bucket locks objects for 14 days and deletes them after 30.
- On demand, `scripts/pandora-pull.sh` saves the same file on the owner's PC, with the two
  gitignored files only that PC has.
- **Azure VM Backup** (`infra/azure/backup.bicep`): daily, 7 daily and 4 weekly points, locally
  redundant. It is a separate template so `main.bicep` deployments never touch it.
- Pandora runs as root from a copy Ansible installs in `/usr/local/lib/nazarick/`, never from the
  clone that updates itself. **After changing `host/pandora.py`, run the playbook.**
- Sebas writes his memory folder, so Pandora reads only `USER.md` and `MEMORY.md`, refuses
  symlinks and pipes, and `restore` takes its targets from a fixed list, not from the archive.

No database and no database backup pipeline moves into albedo (ADR 0001): only treasury's
configuration and vault key are copied, already encrypted.

## Accepted

- The Azure copy holds the whole disk, WhatsApp keys and memory notes included. Whoever controls
  the Azure account can restore them.
- The vault key now also sits, encrypted with another key in another bucket, in the Cloudflare
  account that holds the database backups.
- Nothing alerts when the daily upload stops; `pandora-pull.sh` prints when it last worked.
- The Azure restore is not rehearsed.
