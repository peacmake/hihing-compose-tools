#!/bin/bash
# 읽기 전용: 설정 파일을 비밀값을 가린 채 보여 준다. (2026-11-07 보안 진단)
#   ssh <호스트> 'bash -s -- <경로|글롭|폴더>...' < show-config.sh
# 폴더를 주면 그 아래(깊이 4, node_modules·.git 제외)의 compose·Dockerfile·nginx conf·package.json(next/node 줄)과 git 원격 주소를 보여 준다.
shopt -s nullglob
mask() {
  sed -E \
    -e 's/(([A-Za-z_]*(PASSWORD|PASSWD|SECRET|TOKEN|API_?KEY|PRIVATE_?KEY|ACCESS_?KEY|PASS)[A-Za-z_]*)[[:space:]]*[:=][[:space:]]*).*/\1***/I' \
    -e 's#(://[^:/@ ]+:)[^@ ]+@#\1***@#g'
}
show() {
  local f="$1"
  echo; echo "######## ${f}"
  case "${f}" in
    */package.json) grep -nE '"(next|react|express|@nestjs/core|@nestjs/platform-express|body-parser|node)"|"engines"' "${f}" || echo "  (해당 의존성 없음)" ;;
    *) mask < "${f}" | head -200 ;;
  esac
}
for arg in "$@"; do
  if [ -d "${arg}" ]; then
    echo; echo "================ ${arg}"
    git -C "${arg}" remote -v 2>/dev/null | mask | sed 's/^/  git: /' | sort -u
    git -C "${arg}" log -1 --format='  HEAD %h %ad %s' --date=short 2>/dev/null
    while IFS= read -r f; do show "${f}"; done < <(
      find -H "${arg}" -maxdepth 4 \( -name node_modules -o -name .git -o -name '.next*' -o -name dist -o -name build -o -name logs \) -prune -o -type f \
        \( -name 'docker-compose*.yml' -o -name 'compose*.yml' -o -name 'Dockerfile*' -o -name '*.conf' -o -name 'nginx-render-sites.sh' -o -name package.json -o -name '.nvmrc' \) -print 2>/dev/null | sort)
  else
    for f in ${arg}; do [ -f "${f}" ] && show "${f}"; done
  fi
done
