#!/bin/bash
# 운영 구 스택 Redis(hihing-redis-1) 비밀번호 교체 (2026-11-07 보안 진단).
# 외부 공개 기간에 무차별 대입 52만 건이 있었고, 기존 비밀번호는 11자로 약하다.
#
# 운영 서버에서 hsmaster 로 실행 (sudo 불필요):
#   bash ~/rotate-legacy-redis-password.sh
#
# - 새 비밀번호(영숫자 40자)는 서버에서 만들고 화면에 출력하지 않는다.
# - 바꾸는 곳: /home/hihing/.env, /home/hihing/market_backend/.env 의 REDIS_PASSWORD,
#   docker-compose.yml 의 redis command (평문 → ${REDIS_PASSWORD} 참조).
# - redis 재생성(수 초) 후 market_backend 재시작(약 20초 중단).
# - 되돌리기: 출력되는 백업 폴더의 세 파일을 제자리에 복사하고
#   `docker compose up -d --no-deps --no-build redis && docker restart hihing_market_backend_1`
set -euo pipefail
cd /home/hihing

ts="$(date +%Y%m%d%H%M%S)"
bk="/home/hihing/.redis-rotate-backup-${ts}"
mkdir -m 700 "${bk}"
cp -p .env "${bk}/root.env"
cp -p market_backend/.env "${bk}/market_backend.env"
cp -p docker-compose.yml "${bk}/docker-compose.yml"
echo "백업: ${bk}"

old="$(docker inspect -f '{{index .Config.Cmd 2}}' hihing-redis-1)"
# (tr </dev/urandom | head 는 pipefail 에서 SIGPIPE 로 스크립트가 조용히 멈춘다 — python secrets 사용)
NEWPW="$(python3 -c 'import secrets,string; a=string.ascii_letters+string.digits; print("".join(secrets.choice(a) for _ in range(40)))')"
[ "${#NEWPW}" = 40 ] || { echo "비밀번호 생성 실패" >&2; exit 1; }

# 데이터 보존: 현재 상태를 디스크에 저장
docker exec -e REDISCLI_AUTH="${old}" hihing-redis-1 redis-cli SAVE >/dev/null

NEWPW="${NEWPW}" python3 - <<'PY'
import os, re, pathlib
pw = os.environ["NEWPW"]

def set_env(path):
    p = pathlib.Path(path)
    lines = p.read_text().splitlines(keepends=True)
    n = 0
    for i, l in enumerate(lines):
        m = re.match(r'^(REDIS_PASSWORD=)(["\']?)', l)
        if m:
            q = m.group(2)
            lines[i] = f"{m.group(1)}{q}{pw}{q}\n"
            n += 1
    assert n == 1, f"{path}: REDIS_PASSWORD 줄이 {n}개"
    p.write_text("".join(lines))

set_env("/home/hihing/.env")
set_env("/home/hihing/market_backend/.env")

c = pathlib.Path("/home/hihing/docker-compose.yml")
t = c.read_text()
t2, n = re.subn(r'^(    command: redis-server --requirepass)\s+\S+\s*$',
                r'\1 "${REDIS_PASSWORD}"', t, flags=re.M)
assert n == 1, f"compose redis command 줄이 {n}개"
c.write_text(t2)
PY
unset NEWPW

docker compose config -q
echo "redis 재생성"
docker compose up -d --no-deps --no-build redis
for _ in $(seq 1 30); do
  [ "$(docker inspect -f '{{.State.Health.Status}}' hihing-redis-1)" = healthy ] && break
  sleep 2
done
[ "$(docker inspect -f '{{.State.Health.Status}}' hihing-redis-1)" = healthy ] || { echo "redis 가 healthy 가 아닙니다" >&2; exit 1; }

new="$(docker inspect -f '{{index .Config.Cmd 2}}' hihing-redis-1)"
[ "${new}" != "${old}" ] || { echo "비밀번호가 바뀌지 않았습니다" >&2; exit 1; }
echo "키 수: $(docker exec -e REDISCLI_AUTH="${new}" hihing-redis-1 redis-cli DBSIZE)"

echo "market_backend 재시작"
start=$(date +%s)
docker restart hihing_market_backend_1 >/dev/null
for _ in $(seq 1 60); do
  [ "$(docker inspect -f '{{.State.Health.Status}}' hihing_market_backend_1)" = healthy ] && break
  sleep 2
done
echo "market_backend: $(docker inspect -f '{{.State.Health.Status}}' hihing_market_backend_1) ($(( $(date +%s) - start ))초)"
sleep 3
echo "redis 접속 클라이언트: $(docker exec -e REDISCLI_AUTH="${new}" hihing-redis-1 redis-cli CLIENT LIST | grep -c 'addr=172.18.0.3')"
echo "인증 실패(재생성 이후): $(docker exec -e REDISCLI_AUTH="${new}" hihing-redis-1 redis-cli INFO errorstats | grep -oE 'errorstat_WRONGPASS:count=[0-9]+' || echo 0)"
docker exec -e REDISCLI_AUTH="${old}" hihing-redis-1 redis-cli PING 2>&1 | grep -q WRONGPASS \
  && echo "이전 비밀번호 거부: ok"

# Redis 재생성 직후에는 정상이다가 몇 분 뒤 멈춘 일이 있어(2026-11-07) 30초 뒤 한 번 더 확인한다.
sleep 30
code="$(docker exec hihing_market_backend_1 curl -s -o /dev/null -m 10 -w '%{http_code}' http://localhost:3000/api/public/auth-keys || true)"
echo "market_backend 30초 뒤 응답: ${code}"
[ "${code}" = 200 ] || echo "경고: 응답 이상. docker restart hihing_market_backend_1 로 다시 시작하세요." >&2
