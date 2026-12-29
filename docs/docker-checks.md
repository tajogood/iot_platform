# Docker 설치·복구 인수 시험

[GitHub Actions 실행 목록](https://github.com/tajogood/iot_platform/actions/workflows/commissioning.yml)에서 **Docker commissioning**을 선택합니다. 설치 스크립트, 배포 구성, 서버 의존성 또는 인수 시험 자체가 main에서 변경되면 자동 실행합니다. 그 외 변경은 Run workflow에서 검증할 브랜치를 지정합니다.

시험마다 독립된 Ubuntu 실행기, Compose 프로젝트, DB, 사용자 키, 모의 인증서를 만듭니다. 운영 계정과 현장 장비는 연결하지 않습니다. 마지막 단계에서 해당 실행기의 시험 볼륨을 정리하므로 운영 PC에서 tests/compose.sh를 실행하지 마세요.

| 검사 단계 | 합격 조건 | 실패 시 첫 확인 |
|---|---|---|
| Fresh install and data collection | 새 설치 후 상태 검사 성공, 정상 측정 포인트 4개, 구성 수신 확인, 비로그인 401과 로그인 후 HTML 응답 | 컨테이너 상태와 broker, gateway, server 로그 |
| Backup and restore to separate database | 첫 백업 완료 표시, 별도 수동 백업에서 변경한 CO₂ 기준과 네 포인트 복원, 첫 정상 측정값의 ID·시각·값·품질이 원본과 일치 | backup 로그, dump 파일과 체크섬, DB 버전 |
| Stop collection and rotate gateway trust | 수집 중단 알림 1건, 이전 인증서 거절, 교체 후 수집 및 알림 복귀 | 상태 보고 시각, MQTT 인증서, 서버의 설정 적용 상태 |
| Verify signed upgrade and rollback | 잘못된 서명 거절, 정상 서명 이미지 적용, 수집이 멈추는 시험 이미지 배포 시 직전 이미지로 돌아와 수집 재개 | 서명 확인 결과, 이미지 ID, 재기동 직후 측정·설정 응답 |

## 판정 방법

- 서명 시험은 매 실행마다 만든 임시 키로 수행합니다. 운영 서명 키나 외부 서비스 비밀은 필요하지 않습니다.
- 새 이미지의 성공 여부를 판정할 때 이전 게이트웨이를 멈춘 뒤의 DB 시각을 기준으로 삼습니다. 이 시각 이후에 새 상태 보고, 최신 설정 적용 응답과 정상 측정값이 모두 도착해야 합니다.
- 시험 중 발생하는 서명 거절과 수집 불능 이미지를 되돌리는 메시지는 의도한 동작입니다. 각 단계와 작업 전체의 최종 결과를 확인합니다.
- 실패 시 Diagnostics 단계의 로그를 확인합니다. 애플리케이션을 수정한 경우 새 커밋으로 다시 시험합니다. 같은 코드의 일시적인 실행 환경 실패만 기존 작업을 재실행합니다.

현장 장비, 외부 통지, 실제 서명 키 관리, 정전 후 PC 자동 부팅은 별도 [시운전 점검표](commissioning.md)에 기록합니다. 법정 소방설비의 경보를 따르세요.

## 검증 기록

2026년 12월 29일 [커밋 4ca7be1](https://github.com/tajogood/iot_platform/commit/4ca7be1fc6a4cec39fe703a5860a1df02e63bf78)의 [Docker 인수 시험](https://github.com/tajogood/iot_platform/actions/runs/52455165714)과 [의존성 검사](https://github.com/tajogood/iot_platform/actions/runs/52455165717)가 모두 통과했습니다. 시험용 컨테이너와 볼륨 정리도 완료했습니다.

pg_dump가 TimescaleDB 내부 테이블의 순환 외래 키 경고를 출력했습니다. 이 시험은 스키마가 포함된 전체 백업을 사용하고 복원 전후에 TimescaleDB 복원 함수를 호출합니다. 데이터만 따로 복사하는 방식은 검증 범위에 포함되지 않습니다.
