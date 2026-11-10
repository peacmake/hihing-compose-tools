#!/bin/bash
# compose 파일에서 서비스 하나를 주석 처리한다. 실행 중인 컨테이너는 건드리지 않는다. (2026-11-08)
#   sudo bash compose-comment-service.sh <compose 파일> <서비스 이름>
# - 먼저 파일을 같은 폴더에 .bak-시각 으로 백업한다.
# - 바꾼 뒤 `docker compose config -q` 로 문법·참조(depends_on 등)를 검사하고, 실패하면 원래대로 되돌린다.
set -euo pipefail
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
FILE="${1:?compose 파일 경로}"
SVC="${2:?서비스 이름}"
[ -f "${FILE}" ] || { echo "파일이 없습니다: ${FILE}" >&2; exit 1; }

if docker compose version >/dev/null 2>&1; then DC=(docker compose); else DC=(docker-compose); fi
ERR="$(mktemp)"; trap 'rm -f "${ERR}"' EXIT
bk="${FILE}.bak-$(date +%Y%m%d%H%M%S)"
cp -p "${FILE}" "${bk}"
echo "백업: ${bk}"

# 바꾸기 전에도 검사가 통과하는 파일이어야 바뀐 뒤 실패를 우리 탓으로 판단할 수 있다
if ! "${DC[@]}" -f "${FILE}" config -q 2>"${ERR}"; then
  echo "바꾸기 전부터 compose 검사가 실패합니다. 변경하지 않습니다:" >&2
  head -5 "${ERR}" >&2
  exit 1
fi

FILE="${FILE}" SVC="${SVC}" python3 - <<'PY'
import os, re, pathlib, sys
p = pathlib.Path(os.environ["FILE"]); svc = os.environ["SVC"]
lines = p.read_text().split("\n")
hits = [i for i, l in enumerate(lines) if re.match(r'^  ' + re.escape(svc) + r':\s*(#.*)?$', l)]
if len(hits) != 1:
    sys.exit(f"서비스 '{svc}' 를 정확히 한 곳에서 찾지 못했습니다 ({len(hits)}곳)")
start = hits[0]
end = len(lines)
for j in range(start + 1, len(lines)):
    l = lines[j]
    if l.strip() == "":
        continue
    indent = len(l) - len(l.lstrip(" "))
    if indent <= 2:          # 다음 서비스, 최상위 키, 들여쓰기 얕은 주석에서 끝
        end = j
        break
# 블록 끝의 빈 줄은 주석 처리하지 않는다
while end > start + 1 and lines[end - 1].strip() == "":
    end -= 1
block = lines[start:end]
new = ["  # 2026-11-08 제거 (사용자 결정, 보안 점검): 아래 서비스를 주석 처리함. 원본은 .bak-* 참고"]
new += [("  # " + l[2:] if l.strip() else "") if l.startswith("  ") else "# " + l for l in block]
lines[start:end] = new
p.write_text("\n".join(lines))
print(f"'{svc}' 서비스 {len(block)}줄을 주석 처리했습니다.")
PY

if "${DC[@]}" -f "${FILE}" config -q 2>"${ERR}"; then
  echo "compose 검사 통과"
  echo "== 바뀐 부분"
  diff "${bk}" "${FILE}" || true
else
  echo "바꾼 뒤 compose 검사 실패 → 원래대로 되돌립니다:" >&2
  head -5 "${ERR}" >&2
  cp -p "${bk}" "${FILE}"
  exit 1
fi
