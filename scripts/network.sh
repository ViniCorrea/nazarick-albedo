#!/usr/bin/env bash
# Creates the shared nazarick-net bridge network once per host (idempotent), or verifies that an
# existing one has the expected subnet. Run before the first `docker compose up` of albedo or of
# nazarick-treasury. Override with NAZARICK_NET / NAZARICK_NET_SUBNET (keep them in sync with
# CADDY_IPV4 in .env and TREASURY_TRUSTED_PROXIES in treasury's deploy/.env).
set -euo pipefail

name=${NAZARICK_NET:-nazarick-net}
subnet=${NAZARICK_NET_SUBNET:-172.30.77.0/24}

if docker network inspect "$name" >/dev/null 2>&1; then
  actual=$(docker network inspect "$name" --format '{{range .IPAM.Config}}{{.Subnet}}{{end}}')
  if [ "$actual" != "$subnet" ]; then
    echo "network.sh: $name exists with subnet $actual, expected $subnet" >&2
    exit 1
  fi
  echo "network.sh: $name already exists ($subnet)"
  exit 0
fi

docker network create --driver bridge --subnet "$subnet" "$name" >/dev/null
echo "network.sh: created $name ($subnet)"
