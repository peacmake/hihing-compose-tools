#!/bin/bash
# icrf.kr 서버 보안 조치 (2026-11-07). icrf 서버에서 실행:
#   sudo bash icrf-fix.sh brotli   # nginx 에서 brotli 압축 요청 본문 차단 (Node2Shell 임시 방어, nginx 1~2초 재시작)
#   sudo bash icrf-fix.sh upgrade  # main-prod 받아 Node 22.23.4·Next 16.4.3 로 재빌드·재기동 (앱이 몇 분 멈춤)
#   sudo bash icrf-fix.sh apex     # https://icrf.kr 인증서 발급 (ICRF_SITES 에 추가, nginx 1~2초 재생성)
# Node 20 은 Node2Shell(CVE-2026-111497) 패치가 없어 Node 22.23.4 로 올리기 전까지 이 차단이 유일한 방어다.
# 되돌리기: 출력되는 백업 파일을 scripts/nginx-render-sites.sh 로 복사 후 docker restart icrf-nginx
set -euo pipefail
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
[ "$(id -u)" = 0 ] || { echo "sudo 로 실행하세요." >&2; exit 1; }
INFRA=/home/icrf/icrf/iCRF-infra
RENDER="${INFRA}/scripts/nginx-render-sites.sh"

case "${1:-}" in
  brotli)
    bk="${RENDER}.bak-$(date +%Y%m%d%H%M%S)"
    cp -p "${RENDER}" "${bk}"
    echo "백업: ${bk}"
    RENDER="${RENDER}" python3 - <<'PY'
import os, pathlib
p = pathlib.Path(os.environ["RENDER"]); t = p.read_text()
if "HIHING-BROTLI" in t:
    print("이미 적용됨")
else:
    anchor = "    client_max_body_size 5m;\n"
    assert t.count(anchor) == 1, "client_max_body_size 줄을 찾지 못했습니다"
    add = (anchor +
           "\n    # HIHING-BROTLI 2026-11-07: Node2Shell(CVE-2026-111497) 임시 차단 — brotli 압축 요청 본문 거부\n"
           "    if (\\$http_content_encoding ~* \"(^|[\\s,])br(\\s*\\$|[\\s,;])\") { return 415; }\n")
    p.write_text(t.replace(anchor, add))
    print("적용:", p)
PY
    chown --reference="${bk}" "${RENDER}"; chmod --reference="${bk}" "${RENDER}"
    sh -n "${RENDER}"
    # 파일 하나를 바인드한 컨테이너는 재시작해야 바뀐 파일을 본다
    docker restart icrf-nginx >/dev/null
    for _ in $(seq 1 15); do docker exec icrf-nginx nginx -t >/dev/null 2>&1 && break; sleep 1; done
    docker exec icrf-nginx nginx -t
    sleep 1
    for h in www.icrf.kr demo.icrf.kr cros.icrf.kr; do
      n="$(curl -sk -o /dev/null -m 8 -w '%{http_code}' --resolve "${h}:443:127.0.0.1" "https://${h}/")"
      b="$(curl -sk -o /dev/null -m 8 -w '%{http_code}' --resolve "${h}:443:127.0.0.1" -X POST -H 'Content-Encoding: br' --data-binary x "https://${h}/api/health")"
      g="$(curl -sk -o /dev/null -m 8 -w '%{http_code}' --resolve "${h}:443:127.0.0.1" -X POST -H 'Content-Encoding: gzip' --data-binary x "https://${h}/api/health")"
      echo "  ${h}: 일반 ${n} / br ${b}(415 이어야 함) / gzip ${g}"
    done
    ;;
  upgrade)
    # main-prod 의 보안 업그레이드(Node 22.23.4, Next 16.4.3)를 받아 다시 빌드·기동한다.
    # 컨테이너가 시작하면서 npm run build 를 하므로 프런트·백엔드가 몇 분 멈춘다.
    BASE=/home/icrf/icrf
    OWNER="$(stat -c %U "${BASE}/iCRF-app")"
    if docker compose version >/dev/null 2>&1; then DC=(docker compose); else DC=(docker-compose); fi
    declare -A WANT=([iCRF-app]=83db480 [iCRF-demo]=911424f)
    # 1) 코드 받기 (작업 폴더에 고친 내용이 있으면 멈춘다)
    for r in iCRF-app iCRF-demo; do
      d="${BASE}/${r}"
      dirty="$(sudo -u "${OWNER}" git -C "${d}" status --porcelain --untracked-files=no)"
      [ -z "${dirty}" ] || { echo "${r}: 커밋되지 않은 변경이 있어 멈춥니다:"; echo "${dirty}"; exit 1; }
      br="$(sudo -u "${OWNER}" git -C "${d}" rev-parse --abbrev-ref HEAD)"
      [ "${br}" = main-prod ] || { echo "${r}: 현재 브랜치가 ${br} 입니다 (main-prod 여야 함)"; exit 1; }
      before="$(sudo -u "${OWNER}" git -C "${d}" rev-parse --short HEAD)"
      # 서버에는 GitHub 로그인 정보가 없다 → 홈의 <저장소>.bundle 에서 받는다 (없으면 origin 시도)
      bundle="$(getent passwd "${OWNER}" | cut -d: -f6)/${r}.bundle"
      if [ -f "${bundle}" ]; then
        sudo -u "${OWNER}" -H git -C "${d}" bundle verify -q "${bundle}"
        sudo -u "${OWNER}" -H git -C "${d}" fetch -q "${bundle}" main-prod
      else
        sudo -u "${OWNER}" -H git -C "${d}" fetch -q origin main-prod
      fi
      sudo -u "${OWNER}" -H git -C "${d}" merge -q --ff-only FETCH_HEAD
      after="$(sudo -u "${OWNER}" git -C "${d}" rev-parse --short HEAD)"
      echo "${r}: ${before} → ${after}  (되돌리기: git reset --hard ${before} 후 다시 빌드)"
      sudo -u "${OWNER}" git -C "${d}" merge-base --is-ancestor "${WANT[$r]}" HEAD || { echo "${r}: 업그레이드 커밋 ${WANT[$r]} 이 없습니다"; exit 1; }
    done
    # 2) 다시 빌드·기동 (app: backend 가 healthy 가 되면 frontend 가 뜬다)
    start=$(date +%s)
    (cd "${BASE}/iCRF-app" && "${DC[@]}" -f docker-compose.yml -f docker-compose.prod.yml up -d --build)
    (cd "${BASE}/iCRF-demo" && "${DC[@]}" -f docker-compose.yml -f docker-compose.prod.yml up -d --build)
    echo "기동 대기 (컨테이너 안에서 빌드하므로 몇 분 걸림)"
    for _ in $(seq 1 90); do
      s="$(for c in icrf-main-backend icrf-main-frontend icrf-demo-frontend; do docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "${c}" 2>/dev/null; done | sort -u | paste -sd,)"
      # healthcheck 가 있는 컨테이너가 starting 을 벗어나면 다음으로 (demo 는 healthcheck 가 없어 running)
      case "${s}" in *starting*) sleep 10 ;; *) break ;; esac
    done
    echo "상태: ${s} ($(( $(date +%s) - start ))초)"
    # 3) nginx 가 새 컨테이너 주소를 읽게
    docker exec icrf-nginx nginx -t >/dev/null 2>&1 && docker exec icrf-nginx nginx -s reload && sleep 2
    # demo 는 healthcheck 가 없으므로 실제 응답이 올 때까지 (최대 5분)
    for _ in $(seq 1 30); do
      [ "$(curl -sk -o /dev/null -m 8 -w '%{http_code}' --resolve demo.icrf.kr:443:127.0.0.1 https://demo.icrf.kr/)" = 200 ] && break
      sleep 10
    done
    # 4) 확인
    for c in icrf-main-backend icrf-main-frontend icrf-demo-frontend; do
      echo "  ${c}: $(docker exec "${c}" node -v 2>/dev/null) $(docker exec "${c}" sh -c 'grep -m1 "\"version\"" node_modules/next/package.json 2>/dev/null | grep -oE "[0-9][^\"]*"' | sed 's/^/next /')"
    done
    for h in www.icrf.kr demo.icrf.kr cros.icrf.kr; do
      echo "  ${h}: $(curl -sk -o /dev/null -m 15 -w '%{http_code}' --resolve "${h}:443:127.0.0.1" "https://${h}/") / br $(curl -sk -o /dev/null -m 8 -w '%{http_code}' --resolve "${h}:443:127.0.0.1" -X POST -H 'Content-Encoding: br' --data-binary x "https://${h}/api/health")"
    done
    ;;
  apex)
    # https://icrf.kr (www 없는 주소) 에 인증서가 없어 다른 도메인 인증서가 나가던 문제.
    # ICRF_SITES 에 icrf.kr 을 넣고 프로젝트의 init-letsencrypt.sh 로 그 도메인만 새로 발급한다 (기존 인증서는 건너뜀).
    # nginx 가 1~2초 다시 만들어진다. www 와 같은 앱을 보여 준다.
    cd "${INFRA}"
    envf="${INFRA}/.env"
    bk="${envf}.bak-$(date +%Y%m%d%H%M%S)"
    cp -p "${envf}" "${bk}"; echo "백업: ${bk}"
    ENVF="${envf}" python3 - <<'PYA'
import os, re, pathlib
p = pathlib.Path(os.environ["ENVF"]); t = p.read_text()
m = re.search(r'^ICRF_SITES=(["\']?)(.*?)\1[ \t]*$', t, re.M)
assert m, "ICRF_SITES 줄이 없습니다"
q, val = m.group(1), m.group(2)
if any(e.split("=", 1)[0] == "icrf.kr" for e in val.split()):
    print("이미 ICRF_SITES 에 icrf.kr 이 있습니다")
else:
    new = f"ICRF_SITES={q}{val} icrf.kr=icrf-main-frontend:3000{q}"
    p.write_text(t[:m.start()] + new + t[m.end():])
    print("ICRF_SITES 에 icrf.kr 추가")
PYA
    grep -E '^ICRF_SITES=' "${envf}" | sed 's/^/  /'
    bash ./scripts/init-letsencrypt.sh
    sleep 2
    echo | openssl s_client -connect 127.0.0.1:443 -servername icrf.kr 2>/dev/null | openssl x509 -noout -subject -enddate | sed 's/^/  icrf.kr 인증서: /'
    for h in icrf.kr www.icrf.kr demo.icrf.kr cros.icrf.kr; do
      echo "  ${h}: $(curl -s -o /dev/null -m 15 -w '%{http_code}' --resolve "${h}:443:127.0.0.1" "https://${h}/") (인증서 검증 포함)"
    done
    ;;
  *)
    echo "usage: sudo bash $0 brotli|upgrade|apex" >&2; exit 1 ;;
esac
