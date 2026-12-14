#!/usr/bin/env bash
# Creates the shared nazarick-net bridge network and the internal nigredo-net presence bridge once
# per host (idempotent), or verifies that existing ones match the expected subnet and Internal=true
# isolation (ADR 0001, ADR 0008). Run before the first `docker compose up` of albedo or of a
# consumer stack. Override with NAZARICK_NET / NAZARICK_NET_SUBNET / NIGREDO_NET (keep NAZARICK_NET
# settings in sync with CADDY_IPV4 in .env and TREASURY_TRUSTED_PROXIES in treasury's deploy/.env).
set -euo pipefail

name=${NAZARICK_NET:-nazarick-net}
subnet=${NAZARICK_NET_SUBNET:-172.30.77.0/24}
nigredo_name=${NIGREDO_NET:-nigredo-net}

if docker network inspect "$name" >/dev/null 2>&1; then
  actual=$(docker network inspect "$name" --format '{{range .IPAM.Config}}{{.Subnet}}{{end}}')
  if [ "$actual" != "$subnet" ]; then
    echo "network.sh: $name exists with subnet $actual, expected $subnet" >&2
    exit 1
  fi
  echo "network.sh: $name already exists ($subnet)"
else
  docker network create --driver bridge --subnet "$subnet" "$name" >/dev/null
  echo "network.sh: created $name ($subnet)"
fi

if docker network inspect "$nigredo_name" >/dev/null 2>&1; then
  is_internal=$(docker network inspect "$nigredo_name" --format '{{.Internal}}')
  if [ "$is_internal" != "true" ]; then
    echo "network.sh: $nigredo_name exists with Internal=$is_internal, expected Internal=true" >&2
    exit 1
  fi
  echo "network.sh: $nigredo_name already exists (internal)"
else
  docker network create --driver bridge --internal "$nigredo_name" >/dev/null
  echo "network.sh: created $nigredo_name (internal)"
fi
