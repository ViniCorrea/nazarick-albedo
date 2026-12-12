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

- The Azure copy holds the whole disk: WhatsApp keys, memory notes, conversations and reminders.
  Whoever controls the Azure account can restore them.
- The vault key now also sits, encrypted with another key in another bucket, in the Cloudflare
  account that holds the database backups.
- Nothing alerts when the daily upload stops; `pandora-pull.sh` prints when it last worked.
- The Azure restore is not rehearsed.

## Sebas's volumes and what each backup holds (added 2026-12-12)

`nazarick-sebas` (its ADR 0004 and 0009) has four Docker volumes. Pandora's list above did not
change; this is what each backup holds today. All four live in `/var/lib/docker` on the VM's OS
disk (`main.bicep` has no data disk and Ansible sets no Docker `data-root`), so the Azure VM Backup,
which copies the disk, holds all of them.

| Volume (project `sebas`) | Inside | Pandora (daily, R2) | Azure VM Backup |
| --- | --- | --- | --- |
| `sebas_memories` | `USER.md`, `MEMORY.md`: notes Sebas saves about how the couple talks | **Yes**, those two files only | Yes |
| `sebas_whatsapp` | WhatsApp device keys (`/opt/data/whatsapp/session`) | No: pair again | Yes |
| `sebas_home` | Sebas's home. What persists: `state.db` and its `-wal`/`-shm`, **the members' conversations**. While he runs it also holds root files (`config.yaml` with the two members' chat ids, `.env`, `gateway_state.json`, `response_store.db`, `kanban.db`) that he deletes at every boot, keeping only `state.db*` | **No** | Yes |
| `sebas_pleiades` | Pleiades's SQLite: reminders (pill times are health-adjacent); lists and household records are planned (nazarick-sebas ADR 0007) | **No** | Yes |

- **Conversations are not in the daily R2 backup, on purpose** (private chats, low value to
  restore). The Azure copy cannot leave them out.
- **The Pleiades volume is the gap.** A lost volume loses the reminders, and the only copy is the
  Azure disk backup (7 daily and 4 weekly points, not rehearsed). Once `records` ships, that is real
  household knowledge: how Pandora would carry it is decided in ADR 0007 (not built yet).
- **What a restore brings back.** From the Azure disk: every volume above, conversations and
  reminders included, as of the recovery point. From a Pandora file: the memory notes only, so
  Sebas starts with no history (`sebas_home`), no reminders (`sebas_pleiades`) and no WhatsApp pairing.
- **Consistency.** The Azure snapshot is taken while the VM runs, with no application quiescing
  configured here, so a restored SQLite database (`state.db`, `pleiades.db`) looks like one after a
  power cut: SQLite replays its WAL and normally opens fine, minus the last seconds. Details and
  the cheap safeguards are in ADR 0007 and the rebuild runbook.
- **Who can read the conversations.** Nothing outside the host except the Azure copy, which holds
  them under Azure's default platform-managed disk encryption (`main.bicep` sets no host or
  customer-key encryption). Whoever controls the Azure account can restore them. This extends the
  first "Accepted" item below.
- Compose creates `sebas_home` and `sebas_pleiades` on deploy and they take the right owner by
  themselves; only `sebas_memories` needs the manual `chown` of a rebuild (runbook, restore path 2).
