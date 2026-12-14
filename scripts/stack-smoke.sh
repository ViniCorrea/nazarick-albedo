#!/usr/bin/env bash
# Builds and starts the albedo stack with the smoke overrides on throwaway networks, with a stub in
# place of treasury-server and a real nigredo container, checks routing, network isolation,
# presence behavior and log redaction, and tears everything down. Synthetic values only; does not
# touch the real nazarick-net, nigredo-net or any production volume. Exits non-zero on any failure.
set -euo pipefail

cd "$(dirname "$0")/.."
PROJECT=albedo-smoke
NET=albedo-smoke-net
SUBNET=172.30.99.0/24
CADDY_IP=172.30.99.10
NIGREDO_NET=albedo-smoke-nigredo-net
PYTHON_IMAGE=python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7

tmp=$(mktemp -d)
# Synthetic secrets: the Caddy and Nigredo log checks below must never find any of them.
hook_secret=$(head -c 24 /dev/urandom | od -An -tx1 | tr -d ' \n')
deploy_token=$(head -c 24 /dev/urandom | od -An -tx1 | tr -d ' \n')
ingest_token=$(head -c 24 /dev/urandom | od -An -tx1 | tr -d ' \n')
read_token=$(head -c 24 /dev/urandom | od -An -tx1 | tr -d ' \n')
printf 'TREASURY_SITE_ADDRESS=:8080\nNAZARICK_NET=%s\nCADDY_IPV4=%s\nNIGREDO_NET=%s\nMESSAGE_UPSTREAM=127.0.0.1:9\nNIGREDO_INGEST_TOKEN=%s\nNIGREDO_READ_TOKEN=%s\n' \
  "$NET" "$CADDY_IP" "$NIGREDO_NET" "$ingest_token" "$read_token" >"$tmp/env"

dc() { docker compose -p "$PROJECT" --env-file "$tmp/env" -f compose.yml -f compose.smoke.yml "$@"; }
cleanup() {
  status=$?
  if [ "$status" -ne 0 ]; then dc logs --tail 60 caddy nigredo treasury-stub >&2 || true; fi
  dc down -v --remove-orphans >/dev/null 2>&1 || true
  docker network rm "$NET" "$NIGREDO_NET" >/dev/null 2>&1 || true
  rm -rf "$tmp"
  exit "$status"
}
trap cleanup EXIT
fail() { echo "stack-smoke: $*" >&2; exit 1; }

echo "== static checks"
scripts/check.sh >/dev/null

echo "== throwaway shared and internal networks"
NAZARICK_NET=$NET NAZARICK_NET_SUBNET=$SUBNET NIGREDO_NET=$NIGREDO_NET scripts/network.sh >/dev/null
[ "$(docker network inspect "$NIGREDO_NET" --format '{{.Internal}}')" = "true" ] \
  || fail "$NIGREDO_NET is not Internal=true"

echo "== build and start"
dc up -d --build --wait --wait-timeout 120

echo "== nigredo joins only internal networks (zero route to the internet)"
nigredo_nets=$(docker inspect "$(dc ps -q nigredo)" --format '{{range $k, $_ := .NetworkSettings.Networks}}{{$k}} {{end}}')
for net_name in $nigredo_nets; do
  [ "$(docker network inspect "$net_name" --format '{{.Internal}}')" = "true" ] \
    || fail "nigredo attached to non-internal network $net_name"
done
case " $nigredo_nets " in
  *" $NET "*) fail "nigredo must not join $NET" ;;
esac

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

echo "== /_presence blocks non-POST at Caddy (405), enforces token separation, and ingests POST (204)"
code=$(curl -s -o /dev/null -w '%{http_code}' -H "Authorization: Bearer $read_token" http://127.0.0.1:18080/_presence)
[ "$code" = 405 ] || fail "expected 405 for GET /_presence at Caddy, got $code"

code=$(curl -s -o /dev/null -w '%{http_code}' -X POST \
  -H "Authorization: Bearer $read_token" -H "Content-Type: application/json" \
  -d '{"present":["a"]}' http://127.0.0.1:18080/_presence)
[ "$code" = 401 ] || fail "expected 401 when sending read token to POST /_presence, got $code"

code=$(curl -s -o /dev/null -w '%{http_code}' -X POST \
  -H "Authorization: Bearer $ingest_token" -H "Content-Type: application/json" \
  -d '{"present":["a"]}' http://127.0.0.1:18080/_presence)
[ "$code" = 204 ] || fail "expected 204 from POST /_presence, got $code"

echo "== internal consumer on $NIGREDO_NET reads GET http://nigredo:8090/presence"
docker run --rm -i --network "$NIGREDO_NET" \
  --read-only --cap-drop ALL --security-opt no-new-privileges:true --user 10002:10002 \
  -e READ_TOKEN="$read_token" -e INGEST_TOKEN="$ingest_token" \
  "$PYTHON_IMAGE" python3 - <<'PY' || fail "internal GET http://nigredo:8090/presence verification failed"
import json, os, urllib.error, urllib.request

bad_req = urllib.request.Request(
    "http://nigredo:8090/presence",
    headers={"Authorization": "Bearer " + os.environ["INGEST_TOKEN"]},
)
try:
    urllib.request.urlopen(bad_req, timeout=3)
    raise SystemExit("ingest token must not be accepted on GET /presence")
except urllib.error.HTTPError as exc:
    assert exc.code == 401, f"expected 401 for ingest token on GET, got {exc.code}"

req = urllib.request.Request(
    "http://nigredo:8090/presence",
    headers={"Authorization": "Bearer " + os.environ["READ_TOKEN"]},
)
with urllib.request.urlopen(req, timeout=3) as resp:
    assert resp.status == 200, resp.status
    data = json.loads(resp.read().decode("utf-8"))
assert data == {"members": {"a": "home", "b": "unknown"}, "source": "wifi"}, data
PY

echo "== /_message/* reaches the Message upstream; Caddy never logs the deploy token (502)"
code=$(curl -s -o /dev/null -w '%{http_code}' -X POST -H "X-Deploy-Token: $deploy_token" http://127.0.0.1:18080/_message/treasury)
[ "$code" = 502 ] || fail "expected 502 from Caddy for /_message/treasury with no listener, got $code"
sleep 1
caddy_logs=$(dc logs --no-color caddy 2>&1)
echo "$caddy_logs" | grep -q '"uri":"/_message/treasury"' || fail "Caddy logged no /_message request (the check below would prove nothing)"
if echo "$caddy_logs" | grep -qF "$deploy_token"; then fail "Caddy logs contain the deploy token"; fi

echo "== Caddy and Nigredo logs never record Authorization bearer tokens, also when nigredo is down (502)"
nigredo_logs=$(dc logs --no-color nigredo 2>&1)
if echo "$nigredo_logs" | grep -qF "$ingest_token"; then fail "Nigredo logs contain the ingest token"; fi
if echo "$nigredo_logs" | grep -qF "$read_token"; then fail "Nigredo logs contain the read token"; fi

dc stop nigredo >/dev/null
code=$(curl -s -o /dev/null -w '%{http_code}' -X POST \
  -H "Authorization: Bearer $ingest_token" -H "Content-Type: application/json" \
  -d '{"present":["a"]}' http://127.0.0.1:18080/_presence)
[ "$code" = 502 ] || fail "expected 502 from Caddy with nigredo stopped, got $code"
sleep 1
caddy_logs=$(dc logs --no-color caddy 2>&1)
echo "$caddy_logs" | grep -qE '"uri":"/_?presence"' || fail "Caddy logged no /_presence error request (the check below would prove nothing)"
if echo "$caddy_logs" | grep -qF "$ingest_token"; then fail "Caddy logs contain the ingest bearer token"; fi
if echo "$caddy_logs" | grep -qF "$read_token"; then fail "Caddy logs contain the read bearer token"; fi

echo "== Caddy's logs never record the webhook secret, also when treasury-server is down (502)"
dc stop treasury-stub >/dev/null
code=$(curl -s -o /dev/null -w '%{http_code}' -X POST "http://127.0.0.1:18080/hooks/pluggy/$hook_secret")
[ "$code" = 502 ] || fail "expected 502 from Caddy with treasury-server stopped, got $code"
sleep 1
caddy_logs=$(dc logs --no-color caddy 2>&1)
echo "$caddy_logs" | grep -q '/hooks/pluggy/REDACTED' || fail "Caddy logged no redacted webhook request (check the log filter)"
if echo "$caddy_logs" | grep -qF "$hook_secret"; then fail "Caddy logs contain the webhook secret"; fi

echo "stack-smoke: ok"
