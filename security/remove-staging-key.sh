#!/bin/bash
# 게이트 3단계 (2026-11-07): 운영에서 스테이징 hsmaster 키(hsmaster@hihing-dev-server)를 지운다.
# 이후 스테이징 → 운영은 hihing-prod-deploy(배포 게이트)와 hihing-prod-tunnel(포워딩 전용)만 가능.
# 맥북 등 다른 키는 그대로 둔다.   실행: ssh -t hihing-production-api 'sudo bash ~/remove-staging-key.sh'
# 되돌리기: 출력되는 .bak 파일을 authorized_keys 로 복사
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "sudo 로 실행하세요." >&2; exit 1; }
BLOB='AAAAC3NzaC1lZDI1NTE5AAAAINvOL8hPVh7WIkpa/eEW81gav5suIY1zdMeA4VD2NWOx'
ts="$(date +%Y%m%d%H%M%S)"
for f in /home/hihing/.ssh/authorized_keys /root/.ssh/authorized_keys; do
  [ -f "${f}" ] || continue
  n="$(grep -cF "${BLOB}" "${f}" || true)"
  if [ "${n}" = 0 ]; then echo "${f}: 스테이징 키 없음"; continue; fi
  cp -p "${f}" "${f}.bak-${ts}-staging-key"
  grep -vF "${BLOB}" "${f}.bak-${ts}-staging-key" > "${f}.tmp" || true
  chown --reference="${f}" "${f}.tmp"; chmod --reference="${f}" "${f}.tmp"
  mv "${f}.tmp" "${f}"
  echo "${f}: 스테이징 키 ${n}줄 제거 (백업 ${f}.bak-${ts}-staging-key)"
  echo "  남은 키: $(awk '!/^#/ && NF {print $NF}' "${f}" | paste -sd', ')"
done
logger -t hihing-deploy -- "gate stage3: staging hsmaster key removed"
