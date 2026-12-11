#!/usr/bin/env bash
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
route_dir=$work
router=isolated-test
# Exercise the exact switch function without access to a daemon or any live endpoint.
sed -n '/^count_comparisons() {/,/^for index in 1 2; do/{ /^for index in 1 2; do/!p; }' "$root/bin/dcr-identity" > "$work/switch"
source "$work/switch"
sleep() { :; }
docker() {
  case "$*" in
    'inspect -f '*) echo 1 ;;
    'container inspect '*|'exec isolated-test nginx -t '*|'kill --signal=HUP '*) return 0 ;;
    'exec isolated-test cat '*)
      echo check >> "$work/polls"
      if [[ $(wc -l < "$work/polls") -le 2 ]]; then echo '100 101'; else echo 102; fi ;;
    'exec isolated-test curl '*)
      printf 'X-Identity-Generation: %s\r\n' "$header" ;;
    *) echo "unexpected command" >&2; return 1 ;;
  esac
}
header=0123456789ab
switch_route 0123456789abcdef abcdef9876543210
[[ $(wc -l < "$work/polls") -eq 3 ]]
grep -q 'server target-abcdef987654:8080;' "$work/nginx.conf"
grep -q 'proxy_next_upstream off;' "$work/nginx.conf"
header=stale
if (switch_route 0123456789abcdef '') 2>/dev/null; then exit 1; fi
for service in hihing-user-identity hihing-user-identity-bridge; do
  if "$root/bin/dcr" "$service" extra 2>/dev/null; then exit 1; fi
done
echo 'PASS wait for old workers, reject stale generation, disallow multi-target replacement'

sample=$(printf 'compare results match\033[0m\ncompare auth-requests mismatch\033[0m\ncompare token-requests unavailable\n' | count_comparisons)
[[ $sample == 'retired replica comparisons: match=1 unavailable=1 mismatch=1' ]]
echo 'PASS ANSI-safe comparison counts'

# A matching container name alone must never turn the former Node process into Java.
sed -n '/^for slot in 1 2 router; do/,/^done$/p' "$root/bin/dcr-identity" > "$work/role"
[[ -s $work/role ]]
svc=hihing-user-identity
docker() {
  case "$*" in
    'ps '*) echo existing ;;
    *identity-service*) echo "$reported" ;;
    *identity-staging*) echo 1 ;;
    *) return 1 ;;
  esac
}
reported=hihing-user-identity-bridge
if (source "$work/role") 2>/dev/null; then exit 1; fi
reported=$svc
source "$work/role"
echo 'PASS reject name collisions across roles'
