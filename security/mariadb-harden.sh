#!/bin/bash
# MariaDB root 원격 로그인 차단 (2026-11-07). 서버에서 실행:
#   sudo bash mariadb-harden.sh root-internal [컨테이너=db]   # root@'%' → root@Docker 내부망(172.16.0.0/12). 비밀번호·권한 유지
#   sudo bash mariadb-harden.sh rollback-root [컨테이너=db]   # 되돌리기
# 인터넷에서 root 로그인을 막는다. 같은 Docker 네트워크의 php-fpm·phpMyAdmin 은 그대로 root 로 접속된다.
# VB.NET 등 외부 프로그램이 root 를 쓰고 있었다면 끊긴다 → rollback-root 후 전용 계정으로 바꿔야 한다.
set -euo pipefail
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
[ "$(id -u)" = 0 ] || { echo "sudo 로 실행하세요." >&2; exit 1; }
MODE="${1:-}"
C="${2:-db}"
INTERNAL="172.16.0.0/255.240.0.0"

sql() {
  docker exec -i "${C}" sh -c '
    pw="${MARIADB_ROOT_PASSWORD:-${MYSQL_ROOT_PASSWORD:-}}"
    cli=$(command -v mariadb || command -v mysql)
    MYSQL_PWD="$pw" "$cli" -uroot --table' <<<"$1" 2>&1 | { grep -v 'Using a password' || true; }
}
show_root() { sql "SELECT User, Host FROM mysql.user WHERE User='root' ORDER BY Host;"; }

internal_login_test() {
  # 같은 Docker 네트워크에서 root 로 접속되는지 (php-fpm·phpMyAdmin 과 같은 경로)
  local net img
  net="$(docker inspect -f '{{range $k, $v := .NetworkSettings.Networks}}{{$k}} {{end}}' "${C}" | awk '{print $1}')"
  img="$(docker inspect -f '{{.Config.Image}}' "${C}")"
  docker run --rm --network "${net}" -e MYSQL_PWD="$(docker exec "${C}" sh -c 'printf %s "${MARIADB_ROOT_PASSWORD:-${MYSQL_ROOT_PASSWORD:-}}"')" \
    --entrypoint sh "${img}" -c "\$(command -v mariadb || command -v mysql) -h ${C} -uroot -N -e 'select concat(\"내부망 root 접속 OK: \", current_user())'" 2>&1 | { grep -v 'Using a password' || true; }
}

case "${MODE}" in
  root-internal)
    echo "== 이 서버의 공인 IPv6 (있으면 Docker 가 IPv6 접속을 내부 주소로 바꿔 넘길 수 있어 주의)"
    ip -6 addr show scope global 2>/dev/null | grep -oE 'inet6 [0-9a-f:]+' || echo "  없음"
    echo "== 변경 전"; show_root
    n="$(sql "SELECT COUNT(*) c FROM mysql.user WHERE User='root' AND Host='%';" | grep -oE '[0-9]+' | tail -1)"
    if [ "${n}" = 1 ]; then
      sql "RENAME USER 'root'@'%' TO 'root'@'${INTERNAL}'; FLUSH PRIVILEGES;"
      logger -t hihing-security -- "mariadb ${C}: root@% -> root@${INTERNAL}"
    else
      echo "root@'%' 가 없습니다 (이미 적용됐거나 다른 구성)."
    fi
    echo "== 변경 후"; show_root
    internal_login_test
    ;;
  rollback-root)
    sql "RENAME USER 'root'@'${INTERNAL}' TO 'root'@'%'; FLUSH PRIVILEGES;"
    logger -t hihing-security -- "mariadb ${C}: root rollback to %"
    show_root
    ;;
  *)
    echo "usage: sudo bash $0 root-internal|rollback-root [컨테이너=db]" >&2; exit 1 ;;
esac
