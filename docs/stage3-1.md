# 3-1단계 · 센서 관리와 수신 품질

2026-12-29 · 미디어아트관 모의 환경

**법정 소방설비의 경보를 따르세요.** 이 시스템은 설비를 제어하지 않습니다.

## 센서 한 개를 연결하는 순서

서버와 게이트웨이는 실행된 상태로 둡니다. 아래 경로는 모두 /api/v1 아래입니다. 관리 요청의 X-Admin-Key와 X-Actor(예시 facility-01)는 필수입니다. 조회용 키로는 관리 요청을 할 수 없습니다. 모의 환경에서 작업자 ID는 직접 기입하는 값입니다. 사용자별 인증은 이후 운영 준비 범위입니다.

1. POST /manage/probe에 아래 JSON을 보냅니다. 원본 235와 변환값 23.5°C를 확인합니다. 시험 결과는 운영 원본에 들어가지 않습니다.
2. 같은 본문을 POST /manage/sensors로 보냅니다. 반환된 revision은 이 센서를 변경할 때 사용합니다. 목록 전체 revision과 다를 수 있습니다.
3. PUT /manage/sensors/mediaart.room2.env.temp_c로 아래 시험 전환 본문을 보냅니다. 예시 5는 2번의 실제 반환값으로 바꿉니다.
4. GET /manage/sensors에서 application이 applied인지 확인합니다. pending은 대기 중, failed는 오류입니다. 설정 적용은 통신 성공과 별개입니다. GET /points에서 해당 point_id의 최신값과 품질을 확인합니다.
5. 측정값을 대조한 후에만 운영 전환 본문을 보냅니다. revision은 3번의 반환값을 사용합니다. 임의의 현장값을 기재하지 마세요.

### 시험 읽기와 등록

```json
{
  "point_id": "mediaart.room2.env.temp_c",
  "name": "제2전시실 온도",
  "source": "modbus",
  "address": 10,
  "unit": "degC",
  "scale": 0.1,
  "interval_s": 60,
  "low": 5,
  "high": 35,
  "max_change": 5,
  "stuck_s": 1800,
  "serial": "T-01"
}
```

### 시험 전환

```json
{"revision":5,"state":"testing","reason":"모의 장비 연결 확인"}
```

### 운영 전환 예시

```json
{"revision":6,"state":"operating","reason":"모의 대조 완료","verified":true,"field_value":23.5,"screen_value":23.5}
```

### 일괄 등록

개별 등록 예시와 CSV의 첫 행이 같은 센서입니다. 둘 중 하나를 선택합니다. [CSV 예제](sensors_demo.csv)는 관리 API용이며 최종 시공사 서식은 7단계에서 별도로 제공합니다. 셸 예시는 관리자 키를 로컬 환경 변수에 준비한 뒤 저장소 루트에서 실행합니다.

```sh
curl -X POST 'http://127.0.0.1:8000/api/v1/manage/csv?dry_run=true' \
  -H "X-Admin-Key: $ADMIN_API_KEY" -H 'X-Actor: facility-01' \
  -H 'Content-Type: text/csv' --data-binary @docs/sensors_demo.csv
```

기본은 미리보기입니다. errors가 비어 있을 때 dry_run=false로 다시 요청합니다. 하나라도 오류가 있으면 전체 등록을 취소합니다. HTTP 응답의 committed와 줄 번호를 확인합니다.

## 장치와 이력

- Modbus TCP 모의 장치 1의 입력 레지스터 10~1009를 읽습니다. 10번부터 degC, %, ppm, kW, ug/m3, count 순서로 여섯 단위가 반복됩니다. 주소와 단위가 맞아야 합니다. 0~2번과 접점은 기본 센서용입니다.
- POST /manage/discover는 지정된 BACnet/IP 모의 장치 601만 대상으로 Who-Is를 수행합니다. 기본 analog-value 1 외에 source=bacnet, address=2, unit=degC로 등록할 수 있습니다. 주소나 포트를 임의로 지정할 수 없습니다.
- PUT /manage/templates/{model}에 등록 형식과 같은 본문을 보내 통신 설정을 저장합니다. GET /manage/templates로 설정을 가져와 새 ID, 이름과 주소에 맞춰 사용합니다.
- spec 전체를 수정할 때도 revision과 reason을 함께 보냅니다. 이름·ID·사용 중 주소 중복과 오래된 버전은 거절합니다. restore에 과거 설정 번호를 넣으면 새 버전이 생깁니다. 통신 매핑 변경은 등록 또는 시험 상태에서만 가능합니다.
- 상태는 registered, testing, operating, maintenance, disabled입니다. disabled는 사용 중지이며 이력과 원본은 유지됩니다. 누수 신호를 중지할 때는 confirm_safety=true가 필요합니다. 점검·시험 자료는 운영 수신률 분모에서 제외합니다.
- POST /manage/sensors/{point_id}/replace로 revision, old_serial, new_serial을 보냅니다. 누적계는 last_value, first_value도 필요합니다. 교체 뒤에는 다시 시험합니다. GET /manage/sensors/{point_id}/history에 이력과 작업자가 남습니다.
- location, photo_ref(사진 참조), installed, warranty_until, battery_changed, calibrated, next_calibration, next_battery를 기록할 수 있습니다. 30일 이내 도래 또는 기한이 지난 항목은 due에 표시합니다. 사진 자체의 업로드와 이메일 발송은 포함하지 않습니다.

## 품질 조회

조회에는 X-API-Key가 필요합니다. 시간은 오프셋이 있는 ISO 8601을 사용하고 종료 시각은 제외합니다.

| 경로 | 요청 및 결과 |
|---|---|
| GET /reception | 정시 start·end, 선택 point_id. group은 sensor, device, space, gateway, all 중 하나. interval은 hour, day, month. 최종 수신률이 낮은 그룹부터 표시 |
| GET /issues | start·end, 선택 point_id·kind. 원본과 분리한 이상 구간과 근거를 최신 2,000건까지 반환 |
| GET /interruptions | 최대 31일. 같은 시간대와 장치의 단절을 묶어 원인 후보 표시. 상태 보고가 주변 125초 내에 없으면 게이트웨이·인터넷으로 묶음 |
| PUT /manage/limits | 관리자 키로 normal과 warning을 0~1 사이 비율로 설정. 기본 0.99와 0.95 |
| POST /manage/corrections | 관리자 키로 point_id, ts, value, reason을 전송. 원본이 있어야 하며 최신 보정값을 조회와 집계에 사용 |
| GET /readings.csv | point_id, start, end 지정. 최대 31일. 원본값·원본 품질·표시값·보정 여부를 함께 반환 |

수신률은 설정 버전의 유효 시간과 운영 상태를 따라 계산합니다. 한 슬롯에서 정상값은 한 번만 셉니다. 측정 시각에서 주기의 2배까지 적시, 그 이후 도착한 자료는 최종에만 포함합니다. 접점은 분당 한 번으로 묶습니다. 점검 제외 시간은 센서별 초를 합산합니다. 그룹별 비율은 건수를 합한 뒤 나눕니다. 보정값은 실제 수신 성공 건수를 늘리지 않습니다. 품질 작업은 기본 15초마다 실행합니다.

누락, 범위 이탈, 급변, 고정, 역행, 중복·역순, 시각 오류, 평소 분포 이탈, 합계 불일치를 기록합니다. 비교 기준은 같은 요일·시각의 직전 4주 중앙값과 설정한 deviation입니다. 전력 합계 비교는 총계 포인트의 components에 하위 전력 포인트 ID를 지정하고 tolerance를 설정합니다. 단절 원인은 추정이며 4단계에서 알림 처리로 연결합니다.

## 검증과 한계

- 실행 중인 API와 게이트웨이를 유지한 채 신규 Modbus 온도의 DB 저장, BACnet 검색과 24.5°C 시험 읽기, 설정 적용 확인, 시운전·교체, CSV 전체 취소와 저장, 복원 및 충돌 거절을 시험했습니다.
- 60분 중 점검 10분, 기대 50건, 적시 47건, 지연 2건, 최종 누락 1건을 주입했습니다. 적시 94%, 최종 98%, 주의로 계산됐습니다. 접점 반복과 중간 주기 변경도 대조했습니다.
- 이상 유형 9종을 전부 검출했습니다. 중복과 역순은 서로 다른 코드로 기록합니다. 동일 메시지 ID의 정상 재전송은 중복 이상에서 제외합니다.
- 신규 시험 8개, 기존 시험 20개, 추가 패킷 시험 1개가 통과했습니다. Modbus 16건과 BACnet 7건은 읽기와 검색뿐이었습니다. 365일 차트 재시험은 0.1456초 이내였습니다.
- 통합 시험은 PostgreSQL·TimescaleDB·Mosquitto와 두 시뮬레이터를 직접 실행했습니다. Docker Compose 설정은 검사했으며 컨테이너 기동, 실장비와 실제 설치 현장은 확인하지 못했습니다. 동시 동적 센서 1,000개 부하는 이번 시험 범위에 포함하지 않았습니다.
- 재현은 [3단계 환경](stage3.md)에서 전용 빈 DB를 두 개 준비해 수행합니다. 첫 DB에서 STAGE31_TEST=1로 python -m pytest tests/test_quality.py를 실행합니다. 둘째 DB에서 새 대기열 폴더와 전용 브로커, 모의 장치, API와 게이트웨이를 실행하고 동일한 키와 DB 설정으로 STAGE31_TEST=1 python -m pytest tests/test_hot.py를 실행합니다. 패킷 검사는 게이트웨이를 중지한 상태로 [2단계 절차](stage2.md)를 따릅니다.
