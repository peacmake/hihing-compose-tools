#!/bin/bash
# hihing-gw 의 api·web 컨테이너를 Node 22.23.4 이미지로 바꾼다. 앱 파일은 이전 이미지와 같다. (Node2Shell 대응, 2026-11-08)
#   sudo bash gw-node22-swap.sh            # 교체 + Dockerfile 의 FROM node:20-alpine 을 22.23.4 로 고침(백업 남김)
#   sudo bash gw-node22-swap.sh rollback   # 이전 이미지(:pre-node22)로 되돌림 (Dockerfile 은 건드리지 않음)
# 미리 준비된 이미지: hihing-gw-api:node22, hihing-gw-web:node22 (이전 것은 :pre-node22)
set -euo pipefail
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
D=/home/hihing-gw
MODE="${1:-swap}"
cd "${D}"
if docker compose version >/dev/null 2>&1; then DC=(docker compose); else DC=(docker-compose); fi

imgs="$("${DC[@]}" config --images)"
for i in hihing-gw-api hihing-gw-web; do
  echo "${imgs}" | grep -qx "${i}" || { echo "compose 의 이미지 이름이 예상(${i})과 다릅니다. 멈춥니다:" >&2; echo "${imgs}" >&2; exit 1; }
done

case "${MODE}" in
  swap) tag=node22 ;;
  rollback) tag=pre-node22 ;;
  *) echo "사용법: sudo bash $0 [rollback]" >&2; exit 1 ;;
esac
for s in api web; do
  docker image inspect "hihing-gw-${s}:${tag}" >/dev/null
  docker tag "hihing-gw-${s}:${tag}" "hihing-gw-${s}:latest"
  echo "hihing-gw-${s}:latest ← :${tag}"
done

echo "== 컨테이너 교체 (빌드 없음, 다른 서비스는 건드리지 않음)"
"${DC[@]}" up -d --no-build --no-deps api web
sleep 15
for c in hihing-gw-api hihing-gw-web; do
  printf '%-15s %s  node %s\n' "${c}" "$(docker inspect -f '{{.State.Status}} restarts={{.RestartCount}}' "${c}")" "$(docker exec "${c}" node -v 2>&1)"
done
printf 'web  http://127.0.0.1:8080/     %s\n' "$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 http://127.0.0.1:8080/ || true)"
printf 'api  http://127.0.0.1:3001/     %s\n' "$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 http://127.0.0.1:3001/ || true)"
echo "== api 최근 로그 중 오류 줄"
docker logs --since 1m hihing-gw-api 2>&1 | grep -iE 'error|fatal|exception' | tail -5 || echo "(없음)"

if [ "${MODE}" = swap ]; then
  echo "== Dockerfile 의 FROM node:20-alpine → node:22.23.4-alpine (다음 빌드 때 Node 20 으로 돌아가지 않게)"
  mapfile -t files < <(find "${D}" -maxdepth 3 -name 'Dockerfile*' -not -path '*/node_modules/*' -not -name '*.bak-*' -type f -exec grep -l 'node:20' {} + 2>/dev/null || true)
  if [ "${#files[@]}" -eq 0 ]; then echo "(node:20 을 쓰는 Dockerfile 없음)"; fi
  for f in "${files[@]}"; do
    bk="${f}.bak-$(date +%Y%m%d%H%M%S)"
    cp -p "${f}" "${bk}"
    sed -i -E 's#^(FROM[[:space:]]+)node:20-alpine#\1node:22.23.4-alpine#' "${f}"
    echo "-- ${f} (백업 ${bk})"
    diff "${bk}" "${f}" || true
    grep -n 'node:20' "${f}" && echo "   ↑ 자동으로 바꾸지 않은 node:20 이 남아 있습니다. 직접 확인하세요." || true
  done
fi
echo "되돌리기: sudo bash $0 rollback"
