# Backups of the Great Tomb: design

## Why

If the VM breaks or disappears, get everything back without configuring it again by hand.

## Goals

- Three independent layers: a copy the owner holds, a daily copy off Azure, a full disk copy.
- A written, tried way to restore.

## Non-goals and anti-goals

- No change to the treasury database backup, which stays in nazarick-treasury.
- Not a way to move conversations to disk: they are in RAM and stay out.
- Failure: a backup nobody can decrypt, one that silently stopped, a restore that touches the
  public IP or DNS, or secrets in this (public) repository.

## Constraints

- `pip-treasury` and DNS are never created, changed or deleted.
- Deploying the SSH rule (`infra/azure/main.bicep`) must keep showing only that rule.
- No plaintext secret is written to the PC's disk or sent anywhere unencrypted.
- Python standard library for host code, like Gate; new things take Overlord names.

## Approaches

- Password manager by hand: free, goes stale. Rejected by the owner as the only way.
- **Chosen: all three of** an encrypted file pulled from the PC, the same file uploaded daily to
  R2, and Azure VM Backup. Each covers a failure the others do not (lost Azure account, forgotten
  manual run, slow rebuild). Cost: three things to keep working.

## Pandora (Pandora's Actor, keeper of the treasury): the encrypted settings backup

One program, `host/pandora.py`, run as root on the host. It builds a tar archive, encrypts it
with `age` to a new post-quantum public key made only for this, and writes it to stdout or
uploads it. The private key is generated on the PC, stored only in the password manager and
deleted from disk.

Contents, with each file's owner and mode recorded:

- albedo `.env`, sebas `.env`
- treasury `deploy/.env`, `deploy/backup.env`, `deploy/secrets/treasury_secret_key`
- `/etc/nazarick/message.env`, `/etc/nazarick/pandora.env`
- Sebas's `USER.md` and `MEMORY.md`

Sebas writes the memory folder, so Pandora reads only those two names, refuses symlinks and
anything that is not a small regular file. A missing required file fails the run; missing memory
notes do not.

Left out because they are cheap to recreate: WhatsApp keys, GitHub deploy keys, registry login,
certificates.

- **Daily (R2):** `pandora.timer` uploads with `rclone` to a new private bucket, with an access
  token limited to that bucket. The bucket keeps objects locked for 14 days (so a compromised
  server cannot erase recent copies) and deletes them after 30.
- **On demand (PC):** `scripts/pandora-pull.sh` runs it over SSH and saves the encrypted file in
  a folder the owner chooses (for example one synced by OneDrive). It adds `main.bicepparam` and
  `inventory.ini`, streamed to the host and never stored there. Only this copy holds those two.
  It also prints when the last daily upload succeeded.
- Ansible installs `age` (pinned version and checksum), `rclone` and the units.

## Azure VM Backup

`infra/azure/backup.bicep`, separate from `main.bicep`: a Recovery Services vault in
`rg-great-tomb` (locally redundant), a daily policy keeping 7 daily and 4 weekly points, and the
VM as protected item. About US$6-7 a month at list price. Deployed by hand after a what-if that
shows only creations.

It copies the whole disk, so it includes the WhatsApp keys and memory notes. Whoever controls the
Azure account can restore them. The owner accepted this.

*(Update 2026-12-12: Sebas now also has volumes for conversations and reminders, also on the
disk; see ADR 0006, "Sebas's volumes".)*

## Restoring

`docs/runbook/rebuild-great-tomb.md`, two paths:

1. **From Azure:** restore the disk and put it on the existing VM, or on a new VM attached to
   `nic-great-tomb`. Then restore a newer database from treasury's R2 backup if wanted.
2. **From scratch:** Bicep, Ansible, clones, decrypt the Pandora file and put each file back with
   its owner and mode, restore the database, pair WhatsApp again.

## Done when

- A daily upload exists in R2 and a file pulled to the PC both decrypt, and every file inside
  matches the checksum of the one on the host.
- Azure shows a successful recovery point.
- A wrong key, a missing required file and a symlinked memory note each fail loudly.

## Records

albedo ADR 0006. In nazarick-sebas, an ADR replacing ADR 0001's "Neither is backed up", added
after that repository's open memory branch is merged.

## Limits accepted

- No alert when the daily upload stops; the PC command shows its age.
- The Azure restore itself is not rehearsed, only the recovery point is checked.
- The vault key now also sits (encrypted, other key, other bucket) in the same Cloudflare account
  as the database backups.

## Left to the builder

Archive layout, command-line flags, unit hardening, test layout.
