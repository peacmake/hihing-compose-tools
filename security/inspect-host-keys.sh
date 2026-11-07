#!/bin/bash
# 맥북에서 실행: 지정한 호스트들의 SSH 키·로그인 설정·공개 포트·런타임 버전을 읽기만 해서 보여 준다.
#   bash inspect-host-keys.sh <호스트 별칭>...
# 같은 폴더의 inspect-remote.sh 를 각 호스트 홈에 올려 sudo 로 실행한다 (sudo 비밀번호를 한 번 묻는다).
here="$(cd "$(dirname "$0")" && pwd)"
[ -f "${here}/inspect-remote.sh" ] || { echo "inspect-remote.sh 가 ${here} 에 없습니다." >&2; exit 1; }
for h in "$@"; do
  echo
  echo "################ ${h}"
  ssh -G "${h}" | grep -E '^(hostname|user|port) '
  scp -q "${here}/inspect-remote.sh" "${h}:inspect-remote.sh" || { echo "복사 실패: ${h}"; continue; }
  ssh -t "${h}" 'sudo bash ~/inspect-remote.sh; rm -f ~/inspect-remote.sh'
done
