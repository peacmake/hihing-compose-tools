#!/bin/bash
# aslift 서버 보안 조치 (2026-11-07). aslift 서버에서 실행:
#   sudo bash aslift-fix.sh pma        # phpMyAdmin 을 허용 IP 에서만 (기본: 사무실 211.181.47.202)
#   sudo ALLOW_IPS="211.181.47.202 1.2.3.4" bash aslift-fix.sh pma
#   sudo bash aslift-fix.sh restart    # nginx·pma 를 재부팅 후 자동 기동 (지금 컨테이너는 중단 없이 docker update, compose 에도 기록)
#   sudo bash aslift-fix.sh swap       # 스왑 2GB 추가 (메모리 1.9GB·스왑 없음 → 빌드 중 OOM 으로 서버가 멈춘 적 있음, 2026-11-07)
#   sudo bash aslift-fix.sh php        # PHP 8.2.30 → 8.2.35 (PHP2Shell), expose_php·upload_progress 끔. php-fpm 수 초 재생성
#                                      # 스왑이 없으면 빌드하지 않는다
# 되돌리기: 출력되는 백업 폴더의 파일을 제자리에 복사 후
#   pma: docker exec nginx nginx -s reload
#   php: cd /home/aslift && docker rm -f php-fpm && docker-compose up -d --build --no-deps php-fpm && docker exec nginx nginx -s reload
set -euo pipefail
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
[ "$(id -u)" = 0 ] || { echo "sudo 로 실행하세요." >&2; exit 1; }
APP=/home/aslift
MODE="${1:-}"
ts="$(date +%Y%m%d%H%M%S)"
bk="${APP}/.security-backup-${ts}"

backup() { mkdir -p "${bk}"; chmod 700 "${bk}"; for f in "$@"; do cp -p "${f}" "${bk}/"; done; echo "백업: ${bk}"; }

case "${MODE}" in
  pma)
    ALLOW_IPS="${ALLOW_IPS:-211.181.47.202}"
    confs=("${APP}"/nginx/server.conf/*.conf)
    backup "${confs[@]}"
    rule=""
    for ip in ${ALLOW_IPS}; do rule="${rule}            allow ${ip};\n"; done
    rule="${rule}            deny all;"
    for f in "${confs[@]}"; do
      grep -q 'HIHING-PMA-ALLOW' "${f}" && { echo "이미 적용됨: ${f}"; continue; }
      # location ^~ /phpmyadmin/ { 바로 다음 줄에 허용 목록을 넣는다
      sed -i -E "s|^([[:space:]]*location \^~ /phpmyadmin/ \{)\$|\\1\n            # HIHING-PMA-ALLOW 2026-11-07: phpMyAdmin 은 허용 IP 에서만\n${rule}|" "${f}"
      chown --reference="${bk}/$(basename "${f}")" "${f}"
      echo "적용: ${f} ($(grep -c 'HIHING-PMA-ALLOW' "${f}")곳)"
    done
    docker exec nginx nginx -t
    docker exec nginx nginx -s reload
    sleep 1
    for h in www.aslift.n-e.kr www.aslift.kro.kr; do
      echo "  ${h} /phpmyadmin/ (서버 자신에서) → $(curl -sk -o /dev/null -m 8 -w '%{http_code}' --resolve "${h}:443:127.0.0.1" "https://${h}/phpmyadmin/")  / → $(curl -sk -o /dev/null -m 8 -w '%{http_code}' --resolve "${h}:443:127.0.0.1" "https://${h}/")"
    done
    ;;

  restart)
    cf="${APP}/docker-compose.yml"
    backup "${cf}"
    for svc in nginx pma; do
      # 해당 서비스 블록에 restart 가 없으면 container_name 다음 줄에 넣는다
      SVC="${svc}" CF="${cf}" python3 - <<'PYR'
import os, re, pathlib
svc, p = os.environ["SVC"], pathlib.Path(os.environ["CF"])
t = p.read_text()
m = re.search(r'^(  ' + re.escape(svc) + r':\n)((?:(?!  \S).*\n|\n)*)', t, re.M)
assert m, f"{svc} 서비스를 찾지 못했습니다"
block = m.group(2)
if re.search(r'^    restart:', block, re.M):
    print(f"{svc}: compose 에 이미 restart 있음")
else:
    nb, n = re.subn(r'^(    container_name: .*\n)', r'\1    restart: always  # 2026-11-07 재부팅 후 자동 기동\n', block, count=1, flags=re.M)
    assert n == 1, f"{svc}: container_name 줄이 없습니다"
    p.write_text(t[:m.start(2)] + nb + t[m.end(2):])
    print(f"{svc}: compose 에 restart: always 추가")
PYR
    done
    chown --reference="${bk}/docker-compose.yml" "${cf}"
    if docker compose version >/dev/null 2>&1; then DC=(docker compose); else DC=(docker-compose); fi
    (cd "${APP}" && "${DC[@]}" config -q) && echo "compose 문법 OK"
    docker update --restart=always nginx pma >/dev/null
    for c in db php-fpm nginx pma; do
      echo "  ${c}: $(docker inspect -f '{{.HostConfig.RestartPolicy.Name}} / {{.State.Status}}' "${c}")"
    done
    ;;

  swap)
    if [ "$(swapon --noheadings | wc -l)" -gt 0 ]; then
      echo "이미 스왑이 있습니다:"; swapon --show; free -h; exit 0
    fi
    fallocate -l 2G /swapfile || dd if=/dev/zero of=/swapfile bs=1M count=2048
    chmod 600 /swapfile
    mkswap /swapfile >/dev/null
    swapon /swapfile
    grep -q '^/swapfile ' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
    echo "스왑 2GB 추가 (재부팅 후에도 유지)"
    free -h
    ;;

  php)
    if [ "$(swapon --noheadings | wc -l)" = 0 ] && [ "${FORCE:-0}" != 1 ]; then
      echo "스왑이 없습니다. 빌드 중 메모리가 바닥나 서버가 멈출 수 있어 중단합니다. 먼저: sudo bash $0 swap" >&2
      exit 1
    fi
    df="${APP}/php-fpm/Dockerfile"
    backup "${df}" "${APP}/docker-compose.yml"
    if ! grep -q 'HIHING-PHP2SHELL' "${df}"; then
      sed -i -E 's#^FROM php:8\.2-fpm$#FROM php:8.2.35-fpm-bookworm#' "${df}"
      # php.ini 설정 줄 뒤에 두 줄 추가
      sed -i -E 's#^(    && echo "date.timezone = Asia/Seoul" >> /usr/local/etc/php/php.ini \\)$#\1\n    \&\& echo "expose_php = Off" >> /usr/local/etc/php/php.ini \\\n    \&\& echo "session.upload_progress.enabled = Off" >> /usr/local/etc/php/php.ini \\#' "${df}"
      sed -i '1i # HIHING-PHP2SHELL 2026-11-07: PHP 8.2.35 고정(CVE-2026-109618/109619), expose_php·upload_progress Off' "${df}"
      chown --reference="${bk}/Dockerfile" "${df}"
    fi
    # 기존(8.2.30) 이미지와 같은 Debian 12 계열로. trixie 는 cron 설치 때 systemd 까지 깔려 무겁다
    sed -i -E 's#^FROM php:8\.2\.35-fpm$#FROM php:8.2.35-fpm-bookworm#' "${df}"
    grep -nE '^FROM|expose_php|upload_progress' "${df}"
    cd "${APP}"
    # 이 서버는 docker compose(v2)가 없을 수 있다 → docker-compose(v1) 사용
    if docker compose version >/dev/null 2>&1; then DC=(docker compose); else DC=(docker-compose); fi
    echo "compose: ${DC[*]} / 기존 컨테이너 프로젝트 — php-fpm: $(docker inspect -f '{{index .Config.Labels "com.docker.compose.project"}}' php-fpm 2>/dev/null), nginx: $(docker inspect -f '{{index .Config.Labels "com.docker.compose.project"}}' nginx 2>/dev/null)"
    "${DC[@]}" build --pull php-fpm
    start=$(date +%s)
    # v1 은 최신 Docker 에서 기존 컨테이너 재생성 때 'ContainerConfig' 오류가 나므로 먼저 지우고 새로 만든다 (수 초 중단)
    docker rm -f php-fpm >/dev/null 2>&1 || true
    "${DC[@]}" up -d --no-deps php-fpm
    for _ in $(seq 1 30); do
      [ "$(docker inspect -f '{{.State.Health.Status}}' php-fpm 2>/dev/null)" = healthy ] && break
      sleep 2
    done
    echo "php-fpm: $(docker inspect -f '{{.State.Health.Status}}' php-fpm) ($(( $(date +%s) - start ))초)"
    docker exec php-fpm php -r 'echo "PHP ".PHP_VERSION." expose_php=".ini_get("expose_php")." upload_progress=".ini_get("session.upload_progress.enabled")."\n";'
    echo "nginx 에서 php-fpm 이름 확인: $(docker exec nginx getent hosts php-fpm 2>/dev/null | awk '{print $1}' || echo 실패)"
    # nginx 는 시작할 때 upstream 이름을 IP 로 고정하므로 새 php-fpm IP 를 읽게 reload
    docker exec nginx nginx -t >/dev/null 2>&1 && docker exec nginx nginx -s reload && sleep 1
    echo "사이트 → $(curl -sk -o /dev/null -m 8 -w '%{http_code}' --resolve www.aslift.n-e.kr:443:127.0.0.1 https://www.aslift.n-e.kr/)"
    curl -skI -m 8 --resolve www.aslift.n-e.kr:443:127.0.0.1 https://www.aslift.n-e.kr/ | grep -i '^x-powered-by' || echo "X-Powered-By 헤더 없음"
    ;;

  *)
    echo "usage: sudo bash $0 pma|restart|swap|php" >&2; exit 1 ;;
esac
