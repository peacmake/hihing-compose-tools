#!/bin/bash
# MariaDB 로그인 기록 (어느 계정이 어디서 접속하는지). 쿼리 내용은 기록하지 않는다. (2026-11-07)
#   sudo bash mariadb-connect-audit.sh on     [컨테이너=db]   # 기록 시작 (DB 재시작 없음, 재시작하면 자동으로 꺼짐)
#   sudo bash mariadb-connect-audit.sh report [컨테이너=db]   # 계정·출처별 요약
#   sudo bash mariadb-connect-audit.sh off    [컨테이너=db]   # 기록 끄고 플러그인 제거
# 목적: 외부(인터넷)에서 root 로 로그인하는 프로그램이 있는지 확인한 뒤 root 를 내부망 전용으로 좁힌다.
set -euo pipefail
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
[ "$(id -u)" = 0 ] || { echo "sudo 로 실행하세요." >&2; exit 1; }
MODE="${1:-}"
C="${2:-db}"
LOG=server_audit.log   # 데이터 디렉터리(/var/lib/mysql) 안

sql() {
  docker exec -i "${C}" sh -c '
    pw="${MARIADB_ROOT_PASSWORD:-${MYSQL_ROOT_PASSWORD:-}}"
    cli=$(command -v mariadb || command -v mysql)
    MYSQL_PWD="$pw" "$cli" -uroot --table' <<<"$1" 2>&1 | { grep -v 'Using a password' || true; }
}

case "${MODE}" in
  on)
    installed="$(sql "SELECT COUNT(*) FROM information_schema.PLUGINS WHERE PLUGIN_NAME='SERVER_AUDIT';" | grep -oE '[0-9]+' | tail -1)"
    [ "${installed}" = 1 ] || sql "INSTALL SONAME 'server_audit';"
    sql "SET GLOBAL server_audit_events='CONNECT';
         SET GLOBAL server_audit_output_type='file';
         SET GLOBAL server_audit_file_path='${LOG}';
         SET GLOBAL server_audit_file_rotate_size=20000000;
         SET GLOBAL server_audit_file_rotations=5;
         SET GLOBAL server_audit_logging=ON;
         SHOW GLOBAL VARIABLES WHERE Variable_name IN ('server_audit_logging','server_audit_events','server_audit_file_path');"
    echo "로그인 기록을 시작했습니다. VB.NET 프로그램을 쓰는 시간이 지난 뒤(반나절~하루) report 로 확인하세요."
    ;;
  report)
    echo "== 기록 기간"
    docker exec "${C}" sh -c "cat /var/lib/mysql/${LOG}.[0-9]* /var/lib/mysql/${LOG} 2>/dev/null" | awk -F, 'NR==1{print "  처음: " $1} END{print "  마지막: " $1}'
    echo
    echo "== 계정 · 출처 구분 · 결과별 로그인 수 (내부=Docker 172.16~31.x / 로컬)"
    docker exec "${C}" sh -c "cat /var/lib/mysql/${LOG}.[0-9]* /var/lib/mysql/${LOG} 2>/dev/null" \
      | awk -F, '$7=="CONNECT" || $7=="FAILED_CONNECT" {
          h=$4; split(h, o, ".");
          where = (h=="localhost" || h=="127.0.0.1" || (o[1]==172 && o[2]>=16 && o[2]<=31)) ? "내부" : "외부";
          ok = ($7=="CONNECT" && $10=="0") ? "성공" : "실패";
          print $3, where, ok }' | sort | uniq -c | sort -rn
    echo
    echo "== 외부에서 로그인 성공한 계정 · IP (상위 30)"
    docker exec "${C}" sh -c "cat /var/lib/mysql/${LOG}.[0-9]* /var/lib/mysql/${LOG} 2>/dev/null" \
      | awk -F, '$7=="CONNECT" && $10=="0" {
          h=$4; split(h, o, ".");
          if (!(h=="localhost" || h=="127.0.0.1" || (o[1]==172 && o[2]>=16 && o[2]<=31))) print $3, h }' \
      | sort | uniq -c | sort -rn | head -30
    ;;
  off)
    sql "SET GLOBAL server_audit_logging=OFF; UNINSTALL SONAME 'server_audit';" || true
    echo "로그인 기록을 껐습니다. (기록 파일은 /var/lib/mysql/${LOG}* 에 남아 있음)"
    ;;
  *)
    echo "usage: sudo bash $0 on|report|off [컨테이너=db]" >&2; exit 1 ;;
esac
