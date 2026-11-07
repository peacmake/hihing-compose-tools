#!/bin/bash
# 운영서버에 배포 게이트(1단계)를 설치한다. root 로 실행:
#   sudo bash /home/hihing/deploy-gate-install/install-deploy-gate.sh
#
# 하는 일
#   - 계정 hihing-deploy(배포), hihing-tunnel(포트포워딩) 생성. 비밀번호 로그인 불가, docker 그룹 아님
#   - /usr/local/sbin/hihing-deploy-gate, hihing-deploy-root 설치
#   - /etc/sudoers.d/hihing-deploy: hihing-deploy 가 hihing-deploy-root 하나만 root 로 실행
#   - 두 계정의 authorized_keys 에 스테이징 키 등록 (스테이징 공인 IP 에서만, 기능 제한)
#   - /srv/hihing-deploy/incoming 업로드 디렉터리
#
# 하지 않는 일
#   - 기존 hsmaster 접속, sshd_config, 방화벽은 그대로 둔다 (dp-* 전환 검증 뒤 별도 단계)
#
# 여러 번 실행해도 같은 결과가 된다.
set -euo pipefail

SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
STAGING_IP="211.181.47.202"
# 127.0.0.1:54327 = 운영 구 스택 Postgres (스테이징 pgAdmin 이 터널로 접속, 2026-11-07 추가)
TUNNEL_PERMIT=(127.0.0.1:63796 127.0.0.1:54327 10.2.0.186:54327 10.2.0.186:63797)

say() { printf '[install-deploy-gate] %s\n' "$*"; }
die() { say "오류: $*" >&2; exit 1; }

[ "$(id -u)" = 0 ] || die "root 로 실행하세요 (sudo bash $0)."
for f in hihing-deploy-gate hihing-deploy-root deploy.pub tunnel.pub; do
  [ -f "${SRC_DIR}/${f}" ] || die "${SRC_DIR}/${f} 가 없습니다."
done
[ -x /usr/bin/rrsync ] || die "/usr/bin/rrsync 가 없습니다 (apt install rsync)."
id hsmaster >/dev/null 2>&1 || die "hsmaster 계정이 없습니다."
[ -d /home/hihing/NEW ] || die "/home/hihing/NEW 가 없습니다."

bash -n "${SRC_DIR}/hihing-deploy-gate" && bash -n "${SRC_DIR}/hihing-deploy-root" \
  || die "스크립트 문법 오류"

# 1) 계정
make_user() {
  local name="$1" shell="$2"
  if ! id "${name}" >/dev/null 2>&1; then
    useradd --system --create-home --home-dir "/home/${name}" --shell "${shell}" "${name}"
    say "계정 생성: ${name}"
  else
    usermod --shell "${shell}" "${name}"
    say "계정 있음: ${name}"
  fi
  passwd -l "${name}" >/dev/null
  # docker 그룹 등 추가 그룹이 붙어 있으면 뗀다.
  usermod -G "" "${name}"
}
make_user hihing-deploy /bin/bash
make_user hihing-tunnel /usr/sbin/nologin

# 2) 스크립트
install -o root -g root -m 0755 "${SRC_DIR}/hihing-deploy-gate" /usr/local/sbin/hihing-deploy-gate
install -o root -g root -m 0700 "${SRC_DIR}/hihing-deploy-root" /usr/local/sbin/hihing-deploy-root
say "게이트 설치: /usr/local/sbin/hihing-deploy-gate, hihing-deploy-root"

# 3) sudoers
tmp="$(mktemp)"
cat > "${tmp}" <<'EOF'
# hihing 배포 게이트: hihing-deploy 는 이 스크립트 하나만 root 로 실행할 수 있다.
Defaults:hihing-deploy !requiretty, env_reset
hihing-deploy ALL=(root) NOPASSWD: /usr/local/sbin/hihing-deploy-root
EOF
visudo -cf "${tmp}" >/dev/null || { rm -f "${tmp}"; die "sudoers 검증 실패"; }
install -o root -g root -m 0440 "${tmp}" /etc/sudoers.d/hihing-deploy
rm -f "${tmp}"
say "sudoers 설치: /etc/sudoers.d/hihing-deploy"

# 4) 업로드 디렉터리
install -d -o root -g root -m 0755 /srv/hihing-deploy
install -d -o hihing-deploy -g hihing-deploy -m 0750 /srv/hihing-deploy/incoming

# 5) authorized_keys
write_keys() {
  local user="$1" line="$2"
  local dir="/home/${user}/.ssh"
  install -d -o "${user}" -g "${user}" -m 0700 "${dir}"
  printf '%s\n' "${line}" > "${dir}/authorized_keys"
  chown "${user}:${user}" "${dir}/authorized_keys"
  chmod 0600 "${dir}/authorized_keys"
}
deploy_pub="$(tr -d '\r\n' < "${SRC_DIR}/deploy.pub")"
tunnel_pub="$(tr -d '\r\n' < "${SRC_DIR}/tunnel.pub")"
[[ "${deploy_pub}" == ssh-ed25519\ * && "${tunnel_pub}" == ssh-ed25519\ * ]] || die "공개키 형식이 이상합니다."

write_keys hihing-deploy \
  "restrict,from=\"${STAGING_IP}\",command=\"/usr/local/sbin/hihing-deploy-gate\" ${deploy_pub}"

permits=""
for p in "${TUNNEL_PERMIT[@]}"; do permits+=",permitopen=\"${p}\""; done
write_keys hihing-tunnel \
  "restrict,port-forwarding${permits},from=\"${STAGING_IP}\",command=\"/usr/sbin/nologin\" ${tunnel_pub}"
say "authorized_keys 등록 (from=${STAGING_IP})"

# 6) sshd 가 이 계정들을 막고 있지 않은지 확인 (AllowUsers/AllowGroups)
if sshd -T 2>/dev/null | grep -qiE '^(allowusers|allowgroups) '; then
  say "주의: sshd 에 AllowUsers/AllowGroups 가 있습니다. hihing-deploy, hihing-tunnel 을 추가해야 접속됩니다."
fi

# 7) 자체 점검 (실제 배포 동작은 하지 않음)
say "자체 점검"
runuser -u hihing-deploy -- env SSH_ORIGINAL_COMMAND="ping" SSH_CLIENT="127.0.0.1 0 22" /usr/local/sbin/hihing-deploy-gate
runuser -u hihing-deploy -- env SSH_ORIGINAL_COMMAND="lock-sha platform" SSH_CLIENT="127.0.0.1 0 22" /usr/local/sbin/hihing-deploy-gate >/dev/null \
  && say "  lock-sha platform: ok"
if runuser -u hihing-deploy -- env SSH_ORIGINAL_COMMAND="id; cat /etc/shadow" SSH_CLIENT="127.0.0.1 0 22" /usr/local/sbin/hihing-deploy-gate 2>/dev/null; then
  die "게이트가 임의 명령을 막지 못했습니다."
else
  say "  임의 명령 거부: ok"
fi
if runuser -u hihing-deploy -- docker ps >/dev/null 2>&1; then
  die "hihing-deploy 가 docker 에 직접 접근할 수 있습니다."
else
  say "  docker 직접 접근 불가: ok"
fi

say "완료. 스테이징에서 'ssh hihing-prod-deploy ping' 으로 확인하세요."
