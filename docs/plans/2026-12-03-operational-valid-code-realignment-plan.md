# 실운영 유효 코드 중심 재편 — 안전 증거는 유지하고 유지보수 표면은 줄인다

상태: **수행 완료(12-03 라운드 · PR 22건, 기록 §8) — 실운영 유효 코드 중심 재편.** 남은 항목은 §8 의 «하지 않은 것» 표가 가리키는 곳으로 넘어갔다(R2 보드 M4 · M5 는 Gate 1 뒤, 세션 래퍼 문구는 승격 #1340 뒤). 기준선 재현 후 백업·복원과 보안 수정을 우선한다. 미사용 코드·중복·시험 경로는 독립적으로 정리하고, 이후 읽기 전용 replay/perf 조회를 확장한다. 줄 수보다 실제 위험 증거와 사용자 작업 완료를 게이트로 삼는다.

- 작성: 2026-12-03 · 상태: **수행 완료** — 운영자 2026-12-03 수행 지시, 수행 기록은 §8 · 등급 C(계획)
- 기준: `main` 기준 커밋 `0bca2e1a`. 12월 2~3일 최초 감사와 12월 3일 워크트리 재검증의 범위는 §2·§7에 기록했다.
- 상위 규칙: 루트 `CLAUDE.md`, [위험 우선 전환](2026-11-30-tos-risk-first-realignment-plan.md),
  [한 바퀴 운영](2026-11-29-tos-full-loop-trial-plan.md)
- 기존 조사 재사용: [코드 절반 이하](2026-11-13-tos-code-halving-plan.md),
  [배선·레거시 퇴역](2026-11-28-tos-wiring-legacy-retirement-plan.md)

## 0. 결정과 성공 정의

**안전성은 실제 위험을 막는 재현 가능한 증거로 평가한다.**
운영에 필요한 코드와 안전 증거는 유지하되, 소비자가 없는 구현은 퇴역하고 시험 하네스는
production package에서 분리한다. 이후에는 기존 결정·측정 경로를 재사용하는 사용자 기능만 확장한다.

운영자가 확인할 성공 조건은 다음 네 가지다.

1. 운영자가 사용하는 진입점과 실제 배포 코드가 일치한다.
2. 중복 주문 방지, 실전 차단, 위험 한도, 복구, golden replay의 증거가 유지된다.
3. 지원 환경의 표준 테스트가 반복 실행에서 안정적으로 끝나고, 백업·복원과 의존성 보안이 green이다.
4. 화면과 CLI가 기존 커널·측정 판정을 다시 구현하지 않으면서 실제 운영 작업을 완료한다.

줄 수는 단계별 전후를 기록하되 목표 비율을 정하지 않는다. 테스트 수를 줄이는 것도 목표가 아니다.

## 1. 바뀌지 않는 경계

- 실전 주문 0, 실전 키 GET 전용, 실전 선물 주문·증거금 영구 차단을 유지한다.
- 운영 구간의 고정 리비전, tenant 트리, 잎, 세션 래퍼·cron은 바꾸지 않는다. 코드 배포와 pin 이동은
  [게이트 규칙](2026-12-01-tos-risk-first-gates.md)의 구간 경계 결정이다.
- Setup D 증인과 활성 생산자의 결정·필드·digest를 정리 PR에서 바꾸지 않는다. 증인 퇴역은 별도 결정이다.
- 실패하는 테스트를 지우거나 기대 메시지를 완화하고, skip/xfail을 늘려 green을 만들지 않는다.
- 새 영구 dead-code 검사기, 판정 레지스터, 소스 문구 drift 테스트를 만들지 않는다. 조사는 일회성 명령과
  PR 본문 증거로 충분하다.
- 삭제·동작 수정·UI 기능은 PR을 나눈다. 패키지 변경에 필요한 digest는 같은 PR의 별도 커밋으로 재도출한다.
- 새 구현 전에 기존 모듈·표준 라이브러리·선언된 의존성·검증된 OSS를 비교한다. 비슷한 실행 경로를
  다시 만들지 않는다.

## 2. 기준선과 코드 대조 결과

외부 소비자가 없는 모듈을 줄이고 동등성·복구 시험을 보존한다는 기존 진단은 코드와 일치한다. 백업 실패와 의존성 패치를 먼저 해결하고, 운영 효율 개선은 반복 읽기와 CLI·화면의 이중 집계처럼 같은 입력에서 효과를 검증할 수 있는 경로부터 시작한다.

기준 커밋의 추적 경로 2,084개를 목록화했다. 이 중 Python 파일은 1,493개다. CLI·도구·커널·런타임, 웹, 빌드·배포·모니터링·SQL·CI에서 정리 후보를 찾고, 아래 항목은 호출자와 시험까지 추적했다. 운영 호스트의 cron·외부 호출과 실제 배포 이미지는 이번 조사 범위 밖이다.

| 항목 | 관측 | 해석 |
| --- | --- | --- |
| Python 물리 줄 수 | 전체 404,840 · `tests/` 경로 248,702(61.4%) · 나머지 156,138 | 주석·공백 포함. 원 집계 246,360은 `tos/runtime/cp3/tests` 2,342줄을 누락했고 404,773은 로컬 수정분을 포함했다. |
| 비테스트 Python의 분포 | 최상위 `tos/`·`tools/` 합계 80.7%, `services/`·`cli/` 합계 2.5% | 폴더별 규모다. 시험 전용 worker도 배치된 경로에 따라 비테스트로 집계된다. |
| 운영·진단 import 도달성 | 최초 감사 추정 약 145,267줄, 당시 폐포 밖 약 1.3만 줄 | 원 조사 진입점·분모를 복원하기 전에는 삭제 가능량을 산출할 수 없다. 패키지 초기화로 로드되는 코드도 포함한다. |
| 프런트엔드 | `strategy-builder-ui/src` TS·TSX 구현 10,105줄, 테스트 9,669줄 | 기존 `/tos`와 API proxy를 포함한다. |
| 루트·커널 시험 | 최초 감사에서 루트 7개 파일 247실패·나머지 4,499통과, 커널 SQLite fork 2실패 | 루트 실패 원인은 미분류다. 커널 자식 프로세스의 segfault는 OS·시작 방식별로 재현한다. |
| 런타임 시험 | 최초 감사에서 백업 2실패·동시성 segfault·직렬 전체 timeout. 이번 백업 표적 실행은 2실패·1통과 | 관측 지점과 복원 가능한 범위는 §7에 기록했다. Linux 및 전체 실행 결과는 미확인이다. |
| 웹 검증·의존성 | 최초 감사에서 596테스트·lint·build 통과, 운영 의존성 audit 9건 | lock의 Next·Axios 영향 범위와 실행 이미지 구성은 P3에서 다룬다. 전체 검사·audit 수치는 이번 재실행값이 아니다. |

2026-11-29 CI형 병렬 성공과 macOS 직렬 실패는 실행 조건이 다르다. 실행 비용은 현재 CI 작업별 소요시간과 `pytest --durations`로, 정리 효과는 같은 입력·플랫폼의 전후값으로 평가한다. [루트 CI 측정 이력](../../.github/workflows/test.yml)

### 2.1 추가로 찾은 정리 기회와 보존 근거

- **CP3 보고서의 SQLite 읽기.** `status_board.read_leaf`를 녹화 fixture의 정상 잎 하나에 호출하니 evidence 2회, marketfeed 2회, inbox 1회를 열었다. 결정 기록을 만들며 읽은 snapshot을 상태판에서 다시 읽는다. 주식 종목 export는 체결을 위해 `perf.read_leaf`도 호출하며, 일지 역시 기간에 걸친 세대를 읽을 때 두 reader를 쓴다.
  한 번의 잎 조회 안에서 snapshot 재사용을 먼저 검토한다. 같은 fixture로 DB 열기 횟수·export 시간과 JSON 값을 비교하고, 보관 세대·미해결 주문·부분 읽기 오류의 처리를 유지한다. [상태판](../../tools/tos_cp3/status_board.py) · [결정 입력](../../tools/tos_cp3/session_inputs.py) · [종목 export](../../tools/tos_cp3/export_symbols.py)

- **CLI·화면의 일지 합계.** `day_report.clean_days`·`_strategy_total_lines`와 TS의 `cleanDays`·`journalTotals`가 날짜별 분모·전송별 손익을 각각 계산한다. 전송 그룹 순서도 CLI는 정렬하고 UI는 문서에 처음 나온 순서를 쓴다.
  P4에서 기존 Python 계산으로 요약을 한 번 생성하고 CLI·화면이 같은 결과를 표시한다. 두 전송, 진행 중인 날, 손익 미상, 카나리아 제외를 같은 fixture로 대조하고 기존 `tos-days/1` 문서 호환을 확인한다. [CLI 집계](../../tools/tos_cp3/day_report.py) · [화면 집계](../../strategy-builder-ui/src/lib/dashboard/tosDays.ts)

- **CP3 필드 생산자 → 지표 패키지.** `FieldEvaluator` 하나를 import한 새 프로세스에서 `shared.indicators.*` 30개와 `talib`·`pandas`가 로드됐다. 패키지 초기화가 reference·streaming·TA-Lib backend까지 불러온다.
  P2에서 활성 필드·증인 API를 보존하고 불필요한 초기화만 분리할 수 있는지 본다. 새 프로세스 실행 중앙값은 빈 명령 19ms, 필드 import 포함 316ms였다(각 5회). 변경 후 같은 조건의 시간과 필드·결정 digest를 비교한다. [생산자](../../tools/tos_cp3/produce_fields.py) · [지표 패키지](../../shared/indicators/__init__.py)

- **CI의 golden replay 중복 실행.** 루트 `tests/tools` shard와 전용 `tos-replay-golden`이 함께 도는 변경에서는 같은 파일을 두 번 실행한다. 현재 양쪽 조건으로 해당 파일을 수집하니 test ID 38개가 모두 같았다.
  P2에서는 전용 job과 `tos-firewall`의 필수 의존을 유지하고 루트 shard에서 이 파일만 제외하는 안을 비교한다. 변경 전후 PR 경로별 수집 목록·coverage·실제 CI 시간을 확인한다. 독립적으로 필요한 `tos-gate`·`tos-firewall`·`ruff` 이름과 복구 drill은 유지한다. [루트 CI](../../.github/workflows/test.yml) · [전용 CI](../../.github/workflows/tos-firewall.yml)

- **Dashboard 파일 읽기.** projection·days·status·symbols·bars 다섯 route가 파일을 열고 같은 FD의 `fstat`으로 mtime을 얻은 뒤 JSON을 읽는다. 이 순서가 원자 교체 중 내용과 시각의 일치를 보장한다.
  P4에서 같은 reader가 더 필요하면 이 I/O 부분만 재사용한다. 스키마·누락 사유·redaction은 route별 계약으로 검증한다. exporter와 BFF 사이의 redaction은 양쪽을 같은 fixture로 검증하는 의도된 중복이다. [days reader](../../services/dashboard/routes/tos_days.py) · [redaction 경계](../../services/dashboard/routes/_redact.py)

- **모니터링 배선.** 루트 Compose는 Prometheus 설정만 마운트한다. 그 설정이 참조하는 alert rules 마운트와 `redis-exporter` 서비스는 별도 monitoring Compose에 있다.
  어느 구성을 운영에서 띄우는지 확인한 뒤 기존 W1에서 문서·설정을 맞춘다. 경보를 유지하면 현재 지표 수집부터 rules 로드·알림 수신까지 격리 환경에서 확인한다. [루트 Compose](../../docker-compose.yml) · [모니터링 Compose](../../monitoring/docker-compose.yml) · [설정](../../monitoring/prometheus/prometheus.yml)

- **구형 SQL·설정.** `sql/views/`의 두 일별 equity 뷰는 옛 TradingOrchestrator가 채우던 ClickHouse 거래 테이블을 읽는다. `kill_switch.yaml`은 제거된 서비스와 경로 helper를 가리킨다.
  기존 퇴역 조사에서 외부 조회·배포 스크립트를 확인한 뒤 파일별로 보관·퇴역한다. DB 객체 변경은 계획에 포함하지 않는다. [SQL 뷰](../../sql/views) · [설정](../../config/kill_switch.yaml)

### 2.2 코드 슬롭과 재사용 규칙

**규칙은 어디에 있는가.** 감사 기준 커밋 `0bca2e1a`의 루트 `CLAUDE.md`에는 기존 모듈·검증된 도구 우선, 기능 계획에 재사용 후보 명시, 안전 근거 보존이 이미 있다. 이번 변경은 루트에 **Anti-Slop And Reuse** 절을 추가한다. 이 절은 저장소·표준 라이브러리·선언된 의존성 우선, 불필요한 단일 호출 래퍼와 코드 해설 주석 제거, 공개 계약·외부 입력 검증 보존을 구체화한다. TOS에는 런타임의 `shared.*` import 금지와 프로세스 경계가 적용된다. [루트 규칙](../../CLAUDE.md) · [TOS 규칙](../../tos/CLAUDE.md)

**먼저 확인할 판정 차이.** `session_inputs`의 거래일·마감 판정, `status_board.bar_close_ms`, `export_symbols._kst_bar_time`은 모두 같은 분봉 ID를 분해한다. 거래일은 KST로 변환하지만 마감 판정은 ID에 적힌 오프셋에 장 마감 시각을 붙인다. 같은 봉을 UTC로 표기하면 `consumed-ids`의 미소비 사유가 바뀐다(재현은 §7). 현재 live producer는 KST ID를 생성한다. R2 담당자와 외부·과거 입력의 오프셋 계약을 먼저 확인한다. 유효한 입력은 한 곳에서 시각으로 파싱하고, 거래일·마감·표시 변환은 각 용도에 맞춘다. 마감 판정의 의미가 바뀌는 수정은 별도 회귀 시험·PR로 다룬다. [입력·마감 판정](../../tools/tos_cp3/session_inputs.py) · [상태판](../../tools/tos_cp3/status_board.py) · [종목 표시](../../tools/tos_cp3/export_symbols.py) · [생산자](../../tools/tos_cp3/live_producer/producer.py)

**바로 정리할 후보**

- **CLI 초기화와 도움말.** `sts tos`의 10개 하위 명령이 저장소 루트를 `sys.path`에 넣는 같은 두 줄을 반복한다. 명령 안에서 호출하는 로컬 함수 하나로 모으면 도구의 지연 import와 checkout 동작을 유지할 수 있다. `sts --help`와 `sts tos --help`는 전체를 ‘읽기 전용’이라 부르는데, 후자는 `ingest-bars --write`를 예시로 든다. 두 도움말에 조회·export·명시적 쓰기를 정확히 표기하고 실제 JSON·종료코드와 기본 dry-run을 확인한다. [최상위 CLI](../../cli/main.py) · [하위 명령](../../cli/commands/tos_status.py) · [분봉 입력 시험](../../tests/tools/test_cp3_ingest_session_bars.py)
- **지표 시험의 입력.** 지표 동등성·참조값·계약 시험 3개가 각각 `_build_ohlcv`를 정의한다. 세 함수를 실행한 결과 64봉의 시가·고가·저가·종가·거래량이 모두 같았다. 이 입력 생성만 지표 시험 디렉터리에서 공유한다. 각 시험의 기대 수치·워밍업·인과성 단언과 변경 가능한 DataFrame의 시험별 생성은 유지한다. [동등성](../../tests/unit/indicators/test_calc_parity.py) · [참조값](../../tests/unit/indicators/test_reference.py) · [계약](../../tests/unit/indicators/test_reference_contract.py)
- **설명과 단일 호출 래퍼.** 기준 커밋의 `_get_correlation_id`는 현재 ID를 반환한다고 설명하지만 구현은 항상 새 UUID의 앞 8자를 생성한다. 이번 변경에서 식을 호출 지점으로 옮기고 `create_app`의 라우트 등록처럼 다음 줄을 다시 설명하는 주석을 정리했다. 부모 메시지의 ID 상속·명시된 ID 우선순위 및 인증 분기의 동작은 보존한다. [발행기](../../shared/streaming/publisher.py) · [대시보드 초기화](../../services/dashboard/app.py)
- **실행되지 않는 시험.** WebSocket 인증 시험 2개는 첫 줄에서 항상 `skip`한다. 사유는 TestClient 대기인데 남은 본문은 앱의 미들웨어 목록만 조회한다. 그중 하나는 개발 모드를 켜고 인증 미들웨어가 등록되기를 기대해 `create_app`의 분기와도 어긋난다. P2에서는 앱 구성 시험의 환경과 기대값을 맞춰 실행하고, 실제 요청 허용·거절은 기존 ASGI 시험에서 검증한다. [WebSocket 시험](../../tests/unit/dashboard/test_websocket_auth.py) · [앱 구성](../../services/dashboard/app.py)

**관련 런타임 작업 때 재사용할 후보.** 시세 입력과 MOCK 전송의 `_evidence_recorder`는 같은 인자로 `store.append`를 호출한다. 전송 쪽 함수는 이미 `evidence_recorder`로 노출되어 composition root와 finalize가 재사용한다. 두 함수를 가짜 저장소에 연결하니 필드 복사, `kind/record_class/runtime_identity`, 저장 실패 전파가 일치했다. 런타임 수정이 허용된 별도 PR에서 시세 배선도 그 함수를 사용하고, 두 경로의 실제 기록 계약을 확인한다. [시세 배선](../../tos/runtime/src/tos_runtime/compose/_marketfeed_wiring.py) · [전송 배선](../../tos/runtime/src/tos_runtime/compose/_transport_wiring.py) · [기존 소비자](../../tos/runtime/src/tos_runtime/compose/_finalize_wiring.py)

**분리할 근거가 있는 사례.** 도구와 런타임의 MOCK 요청 속도 제한은 프로세스 간 같은 파일 형식을 지켜야 한다. import 경계를 유지하고 기존 호환 시험으로 확인한다. 숫자 변환도 이름만 보고 합치면 동작이 바뀐다. 빈 문자열에서 `parse_float`는 `0.0`, `to_float`는 `None`이며, `"1,234"`도 각각 `1234.0`과 `None`이다. P1에서 `parsing.py`의 소비자와 퇴역 여부를 따로 판정한다. [속도 제한 호환 시험](../../tests/tools/test_cp3_ops_shared_pace.py) · [파싱](../../shared/utils/parsing.py) · [변환](../../shared/utils/coercion.py)

`profit_pct`도 단위를 확인해야 한다. `shared.risk.primitives.pnl`은 아직 exit 구현을 연결할 예정이라고 설명하지만 `SetupTargetExit`는 이미 해당 함수를 호출한다. 이 함수는 5%를 `0.05`로, `shared.utils.calc.calc_profit_pct`는 `5.0`으로 반환한다. 생산자가 `SetupTargetExitConfig`를 읽는 동안에는 증인 보존 범위를 먼저 확인하고, 과거 연결 계획을 현재의 호출 관계와 단위 설명으로 바로잡는다. [손익 primitive](../../shared/risk/primitives/pnl.py) · [기존 호출자](../../shared/strategy/exit/setup_target_exit.py) · [백분율 함수](../../shared/utils/calc.py)

## 3. 실행 순서와 PR 게이트

### P0 — 재현 기준과 분류 고정

1. 지원 진입점은 `sts tos`, dashboard `/api/tos/*`, `tos_runtime.compose.cli`, CP3 subprocess, broker probe registry, host cron/systemd, `/tos` 및 proxy다. 패키지 초기화·동적 등록·YAML·외부 소비자까지 대조한다.
2. CLI의 호스트 editable checkout과 대시보드 wheel 설치를 구별한다. 루트 wheel은 `sts`를 등록하고 `cli`·`shared`·`services`를 싣는다. 대시보드 이미지는 `config`를 따로 복사하지만 `sts tos status`가 실행 시 불러오는 `tools.tos_cp3`는 복사하지 않는다. 호스트는 fixture의 실제 JSON·종료코드로, 이미지는 지원 진입점인 HTTP로 확인한다. [호스트 설치](../../README.md) · [이미지](../../Dockerfile.dashboard) · [CLI 시험](../../tests/tools/test_cp3_status_board.py)
3. `status/day/perf/inspect`·golden 비교에는 도구 리비전, 입력 tenant·세션·기간, 상태 복사본과 bars 식별자, 기준 시각을 고정한다. UI는 production build를 기록한다.
4. 실패별 test ID·최초 예외·OS/Python/SQLite/Node·worker 수·lock·소요시간을 남긴다. 제품 결함·플랫폼 의존·시험 격리·오탐 중 증거가 부족하면 미분류로 둔다.

완료 조건은 대상별 소비자, 잃을 수 있는 행동 증거, 같은 입력으로 재현하는 명령을 기존 PR 본문에서 확인할 수 있는 것이다.

### P1 — 운영 소비자가 없는 잎과 의존성 정리

| 대상 | 현재 증거 | 퇴역 전 조건 |
| --- | --- | --- |
| `shared/config/runtime_defaults.py` | 저장소 안 운영 import 0. dotenv 격리 시험의 subprocess가 포트 helper를 호출한다. kill switch YAML 주석에는 같은 모듈의 경로 변환 helper가 남았다. | 외부 호출을 확인하고 오래된 주석을 수정한다. 다른 checkout의 `.env`가 섞이면 실패하는 기존 시험을 대체 fixture로 유지한다. [격리 시험](../../tests/unit/config/test_dotenv_hermeticity.py) |
| `shared/models/stream_models.py` | 저장소 내 실제 참조·패키지 재노출 0. 루트 wheel에는 포함된다. | 외부 사용 확인 후 파일 단위로 퇴역한다. |
| `shared/utils/parsing.py` | 직접 import는 자체 테스트뿐이고 `coercion.py`에 설명 참조가 있다. | 활성 입력 변환의 유일한 정답지인지 확인하고 구현·자체 시험·설명 참조를 함께 정리한다. |
| PyPI `asyncio` | Python은 stdlib를 사용한다. 최초 감사에서 선언과 lock이 어긋났다. 병합 준비 중 직접 요구와 패키지를 lock에서도 제거했고 `uv --offline lock --check`가 통과했다. | 지원 설치·CLI 동작을 확인한다. [선언](../../pyproject.toml) · [lock](../../uv.lock) |

각 PR은 활성 결정·TOS digest에 닿지 않는 잎 하나를 다룬다. 설치·CLI 출력 비교, 관련 dashboard 시험, Ruff·import gate를 실행한다. `shared/streaming`과 나머지 utils는 소비자 확인 뒤 개별 판단하고, Docker CMD가 사용하는 `uvicorn`은 유지한다.

### P2 — 시험 전용 코드 분리와 검증 비용 개선

1. `tos.staterestore._l3_worker`는 새 프로세스에서 crash/restart를 만드는 시험 도구다. test support로 옮길 때 `python -m` 호출, closure/canonical 시험, 기존 경로 단언을 함께 조정한다. 강제 종료 뒤 재시작한 상태가 일치하고 production wheel에서 worker가 빠졌는지 확인한다. [L3 재시작 시험](../../tests/tos_l3/test_state_ev_004_crash_restart.py)
2. `tos.backtest`·`tos_runtime.backtest`는 현재 CP3 replay에서 호출하지 않지만 paper↔backtest digest 동등성, `NEXT_BAR` 지연 체결, 다종목·calibration을 시험한다. 동등한 시나리오를 실행할 test support/dev-only 경로를 확보한 범위부터 이동한다. [동등성 시험](../../tos/runtime/tests/engine/test_parity_and_resubmit.py) · [지연 체결](../../tos/tests/backtest/test_backtest_ordering.py)
3. `StreamingIndicatorEngine`의 생성자 사용, 패키지 초기화로만 로드되는 backend, 활성 `shared.indicators.fields` 생산자와 Setup D 증인을 각각 대조한다. §2.1의 기동 비용을 재고 독립 정답지에 필요한 부분은 보존한다.
4. 문구·상수·자기 소스 AST 시험은 사고나 계약을 확인한 뒤 정리한다. 중복 주문·no-fallback·수량·복구·golden을 검증하는 시험과 의도된 import 경계 검사는 유지한다.
5. SQLite fork 실패는 동일 입력의 기존 방식과 깨끗한 subprocess/spawn을 비교한다. 같은 DB에서 실제 경쟁·충돌·복구가 다시 검출돼야 수정 완료다. KIS fake server는 반복 실행 시 요청 수·스레드·포트 정리를 확인한다.

P2의 완료 조건은 이동 전 위험 시나리오 통과, 해당 wheel에서 시험 전용 파일 제외, 활성 경로의 검증 공백과 새 skip/xfail 0이다. 전체 반복 검사는 §4의 공동 완료 조건에서 실행한다.

### P3 — 백업·복원과 보안 실패 해결

P0에서 재현한 뒤 **백업과 보안 패치를 독립 PR로 바로 진행**한다. 삭제·worker 이동의 완료를 기다릴 필요가 없다. 기존 등급 A 독립 리뷰와 운영 승격 규칙을 따른다.

1. 백업 변조 fixture는 생성 디렉터리를 열거해 tar를 다시 만들지만 실제 archiver는 manifest의 멤버를 사용한다. 두 경로를 구별해 digest까지 도달하는 내용 교체와 예상 밖 멤버 거부를 각각 시험한다. 원본 SHM 변경은 별도로 추적한다. [아카이브 시험](../../tos/runtime/tests/operations/test_backup_archive.py) · [원본 보존 시험](../../tos/runtime/tests/operations/test_cold_backup.py)
2. 원본 내용·mtime 불변과 커밋 데이터 복원을 함께 입증한다. manifest의 필수 evidence·inbox·RCL과 선택 composite_state·marketfeed·venue_ledger를 대상으로, 있는 저장소는 복원 후 재개방하고 없는 선택 저장소는 기존 세트와 호환되는지 확인한다. [백업 파일 계약](../../tos/runtime/src/tos_runtime/operations/backup_set.py)
3. Linux·macOS의 격리된 복사본에서 손상·부분·교체·재시작 및 기존 복구 drill을 확인한다. 실제 운영 데이터를 대조해야 할 때는 읽기 전용 복사본을 쓴다.
4. lock의 Next `16.1.6`과 Axios `1.16.1`은 공식 advisory 범위에 있다. 적용 조건과 패치 시점의 관련 advisory 전체를 확인해 lock과 패키지를 갱신한다. `npm audit --omit=dev`의 critical/high 0과 나머지 항목별 근거·기한을 확인한다. [Next 공지](https://github.com/vercel/next.js/security/advisories/GHSA-673q-mjm6-r5xr) · [Axios 공지](https://github.com/axios/axios/security/advisories/GHSA-96x6-9jq2-jqcp)
5. CI는 `npm ci`, Docker는 `npm install --legacy-peer-deps` 뒤 builder의 `node_modules` 전체를 실행 이미지에 복사한다. 운영 패치와 함께 이미지에 실제 포함된 의존성도 검사한다. 개발용 critical은 별도 수정하고, 설치를 lock 기준으로 통일하거나 실행 파일만 복사하는 변경은 별도 비교한다. 이미지 크기·기동 시간과 `/tos`·proxy 동작을 전후 확인한다. [UI CI](../../.github/workflows/ui.yml) · [Dockerfile](../../Dockerfile.strategy_builder_ui)

### P4 — 기존 화면에서 replay/perf 근거 조회

첫 사용자 작업은 **기존 `/tos`에서 tenant·기간을 골라 관측 성과와 replay의 결정 근거를 확인하는 것**이다. 현재 tenant 카드·세션 선택·다일 일지를 재사용한다. [현재 화면](../../strategy-builder-ui/src/app/tos/page.tsx)

1. `replay --json`과 `perf --json`은 stdout을 반환하고 `export-days`는 `days/window.json` 한 개를 교체한다. `GET /api/tos/days`도 그 파일을 읽는다. 먼저 호스트 측 생성자와 버전 있는 읽기 전용 결과 문서, 선택 가능한 결과 목록과 보관 기간을 정한다. 현재 실행 중인 cron·래퍼는 그대로 둔다. [replay](../../tools/tos_cp3/replay.py) · [perf](../../tools/tos_cp3/perf.py) · [days export](../../tools/tos_cp3/day_report.py)
2. 문서에는 tenant·세대·기간·기준 시각·도구 리비전·bars 출처와 입력 식별자·손익 기준을 담는다. MOCK 관측 체결, SYNTHETIC 결과, replay 가상 손익을 표시할 때 각 출처를 보존한다. §2.1의 일지 집계를 기존 export 계약에 반영해 CLI와 화면이 같은 결과를 표시하게 한다.
3. 조회는 기존 BFF와 Next proxy의 명시적 허용 목록을 통한다. 결과 없음·stale·오류·UNKNOWN의 사유를 전달한다. UI는 replay 실행·tenant 제어·주문 권한을 갖지 않는다. [days API](../../services/dashboard/routes/tos_days.py) · [proxy 허용 목록](../../strategy-builder-ui/src/app/api/proxyRouting.ts)
4. `perf/day_report`, DTO, UI는 활성 R2와 겹친다. 로컬에 기록된 R2 통합 커밋 `a321ae6d`에도 Python·TS 양쪽의 일지 집계가 남아 있다. 착수 시 보드의 최신 소유·스키마를 확인하고 pin 확정 뒤 `r2/integration`에서 검증한다. `main` 승격은 Gate 1을 따른다. [R2 보드](2026-12-01-tos-r2-parallel-board.md) · [운영 게이트](2026-12-01-tos-risk-first-gates.md)

기능 PR은 선택한 tenant·기간의 값과 사유가 CLI→export→DTO→실제 브라우저에서 같은지 확인한다. 정상 결과와 위 네 예외 상태, 360px/1280px·키보드·44px 조작 영역을 검증한다.

## 4. PR 단위와 검증

P0 이후 P3 백업·보안 수정을 우선 착수한다. P1 잎별 삭제, P2 worker·backtest·시험 격리는 서로 건드리는 경로와 기존 W0~W6·S1/S4 소유 범위를 확인해 나눈다. §2.1의 SQLite 읽기 개선은 해당 보고서 소유자와 합의해 독립적으로 측정한다. P4는 P1~P3의 적용 게이트와 R2 계약이 충족된 뒤 기존 화면에 작업 하나씩 더한다.

§2.2의 CLI 정리는 P0에서 지원 설치 경로를 확인한 뒤 작은 PR로 진행한다. 지표 입력 재사용은 P2에서 남기기로 한 시험에 적용한다. 두 작업 모두 P3 백업·보안 수정과 독립적이다.

변경 PR은 영향받는 시험과 기존 검사를 돌린다. 전체 검사는 조정자가 무거운 작업을 한 번에 하나씩 실행한다. **지원 환경 전체 검사 3회 연속 성공은 P2 시험 격리와 P3 수정이 모두 반영된 시점의 공동 완료 조건**이다. 실패 제외·timeout을 전체 성공에 포함하지 않는다.

```bash
pytest tests/ -q
PYTHONPATH=tos/src python -m pytest tos/tests -q
PYTHONPATH=tos/runtime/src:tos/src python -m pytest tos/runtime/tests -q
PYTHONPATH=tos/runtime/src:tos/src python -m pytest tos/runtime/cp3/tests -q
ruff check .
python tools/tos_firewall_check.py
python tools/tos_redigest.py --check
python tools/tos_size_budget.py --check
lint-imports
python -m tools.tos_cp3.replay --golden check
```

- 위 pytest 명령은 로컬 재현용이다. CI는 루트 병렬 shard와 serial, 커널·런타임 `-n auto`, 별도 CP3 직렬 경로를 포함한다. CI·로컬 시간과 실패는 같은 옵션끼리 비교한다. [루트 CI](../../.github/workflows/test.yml) · [TOS CI](../../.github/workflows/tos-firewall.yml)
- Dashboard 변경은 관련 pytest, UI 변경은 `npm test`·`npm run lint`·`npm run build`를 실행한다. P3는 audit와 이미지 확인 결과를, P4는 실제 브라우저에서 완료한 작업을 PR에 남긴다.
- 기존 전체 Black/mypy 실패는 해당 변경 범위와 구분한다. 필요한 digest는 기존 `tos_redigest`로 재도출하고 pin 배포는 분리한다.

## 5. 위험·롤백·측정

| 위험 | 대응 |
| --- | --- |
| 동적 소비자를 놓쳐 필요한 코드를 삭제 | P0의 subprocess·registry·cron·외부 API 확인과 깨끗한 설치 smoke |
| 독립 오라클을 지워 회귀 검출력 하락 | test support 유지 또는 동등한 행동 증거 먼저 확보 |
| 시험 이동이 production digest를 깸 | 이동과 digest 재도출을 한 명시적 PR로 묶고 운영 pin과 분리 |
| 백업 수정이 커밋 데이터를 누락 | 원본 불변성·복원 재생·손상 시험을 Linux/macOS에서 확인 |
| 보안 업그레이드가 UI/API를 깸 | 직접 의존성만 작게 갱신하고 lockfile·현행 UI 시험·build·브라우저 확인 |
| 정리 뒤 다시 검증 코드가 팽창 | 새 영구 검사기 금지, 실제 사고와 행동 계약이 있는 시험만 추가 |
| UI가 두 번째 업무 로직이 됨 | versioned export 문서만 소비하고 화면은 표현·탐색만 담당 |

롤백은 PR별 `git revert`다. 잎과 증거 원본은 삭제하지 않으며 공유 운영 스택을 내리지 않는다.
각 단계에서 production 소스, test support, 테스트 수, 실행 시간, skip/xfail 수를 기록하되 감소량 자체를
승격 조건으로 삼지 않는다.

## 6. 승인할 기본 결정

1. 지원 공개 진입점은 P0의 CLI·HTTP·runtime 계약이며, 문서화되지 않은 `shared` 내부 import는 공개 API로
   간주하지 않는다. 저장소 밖 소비자가 발견되면 해당 모듈만 deprecation 절차를 둔다.
2. 백테스트·구형 지표의 퇴역 범위는 동등성·지연 체결·증인·calibration 증거를 보존할 수 있는 범위로 정한다.
3. 첫 사용자 기능은 R2와 계약을 맞춘 읽기 전용 replay/perf 조회다. 기존 `/tos`에서 이 작업을 마친 뒤 운영자가 다음 작업을 고른다.
4. 기존 W0~W6·S1/S4와 같은 파일을 중복 착수하지 않는다. 승인 후 관련 정리 PR은 이 문서의 P1~P3
   게이트를 사용하고, 기존 문서는 동적 참조 조사와 보존 근거를 보완한다.

## 7. 재검증 기록 — 2026-12-03

기준선은 `0bca2e1a`의 Git 객체에서 집계했다. 표적 시험·wheel·lock 검사는 지정 워크트리와 기존 Python 환경에서 수행했다. 아래 로그는 로컬 명령의 stdout/stderr이며 별도 로그 파일은 보관하지 않았다.

| 명령 또는 시험 | 수치·관측 | 로그 위치 |
| --- | --- | --- |
| `git ls-tree -r --name-only 0bca2e1a`와 `git grep -n -e '^' 0bca2e1a -- '*.py'` | 2,084경로, 1,493 Python 파일. grep 출력의 경로에 디렉터리명 `tests`가 있으면 테스트로 합산. 프런트엔드는 같은 방식으로 src 아래 TS·TSX 중 `.test.ts[x]` 또는 `src/test/`를 분리 | 로컬 stdout |
| `git ls-files '*.py'` 워크트리 대상 Python AST 비교 | 함수 첫 docstring을 뺀 본문이 8줄 이상·AST 노드 30개 이상이고 이름을 보존한 본문 AST가 서로 다른 파일에서 같은 경우를 집계. `tests/` 밖 633파일에서 6그룹, 안 860파일에서 27그룹. 짧거나 부분적으로 겹친 구현, 언어 간 중복은 이 집계에서 빠진다. | 로컬 stdout |
| §2.2의 지표 시험 파일 3개 · 파싱/변환 시험 파일 2개와 CLI status·day·속도 제한 호환 시험 1건씩 | 각각 46통과·65통과. 현재 동작의 기준선이다. 별도 가짜 저장소 비교에서 두 recorder의 append 인자·실패 전파도 일치했다. | pytest·로컬 stdout |
| 기본 dry-run 시험과 `tests/unit/dashboard/test_websocket_auth.py` | 6통과·2 skip. 두 skip은 기존 시험 본문 첫 줄에 명시돼 있다. 실제 CLI 도움말 3종도 로컬 Click runner에서 확인했다. | pytest·로컬 stdout |
| `test_cp3_session_inputs`의 3봉 fixture로 `build_consumed_ids_document` 실행. 2026-10-19 마감 15:45 KST, 발행 15:46:02 KST 고정 | 같은 봉 `15:44+0900`은 `published_after_session_close`, `06:44+0000`은 `published_not_consumed`. 기존 거래일·마감·봉 종료 시험 3건은 통과 | 로컬·pytest stdout |
| `pytest tests/unit/strategy/test_setup_target_exit.py tests/unit/risk/primitives/test_stops.py` | 208통과. 기존 exit·stop 동작 기준선 | pytest stdout |
| macOS 26.7.1 arm64 · Python 3.12.2 · SQLite 3.51.0에서 아래 백업 시험 3건 | 2실패·1통과. 변조 tar에 manifest 밖 evidence·inbox·RCL WAL/SHM 6개가 들어가 digest 전에 거부됐다. 별도 원본 불변성 시험은 SHM 내용·mtime 변경으로 실패했다. venue ledger 포함 세트는 백업·복원·재개방에 성공했다. | pytest stdout |
| `pytest tests/tools/test_cp3_status_board.py::test_sts_tos_status_exit_code_and_json tests/unit/config/test_dotenv_hermeticity.py` (전용 임시 `--basetemp`) | 36통과. CLI 실제 JSON·종료코드 및 checkout 환경 격리를 확인 | pytest stdout |
| `pytest tests/tools/test_cp3_replay_golden.py --collect-only -q`에 루트 shard의 ignore·`-m "not serial"` 적용 전후 비교 | 두 목록 모두 38건, test ID 차이 0. 이 비교에서는 replay를 실행하지 않았다. | pytest stdout |
| `status_board.read_leaf` 호출 중 `session_inputs._connect_ro` 횟수 집계 | `test_cp3_export_symbols._materialize`가 푼 long-A05611 잎에서 오류 없이 5회. 파일별 횟수는 §2.1 | 로컬 stdout |
| 새 Python 프로세스에서 `-c 'pass'`와 `-c 'from shared.indicators.fields import FieldEvaluator'`를 각각 5회 실행 | `perf_counter`로 부모에서 종료까지 측정한 로컬 중앙값 19ms·316ms. 운영 세션 지연이나 개선 가능량은 미측정 | 로컬 stdout |
| `uv build --offline --wheel` 후 wheel 멤버 확인 · `uv --offline lock --check` | 루트 wheel 빌드 성공, 최상위 패키지는 cli·shared·services. 최초 lock 검사 종료코드 1, asyncio 항목 동기화 후 0(uv가 선택한 CPython 3.13.11) | 로컬 stdout/stderr |

```bash
PYTHONPATH=tos/runtime/src:tos/src python -m pytest -q -p no:cacheprovider --tb=short \
  tos/runtime/tests/operations/test_backup_archive.py::test_an_archive_whose_content_was_swapped_is_refused_by_the_digest_check \
  tos/runtime/tests/operations/test_cold_backup.py::test_the_live_set_is_byte_and_mtime_identical_afterwards \
  tos/runtime/tests/operations/test_backup_set.py::test_a_set_containing_a_venue_ledger_backs_up_restores_and_reopens
```

## 8. 수행 기록 — 2026-12-03

기준 `d91ea90b` → `636175b7`. 작업 PR 22건이 `main` 에 들어갔다. 전부 작성자와 다른 Claude 측 리뷰 1회(#1287 은 2회)를
거쳤고 리뷰한 커밋에 고정해 머지했다. 순 변화는 67파일 +2,332 −3,708줄(lock · 이 기록 포함), Python 만 +708 −1,426줄이다.

| 항목 | PR | 결과 |
| --- | --- | --- |
| P0 재현 | — | §7 의 백업 시험 3건은 이 Linux 호스트(Python 3.12.12 · SQLite 3.45.1)에서 통과. §2 의 실패(루트 247 · 커널 fork 2 · 백업 2)는 macOS 관측이고 Linux CI 는 22건 모두 green |
| P1 잎 퇴역 | #1274 · #1276 · #1278 · #1280 | `runtime_defaults` · `stream_models` · `parsing` · `kill_switch.yaml` · `sql/views` 삭제. dotenv 격리 시험은 `tls.build_redis_tls_params` 로 옮겨 #698 재도입 시 실패함을 확인 |
| P2.1 L3 worker | #1285 | `tos/tests/_l3_worker.py` 로 이동. 커널 wheel 193 → 192 멤버, 재시작 시험 18건 그대로 |
| P2.3 지표 초기화 | #1284 | 소비자 0인 최상위 재노출 19개 삭제. 생산자 import 980 → 829ms, 적재 모듈 30 → 9개, `talib` 미적재 |
| P2.4 문구 시험 | #1293 | 인용 문구·개수·줄 번호 고정 9건 퇴역, 값 고정 3건 추가(전송 검증 분류 · 상태 집합 · SHALL-NOT 플래그) |
| P3 백업 | #1282 · #1283 | 변조 fixture 를 manifest 멤버로 재구성. 콜드 백업이 원본을 `mode=ro` 로 연다 — 읽기-쓰기 열기는 남은 `-wal` 을 원본에 체크포인트하고 사이드카를 지웠다 |
| P3 보안 | #1279 · #1289 | Next 16.4.6 · Axios ^1.21.0 · vitest 5. `npm audit` 운영 9 → 0, 전체 26 → 0 |
| UI 이미지 | #1291 · #1292 · #1288 | Dockerfile 을 `npm ci` 3단계로(실행 이미지에서 개발 의존성 제외), CI 가 이미지를 빌드해 `/tos` 를 확인, Node 22, proxy 가 `..` · 인코딩된 `/` 세그먼트를 거부 |
| §2.1 CI | #1275 · #1286 | golden replay 중복 실행 제거, shard a/b 399/142초 → 347/339초 |
| §2.1 모니터링 | #1287 | 받는 곳 없는 경보 설정 퇴역(규칙 0개 적재 · Alertmanager 없음 · 규칙 8개 모두 삭제된 메트릭) |
| §2.2 정리 | #1277 · #1281 | `sts tos` 초기화 한 곳으로 · 도움말 정정, 지표 시험 입력 공유, 항상 skip 되던 WebSocket 시험 2건 실행 |

**수행 중 드러난 사실.**

- `main` 의 UI 이미지는 #1291 전까지 빌드되지 않았다(`npm install --legacy-peer-deps` 가 peer 의존성
  `@testing-library/dom` 을 빠뜨려 `next build` 타입 검사 실패). 이 이미지를 빌드하는 CI 가 없어 드러나지 않았다.
- proxy 허용 목록은 `next start` 에서 `/api/tos/sessions/..%2F..%2Fx/bars` 를 통과시켰다. 배포 스택은 Caddy 가
  `/api/tos*` 를 대시보드로 직행시켜 해당 경로에 Next 가 없다.
- `tos_named_tbd_guard` 는 «돌지 않는 검사기» 가 아니었다. 자기 시험이 실제 트리로 검사를 호출하고 그 시험이
  필수 체크 아래에서 돈다. 삭제·CI 연결 모두 하지 않았다(#1294 닫음).
- 문구·개수 고정 시험 후보는 약 1,630줄로 시험 코드의 1% 다. 시험 비중 61% 의 원인이 아니다.

**하지 않은 것과 이유.**

| 항목 | 상태 |
| --- | --- |
| P2.2 백테스트 | **운영자 결정 12-03: wheel 에서만 제외(#1297).** 디렉터리 이동은 구현했으나 새 최상위 이름이 방화벽 `TOS-FW-A` 에 350건 걸려 버렸다(`d2e8b5c9`, 브랜치 삭제). 커널 wheel 192 → 180 · 런타임 240 → 237 멤버, 소스 · digest · 시험 불변. wheel 로 설치한 런타임은 digest 불일치로 부팅을 거부한다 |
| P2.5 SQLite fork 격리 | macOS 에서만 나는 실패라 이 호스트에서 수정을 검증할 수 없다 |
| §2.1 보고서 SQLite 읽기 · 일지 합계 · §2.2 분봉 ID 시각 · P4 화면 | R2 보드의 M4 · M5 소유 파일과 겹친다. Gate 1 뒤 `r2/integration` 에서 |
| Prometheus 를 `metrics` 프로파일로 | #1290 draft. 한 바퀴 계획 §8 결정 4 가 «구간 1 중에는 건드리지 않는다» — 12-09 뒤 |
| runner 템플릿 문구 고정 30건 | 세션 래퍼 영역. 구간 뒤 |
| 승인값 등록부 | **운영자 결정 12-03: 활용처 없어 폐기(#1296).** 표 · 완전성 검사 등 장치는 지웠다. 모든 트리에서 값을 함께 바꾸면 등록부만 잡던 안전 관련 값 11개(`engine.yaml` 2 · 시간 5 · 종결 2 · 전송 창 1 · capsule 종착 필드 1)는 이름 있는 값 단언으로 남겼다. 같은 파일의 bootproof fixture 등록부도 같은 결정으로 폐기했다(#1299): 33개 값 중 18개는 다른 시험이 잡고, 무방비였던 안전 관련 9개(전략의 비교 연산 · 기본 결정 포함)만 값 단언으로 남겼다. 자리표시자 슬롯은 로더 거부 시험과 렌더 앵커 검사가 지킨다. 파일은 기준선 1,027 → 730줄 |
| `schema_version()` · `_read_*_facts` 의 읽기-쓰기 열기 | 실패하는 구체 입력이 없다. 다음 런타임 작업 때 |
| 전체 검사 3회 연속(§4) | 로컬 전체 실행은 다른 프로젝트 빌드가 호스트를 쓰고 있어 돌리지 못했다. CI 는 PR 22건에서 전부 통과 |

12-03 16:40 에 메인 체크아웃을 갱신하고 UI 서비스만 재배포했다(Next 16.4.6 · Node 22.23.5, 이미지 840 → 661MB, `/tos` 200).
다른 컨테이너는 건드리지 않았다. 세션과 야간 콜드 백업은 고정 리비전에서 돌므로 #1283 · #1285 의 digest pin 변경은 구간 경계 승격 전까지
적용되지 않는다.
