# 미디어아트관 IoT 규칙과 알림 · 4단계

제1전시실의 모의 순시 전력·누적 전력량·온도·누수 상태와 게이트웨이의 마지막 보고를 브라우저에 표시합니다. 실제 설비에 연결하지 마세요. **법정 소방설비의 경보를 따르세요.**

## 내 PC에서 실행

Docker Compose v2와 OpenSSL이 설치된 Linux·macOS 또는 Windows의 WSL에서 실행합니다. 첫 실행에는 이미지와 패키지를 다운로드합니다.

```sh
git clone https://github.com/tajogood/iot_platform.git
cd iot_platform
sh start.sh
docker compose ps
```

[현황 화면](http://127.0.0.1:8000)에서 모의 자료, 정상 수신, 3초마다 바뀌는 kW 값과 최근 60건의 추이를 확인합니다. [로컬 현재값](http://127.0.0.1:8000/local/current)와 [OpenAPI](http://127.0.0.1:8000/docs)도 같은 PC에서 열립니다. 서비스가 준비되기 전에 접속했다면 잠시 후 새로 고치세요.

- 시작 스크립트가 .env에 DB 암호를 생성하고 certs에 90일짜리 모의 인증서를 만듭니다. 이 파일들은 Git에 포함하지 마세요. 인증서 갱신 시 서비스를 중지하고 certs 폴더를 저장소 밖으로 옮긴 뒤 다시 시작합니다.
- 로그는 `docker compose logs --tail 50 gateway server broker`로 확인합니다. 중지는 `docker compose down`입니다. DB와 대기열 볼륨, .env를 보존하면 이어서 실행할 수 있습니다.
- 개발용 단일 현장입니다. localhost에만 HTTP를 공개합니다. 운영용 사용자 인증과 권한 관리는 아직 없습니다.

## 4단계 사용법

기존 설치는 DB를 백업하고 볼륨을 유지한 채 `docker compose down`, `git pull --ff-only`, `sh start.sh` 순으로 업데이트하세요.

1. 현황 화면에서 누수 알림을 열고 .env의 ADMIN_API_KEY와 작업자 ID를 입력합니다. 모의 접점은 주기적으로 바뀝니다. 이메일은 꺼 두세요.
2. 담당자 확인과 조치 메모를 남깁니다. 정상 복귀가 기록되면 종료할 수 있습니다.
3. **규칙 · 운영 달력**에서 발생·해제 기준과 특정 날짜의 운영 시간을 바꿀 수 있습니다.
4. `sh tests/scenarios.sh`로 별도 시험 DB에서 14개 상황을 확인합니다. [규칙별 기준과 시험 결과](docs/stage4.md)를 참고하세요.

## 3-1단계 사용법

기존 설치에서는 원본을 백업하고 `docker compose down`, `git pull --ff-only`, `sh start.sh`로 **한 번 업그레이드**합니다. 기존 데이터 볼륨을 유지합니다. 브로커의 config 주제 권한과 서버·게이트웨이 변경을 함께 반영해야 합니다. 이후 센서 등록과 설정 변경은 재시작 없이 적용됩니다.

- [관리 API와 품질 시험](docs/stage3-1.md) · [모의 센서 3개 CSV](docs/sensors_demo.csv)
- [OpenAPI](http://127.0.0.1:8000/docs)에서 `/api/v1/manage/sensors`로 등록하고 testing(시험 중)으로 바꾼 뒤 실제 측정값과 대조하여 operating(운영)으로 전환합니다. 등록만 한 센서는 수집하지 않습니다.
- 관리자 요청은 .env의 ADMIN_API_KEY를 X-Admin-Key에 넣고 작업자 식별자를 X-Actor에 넣습니다. 조회 요청은 기존 X-API-Key를 씁니다. 전용 관리 화면은 5단계 예정입니다.
- 실장비 주소를 입력하지 마세요. 모의 장비 전용이며 제어 기능이 없습니다.

## 3단계 사용법

기존 설치는 먼저 DB를 백업하세요. 3단계부터 모의 현장의 보관 기한이 지난 측정값과 집계가 자동 정리됩니다. 기존 볼륨을 유지한 채 `docker compose down`, `git pull --ff-only`, `sh start.sh` 순으로 실행합니다. 첫 시작 때 기존 원본도 집계합니다.

- 전력계의 입력 레지스터 1~2를 기능 코드 04로 1분마다 읽어 Wh를 kWh로 변환합니다. 모의 누적계와 순간 전력은 독립적인 시험 신호입니다.
- 화면 하단에서 최근 24시간의 15분별, 7일의 시간별, 365일의 일별 사용량을 확인합니다. 한국 시간으로 완전히 끝난 구간만 표시합니다. 처음 실행하면 기준값을 포함해 온전한 구간이 쌓일 때까지 자료 없음으로 표시됩니다.
- 최근 24시간에 누적값이 줄면 확인 안내를 표시합니다. 교체 정보는 서버 내부의 `replace_meter`로 기록합니다. 센서 교체 화면은 후속 단계입니다.
- 시작 시 .env에 READ_API_KEYS가 없으면 무작위 연동 키를 생성합니다. 시스템마다 고유 키를 쉼표로 구분해 설정하고 서버를 재생성할 수 있습니다. [OpenAPI](http://127.0.0.1:8000/docs)의 Authorize에 키 한 개를 입력하세요. .env를 공유하지 마세요.
- 외부 연동은 X-API-Key 헤더가 필요한 /api/v1 아래 GET 경로만 사용합니다. 로컬 콘솔 전용 /local은 인증이 없습니다. 포트 전체를 인터넷으로 공개하지 마세요. 운영 연동 전에는 TLS와 허용 경로를 별도로 구성해야 합니다.

[3단계 API·집계 기준·시험 기록](docs/stage3.md)

## 2단계에서 추가한 기능

- 모의 전력계와 같은 Modbus TCP 장비의 이산 입력 0을 1초마다 읽습니다. 누수 상태가 6초마다 바뀌며, 변화 즉시 기록하고 변화가 없어도 10초마다 확인 기록을 남깁니다.
- BACnet/IP 모의 온도계의 analog-value 1에서 present-value를 2초마다 읽습니다. 게이트웨이의 UDP 응답 포트는 호스트에 공개하지 않습니다.
- [측정 지점별 최신값](http://127.0.0.1:8000/local/points)과 [게이트웨이 상태](http://127.0.0.1:8000/local/gateways/gw-01)를 제공합니다. 상태는 연결 후 첫 보고부터 60초마다 갱신하며 125초가 지나면 미수신으로 처리합니다.
- [초기 포인트 목록](gateway/points.csv)은 첫 실행용 기본 4개입니다. 서버 설정 수신 이후에는 마지막으로 저장한 설정을 우선합니다. 모의 관리용 CSV와 초기 목록의 형식이 다릅니다.
- 1단계 실행 환경은 기존 데이터 볼륨을 유지한 채 start.sh를 다시 실행합니다. 브로커 ACL 변경을 반영하려면 먼저 docker compose down으로 중지합니다. 기존 미확인 메시지가 있으면 먼저 1단계에서 전송을 완료하세요.

## 수집과 저장

1. 가상 전력계의 장치 번호 1, 입력 레지스터 0을 1초마다 기능 코드 04로 읽어 100으로 나눕니다. 실패하면 값은 null, 품질은 comm_error입니다.
2. 게이트웨이가 SQLite에 먼저 기록합니다. Mosquitto에서 각 클라이언트 인증서의 이름에 따라 readings와 ack 주제의 발행·구독을 구분합니다.
3. 서버가 TimescaleDB에 저장한 뒤 MQTT로 메시지 ID를 확인합니다. 확인이 없으면 같은 메시지를 다시 전송합니다. 충돌자료는 확인하지 않으므로 현재 단계에서는 대기열이 멈출 수 있습니다.
4. 브라우저는 0.5초마다 조회합니다. 5초가 지난 값이나 통신 실패는 현재 전력 대신 상태로 표시합니다. 시간은 한국 기준입니다.

## 자동 시험

서비스를 가동한 상태에서 같은 PC의 Python 3.12로 실행합니다. 가상 전력계와 시험 PC의 시계가 일치해야 합니다.

```sh
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt -r tests/requirements.txt
python -m playwright install chromium
python -m pytest -s tests
```

[2단계 시험과 재현 방법](docs/stage2.md) · [1단계 시험 기록](docs/stage1.md) · [설계](docs/design.md) · [기본 가정](docs/assumptions.md) · [개발 지침](PROMPT.md)
