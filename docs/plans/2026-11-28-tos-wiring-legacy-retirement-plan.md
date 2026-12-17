# TOS 배선 정합성·레거시 퇴역 개선 계획

상태: **리뷰 — 검증 반영(§10).** 배선 정합성·레거시 퇴역: 죽은 안전 설정 · 모니터링 · 테스트 오탐 · 생산자 import · 미사용 코드/패키지 · W0~W6. 언제 하는지는 한 바퀴 계획 §5 가 정한다.

- 작성: 2026-11-28 · 대상: 개발 매니저, TOS 커널/런타임·생산자·운영 담당자
- 상태: **검토안 — 실행 승인 전**. 코드 삭제·설정 변경·실전 주문은 승인하지 않는다.
- 기준: main `065ccbac` · 등급 C(리뷰와 계획 문서). 실제 작업 등급은 단계별로 A/B로 상승한다. · **검증 2026-11-29 — §10 을 먼저 읽는다**
- 관련 문서: `2026-11-28-tos-crash-survival-plan.md`(거래 생존), `2026-11-07-legacy-removal-plan.md`(이전 퇴역 결정)

## 0. 목표와 원칙

**현재 TOS가 참조하지 않거나 참조의 필요성을 설명할 수 없는 레거시는 퇴역한다. 다만 회귀 방지를 위해 필요한 증인·복구 시험·주문 차단 장치는 근거를 남기고 유지한다.**

적용 원칙:

1. ‘파일이 있다’, ‘테스트가 있다’, ‘과거에 쓰였다’는 보존 근거가 아니다.
2. 반대로 import가 없다는 한 가지만으로 삭제하지 않는다. subprocess, YAML 경로, cron, 브로커 probe registry, 공개 API를 함께 확인한다.
3. 활성 전략의 회귀 방지 장치를 제거해 코드 줄을 줄이지 않는다. 테스트만 남고 실제 소비자가 없는 코드는 테스트와 함께 퇴역을 검토한다.
4. 새로운 영구 dead-code 검사기는 만들지 않는다(R5). 한시적 AST 도달성·동적 참조 측정 결과를 각 PR 본문에 남긴다.
5. 실전 선물 주문·증거금은 계속 차단한다. 레거시 주문 경로를 복원하지 않는다.

## 1. 관리자 요약

- 활성 주문 경로에서 LONG/SHORT 방향, SHORT 주문의 `DIRECTION=SHORT`, CLOSE의 반대 side는 이번 대조에서 정상이었다.
- `ruff`, import firewall, release digest 6개, size budget, golden replay 5개는 통과했다.
- 정리된 추적 트리에서 커널·런타임 전체 테스트는 CI와 같은 `-n 4`로 **종료코드 0**이었다.
- 실제로 찾은 문제의 중심은 핵심 주문 방향 오류가 아니라 **작동하지 않는 안전 설정, 모니터링 배선, 테스트 오탐, 미사용 코드·의존성, 생산자 provenance 범위**다.
- 레거시 삭제를 한 PR에 몰지 않는다. ‘설정/인프라 → 무참조 잎 → 라이브 생산자 분리 → 오프라인 증인·backtest’ 순서로 진행한다.

## 2. 확정된 문제와 근거

### F1 [P0] 작동하지 않는 안전 설정이 활성처럼 보인다

| 설정 | 확인된 사실 | 위험 |
| --- | --- | --- |
| `config/kill_switch.yaml` | 일일·주간·월간 손실·연속 손실과 `enabled: true`가 있으나 `services/kill_switch`와 주문 소비자는 삭제됨 (`:4-35`) | TOS에 손실 차단이 있다는 잘못된 판단 |
| `config/futures_margin.yaml` | `enabled: true`지만 게시하던 `services/futures_margin_risk`는 없음 (`:4-20`) | margin 위험 관리가 작동하는 것처럼 보임 |
| `config/streaming.yaml` | 소비 루프와 서비스가 삭제됐다고 파일 자체가 기록 (`:30-34`) | 비활성 Redis 소비 경로의 존재를 오인 |
| `config/night_futures.yaml` | reader가 없다고 명시하지만 `enabled: true`와 오래된 월물 코드가 남음 (`:22-58`) | 활성 수집으로 오인하고 월물을 유지보수할 가능성 |
| `market_structure.yaml` · `scheduled_events.yaml` · `macro_sources.yaml` | 현재 생산 loader/호출자를 찾지 못함. 일부는 삭제된 collector의 설명만 남음 | 운영 문서와 활성 설정 경계가 불명확 |

조치: 구형 서비스를 복원하지 않는다. 저장소 외 소비자가 없음을 확인한 뒤 설정을 퇴역한다. 필요한 손실·margin 방어는 기존 TOS risk 정책의 실제 부족으로 남겨 관리한다.

완료: 비활성 파일의 `enabled`를 안전 기능으로 읽는 문서·화면·운영 절차가 0건이 된다.

### F2 [P0] 기본 Compose의 모니터링이 현재 TOS를 감시하지 못한다

- `monitoring/prometheus/prometheus.yml:10-11`은 `alert_rules.yml`을 읽는다.
- 루트 `docker-compose.yml:258-265`는 Prometheus에 해당 파일을 마운트하지 않는다.
- 같은 설정의 `redis-exporter:9121`은 루트 스택에 없고 별도 `monitoring/docker-compose.yml`에만 있다.
- `monitoring/prometheus/alert_rules.yml:31-75`는 삭제된 거래 서비스·ClickHouse 지표를 대상으로 한다.

리뷰 당시 이 체크아웃의 Compose 서비스는 실행 중이지 않아 기동 실패를 관측하지 않았다. 이것은 운영 로그가 아니라 **구성상 결함**이다.

조치: 단순히 rules 파일만 마운트해 봉인하지 않는다. 현재 TOS 지표와 경보 소유자가 없다면 Prometheus를 기본 스택에서 분리한다. 유지할 경우 실제 지표, rules 마운트, 수집 대상, 알림 전달을 하나의 격리된 smoke로 검증한다. 공유 운영 스택을 `down`하지 않는다.

완료: 기본 스택 선택이 ‘모니터링 없음’ 또는 ‘현재 TOS 감시 가능’ 중 하나로 명확하고, 삭제된 서비스의 metric/rules가 남지 않는다.

### F3 [P1] 회귀 테스트가 ignore된 외부 파일·캐시를 설정 차이로 오인한다

- `tos/runtime/tests/compose/test_tenant_tree_stock.py:123-125`의 `_files()`는 `rglob("*")`의 모든 파일을 센다.
- 005930 아래의 기존 `.omc/state` 파일 때문에 stock/sibling 테스트가 실패했다. 파일 시각은 2026-11-11이며 이번 리뷰에서 만들거나 수정하지 않았다.
- 추적된 `HEAD`만 복사한 임시 트리에서 관련 stock/sibling 테스트 139개는 모두 통과했다.
- 이후 같은 추적 트리의 전체 커널·런타임 `-n 4` 테스트도 종료코드 0이었다.
- 루트 `tests/unit/storage/test_clickhouse_policy.py:58-60`도 `shared/db`의 소스 부재가 아니라 디렉터리 존재를 검사한다. 현재 디렉터리에는 2026년 5~6월의 ignore된 `__pycache__`만 있고 추적 소스는 0건이다. 정리 트리에서는 같은 파일의 테스트 2개가 통과했다.

조치: 운영 파일이나 오래된 캐시를 지워서 통과시키지 않는다. `_files()`가 dot-tool 디렉터리를 제외하도록 기존 테스트를 수정하고, `.omc` 같은 외부 상태가 있는 구체 입력을 회귀 테스트로 추가한다. `test_shared_db_package_removed`는 디렉터리 존재 대신 `__pycache__`를 제외한 실제 소스·tombstone 부재를 검사한다. 알 수 없는 일반 `.yaml`이나 실제 소스까지 무시해 테스트를 무력화하지 않는다. hermetic 규칙을 깨는 git subprocess는 도입하지 않는다.

완료: 외부 상태와 오래된 캐시가 있어도 같은 결과이고, 예상하지 않은 실제 tenant YAML·소스 추가는 계속 실패한다.

### F4 [P1] 라이브 생산자가 선언형 계산 밖의 레거시를 import한다

- `tools/tos_cp3/live_producer/line.py:9-11`은 `produce_fields.py`를 읽는다.
- `produce_fields.py:25-49`는 레거시 `SetupDConfig`·`SetupTargetExitConfig`를 모듈 수준에서 읽는다.
- `shared/indicators/__init__.py:15-41`는 구형 momentum·orderbook·resolver·volume을 re-export한다.
- 실제 `import tools.tos_cp3.live_producer.line` 실험에서 레거시 Setup D 모듈과 구형 engine의 TA-Lib/reference/daily/streaming backend가 같은 프로세스에 적재됐다.
- 반면 `shared/indicators/fields/stateful.py:85-93`는 선언형 RSI/%R이 구형 engine과 의미·계산 방식이 다르다고 명시한다.

중요한 제한: `SetupDConfig` 등은 현재 `load_strategy_inputs`가 실제로 사용한다. 따라서 단순 삭제는 잘못이다. 구형 engine은 오프라인 `MarketContextReplay`·Setup D 증인도 참조한다.

조치: 라이브에 필요한 설정 해석과 오프라인 레거시 결정기를 분리한다. 상위 `__init__`의 re-export를 줄이는 작업은 외부 공개 API 결정 뒤에 한다. 기존 선언형 필드의 바·결정·digest는 바꾸지 않는다.

완료: 동일 세션 입력에서 필드·결정이 바이트 동일하고, 라이브 import 후 `sys.modules`에 불필요한 레거시 결정기·backend가 없음을 측정한다.

### F5 [P1] release digest는 전체 결정 생산 경로를 덮지 않는다

- `operations/dependency_admission.py:28-48`의 기본 source digest는 `tos`·`tos_runtime`만 읽는다.
- 실제 필드 계산은 `tools/tos_cp3`와 `shared/indicators`가 담당한다.
- `tools/tos_cp3/__init__.py:5`의 `TOS_CP3_VERSION`은 `0.1.0` 고정이다.
- `finality.yaml::source_revision`의 repo commit, 깨끗한 `origin/main` 워크트리, CI golden이 일부를 보완하지만 release digest의 의미는 그대로다.

조치: 현재 경계를 ‘커널/런타임 digest’라고 정확히 문서화한다. 전체 결정 경로의 사전 승인이 목표라면 생산자·카탈로그 코드 digest를 journal/provenance에 추가하는 설계를 별도 검토한다. CI golden을 대체하지 않는다.

완료: 어떤 코드가 release digest, repo commit, fields YAML digest, CI golden 각각에 묶이는지 표로 설명되고, 생산자 변경을 기록·거부하는 의도된 경로가 있다.

### F6 [P2] 주석·문서·단위 메타데이터가 실제 동작과 다르다

- `cli/commands/tos_status.py:238-242`: 리플레이를 ‘포지션을 모른다’고 설명하지만 포지션을 켠 트리는 시뮬레이션한다.
- `docs/PROJECT_STATUS.md:33-40`과 `:54`: P4 설정 적용과 ‘착수 전’이 공존한다.
- 주식 tenant의 여러 정책 헤더가 `KRX index futures`다.
- 주식 `critical_input_policy.yaml`의 가격 `unit: index_point`, 거래량 `unit: contract`는 잘못된 메타데이터다. 현재 loader에서 수치 변환 오류로 이어진다는 증거는 없으므로 기능 결함으로 확대하지 않는다.

조치: 코드와 무관한 주석 정리와 digest에 들어가는 설정값 수정을 분리한다. unit 수정은 digest·generation 영향을 먼저 측정한다.

## 3. 미사용 코드·의존성 분류

### 3.1 우선 퇴역 후보 — 현재 생산 참조가 없음

저장소 내부 AST·동적 경로에서 21개 `shared/` 모듈, 약 4,401줄이 현재 생산 진입점에 도달하지 않았다.

- `shared/streaming/`
- `shared/models/stream_models.py`
- `shared/exceptions/`
- `shared/utils/`
- `shared/config/runtime_defaults.py`
- `shared/config/tls.py`
- `shared/indicators/streaming/`
- `shared/indicators/{daily,reference,series}.py`

이 목록은 즉시 삭제 명령이 아니다. 각 PR에서 (a) 저장소 외 호스트 소비자, (b) 공개 API, (c) 활성 코드의 독립 참조 정답지 역할을 확인한다. 독립 참조 정답지가 필요한 모듈은 test support로 옮기거나 명시적 이유를 남긴다.

`shared/llm/`는 문서도 실행 경로가 없음을 인정하는 타입 전용 잔류다. `shared/strategy/base.py`의 타입 의존을 어떻게 처리할지 결정한 뒤 퇴역을 검토한다.

### 3.2 조건부 퇴역 — 현재 대체 경로가 이미 선택됨

- `tos.backtest` 12개 모듈
- `tos_runtime.backtest` 3개 모듈
- 관련 테스트·`tos_named_tbd_guard.yaml` 등재·설명

현재 `compose.cli`·CP-3 replay에서 도달하지 않고 P3도 `BacktestDriver` 대신 `evaluate_policy` 기반 경로를 선택했다. `backtest_calibration.yaml`도 출하되지 않았다.

처리 원칙: 생존 계획의 체결 시나리오에 재사용할 부분이 있는지 먼저 평가한다. 재사용하지 않으면 production package에서 퇴역한다. 재사용하면 실제 CLI/리플레이에 연결하고 `position_sim`과 책임이 중복되지 않게 한다. ‘나중에 쓸 수도 있다’는 이유로 현재 상태를 유지하지 않는다.

### 3.3 미사용 패키지 후보

추적된 Python의 import와 CLI 호출을 대조한 결과, 다음 기본 의존성은 코드 import를 찾지 못했다.

- `matplotlib`, `mplfinance`, `statsmodels`, `structlog`, `rich`
- `openai`, `anthropic`, `python-telegram-bot`, `beautifulsoup4`, `feedparser`, `yfinance`

`asyncio`는 표준 라이브러리 대신 설치되는 deprecated backport(`asyncio 4.0.0`)가 현재 venv에도 있으므로 제거 대상이다. 반대로 `uvicorn`은 Python import가 없어도 Docker CMD가 사용하므로 유지한다. Redis·Prometheus 관련 의존성은 해당 코드/인프라의 처분 뒤 결정한다.

삭제 시 `pyproject.toml`과 `uv.lock`을 함께 갱신하고, 공유 venv에 설치·삭제하지 말고 깨끗한 CI/격리 환경에서 확인한다. dependency-set digest도 재도출한다.

### 3.4 근거가 있어 유지할 코드

| 대상 | 유지 근거 |
| --- | --- |
| `tos/staterestore/_l3_worker.py` | 실제 프로세스 crash/restart를 만드는 L3 회귀 시험 worker. 생산 미사용이 의도된 형태 |
| `config/futures_live.yaml` | `tools/broker_probes/common.py:89-100`가 실전 선물 주문 probe를 거부하는 인터록으로 읽음 |
| 활성 `shared/indicators/fields/` | 라이브·리플레이 선언형 필드 계산의 실제 경로 |
| 현재 Setup D 설정 클래스 | `load_strategy_inputs`가 사용. 라이브 분리 전까지 조건부 유지 |
| no-fallback·중복 주문·수량 증명·복구 drill·golden replay | 현재 주문 안전과 회귀 방지의 직접 증거 |

## 4. 단계별 실행 계획

| 단계 | 내용 | 등급 | 예상 공수 | 선행 조건 |
| --- | --- | --- | --- | --- |
| W0 | 진입점·동적 registry·호스트 cron/systemd·외부 소비자 대조와 기준선 저장 | B/C | 1일 | 없음 |
| W1 | `_files()`·디렉터리 존재 검사의 오탐 수정 · inert 설정 퇴역 · 모니터링 처분 | B | 1~2일 | W0 |
| W2 | 무참조 `shared` 잎과 관련 테스트·설정·의존성을 작은 PR로 퇴역 | B | 2~4일 | W1 |
| W3 | 라이브 생산자 설정 해석 분리 · 부채꼴 `__init__` 축소 | A/B | 3~5일 | W1·W2 |
| W4 | 오프라인 Setup D 증인과 indicator engine 유지/퇴역 결정·실행 | A/B | 2~4일 | W3 |
| W5 | `tos.backtest` 재사용 또는 퇴역 · provenance 범위 정리 | A/B | 1~3일 | W3 |
| W6 | 주석·현황·단위 메타데이터 정정 · 전체 검증과 다음 MOCK 관찰 | A/B/C | 1일+세션 | W1~W5 |

순서상 W1의 테스트·안전성 수정이 대량 삭제보다 먼저다. W3~W5는 활성 결정을 바꾸므로 작게 나누고, W2의 무참조 잎 정리와 섞지 않는다. 전체 공수는 약 2주 내외이며 MOCK 관찰 기간은 별도다.

## 5. PR별 검증과 완료 기준

모든 PR 공통:

1. 삭제 전후 import 폐포와 동적 호출 표를 남긴다. 지워진 모듈이 활성 진입점의 폐포에 0개임을 증명한다.
2. `ruff check .` · `tos_firewall_check.py` · `lint-imports` · `tos_redigest.py --check` · `tos_size_budget.py --check`.
3. `python -m tools.tos_cp3.replay --golden check`는 5개 출하 tenant 모두 통과한다.
4. 커널·런타임은 CI와 같은 병렬 hermetic 전체 테스트를 실행한다. 로컬 직렬 시간 초과를 실패 원인으로 혼동하지 않는다.
5. 외부 도구 상태가 있는 작업 트리에서도 W1 이후 stock/sibling 테스트가 일관돼야 한다.
6. `sts tos status` · `perf`를 이전과 같은 입력에서 비교하고, 다음 MOCK 세션의 주문·복구·부팅을 확인한다. 실전 주문은 만들지 않는다.

단계별 추가 기준:

- W1: 외부 `.omc` fixture가 있어도 정상이고, 알 수 없는 tenant YAML 추가는 여전히 실패한다.
- W2: 깨끗한 설치·import smoke·UI/대시보드 회귀가 통과하고, 삭제한 테스트가 유일한 활성 안전 증거였던 항목은 0개다.
- W3: 라이브 필드·결정·digest가 바이트 동일하고, 라이브 프로세스가 오프라인 레거시 결정기를 적재하지 않는다.
- W4: 증인을 남기면 필요한 날짜·범위·명령이 있고, 퇴역하면 현재 선언형 경로만으로 동일 검증이 가능하다.
- W5: 생산자·카탈로그·tenant·커널 변경이 각각 어떤 digest/CI에 걸리는지 설명할 수 있다.
- W6: 현재 현황·CLI 도움말·설정 단위·release pin이 같은 코드 상태를 설명한다.

## 6. 위험과 롤백

| 위험 | 대응 |
| --- | --- |
| 동적 참조를 놓쳐 필요한 도구를 삭제 | W0에서 registry·subprocess·cron·YAML을 함께 조사하고 import smoke 실행 |
| 독립 참조 구현을 지워 회귀 검출력 저하 | test support 이동 또는 명시적 유지. 활성 경로 테스트 수보다 증거 역할을 우선 |
| `__init__` 축소가 외부 소비자를 파괴 | 지원 공개 API인지 결정. 지원 대상이면 deprecation 단계를 둠 |
| 설정 unit/digest 변경이 기존 잎의 재도출을 깬다 | generation 상승·평탄 확인·기존 잎 보관·새 잎 genesis. 원장 수정 금지 |
| 모니터링 제거가 기존 외부 경보를 끊음 | 실제 소유자와 현재 대상을 먼저 확인하고 profile 분리로 되돌릴 수 있게 함 |
| 삭제와 기능 변경이 섞여 원인을 못 찾음 | 무참조 잎 삭제와 W3~W5 기능/배선 변경을 별도 PR로 분리 |

롤백은 PR별 `git revert`를 원칙으로 한다. 삭제 코드는 git 이력에 남긴다. 실행 중인 공유 스택을 내리거나, 브로커 미해결 주문을 재시작으로 해결된 것으로 처리하지 않는다.

## 7. 이번 리뷰의 검증 기록

| 확인 | 결과 | 해석 |
| --- | --- | --- |
| `ruff check .` | 통과 | 미사용 import/기본 lint 문제는 없음. 파일 도달성 증명은 아님 |
| `tos_firewall_check.py` | 통과 | 금지 import 위반 없음 |
| `tos_redigest.py --check` | 6개 pin 일치 | 현재 정의된 digest 배선은 정상 |
| `tos_size_budget.py --check` | 0 violation · 11개 등재 예외 | 크기 예산은 통과하나 예외 분해는 별도 |
| golden replay | 5개 tenant 통과 | 합성 입력의 결정 재현성. 시장 성과 증명 아님 |
| 커널+런타임 전체, 추적 트리, `-n 4` | **둘 다 종료코드 0** | 외부 `.omc` 영향을 제거한 TOS 전체 회귀 통과 |
| stock/sibling 대상 재실행 | 139개 통과 | 최초 실패가 소스가 아닌 외부 파일 오탐임을 확인 |
| 런타임 skip 2건 | 빈 파라미터 lane | 각각의 lane이 비었음을 단언하는 별도 테스트가 있음. 실패 아님 |
| `mypy shared/ ...` | 실패 | 필수 CI 아님. 구형·후보 모듈에 다수 오류. 활성 코드의 타입 정합성을 보장하지 않음 |
| 루트 최초 직렬 실행 | 20분 제한 종료 · 22%까지 실패 없음 | 완료 증거 아님. CI는 병렬 2-pass이므로 최종 병렬 결과로 대체 |
| 루트 최종 병렬+serial | 병렬 1실패 · serial 정상 종료 | 유일한 실패는 `shared/db`의 오래된 ignore 캐시에 대한 존재 검사. 추적 소스 0건이며 정리 트리의 해당 테스트 2개는 통과. 전체 green으로 기록하지 않음 |
| Compose 운영 관측 | 현재 서비스 없음 | Prometheus의 실제 기동 실패를 관측한 것은 아님. 구성 결함만 확정 |

테스트 과정에서 발생한 multiprocessing `fork()` deprecation warning은 실패가 아니며 이번 정리 범위에서 성공으로 봉인하지 않고 기존 위험으로 남긴다.

## 8. 운영자·개발 매니저가 확정할 사항

1. ‘현재 TOS 참조+필요 이유’가 없는 항목을 퇴역한다는 원칙과 W0~W6 순서.
2. 저장소 밖 호스트 소비자와 지원할 공개 Python API의 범위.
3. 오프라인 Setup D 증인·구형 indicator engine을 계속 유지할 검증상 필요가 있는지.
4. `tos.backtest`를 생존 체결 시나리오에 재사용할지, 아니면 퇴역할지.
5. Prometheus·기본 Redis를 현재 TOS가 소유해야 하는지, 아니면 외부/선택적 인프라로 분리할지.
6. release digest를 현재 커널/런타임 경계로 유지할지, 생산자·카탈로그까지 확장할지.

## 9. 최종 권고

이번 정리의 성공은 삭제 줄 수가 아니라 **현재 실행 경로와 안전 장치가 정확히 일치하는 것**이다.

먼저 거짓으로 켜져 보이는 안전 설정과 테스트 오탐을 바로잡고, 무참조 잎을 작은 PR로 퇴역한다. 그다음 라이브 생산자와 오프라인 증인을 분리하고, 마지막에 backtest·provenance를 결정한다. 복구·중복 방지·실전 차단처럼 근거가 있는 회귀 방지 자산은 제거하지 않는다.

## 10. 검증 2026-11-29 (기준 main `e4ecc795`)

핵심 수치(무참조 21개 모듈 4,401줄, F4 의 import 연쇄 47개 모듈)는 **그대로 재현됐다.** 틀린 곳 하나,
그 사이 바뀐 곳 둘, 더 커진 곳 하나가 있다. 실행 순서는 [한 바퀴 계획](2026-11-29-tos-full-loop-trial-plan.md) §5.

| 자리 | 판정 | 실제 |
| --- | --- | --- |
| F2 · §7 «Compose 서비스 없음» | **틀림** | 프로젝트 이름이 `kis_paper` 다. 이 저장소의 compose 로 6개 컨테이너가 돌고 있고 Prometheus 는 2026-11-27 부터 떠 있다. 규칙 파일이 없어도 기동은 된다 — 결함은 «규칙 0개 · 닿는 수집 대상은 자기 자신뿐» 이다 |
| F3 | **더 큼** | 같은 `rglob("*")` 가 2026-11-28 에 들어온 렌더러(`scripts/tos/render_stock_tenant_trees.py`)와 그 테스트에도 있다. 호스트의 `.omc` 가 지금 깨뜨리는 테스트는 **20건**(compose 13 + 렌더 게이트 7)이고, 렌더러의 `--write` 는 `.omc` 를 형제 트리로 복사한다 |
| F6 `PROJECT_STATUS.md` | 해소 | #1202 가 고쳤다 |
| §7 «139개 통과» | 수가 바뀜 | 지금은 150개(추적 트리에서 통과한다는 결론은 유효) |
| F1 `kill_switch.yaml` | 더 나쁨 | 다른 죽은 설정과 달리 머리말이 아직 «로드된다» 고 적혀 있다 |
| F1 목록 | 4개 더 | 독자 0: `config/exit/three_stage.yaml` · `config/kis/auth.yaml`(환경변수 계약 문서 역할 — 따로 정한다) · `config/tos_probes/cp3-pr1-20261012.yaml` · `cp3-pr2b-expired-20261014.yaml`. 호스트 crontab 과 `~/.config/kis-probes/*.sh` 에도 독자가 없다 |
| F4 원인 | 더 좁음 | 증인 파일은 `shared.indicators` 를 읽지 않는다. TA-Lib 연쇄는 `shared/indicators/__init__.py` 의 re-export 와 `momentum.py` 에서만 온다 — 증인을 건드리지 않고 끊을 수 있다 |
| F6 단위 메타데이터 | 확정 | `unit` 은 Critical Input Policy digest 의 원상에 들어간다(`marketfeed/policy.py`). 생산자도 같은 값을 하드코딩한다(`produce_fields.py::_price_field`). 고치면 양쪽 변경 + 잎을 새로 연다 |
| §3.1 방화벽 우려 | 해소 | `tos/` 아래에 `shared` import 는 0건이다. 허용 목록과 `.importlinter` 는 이름 문자열이라 대상이 없어도 깨지지 않는다(실측) |
| §3.2 `tos.backtest` | 빠진 역할 | 생산 참조는 없으나 `BacktestDriver` 가 엔진 동등성 · 지연 체결 회귀 두 묶음의 하네스다(`tos/runtime/tests/engine/_parity_fixtures.py`). §0 원칙 3 이 적용된다. 지우면 release digest 재도출이 필요하다 |
| §3.3 | 보충 | `matplotlib` 은 두 번 선언돼 있다. 설치된 `asyncio 4.0.0` 은 모듈이 없는 껍데기라 표준 라이브러리를 가리지 않는다 |
| 문서 밖 | 새 사실 | 생산 파이썬은 Redis 에 닿지 않는다(유일한 클라이언트가 §3.1 후보인 `shared/streaming`). 루트 `CLAUDE.md` 의 «Runtime streams/state: Redis DB 1» 은 지금 TOS 런타임을 설명하지 않는다 |
| 증인 동결 | 만료 · 미기록 | 동결의 조건(`TOS_PAPER_READY`, 2026-11-18 선언)과 이유(B3 대조, 2026-11-13 퇴역)가 모두 끝났으나 `CLAUDE.md` 와 `tools/strip_prose.py` 는 여전히 막는다 — 운영자 결정 사항 |

위험 대비 줄 수로 본 순서: ① `shared/indicators/{streaming,daily,reference,series}` + `shared/exceptions`
(3,094줄, 닫힌 묶음) → ② `shared/models/stream_models.py`(309줄, 참조 0) → ③ `shared/utils`(511줄) →
④ 죽은 설정 → ⑤ 미사용 패키지. 여기까지는 digest · 증인 · 세션에 닿지 않는다.
