#!/usr/bin/env bash
# Restore test: decrypts a Pandora file in memory (/dev/shm) and compares every file with the one on
# the host. Prints names only. SSH must be open.
#
#   scripts/pandora-verify.sh <file.tar.age> <identity-file> <user@host>
set -euo pipefail

[ $# = 3 ] || { echo "usage: $0 <file.tar.age> <identity-file> <user@host>" >&2; exit 2; }
archive=$1 identity=$2 target=$3
here=$(cd "$(dirname "$0")" && pwd)

dir=$(mktemp -d /dev/shm/pandora.XXXXXX)
trap 'rm -rf "$dir"' EXIT
if [ -n "${PANDORA_AGE:-}" ]; then age=("$PANDORA_AGE"); else age=("$here/pandora-age.sh" age); fi
"${age[@]}" -d -i "$identity" "$archive" | tar -xf - -C "$dir" \
  || { echo "pandora-verify: cannot decrypt or unpack (wrong key?)" >&2; exit 1; }

host=$(ssh "$target" "sudo /usr/bin/python3 /usr/local/lib/nazarick/pandora.py checksums") \
  || { echo "pandora-verify: cannot read checksums from the host" >&2; exit 1; }

HOST_SUMS=$host python3 -I - "$dir" "$here/.." <<'PY'
import hashlib, json, os, pathlib, sys
root, repo = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])
digest = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
host = dict(reversed(line.split("  ", 1)) for line in os.environ["HOST_SUMS"].splitlines())
pc = {"files/pc/main.bicepparam": repo / "infra/azure/main.bicepparam",
      "files/pc/inventory.ini": repo / "infra/ansible/inventory.ini"}
expected = {**host, **{name: digest(path) for name, path in pc.items() if path.exists()}}
manifest = {e["name"]: e["sha256"] for e in json.loads((root / "manifest.json").read_text())}
# A copy made by the daily job has no PC files: that is not a failure.
if not any(name in manifest for name in pc):
    expected = host
bad = 0
for name in sorted(set(expected) | set(manifest)):
    path = root / name
    ok = path.is_file() and digest(path) == manifest.get(name) == expected.get(name)
    bad += not ok
    print(f"{'ok  ' if ok else 'DIFF'} {name}")
if bad:
    sys.exit(f"pandora-verify: {bad} file(s) differ or are missing (changed since the backup?)")
print("pandora-verify: every file matches")
PY
