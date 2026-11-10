#!/bin/bash
# 읽기 전용: Docker 로 도는 Node 앱의 버전·위치를 정리한다. (2026-11-08)
#   sudo bash node-inventory.sh
# 디스크를 훑는 find 는 쓰지 않는다. docker inspect·컨테이너별 짧은 exec·정해진 위치의 호스트 Node 확인만 한다.
set -uo pipefail
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
HAVE_DOCKER=1
command -v docker >/dev/null || { echo "(docker 없음 — 호스트 Node 만 확인)"; HAVE_DOCKER=0; }

echo "== Node 컨테이너 (이름 | Node | 프레임워크 | 이미지 | compose 서비스)"
declare -A CF
for c in $([ "${HAVE_DOCKER}" = 1 ] && docker ps --format '{{.Names}}'); do
  n="$(timeout 5 docker exec "${c}" node -v 2>/dev/null)" || continue
  [ -n "${n}" ] || continue
  img="$(docker inspect -f '{{.Config.Image}}' "${c}")"
  svc="$(docker inspect -f '{{index .Config.Labels "com.docker.compose.service"}}' "${c}")"
  cf="$(docker inspect -f '{{index .Config.Labels "com.docker.compose.project.config_files"}}' "${c}")"
  pk="$(timeout 8 docker exec "${c}" sh -c '
    for d in "$(pwd)" /app /usr/src/app /srv/app /home/node/app; do
      [ -d "$d/node_modules" ] || continue
      for m in next express body-parser react vite; do
        f="$d/node_modules/$m/package.json"
        [ -f "$f" ] && printf "%s %s  " "$m" "$(grep -m1 "\"version\"" "$f" | grep -oE "[0-9][^\"]*")"
      done
      break
    done' 2>/dev/null)" || pk=""
  printf '%-34s | node %-9s | %-44s | %-36s | %s\n' "${c}" "${n}" "${pk}" "${img}" "${svc}"
  # 배포 때마다 이름이 바뀌는 /tmp 임시 compose 파일은 빼고 묶는다 (같은 compose 가 여러 번 나오지 않게)
  cf="$(echo "${cf}" | tr ',' '\n' | grep -v '^/tmp/' | paste -sd, -)"
  [ -n "${cf}" ] && CF["${cf}"]=1
done

echo
echo "== 호스트에 설치된 Node (컨테이너 밖: PATH·/usr/local·nvm·volta, 정해진 위치만 확인)"
for b in /usr/bin/node /usr/local/bin/node /opt/*/bin/node /home/*/.nvm/versions/node/*/bin/node /root/.nvm/versions/node/*/bin/node /home/*/.volta/tools/image/node/*/bin/node; do
  [ -x "${b}" ] || continue
  printf '%-60s %s\n' "${b}" "$("${b}" -v 2>/dev/null)"
done
echo "-- 호스트 Node 로 실행 중인 프로세스"
for p in /proc/[0-9]*; do
  e="$(readlink "${p}/exe" 2>/dev/null)" || continue
  case "${e}" in */node|*/node-*) ;; *) continue ;; esac
  # 컨테이너 안 프로세스는 위에서 다뤘으므로 제외 (cgroup 에 docker/containerd 가 있으면 컨테이너)
  grep -qE 'docker|containerd|kubepods' "${p}/cgroup" 2>/dev/null && continue
  printf '%-8s %-10s %s\n' "${p#/proc/}" "$(stat -c %U "${p}")" "$(tr '\0' ' ' < "${p}/cmdline" | cut -c1-120)"
done

echo
echo "== compose 파일별 build / image 정의 (Dockerfile 위치 추적용)"
for f in "${!CF[@]}"; do
  echo "-- ${f}"
  for part in ${f//,/ }; do
    case "${part}" in /tmp/*) continue ;; esac
    [ -f "${part}" ] || continue
    grep -nE '^  [A-Za-z0-9_-]+:[[:space:]]*$|build:|context:|dockerfile:|[[:space:]]image:' "${part}" | head -80 | sed 's/^/   /'
  done
done
