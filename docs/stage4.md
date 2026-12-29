# 4단계 규칙과 알림 시험 기록

모의 자료 전용입니다. **법정 소방설비의 경보를 따르세요.** 화재수신기의 신호를 읽기만 하며 설비 제어 기능은 없습니다.

## 재현 방법

저장소 루트에서 Docker Compose v2와 OpenSSL을 사용합니다. 스크립트는 임의 이름의 프로젝트에서 전용 DB를 만들고 발송을 끈 상태로 시험합니다. 종료 시 해당 프로젝트의 볼륨만 정리합니다.

```sh
sh tests/scenarios.sh
sh tests/scenarios.sh closed_hvac
```

두 번째 명령의 인자를 아래 상황 ID로 바꾸면 한 건씩 실행할 수 있습니다. 각 시험은 가상 시각의 입력을 서버 저장·판정 코드로 처리하고 결과를 확인한 뒤 트랜잭션을 되돌립니다. 현황 화면에는 시험 기록이 남지 않습니다.

| 상황 | ID | 실제 결과 |
|---|---|---|
| 휴관일 냉방 | closed_hvac | hvac 알림 1건 |
| 운영 중 전시 장비 꺼짐 | projector_off | exhibit 알림 1건 |
| 장비실 과열 | heat | heat 알림 1건 |
| 누수 | leak | leak 알림 1건 |
| 센서 멈춤 | silent | silent 알림 1건 |
| 값 누락 | missing | missing 표시 |
| 범위 밖 | range | range 표시 |
| 급변 | jump | jump 표시 |
| 고정된 값 | stuck | stuck 표시 |
| 계량기 초기화 | reset | reset 기록 |
| 시각 오류 | clock | clock 표시 |
| 센서 교체 | replacement | replacement 기록 |
| 게이트웨이 정지 | gateway | gateway 알림 1건 |
| 인터넷 끊김 | internet | gateway 알림 1건 |

품질 표시·계량기 기록 7종은 각각 알림 0건을 확인했습니다. 게이트웨이와 인터넷 단절은 서버가 원인을 확정할 수 없어 같은 수집 경로 알림으로 표시합니다.

## 운영 기준

한국 시간 화~일요일 09시부터 18시 전까지 운영하며 월요일은 휴관합니다. 날짜별 휴관·개관·행사 설정을 우선합니다. 아래 수치는 모의 시험용 가정입니다.

| 대상 | 발생 | 해제 |
|---|---|---|
| 운영 외 hvac | 0.5 kW 초과 30분 | 0.3 kW 이하 |
| 운영 중 projector 또는 exhibit | 0.10 kW 미만 3분 | 0.15 kW 이상 |
| 전력 | 직전 4주 같은 요일·시간별 평균의 중앙값 대비 130% 이상 | 115% 이하 |
| CO₂ | 1,000 ppm 초과 10분 | 900 ppm 이하 |
| server_room 또는 equipment_room | 30°C 초과 5분 | 28°C 이하 |
| 누수·화재·수신기 고장 | 접점 1 즉시 | 접점 0 |
| 센서 무응답 | 수집 주기의 3배 경과 | 한 주기 이내 정상값 |
| 게이트웨이 | 상태 보고 125초 경과 | 65초 이내 보고 |

전력은 과거 4개 시간대가 각각 80% 이상 채워져야 비교합니다. 접점 무응답은 정기 보고 간격 10초를 기준으로 합니다. 여러 센서와 상태 보고가 함께 멈추면 게이트웨이 알림으로 먼저 묶을 수 있습니다.

기본 화면에는 일부 센서만 있습니다. [센서 등록 절차](stage3-1.md)에 따라 운영 상태로 전환한 센서에 규칙이 적용됩니다. 모의 화재·고장 접점은 각각 mediaart.hall.safety.fire와 mediaart.hall.safety.fire_fault입니다. 주소는 1과 2, source는 contact, 단위는 bool, 주기 1초, 배율 1입니다. 모의 계측기의 DEMO_FIRE_STATE는 normal, fire, fault 중 하나입니다.

## 담당자 처리와 발송

같은 센서의 같은 원인은 정상 복귀까지 한 건으로 유지합니다. 정상 복귀 시각과 담당자의 종료 시각은 따로 기록합니다. 복귀한 미확인 건도 목록에 남습니다. 확인 → 조치 → 종료 순으로 처리하며 각 단계에 작업자와 메모를 저장합니다.

- 조회 키로 `/api/v1/alerts`, `/api/v1/alerts/{id}`, `/api/v1/rules`, `/api/v1/calendar?start=2026-12-01&end=2027-01-01`을 조회합니다.
- 관리자 키와 작업자 ID로 `/api/v1/manage/rules/{code}`와 `/api/v1/manage/calendar/{day}`에 PUT을 보냅니다. 안전 접점의 즉시 알림은 고정입니다.
- `/api/v1/manage/alerts/{id}/actions`에 POST로 stage와 note를 보냅니다. stage는 acknowledged, acted, closed 순입니다. 정상 복귀 전에 종료하면 거절됩니다.

**모의 누수 신호가 반복되므로 실제 수신자에게 연결하지 마세요.** 기본 발송은 꺼져 있습니다. 격리된 시험용 SMTP에서만 ENABLE_DEMO_EMAIL=yes, SMTP_HOST, SMTP_PORT(기본 465, TLS), 필요 시 SMTP_USER와 SMTP_PASSWORD를 설정합니다. ALERT_FROM은 발신자, ALERT_TO는 기본 담당자, ALERT_OFF_HOURS_TO는 운영 시간 외 담당자, ALERT_ESCALATE_TO는 15분 미확인 시 다음 담당자입니다. 실패하면 30·60·120·240초 뒤 재시도하며 최대 5회입니다. 담당자가 확인하면 남은 발송은 처리 시 취소합니다.

## 검증 범위

- PostgreSQL 17과 TimescaleDB에서 `python -m simulator.scenarios`로 14개 모두 기대 결과와 일치했습니다. 규칙 시험 24개에 이 14개가 포함됩니다.
- 통신·게이트웨이 14개, 실행 중 설정 변경 3개, 품질 5개, 저장·집계 7개, 화면·권한 3개까지 총 56개가 통과했습니다. 390px 화면에서 확인·조치·종료를 시험했습니다.
- 3-1단계 스키마에 원본 1건을 넣고 새 초기화 SQL을 두 번 적용했습니다. 원본 1건과 기본 규칙 10개가 유지됐고 과거 자료에 대한 알림은 없었습니다.
- 웹 빌드와 Compose 설정 검사를 통과했습니다. Docker 엔진이 없어 컨테이너 실행은 확인하지 못했습니다. 이메일은 대체 발송기로 시험했습니다. 실제 장비와 외부 메일 전달은 확인하지 못함.
