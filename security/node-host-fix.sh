#!/bin/bash
# 서버에 직접 설치된 Node(컨테이너 밖)를 점검하고 정리한다. (Node2Shell 대응, 2026-11-08)
#   sudo bash node-host-fix.sh              # 점검만 한다. 아무것도 바꾸지 않는다.
#   sudo bash node-host-fix.sh nvm          # nvm 으로 설치된 22 이하(20·18 포함)를 22.23.4 로 올리고 이전 버전을 지운다(전역 npm 패키지는 옮김)
#   sudo bash node-host-fix.sh apt-remove   # apt 의 nodejs·npm·libnode* 를 지운다. cron·systemd·실행 중 프로세스가 쓰거나, Node 와 관계없는 패키지까지 지워지게 되면 멈춘다.
# 디스크 전체를 훑지 않는다. 정해진 위치(/usr/bin, /usr/local, nvm)와 cron·systemd 설정만 본다.
set -uo pipefail
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
TARGET=22.23.4
MODE="${1:-check}"
[ "$(id -u)" -eq 0 ] || { echo "sudo 로 실행하세요." >&2; exit 1; }

host_node_procs() {  # 컨테이너 밖에서 node 로 실행 중인 프로세스
  for p in /proc/[0-9]*; do
    e="$(readlink "${p}/exe" 2>/dev/null)" || continue
    case "${e}" in */node|*/node-*) ;; *) continue ;; esac
    grep -qE 'docker|containerd|kubepods' "${p}/cgroup" 2>/dev/null && continue
    printf '%s %s %s %s\n' "${p#/proc/}" "$(stat -c %U "${p}")" "${e}" "$(tr '\0' ' ' < "${p}/cmdline" | cut -c1-100)"
  done
}

node_refs() {  # cron·systemd 에서 node/npm/npx/pm2/nvm 을 부르는 설정 파일
  # cron: 'node 앱.js' 처럼 명령으로 쓰인 경우만 (iscsiadm '-m node --...' 같은 옵션 값은 제외)
  #       'docker exec 컨테이너 pm2 ...' 처럼 컨테이너 안에서 실행하는 줄은 서버의 Node 를 쓰지 않으므로 뺀다
  for f in /etc/crontab /etc/cron.d/* /var/spool/cron/crontabs/*; do
    [ -f "${f}" ] || continue
    grep -vE '^[[:space:]]*#|docker([[:space:]]+compose)?[[:space:]]+(exec|run)|docker-compose[[:space:]]+(exec|run)' "${f}" 2>/dev/null \
      | grep -qE '(/|[[:space:]])(node|nodejs|npm|npx|pm2)[[:space:]]+[^-[:space:]]|/\.nvm/' && echo "${f}"
  done
  # systemd: ExecStart 의 첫 명령이 node/npm/npx/pm2 이거나 nvm 경로를 쓰는 경우만
  grep -lsE '^Exec(Start|StartPre|StartPost)=[-@+!:]*([^ ]*/)?(node|nodejs|npm|npx|pm2)( |$)|/\.nvm/' /etc/systemd/system/*.service /etc/systemd/system/*/*.service /home/*/.config/systemd/user/*.service 2>/dev/null
}

echo "== 서버에 설치된 Node"
for b in /usr/bin/node /usr/local/bin/node /home/*/.nvm/versions/node/*/bin/node /root/.nvm/versions/node/*/bin/node; do
  [ -x "${b}" ] && printf '  %-58s %s\n' "${b}" "$("${b}" -v 2>/dev/null)"
done
echo "== apt 패키지"
PKGS="$(dpkg-query -W -f='  ${Package} ${Version} ${db:Status-Abbrev}\n' nodejs npm 'libnode*' 2>/dev/null | grep ' ii' || true)"
echo "${PKGS:-  (설치된 nodejs 패키지 없음)}"
if dpkg -s nodejs >/dev/null 2>&1; then
  echo "  설치 가능한 최신: $(apt-cache policy nodejs 2>/dev/null | awk '/Candidate:/{print $2}')  (설치된 것과 같으면 apt 로는 더 올릴 수 없음)"
  RDEPS="$(apt-cache rdepends --installed nodejs 2>/dev/null | tail -n +3 | sed 's/^[ |]*//' | sort -u | grep -vxE 'npm|node-.*|libnode.*|nodejs' | tr '\n' ' ' || true)"
  echo "  nodejs 를 필요로 하는 다른 설치 패키지: ${RDEPS:-(없음)}"
fi
echo "== node 를 부르는 cron·systemd 설정"
REFS="$(node_refs)"; echo "${REFS:-  (없음)}" | sed 's/^\//  \//'
ls -d /home/*/.pm2 /root/.pm2 2>/dev/null | sed 's/^/  pm2 기록 폴더: /'
echo "== 컨테이너 밖에서 실행 중인 node 프로세스"
PROCS="$(host_node_procs)"; echo "${PROCS:-  (없음)}"

case "${MODE}" in
  check)
    echo
    echo "점검만 했습니다. nvm Node 가 ${TARGET} 보다 낮으면(20·18 포함) 'nvm', apt nodejs 를 쓰는 곳이 없으면 'apt-remove' 를 붙여 다시 실행하세요."
    ;;
  nvm)
    echo; echo "== nvm Node → ${TARGET}"
    changed=0
    for d in /root/.nvm /home/*/.nvm; do
      [ -s "${d}/nvm.sh" ] || continue
      owner="$(stat -c %U "${d}")"
      for v in $(ls "${d}/versions/node" 2>/dev/null); do
        # 22 이하(지원 종료된 20·18·16 포함)는 22.23.4 로 올린다. 24 이상은 수정판 기준이 달라(24.22.1·26.12.1) 건드리지 않는다.
        case "${v}" in v22.*|v20.*|v18.*|v16.*) ;; *) echo "  ${d}: ${v} 는 24 이상이라 건드리지 않음(24.22.1·26.12.1 이상이면 안전)"; continue ;; esac
        [ "${v}" = "v${TARGET}" ] && continue
        if [ "$(printf '%s\n%s\n' "${v#v}" "${TARGET}" | sort -V | tail -1)" = "${v#v}" ]; then echo "  ${d}: ${v} 는 ${TARGET} 이상"; continue; fi
        echo "  ${d} (${owner}): ${v} → v${TARGET}"; changed=1
        sudo -u "${owner}" -H bash -c "export NVM_DIR='${d}'; . '${d}/nvm.sh'; nvm install ${TARGET} --reinstall-packages-from=${v#v} >/dev/null && nvm alias default ${TARGET} >/dev/null && nvm uninstall ${v#v} >/dev/null && echo \"    완료: \$(nvm current), 전역 패키지 \$(npm ls -g --depth=0 2>/dev/null | tail -n +2 | tr -d '├└─ ' | tr '\n' ' ')\"" \
          || echo "    실패 — ${v} 는 그대로 남아 있습니다."
      done
    done
    [ "${changed}" = 1 ] || echo "  바꿀 것 없음 (nvm 22 이하가 없거나 이미 ${TARGET})"
    ;;
  apt-remove)
    echo; echo "== apt Node 제거 (nodejs·npm·libnode*: 실제 Node 코드는 libnode 에 있음)"
    dpkg -s nodejs >/dev/null 2>&1 || dpkg -s libnode109 >/dev/null 2>&1 || { echo "  설치된 apt Node 가 없습니다."; exit 0; }
    [ -z "${REFS}" ] || { echo "  cron·systemd 에서 node 를 불러서 멈춥니다(위 목록 확인)."; exit 1; }
    if echo "${PROCS}" | awk '$3=="/usr/bin/node"' | grep -q .; then echo "  /usr/bin/node 로 실행 중인 프로세스가 있어 멈춥니다(위 목록 확인)."; exit 1; fi
    pk=""; for x in nodejs npm $(dpkg-query -W -f='${Package}\n' 'libnode*' 2>/dev/null); do dpkg -s "${x}" >/dev/null 2>&1 && pk="${pk} ${x}"; done
    # 먼저 시뮬레이션으로 함께 지워질 패키지를 보고, Node 관련(아래 목록)만 있을 때만 실제로 지운다
    SIM="$(apt-get -s remove ${pk} 2>/dev/null | awk '/^Remv/{print $2}')"
    # Node 로만 동작하는 패키지: node-*·libnode*·libjs-* 와, 데비안에 Node 도구로 들어 있는 JS CLI(webpack·eslint·terser 등)
    OK_RE='^(nodejs|nodejs-doc|npm|libnode.*|node-.*|libjs-.*|handlebars|gyp|uglifyjs.*|webpack|eslint|terser|rollup|coffeescript|typescript|yarnpkg|esbuild)$'
    OTHER="$(echo "${SIM}" | grep -vE "${OK_RE}" | tr '\n' ' ')"
    echo "  함께 지워질 패키지 $(echo "${SIM}" | grep -c .)개: $(echo "${SIM}" | tr '\n' ' ' | cut -c1-300)"
    [ -z "${OTHER// /}" ] || { echo "  Node 와 관계없는 패키지도 지워지게 돼서 멈춥니다: ${OTHER}"; exit 1; }
    MANUAL="$(apt-mark showmanual 2>/dev/null | grep -xF "$(echo "${SIM}")" | tr '\n' ' ')"
    echo "  이 중 사람이 직접 설치한 것(apt-mark manual): ${MANUAL:-(없음)}  — 나머지는 의존성으로 함께 깔린 것"
    echo "  지워질 JS 도구(명령어): $(echo "${SIM}" | grep -xE 'webpack|eslint|terser|rollup|coffeescript|typescript|yarnpkg|esbuild|handlebars|gyp|uglifyjs.*' | tr '\n' ' ')"
    apt-get remove -y ${pk} >/tmp/node-host-fix.apt.log 2>&1 || { echo "  apt-get remove 실패:"; tail -5 /tmp/node-host-fix.apt.log | sed 's/^/  /'; exit 1; }
    echo "  지웠습니다. 남은 /usr/bin/node: $([ -x /usr/bin/node ] && /usr/bin/node -v || echo 없음)"
    echo "  남은 apt Node 패키지: $(dpkg-query -W -f='${Package} ${db:Status-Abbrev}\n' nodejs npm 'libnode*' 2>/dev/null | awk '$2=="ii"{print $1}' | tr '\n' ' ')"
    echo "  autoremove 로 함께 지워질 것(실행하지 않음, 확인용):"
    apt-get -s autoremove 2>/dev/null | awk '/^Remv/{print "    "$2}' | head -40
    echo "  필요하면 직접: sudo apt-get autoremove   / 되돌리기: sudo apt-get install${pk}"
    ;;
  *) sed -n '2,6p' "$0"; exit 1 ;;
esac
