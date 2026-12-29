# 미디어아트관 IoT 게이트웨이 · 2단계

제1전시실의 모의 전력·온도·누수 상태와 게이트웨이의 마지막 보고를 브라우저에 표시합니다. 실제 설비에 연결하지 마세요. **법정 소방설비의 경보를 따르세요.**

## 내 PC에서 실행

Docker Compose v2와 OpenSSL이 설치된 Linux·macOS 또는 Windows의 WSL에서 실행합니다. 첫 실행에는 이미지와 패키지를 다운로드합니다.

```sh
git clone https://github.com/tajogood/iot_platform.git
cd iot_platform
sh start.sh
docker compose ps
```

[현황 화면](http://127.0.0.1:8000)에서 모의 자료, 정상 수신, 3초마다 바뀌는 kW 값과 최근 60건의 추이를 확인합니다. [현재값 API](http://127.0.0.1:8000/api/v1/current)와 [OpenAPI](http://127.0.0.1:8000/docs)도 같은 PC에서 열립니다. 서비스가 준비되기 전에 접속했다면 잠시 후 새로 고치세요.

- 시작 스크립트가 .env에 DB 암호를 생성하고 certs에 90일짜리 모의 인증서를 만듭니다. 이 파일들은 Git에 포함하지 마세요. 인증서 갱신 시 서비스를 중지하고 certs 폴더를 저장소 밖으로 옮긴 뒤 다시 시작합니다.
- 로그는 `docker compose logs --tail 50 gateway server broker`로 확인합니다. 중지는 `docker compose down`입니다. DB와 대기열 볼륨, .env를 보존하면 이어서 실행할 수 있습니다.
- 개발용 단일 현장입니다. localhost에만 HTTP를 공개합니다. 운영용 인증과 권한, 장기 보관 정책은 아직 없습니다.

## 2단계에서 추가한 기능

- 모의 전력계와 같은 Modbus TCP 장비의 이산 입력 0을 1초마다 읽습니다. 누수 상태가 6초마다 바뀌며, 변화 즉시 기록하고 변화가 없어도 10초마다 확인 기록을 남깁니다.
- BACnet/IP 모의 온도계의 analog-value 1에서 present-value를 2초마다 읽습니다. 게이트웨이의 UDP 응답 포트는 호스트에 공개하지 않습니다.
- [측정 지점별 최신값](http://127.0.0.1:8000/api/v1/points)과 [게이트웨이 상태](http://127.0.0.1:8000/api/v1/gateways/gw-01)를 제공합니다. 상태는 연결 후 첫 보고부터 60초마다 갱신하며 125초가 지나면 미수신으로 처리합니다.
- [모의 포인트 목록](gateway/points.csv)은 3개 장치 매핑에 한정합니다. 중복, 단위와 주기를 시작 시 확인합니다. 새 모의 장치를 구성하려면 해당 드라이버와 서버 허용 목록도 필요합니다. 현장용 CSV와 화면 등록은 이후 단계 범위입니다.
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
