# 미디어아트관 IoT 운영 대시보드 · 8단계

제1전시실의 모의 순시 전력·누적 전력량·온도·누수 상태와 게이트웨이의 마지막 보고를 브라우저에 표시합니다. 실제 설비에 연결하지 마세요. **법정 소방설비의 경보를 따르세요.**

## 전시관 시연

통합 현황의 **시연 모드**에서 계절·운영일·시간대를 바꾸고 공간별 전력과 관람객, 누수·환기·야간 냉난방 상황을 확인할 수 있습니다. 가상 수치는 운영 기록에 저장하지 않습니다.

[시연 방법 및 오프라인 HTML 빌드](docs/stage8.md) · [시연 파일 및 자동 시험](https://github.com/tajogood/iot_platform/actions/workflows/dashboard.yml)

## GitHub에서 운영 화면 실행

[Codespaces 열기](https://codespaces.new/tajogood/iot_platform)에서 새 환경을 만들면 `sh start.sh`가 자동 실행됩니다. 최초 빌드와 DB 준비가 끝나면 **Ports → 8000 → 브라우저에서 열기**를 선택합니다. 포트는 Private으로 유지하세요. 연결이 늦어지면 터미널에서 `docker compose ps`를 확인하세요.

- 로그인 ID는 `bootstrap`입니다. 비밀번호는 탐색기에서 루트의 `.env`를 열어 `ADMIN_API_KEY=` 뒤의 값만 복사하세요. 이 값을 공유하지 마세요.
- **센서 관리**에서 관리자로 로그인하면 목록이 자동으로 열립니다. **+ 센서 등록**을 누릅니다. [시험용 주소와 단위](docs/stage5.md)를 참고하세요.
- 모의 장비 전용입니다. 사용 후 [Codespaces 목록](https://github.com/codespaces)에서 중지하세요. 보관 중에도 저장 용량을 사용합니다. 환경을 삭제하면 해당 환경의 시험 데이터도 사라집니다.

### 센서 등록과 수집

**+ 센서 등록**에서 시험 읽기로 한 번 확인하고 작업 선택을 **신규 등록**으로 바꿔 실행합니다. 등록만 한 장비는 대기합니다. 목록에서 **관리 → 시험 전환** 후 사유를 입력하고 실행하면 설정이 게이트웨이에 전달되어 주기 수집이 시작됩니다. 현장값을 대조한 뒤 운영으로 전환하세요.

모의 게이트웨이는 Modbus TCP와 BACnet/IP를 폴링하고 접점은 Modbus 입력으로 읽습니다. 점검 중에도 수집하며 사용 중지 시 수집 대상에서 빠집니다. 내부 Mosquitto 브로커는 인증서 기반 TLS 8883을 사용합니다. `sites/demo/gateways/gw-01/` 아래 readings는 측정값, status는 상태 및 설정 응답, config는 설정과 시험 요청, ack는 수신 확인입니다. 임의의 외부 센서 토픽 구독이나 HTTP 푸시 수신은 지원하지 않습니다.

## 내 PC에서 실행

Docker Compose v2와 OpenSSL이 설치된 Linux·macOS 또는 Windows의 WSL에서 실행합니다. 첫 실행에는 이미지와 패키지를 다운로드합니다.

```sh
git clone https://github.com/tajogood/iot_platform.git
cd iot_platform
sh start.sh
docker compose ps
```

첫 로그인 ID는 `bootstrap`, 비밀번호는 이 PC의 `.env`에 자동 생성된 `ADMIN_API_KEY` 값입니다. 관리 메뉴에서 개인 키를 발급한 뒤 해당 사용자 ID와 개인 키로 접속하세요. 브라우저가 계정을 기억하면 새 비공개 창을 사용하세요.

[현황 화면](http://127.0.0.1:8000)에서 모의 자료, 정상 수신, 3초마다 바뀌는 kW 값과 최근 60건의 추이를 확인합니다. [로컬 현재값](http://127.0.0.1:8000/local/current)와 [OpenAPI](http://127.0.0.1:8000/docs)도 같은 PC에서 열립니다. 서비스가 준비되기 전에 접속했다면 잠시 후 새로 고치세요.

- 시작 스크립트가 .env에 DB 암호를 생성하고 certs에 90일짜리 모의 인증서를 만듭니다. 이 파일들은 Git에 포함하지 마세요. 갱신과 교체는 아래 7단계 절차를 따르세요.
- 로그는 `docker compose logs --tail 50 gateway server broker`로 확인합니다. 중지는 `docker compose down`입니다. DB와 대기열 볼륨, .env를 보존하면 이어서 실행할 수 있습니다.
- 개발용 단일 현장입니다. localhost에만 HTTP를 공개합니다. 관리 작업은 역할별 키로 제한합니다. Compose는 브라우저 기본 인증을 적용합니다.

## 7단계 설치와 운영

- [새 PC 설치, 기존 설치 업데이트, 백업·복구, 수집 중단 시험, 인증서 교체](docs/stage7.md)
- [Docker 자동 인수 시험](docs/docker-checks.md) · [GitHub Actions 실행 결과](https://github.com/tajogood/iot_platform/actions/workflows/commissioning.yml)
- [현장 시운전 및 인수 점검표](docs/commissioning.md)
- [시공사 입력 서식](docs/contractor.csv) · [모의 작성 예시](docs/contractor-example.csv)

기본 구성은 모의 게이트웨이 1대입니다. DB는 로컬 backups 폴더에 매일 백업합니다. 별도 저장소 복제와 서버 전체 중단을 알릴 외부 감시는 직접 설정해야 합니다. 외부 AI와 실제 이메일은 기본으로 꺼져 있습니다.

## 6단계 사용법

기존 설치는 DB와 .env를 백업하고 볼륨을 유지한 채 `docker compose down`, `git pull --ff-only`, `sh start.sh` 순으로 업데이트합니다.

- **절약 안내**에서 분석 날짜를 선택하고 **사용량 분석**을 누릅니다. 기본값은 한국 시간 어제입니다. 처음 설치한 날에는 오늘을 선택해도 운영 외 측정 자료가 충분히 쌓이기 전까지 안내가 없습니다.
- 전력 단가를 입력하면 추정 금액도 볼 수 있습니다. 담당자는 근거를 확인하고 반영 여부와 메모를 기록합니다.
- 외부 AI 호출은 기본으로 꺼져 있습니다. [계산식, AI 설정, 검증 결과](docs/stage6.md)를 참고하세요.

## 5단계 사용법

DB와 .env를 백업한 뒤 기존 볼륨을 유지하고 `docker compose down`, `git pull --ff-only`, `sh start.sh` 순서로 업데이트합니다. 이전 버전에서 종료 시각 없이 점검을 시작한 센서는 상태를 확인한 뒤 직접 점검을 종료하세요.

- **현황**에서 공간별 측정값과 오늘 사용량을 확인하고 **에너지**에서 월별 추이와 전월 대비를 봅니다.
- **센서 관리**에서 관리자 로그인으로 자동 조회합니다. 자동 인증이 불가능하면 작업자 ID와 관리자 키를 입력합니다. 시험 읽기, 등록, 교체, 설정 복원, 종료 시각을 지정하는 점검을 지원합니다.
- **보고서**에서 시작일과 종료일을 지정해 에너지·알림·수신률 자료를 CSV 또는 Excel로 받습니다.
- [화면 사용법과 시험 결과](docs/stage5.md)에서 개인 키 권한과 모의 센서 예시를 확인하세요.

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
- 관리자 요청은 .env의 ADMIN_API_KEY를 X-Admin-Key에 넣고 작업자 식별자를 X-Actor에 넣습니다. 조회 요청은 기존 X-API-Key를 씁니다. 센서 관리 화면에서도 등록할 수 있습니다.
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

## 게이트웨이 관리와 HTTP PUSH

기본 gw-01은 기존 Modbus·BACnet 폴링 및 MQTT 경로를 유지합니다. 추가 장비는 HTTP PUSH 방식입니다. Codespaces 기존 설치는 `git pull --ff-only && sh start.sh`로 갱신하고 브라우저를 새로고침하세요. 기존 데이터 볼륨은 유지합니다.

1. 관리자로 **게이트웨이 관리 → + 게이트웨이 등록**에서 ID(예: gw-02), 장비명, 위치, 지연 기준을 입력합니다. 키는 한 번만 표시하며 장비의 비밀 저장소에 보관하세요.
2. **센서 관리 → + 센서 등록**에서 통신 방식 HTTP PUSH를 선택하고 연결 장비와 센서 ID(예: farm.house1.env.temp), 단위와 예상 수신 주기를 지정합니다. 송신 측에서 단위 변환까지 마친 값을 보냅니다. 주기는 서버가 장비를 호출하는 주기가 아닙니다.
3. 등록 후 관리에서 시험 전환을 실행합니다. 시험·운영·점검 상태만 수신하며 게이트웨이 관리에서 연결 센서와 최근 값을 확인합니다. 현장 대조 후 운영으로 전환하세요.
4. 수신 중지는 해당 장비의 모든 전송을 거부합니다. 키 재발급 시 기존 키가 즉시 만료됩니다. 마지막 유효 전송 또는 heartbeat 이후 지연 기준을 넘기면 지연으로 표시합니다. 화면은 15초마다 갱신합니다.

### 전송 예시

아래는 같은 호스트에서 실행하는 시험 예입니다. 장비 키를 환경변수 GW_KEY로 설정합니다. 별도 장비 연결에는 인증된 사설망과 HTTPS가 필요합니다. Compose는 기본적으로 localhost로 제한되며 Codespaces의 비공개 포트에는 GitHub 인증도 필요합니다. 외부 공개 및 실제 설비 연결은 이 시험 범위에 포함하지 않습니다.

```python
from datetime import datetime, timezone
import json, os, uuid, urllib.request

base = "http://127.0.0.1:8000/api/v1/gateways/gw-02/"
batch = {"message_id": str(uuid.uuid4()), "readings": [{
    "point_id": "farm.house1.env.temp", "ts": datetime.now(timezone.utc).isoformat(),
    "value": 22.7, "quality": "good"
}]}
req = urllib.request.Request(base+"readings", data=json.dumps(batch).encode(),
    headers={"Content-Type":"application/json", "X-Gateway-Key":os.environ["GW_KEY"]})
print(urllib.request.urlopen(req, timeout=10).read())
```

POST readings는 요청당 1~100건입니다. 측정 시각은 시간대를 포함하고 서버 기준 과거 7일~미래 5초 범위입니다. 응답이 유실되면 같은 UUID와 내용으로 재시도합니다. 동일 UUID로 내용을 바꾸면 409, 인증 실패는 401, 수신 중지 또는 소속·상태 오류는 403입니다. 데이터가 없는 동안 같은 장비 키로 POST heartbeat를 본문 없이 호출할 수 있습니다. 새 장비에 MQTT 인증서나 브로커 권한을 자동 발급하지 않습니다.

## 센서 직접 HTTP PUSH 수신

게이트웨이 없이 JSON을 보내는 장비는 **센서 관리 → + 센서 등록 → 통신 방식 → 센서 직접 PUSH**로 등록합니다. 예를 들어 센서 ID는 `farm.house2.env.temp`, 단위는 `degC`, JSON 측정값 경로는 `data.temp`입니다. 최상위 값은 `value`처럼 입력합니다. 점으로 구분한 객체 키를 최대 8단계까지 지원하며 배열 인덱스는 지원하지 않습니다.

1. 등록 직후 표시되는 수신 주소와 센서 키를 장비에 저장합니다. 키를 잃어버리면 해당 센서 관리에서 재발급합니다. 기존 키는 즉시 만료됩니다.
2. **관리 → 시험 전환** 후 아래처럼 전송합니다. 같은 호스트의 시험 예시이며 SENSOR_KEY 환경변수에 센서 전용 키를 설정합니다. 관리자 키를 장비에 넣지 마세요.
3. **새로고침**으로 최근 값과 수신 시각을 확인합니다. 시험·운영·점검 중 수신하고 사용 중지 시 차단합니다. 측정 시각은 서버 수신 시각, 주기는 예상 전송 간격입니다.

```sh
curl -X POST http://127.0.0.1:8000/api/v1/sensors/farm.house2.env.temp/push \
  -H "X-Sensor-Key: $SENSOR_KEY" -H 'Content-Type: application/json' \
  -d '{"data":{"temp":23.5}}'
```

1회에 최대 64 KiB의 JSON에서 단일 숫자를 읽습니다. 재시도 시 동일한 UUID를 X-Message-ID 헤더에 넣고 동일 본문을 전송하세요. 헤더 생략 시 매 요청을 새 측정으로 처리합니다. 키 오류 401, 상태 오류 403, 같은 ID의 본문 충돌 409, 크기 초과 413, 매핑 오류 422입니다. 기존 게이트웨이와 동일하게 외부 연결에는 사설망 및 HTTPS 구성이 필요합니다. Codespaces 비공개 포트에는 GitHub 인증이 별도로 필요합니다.
