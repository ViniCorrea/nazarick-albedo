#!/usr/bin/env bash
# Fast static checks (no stack is started): compose shape, Caddyfile syntax, shell syntax and a
# scan of tracked files for data that must never be committed. Run before every commit.
set -euo pipefail

cd "$(dirname "$0")/.."
fail() { echo "check: $*" >&2; exit 1; }

# Synthetic values only: enough for `docker compose config` and `caddy validate` to resolve.
export TREASURY_SITE_ADDRESS=albedo-check.invalid

echo "== compose: only Caddy publishes ports (TCP 80, 443); sebas is hardened; one network"
docker compose -f compose.yml config --format json | python3 -c '
import json, sys
cfg = json.load(sys.stdin)
services = cfg["services"]
assert set(services) == {"caddy", "sebas"}, sorted(services)
published = sorted((p["published"], p.get("protocol", "tcp")) for p in services["caddy"].get("ports") or [])
assert published == [("443", "tcp"), ("80", "tcp")], published
assert not services["sebas"].get("ports"), "sebas publishes ports"
for name, svc in services.items():
    assert list(svc["networks"]) == ["nazarick-net"], (name, svc["networks"])
    assert svc.get("read_only") is True, f"{name} is not read_only"
    assert svc.get("cap_drop") == ["ALL"], f"{name} does not drop all capabilities"
    assert "no-new-privileges:true" in svc.get("security_opt", []), f"{name} lacks no-new-privileges"
assert cfg["networks"]["nazarick-net"].get("external") is True, "nazarick-net must be external"
assert services["caddy"]["networks"]["nazarick-net"]["ipv4_address"], "caddy needs a fixed address"
sebas = services["sebas"]
assert sebas["logging"]["driver"] == "none", "sebas must not write Docker logs to disk"
assert any(t.startswith("/opt/data:") or t == "/opt/data" for t in sebas["tmpfs"]), "/opt/data must be tmpfs"
assert set(sebas["cap_add"]) <= {"CHOWN", "DAC_OVERRIDE", "FOWNER", "SETUID", "SETGID"}, sebas["cap_add"]
persistent = sorted(v["target"] for v in sebas["volumes"] if v["type"] == "volume")
assert persistent == ["/opt/data/memories", "/opt/data/whatsapp/session"], persistent
binds = [v for v in sebas["volumes"] if v["type"] == "bind"]
assert all(v.get("read_only") for v in binds), "sebas bind mounts must be read-only"
env = sebas["environment"]
assert env["WHATSAPP_GROUP_POLICY"] == "disabled" and env["GATEWAY_ALLOW_ALL_USERS"] == "false", env
assert env["HERMES_DISABLE_LAZY_INSTALLS"] == "1", "runtime installs must stay disabled"
'

echo "== sebas/config.yaml: minimal toolsets, memory writes need approval"
python3 - <<'PY'
import re, pathlib
text = pathlib.Path("sebas/config.yaml").read_text()
def value(key):
    m = re.search(rf"^\s*{key}:\s*(.+?)\s*$", text, re.M)
    assert m, f"{key} missing from sebas/config.yaml"
    return m.group(1)
assert value("write_approval") == "true", "memory.write_approval must be true"
assert value("allow_lazy_installs") == "false"
assert value("redact_pii") == "true"
assert value("data_collection") == '"deny"'
assert value("response_cache") == "false"
m = re.search(r"^platform_toolsets:\s*\n\s+whatsapp:\s*\[(.*?)\]", text, re.M)
assert m, "platform_toolsets.whatsapp missing"
toolsets = {t.strip() for t in m.group(1).split(",") if t.strip()}
risky = toolsets & {"terminal", "file", "web", "search", "browser", "code_execution", "delegation",
                    "cronjob", "skills", "skills_hub", "send_message", "messaging", "image_gen",
                    "hermes-whatsapp", "hermes-cli", "all", "debugging", "safe"}
assert not risky, f"toolsets need an ADR before being enabled: {sorted(risky)}"
PY

echo "== Caddyfile validates"
docker run --rm -e TREASURY_SITE_ADDRESS -v "$PWD/Caddyfile:/etc/caddy/Caddyfile:ro" \
  caddy:2.11.4@sha256:0c994536bddb66445885237f1a5dcc1916bccea922661c76b4e9fc24061f9b52 \
  caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile >/dev/null 2>&1 \
  || fail "caddy validate failed"

echo "== host tools: gate and message unit tests"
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
for f in scripts/*.sh sebas/seed.sh; do bash -n "$f" || fail "$f does not parse"; done

echo "== tracked files hold no real data"
# Phone numbers (10+ digits in a row), OpenRouter/OpenAI/Anthropic keys, private keys, CPF/CNPJ
# shapes. Lockfile integrity hashes are base64 and excluded by path.
files=$(git ls-files --cached --others --exclude-standard | grep -v -e '^sebas/whatsapp-bridge/package-lock.json$' || true)
if [ -n "$files" ]; then
  # shellcheck disable=SC2086
  if hits=$(grep -nE '(^|[^0-9a-f])[0-9]{10,}([^0-9a-f]|$)|sk-(or|ant|proj)-[A-Za-z0-9_-]{8,}|BEGIN [A-Z ]*PRIVATE KEY|[0-9]{3}\.[0-9]{3}\.[0-9]{3}-[0-9]{2}|[0-9]{2}\.[0-9]{3}\.[0-9]{3}/[0-9]{4}-[0-9]{2}' $files \
      | grep -v -e 'sha256:' -e '5511900000000' -e '5511900000001'); then
    echo "$hits" >&2
    fail "possible real data in tracked files (use synthetic placeholders)"
  fi
fi

echo "check: ok"
