#!/bin/bash
# .39 에서 sudo 로 실행한다. Claude(스테이징 192.168.1.32) 전용 임시 접속 계정을 만든다. (2026-11-08)
#   sudo bash setup-claude-ops.sh
#   ALLOW_FROM=192.168.1.32 EXPIRE_DAYS=14 sudo -E bash setup-claude-ops.sh   # 허용 IP·만료일 조정
#
# 만드는 것:
#   - 계정 claude-ops (비밀번호 없음, 키로만 로그인)
#   - 그 키는 ALLOW_FROM 의 IP 에서만 쓸 수 있고, 포트 포워딩·에이전트·X11 은 막는다 (restrict,pty)
#   - docker 그룹 (docker 명령에 필요, 사실상 root 권한이므로 만료·제거 장치를 같이 둔다)
#   - /home/peacmake 와 /home/peacmake/my-projects 읽기 권한 (이 두 폴더만, 하위 파일을 훑지 않는다)
#   - EXPIRE_DAYS 일 뒤 키를 자동으로 지우는 systemd 타이머
# 제거: sudo remove-claude-ops   (완전 삭제: sudo remove-claude-ops --purge)
set -euo pipefail
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
[ "$(id -u)" = 0 ] || { echo "sudo 로 실행하세요." >&2; exit 1; }

U=claude-ops
PUB='ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIPNAMgNzQm0Kg0+sKRk+Nfh0MC6kHuFBnih6dyJe0p6B claude-ops@hihing-dev-server'
ALLOW_FROM="${ALLOW_FROM:-192.168.1.32}"
EXPIRE_DAYS="${EXPIRE_DAYS:-14}"
UNIT_DIR="${UNIT_DIR:-/etc/systemd/system}"
REMOVER="${REMOVER:-/usr/local/sbin/remove-claude-ops}"

# 1) 계정
if ! id "${U}" >/dev/null 2>&1; then
  useradd -m -s /bin/bash -c "Claude Code ops (temporary)" "${U}"
  echo "계정 생성: ${U}"
fi
passwd -l "${U}" >/dev/null

# 2) 키 (허용 IP 제한)
HOME_DIR="$(getent passwd "${U}" | cut -d: -f6)"
install -d -m 700 -o "${U}" -g "${U}" "${HOME_DIR}/.ssh"
printf 'from="%s",restrict,pty %s\n' "${ALLOW_FROM}" "${PUB}" > "${HOME_DIR}/.ssh/authorized_keys"
chown "${U}:${U}" "${HOME_DIR}/.ssh/authorized_keys"
chmod 600 "${HOME_DIR}/.ssh/authorized_keys"
echo "키 등록: ${ALLOW_FROM} 에서만 접속 가능"

# 3) docker 그룹
if getent group docker >/dev/null; then
  usermod -aG docker "${U}"
  echo "docker 그룹 추가 (사실상 root 권한)"
fi

# 4) 읽기 권한: 두 폴더만 (재귀 금지)
if command -v setfacl >/dev/null && [ -d /home/peacmake/my-projects ]; then
  setfacl -m "u:${U}:rx" /home/peacmake /home/peacmake/my-projects
  echo "읽기 권한: /home/peacmake, /home/peacmake/my-projects"
fi

# 5) sshd 가 이 계정을 막지 않는지
if command -v sshd >/dev/null; then
  au="$(sshd -T 2>/dev/null | awk 'tolower($1)=="allowusers" {$1=""; print}')"
  if [ -n "${au}" ] && ! grep -qw "${U}" <<<"${au}"; then
    echo "경고: sshd AllowUsers 에 ${U} 가 없습니다 (${au}). 접속이 거부됩니다." >&2
  fi
fi

# 6) 제거 스크립트와 자동 만료
cat > "${REMOVER}" <<'EOR'
#!/bin/bash
# claude-ops 접속을 끊는다. --purge 를 주면 계정과 홈 폴더까지 지운다.
set -u
U=claude-ops
[ "$(id -u)" = 0 ] || { echo "sudo 로 실행하세요." >&2; exit 1; }
if id "${U}" >/dev/null 2>&1; then
  H="$(getent passwd "${U}" | cut -d: -f6)"
  rm -f "${H}/.ssh/authorized_keys"
  usermod -L "${U}" 2>/dev/null || true
  gpasswd -d "${U}" docker >/dev/null 2>&1 || true
  command -v setfacl >/dev/null && setfacl -x "u:${U}" /home/peacmake /home/peacmake/my-projects 2>/dev/null || true
  pkill -u "${U}" 2>/dev/null || true
  logger -t claude-ops "access removed"
  [ "${1:-}" = "--purge" ] && userdel -r "${U}" 2>/dev/null
fi
systemctl disable --now claude-ops-expire.timer >/dev/null 2>&1 || true
echo "claude-ops 접속 제거 완료"
EOR
chmod 700 "${REMOVER}"

EXPIRE_AT="$(date -d "+${EXPIRE_DAYS} days" '+%Y-%m-%d %H:%M:%S')"
cat > "${UNIT_DIR}/claude-ops-expire.service" <<EOS
[Unit]
Description=Remove temporary claude-ops SSH access

[Service]
Type=oneshot
ExecStart=${REMOVER}
EOS
cat > "${UNIT_DIR}/claude-ops-expire.timer" <<EOT
[Unit]
Description=Expire claude-ops SSH access

[Timer]
OnCalendar=${EXPIRE_AT}
Persistent=true

[Install]
WantedBy=timers.target
EOT
if [ "${SKIP_SYSTEMCTL:-0}" != 1 ]; then
  systemctl daemon-reload
  systemctl enable --now claude-ops-expire.timer >/dev/null
  echo "자동 만료: ${EXPIRE_AT}"
fi
logger -t claude-ops "access installed from=${ALLOW_FROM} expire=${EXPIRE_AT}"

# 7) 확인용: 이 서버의 SSH 호스트 키 지문 (스테이징이 받아 둔 값과 같아야 한다)
echo
echo "== 이 서버의 SSH 호스트 키 지문 (아래 ED25519 가 h73WyZBEwZiD... 로 시작해야 함)"
for f in /etc/ssh/ssh_host_*_key.pub; do ssh-keygen -lf "${f}"; done
echo
echo "완료. Claude 가 스테이징에서 'ssh dev39' 로 접속할 수 있습니다."
