#!/bin/bash
# 컨테이너를 안전하게 지운다. (2026-11-08)
#   sudo bash remove-containers-guarded.sh <컨테이너>...
#   sudo FORCE=1 bash remove-containers-guarded.sh <컨테이너>...   # 안전장치 무시
#
# - 지우기 전에 이미지·마운트(데이터가 있는 호스트 폴더)·익명 볼륨을 보여 준다.
# - 컨테이너 안에서만 바뀐 파일(마운트 밖 데이터)이 많으면 지우지 않고 멈춘다. (FORCE=1 로 무시)
# - `docker rm` 은 -v 없이 쓰므로 마운트 폴더와 볼륨은 그대로 남는다.
# - 이미지는 지우지 않는다. 디스크를 많이 읽지 않도록 ionice·nice 로 낮은 우선순위로 확인한다.
set -uo pipefail
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
[ "$(id -u)" = 0 ] || { echo "sudo 로 실행하세요." >&2; exit 1; }
[ "$#" -gt 0 ] || { echo "usage: sudo bash $0 <컨테이너>..." >&2; exit 1; }
THRESHOLD="${THRESHOLD:-500}"

for c in "$@"; do
  echo
  echo "################ ${c}"
  if ! docker inspect "${c}" >/dev/null 2>&1; then echo "  없음 (이미 지워졌거나 이름이 다릅니다)"; continue; fi
  docker inspect -f '  이미지: {{.Config.Image}}{{println}}  상태: {{.State.Status}}  재시작 정책: {{.HostConfig.RestartPolicy.Name}}{{println}}  compose 서비스: {{index .Config.Labels "com.docker.compose.service"}} ({{index .Config.Labels "com.docker.compose.project.config_files"}})' "${c}"
  echo "  마운트(이 폴더·볼륨은 컨테이너를 지워도 남음):"
  docker inspect -f '{{range .Mounts}}    {{.Type}} {{if .Name}}{{.Name}}{{else}}{{.Source}}{{end}} -> {{.Destination}}{{println}}{{end}}' "${c}"

  # 마운트 밖에서 바뀐 파일 수 (잡음 경로 제외). 낮은 우선순위로, 30초 제한
  changed="$(ionice -c3 nice -n19 timeout 30 docker diff "${c}" 2>/dev/null \
    | grep -vE ' /(tmp|var/tmp|var/log|var/cache|run|root/\.npm|root/\.cache|home/[^/]+/\.npm|home/[^/]+/\.cache|etc/(hosts|hostname|resolv\.conf))(/|$)' \
    | wc -l)"
  echo "  컨테이너 안에서 바뀐 파일(마운트 밖, 잡음 제외): ${changed}개"
  if [ "${changed}" -gt "${THRESHOLD}" ] && [ "${FORCE:-0}" != 1 ]; then
    echo "  → ${THRESHOLD}개를 넘어 지우지 않고 멈춥니다. 컨테이너 안에만 있는 데이터가 있을 수 있습니다."
    echo "    바뀐 곳 일부:"
    ionice -c3 nice -n19 timeout 30 docker diff "${c}" 2>/dev/null | head -8 | sed 's/^/      /'
    echo "    그래도 지우려면: sudo FORCE=1 bash $0 ${c}"
    continue
  fi

  docker update --restart=no "${c}" >/dev/null 2>&1 || true
  docker stop -t 20 "${c}" >/dev/null 2>&1 || true
  if docker rm "${c}" >/dev/null 2>&1; then echo "  → 컨테이너 삭제됨"; else echo "  → 삭제 실패"; fi
done

echo
echo "== 남은 마운트 폴더 확인 (각 컨테이너의 bind 폴더)"
echo "   (위 목록의 폴더가 그대로 있어야 합니다. 예: ls -ld <폴더>)"
