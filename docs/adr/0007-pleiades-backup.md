# ADR 0007: backing up Pleiades's database with Pandora

Status: accepted (2026-12-12), design only, nothing built yet. Build before `records` ships
(nazarick-sebas ADR 0007). Extends ADR 0006.

## Context

`sebas_pleiades` holds Pleiades's SQLite (WAL): reminders now (pill times are health-adjacent),
household lists and records later. Today its only copy is the Azure disk backup (ADR 0006).

That copy is a snapshot of a running VM: SQLite files restored from it look like after a power cut.
SQLite is built for that (it replays the WAL and loses at most the last moments), so it is usually
fine, but nothing here checks it. A copy made *by Pleiades* is consistent by construction.

Constraints: Pleiades has no route out; its volume is mounted by Pleiades only, so Sebas cannot read
it; and the albedo rule "no domain database or its backup pipeline moves here" (ADR 0001) holds.

## Decision (proposed)

1. **Pleiades makes the copy.** About once a day (03:30, before Pandora's 04:00) and once at start,
   Pleiades writes `/data/backup/pleiades.db` with `VACUUM INTO` (or Python's `Connection.backup`),
   to a temporary name in the same folder, then renames it. The copy is a single consistent file with
   no `-wal`. Pleiades gets no new route, mount or credential. The code lives in nazarick-sebas.
2. **Pandora only carries bytes.** It reads that one file, as it reads the memory notes: the folder
   opened with `O_NOFOLLOW`, the file by name relative to it, regular file only, size limit 8 MiB
   (fail loudly above it), content never parsed or logged. It is added to the archive as
   `files/sebas-pleiades/pleiades.db`, so it is age-encrypted to the same post-quantum key and
   uploaded in the same file as everything else. Albedo holds no SQL, no schema and no schedule: it
   ships an opaque file, like the vault key (ADR 0006). **This is the point of the rule in ADR 0001
   to confirm with the owner.**
3. **Missing or old is a warning, not a failure.** A missing file (not made yet) is skipped. A file
   older than 48 hours is still included, with a line in the journal, so a stuck Pleiades never stops
   the backup of the settings. (Nothing alerts anyway; ADR 0006.)
4. **Size and retention.** Reminders and phrases are tens of KB; lists and records will stay under a
   few MB. Nothing new to configure: it rides in the daily file, kept 14 days locked and 30 days by
   the bucket (ADR 0006). The R2 file therefore holds the household's data for 30 days, encrypted.
5. **Restore.** `pandora.py restore` gets one more fixed target:
   `files/sebas-pleiades/pleiades.db` → `<sebas_pleiades volume>/pleiades.db`, owner `10001:10001`,
   mode as recorded, never over a file that differs (same rules as now). The runbook (path 2, step 6)
   adds `docker volume create sebas_pleiades` and its `chown 10001:10001` before the restore, and the
   restore happens before Sebas is deployed, so Pleiades starts on a clean file with no WAL. The
   restored data is up to a day old: a reminder created after the copy is lost, and the first late
   reminder after downtime is already how Pleiades behaves (its ADR 0004).
6. **Does root reading the volume weaken the isolation?** No. Sebas still cannot mount or read the
   volume; root on the host can already read everything, including `docker.sock`. What could go wrong
   is Pandora following something Pleiades planted, which is why it takes no symlinks, reads one
   named file and writes nothing there. Pandora's unit already runs with only `CAP_DAC_READ_SEARCH`,
   no network except to R2 and `ProtectSystem=strict`; it needs no change. A new Pleiades mount,
   port or credential is **not** part of this decision.
7. **Conversations stay out.** `sebas_home` is never read by Pandora (ADR 0006).

## Not doing

- Copying `pleiades.db` or its WAL files while Pleiades runs. Stopping Pleiades for a copy. A
  Pleiades upload to R2 (a route out). A second encryption key. A restore test automation.

## Consequences

- Reminders and later household records survive the loss of the VM and of the Azure account.
- Two small changes: Pleiades (a daily snapshot job and its test) and `pandora.py` (one entry, one
  restore target, tests), plus the runbook steps above. Then run the playbook (Pandora copy).
- The restore stays unrehearsed until the drill in `after-great-tomb.md` includes it.
