#!/usr/bin/env bash
# pandora-pull.sh and pandora-verify.sh with a fake ssh that stands in for the host, and a fake
# "age" that does not encrypt. No network, no server.
set -euo pipefail

cd "$(dirname "$0")/../.."
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
out=''
fail() { echo "test_pandora_pull: $*" >&2; echo "$out" >&2; exit 1; }

mkdir -p "$tmp/bin" "$tmp/repo/infra/azure" "$tmp/repo/infra/ansible" "$tmp/repo/scripts" "$tmp/copies" "$tmp/host/files/albedo"
cp scripts/pandora-pull.sh scripts/pandora-verify.sh "$tmp/repo/scripts/"
echo "param x = 1" >"$tmp/repo/infra/azure/main.bicepparam"
echo "[great_tomb]" >"$tmp/repo/infra/ansible/inventory.ini"
echo "synthetic-secret" >"$tmp/host/files/albedo/.env"

cat >"$tmp/bin/ssh" <<'FAKE'
#!/usr/bin/env bash
cmd=${*: -1}
case $cmd in
  *"pack --extra-stdin"*)
    mkdir -p "$FAKE/pc/files/pc"
    tar -xf - -C "$FAKE/pc/files/pc"
    echo PARTIAL-OUTPUT
    [ -z "${SSH_BROKEN:-}" ] || exit 255
    cp -r "$FAKE/host/files/." "$FAKE/pc/files/"
    (cd "$FAKE/pc" && python3 -c '
import hashlib, json, pathlib
files = sorted(p for p in pathlib.Path("files").rglob("*") if p.is_file())
json.dump([{"name": str(p), "sha256": hashlib.sha256(p.read_bytes()).hexdigest()} for p in files], open("manifest.json", "w"))
' && tar -cf "$FAKE/archive.tar" manifest.json files)
    ;;
  *status*) echo "last successful upload: never" ;;
  *checksums*) cd "$FAKE/host" && find files -type f -exec sha256sum {} + ;;
  *) exit 1 ;;
esac
# The real host streams the archive; here the test swaps it in after the pull.
FAKE
printf '#!/bin/sh\n# age -d -i <identity> <file>\nexec cat "$4"\n' >"$tmp/bin/age"
chmod +x "$tmp/bin/ssh" "$tmp/bin/age"

export FAKE=$tmp PANDORA_AGE=$tmp/bin/age PATH="$tmp/bin:$PATH"
pull() { "$tmp/repo/scripts/pandora-pull.sh" "$tmp/copies" ainz@example.com 2>&1; }

if out=$(SSH_BROKEN=1 pull); then fail "a failing ssh must exit non-zero"; fi
[ -z "$(ls -A "$tmp/copies")" ] || fail "a failed pull left a file behind"

out=$(pull) || fail "pull failed"
[ "$(ls -A "$tmp/copies" | wc -l)" = 1 ] || fail "expected exactly one saved file"
saved=$(ls "$tmp/copies"/pandora-*.tar.age) || fail "unexpected file name"
[ "$(stat -c %a "$saved")" = 600 ] || fail "the saved file must be private"
grep -q 'last successful upload' <<<"$out" || fail "the pull must show the daily upload status"
cmp -s "$tmp/pc/files/pc/inventory.ini" "$tmp/repo/infra/ansible/inventory.ini" || fail "PC files were not sent"

verify() { "$tmp/repo/scripts/pandora-verify.sh" "$tmp/archive.tar" /dev/null ainz@example.com 2>&1; }
before=$(ls /dev/shm)
out=$(verify) || fail "verify of a good archive failed"
grep -q 'files/albedo/.env' <<<"$out" || fail "verify must name the files"
! grep -q synthetic-secret <<<"$out" || fail "verify printed file contents"
[ "$(ls /dev/shm)" = "$before" ] || fail "verify left decrypted files behind"
echo changed >>"$tmp/host/files/albedo/.env"
if out=$(verify); then fail "a file that differs from the host must fail"; fi
echo new >"$tmp/host/files/albedo/only-on-host"
if out=$(verify); then fail "a file missing from the archive must fail"; fi
[ "$(ls /dev/shm)" = "$before" ] || fail "a failed verify left decrypted files behind"

echo "test_pandora_pull: ok"
