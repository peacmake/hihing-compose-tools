# HS 스테이징 배포 흐름 (맥북 개발 → GitHub → HS)

`dev-api-hsmaster`(hs.hihing.co.kr) 는 **스테이징 전용**이다. 2026-10-31에 아래 동작의 도구가 설치됐다. 코드 수정·커밋은 맥북에서 하고, 서버에서는 받아서 배포만 한다.

깃 커밋 메시지의 제목과 본문은 한글로만 작성하고 영문 접두어도 쓰지 않는다.

사용자가 스테이징 배포를 요청하면 아래 스테이징 순서까지 수행한다. 운영 배포는 사용자가 별도로 요청했거나 처음부터 명시한 경우에만 진행한다. 이미 운영 배포가 요청된 경우 스테이징 통과 후 같은 확인을 다시 묻지 않는다.

## 스테이징 재기동 명령과 소스 선택

- `dcr <서비스>`는 스테이징 최종 검증용이다. 체크아웃과 서비스별 선택 파일을 무시하고 최신 `origin/master`를 가져와 그 커밋으로 빌드한다. fetch 실패 시 중단하며 기존 커밋으로 진행하지 않는다. master 릴리스 빌드를 지원하지 않는 서비스나 빌드 생략 옵션은 거부한다.
- `docker-compose-restart <서비스>`는 스테이징 중간 검증용이다. 현재 체크아웃과 미커밋·미추적 변경을 포함해 빌드하며, 서비스별 선택 파일을 무시한다. 소스 경로·브랜치·커밋·변경 파일이 로그에 표시된다. `sudo o-docker-control restart <서비스>`도 같은 방식이다.
- 두 경로 모두 기존 선빌드·롤링 및 헬스 검사를 유지한다. 작업 트리가 빌드 중 바뀌지 않게 관리하고, 미커밋 빌드의 검증 결과를 운영 배포 승인 근거로 사용하지 않는다. `o-docker-dp restart`는 별도의 운영 배포 명령으로 유지한다.

## 흐름

1. **맥북**: 대상 변경을 검증하고 `master`에 한글 메시지로 커밋한 뒤 `git push origin master`로 푸시한다.
2. **HS**: `ssh dev-api-hsmaster`로 접속해 변경된 저장소만 GitHub 기준으로 fast-forward 한다.
   ```bash
   ~/bin/hs-sync --dry-run platform i-services
   ~/bin/hs-sync platform i-services
   ```
   변경이 없는 저장소는 제외한다. 서버의 현재 브랜치가 `master`인지, 체크아웃·로컬 `master`·`origin/master`가 푸시한 커밋과 같은지, 관련 작업 트리에 다른 변경이 없는지 확인한다. 예를 들어 platform은 다음 명령으로 확인한다.
   ```bash
   target_repo="$HOME/hihing-platform-api"
   git -C "$target_repo" status --short --branch
   git -C "$target_repo" rev-parse HEAD
   git -C "$target_repo" rev-parse refs/heads/master
   git -C "$target_repo" rev-parse refs/remotes/origin/master
   git -C "$target_repo" ls-remote --heads origin master
   ```
   미커밋 작업이나 서버 전용 커밋 때문에 거부되면 보존하고 중단한다.
3. **HS 스테이징**: 바뀐 서비스만 `dcr <서비스>`로 배포한다. `dcr`은 원격 master 스냅샷을 빌드하므로 배포 후 빌드 로그의 커밋과 서버 체크아웃·현재 원격 master가 같은지 다시 확인한다. 달라졌으면 동기화와 배포를 반복한다.
4. **스테이징 검증**: 실제 릴리스·커밋·health·로그와 변경 기능의 API 또는 화면을 확인한다. DB 변경이 있으면 마이그레이션과 데이터 호환성도 확인한다. 합성 검증과 실제 사용자 검증을 구분해 보고한다.
5. **운영 요청이 있는 경우**: 원격 master·서버 로컬 master·스테이징 검증 커밋을 다시 비교하고, 같을 때 HS에서 해당 `dp-*`만 실행한다. `dp-platform`, `dp-i-bff`, `dp-o-bff`, `dp-tv-frontend`, `dp-i-admin`, `dp-on-web`, `dp-on-admin`, `dp-chatbot`은 운영 배포 명령이다. 실제 운영 릴리스·health와 변경 기능을 확인한다. 커밋이 바뀌면 `hs-sync`부터 스테이징 배포·검증을 반복한다.

사용자가 스테이징까지만 요청했거나 운영을 요청하지 않은 경우 4단계에서 멈춘다. 푸시나 배포가 권한·자동 승인 검토에 막히면 우회하지 않고 중단된 단계와 사유를 보고한다.

## hs-sync 규칙

- `git fetch origin` → `git merge --ff-only origin/<현재 브랜치>` 만 한다.
- 추적 파일에 미커밋 변경이 있거나, 서버에만 있는 커밋이 있어 fast-forward 가 안 되면 **거부**하고 이유를 출력한다.
- `reset` / `stash` / `checkout` / `clean` 은 하지 않는다.
- dp-* 는 기본적으로 **로컬 master** 를 체크아웃해 빌드하며 자동으로 origin을 pull하지 않는다. `hs-sync`는 기본적으로 로컬 master도 fast-forward 갱신하고 `--no-master`는 이 갱신을 생략한다. 운영 배포 전에는 로컬 master·원격 master·`dcr` 최종 스테이징 검증 커밋의 일치를 별도로 확인한다. `HIHING_DP_KEEP_CHECKOUT=1` 등으로 다른 브랜치를 운영에 빌드하지 않는다.
- 별칭: `platform`, `i-services`, `o-services`, `docs`, `compose-tools`, `tv_backend`, `market_backend`, `market_admin`, `web`(=~/www). 디렉터리 이름도 된다.
- `hihing-o-services` 는 `hihing-os` 계정 소유라 hsmaster 로는 거부될 수 있다. 그 계정으로 실행한다.

## 서버 직접 커밋 방지

HS 저장소의 `.git/hooks/pre-commit` 이 커밋을 막는다. 긴급 시에만 `HS_ALLOW_COMMIT=1 git commit ...` 으로 우회하고, 같은 변경을 바로 맥북으로 옮겨 push 한다.

## 설치

`~/bin` 에 복사해서 쓴다: `install -m 755 bin/hs-sync ~/bin/hs-sync` (또는 `install-hihing-compose-tools.sh` 가 `/usr/local/bin` 에 설치).

## 본인인증 Java 배포

스테이징의 공용 nginx는 본인인증 전용망에서만 `hihing-user-identity:8080`을 받는다. 공개 포트를 추가하지 않는다. 전용망은 Docker의 internal 네트워크인 `hihing-user-identity-staging`이다. 공용 nginx의 이 망에만 `identity-ingress-hs`와 `hihing-user-identity` 별칭을 둔다. 리스너는 전자의 주소에만 바인딩하며 후자를 Host로 확인한다. `bin/identity-pool.py`의 `render`가 이 망의 서브넷과 게이트웨이에 맞게 설정을 생성한다. 이 설정은 스테이징의 내부 upstream 설정에서 포함한다. 전용망과 별칭은 nginx를 재생성해도 유지하도록 스테이징 Compose에도 지정한다.

- `~/hihing-compose-tools/bin/dcr hihing-user-identity`로 기존 두 대를 순차 교체한다. 시작과 종료 시 `python3 bin/identity-pool.py check`로 두 서버의 실제 응답을 확인한다. 이 명령은 이미 통합된 스테이징용이며 운영 전환 게이트에는 적용하지 않는다.
- 새 인스턴스를 전용망에 올려 헬스를 확인한 뒤 기존 이름을 넘긴다. nginx가 Docker DNS를 다시 조회해 두 대상에 분산하는지 확인하고, 이전 인스턴스의 요청이 끝나면 제거한다. 교체 중 대상 확인이나 요청 종료 확인이 실패하면 기존 이름을 복구하고 다시 검증한다. 본인인증 POST는 자동 재시도하지 않는다.
- 스테이징 Java는 시험 키를 쓰는 암호화 전용 모드다. 일반 앱의 실인증 중계 대상은 이 배포 명령으로 변경하지 않는다. 별도 Java 프록시가 필요하던 과거 0단계 패키지 검사는 이 환경의 인수 기준으로 사용하지 않는다.

## 스테이징 공용 nginx 상태 검사와 자동 복구

스테이징 공용 nginx는 한 대다. `worker_processes auto;`를 사용하며 설정 변경은 `nginx -t`가 성공한 경우에만 reload한다. 메인 nginx.conf는 파일 단위로 마운트하므로 호스트의 파일을 다른 inode로 바꾸면 실행 중인 nginx에 반영되지 않는다.

`security/staging-nginx-health.inc`는 내부 upstream 설정에서 기존 HTTP 차단 서버를 대체한다. 이전 Docker 검사 주소는 같은 컨테이너의 앱 망 주소에서 자신에게 보낸 정확한 GET /health에만 상태 통계를 돌려준다. 다른 HTTP 호출은 421을 유지한다. 새 Compose 검사는 `curl --noproxy '*' -fsS --max-time 2 http://127.0.0.1:18082/health`를 사용한다. 상태는 nginx 자체를 검사하며 외부 서비스 상태는 기존 HTTPS 모니터에서 별도로 확인한다.

- 프로세스가 종료되면 Docker의 `restart: always`가 복구한다. 의도적으로 멈춘 컨테이너는 감시 도구가 켜지 않는다.
- 스테이징 hsmaster의 cron이 매분 `/usr/bin/python3 -B /home/hsmaster/bin/hs-nginx-watch.py`를 실행한다. 이 파일은 동기화한 `bin/hs-nginx-watch.py`에서 설치한다. 실행 60초 후부터 Docker 검사 5회 연속 실패와 루프백 재검사 2회 실패를 모두 확인하고, 설정·컨테이너 ID·시작 시각이 안전한 경우에만 재시작한다. 10분 내 재시도와 한 시간에 2회를 초과하는 재시작은 제한한다.
- 상태는 `~/.local/state/hs-nginx-watch/last.json`, 장애 대응 이력은 같은 폴더의 `events.jsonl`에 남는다. 작업 중 자동 대응을 보류하려면 그 폴더에 `maintenance` 파일을 만들고 작업 후 해당 파일만 지운다. `config-invalid`이면 설정부터 복구한다.

## 히힝 개발 사이트 검색 제외

스테이징 전용 nginx의 tv, on, www, platform HTTPS 서버 블록에만 `include /etc/nginx/server.conf/staging-search.inc;`를 둔다. `security/staging-search.inc`와 `security/staging-notice.html`을 스테이징의 `~/nginx/server.conf/`에 함께 설치한다. 변경 전 기존 설정을 백업하고 `nginx -t`가 성공한 뒤 reload한다. `add_header_inherit merge`를 지원하는 nginx가 필요하다. 로컬 검사는 `sh tests/staging-search.sh`로 수행한다.

- 기존 검색 결과를 없애기 위해 크롤러가 페이지의 X-Robots-Tag를 읽을 수 있게 유지한다. 개발 사이트맵은 410으로 응답한다.
- 검색에서 들어온 방문자를 공식 서비스 홈으로 보낸다. 테스트 경로와 쿼리를 전달하지 않는다.
- 브라우저에서 개발 로그인·가입 화면을 처음 열면 공식 서비스 링크를 먼저 안내한다. 테스트하려면 개발자용 계속 버튼을 누른다. 세션 쿠키 `hs_notice_seen=yes`는 안내만 닫으며 인증 권한을 부여하지 않는다.
- 운영 설정에는 이 파일들을 포함하지 않는다. 배포 후 검색 유입, 직접 접속, 콜백, 운영 도메인 응답을 각각 확인한다.
