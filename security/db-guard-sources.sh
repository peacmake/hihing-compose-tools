#!/bin/bash
# DB 포트 차단(HIHING-DB-GUARD) 에 막힌 접속이 어디서 오는지 본다. (2026-11-07)
#   sudo bash db-guard-sources.sh            # 기록 규칙을 켜고(1회) 지금까지 막힌 출처 요약
#   sudo bash db-guard-sources.sh allow IP   # 그 IP 를 허용 목록에 추가 (재부팅 후에도 유지)
#   sudo bash db-guard-sources.sh open       # 임시로 모두 허용 + 새 접속 출처 기록 (정상 클라이언트 IP 찾기)
#   sudo bash db-guard-sources.sh close      # 임시 허용 해제
#   sudo bash db-guard-sources.sh off        # 차단을 완전히 없앰 (재부팅 후에도)
# 정상 클라이언트(예: VB.NET 프로그램)가 막혔는지 확인하는 용도. 차단은 그대로 둔다.
set -uo pipefail
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
[ "$(id -u)" = 0 ] || { echo "sudo 로 실행하세요." >&2; exit 1; }
GUARD_BIN=/usr/local/sbin/hihing-db-guard

if [ "${1:-}" = off ]; then
  # DB 포트 차단을 완전히 없앤다 (규칙·자동 재설치 서비스·docker 훅 모두). 재부팅해도 다시 걸리지 않는다.
  systemctl disable --now hihing-db-guard.service >/dev/null 2>&1 || true
  rm -f /etc/systemd/system/hihing-db-guard.service /etc/systemd/system/docker.service.d/hihing-db-guard.conf "${GUARD_BIN}"
  rmdir /etc/systemd/system/docker.service.d 2>/dev/null || true
  systemctl daemon-reload
  for chain in INPUT DOCKER-USER; do
    while read -r rule; do
      # shellcheck disable=SC2086
      iptables -D ${rule#-A } 2>/dev/null || true
    done < <(iptables -S "${chain}" 2>/dev/null | grep -- '-j HIHING-DB-GUARD')
  done
  while read -r rule; do
    # shellcheck disable=SC2086
    ip6tables -D ${rule#-A } 2>/dev/null || true
  done < <(ip6tables -S INPUT 2>/dev/null | grep -E -- '--dports .* ! -s ::1/128 -j DROP')
  iptables -F HIHING-DB-GUARD 2>/dev/null || true
  iptables -X HIHING-DB-GUARD 2>/dev/null || true
  echo "DB 포트 차단 해제 완료"
  { iptables -S INPUT; iptables -S DOCKER-USER 2>/dev/null; ip6tables -S INPUT 2>/dev/null; } | grep -cE 'HIHING-DB-GUARD|::1/128 -j DROP' | sed 's/^/남은 차단 규칙: /'
  exit 0
fi
if [ "${1:-}" = open ]; then
  # 임시로 모두 허용하면서 새 접속 출처를 기록한다 (재부팅·docker 재시작 때 자동으로 다시 막힘)
  iptables -C HIHING-DB-GUARD -j RETURN 2>/dev/null || {
    iptables -I HIHING-DB-GUARD 1 -j RETURN
    iptables -I HIHING-DB-GUARD 1 -m conntrack --ctstate NEW -m limit --limit 60/min -j LOG --log-prefix "HIHING-DB-OPEN "
  }
  echo "임시 허용 중 (모든 IP). 새 접속 출처를 기록합니다. 확인: sudo bash $0  /  다시 막기: sudo bash $0 close"
  iptables -S HIHING-DB-GUARD
  exit 0
fi
if [ "${1:-}" = close ]; then
  iptables -D HIHING-DB-GUARD -j RETURN 2>/dev/null || true
  iptables -D HIHING-DB-GUARD -m conntrack --ctstate NEW -m limit --limit 60/min -j LOG --log-prefix "HIHING-DB-OPEN " 2>/dev/null || true
  echo "임시 허용 해제 (허용 목록만 통과)"
  iptables -S HIHING-DB-GUARD
  exit 0
fi

if [ "${1:-}" = allow ]; then
  ip="${2:-}"
  [[ "${ip}" =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}(/[0-9]{1,2})?$ ]] || { echo "IP 형식이 아닙니다: ${ip}" >&2; exit 1; }
  iptables -C HIHING-DB-GUARD -s "${ip}" -j RETURN 2>/dev/null || iptables -I HIHING-DB-GUARD 1 -s "${ip}" -j RETURN
  # 재부팅·docker 재시작 때 다시 거는 스크립트의 허용 대역에도 넣는다
  if [ -f "${GUARD_BIN}" ] && ! grep -q "${ip}" "${GUARD_BIN}"; then
    sed -i -E "s#^NETS=\"([^\"]*)\"#NETS=\"\\1 ${ip}\"#" "${GUARD_BIN}"
  fi
  echo "허용 추가: ${ip}"
  iptables -S HIHING-DB-GUARD
  exit 0
fi

echo "== 차단 규칙 통과·차단 수 (패킷 기준)"
iptables -nvL HIHING-DB-GUARD | sed -n '3,$p'

# 막힌 접속 기록 (분당 최대 20건, 커널 로그로)
if ! iptables -C HIHING-DB-GUARD -m limit --limit 20/min -j LOG --log-prefix "HIHING-DB-DROP " 2>/dev/null; then
  # 마지막 규칙(DROP) 바로 앞에 넣는다
  n=$(iptables -S HIHING-DB-GUARD | grep -c -- '^-A')
  iptables -I HIHING-DB-GUARD "${n}" -m limit --limit 20/min -j LOG --log-prefix "HIHING-DB-DROP "
  echo "(막힌 접속 기록을 지금 켰습니다. 몇 시간 뒤 다시 실행하면 출처가 쌓여 있습니다.)"
fi

echo
echo "== 임시 허용 중 들어온 새 접속 출처 (최근 24시간, 횟수 · IP · 포트)"
journalctl -k -q --no-pager --since "24 hours ago" -g "HIHING-DB-OPEN" 2>/dev/null \
  | grep -oE 'SRC=[0-9.]+ .*DPT=[0-9]+' | sed -E 's/SRC=([0-9.]+) .*DPT=([0-9]+)/\1 \2/' \
  | sort | uniq -c | sort -rn | head -20

echo
echo "== 막힌 접속 출처 (최근 24시간, 횟수 · IP · 포트)"
journalctl -k -q --no-pager --since "24 hours ago" -g "HIHING-DB-DROP" 2>/dev/null \
  | grep -oE 'SRC=[0-9.]+ .*DPT=[0-9]+' | sed -E 's/SRC=([0-9.]+) .*DPT=([0-9]+)/\1 \2/' \
  | sort | uniq -c | sort -rn | head -20

if docker ps --format '{{.Names}}' | grep -qx db; then
  echo
  echo "== MariaDB 현재 접속 (호스트별)"
  docker exec db sh -c 'mariadb -uroot -p"$MARIADB_ROOT_PASSWORD" -N -e "select substring_index(host, \":\", 1) h, user, count(*) from information_schema.processlist group by h, user"' 2>&1 | grep -v 'Using a password'
  echo
  echo "== MariaDB 로그의 접속 오류 (최근 3일, 출처별)"
  docker logs --since 72h db 2>&1 | grep -oE "host: '[^']+'|@'[0-9.]+'" | sort | uniq -c | sort -rn | head -10
fi
