#!/usr/bin/env bash
# Builds and starts the albedo stack with the smoke overrides on a throwaway network, with a stub
# in place of treasury-server, checks it, and tears everything down. Synthetic values only; does
# not touch the real nazarick-net or any production volume. Exits non-zero on any failure.
set -euo pipefail

cd "$(dirname "$0")/.."
PROJECT=albedo-smoke
NET=albedo-smoke-net
SUBNET=172.30.99.0/24
CADDY_IP=172.30.99.10

tmp=$(mktemp -d)
# A synthetic webhook secret: the Caddy log check below must never find it.
hook_secret=$(head -c 24 /dev/urandom | od -An -tx1 | tr -d ' \n')
# A synthetic deploy token, and a Message upstream where nothing listens (so Caddy answers 502).
deploy_token=$(head -c 24 /dev/urandom | od -An -tx1 | tr -d ' \n')
printf 'TREASURY_SITE_ADDRESS=:8080\nNAZARICK_NET=%s\nCADDY_IPV4=%s\nMESSAGE_UPSTREAM=127.0.0.1:9\n' \
  "$NET" "$CADDY_IP" >"$tmp/env"

dc() { docker compose -p "$PROJECT" --env-file "$tmp/env" -f compose.yml -f compose.smoke.yml "$@"; }
cleanup() {
  status=$?
  if [ "$status" -ne 0 ]; then dc logs --tail 60 caddy treasury-stub >&2 || true; fi
  dc down -v --remove-orphans >/dev/null 2>&1 || true
  docker network rm "$NET" >/dev/null 2>&1 || true
  rm -rf "$tmp"
  exit "$status"
}
trap cleanup EXIT
fail() { echo "stack-smoke: $*" >&2; exit 1; }

echo "== static checks"
scripts/check.sh >/dev/null

echo "== throwaway shared network"
NAZARICK_NET=$NET NAZARICK_NET_SUBNET=$SUBNET scripts/network.sh >/dev/null

echo "== build sebas (pinned Hermes + locked WhatsApp bridge dependencies)"
dc build sebas

echo "== start"
dc up -d --wait --wait-timeout 240

echo "== routing to treasury-server over the shared network"
[ "$(curl -fsS http://127.0.0.1:18080/)" = "stub" ] || fail "Caddy did not proxy to treasury-server"

echo "== security headers"
headers=$(curl -fsSI http://127.0.0.1:18080/ | tr -d '\r')
echo "$headers" | grep -qiFx "content-security-policy: default-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'; object-src 'none'" || fail "missing or unexpected Content-Security-Policy"
echo "$headers" | grep -qiFx 'strict-transport-security: max-age=31536000' || fail "missing Strict-Transport-Security"
echo "$headers" | grep -qiFx 'x-content-type-options: nosniff' || fail "missing X-Content-Type-Options"
echo "$headers" | grep -qiFx 'referrer-policy: no-referrer' || fail "missing Referrer-Policy"
echo "$headers" | grep -qiFx 'x-frame-options: deny' || fail "missing X-Frame-Options"
echo "$headers" | grep -qiFx 'permissions-policy: camera=(), microphone=(), geolocation=(), payment=()' || fail "missing Permissions-Policy"
if echo "$headers" | grep -qi '^server:'; then fail "Server header is not stripped"; fi

echo "== Caddy has its fixed address on the shared network"
ip=$(docker inspect "$(dc ps -q caddy)" --format "{{(index .NetworkSettings.Networks \"$NET\").IPAddress}}")
[ "$ip" = "$CADDY_IP" ] || fail "Caddy address is $ip, expected $CADDY_IP"

echo "== sebas: healthy, read-only root, RAM-only home, services run as hermes"
sebas=$(dc ps -q sebas)
[ "$(docker inspect "$sebas" --format '{{.State.Health.Status}}')" = healthy ] || fail "sebas is not healthy"
[ "$(docker inspect "$sebas" --format '{{.HostConfig.ReadonlyRootfs}}')" = true ] || fail "sebas root is writable"
dc exec -T sebas sh -c '! touch /opt/hermes/.smoke 2>/dev/null' || fail "/opt/hermes is writable"
dc exec -T sebas sh -c 'awk "\$2==\"/opt/data\"{print \$3}" /proc/mounts | grep -qx tmpfs' || fail "/opt/data is not a tmpfs"
# state.db can appear a moment after the gateway reports itself running.
for _ in $(seq 1 30); do
  dc exec -T sebas test -f /opt/data/state.db && db=1 && break
  sleep 1
done
[ "${db:-0}" = 1 ] || fail "state.db never appeared in the tmpfs home"
dc exec -T sebas sh -c 'awk "\$2==\"/opt/data/memories\"" /proc/mounts | grep -qv tmpfs' \
  || fail "memories is not on its persistent volume"
dc exec -T sebas sh -c 'ps -eo user=,args= | grep "[g]ateway run --replace" | grep -q "^hermes "' \
  || fail "the gateway does not run as the hermes user"
dc exec -T sebas sh -c 'grep -q "\"gateway_state\":\"running\"" /opt/data/gateway_state.json && ! grep -q "\"whatsapp\"" /opt/data/gateway_state.json' \
  || fail "WhatsApp started although SEBAS_WHATSAPP_ENABLED is false"
dc exec -T sebas sh -c 'test -f /opt/hermes/scripts/whatsapp-bridge/node_modules/.hermes-pkg-hash' \
  || fail "WhatsApp bridge dependencies are not baked into the image"
dc exec -T sebas sh -c 'cmp -s /etc/sebas/SOUL.md /opt/data/SOUL.md' || fail "SOUL.md was not seeded"
if dc exec -T sebas sh -c 'ls /opt/data/installs/*/plugins 2>/dev/null | grep -q .'; then
  fail "Hermes installed plugins at runtime"
fi

echo "== /_message/* reaches the Message upstream; Caddy never logs the deploy token (502)"
code=$(curl -s -o /dev/null -w '%{http_code}' -X POST -H "X-Deploy-Token: $deploy_token" http://127.0.0.1:18080/_message/treasury)
[ "$code" = 502 ] || fail "expected 502 from Caddy for /_message/treasury with no listener, got $code"
sleep 1
caddy_logs=$(dc logs --no-color caddy 2>&1)
echo "$caddy_logs" | grep -q '"uri":"/_message/treasury"' || fail "Caddy logged no /_message request (the check below would prove nothing)"
if echo "$caddy_logs" | grep -qF "$deploy_token"; then fail "Caddy logs contain the deploy token"; fi

echo "== Caddy's logs never record the webhook secret, also when treasury-server is down (502)"
dc stop treasury-stub >/dev/null
code=$(curl -s -o /dev/null -w '%{http_code}' -X POST "http://127.0.0.1:18080/hooks/pluggy/$hook_secret")
[ "$code" = 502 ] || fail "expected 502 from Caddy with treasury-server stopped, got $code"
sleep 1
caddy_logs=$(dc logs --no-color caddy 2>&1)
echo "$caddy_logs" | grep -q '/hooks/pluggy/REDACTED' || fail "Caddy logged no redacted webhook request (check the log filter)"
if echo "$caddy_logs" | grep -qF "$hook_secret"; then fail "Caddy logs contain the webhook secret"; fi

echo "stack-smoke: ok"
