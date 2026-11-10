#!/bin/bash
# compose-comment-service.sh 로 주석 처리한 서비스 하나를 원래대로 되돌린다. (2026-11-08)
#   sudo bash compose-restore-service.sh <compose 파일> <원본 백업 파일> <서비스 이름> [up]
# - 원본 백업에서 그 서비스 블록을 가져와, 현재 파일의 주석 처리된 블록(표시 줄 + 주석 줄)과 바꾼다.
# - 주석 처리된 내용이 원본과 맞지 않으면 아무것도 바꾸지 않는다.
# - 바꾼 뒤 `docker compose config -q` 로 검사하고, 실패하면 원래대로 되돌린다.
# - 마지막에 up 을 주면 그 서비스 컨테이너만 시작한다. (주지 않으면 시작하지 않음)
set -euo pipefail
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
FILE="${1:?compose 파일 경로}"
BACKUP="${2:?원본 백업 파일 경로}"
SVC="${3:?서비스 이름}"
[ -f "${FILE}" ] && [ -f "${BACKUP}" ] || { echo "파일이 없습니다" >&2; exit 1; }

if docker compose version >/dev/null 2>&1; then DC=(docker compose); else DC=(docker-compose); fi
ERR="$(mktemp)"; trap 'rm -f "${ERR}"' EXIT
bk="${FILE}.bak-$(date +%Y%m%d%H%M%S)-restore"
cp -p "${FILE}" "${bk}"
echo "백업: ${bk}"

FILE="${FILE}" BACKUP="${BACKUP}" SVC="${SVC}" python3 - <<'PY'
import os, re, pathlib, sys
cur_p = pathlib.Path(os.environ["FILE"]); svc = os.environ["SVC"]
orig = pathlib.Path(os.environ["BACKUP"]).read_text().split("\n")
cur = cur_p.read_text().split("\n")

def block_of(lines, name):
    hits = [i for i, l in enumerate(lines) if re.match(r'^  ' + re.escape(name) + r':\s*(#.*)?$', l)]
    if len(hits) != 1:
        sys.exit(f"원본 백업에서 '{name}' 서비스를 정확히 한 곳에서 찾지 못했습니다 ({len(hits)}곳)")
    s = hits[0]; e = len(lines)
    for j in range(s + 1, len(lines)):
        l = lines[j]
        if l.strip() == "":
            continue
        if len(l) - len(l.lstrip(" ")) <= 2:
            e = j; break
    while e > s + 1 and lines[e - 1].strip() == "":
        e -= 1
    return lines[s:e]

block = block_of(orig, svc)
commented = [("  # " + l[2:] if l.strip() else "") if l.startswith("  ") else "# " + l for l in block]

# 현재 파일에서 표시 줄 + 주석 처리된 첫 줄 찾기
marker = None
for i in range(len(cur) - 1):
    if "아래 서비스를 주석 처리함" in cur[i] and cur[i + 1].strip() == f"# {svc}:":
        marker = i; break
if marker is None:
    sys.exit(f"현재 파일에서 주석 처리된 '{svc}' 서비스를 찾지 못했습니다 (이미 되돌렸거나 이름이 다름)")
got = cur[marker + 1: marker + 1 + len(block)]
if got != commented:
    sys.exit("주석 처리된 내용이 원본과 다릅니다. 안전을 위해 바꾸지 않습니다.")
cur[marker: marker + 1 + len(block)] = block
cur_p.write_text("\n".join(cur))
print(f"'{svc}' 서비스 {len(block)}줄을 원래대로 되돌렸습니다.")
PY

if "${DC[@]}" -f "${FILE}" config -q 2>"${ERR}"; then
  echo "compose 검사 통과"
  echo "== 바뀐 부분 (요약)"
  diff "${bk}" "${FILE}" | head -6 || true
  if [ "${4:-}" = up ]; then
    # 이미지가 있으면 빌드 없이 컨테이너만 만든다 (--build 를 주지 않음). 다른 서비스는 건드리지 않는다.
    echo "== 컨테이너 시작: ${SVC}"
    (cd "$(dirname "${FILE}")" && "${DC[@]}" -f "${FILE}" up -d --no-deps "${SVC}")
  fi
else
  echo "되돌린 뒤 compose 검사 실패 → 원래대로 복구합니다:" >&2
  head -5 "${ERR}" >&2
  cp -p "${bk}" "${FILE}"
  exit 1
fi
