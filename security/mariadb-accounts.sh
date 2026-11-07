#!/bin/bash
# 읽기 전용: MariaDB/MySQL 컨테이너의 계정·권한·보안 설정을 보여 준다. 비밀번호·해시는 출력하지 않는다. (2026-11-07)
#   sudo bash mariadb-accounts.sh [컨테이너 이름, 기본 db]
# 컨테이너 환경변수의 root 비밀번호(MARIADB_ROOT_PASSWORD / MYSQL_ROOT_PASSWORD)로 접속한다.
set -uo pipefail
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
C="${1:-db}"
docker ps --format '{{.Names}}' | grep -qx "${C}" || { echo "컨테이너 ${C} 가 없습니다." >&2; exit 1; }

q() {
  # $1: 제목, $2: SQL
  printf '\n== %s\n' "$1"
  docker exec -i "${C}" sh -c '
    pw="${MARIADB_ROOT_PASSWORD:-${MYSQL_ROOT_PASSWORD:-}}"
    cli=$(command -v mariadb || command -v mysql)
    MYSQL_PWD="$pw" "$cli" -uroot --table' <<<"$2" 2>&1 | grep -v 'Using a password'
}

q "버전·보안 관련 설정" "SHOW GLOBAL VARIABLES WHERE Variable_name IN
  ('version','have_ssl','require_secure_transport','tls_version','skip_name_resolve','bind_address','port',
   'max_connect_errors','log_warnings','local_infile','secure_file_priv','general_log');"

q "접속 통계 (재시작 이후)" "SHOW GLOBAL STATUS WHERE Variable_name IN
  ('Uptime','Connections','Aborted_connects','Access_denied_errors','Max_used_connections');"

q "계정 목록 (host '%' 는 어디서나 접속 가능)" "SELECT User, Host, plugin,
  CASE WHEN User = 'mariadb.sys' THEN '잠금(내부용)'
       WHEN authentication_string = '' AND plugin IN ('','mysql_native_password') THEN '없음!' ELSE '있음' END AS password,
  CASE WHEN ssl_type = '' THEN '-' ELSE ssl_type END AS ssl_required,
  max_user_connections
  FROM mysql.user ORDER BY (Host = '%') DESC, User, Host;"

q "전역 권한 (모든 DB 에 대한 권한)" "SELECT GRANTEE, IS_GRANTABLE AS can_grant,
  CASE WHEN COUNT(*) >= 25 THEN CONCAT('ALL (', COUNT(*), '개)') ELSE GROUP_CONCAT(PRIVILEGE_TYPE ORDER BY PRIVILEGE_TYPE SEPARATOR ',') END AS privileges
  FROM information_schema.USER_PRIVILEGES GROUP BY GRANTEE, IS_GRANTABLE ORDER BY GRANTEE;"

q "DB 별 권한" "SELECT GRANTEE, TABLE_SCHEMA,
  CASE WHEN COUNT(*) >= 15 THEN CONCAT('ALL (', COUNT(*), '개)') ELSE GROUP_CONCAT(PRIVILEGE_TYPE ORDER BY PRIVILEGE_TYPE SEPARATOR ',') END AS privileges
  FROM information_schema.SCHEMA_PRIVILEGES GROUP BY GRANTEE, TABLE_SCHEMA ORDER BY GRANTEE, TABLE_SCHEMA;"

q "현재 접속 중 (계정 · 출처 · DB)" "SELECT USER, SUBSTRING_INDEX(HOST, ':', 1) AS from_host, DB, COUNT(*) AS n
  FROM information_schema.PROCESSLIST WHERE USER NOT IN ('system user','event_scheduler')
  GROUP BY USER, from_host, DB ORDER BY n DESC;"

q "데이터베이스 목록" "SELECT SCHEMA_NAME FROM information_schema.SCHEMATA
  WHERE SCHEMA_NAME NOT IN ('information_schema','performance_schema','mysql','sys');"

printf '\n== 최근 3일 로그의 접속 거부 (출처별 상위)\n'
docker logs --since 72h "${C}" 2>&1 | grep -iE 'Access denied' | grep -oE "'[^']*'@'[^']*'" | sort | uniq -c | sort -rn | head -10
