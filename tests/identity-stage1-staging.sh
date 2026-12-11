#!/usr/bin/env bash
# Staging only. Run the deployed listeners and release against the synthetic provider.
set -euo pipefail
umask 077
[[ $HOME == /home/hsmaster && $(id -un) == hsmaster && $(<"$HOME/.hihing-deploy-profile") == hs ]]
state=$HOME/.local/state/hihing-identity-staging
exec 9>"$state/deploy.lock"
flock -n 9
net=hihing-user-identity-staging
[[ $(docker network inspect -f '{{.Internal}} {{index .Labels "kr.co.hihing.identity-staging"}}' "$net") == 'true 1' ]]
svc=hihing-user-identity-bridge
platform=$HOME/hihing-platform-api
release=$(<"$platform/.nest-release")
[[ $release =~ ^[0-9]+-[0-9]+$ ]]
for repo in "$platform" "$HOME/market_backend"; do
  [[ $(git -C "$repo" branch --show-current) == master && -z $(git -C "$repo" status --porcelain) ]]
  [[ $(git -C "$repo" rev-parse HEAD) == "$(git -C "$repo" rev-parse origin/master)" ]]
done
for i in 1 2; do
  [[ $(docker inspect -f '{{.State.Health.Status}} {{index .Config.Labels "kr.co.hihing.commit"}}' "$svc-$i") == "healthy $(git -C ~/market_backend rev-parse HEAD)" ]]
  [[ $(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/run/identity-phase"}}{{.Source}} {{.RW}}{{end}}{{end}}' "$svc-$i") == "$state/phase false" ]]
done
cmp -s "$state/phase/stage" <(printf '0\n')
baseline() { docker inspect -f '{{.Id}} {{.State.StartedAt}} {{.RestartCount}} {{.State.Health.Status}}' market_backend "$svc-1" "$svc-2" hihing-user-identity-{1,2}; }
before=$(baseline)
work=$(mktemp -d)
runner=''
phase() {
  printf '%s\n' "$1" > "$state/phase/.test-$$"
  chmod 644 "$state/phase/.test-$$"
  mv -f "$state/phase/.test-$$" "$state/phase/stage"
}
cleanup() {
  phase 0
  if [[ -n $runner ]]; then docker rm -f "$runner" >/dev/null; fi
  rm -f "$work/parallel.cjs" "$work/rehearse.cjs"
  rmdir "$work"
}
trap cleanup EXIT
chmod 755 "$work"
sed "s/,isAdult:'Y'//g" "$platform/services/hihing-user-identity/test/rehearse.cjs" > "$work/rehearse.cjs"
cp "$(dirname "$0")/identity-stage1.cjs" "$work/parallel.cjs"
start=$(date -u +%Y-%m-%dT%H:%M:%S.%NZ)
runner=$(docker run -d --network "$net" --network-alias mobile-ok-fixture \
  --read-only --tmpfs /tmp:rw,nosuid,nodev,size=64m --cap-drop ALL --security-opt no-new-privileges \
  --user "$(id -u):$(id -g)" -v "$state/BRIDGE_SECRET:/run/pilot-secret:ro" \
  -v hihing-identity-synthetic-v1:/synthetic:ro -v "$work:/checks:ro" \
  -v "$platform/.nest-releases/$release:/platform/release:ro" -v "$platform/node_modules:/platform/node_modules:ro" \
  --entrypoint sh "$(docker inspect -f '{{.Image}}' "$svc-1")" -ec '
    mkdir /tmp/check
    cp /synthetic/synthetic.* /tmp/check/
    exec node /checks/rehearse.cjs /platform/release /app /tmp/check parallel')
for stage in 1 0; do
  for attempt in {1..150}; do
    if docker logs "$runner" 2>&1 | grep -qx "READY stage $stage"; then break; fi
    [[ $(docker inspect -f '{{.State.Running}}' "$runner") == true ]] || { docker logs "$runner"; exit 1; }
    sleep .2
  done
  docker logs "$runner" 2>&1 | grep -qx "READY stage $stage"
  phase "$stage"
  for i in 1 2; do
    docker exec "$svc-$i" node -e "fetch('http://127.0.0.1:8080/health').then(r=>r.json()).then(j=>{if(j.stage!=='$stage')process.exit(1)})"
  done
  echo "PASS both live Bridge workers selected stage $stage"
  docker exec "$runner" touch "/tmp/stage-$stage"
done
result=$(timeout 90 docker wait "$runner")
docker logs "$runner"
[[ $result == 0 && $(baseline) == "$before" ]]
logs=$(for i in 1 2; do docker logs --since "$start" "$svc-$i" 2>&1; done)
if grep -Eq 'unavailable|mismatch|rejected|01000000000|fixture-ci|fixture-di|합성데이터|19990101' <<< "$logs"; then exit 1; fi
for op in token-requests auth-requests verification-requests results; do
  n=3
  if [[ $op == verification-requests ]]; then n=6; fi
  [[ $(grep -c "Mobile-OK compare $op match" <<< "$logs") == "$n" ]]
  [[ $(grep -c "Mobile-OK stage1 $op ok" <<< "$logs") == "$n" ]]
done
[[ $(grep -c 'Mobile-OK stage1 sms accepted' <<< "$logs") == 3 ]]
echo 'PASS stage 0 comparisons and authoritative stage 1 operations, missing isAdult, no fixture identifiers, unchanged replicas'
