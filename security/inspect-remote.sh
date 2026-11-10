#!/bin/bash
# inspect-host-keys.sh 가 대상 서버에 올려 sudo 로 실행한다. 읽기만 한다. (2026-11-07)
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
hr() { printf '\n== %s\n' "$*"; }
t() { timeout "$@"; }

hr "$(hostname) / $(. /etc/os-release; echo "${PRETTY_NAME}") / 커널 $(uname -r) / 부팅 $(uptime -s) / IP $(hostname -I)"

hr "모든 계정의 authorized_keys (지문·이름표)"
for f in /root/.ssh/authorized_keys /home/*/.ssh/authorized_keys; do
  [ -f "${f}" ] || continue
  echo "-- ${f}"; ssh-keygen -lf "${f}" 2>&1
done

hr "sshd 설정"
sshd -T 2>/dev/null | grep -E '^(port|passwordauthentication|permitrootlogin|pubkeyauthentication) '

hr "모든 주소(0.0.0.0/::)와 공인·사설 IP 에서 받는 포트"
ss -tlnpH 2>/dev/null | awk '$4 !~ /^127\.|^\[::1\]/ {print $4, $6}' | sort -u

hr "docker 공개 포트"
if command -v docker >/dev/null; then
  docker ps --format '{{.Names}}\t{{.Image}}\t{{.Ports}}' | awk -F'\t' '$3 != ""'
else
  echo "(docker 없음)"
fi

hr "compose 프로젝트 (폴더 · 설정 파일 · 컨테이너)"
if command -v docker >/dev/null; then
  docker ps --format '{{.Label "com.docker.compose.project.working_dir"}}|{{.Label "com.docker.compose.project.config_files"}}|{{.Names}}' \
    | awk -F'|' '{k=$1" · "$2; c[k]=c[k]" "$3} END {for (k in c) print "  " k " →" c[k]}'
  hr "nginx 컨테이너 설정 파일 위치"
  for c in $(docker ps --format '{{.Names}} {{.Image}}' | awk '$2 ~ /nginx/ {print $1}'); do
    docker inspect -f '{{range .Mounts}}{{.Source}} -> {{.Destination}}{{"\n"}}{{end}}' "${c}" | grep -E 'conf|nginx' | sed "s/^/  ${c}: /"
  done
fi

hr "런타임 버전 — 호스트"
for c in node php nginx apache2 httpd mysql psql redis-server; do
  command -v "${c}" >/dev/null || continue
  case "${c}" in
    node) v="$(node -v)";;
    php) v="$(php -r 'echo PHP_VERSION;')";;
    nginx) v="$(nginx -v 2>&1)";;
    apache2|httpd) v="$(${c} -v 2>/dev/null | head -1)";;
    *) v="$(${c} --version 2>/dev/null | head -1)";;
  esac
  echo "  ${c}: ${v}"
done
pgrep -a -f 'pm2|node |php-fpm|next-server|next start' 2>/dev/null | cut -c1-120 | head -10

hr "런타임 버전 — 컨테이너"
if command -v docker >/dev/null; then
  for c in $(docker ps --format '{{.Names}}'); do
    n="$(t 5 docker exec "${c}" node -v 2>/dev/null)" || n=""
    p="$(t 5 docker exec "${c}" php -r 'echo PHP_VERSION;' 2>/dev/null)" || p=""
    # 작업 폴더 기준으로 next·express·body-parser 버전 (Node2Shell: body-parser 2.x 는 br 요청 본문을 푼다)
    pk="$(t 8 docker exec "${c}" sh -c 'for d in "$(pwd)" /app /usr/src/app /srv/app /home/node/app; do [ -d "$d/node_modules" ] || continue; for m in next express body-parser; do f="$d/node_modules/$m/package.json"; [ -f "$f" ] && printf "%s %s " "$m" "$(grep -m1 "\"version\"" "$f" | grep -oE "[0-9][^\"]*")"; done; break; done' 2>/dev/null)" || pk=""
    [ -n "${n}${p}${pk}" ] && echo "  ${c}: ${n:+node ${n} }${p:+php ${p} }${pk}"
  done
fi

# (2026-11-08) 디스크 전체 find 는 파일이 많은 서버에서 입출력을 막아 앱이 멈춘 일이 있어 뺐다.
# 호스트에서 직접 도는 node 앱은 위 '런타임 버전 — 호스트' 의 프로세스 목록으로 본다.

hr "OS 업데이트·재부팅"
echo "  대기 업데이트: $(apt-get -s upgrade 2>/dev/null | grep -c '^Inst ')"
[ -f /var/run/reboot-required ] && echo "  재부팅 필요" || echo "  재부팅 불필요"

hr "fail2ban / 최근 7일 로그인 실패"
systemctl is-active fail2ban 2>/dev/null || true
t 60 journalctl -q --no-pager --since "7 days ago" -t sshd -t sshd-session -g "Failed password|Invalid user" 2>/dev/null | wc -l

hr "최근 30일 로그인 성공 (방식 계정 IP)"
t 60 journalctl -q --no-pager --since "30 days ago" -t sshd -t sshd-session -g "Accepted " 2>/dev/null \
  | grep -oE "Accepted [a-z-]+ for [^ ]+ from [0-9a-fA-F.:]+" | awk '{print $2, $4, $6}' | sort | uniq -c | sort -rn | head -10
