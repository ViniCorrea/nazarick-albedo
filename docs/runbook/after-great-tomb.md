# Runbook: after the Great Tomb migration

What's left after the move of 2026-12-09 (ADR 0004, `great-tomb-migration.md`). Production runs
on `vm-great-tomb` with the production IP `pip-treasury`. The old `vm-treasury` is deallocated
and holds the temporary IP `pip-great-tomb`, as the rollback.

| # | Task | When | Needs |
|---|------|------|-------|
| 1 | Restore drill of a backup taken on the new host | This week | Backup identity (password manager) |
| 2 | Sebas: OpenRouter key and WhatsApp pairing | When you want Sebas | Sebas's phone, an OpenRouter account |
| 3 | Pluggy connection 1 fails with `empty_answer` | When convenient (it started before the move) | Pluggy dashboard |
| 4 | Remove the real domain from treasury's `first-deploy.md` | Any time | — |
| 5 | Decommission the old VM | From **2026-12-16**, after a week of good nightly backups | — |

Placeholders:
- `<prod-ip>` is the address of `pip-treasury` (`az network public-ip show -g rg-treasury -n
  pip-treasury --query ipAddress -o tsv`).
- `<host>` is the treasury hostname.
- `<your-ip>` is your current public IPv4 (`curl -4 https://api.ipify.org`).

Commands run on your own machine, from the albedo clone, unless a step says "on the host".

## Opening and closing SSH

Port 22 is closed on the Azure firewall. Tasks 1 and 2 need it, so open it for your IP only, and
close it when you're done.

`infra/azure/main.bicepparam` (gitignored, on your machine) must keep `existingPublicIpId`.
Without it, the deployment would put the temporary IP back on the new VM.

Open:
```sh
cd infra/azure
az deployment group what-if --resource-group rg-great-tomb \
  --parameters main.bicepparam sshAllowedCidr='<your-ip>/32'
```
The only change must be `allow-ssh` added to `nsg-great-tomb`. The NIC may show `privateIPAddress`
and `subnet.id` noise, but **never a publicIPAddress change**. Then:
```sh
az deployment group create --resource-group rg-great-tomb \
  --parameters main.bicepparam sshAllowedCidr='<your-ip>/32'
ssh ainz@<prod-ip>
```
On WSL, `az` is the Windows CLI: pass the file as `"$(wslpath -w main.bicepparam)"`.

Close: run the same `az deployment group create` without `sshAllowedCidr=...`.

Without SSH, a quick look at the host:
```sh
az vm run-command invoke -g rg-great-tomb -n vm-great-tomb --command-id RunShellScript \
  --scripts 'docker ps --format "{{.Names}} {{.Status}}"' --query "value[0].message" -o tsv
```

## 1. Restore drill (this week)

This proves the backups the new host writes can be read. Before the move, a drill had passed on
backups from the old host. Nobody has run one since, because it needs the identity, which never
leaves your password manager.

1. Open SSH, then copy the newest pair to an empty directory on your machine:
   ```sh
   mkdir -p ~/drill && cd ~/drill
   ssh ainz@<prod-ip> 'cd /srv/nazarick/treasury/deploy && docker compose exec -T backup sh -c "ls -t /backups | head -2"'
   # prints treasury-<stamp>.dump.age and treasury-<stamp>.manifest.age
   for f in dump manifest; do
     ssh ainz@<prod-ip> "cd /srv/nazarick/treasury/deploy && docker compose exec -T backup cat /backups/treasury-<stamp>.$f.age" > treasury-<stamp>.$f.age
   done
   ```
   Or take the pair from the offsite rclone remote instead, which needs no SSH.
2. Put the identity file from the password manager in the same directory as
   `treasury-backup-identity.txt`.
3. Build the backup image from your treasury clone:
   `docker build -t treasury-backup:local deploy/backup`.
4. Run the drill exactly as in treasury's `docs/runbook/first-deploy.md`, "Restore drill", from
   `~/drill`. It must end with `RESTORE OK`, and no new Docker volume may appear.
5. Delete the identity and the pair: `cd ~ && shred -u ~/drill/* && rmdir ~/drill`. Then close
   SSH.

## 2. Sebas: key and WhatsApp (when you want him)

Sebas runs and is healthy, with WhatsApp off. To bring him to life:

1. **OpenRouter:**
   - Create a dedicated API key for Sebas, separate from treasury's, with a monthly spending
     limit.
   - Under Settings → Privacy, turn on zero data retention and turn off training on your data.
     `config.yaml` also denies providers that collect data, but ZDR itself is an account setting.
2. **A number for Sebas:** use a dedicated WhatsApp number on a phone you control, not one of
   the couple's.
3. Open SSH. On the host:
   ```sh
   cd /srv/nazarick/albedo
   nano .env                      # OPENROUTER_API_KEY=<key>   (file stays 0600)
   docker compose up -d sebas
   docker compose exec -it -u hermes sebas hermes whatsapp
   ```
   - The wizard asks who may message the bot: type the couple's numbers in international format
     without `+` (for example `5511900000000`).
   - Scan the QR code with Sebas's phone: Settings → Linked Devices → Link a Device.
4. Still in `.env`:
   ```sh
   SEBAS_WHATSAPP_ENABLED=true
   SEBAS_WHATSAPP_ALLOWED_USERS=<number 1>,<number 2>
   ```
   Then `docker compose up -d sebas`, and wait for `docker compose ps sebas` to show `healthy`.
5. Test it:
   - From each allowed phone, send "Olá, Sebas". He answers in PT-BR.
   - From any other number: no answer at all. That's expected.
   - Ask him to remember something: he must ask for approval before saving
     (`memory.write_approval`).
6. Close SSH.

Don't add toolsets, MCP servers or credentials to Sebas without an ADR first: prompt injection is
the main risk (AGENTS.md). `scripts/check.sh` refuses the risky toolsets.

## 3. Pluggy connection 1: `empty_answer`

The bank connection with id 1 fails every sync, while 2–5 work. This started on the old host,
before the move.

What the error means (treasury `crates/treasury-server/src/sync.rs`): Pluggy answered with
**zero accounts** for a connection that already has accounts, or zero transactions for a window
that has some. Treasury then refuses to apply the answer, so nothing gets deleted by mistake.
The usual cause is an item at Pluggy that stopped updating. Typical reasons are a changed bank
password, consent that needs renewing, or a bank asking for MFA.

1. In the app, the home screen shows connection 1's status and error code. That tells you which
   bank it is.
2. In the Pluggy dashboard, open that bank's item and check its status and last update. If it asks
   for an update or a new login, do it there. Use the bank's own app for any MFA.
3. Queue a sync (open SSH first; on the host):
   ```sh
   cd /srv/nazarick/treasury/deploy
   docker compose exec server treasury-server sync --connection 1
   docker compose logs --since 5m server | grep '"connection":1' | grep 'sync run finished'
   ```
   Expect `"status":"ok"`.
4. If Pluggy shows the item healthy and the sync still fails, the bank really returned nothing.
   Open an issue in nazarick-treasury with the log lines: they carry counts and codes, never
   values.

## 4. Real domain in treasury's docs

`docs/runbook/first-deploy.md`, "Follow-ups" (line 296), names the real domain. In your treasury
clone, replace it with `example.com`, then commit (`docs: ...`) through a PR as usual. Git
history still holds the old text. That's fine for a private repository, but don't make the
repository public without rewriting history first.

## 5. Decommission the old VM (from 2026-12-16)

Do this only if the nightly backups from the new host were all fine that week. Check that
`last_status` starts with `ok`:
```sh
az vm run-command invoke -g rg-great-tomb -n vm-great-tomb --command-id RunShellScript \
  --scripts 'cd /srv/nazarick/treasury/deploy && docker compose exec -T backup cat /backups/last_status' \
  --query "value[0].message" -o tsv
```

Then, one resource at a time. **`rg-treasury` is never deleted**: it holds the production IP,
under the `keep-production-ip` lock.

```sh
# 1. Confirm the production IP is on the new VM before deleting anything.
az network public-ip show -g rg-treasury -n pip-treasury --query "{ip:ipAddress, nic:ipConfiguration.id}" -o tsv
#    The NIC must end in nic-great-tomb/ipConfigurations/ipconfig1. If not, STOP.

# 2. Free the temporary IP from the old NIC.
az network nic ip-config update -g rg-treasury --nic-name nic-treasury -n ipconfig1 --remove publicIpAddress

# 3. Delete the old VM. Its OS disk and NIC go with it (deleteOption), and the old database
#    with them: this is the step that can't be undone.
az vm delete -g rg-treasury -n vm-treasury --yes
az network vnet delete -g rg-treasury -n vnet-treasury
az network nsg delete -g rg-treasury -n nsg-treasury

# 4. Only the production IP may remain.
az resource list -g rg-treasury -o table
#    If a NIC or disk is left over, delete it by name (az network nic delete / az disk delete).

# 5. Delete the temporary IP (now attached to nothing).
az network public-ip show -g rg-great-tomb -n pip-great-tomb --query ipConfiguration   # must be empty
az network public-ip delete -g rg-great-tomb -n pip-great-tomb

# 6. Final check: the site still answers through the unchanged IP.
curl -sS -o /dev/null -w '%{http_code}\n' https://<host>/healthz    # 200
```

The rollback path (`great-tomb-migration.md`, "Rollback") ends with step 3. From then on, the
recovery path is the R2 backups plus the vault key, which task 1 proves.

## Day to day, for reference

- Deploys are automatic: merging to `main` triggers Message, and Gate also runs every 15
  minutes. To deploy now, on the host: `sudo systemctl start gate@treasury` (or `gate@albedo`).
  Logs: `journalctl -u gate@treasury -n 30`.
- `sebas/config.yaml` or `sebas/SOUL.md` changes reach Sebas only after
  `docker compose restart sebas`, which also wipes his conversation history, by design.
- `infra/azure/main.bicepparam` and `infra/ansible/inventory.ini` exist only on your machine.
  Keep a copy of the first one in the password manager, because it holds `existingPublicIpId`.
