#!/bin/bash
# 읽기 전용: MariaDB/MySQL 컨테이너의 스키마·테이블 크기·구조(데이터 제외)를 보여 준다. (2026-11-08)
#   sudo bash mariadb-sizes.sh [컨테이너, 기본 mylife_db]
# 데이터 행은 읽지 않는다. information_schema 와 SHOW CREATE TABLE 정도만 쓴다.
set -uo pipefail
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
C="${1:-mylife_db}"
docker ps --format '{{.Names}}' | grep -qx "${C}" || { echo "컨테이너 ${C} 가 없습니다." >&2; exit 1; }

run() {
  docker exec -i "${C}" sh -c '
    pw="${MARIADB_ROOT_PASSWORD:-${MYSQL_ROOT_PASSWORD:-}}"
    cli=$(command -v mariadb || command -v mysql)
    MYSQL_PWD="$pw" "$cli" -uroot "$@"' sh "$@" 2>&1 | { grep -v 'Using a password' || true; }
}
q() { printf '\n== %s\n' "$1"; run --table -e "$2"; }

q "버전" "SELECT VERSION() AS version, @@character_set_server AS charset, @@collation_server AS collation, @@sql_mode AS sql_mode\\G"
q "스키마·테이블 (큰 순서, 최대 60)" "SELECT table_schema AS db, table_name AS tbl, engine, table_rows AS approx_rows, ROUND((data_length+index_length)/1048576,1) AS mb
  FROM information_schema.tables WHERE table_schema NOT IN ('information_schema','performance_schema','mysql','sys')
  ORDER BY (data_length+index_length) DESC LIMIT 60;"
q "스키마별 합계" "SELECT table_schema AS db, COUNT(*) AS tables, ROUND(SUM(data_length+index_length)/1048576,1) AS mb
  FROM information_schema.tables WHERE table_schema NOT IN ('information_schema','performance_schema','mysql','sys') GROUP BY table_schema;"
q "트리거·뷰·저장 프로시저·이벤트 (SQLite 로 옮길 때 따로 처리해야 함)" "SELECT 'trigger' AS kind, COUNT(*) AS n FROM information_schema.triggers WHERE trigger_schema NOT IN ('mysql','sys')
  UNION ALL SELECT 'view', COUNT(*) FROM information_schema.views WHERE table_schema NOT IN ('information_schema','mysql','sys')
  UNION ALL SELECT 'routine', COUNT(*) FROM information_schema.routines WHERE routine_schema NOT IN ('mysql','sys')
  UNION ALL SELECT 'event', COUNT(*) FROM information_schema.events;"
q "외래키 (있으면 이전 순서에 영향)" "SELECT table_schema AS db, table_name AS tbl, referenced_table_name AS refs
  FROM information_schema.key_column_usage WHERE referenced_table_name IS NOT NULL AND table_schema NOT IN ('mysql','sys') LIMIT 30;"
q "지금 DB 에 접속한 쪽 (계정 · 출처)" "SELECT USER AS user, SUBSTRING_INDEX(HOST, ':', 1) AS from_host, DB AS db, COUNT(*) AS n
  FROM information_schema.processlist WHERE USER NOT IN ('system user','event_scheduler') GROUP BY USER, from_host, DB;"

printf '\n== 테이블 구조 (데이터 제외)\n'
for db in $(run -N -e "SELECT schema_name FROM information_schema.schemata WHERE schema_name NOT IN ('information_schema','performance_schema','mysql','sys');"); do
  echo "-- ${db}"
  docker exec -i "${C}" sh -c '
    pw="${MARIADB_ROOT_PASSWORD:-${MYSQL_ROOT_PASSWORD:-}}"
    d=$(command -v mariadb-dump || command -v mysqldump)
    MYSQL_PWD="$pw" "$d" -uroot --no-data --skip-comments --skip-add-drop-table --databases "$1"' sh "${db}" 2>&1 \
    | grep -vE '^(/\*|SET |LOCK|UNLOCK|--|$)' | sed 's/^/   /'
done
