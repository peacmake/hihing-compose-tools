#!/bin/bash
# P0 보안 조치 (2026-11-07): SSH 비밀번호 로그인 차단, fail2ban, (스테이징) Postgres 외부 차단.
#
#   sudo bash p0-harden.sh check     # 바꾸지 않고 현재 상태와 최근 30일 로그인 방식만 보여 준다
#   sudo bash p0-harden.sh apply     # 적용
#   sudo bash p0-harden.sh rollback  # SSH 설정만 되돌린다 (fail2ban·DB 차단은 유지)
#
# apply 는 최근 30일 안에 비밀번호로 로그인한 계정 중 등록된 키가 없는 계정이 있으면 멈춘다.
# 그 계정에 키를 먼저 넣거나, 확인한 뒤 FORCE=1 로 다시 실행한다.
# 반드시 기존 SSH 세션 하나를 열어 둔 채 실행하고, 새 창에서 키 로그인을 확인한 뒤 닫는다.
set -euo pipefail
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin

MODE="${1:-check}"
GUARD_PORTS_OVERRIDE="${GUARD_PORTS:-}"
GUARD_NETS_OVERRIDE="${GUARD_NETS:-}"
[ "$(id -u)" = 0 ] || { echo "sudo 로 실행하세요." >&2; exit 1; }

case "$(hostname)" in
  hihing-dev-server) ROLE=staging ;;
  mar1387-291790) ROLE=prod ;;
  mar1387-308624) ROLE=proddb ;;   # 운영 DB 서버 (115.68.179.155 / 10.2.0.186)
  *) ROLE=lan ;;   # 사내망 기타 서버 (예: 192.168.1.39). DB 차단 규칙은 설치하지 않는다.
esac

DROPIN=/etc/ssh/sshd_config.d/00-hihing-hardening.conf
JAIL=/etc/fail2ban/jail.d/hihing-sshd.local
GUARD_BIN=/usr/local/sbin/hihing-db-guard
GUARD_UNIT=/etc/systemd/system/hihing-db-guard.service

# DB 포트 차단(HIHING-DB-GUARD): 역할별 포트와 허용 대역
GUARD_PORTS=""
GUARD_NETS=""
case "${ROLE}" in
  staging) GUARD_PORTS="54327"; GUARD_NETS="127.0.0.0/8 10.0.0.0/8 172.16.0.0/12 192.168.0.0/16" ;;
  proddb)  GUARD_PORTS="54327 63797"; GUARD_NETS="127.0.0.0/8 10.0.0.0/8 172.16.0.0/12" ;;  # 클라우드 내부망만
  # 그 밖의 서버는 실행할 때 지정: sudo GUARD_PORTS="34712" bash p0-harden.sh apply
  *) GUARD_PORTS="${GUARD_PORTS_OVERRIDE:-}"; GUARD_NETS="${GUARD_NETS_OVERRIDE:-127.0.0.0/8 10.0.0.0/8 172.16.0.0/12 192.168.0.0/16}" ;;
esac
# 스테이징 hsmaster 키 (게이트 3단계: 운영 쪽 서버에서는 셸 접속을 허용하지 않는다)
STAGING_KEY_BLOB='AAAAC3NzaC1lZDI1NTE5AAAAINvOL8hPVh7WIkpa/eEW81gav5suIY1zdMeA4VD2NWOx'

if [ "${ROLE}" = proddb ]; then
  IGNORE_IP="127.0.0.1/8 ::1"
elif [ "${ROLE}" = staging ] || [ "${ROLE}" = lan ]; then
  # 공유기 안쪽 LAN 과 로컬은 차단하지 않는다.
  IGNORE_IP="127.0.0.1/8 ::1 192.168.1.0/24"
else
  # 211.181.47.202 = 스테이징(배포 게이트 출발지)
  IGNORE_IP="127.0.0.1/8 ::1 211.181.47.202"
fi

hr() { printf '\n== %s\n' "$*"; }

logins() {
  # 최근 30일 SSH 로그인 성공 기록: "방식 계정 IP"
  auth_log "Accepted " | grep -oE 'Accepted [a-z-]+ for [^ ]+ from [0-9a-fA-F.:]+' \
    | awk '{print $2, $4, $6}' | sort | uniq -c | sort -rn || true
}

auth_log() {
  # sshd 로그에서 패턴($1)이 든 줄만. auth.log 가 있으면 그것만(약 4주 보관), 없으면 journal 30일.
  # 로그인 실패가 수십만 건인 서버에서도 멈추지 않도록 먼저 거르고 시간 제한을 둔다.
  local pat="$1"
  if ls /var/log/auth.log >/dev/null 2>&1; then
    timeout 120 zgrep -hE "sshd.*(${pat})" /var/log/auth.log* 2>/dev/null || true
  else
    timeout 120 journalctl -q --no-pager --since "30 days ago" -t sshd -t sshd-session -g "${pat}" 2>/dev/null || true
  fi
}

key_count() {
  local user="$1" home f
  home="$(getent passwd "${user}" | cut -d: -f6 || true)"
  f="${home}/.ssh/authorized_keys"
  [ -n "${home}" ] && [ -f "${f}" ] || { echo 0; return; }
  grep -cvE '^\s*(#|$)' "${f}" || true
}

show_state() {
  hr "역할: ${ROLE} ($(hostname))"
  hr "sshd 실제 적용값"
  sshd -T 2>/dev/null | grep -E '^(permitrootlogin|passwordauthentication|kbdinteractiveauthentication|pubkeyauthentication|maxauthtries|x11forwarding|logingracetime) ' || true
  hr "sshd_config.d 에서 비밀번호·root 관련 줄"
  grep -HnE '^\s*(PasswordAuthentication|PermitRootLogin|KbdInteractiveAuthentication)' /etc/ssh/sshd_config /etc/ssh/sshd_config.d/*.conf 2>/dev/null || true
  hr "최근 로그인 성공 (횟수 방식 계정 IP)"
  logins | head -40 || true
  hr "계정별 등록된 SSH 키 수"
  for u in root $(awk -F: '$3>=1000 && $7 !~ /(nologin|false)$/ {print $1}' /etc/passwd); do
    printf '%-14s %s\n' "${u}" "$(key_count "${u}")"
  done
  hr "최근 로그인 실패 수"
  auth_log 'Failed password|Invalid user' | wc -l
  hr "fail2ban"
  if command -v fail2ban-client >/dev/null; then fail2ban-client status sshd 2>/dev/null || fail2ban-client status || true; else echo "미설치"; fi
  if [ -n "${GUARD_PORTS}" ]; then
    hr "DB 포트(${GUARD_PORTS}) 외부 차단 규칙"
    { iptables -S INPUT 2>/dev/null; iptables -S DOCKER-USER 2>/dev/null; } | grep -E 'HIHING-DB-GUARD' || echo "없음"
    hr "DB 포트 수신 프로세스와 현재 연결 상대"
    for port in ${GUARD_PORTS}; do
      ss -tlnpH "sport = :${port}" 2>/dev/null | awk '{print "  listen", $4, $6}'
      ss -tnH state established "( sport = :${port} )" 2>/dev/null | awk -v p="${port}" '{split($4,a,":"); print "  " p " <- " a[1]}' | sort | uniq -c
    done
  fi
  if [ "${ROLE}" = proddb ]; then
    hr "스테이징 hsmaster 키 등록 위치"
    grep -lF "${STAGING_KEY_BLOB}" /root/.ssh/authorized_keys /home/*/.ssh/authorized_keys 2>/dev/null || echo "  없음"
  fi
}

password_users_without_keys() {
  local bad=""
  while read -r _ method user _; do
    [ "${method}" = password ] || continue
    [ "$(key_count "${user}")" -gt 0 ] || bad="${bad} ${user}"
  done < <(logins)
  echo "${bad}" | xargs -n1 2>/dev/null | sort -u | xargs
}

apply_ssh() {
  hr "SSH 잠금"
  local bad
  bad="$(password_users_without_keys)"
  if [ -n "${bad}" ] && [ "${FORCE:-0}" != 1 ]; then
    echo "중단: 최근 30일 비밀번호로 로그인했는데 등록된 키가 없는 계정: ${bad}" >&2
    echo "그 계정에 키를 먼저 넣거나, 더는 쓰지 않는 계정이면 FORCE=1 로 다시 실행하세요." >&2
    exit 2
  fi
  [ -f "${DROPIN}" ] && cp -p "${DROPIN}" "${DROPIN}.bak-$(date +%Y%m%d%H%M%S)"
  # 운영은 root SSH 로그인 자체를 막는다 (2026-11-07 사용자 결정). 스테이징은 키 로그인만 허용.
  local root_login=prohibit-password
  { [ "${ROLE}" = prod ] || [ "${ROLE}" = proddb ]; } && root_login=no
  cat > "${DROPIN}" <<EOF
# 2026-11-07 보안 진단 P0. 파일명이 00- 이라 다른 sshd_config.d 설정보다 먼저 적용된다.
# 되돌리기: sudo bash p0-harden.sh rollback
PasswordAuthentication no
KbdInteractiveAuthentication no
PermitEmptyPasswords no
PermitRootLogin ${root_login}
MaxAuthTries 3
LoginGraceTime 30
X11Forwarding no
EOF
  chmod 644 "${DROPIN}"
  if ! sshd -t; then
    rm -f "${DROPIN}"
    echo "sshd -t 실패 → 설정을 지웠습니다. 바뀐 것 없음." >&2
    exit 1
  fi
  systemctl reload ssh
  sshd -T | grep -E '^(permitrootlogin|passwordauthentication|kbdinteractiveauthentication|maxauthtries|x11forwarding) '
}

apply_fail2ban() {
  hr "fail2ban"
  # 실제 sshd 포트를 막아야 한다 (예: 192.168.1.39 는 222).
  SSH_PORTS="$(sshd -T | awk '$1 == "port" {print $2}' | sort -u | paste -sd,)"
  if ! command -v fail2ban-client >/dev/null; then
    DEBIAN_FRONTEND=noninteractive apt-get install -y -q fail2ban python3-systemd >/dev/null
  fi
  cat > "${JAIL}" <<EOF
# 2026-11-07 보안 진단 P0
[DEFAULT]
ignoreip = ${IGNORE_IP}

[sshd]
enabled = true
port = ${SSH_PORTS}
backend = systemd
maxretry = 5
findtime = 10m
bantime = 1h
bantime.increment = true
bantime.maxtime = 1w
EOF
  systemctl enable --now fail2ban >/dev/null 2>&1
  systemctl restart fail2ban
  sleep 2
  fail2ban-client status sshd
}

apply_db_guard() {
  [ -n "${GUARD_PORTS}" ] || return 0
  hr "DB 포트(${GUARD_PORTS}) 외부 차단 — 허용: ${GUARD_NETS}"
  cat > "${GUARD_BIN}" <<EOF
#!/bin/bash
# DB 포트에 허용 대역 밖에서 오는 연결을 막는다 (2026-11-07 보안 진단). 멱등.
# 호스트에서 직접 받는 포트는 INPUT, Docker 공개 포트는 DOCKER-USER(UFW 우회) 에 건다.
set -eu
PORTS="${GUARD_PORTS}"
NETS="${GUARD_NETS}"
iptables -N HIHING-DB-GUARD 2>/dev/null || iptables -F HIHING-DB-GUARD
for net in \${NETS}; do iptables -A HIHING-DB-GUARD -s "\${net}" -j RETURN; done
iptables -A HIHING-DB-GUARD -j DROP
in_rule=(-p tcp -m multiport --dports "\${PORTS// /,}" -j HIHING-DB-GUARD)
iptables -C INPUT "\${in_rule[@]}" 2>/dev/null || iptables -I INPUT 1 "\${in_rule[@]}"
if iptables -L DOCKER-USER -n >/dev/null 2>&1; then
  for port in \${PORTS}; do
    rule=(-p tcp -m conntrack --ctorigdstport "\${port}" --ctdir ORIGINAL -j HIHING-DB-GUARD)
    iptables -C DOCKER-USER "\${rule[@]}" 2>/dev/null || iptables -I DOCKER-USER 1 "\${rule[@]}"
  done
fi
if command -v ip6tables >/dev/null; then
  r6=(-p tcp -m multiport --dports "\${PORTS// /,}" ! -s ::1/128 -j DROP)
  ip6tables -C INPUT "\${r6[@]}" 2>/dev/null || ip6tables -I INPUT 1 "\${r6[@]}"
fi
EOF
  chmod 0755 "${GUARD_BIN}"
  cat > "${GUARD_UNIT}" <<EOF
[Unit]
Description=HIHING: block internet access to DB ports (${GUARD_PORTS})
After=network-online.target docker.service

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=${GUARD_BIN}

[Install]
WantedBy=multi-user.target
EOF
  if systemctl list-unit-files docker.service >/dev/null 2>&1; then
    # docker 가 재시작되면 규칙을 다시 건다
    mkdir -p /etc/systemd/system/docker.service.d
    printf '[Service]\nExecStartPost=-%s\n' "${GUARD_BIN}" > /etc/systemd/system/docker.service.d/hihing-db-guard.conf
  fi
  systemctl daemon-reload
  systemctl enable hihing-db-guard.service >/dev/null 2>&1
  systemctl restart hihing-db-guard.service
  iptables -S HIHING-DB-GUARD
  { iptables -S INPUT; iptables -S DOCKER-USER 2>/dev/null; } | grep HIHING-DB-GUARD || true
}

apply_remove_staging_key() {
  [ "${ROLE}" = proddb ] || return 0
  hr "스테이징 hsmaster 키 제거"
  local f n ts
  ts="$(date +%Y%m%d%H%M%S)"
  for f in /root/.ssh/authorized_keys /home/*/.ssh/authorized_keys; do
    [ -f "${f}" ] || continue
    n="$(grep -cF "${STAGING_KEY_BLOB}" "${f}" || true)"
    [ "${n}" != 0 ] || continue
    cp -p "${f}" "${f}.bak-${ts}-staging-key"
    grep -vF "${STAGING_KEY_BLOB}" "${f}.bak-${ts}-staging-key" > "${f}.tmp" || true
    chown --reference="${f}" "${f}.tmp"; chmod --reference="${f}" "${f}.tmp"
    mv "${f}.tmp" "${f}"
    echo "  ${f}: ${n}줄 제거 (백업 ${f}.bak-${ts}-staging-key)"
  done
}

case "${MODE}" in
  check)
    show_state
    ;;
  apply)
    apply_ssh
    apply_fail2ban
    apply_db_guard
    apply_remove_staging_key
    hr "완료"
    echo "지금 열려 있는 세션은 닫지 말고, 새 터미널에서 키로 로그인되는지 먼저 확인하세요."
    echo "문제가 있으면 열린 세션에서: sudo bash $0 rollback"
    ;;
  rollback)
    if [ -f "${DROPIN}" ]; then
      mv "${DROPIN}" "${DROPIN}.rolledback-$(date +%Y%m%d%H%M%S)"
      sshd -t && systemctl reload ssh
      echo "SSH 설정을 되돌렸습니다."
    else
      echo "되돌릴 SSH 설정이 없습니다."
    fi
    ;;
  *)
    echo "usage: sudo bash $0 check|apply|rollback" >&2
    exit 1
    ;;
esac
