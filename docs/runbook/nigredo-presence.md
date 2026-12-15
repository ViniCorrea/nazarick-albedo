# Runbook: Nigredo presence service and MikroTik setup

Nigredo (`nigredo/`, ADR 0008) is Nazarick's shared household presence service for slots `"a"` and
`"b"`. It receives HTTPS heartbeats on `POST /_presence` through Caddy and serves derived presence
on `GET http://nigredo:8090/presence` over the `--internal` `nigredo-net` Docker bridge.

All examples below use synthetic placeholders (`example.com`, `02:00:00:00:00:01`,
`02:00:00:00:00:02`). Never commit real hostnames, MAC addresses, or tokens.

## 1. Host setup (Great Tomb)

1. Open SSH to the host (see `after-great-tomb.md`, "Opening and closing SSH").
2. Pull the updated `albedo` checkout and create/verify `nigredo-net` (`Internal=true`)
   **before** starting Gate (Gate pulls and runs `docker compose up -d` without calling
   `scripts/network.sh`):
   ```sh
   sudo -u ainz git -C /srv/nazarick/albedo pull --ff-only
   sudo -u ainz /srv/nazarick/albedo/scripts/network.sh
   ```
   Running `ansible-playbook great-tomb.yml` from `infra/ansible/` after pulling also runs
   `scripts/network.sh` idempotently.
3. Generate two **distinct** tokens and add them to `/srv/nazarick/albedo/.env` (mode `0600`):
   ```sh
   openssl rand -hex 32   # NIGREDO_INGEST_TOKEN (router -> POST /_presence only)
   openssl rand -hex 32   # NIGREDO_READ_TOKEN   (internal consumers -> GET /presence only)
   ```
   Copy `NIGREDO_READ_TOKEN` into the `.env` of any authorized internal consumer stack that joins
   `nigredo-net`, then redeploy:
   ```sh
   sudo systemctl start gate@albedo
   ```
4. Pull an updated encrypted settings backup to your PC (`rebuild-great-tomb.md`):
   ```sh
   scripts/pandora-pull.sh <folder> ainz@<prod-ip>
   ```
5. Close SSH.

## 2. Household phones (once per phone)

On each member's phone, open the Wi-Fi settings for the **home SSID only** and turn off
randomized/private MAC addressing ("Private Wi-Fi Address" on iOS; "Randomized MAC" -> "Phone MAC"
on Android). Randomized MACs stay active on all other networks. Note each phone's Wi-Fi MAC address
in uppercase (`XX:XX:XX:XX:XX:XX`).

## 3. MikroTik RouterOS v7 setup

Start from `nigredo/mikrotik-presence.rsc.example` in a local, untracked scratch copy (never inside
a git repository).

1. **Enable TLS certificate verification for Let's Encrypt:**
   - On RouterOS 7.19+:
     ```routeros
     /certificate/settings/set builtin-trust-anchors=trusted
     ```
   - On older RouterOS 7.x builds without `builtin-trust-anchors`, import Let's Encrypt
     `ISRG Root X1` into `/certificate` first.
   - Verify TLS trust from the router before installing the scheduler:
     ```routeros
     /tool/fetch mode=https check-certificate=yes url="https://example.com/_presence" output=none
     ```
     (`GET /_presence` answers `405`, which confirms TLS handshake succeeded without exposing read
     access.)
2. **Choose how the router sees Wi-Fi clients:**
   - **MikroTik is the Wi-Fi AP or CAPsMAN controller:** keep `:local useBridgeFallback false`
     (queries `/interface/wifi/registration-table`; change to
     `/interface/wireless/registration-table` only if using the legacy `wireless` package).
   - **Separate bridged Wi-Fi AP wired to a RouterOS LAN bridge:** wireless registration on the
     router is empty, so set `:local useBridgeFallback true`. In that mode the script checks
     `/interface/bridge/host`, and whenever a configured MAC has aged out of the bridge table it
     sends a single LAN ping to the MAC's bound DHCP lease IP so sleeping phones at home refresh
     their L2 bridge entry before checking again.
3. **Install the script and 30-second scheduler:**
   Replace `https://example.com/_presence`, `REPLACE_WITH_NIGREDO_INGEST_TOKEN`,
   `02:00:00:00:00:01`, and `02:00:00:00:00:02` in your local copy and apply the `/system/script`
   and `/system/scheduler` commands.

## 4. Verification and operations

- Trigger one run on the router and check that no warning appears in `/log`:
  ```routeros
  /system/script/run nigredo-presence
  /log/print where message~"nigredo"
  ```
- From outside, verify that `GET /_presence` is blocked at Caddy (`405`):
  ```sh
  curl -sS -o /dev/null -w '%{http_code}\n' https://example.com/_presence   # 405
  ```
- On the host (when SSH is open), check Nigredo health and logs (status codes only, never tokens or
  bodies):
  ```sh
  cd /srv/nazarick/albedo
  docker compose ps nigredo
  docker compose logs --tail 30 nigredo
  ```
