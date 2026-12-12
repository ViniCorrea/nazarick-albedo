# Runbook: back up and rebuild the Great Tomb

Backups are described in ADR 0006. `<host>` is `ainz@<prod-ip>`; opening and closing SSH is in
`after-great-tomb.md`. **No step here creates, changes or deletes `pip-treasury` or DNS.**

## Set up (once)

1. **Key**, on your PC:
   ```sh
   scripts/pandora-age.sh age-keygen -pq -o ~/pandora-identity.txt
   ```
   Save the whole file in the password manager. The line starting `# public key: age1pq1` is the
   public half. Delete the file once the first backup has been verified.
2. **Cloudflare R2:** a new private bucket used for nothing else. Add a bucket lock rule of 14
   days and a lifecycle rule deleting objects after 30 days. Create an API token with Object Read
   & Write on that bucket only.
3. **On the host:**
   ```sh
   sudo install -m 600 -o root -g root /srv/nazarick/albedo/host/pandora.env.example /etc/nazarick/pandora.env
   sudoedit /etc/nazarick/pandora.env
   ```
4. From your PC: `cd infra/ansible && ansible-playbook great-tomb.yml --check --diff`, then without
   those flags. Then on the host: `sudo systemctl start pandora && journalctl -u pandora -n 5`.
5. **Verify** (from your PC, in the albedo clone):
   ```sh
   scripts/pandora-pull.sh <folder> <host>
   scripts/pandora-verify.sh <folder>/pandora-<stamp>.tar.age ~/pandora-identity.txt <host>
   ```
   Do the same with a file downloaded from the R2 bucket. Every line must say `ok`.
6. **Azure VM Backup:**
   ```sh
   cd infra/azure
   az deployment group what-if --resource-group rg-great-tomb --template-file backup.bicep   # only creations
   az deployment group create --resource-group rg-great-tomb --template-file backup.bicep
   ```
   In the portal, open `rsv-great-tomb` → Backup items → the VM → *Backup now*, and wait for
   success.

## Routine

After changing any setting on the host: `scripts/pandora-pull.sh <folder> <host>`.

## Restore path 1: from Azure (fastest, the disk as it was)

In the portal, `rsv-great-tomb` → Backup items → the VM → *Restore VM*:

- **The VM still exists:** choose *Replace existing*. The NIC and its public IP stay.
- **The VM is gone:** prefer path 2, which keeps `main.bicep` working. If you need the old disk
  anyway, choose *Restore disks*, create a VM from the restored disk, and give it a NIC in
  `vnet-great-tomb` with `nsg-great-tomb` and `pip-treasury` (the old NIC is deleted together with
  the VM). Never create a new public IP for production.

  `main.bicep` cannot deploy over a VM made from a restored disk. From then on, **do not run it**;
  open and close SSH with the firewall rule alone:
  ```sh
  az network nsg rule create -g rg-great-tomb --nsg-name nsg-great-tomb -n allow-ssh --priority 120 \
    --direction Inbound --access Allow --protocol Tcp --source-address-prefixes <your-ip>/32 --destination-port-ranges 22
  az network nsg rule delete -g rg-great-tomb --nsg-name nsg-great-tomb -n allow-ssh
  ```

The database is then as old as that point. If treasury's R2 backup is newer, restore it
(nazarick-treasury's runbook). Check the finance site and `docker ps`.

The disk comes back as a snapshot taken while the VM ran, so SQLite files (`sebas_home/state.db`,
`sebas_pleiades/pleiades.db`) are as after a power cut. Before starting Sebas, run SQLite's
`PRAGMA integrity_check` on both (a throwaway container with `sqlite3`, volumes mounted, stack
stopped); it must answer `ok`. For `state.db` a bad result is not worth repairing: wipe `sebas_home`
(nazarick-sebas runbook, Daily operations). For `pleiades.db`, restore from the R2 copy once ADR
0007 is in place, else accept an empty database.
WhatsApp keys from an old point can also be refused by the phone: pair again if so.

## Restore path 2: from scratch, with a Pandora file

1. If a broken VM still exists, take a snapshot of its disk first: deleting the VM deletes the
   disk and NIC with it.
2. Recover `main.bicepparam` and `inventory.ini` from a PC copy (`files/pc/`, step 5 shows how to
   open it), or rewrite them from the examples. `main.bicepparam` must set `existingPublicIpId`.
3. `az deployment group what-if` then `create` with `main.bicep` and SSH open. `pip-treasury` must
   not appear as created, changed or deleted.
4. `ansible-playbook great-tomb.yml`, then clone the three repositories into `/srv/nazarick/`
   (new deploy keys for the private ones, registry login for treasury's images). Do **not** copy
   any `.env.example` to `.env`.
5. Decrypt on your PC, in memory only, and send it to the host's memory:
   ```sh
   d=$(mktemp -d /dev/shm/restore.XXXXXX)
   scripts/pandora-age.sh age -d -i ~/pandora-identity.txt <file> | tar -xf - -C "$d"
   tar -C "$d" -cf - . | ssh <host> 'mkdir -m 700 /dev/shm/restore && tar -C /dev/shm/restore -xf -'
   ```
6. On the host, create the empty volumes, then restore:
   ```sh
   docker volume create sebas_memories
   sudo chown 10000:10000 /var/lib/docker/volumes/sebas_memories/_data
   sudo python3 /usr/local/lib/nazarick/pandora.py restore /dev/shm/restore
   rm -rf /dev/shm/restore
   ```
   On your PC: copy `$d/files/pc/*` back into `infra/` if needed, then `rm -rf "$d"` and delete the
   identity file.
7. Restore the database **before** any treasury deploy:
   `ansible-playbook great-tomb.yml -e gate_timers_started=false`, then start only the database
   (`great-tomb-migration.md` step 12) and load the newest dump from treasury's R2 backup into it
   (nazarick-treasury's runbook, restore). Steps 13 and 14 there copy from the old VM and do not
   apply: compare the table counts with the backup's manifest instead. Then start the rest
   (step 15).
8. `ansible-playbook great-tomb.yml` again (timers on, Pandora's included). Deploy Sebas and pair
   WhatsApp again (nazarick-sebas runbook).
   A rebuild from a Pandora file brings back the memory notes only: Sebas starts with no
   conversation history (`sebas_home`), no reminders (`sebas_pleiades`) and no pairing. The last
   two exist only in the Azure disk backup (ADR 0006): if you want them, use path 1 (or *Restore
   disks* and copy the volume out). Tell the members before they find their reminders gone.
9. Check the finance site, then close SSH.
