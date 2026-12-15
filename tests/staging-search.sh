#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
docker run --rm -i --network none -v "$PWD/security:/etc/nginx/server.conf:ro" nginx:1.30.8-alpine sh -se <<'CONTAINER'
cat >/etc/nginx/conf.d/default.conf <<'NGINX'
server {
    listen 80;
    server_name tv-hs.hihing.co.kr on-hs.hihing.co.kr www-hs.hihing.co.kr platform-hs.hihing.co.kr;
    include /etc/nginx/server.conf/staging-search.inc;
    location / { return 200 'upstream'; }
    location /_next/ { add_header Cache-Control immutable; return 200 'static'; }
}
server {
    listen 80;
    server_name tv.hihing.co.kr;
    location / { return 200 'live'; }
}
NGINX
nginx -t
nginx
check() {
    result=$(printf 'GET %s HTTP/1.0\r\nHost: %s.hihing.co.kr\r\nReferer: https://%s/\r\n%b\r\n' "$3" "$1" "$2" "${5:-}" | nc 127.0.0.1 80)
    echo "$result" | grep -F "$4" >/dev/null || { echo "$result"; exit 1; }
    case "$1" in
        *-hs) echo "$result" | grep -Fi 'X-Robots-Tag: noindex, nofollow' >/dev/null ;;
        *) if echo "$result" | grep -qi noindex; then exit 1; fi ;;
    esac
}
check tv-hs www.google.co.kr '/live?code=example' 'Location: https://tv.hihing.co.kr/#'
check on-hs m.search.naver.com /competitions 'Location: https://on.hihing.co.kr/#'
check www-hs search.naver.com '/auth/login?hihingService=tv' 'Location: https://tv.hihing.co.kr/#'
check tv-hs www.google.com.attacker.example /live upstream
check tv-hs www.google.com /api/v1/tv upstream
check tv-hs www.google.com /_next/static static
check www-hs accounts.google.com /auth/callback/google upstream
check www-hs www.google.com /auth/callback/google upstream
check on-hs www.google.com /robots.txt 'User-agent: *'
check on-hs www.google.com /sitemap.xml '410 Gone'
check www-hs tv-hs.hihing.co.kr /auth/login '히힝 개발 서버' 'Accept: text/html\r\n'
check www-hs tv-hs.hihing.co.kr /auth/join upstream 'Accept: text/html\r\nCookie: hs_notice_seen=yes\r\n'
check tv www.google.com /live live
echo 'PASS staging search policy'
CONTAINER
