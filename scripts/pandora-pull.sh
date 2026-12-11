#!/usr/bin/env bash
# Saves a fresh encrypted copy of the host's settings (Pandora, ADR 0006) on this PC, adding the
# two gitignored files only this PC has. SSH must be open (docs/runbook/after-great-tomb.md).
#
#   scripts/pandora-pull.sh <folder> <user@host>
set -euo pipefail

[ $# = 2 ] || { echo "usage: $0 <folder> <user@host>" >&2; exit 2; }
folder=$1 target=$2
repo=$(cd "$(dirname "$0")/.." && pwd)
for file in infra/azure/main.bicepparam infra/ansible/inventory.ini; do
  [ -s "$repo/$file" ] || { echo "pandora-pull: $file is missing in this clone" >&2; exit 1; }
done
[ -d "$folder" ] || { echo "pandora-pull: $folder is not a folder" >&2; exit 1; }

pandora='/usr/bin/python3 /usr/local/lib/nazarick/pandora.py'
umask 077
saved=$folder/pandora-$(date -u +%Y%m%dT%H%M%SZ).tar.age
trap 'rm -f "$saved.partial"' EXIT

tar -cf - -C "$repo/infra/azure" main.bicepparam -C "$repo/infra/ansible" inventory.ini \
  | ssh "$target" "sudo bash -c 'set -a; . /etc/nazarick/pandora.env; exec $pandora pack --extra-stdin'" \
  >"$saved.partial" || { echo "pandora-pull: failed; nothing was saved" >&2; exit 1; }
[ -s "$saved.partial" ] || { echo "pandora-pull: the host sent nothing" >&2; exit 1; }
mv "$saved.partial" "$saved"

echo "saved $saved"
ssh "$target" "sudo $pandora status"
