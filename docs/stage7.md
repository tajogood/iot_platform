# 7단계 설치·복구 안내

한 대의 PC에서 모의 장비, 게이트웨이, 브로커, DB, 웹 서버를 함께 실행하는 구성입니다. 실장비 주소나 실제 개인정보를 넣지 마세요. **법정 소방설비의 경보를 따르세요.**

## 1. 빈 PC에서 시작하기

Linux, macOS 또는 Windows의 WSL에서 Git, Docker 엔진과 Compose v2, OpenSSL, Python 3을 준비합니다. 아래 명령은 같은 사용자로 저장소 루트에서 실행합니다. WSL에서는 홈 디렉터리 아래를 이용합니다.

```sh
git --version
docker version
docker compose version
openssl version
python3 --version
git clone https://github.com/tajogood/iot_platform.git
cd iot_platform
sh start.sh
docker compose ps
sh deploy/check.sh
python3 deploy/watch.py
```

초기 다운로드와 DB 준비가 끝날 때까지 기다립니다. db, backup, broker, meter, temperature, gateway, server가 실행 중이어야 합니다. 감시 명령이 OK가 될 때까지 다시 확인합니다. 준비가 지연되면 다음 로그를 봅니다.

```sh
docker compose logs --tail 80 server broker gateway backup
```

1. [현황](http://127.0.0.1:8000)을 엽니다. 브라우저 로그인에 bootstrap과 .env의 ADMIN_API_KEY 값을 넣습니다. 비밀번호를 터미널 기록이나 메신저에 남기지 마세요.
2. 모의 자료 표시, 3초마다 변하는 전력, 23.5°C, 주기적으로 바뀌는 누수 접점, GW-01 연결을 확인합니다. 누수 신호는 시험용이므로 실제 이메일을 연결하지 마세요.
3. 관리에서 작업자 ID와 관리자 키를 입력해 조회합니다. 관리자·담당자·열람자 개인 키를 각각 발급해 권한을 점검합니다. 브라우저 로그인과 변경 요청의 인증은 별도입니다. 관리 작업은 화면에서 해당 개인 키를 다시 입력합니다. 최초 창을 닫고 새 비공개 창에서 개인 ID와 키로 접속합니다. 화면 접속과 변경 이력은 관리의 사용자별 작업 기록에서 확인합니다.
4. .env와 인증서는 Git에 넣지 않습니다. 일반 중지는 `docker compose down`, 재시작은 `sh start.sh`입니다. 볼륨 삭제 옵션을 쓰면 DB와 미전송 원본이 사라집니다. PC 부팅 시 Docker가 자동으로 시작되도록 설정합니다.

### 이전 설치에서 올라오기

기존 서비스를 내리기 전에 프로젝트 밖에 DB 백업을 보관합니다. 기존 .env와 인증서, 미전송 큐를 보존하세요. 다음 예시는 6단계 기본 DB입니다.

```sh
umask 077
docker compose exec -T db pg_dump -U postgres -Fc postgres > ../before-stage7.dump
docker compose exec -T db pg_restore -l < ../before-stage7.dump > /dev/null
docker compose down
git pull --ff-only
sh start.sh
```

검증 실패 시 다음 명령으로 진행하지 마세요. 이전 인증서가 만료됐다면 새 인증서를 발급하는 4절을 따릅니다. 서버가 시작할 때 필요한 테이블을 추가합니다. 원래 사용자로 실행해야 인증서와 백업 폴더 권한이 일치합니다.

## 2. 백업과 별도 DB 복원

backup 서비스는 시작할 때 5초마다 DB 테이블 생성을 확인합니다. 준비되면 첫 백업을 만들고 이후 24시간마다 다시 실행합니다. 백업 작업이 실패하면 5분 후 재시도합니다. 압축 백업, SHA-256 파일과 마지막 성공 표시를 backups에 저장합니다. 기본 자동 삭제는 없습니다. 홈 볼륨과 별도인 암호화 저장소에도 파일 두 개를 복제하고 복원 확인 후 보관 기한을 적용하세요. 체크섬은 전송 오류를 찾기 위한 용도입니다. 신뢰할 수 있는 출처의 백업만 복원합니다.

```sh
docker compose run --rm --no-deps backup once
ls -lt backups
```

새 PC에서 복원할 때는 프로젝트를 내려받아 .env와 인증서를 새로 준비하고 빈 스택을 시작합니다. DB에 기록된 개인 키와 알림 대기열도 복원되므로 외부 발송은 꺼 두고 접근 권한을 재점검하세요. 사용할 dump와 같은 이름의 .sha256 파일을 backups로 복사합니다. 아래의 파일명과 새 DB 이름은 실제 값으로 바꾸세요.

```sh
docker compose run --rm --no-deps --entrypoint sh backup /ops/restore.sh iot-20261229T010000Z.dump restored_01
docker compose exec -T db psql -U postgres -d restored_01 -c 'SELECT point_id,state,revision FROM points ORDER BY point_id'
docker compose exec -T db psql -U postgres -d restored_01 -c 'SELECT max(ts) FROM readings'
```

- 동일한 PostgreSQL·TimescaleDB 버전을 사용합니다. 기존 DB 이름이나 체크섬 오류는 거절합니다. 실패하면 새 이름으로 재시도합니다. 원본은 유지합니다.
- 센서 수, 규칙, 최종 측정 시각, 담당자 이력을 대조합니다. 복원 시험만 할 때는 여기에서 멈춥니다. 실행 중인 DB를 바꾸지 않습니다.
- 전환할 때는 미전송 건수를 확인하고 `docker compose stop gateway server backup`으로 중지합니다. 오래된 백업으로 돌아가면 백업 이후 서버에만 있던 자료는 복구되지 않습니다. 전환 전 마지막 원본을 보존합니다.
- .env의 DB_NAME을 새 이름으로 지정합니다. 이전 게이트웨이 설정 버전이 더 높을 수 있으므로 아래 명령으로 캐시만 옮깁니다. SQLite 큐는 삭제하지 않습니다. 다른 현장 큐를 혼합하지 마세요.

```sh
docker compose run --rm --no-deps gateway sh -c 'if [ -f state/active.json ]; then mv state/active.json state/active.previous; fi'
docker compose up -d --force-recreate server backup gateway
python3 deploy/watch.py
```

복귀할 때도 같은 순서로 중지하고 DB_NAME을 이전 이름으로 복구합니다. 기본값은 postgres입니다. 과거 백업은 분실 키의 폐기 이전일 수 있으므로 해당 키를 다시 폐기합니다.

### 인수용 자료 내보내기

```sh
umask 077
mkdir -p exports
docker compose exec -T server python - < deploy/export.py > exports/handover.jsonl.partial && mv exports/handover.jsonl.partial exports/handover.jsonl
```

DB의 공개 스키마 테이블을 한 시점 기준으로 읽어 한 줄에 테이블명과 행 하나를 기록합니다. digest 필드와 환경 변수, 인증서, 현장 SQLite 큐는 제외합니다. 상세 구조는 db/init.sql에 있습니다. 사용자 ID와 메모가 포함되므로 제한된 저장소에 보관합니다.

## 3. 수집 정지와 서버 전체 장애

```sh
docker compose stop gateway
python3 deploy/watch.py
docker compose start gateway
python3 deploy/watch.py
```

중지 직후에는 마지막 정상값이 남아 있습니다. 약 30초 후 다시 조회해 collection과 503 응답, 화면의 수집 경로 알림 한 건을 확인합니다. 기본 설정에서는 상태 보고 누락만으로도 125초가 지나면 경보가 발생합니다. 재가동 후 다음 보고를 기다려 정상 복귀 시각을 확인하고 담당자가 조치 후 종료합니다.

| 상태 | 판단과 조치 |
|---|---|
| collection | 측정값·상태 보고가 끊김. 게이트웨이, 브로커, 백로그 확인 |
| storage, monitor | DB 기록 실패 또는 감시기 응답이 35초 이상 없음. 외부 감시에서 조치 |
| rules, rollups, quality, delivery | 마지막 정상 처리 후 각각 15·60·90·30초 초과. 발송 지연과 실패도 확인 |
| clock | 보고 시각과 서버 수신 시각 차이가 5초 초과. 전송 지연과 양쪽 OS 시간 동기화 확인 |
| space, backup | 여유 공간 2 GiB 미만 또는 백업 26시간 경과. 첫 백업은 10분 유예 |
| certificate | 함께 발급한 서버 인증서가 30일 안에 만료되거나 판독 실패. 개별 인증서는 check.sh로 점검 |

서버나 DB 전체가 멈추면 내부 화면과 발송기를 사용할 수 없습니다. 별도 PC에 deploy/watch.py를 복사하고 기존 관리용 SSH 연결의 로컬 포워딩으로 서버 루프백 8000에 연결합니다. 외부로 8000 포트를 열지 마세요. 별도 PC에서 다음 예시의 주소를 교체합니다.

```sh
ssh -NT -o ExitOnForwardFailure=yes -L 127.0.0.1:18000:127.0.0.1:8000 operator@internal-host
```

별도 터미널에서 `PROBE_PORT=18000 python3 watch.py`를 실행합니다. 1분마다 실행하도록 별도 PC의 스케줄러에 등록하고 실패 종료를 감시합니다. 외부 감시 서비스의 HTTPS 성공 보고 URL을 HEARTBEAT_URL 환경 변수로 설정하면 정상일 때만 호출합니다. 3분간 보고가 없을 때 담당자에게 알리도록 외부 서비스에서 설정하세요. 별도 PC나 터널 중단도 포함됩니다. URL은 비밀로 관리합니다. 실제 외부 계정과 통지는 자동으로 설정되지 않습니다.

## 4. 게이트웨이 교체·인증서 폐기

모의 환경은 단일 게이트웨이입니다. 분실 시 즉시 `docker compose stop broker gateway`로 연결을 끊습니다. 기존 CA 개인 키가 남지 않는 구조이므로 교체할 때 브로커·서버·게이트웨이의 신뢰 체계를 함께 바꿉니다. 잠시 수집이 멈춥니다. 여러 실장비에 그대로 적용하지 마세요.

1. 교체 전 가능하면 미전송 건수를 확인하고 큐가 비워질 때까지 기다립니다. 분실 장비에만 남은 자료는 복원할 수 없습니다.
2. 동일 호스트의 모의 게이트웨이를 교체할 때 `sh deploy/rotate.sh`를 실행합니다. 새 인증서와 개인 키를 검사하고 기존 인증서가 새 CA에서 거절되는지 확인한 뒤 서비스를 재생성합니다. DB와 큐는 유지합니다. 폐기된 파일 위치가 출력되면 접근을 차단하고 운영 절차에 따라 안전하게 폐기합니다.
3. PC 전체를 바꾸면 이전 PC를 격리하고 새 PC에 1~2절대로 설치·복원합니다. 분실한 PC의 인증서나 .env를 재사용하지 마세요. 관리자 키, 연동 키, 개인 키, 외부 서비스 비밀도 교체합니다.
4. 새 게이트웨이는 자체 설정이 없으면 서버의 설정을 기다립니다. 센서 관리에서 버전과 적용 완료 표시, 최근 측정값, 시간 동기화, 미전송 수와 수집 경로 알림의 복귀를 대조합니다. 기존 버전보다 낮은 DB 복원 시 2절의 캐시 이동이 필요합니다.

### 서명된 게이트웨이 업데이트

릴리스 관리자가 신뢰 경로로 설치한 RSA 공개 키 /etc/iot-platform/release.pub가 필요합니다. 발급자는 별도 보관한 개인 키로 태그 없는 단일 Docker 이미지 아카이브에 SHA-256 분리 서명을 합니다. 운영자는 `sh deploy/update.sh image.tar image.sig`를 실행합니다. 서명 확인 후 게이트웨이만 바꾸고 새 상태 보고, 최신 설정 적용과 데이터 수신이 없으면 기존 이미지로 복귀합니다. 이 절차는 기본 모의 구성에 맞춥니다. 원본 코드에서 다시 빌드하면 로컬 이미지가 바뀌므로 별도 관리하세요. 배포용 키와 서명된 실제 릴리스는 제공하지 않습니다.

## 5. 점검 기록

- PostgreSQL 17에서 TimescaleDB 2.25.2 및 2.32.3을 사용해 별도 DB 복원, 원본 값과 변경 규칙 유지, 기존 DB·손상 파일 거절을 시험했습니다.
- 빈 시험 폴더에서 새 인증서를 만들고 Mosquitto, 모의 Modbus·BACnet, 서버, 게이트웨이를 실행했습니다. 익명 거절과 로그인, 수집 중단 경보 한 건, 서버 중단 감지, 인증서 교체 후 새 게이트웨이의 추가 CO₂ 설정 수신과 정상 복귀를 확인했습니다.
- 격리 DB용 재현 스크립트는 tests/recovery.sh와 tests/field.sh입니다. 각각 RECOVERY_TEST=yes 또는 FIELD_TEST=yes로 실행합니다. 로컬 PostgreSQL 17의 DB 생성 권한, PGHOST=localhost, PGPORT, TimescaleDB 사전 로드, 프로젝트 패키지, OpenSSL, Mosquitto와 web/dist가 필요합니다. 실행 중인 현장 DB에서 사용하지 마세요.
- 자동화 시험 85개가 통과했습니다. npm audit와 pip-audit 재검사에서 알려진 취약점이 보고되지 않았습니다. 웹 번들 크기 경고가 남았습니다.
- [Docker 설치·복구 자동 시험](docker-checks.md)을 [Ubuntu 24.04 실행기에서 통과](https://github.com/tajogood/iot_platform/actions/runs/52455165714)했습니다. 별도 DB에 첫 정상 측정값과 변경한 규칙을 복원하고 수집기 정지·인증서 교체·서명 거절·정상 업데이트·수집 실패 시 직전 이미지 복귀를 확인했습니다.
- 현장 PC의 정전 후 재기동, 실제 서명 키와 실장비·소방 접점, 외부 감시와 발송, 현장 망 구성은 확인하지 못함. [시운전 점검표](commissioning.md)에 현장 결과를 기록합니다.
