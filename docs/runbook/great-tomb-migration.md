# Runbook: move production to the Great Tomb

This moves the household stack from the treasury-era VM to the Great Tomb (ADR 0004):

| | Old (today) | New |
|---|---|---|
| Resource group | `rg-treasury` | `rg-great-tomb` |
| VM / network / firewall | `vm-treasury`, `vnet-treasury`, `nsg-treasury` | `vm-great-tomb`, `vnet-great-tomb`, `nsg-great-tomb` |
| **Public IP** | `pip-treasury` | **`pip-treasury`, unchanged:** same resource, same address, moved from one VM to the other |
| Size / disk | Standard_B1ms (2 GiB) / 30 GB | Standard_B2s (4 GiB) / 64 GB |
| Admin user | `treasury` | `ainz` |
| Treasury clone | `/home/treasury/treasury` | `/srv/nazarick/treasury` |
| Edge proxy | treasury's Caddy | albedo's Caddy (`/srv/nazarick/albedo`) |
| Deploys | `treasury-deploy.timer`, `treasury-deploy-hook.service` on `/_deploy` | `gate@<project>.timer`, `message.service` on `/_message/<project>` (ADR 0003) |

## The three things that are hard to undo, and how this runbook protects them

1. **The public IP (and so DNS).** DNS points at `pip-treasury`, and a static Azure IP that's
   deleted can never be recovered. The plan:
   - The address never changes and DNS is **never edited**. At the switch, `pip-treasury` is
     detached from the old VM and attached to the new one.
   - It gets a delete lock first (phase 0). Azure then refuses to delete it, and refuses to
     delete any resource group containing it.
   - It never moves resource groups: it stays in `rg-treasury`.
   - The swap is rehearsed with a throwaway IP before the real one is touched (phase 2).
   - The new VM uses a temporary IP, `pip-great-tomb`, until the switch.
2. **The database.** The old database is only ever **read**: dumped, never stopped with `-v`,
   never restored into. A fresh encrypted backup goes to R2 right before the freeze, and the
   old VM's disk stays intact for at least a week as the rollback.
3. **The vault key and the hostname.** Neither changes. Passkeys depend on the hostname
   (`TREASURY_RP_ID`), and the stored Pluggy credentials depend on the vault key.

Expect **about one hour of downtime** (phase 4). Phases 0–3 happen while production keeps
running.

Placeholders:
- `old` and `new` are SSH host aliases in `~/.ssh/config`. Until the switch, `old` is the
  production IP and `new` is `pip-great-tomb`.
- `<host>` is the treasury hostname. `<prod-ip>` is the address of `pip-treasury`.
- Commands run **on your own machine** unless a step says otherwise. Every `az` command assumes
  the right subscription is selected (`az account show`).

## Phase 0: protect what matters (do this first, today)

1. Write down the production IP. Every later check compares against this:
   ```sh
   az network public-ip show -g rg-treasury -n pip-treasury --query "{ip:ipAddress, sku:sku.name, alloc:publicIPAllocationMethod, zones:zones}" -o table
   ```
   It must say `Standard` and `Static`. If it doesn't, **stop**: a dynamic IP would be released
   when detached.
2. Lock it against deletion:
   ```sh
   az lock create --name keep-production-ip --lock-type CanNotDelete \
     -g rg-treasury --resource-type Microsoft.Network/publicIPAddresses --resource-name pip-treasury \
     --notes "DNS points here. Never delete; see albedo docs/runbook/great-tomb-migration.md"
   ```
   The lock still allows attaching and detaching the IP. It only blocks deletion.
3. Confirm the password manager holds:
   - treasury's `deploy/.env`
   - the vault key `treasury_secret_key`
   - the backup identity (age, post-quantum)
   - a read-only GitHub PAT (Contents: Read, Packages: Read)
   - the OpenRouter key for Sebas
4. Check that the latest nightly backup reached R2.

## Phase 1: build the Great Tomb (production unaffected)

1. Create the resources (from the albedo clone on your machine). They get the temporary IP
   `pip-great-tomb`:
   ```sh
   az group create --name rg-great-tomb --location eastus2
   cp infra/azure/main.bicepparam.example infra/azure/main.bicepparam   # put your real SSH public key in it
   az deployment group what-if --resource-group rg-great-tomb \
     --parameters infra/azure/main.bicepparam sshAllowedCidr="<your-ip>/32"
   az deployment group create --resource-group rg-great-tomb \
     --parameters infra/azure/main.bicepparam sshAllowedCidr="<your-ip>/32"
   ```
   `what-if` must show only **Create** operations, all in `rg-great-tomb`. Add a `Host new`
   entry for the `publicIp` output, with `User ainz`, to `~/.ssh/config`.
2. Prepare the host with the first Ansible run:
   ```sh
   cd infra/ansible && cp inventory.ini.example inventory.ini   # ansible_host = the temporary IP for now
   ansible-playbook great-tomb.yml
   ```
3. Stop the old host from deploying. **Treasury's `main` is about to change shape**, and the old
   timer would try to apply it. On `old`:
   ```sh
   sudo systemctl disable --now treasury-deploy.timer treasury-deploy-hook.service
   ```
   Production keeps serving. It just stops picking up new commits until it's retired.
4. Merge the treasury change (branch `feat/great-tomb`):
   - `.nazarick/gate.env`, and `server` on `nazarick-net`.
   - Caddy behind the `standalone` profile.
   - `infra/` and `deploy/systemd/` removed.
   - The deploy workflow posts to `/_message/treasury`. Its webhook step only warns until the
     switch.
5. Clone and configure. Credentials and secrets go **host to host** over SSH, streamed through
   your machine without touching its disk, so nothing is retyped or pasted. albedo is public;
   treasury is private and is cloned with the old host's GitHub deploy key, which is copied with
   the GHCR login:
   ```sh
   ssh old 'tar -C ~ -cf - .ssh/github_deploy .ssh/github_deploy.pub .ssh/config .ssh/known_hosts .docker/config.json' \
     | ssh new 'install -d -m 700 ~/.ssh ~/.docker && tar -C ~ -xf - && chmod 600 ~/.ssh/github_deploy ~/.ssh/config ~/.docker/config.json'
   ssh new 'git clone https://github.com/<owner>/nazarick-albedo.git /srv/nazarick/albedo &&
            git clone git@github.com:<owner>/nazarick-treasury.git /srv/nazarick/treasury'
   ```
   Treasury's secrets (`.env`, `backup.env` and the vault key, which keeps its owner 10001 and
   mode 0400):
   ```sh
   ssh old 'cd ~/treasury/deploy && sudo tar -cpf - .env backup.env secrets' \
     | ssh new 'cd /srv/nazarick/treasury/deploy && sudo tar --same-owner -xpf - && sudo chown ainz:ainz .env backup.env secrets'
   ```
   The vault key must match. Both commands must print the same hash:
   ```sh
   ssh old 'sudo sha256sum ~/treasury/deploy/secrets/treasury_secret_key' | cut -c1-64
   ssh new 'sudo sha256sum /srv/nazarick/treasury/deploy/secrets/treasury_secret_key' | cut -c1-64
   ```
   Then on `new`:
   - Append `TREASURY_TRUSTED_PROXIES=172.30.77.10/32` (albedo's Caddy) to treasury's `.env`, and
     remove any `COMPOSE_PROFILES` line.
   - `/srv/nazarick/albedo/.env`: from `.env.example`, `chmod 600`. Set
     `TREASURY_SITE_ADDRESS` to the same value as treasury's, and keep
     `SEBAS_WHATSAPP_ENABLED=false` for now.
   - Both `.env` files must stay 0600. Gate refuses to deploy a stack whose `.env` other users can
     read.
   - Message tokens: run `openssl rand -hex 32` once per project, and store each token in the
     password manager:
     ```sh
     sudo install -m 0640 -o root -g entoma /dev/null /etc/nazarick/message.env
     sudoedit /etc/nazarick/message.env      # MESSAGE_TOKEN_TREASURY=<token>
     ```
     Set the same token as the GitHub secret `DEPLOY_WEBHOOK_TOKEN` of nazarick-treasury
     (`gh secret set DEPLOY_WEBHOOK_TOKEN`, value on stdin). It's a
     new value: the old token may be in the old Caddy's logs (ADR 0003).
6. Second Ansible run. Now that the clones exist, it creates `nazarick-net`, installs
   `gate@albedo.timer` and `gate@treasury.timer` **without starting them**, and starts
   `message.service`:
   ```sh
   ansible-playbook great-tomb.yml -e gate_timers_started=false
   ```
   The timers must stay stopped until step 18. A started timer deploys at once, and it would
   start treasury against an empty database.

## Phase 2: rehearse (production unaffected)

7. **Rehearse the IP swap with a throwaway IP.** This proves, on resources nobody uses, the
   three things the real swap relies on:
   - a VM in `rg-great-tomb` can use an IP that lives in `rg-treasury`;
   - an IP created the way `pip-treasury` was (Standard, static, no zones) fits the new VM's NIC;
   - a detached static IP keeps its address.
   ```sh
   az network public-ip create -g rg-treasury -n pip-swap-test --sku Standard --allocation-method Static
   TEST_IP=$(az network public-ip show -g rg-treasury -n pip-swap-test --query ipAddress -o tsv)
   TEST_ID=$(az network public-ip show -g rg-treasury -n pip-swap-test --query id -o tsv)
   az network nic create -g rg-great-tomb -n nic-swap-test --vnet-name vnet-great-tomb \
     --subnet snet-great-tomb --public-ip-address "$TEST_ID"
   az network nic ip-config update -g rg-great-tomb --nic-name nic-swap-test -n ipconfig1 --remove publicIpAddress
   [ "$(az network public-ip show -g rg-treasury -n pip-swap-test --query ipAddress -o tsv)" = "$TEST_IP" ] \
     && echo "SWAP REHEARSAL OK: cross-group attach works and the detached IP kept its address"
   az network nic delete -g rg-great-tomb -n nic-swap-test
   az network public-ip delete -g rg-treasury -n pip-swap-test
   ```
   If any command fails, or the last check prints nothing, **stop and don't touch
   `pip-treasury`**. Switching DNS to the new VM's own IP (the earlier plan) is then the
   fallback.
8. Prove the backups: run treasury's restore drill (treasury runbook, "Restore drill") on the
   newest R2 backup. It must end with `RESTORE OK`.
9. Build and start Sebas alone, to check that it comes up. On `new`:
   ```sh
   cd /srv/nazarick/albedo && docker compose build sebas && docker compose up -d sebas
   docker compose ps    # sebas healthy
   ```

## Phase 3: carry the certificates over (production unaffected)

10. Stream treasury's Caddy data (certificates and ACME account) into albedo's volume. Because
    the IP and hostname don't change, the new Caddy serves the same valid certificate the moment
    the IP arrives:
    ```sh
    IMG=debian:bookworm-slim@sha256:e67eeead736ff7bbe258ef088bff683635c561b1fcfefad0806c1df4ab49ce0e
    ssh old "docker run --rm -v treasury_caddy_data:/v:ro $IMG tar -C /v -cz ." \
      | ssh new "docker volume create albedo_caddy_data >/dev/null && docker run -i --rm -v albedo_caddy_data:/v $IMG tar -C /v -xz"
    ```

## Phase 4: the switch (downtime starts)

11. Take one last backup, then freeze the old host. Only one server may ever sync Pluggy and
    write the database. On `old`:
    ```sh
    cd ~/treasury/deploy
    docker compose exec backup backup.sh && docker compose exec backup cat /backups/last_status   # "ok ..."
    docker compose stop server backup
    ```
    `db` and `caddy` keep running. Users see 502 from now on. Never run `docker compose down -v`
    here: the old database volume is the rollback.
12. Start only the new database. On `new`:
    ```sh
    cd /srv/nazarick/treasury/deploy && docker compose pull && docker compose up -d --wait db
    ```
13. Copy the database. The dump streams over SSH and never touches either disk:
    ```sh
    ssh old 'cd ~/treasury/deploy && docker compose exec -T db sh -c '\''PGPASSWORD="$POSTGRES_PASSWORD" pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc'\''' \
      | ssh new 'cd /srv/nazarick/treasury/deploy && docker compose exec -T db sh -c '\''PGPASSWORD="$POSTGRES_PASSWORD" pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --no-owner --no-privileges --exit-on-error'\'''
    ```
    `--no-privileges` is deliberate: step 15 re-creates the `treasury_app` and
    `treasury_backup` roles and all their grants (treasury ADR 0012). If the restore fails, run
    `docker compose down -v` **on `new` only** (its database is a disposable copy) and repeat
    from step 12.
14. Compare row counts **before** anything else starts. The new server begins a sync as soon
    as it runs, which adds rows to `jobs` and `sync_runs`. The output is only table names and
    numbers, nothing sensitive. The two files must be identical:
    ```sh
    for h in old new; do
      d=$([ $h = old ] && echo '~/treasury/deploy' || echo /srv/nazarick/treasury/deploy)
      ssh $h "cd $d && docker compose exec -T db sh -c 'PGPASSWORD=\"\$POSTGRES_PASSWORD\" psql -X -q -At -U \"\$POSTGRES_USER\" -d \"\$POSTGRES_DB\"' < backup/table-counts.sql" > counts-$h.txt
    done
    diff counts-old.txt counts-new.txt && echo COUNTS MATCH; rm counts-old.txt counts-new.txt
    ```
15. Start everything on `new`, including the edge:
    ```sh
    cd /srv/nazarick/treasury/deploy && docker compose up -d --wait
    docker compose ps -a      # migrate exited 0; server, db, backup healthy; no caddy
    docker compose exec server treasury-server connection list   # the vault key decrypts: connections listed
    cd /srv/nazarick/albedo && docker compose up -d
    ```
    From your machine, through the temporary IP (`--resolve` pins the hostname to it):
    ```sh
    curl -sI --resolve <host>:443:<temporary-ip> https://<host>/healthz   # 200 + security headers
    ```
    Don't continue until this returns 200.
16. Swap the IPs. The production IP goes to the new VM, and the temporary one goes to the old
    VM so you can still reach it over SSH:
    ```sh
    PROD_ID=$(az network public-ip show -g rg-treasury -n pip-treasury --query id -o tsv)
    TEMP_ID=$(az network public-ip show -g rg-great-tomb -n pip-great-tomb --query id -o tsv)
    az network nic ip-config update -g rg-treasury   --nic-name nic-treasury   -n ipconfig1 --remove publicIpAddress
    az network nic ip-config update -g rg-great-tomb --nic-name nic-great-tomb -n ipconfig1 --remove publicIpAddress
    az network nic ip-config update -g rg-great-tomb --nic-name nic-great-tomb -n ipconfig1 --public-ip-address "$PROD_ID"
    az network nic ip-config update -g rg-treasury   --nic-name nic-treasury   -n ipconfig1 --public-ip-address "$TEMP_ID"
    az network public-ip show --ids "$PROD_ID" --query "{ip:ipAddress, nic:ipConfiguration.id}" -o table
    ```
    The address must equal `<prod-ip>` from phase 0, and its NIC must be `nic-great-tomb`.
    In `~/.ssh/config`, `new` is now `<prod-ip>` and `old` is the temporary IP. SSH will warn
    that the host key changed for both addresses. That's expected: run
    `ssh-keygen -R <address>` for each, then accept the new keys.
17. **Make the swap permanent in Bicep.** Set this in `infra/azure/main.bicepparam` and keep it
    there forever:
    ```bicep
    param existingPublicIpId = '<PROD_ID from step 16>'
    ```
    `az deployment group what-if` must now show **no change** to `nic-great-tomb`. Without this
    parameter, the next deployment would put the temporary IP back on the new VM.
18. Turn automatic deploys back on (from `infra/ansible`, with `inventory.ini` now on the
    production IP):
    ```sh
    ansible-playbook great-tomb.yml
    ```

## Phase 5: verify (downtime over)

- [ ] `https://<host>` loads with no DNS change, and both phones sign in with their passkeys.
- [ ] `docker compose logs server` (treasury) has no `TREASURY_TRUSTED_PROXIES` warning.
- [ ] A sync works:
  `docker compose exec server treasury-server sync --connection <id>`
  (treasury runbook, "First real sync").
- [ ] A backup reaches R2 from the new host: `docker compose exec backup backup.sh`.
- [ ] A deploy works end to end: run nazarick-treasury's `deploy` workflow manually (it posts
  `/_message/treasury`). Then on `new`: `journalctl -u gate@treasury -n 20` ends with
  `gate: treasury: done`.
- [ ] Sebas: pair WhatsApp (albedo README), set `SEBAS_WHATSAPP_ENABLED=true` and the allowed
  numbers, run `docker compose up -d sebas`.
- [ ] Close SSH on the NSG: rerun the `az deployment group create` from step 1 with
  `sshAllowedCidr=''` (and `existingPublicIpId` still set).

## Rollback (any time before decommissioning)

Anything written on the new host after the switch is lost on rollback. Bank data comes back with
the next sync. Manual edits made after the switch don't come back.

1. If the old VM is deallocated, start it: `az vm start -g rg-treasury -n vm-treasury`. Then
   swap the IPs back: step 16 with the NIC names exchanged.
2. On `old`, the database was never touched:
   ```sh
   cd ~/treasury/deploy && docker compose start server backup
   ```
   Leave its deploy units disabled: they would pull the new `main`.
3. On `new`:
   ```sh
   (cd /srv/nazarick/treasury/deploy && docker compose stop server backup)
   sudo systemctl stop gate@treasury.timer
   ```

## Phase 6: decommission (after a week of good nightly backups from the new host)

`rg-treasury` is **not deleted**: it keeps holding `pip-treasury`, the production IP, under its
lock. Azure would refuse to delete the group anyway while the lock exists. Remove the other old
resources one at a time instead:

1. Deallocate the old VM first, which is still reversible:
   `az vm deallocate -g rg-treasury -n vm-treasury`
2. A week later, delete what the old VM used. These are final:
   ```sh
   az vm delete -g rg-treasury -n vm-treasury --yes          # its OS disk and NIC go with it (deleteOption)
   az network vnet delete -g rg-treasury -n vnet-treasury
   az network nsg delete -g rg-treasury -n nsg-treasury
   az resource list -g rg-treasury -o table                   # must list only pip-treasury
   ```
   If `az vm delete` leaves the NIC or disk behind, delete those by name too.
3. The temporary IP isn't needed anymore. Once `az network public-ip show -g rg-great-tomb -n
   pip-great-tomb --query ipConfiguration` is empty (detach it from anything first), run
   `az network public-ip delete -g rg-great-tomb -n pip-great-tomb`.

The production IP keeps its old name (`pip-treasury`) and group. Moving it into `rg-great-tomb`
is possible later, but Azure's docs don't promise that a move keeps the address. Only consider it
after `az resource invoke-action --action validateMoveResources` passes, and only with a backup
plan for DNS. Leaving it where it is costs nothing.
