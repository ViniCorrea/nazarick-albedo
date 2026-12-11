#!/usr/bin/env bash
# Runs the pinned age release (post-quantum keys need >= 1.3), downloading it once.
#
#   scripts/pandora-age.sh age-keygen -pq -o <identity-file>
#   scripts/pandora-age.sh age -d -i <identity-file> <file>
set -euo pipefail

version=1.4.0
case "$(uname -m)" in
  x86_64) arch=amd64 sha=63d2f666efd5456eff86c956449ecb322f2b6eb6c5a5af4714ebb318650867cd ;;
  aarch64 | arm64) arch=arm64 sha=2d6f8a8c3eb30f365103993601a71fce71e57eeccf6a4c43c42192f899eab436 ;;
  *) echo "pandora-age: unsupported architecture" >&2; exit 1 ;;
esac
case "${1:-}" in age | age-keygen) tool=$1; shift ;; *) echo "usage: $0 age|age-keygen args..." >&2; exit 2 ;; esac

dir=${XDG_CACHE_HOME:-$HOME/.cache}/nazarick/age-$version
if [ ! -x "$dir/$tool" ]; then
  tmp=$(mktemp -d)
  trap 'rm -rf "$tmp"' EXIT
  curl -fsSL -o "$tmp/age.tgz" \
    "https://github.com/FiloSottile/age/releases/download/v$version/age-v$version-linux-$arch.tar.gz"
  echo "$sha  $tmp/age.tgz" | sha256sum -c --quiet -
  mkdir -p "$dir"
  tar -xzf "$tmp/age.tgz" -C "$dir" --strip-components=1 age/age age/age-keygen
fi
exec "$dir/$tool" "$@"
