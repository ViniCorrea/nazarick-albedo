#!/usr/bin/env bash
# scripts/network.sh with a fake docker CLI on PATH: verifies idempotent creation and validation of
# both nazarick-net (expected subnet) and nigredo-net (expected Internal=true).
set -euo pipefail

cd "$(dirname "$0")/../.."
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
out=''
fail() { echo "test_network: $*" >&2; echo "$out" >&2; exit 1; }

mkdir -p "$tmp/bin" "$tmp/nets"

cat >"$tmp/bin/docker" <<'FAKE'
#!/usr/bin/env bash
set -euo pipefail
[ "${1:-}" = "network" ] || exit 2
sub=${2:-}
shift 2

case "$sub" in
  inspect)
    name=${1:-}
    shift || true
    file="$FAKE_NETS/$name"
    [ -f "$file" ] || exit 1
    # shellcheck disable=SC1090
    source "$file"
    if [ "${1:-}" = "--format" ]; then
      fmt=${2:-}
      case "$fmt" in
        *'Subnet'*) printf '%s\n' "${SUBNET:-}" ;;
        *'Internal'*) printf '%s\n' "${INTERNAL:-false}" ;;
        *) exit 2 ;;
      esac
    fi
    ;;
  create)
    echo "create $*" >>"$FAKE_LOG"
    internal=false
    subnet=""
    driver=""
    name=""
    while [ "$#" -gt 0 ]; do
      case "$1" in
        --driver) driver=$2; shift 2 ;;
        --subnet) subnet=$2; shift 2 ;;
        --internal) internal=true; shift ;;
        -*) exit 2 ;;
        *) name=$1; shift ;;
      esac
    done
    [ "$driver" = "bridge" ] || exit 2
    [ -n "$name" ] || exit 2
    printf 'SUBNET=%s\nINTERNAL=%s\n' "$subnet" "$internal" >"$FAKE_NETS/$name"
    ;;
  *)
    exit 2
    ;;
esac
FAKE
chmod +x "$tmp/bin/docker"

export FAKE_NETS="$tmp/nets" FAKE_LOG="$tmp/calls.log" PATH="$tmp/bin:$PATH"
: >"$FAKE_LOG"

run_net() {
  NAZARICK_NET=test-nazarick-net \
  NAZARICK_NET_SUBNET=172.30.88.0/24 \
  NIGREDO_NET=test-nigredo-net \
  scripts/network.sh 2>&1
}

# 1. Fresh host: creates both networks with expected flags.
out=$(run_net) || fail "first run failed"
grep -q 'created test-nazarick-net' <<<"$out" || fail "did not report creating nazarick-net"
grep -q 'created test-nigredo-net' <<<"$out" || fail "did not report creating nigredo-net"
[ "$(wc -l <"$FAKE_LOG")" = 2 ] || fail "expected 2 docker network create calls"
grep -q -- '--internal' "$FAKE_LOG" || fail "nigredo-net must be created with --internal"

# 2. Idempotent re-run: creates nothing when both networks match.
: >"$FAKE_LOG"
out=$(run_net) || fail "second run failed"
[ ! -s "$FAKE_LOG" ] || fail "idempotent re-run called docker network create"
grep -q 'test-nazarick-net already exists' <<<"$out" || fail "missing nazarick-net exists line"
grep -q 'test-nigredo-net already exists' <<<"$out" || fail "missing nigredo-net exists line"

# 3. Existing nigredo-net that is NOT internal must fail loudly.
printf 'SUBNET=\nINTERNAL=false\n' >"$FAKE_NETS/test-nigredo-net"
if out=$(run_net); then
  fail "network.sh must fail when existing nigredo-net is not Internal=true"
fi
grep -qi 'internal' <<<"$out" || fail "error must mention internal requirement"

# 4. Existing nazarick-net with wrong subnet must fail loudly.
printf 'SUBNET=\nINTERNAL=true\n' >"$FAKE_NETS/test-nigredo-net"
printf 'SUBNET=10.0.0.0/24\nINTERNAL=false\n' >"$FAKE_NETS/test-nazarick-net"
if out=$(run_net); then
  fail "network.sh must fail when existing nazarick-net has wrong subnet"
fi

echo "test_network: ok"
