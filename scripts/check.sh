#!/usr/bin/env bash
# Fast static checks (no stack is started): compose shape, Caddyfile syntax, shell syntax and a
# scan of tracked files for data that must never be committed. Run before every commit.
set -euo pipefail

cd "$(dirname "$0")/.."
fail() { echo "check: $*" >&2; exit 1; }

# Synthetic values only: enough for `docker compose config` and `caddy validate` to resolve.
export TREASURY_SITE_ADDRESS=albedo-check.invalid

echo "== compose: only Caddy, hardened, publishes ports (TCP 80, 443); one network"
docker compose -f compose.yml config --format json | python3 -c '
import json, sys
cfg = json.load(sys.stdin)
services = cfg["services"]
assert set(services) == {"caddy"}, sorted(services)
published = sorted((p["published"], p.get("protocol", "tcp")) for p in services["caddy"].get("ports") or [])
assert published == [("443", "tcp"), ("80", "tcp")], published
for name, svc in services.items():
    assert list(svc["networks"]) == ["nazarick-net"], (name, svc["networks"])
    assert svc.get("read_only") is True, f"{name} is not read_only"
    assert svc.get("cap_drop") == ["ALL"], f"{name} does not drop all capabilities"
    assert "no-new-privileges:true" in svc.get("security_opt", []), f"{name} lacks no-new-privileges"
assert cfg["networks"]["nazarick-net"].get("external") is True, "nazarick-net must be external"
assert services["caddy"]["networks"]["nazarick-net"]["ipv4_address"], "caddy needs a fixed address"
'

echo "== Caddyfile validates"
docker run --rm -e TREASURY_SITE_ADDRESS -v "$PWD/Caddyfile:/etc/caddy/Caddyfile:ro" \
  caddy:2.11.4@sha256:0c994536bddb66445885237f1a5dcc1916bccea922661c76b4e9fc24061f9b52 \
  caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile >/dev/null 2>&1 \
  || fail "caddy validate failed"

echo "== host tools: gate, message and pandora unit tests"
python3 -m unittest discover -s host/tests >/dev/null 2>&1 || fail "host/tests failed (run: python3 -m unittest discover -s host/tests -v)"

echo "== the Gate contract is tracked by git (not swallowed by an ignore rule)"
if git check-ignore -q .nazarick/gate.env; then fail ".nazarick/gate.env is gitignored: Gate would find no contract on the host"; fi

echo "== every project contract parses"
python3 - <<'PY2'
import importlib.util, pathlib, sys
spec = importlib.util.spec_from_file_location("gate", "host/gate.py")
gate = importlib.util.module_from_spec(spec); sys.modules["gate"] = gate; spec.loader.exec_module(gate)
gate.parse_contract(pathlib.Path(".nazarick/gate.env").read_text())
PY2

if command -v ansible-playbook >/dev/null 2>&1; then
  echo "== ansible playbook syntax"
  (cd infra/ansible && ansible-playbook -i inventory.ini.example --syntax-check great-tomb.yml >/dev/null) \
    || fail "infra/ansible/great-tomb.yml does not parse"
fi

echo "== shell scripts parse"
for f in scripts/*.sh; do bash -n "$f" || fail "$f does not parse"; done

echo "== pandora PC scripts"
scripts/tests/test_pandora_pull.sh >/dev/null 2>&1 || fail "scripts/tests/test_pandora_pull.sh failed (run it to see why)"

echo "== tracked files hold no real data"
# Phone numbers (10+ digits in a row), OpenRouter/OpenAI/Anthropic keys, private keys, CPF/CNPJ
# shapes.
files=$(git ls-files --cached --others --exclude-standard)
if [ -n "$files" ]; then
  # shellcheck disable=SC2086
  if hits=$(grep -nE '(^|[^0-9a-f])[0-9]{10,}([^0-9a-f]|$)|sk-(or|ant|proj)-[A-Za-z0-9_-]{8,}|BEGIN [A-Z ]*PRIVATE KEY|[0-9]{3}\.[0-9]{3}\.[0-9]{3}-[0-9]{2}|[0-9]{2}\.[0-9]{3}\.[0-9]{3}/[0-9]{4}-[0-9]{2}' $files \
      | grep -v -e 'sha256:' -e '5511900000000' -e '5511900000001'); then
    echo "$hits" >&2
    fail "possible real data in tracked files (use synthetic placeholders)"
  fi
fi

echo "check: ok"
