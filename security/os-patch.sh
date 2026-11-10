#!/bin/bash
# OS 보안 업데이트 + 재부팅 (2026-11-07 보안 진단 P2). 스테이징·운영 공용.
#
#   sudo bash os-patch.sh check    # 바꾸지 않고 대기 중인 업데이트·재부팅 필요 여부·주의사항만 보여 준다
#   sudo bash os-patch.sh apply    # apt 업데이트 적용 (재부팅은 안 함). 백그라운드로 돌아 SSH 가 끊겨도 계속된다
#                                  # 끊긴 이전 업데이트가 있으면 먼저 마무리(dpkg --configure -a)한다
#   sudo bash os-patch.sh reboot   # 재부팅 (apply 후, 서비스가 몇 분 멈춤)
#   sudo bash os-patch.sh after    # 재부팅 뒤 컨테이너 복구 확인
#
# 순서 권장: 스테이징 check→apply→reboot→after 로 확인한 뒤 운영.
# apply 중 docker 패키지가 갱신되면 docker 가 재시작되어 컨테이너가 잠깐 내려갔다 올라온다.
# 배포판 업그레이드(26.04)는 하지 않는다.
set -euo pipefail
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
MODE="${1:-check}"
[ "$(id -u)" = 0 ] || { echo "sudo 로 실행하세요." >&2; exit 1; }
hr() { printf '\n== %s\n' "$*"; }

warn_manual_things() {
  hr "재부팅하면 사라지는 수동 연결 (다시 띄워야 함)"
  local found=0
  local auto=""
  while read -r pid ppid args; do
    # 컨테이너 안의 터널(재시작 정책으로 복구)과 @reboot 반복 스크립트가 띄운 터널은 자동 복구된다
    if grep -qsE 'docker|containerd' "/proc/${pid}/cgroup" \
       || tr '\0' ' ' < "/proc/${ppid}/cmdline" 2>/dev/null | grep -q -- '-run.sh'; then
      auto="${auto}  (자동 복구됨) ssh 터널 pid ${pid}: ${args:0:110}\n"
      continue
    fi
    echo "  ssh 터널 pid ${pid}: ${args:0:140}"; found=1
  done < <(ps -eo pid=,ppid=,args= | awk '$3 == "ssh" && / -L /')
  while read -r src mnt _; do
    grep -qsE "[[:space:]]${mnt}[[:space:]]" /etc/fstab || { echo "  sshfs 마운트(fstab 없음): ${src} → ${mnt}"; found=1; }
  done < <(mount -t fuse.sshfs 2>/dev/null | awk '{print $1, $3}')
  [ "${found}" = 1 ] || echo "  없음"
  printf '%b' "${auto}"
  crontab -u hsmaster -l 2>/dev/null | grep -E '^@reboot' | sed 's/^/  (자동 복구됨) /' || true
}

containers_summary() {
  docker ps -a --format '{{.Names}}\t{{.Status}}' | awk -F'\t' '
    /\(healthy\)/ {h++; next}
    /^.*\tUp/     {u++; next}
    {bad[++b]=$0}
    END {printf "  healthy %d, 실행 중(헬스체크 없음) %d, 그 외 %d\n", h, u, b; for (i=1;i<=b;i++) print "    " bad[i]}'
}

case "${MODE}" in
  check)
    hr "$(hostname) / $(. /etc/os-release; echo "${PRETTY_NAME}") / 커널 $(uname -r) / 부팅 $(uptime -s)"
    apt-get update -qq
    hr "대기 중인 업데이트"
    apt-get -s upgrade --with-new-pkgs 2>/dev/null | grep -E '^Inst ' | wc -l | sed 's/^/  전체 /'
    apt-get -s upgrade --with-new-pkgs 2>/dev/null | grep -E '^Inst ' | grep -ci security | sed 's/^/  보안 /' || true
    apt-get -s upgrade --with-new-pkgs 2>/dev/null | grep -E '^Inst (linux-image|docker-ce |containerd|runc|openssh-server|nginx|libc6 )' | awk '{print "  " $2, $3, $4}' || true
    hr "재부팅 필요"
    if [ -f /var/run/reboot-required ]; then echo "  예: $(tr '\n' ' ' < /var/run/reboot-required.pkgs 2>/dev/null | cut -c1-200)"; else echo "  아니오"; fi
    hr "컨테이너 재시작 정책 (no 이면 재부팅 후 안 올라옴)"
    docker ps -q | xargs -r docker inspect -f '{{.HostConfig.RestartPolicy.Name}}' | sort | uniq -c | sed 's/^/  /'
    warn_manual_things
    ;;
  apply)
    # SSH 창에서 그대로 돌리면 업데이트가 네트워크·sshd 를 다시 시작하는 순간 창과 함께 apt 가 끊긴다
    # (2026-11-08 icrf 서버). 그래서 systemd 백그라운드 작업으로 돌리고 로그만 따라간다.
    if [ "${HIHING_OS_PATCH_DETACHED:-0}" != 1 ]; then
      ts="$(date +%Y%m%d%H%M%S)"
      log="/var/log/hihing-os-patch-${ts}.log"
      unit="hihing-os-patch-${ts}"
      systemd-run --quiet --unit="${unit}" --setenv=HIHING_OS_PATCH_DETACHED=1 \
        -p StandardOutput="append:${log}" -p StandardError="append:${log}" \
        /bin/bash "$(readlink -f "$0")" apply
      echo "백그라운드로 실행합니다 (SSH 가 끊겨도 계속됨). 작업: ${unit}"
      echo "로그 다시 보기: sudo tail -f ${log}"
      sleep 1
      tail -n +1 -F "${log}" 2>/dev/null & tp=$!
      while systemctl is-active --quiet "${unit}"; do sleep 3; done
      sleep 1; kill "${tp}" 2>/dev/null || true
      exit 0
    fi
    trap 'echo; echo "== apply 종료 코드: $?"' EXIT
    export DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=l
    # 이전에 끊긴 업데이트가 있으면 먼저 마무리
    dpkg --configure -a
    apt-get -y -f install
    apt-get update -qq
    apt-get -y -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold upgrade --with-new-pkgs
    apt-get -y autoremove --purge
    hr "결과"
    [ -f /var/run/reboot-required ] && echo "재부팅 필요: sudo bash $0 reboot" || echo "재부팅 불필요"
    containers_summary
    ;;
  reboot)
    # 업데이트가 끊기면 새 커널의 initrd 가 없을 수 있다 → 그 상태로 재부팅하면 부팅 실패
    missing=""
    for k in /boot/vmlinuz-*; do
      v="${k#/boot/vmlinuz-}"
      [ -f "/boot/initrd.img-${v}" ] || missing="${missing} ${v}"
    done
    if [ -n "${missing}" ]; then
      echo "재부팅 중단: initrd 가 없는 커널이 있습니다:${missing}" >&2
      echo "먼저: sudo dpkg --configure -a && sudo update-initramfs -u -k all" >&2
      exit 1
    fi
    if pgrep -x apt-get >/dev/null || pgrep -x dpkg >/dev/null; then
      echo "재부팅 중단: apt/dpkg 가 아직 실행 중입니다." >&2; exit 1
    fi
    warn_manual_things
    echo
    echo "10초 뒤 재부팅합니다. 취소: Ctrl+C"
    sleep 10
    systemctl reboot
    ;;
  after)
    hr "$(hostname) 커널 $(uname -r) / 부팅 $(uptime -s)"
    echo "컨테이너 기동을 최대 3분 기다립니다."
    for _ in $(seq 1 36); do
      starting="$(docker ps --format '{{.Status}}' | grep -c 'health: starting' || true)"
      [ "${starting}" = 0 ] && break
      sleep 5
    done
    containers_summary
    if docker ps --format '{{.Names}}' | grep -qx hihing_market_backend_1; then
      # market_backend 는 Redis 가 재시작되면 몇 분 뒤 멈추는 문제가 있다 (2026-11-07 장애).
      hr "market_backend 응답 (Redis 재시작 후 멈춤 확인)"
      sleep 30
      code="$(docker exec hihing_market_backend_1 curl -s -o /dev/null -m 10 -w '%{http_code}' http://localhost:3000/api/public/auth-keys || true)"
      echo "  auth-keys ${code}"
      [ "${code}" = 200 ] || echo "  응답 이상 → docker restart hihing_market_backend_1"
    fi
    hr "ssh·fail2ban"
    systemctl is-active ssh fail2ban | paste -sd' ' | sed 's/^/  /'
    # DB 포트 차단은 DB 를 외부에 공개한 서버에만 설치된다. 설치된 경우에만 상태를 본다.
    if [ -f /etc/systemd/system/hihing-db-guard.service ]; then
      echo "  db-guard $(systemctl is-active hihing-db-guard 2>/dev/null)"
      iptables -S HIHING-DB-GUARD >/dev/null 2>&1 && echo "  db-guard 규칙 있음" || echo "  db-guard 규칙 없음 → sudo systemctl restart hihing-db-guard"
    fi
    warn_manual_things
    ;;
  *)
    echo "usage: sudo bash $0 check|apply|reboot|after" >&2; exit 1 ;;
esac
