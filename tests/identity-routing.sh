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
if "$root/bin/dcr" hihing-user-identity extra 2>/dev/null; then exit 1; fi
echo 'PASS wait for old workers, reject stale generation, disallow multi-target replacement'

sample=$(printf 'compare results match\033[0m\ncompare auth-requests mismatch\033[0m\ncompare token-requests unavailable\n' | count_comparisons)
[[ $sample == 'retired replica comparisons: match=1 unavailable=1 mismatch=1' ]]
echo 'PASS ANSI-safe comparison counts'
