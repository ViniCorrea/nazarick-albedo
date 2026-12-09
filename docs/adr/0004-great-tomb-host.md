# ADR 0004: The Great Tomb, the host and its infrastructure code

Status: accepted. Code: `infra/azure/main.bicep`, `infra/ansible/great-tomb.yml`,
`docs/runbook/great-tomb-migration.md`.

## Context

The production VM was created by nazarick-treasury's Bicep and Ansible as a treasury host
(`rg-treasury`, `vm-treasury`, admin user `treasury`, clone at `/home/treasury/treasury`,
Standard_B1ms with 2 GiB). It now hosts every Nazarick service, and Sebas alone idles at about
570 MiB plus its RAM disk, while treasury's four containers use about 150 MiB together.

## Decisions

- The host's infrastructure code lives here. **Bicep** (`infra/azure/main.bicep`) names every
  resource from one parameter, `name = 'great-tomb'` (the Great Tomb of Nazarick):
  `vm-great-tomb`, `vnet-great-tomb`, `snet-great-tomb`, `nsg-great-tomb`, `pip-great-tomb`,
  `nic-great-tomb`, `osdisk-great-tomb`, in resource group `rg-great-tomb`, region `eastus2`.
- **Size:** Standard_B2s (2 vCPU, 4 GiB) and a 64 GB StandardSSD OS disk (the Sebas image is
  about 5 GB and is built on the host). Ubuntu 24.04 LTS, SSH keys only, port 22 closed on the
  NSG except during maintenance (`sshAllowedCidr`).
- **Ansible** (`infra/ansible/great-tomb.yml`) carries treasury's hardening unchanged (ufw,
  SSH, unattended upgrades with a 04:30 reboot window, Docker from Docker's repository) and adds
  the Nazarick layout: admin user **`ainz`** (Ainz Ooal Gown), clones under
  `/srv/nazarick/<project>`, the `nazarick-net` network, `/etc/nazarick` for host secrets, and
  Gate and Message (ADR 0003) with their user **`entoma`**.
- **Renaming is a migration.** Azure cannot rename a VM, network or IP, so the new names mean a
  new VM. The move is planned as a blue/green switch with about an hour of downtime
  (`docs/runbook/great-tomb-migration.md`): build the new host while the old one serves, freeze
  the old one, stream the database over SSH (`pg_dump | pg_restore`, nothing on disk), compare
  per-table row counts, check the new edge with `curl --resolve`, move the public IP, keep the
  old VM deallocated for a week as the rollback. It doubles as the rehearsal for a later move to
  any VPS.
- **The production IP is kept, so DNS never changes.** The address DNS points at is the one
  thing a mistake cannot bring back (a deleted static IP is gone for good). So:
  - `pip-treasury` keeps its old name and stays in `rg-treasury`, under a `CanNotDelete` lock.
    The lock also stops anyone from deleting `rg-treasury`, which is therefore never deleted:
    the old VM, network and NSG are removed one by one instead.
  - The new VM starts on a temporary `pip-great-tomb`. At the switch, the production IP is
    detached from `nic-treasury` and attached to `nic-great-tomb`, and the temporary IP goes to
    the old VM so it stays reachable for rollback.
  - From then on, Bicep's `existingPublicIpId` parameter points the NIC at `pip-treasury` and
    stops creating `pip-great-tomb`.
  - Azure's documentation doesn't state that a NIC can use an IP from another resource group, or
    that a detached static IP keeps its address. The runbook therefore proves both on a
    throwaway IP before touching the real one. If that rehearsal fails, the fallback is the
    earlier plan: give the new VM its own IP and switch DNS.
  - The IP doesn't move resource groups either: Azure doesn't promise that a move keeps the
    address.
- The treasury hostname, `TREASURY_RP_ID` and the vault key must not change during the move
  (passkeys and stored credentials depend on them).

## Verification so far

- `az bicep build` compiles the template; `ansible-playbook --syntax-check` passes; the rendered
  units pass `systemd-analyze verify` and the sudo rule passes `visudo -c`.
- Runbook steps 12–15 were rehearsed locally between two throwaway treasury stacks with
  synthetic data, using the exact commands minus SSH: the restore succeeded, `migrate` exited 0,
  row counts matched on all 36 tables, the vault key decrypted the stored connection, and both
  least-privilege roles worked. The rehearsal showed the counts must be compared before the new
  server starts (it syncs at once, adding `jobs` and `sync_runs` rows); the runbook does so.
- **Executed on 2026-12-09.** The whole runbook ran as written, except the restore drill (it needs
  the backup identity from the password manager), with about 10 minutes of downtime:
  - The swap rehearsal passed: a throwaway IP from `rg-treasury` attached to a NIC in
    `rg-great-tomb` and kept its address after detaching.
  - Row counts matched on all 36 tables, and the vault key decrypted the stored connections.
  - `pip-treasury` moved to `nic-great-tomb` with its address unchanged, so DNS was never touched.
  - A final backup reached R2 before the freeze, and another one ran from the new host.
  - A deploy went end to end: the workflow posted `/_message/treasury` and Gate ran.
  - The old VM is deallocated with its disk intact.
- The execution found two defects, both fixed:
  - The playbook started the Gate timers on its second run, which would have started treasury
    against an empty database. It now takes `gate_timers_started=false`.
  - Sebas's top-level `whatsapp:` config block made Hermes enable WhatsApp despite
    `WHATSAPP_ENABLED=false`.
