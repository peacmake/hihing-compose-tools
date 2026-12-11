# 본인인증 단계별 배포와 복구

기본 경로는 `market`이다. 기존 `market_backend`와 공개 nginx, DNS, 콜백은 그대로 둔다. 0~3단계 시험 대상은 등록된 번호 한 개이며 전체 전환은 별도 승인으로만 실행한다.

## 전체 회원 3단계 전환과 복구

1. 지정 번호가 `java`인 상태에서 시작한다. Platform을 스테이징에 배포하고 `bin/prepare-identity-stage0 --package-all`로 기존 승인 명세와 Java 및 Bridge 이미지를 대조한다. 격리망에서 전환 중 거래, 문자 대기 중 거래, 잘못된 인증번호, 재전송, 전환 후 검사 실패, 지정 번호 복구와 전체 마켓 복구를 검증한다.
2. 관리자가 기존 명세와 연결된 `all.json` 및 해당 해시의 `all.once`를 등록한다. 스테이징의 `~/bin/dp-platform`으로 네 대를 순차 교체한 뒤 `bin/dp-identity-stage0 --apply status`에서 새 모듈 4대와 Java 접근 가능 4대를 확인한다. 이때까지 일반 번호 신규 발급은 마켓이 담당한다.
3. 같은 스테이징에서 `bin/dp-identity-stage0 --apply stage-3-all`을 실행한다. 읽기 전용으로 마운트된 경로 파일이 `java-all`일 때만 전체 회원 신규 발급을 Java로 보낸다. 기존 승인된 심사·시험 계정 처리는 유지한다. 발급 후 요청은 계속 원래 토큰 담당자가 처리한다. 전환 직후 검사에 실패하면 지정 번호 경로로 자동 복구한다.
4. 장애 발생 시 스테이징에서 `bin/dp-identity-stage0 --apply restore-pilot`으로 지정 번호만 Java로 남기거나, `bin/dp-identity-stage0 --apply rollback`으로 신규 발급 전체를 마켓에 복구한다. 재전환은 별도 승인 후 진행한다. 이미 발급한 거래를 자동 재시도하지 않는다.
5. 복구 기간에는 Java와 Bridge, 기존 마켓, 해당 키와 전용망을 유지한다. 철거 전에 마지막 거래 만료, 잔여 호출, 운영 상태 검사와 복구 절차의 의존성을 확인한다. 공개 API 및 채팅 라우팅과 마켓 백그라운드 작업은 별도로 확인한다.

## 2단계에서 3단계로 전환

1. 기존 2단계에서 Java가 업체 요청 및 결과 처리를 담당하고 Bridge가 거래를 중계한다. 스테이징에서 변경된 Platform만 `dcr platform`으로 배포한다. `bin/prepare-identity-stage0 --package-3`으로 검증한 기존 Java 및 Bridge 이미지와 Platform 모듈을 고정하고 2→3→2를 격리망에서 시험한다. Java 소스가 달라졌으면 중단한다.
2. 검증된 명세와 제한된 게이트 명령, 일회성 승인을 관리자가 등록한다. 스테이징에서 `bin/dp-identity-stage0 --apply prepare-3`으로 Java 내부 라우터만 전용 프런트망에 연결하고 기존 전용 환경 파일에 Java 연결 설정을 추가한다. 외부 포트는 열지 않는다. 배정은 계속 Bridge 2단계다.
3. 스테이징에서 `~/bin/dp-platform`으로 네 대를 순차 교체한다. `bin/dp-identity-stage0 --apply status`에서 Java 접근 가능 수가 4대인지 확인한다. 실제 인증을 요청하지 않는 빈 검증 요청으로 Bridge 자격은 거부되고 Java 자격만 본문 검사까지 도달하는지 확인한다.
4. 같은 스테이징에서 `bin/dp-identity-stage0 --apply stage-3`을 실행한다. 신규 발급 경로만 `java`로 바꾸고 Bridge의 단계 파일은 2로 유지한다. 지정 번호의 거래 생성, 문자 요청 접수, 최종 결과를 Platform의 고정된 이벤트명으로 확인한다. 일반 번호는 `market`을 유지한다.
5. 전환 직후 검사 실패 시 자동으로 Bridge로 돌아간다. 전환 이후 문제가 발견되면 스테이징에서 `bin/dp-identity-stage0 --apply restore-2`를 실행한다. Java 발급 건은 복구 후에도 Java에서 끝내므로 Java 연결과 키를 유지한다. Bridge 발급 건도 원래 경로를 유지한다. 재전송을 자동으로 시도하지 않는다. 전체 신규 발급을 원래 마켓으로 되돌릴 때는 `rollback`을 사용한다.

## 운영 접속 없이 준비

1. 스테이징에서 `hs-sync --dry-run compose-tools platform market_backend`와 `hs-sync compose-tools platform market_backend`를 거쳐 원격과 서버 체크아웃을 비교한다. 도구는 main, 앱은 master다. 앱이 달라졌다면 기존 절차로 변경 서비스를 dcr 배포하고 격리 회귀 시험을 다시 진행한다.
2. 도구 저장소에서 `python3 tests/identity-stage0.py`로 허용 명령, 변조, 승인 및 복구를 오프라인 시험한다. `python3 tests/identity-stage0-staging.py`는 합성 키와 임시 내부망 3개로 Java 2대, Bridge 2대 및 두 프록시를 재현한다. 외부 통신망도 격리망으로 대체한다. 이 시험에서 운영 키와 등록 IP는 확인할 수 없다.
3. `bin/prepare-identity-stage0 --package`를 실행한다. 실행 중인 11개 컨테이너와 소스를 대조하고 합성 거래를 검증한다. 현재 Java와 Bridge의 불변 이미지 ID로만 두 보관 파일을 생성한다. 프록시 이미지, 설정, 컨테이너 파일시스템, 합성 키 볼륨은 내보내지 않는다. 출력은 스테이징의 `~/.local/state/hihing-identity-staging/releases/`에 보관한다. 기존 후보를 덮어쓰지 않는다.
4. `bin/prepare-identity-stage0 --check`로 후보와 원격, 실행 중인 리비전 및 SHA-256을 다시 검사한다. `bin/dp-identity-stage0 --plan`은 연결 없이 순서만 표시한다. 여기까지가 승인 전 작업 범위다.

## 운영 승인 후 최초 등록할 항목

관리자용 `deploy-gate/identity-stage0/register.py`는 운영 관리자 터미널에서 검토된 소스와 명세의 해시를 독립 검증하고 호출한다. SSH 사용자의 관리자 인증과 지정 번호 입력을 분리한다. 번호는 표시하지 않고 두 번 확인한다. 초기 등록은 `market`을 유지하고 실인증 전환 파일을 만들지 않는다. 등록 전 기존 게이트 해시, 기존 마켓 ID와 역할, 등록 도메인과 실제 송신 공인 IP를 대조한다. 기존 게이트를 보관하고 신규 허용 명령과 전용 설정만 설치한다. 최초 등록 검사에 실패하면 이번에 만든 자원만 회수한다.

운영 마켓은 Compose 서비스 라벨 `market_backend`와 컨테이너 이름 `hihing_market_backend_1`, 관리자 등록 당시 ID를 함께 대조한다. 마켓에는 조회 외 동작을 하지 않는다. 검증 이미지의 OCI 인덱스와 linux/amd64 설정 및 각 레이어를 확인하고 동일한 파일에서 두 ID를 고정한다. 운영 Docker의 overlay2는 설정 해시, 스테이징의 overlayfs는 OCI 인덱스 해시를 사용한다. 다른 저장 방식은 차단한다. 운영 Docker 설정은 변경하지 않는다.

기존 배포 게이트는 자신의 허용 목록, 계정 권한과 Compose 설정을 변경할 수 없다. 별도 운영 구성관리 절차를 통해 아래 항목을 등록한다. 스테이징에서 올린 파일을 루트 권한으로 실행하거나 게이트 설치 전체를 다시 실행하지 않는다.

- 검토한 도구 커밋의 `deploy-gate/hihing-deploy-gate`에 추가된 제한 명령과 `deploy-gate/identity-stage0/` 하위 전용 헬퍼를 등록한다. 설치 경로는 각각 `/usr/local/sbin/hihing-deploy-gate`와 `/usr/local/sbin/hihing-identity-stage0`이며 root 소유, 권한은 각각 0755와 0700이다. 전용 sudoers는 visudo 검사 후 0440으로 별도 등록한다. 기존 접근 키와 다른 서비스 권한은 유지한다.
- 기준 디렉터리는 `/etc/hihing/identity-stage0`이다. 이 디렉터리 및 `routes/`는 root 소유 0755, `routes/route`는 0644로 내용은 `market`이다. `router.conf`는 검토한 템플릿 그대로 등록한다. 독립적으로 해시를 대조한 `manifest.json` 원본을 `approved.json`으로 등록한다. `approved.json`과 `settings.json`은 root 전용 0600이다.
- `settings.example.json`의 빈 값은 운영에서만 채운다. 등록된 송신 공인 IPv4, `https://market.hihing.co.kr`, 콜백과 등록 키의 조합을 확인한다. 전용 그룹에만 읽기를 허용한 `key.dat`는 root 소유 0640으로 key_gid와 일치시킨다. 각 인증값은 서로 독립인 32바이트 난수를 64자리 소문자 16진수로 사용한다. 인증 우회 계정에 해당하지 않는 승인 번호 한 개만 설정한다. 비밀값은 저장소, 출력과 릴리스에 기록하지 않는다.
- 동일 호스트의 전용 Docker bridge 망 3개를 준비한다. `hihing-identity-crypto`와 `hihing-identity-front`는 internal로 만든다. `hihing-identity-egress`는 Bridge 두 대 전용이며 등록 IP로만 나가는지 운영에서 별도로 검증하고 네트워크 ID를 고정한다. 자동 검사는 설정 형식과 망 식별자만 확인한다. 실제 NAT IP 일치나 업체 승인 여부를 판정하지 않는다.
- 운영에서 신뢰하는 nginx와 curl이 들어 있는 로컬 이미지의 ID를 승인한다. Linux amd64, Docker의 다중 망 옵션, 사용자 10001의 읽기 권한, 메모리와 디스크 여유, 기존 마켓·Platform 이름과 상태를 확인한다. 외부 포트는 열지 않는다.
- `platform.overlay.yml`은 병합용 예시다. 기존 환경값, 모든 네트워크와 암묵적 default 연결까지 보존해 네 인스턴스 모두의 운영 Compose 설정에 반영할 수 있는지 먼저 대조한다. 현재 재시작 도구는 이 파일을 자동으로 읽지 않는다. 실제 반영은 Bridge 기동 후 생성되는 `platform.env`를 확인한 뒤 진행한다. 해당 파일은 root 소유, hsmaster 그룹 읽기 전용이고 Bridge 인증값과 승인 번호만 포함한다. 기존 environment 항목이 env_file을 덮어쓰지 않는지 검사한다.

## 승인 후 스테이징에서만 실행할 순서

각 단계에서 실패하면 후속 실행을 중지한다. 아래 동작은 각각 `bin/dp-identity-stage0 --apply <동작>`으로 한 번씩 실행한다. Platform은 기존 전용 명령을 사용한다.

| 동작 | 확인 조건 |
|---|---|
| preflight | 소스·실행본·후보·승인 해시가 일치하고 운영 키 파일, 망, 기존 마켓 및 Platform 상태가 정상이다. |
| install-java | 승인 해시와 정확히 일치하는 Java 이미지만 전달한다. 암복호화 전용 2대와 프록시를 내부망에 기동한다. |
| install-bridge | Java를 재확인하고 임시 Node 2대와 프록시를 기동한다. 0단계와 기존 마켓 배정을 유지한다. |
| 기존 `~/bin/dp-platform` | 등록한 설정을 확인하고 원격 master 재대조 후 네 대를 한 대씩 배포한다. 이전·신규 토큰 처리와 기존 마켓의 ID, 기동 시각, 재시작 횟수를 전후 비교한다. |
| status | 각 인스턴스의 실제 본인인증 모듈 해시, 읽기 전용 경로, 승인 목록 및 내부 HTTP 상태를 확인한다. 신규 배정은 계속 market이다. |
| pilot | 실검증을 별도 승인한 경우에만 승인 해시가 적힌 root 전용 0600 파일 `pilot.once`를 등록한다. 모든 상태를 재검사한 뒤 승인을 소진하고 새 거래 중 지정 번호만 Bridge에 배정한다. |
| rollback | 새 거래를 즉시 market으로 원자적으로 되돌리고 남은 시험 승인을 폐기한다. 실행 중인 서비스와 이전 거래의 키는 유지한다. |

실제 앱과 웹이 인증 요청, 재전송, 확인을 모두 Platform 경유로 보내는지 확인한다. 공개 authUrl을 직접 쓰는 흐름은 적합성 확인 전까지 제외한다. 승인 번호의 문자 1건과 결과를 확인한다. 비교 로그는 token-requests, auth-requests, verification-requests, results 네 종류의 일치·불일치·불가 건수와 지연만 집계한다. 인증번호, 본인정보 및 토큰은 남기지 않는다.

## 중단과 복구

최초 기동 중 이름 충돌, 일부 인스턴스 실패, 통신 지연 또는 비교 이상이 있으면 기존 마켓을 유지하고 후속 배정과 자동 재시도를 중단한다. 부분 기동된 컨테이너는 자동 제거하거나 다시 만들지 않는다. 원인을 확인하고 승인된 복구 절차로만 정리한다.

시험 도중에는 스테이징에서 `bin/dp-identity-stage0 --apply rollback`을 우선 실행한다. Git, 후보 파일, Java와 Docker에 의존하지 않는다. 게이트 연결이 불가능한 상황은 운영 구성관리의 긴급 복구 절차가 필요하다. 이후 네 대가 market을 읽는지 확인한다. 마지막 Bridge 발급 후 최소 10분이 지나고 진행 거래가 없을 때까지 Bridge, 프록시, 서명 키와 라우팅 설정을 유지한다. 거래별 기존 담당 서비스가 결과를 반환한다. 발송 여부를 알 수 없을 때 중복 발송하지 않는다.
