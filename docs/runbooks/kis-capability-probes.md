# 런북 — KIS Broker Capability 측정 프로브 (Phase-0 P0-2 / T2)

> **2026-11-14 은퇴 안내**: 이 런북이 인용하는 끝난 기록 — T2 캠페인 증거
> (`docs/broker-profiles/evidence/2026-07-29-p02-t2-campaign/`) · N-19 명세 대조
> (`docs/plans/2026-09-10-tos-p02-n19-ca-spec-collation.md`) — 는 지웠다. 같은 날 P0-2
> 계획 문서군(실행 계획 · 프로브 정본 draft · 설계 #10 · 인간 게이트 레지스터 ·
> 비거래 프로브 정의 · D5/D6 결정 기록)도 함께 지웠으므로, 아래 「근거」 줄과
> 부록 C 의 `docs/plans/...` 경로는 **git 이력을 가리키는 인용**이다. 내용은 git
> 이력에 있다 (`git log --diff-filter=D -- docs/`). 절차 자체는 그대로 유효하다.

> **문서 성격**: 운영 런북(비규범). 이 문서도, 프로브 실행도 **어떤 게이트도 닫지
> 않는다.** 프로브는 *측정*하고, 승인은 *사람*이 한다. bound 값 기입은
> **Bounds-Approver**, capability status 승격은 P0-2 승인 사슬의 소관이다
> (초안 메모 §8 — 10개 항목 전부 미충족 상태).

- **하네스**: `tools/broker_probes/` (저작 전용 패키지 — 트레이딩 런타임이 임포트하지 않음)
- **엔트리포인트**: `python -m tools.broker_probes.run --list`
- **근거**: 실행 계획 `docs/plans/2026-07-29-tos-phase0-p02-execution-plan.md` §1 T2 ·
  프로브 정본 `docs/plans/2026-07-29-tos-broker-capability-profile-kis-draft.md` §5
- **대상 INSTANCE**: `docs/broker-profiles/KIS-BROKER-CAPABILITY-PROFILE-draft.yaml`
- **대상 bound**: `VERIFICATION-PROFILE-002.yaml` — 2026-11-13 에 `tos-spec/` 과 함께
  은퇴했다(`docs/plans/2026-11-13-tos-code-halving-plan.md` §S3). 측정값의 현재 귀착지는
  위 INSTANCE 뿐이다.

---

## 1. 목적과 범위

P0-2는 "broker-specific bounds는 **MEASURED, not guessed**"를 요구한다. 이 런북은
그 측정을 **재현 가능하고 안전하게** 수행하는 절차다.

**하는 것**: 모의투자(MOCK_VTS) 계좌에서 16건의 프로브를 실행해 JSON 증거
아티팩트를 만든다. 실전(REAL_PROD)은 **조회 전용 4건**(N-16·N-18·P-BAL·P-R5-PRE)과,
**실자금 주문 1건(`P-R5`, §5.7)**이다.

> ⚠ **`P-R5`는 이 런북의 예외다.** 이 문서의 이전 판은 "실전은 조회 전용뿐"이라고
> 무조건적으로 서술했고, wave-3b D-2가 `futures_fill_check_timeout_seconds`의
> 실환경 교정을 요구하기 전까지 그것은 사실이었다. 그 교정은 실환경 측정 없이
> 불가능하고, 그 측정은 실주문 없이 불가능하다. 예외는 **한 건이며 §5.7에 격리**돼
> 있고, 그 절차를 읽지 않고 실행하는 것이 이 런북 전체에서 가장 위험한 행위다.

**하지 않는 것**:

- INSTANCE YAML·VERIFICATION-PROFILE 자동 기입 (프로브는 파일을 쓰지 않는다)
- 값의 발명 — 관측되지 않은 것은 `null`로 남기고 UNKNOWN을 유지한다
- **`P-R5`를 제외한** 실전 주문 계열 접촉 (그 외에는 구조적으로 불가능 — §2.3)
- MOCK 관측의 REAL 외삽 (ADR-002-004 §13.14 / BC-INV-009 — 샌드박스 증거는
  그 자체로 live capability를 성립시키지 않는다)

---

## 2. 전제

### 2.1 실행 호스트

프로젝트 규약 [[verify-on-paper-server-not-local-cron]]에 따라 **모의투자 서버(배포
호스트)** 에서 실행한다. 로컬 개발기에서의 실행은 네트워크·시각·계정 상태가 달라
측정값의 근거가 되지 못한다.

선행 조건:

- `config/futures_live.yaml::enabled: false` — 주문 계열 프로브는 이 값이 true면
  `SafetyViolation`으로 **거부**된다 (`common.py::assert_no_live_futures_config`)
- 페이퍼 워커 정지 — P-13(쿼터 소모)·P-14(WS 세션 축출)·P-15/N-15(토큰 재발급)는
  가동 중인 시스템을 **교란**한다
- Redis 플래그 `futures:live:suspended` 상태 확인

### 2.2 환경 변수 (이름만 — 값은 절대 커밋·명령행 노출 금지)

프로브는 **환경에서만** 시크릿을 읽는다. 명령행 인자에 키를 넣는 경로는 없다.

| 변수 | 용도 |
|---|---|
| `KIS_FUTURES_APP_KEY` / `KIS_FUTURES_APP_SECRET` | 선물 계열 (`--asset futures`, 기본값) |
| `KIS_FUTURES_ACCOUNT_NO` | 선물 계좌 (숫자 10자리로 정규화됨) |
| `KIS_STOCK_APP_KEY` / `KIS_STOCK_APP_SECRET` | 주식 계열 (`--asset stock`) |
| `KIS_STOCK_ACCOUNT_NO` | 주식 계좌 (P-11 필수) |
| `KIS_APP_KEY` / `KIS_APP_SECRET` | 자산별 변수 부재 시 폴백 |
| `KIS_TOKEN_CACHE_DIR` | **하네스는 무시한다** — 설정돼 있으면 경고만 출력 |

> **⚠ 실전/모의 자격증명은 같은 변수 이름을 공유한다.** 하네스에 `REAL_*` 별도
> 변수는 없고, `is_real` 플래그가 base URL만 바꾼다. 따라서 **N-16/N-18은 실전
> 자격증명을 export한 별도 셸에서** 실행하고, 그 셸에서는 모의 프로브를 실행하지
> 않는다 (§5.4).
>
> 반대 방향은 안전하다: 실전 자격증명이 export된 상태로 모의 주문 프로브를 돌려도
> `assert_mock_host`가 모의 호스트를 강제하므로 **실전 주문은 발생할 수 없다.**

### 2.3 안전 모델 (규약이 아니라 코드로 강제됨)

| # | 강제 | 구현 | 우회 가능? |
|---|---|---|---|
| 1 | 주문 계열은 모의 호스트만 (**`P-R5` 제외 — 항목 9**) | `assert_mock_host()` — `openapi.koreainvestment.com` 거부 | 불가 (플래그 없음) |
| 2 | 주문 TR은 `V` 접두만 | `assert_mock_trading_tr()` — `TTT*`/`STTN*`/`CTF*` 거부 | 불가 |
| 3 | live 선물 설정 무장 시 주문 프로브 거부 | `assert_no_live_futures_config()` | 불가 |
| 4 | `--confirm` 없이는 브로커 무접촉 | `requires_confirm` + `dry_run_banner()` | — (기본값이 안전) |
| 5 | 실전 프로브는 GET + 3중 allowlist | `assert_read_only_call()` (method ∧ tr_id ∧ path) | 불가 — 모듈에 POST 경로 자체가 없음 |
| 6 | 시크릿·계좌 마스킹 | `redact()` — 아티팩트·로그 전수 | — |
| 7 | 토큰 캐시 격리 | `results/.token_cache` 기본값 | `--token-cache-dir`로 명시적 변경만 |
| 8 | P-11 체결은 이중 확인 | `--confirm` **및** `--allow-fill` | — |
| 9 | **실전 주문(`P-R5`)은 5중 게이트 + 하드 상한** | `assert_real_order_confirmation()`(축약 불가 플래그) · `assert_account_fingerprint()` · `RunBudget.authorize()`(주문당·누적 명목금액·표본·수량) · `assert_market_open()` · 1단계 아티팩트 재검증 | **상한은 플래그로 올릴 수 없다** — §5.7.2 |

강제 5의 allowlist는 **모듈별**이다: `probes_real.py::ALLOWLIST` 4건(N-16·N-18) +
`probes_balance.py::ALLOWLIST` 3건(P-BAL — 잔고 조회 TR 3종뿐, `/order` 경로 0건) +
`probes_real_order.py::PREFLIGHT_ALLOWLIST` 5건(`P-R5-PRE` — 잔고·총자산·주문가능·
시세·주문체결조회, `/order` 경로 0건) + `probes_venue_limits.py::ALLOWLIST` 2건
(`P-VL` — 선물옵션 시세·주문가능뿐, `/order` 경로 0건). 항목 추가는 상수 편집 =
리뷰 대상 변경이다.
네 모듈 중 **`probes_real_order.py` 를 뺀 셋**은 POST/PUT/PATCH/DELETE 경로가
**존재하지 않으며**, 그 부재가 `tests/tools/test_broker_probes_pvl.py`와
`tests/tools/test_broker_probes_balance.py`와
`tests/tools/test_broker_probes_real_order.py`에서 **모듈 AST 대조로 강제**된다(주석이
아니라 테스트). **세 파일**은 각각 `probes_venue_limits.py`·`probes_balance.py`·
`probes_real.py`가 주문 경로를 가진 모듈을 임포트하지 않음까지 확인한다 —
임포트하면 주문 경로가 그 모듈의 임포트
그래프에 들어온다.

> **`probes_real_order.py`는 이 규칙의 예외이며, 그래서 별도 모듈이다.**
> 실전 GET 전용 모듈(`probes_real.py`)의 구조적 속성은 주문 경로의 **부재**다
> ("There is no POST helper in this module" — 그 파일의 docstring). 실주문 경로를
> 거기에 넣으면 그 속성이 영구히 사라지므로, 위험한 능력은 **파일명에 드러나는 별도
> 모듈**로 격리했다. 그 격리가 유지되는지는
> `test_get_only_real_module_has_no_mutating_http_method_literal` 등이 AST로 지킨다.
> `probes_real_order.py` 안에서도 1단계(`P-R5-PRE`)는 GET 전용 클라이언트만 쓰고
> 주문 본문을 **구성조차 하지 않으며**, 그 사실은 주문 본문 빌더를 예외 발생
> 함수로 치환한 뒤 1단계가 완주하는지로 검증된다
> (`test_stage1_never_constructs_an_order_body`).

> **`P-VL`은 이 AST 규칙을 전건 만족하는 세 번째 모듈이다.** GET 전용이고
> `probes_order`·`probes_real_order` 를 **임포트하지 않는다**(허용목록 2건,
> `/order` 경로 0건). 설계 **v1**(`b609345e`)은 `probes_real_order` 의 순수 함수
> (`_corroborate_tick`·`resolve_smallest_contract`)를 재사용하라고 적었지만,
> **머지된 유일한 설계인 v2**(PR #879 head `de3c7e98`) §4 는 그 임포트를
> 금지한다 — 아래 사유 때문이다.
> `probes_real_order` 는 모듈 수준에서 `probes_order` 를 임포트하므로 **한 줄의
> 임포트가 주문 경로 둘을 읽기전용 모듈의 그래프에 넣는다** — 바로 위 두 캐너리가
> 금지하는 것이다. 그래서 두 순수 함수는 **stdlib 전용** `_tick_math.py` 로
> 이전됐고(`corroborate_tick`·`decimal_field`), `probes_real_order` 는 거기서
> 원래의 사명으로 재수출해 호출부와 기존 테스트가 그대로 돌아간다. 주소만 바뀌고
> 거동은 그대로다. `_tick_math` 자신의 그래프가 비어 있는지도
> `test_the_relocated_helper_module_is_stdlib_only` 가 지킨다 — 그 파일에 `shared`
> 한 줄이 들어가면 그것을 재사용하는 모든 GET 전용 모듈이 조용히 물려받는다.
>
> `resolve_smallest_contract` 는 **쓰지 않는다**. 「실자금 프로브는 최소 계약을
> 집는다」는 그 함수의 중단 사유가 모의 GET 프로브에는 거짓이고, 그 함수는
> `probes_order._EXECUTION_CONFIG` 를 통해 설정을 읽는다. `P-VL` 은 `--symbol` 의
> 호가가격단위를 `shared.instruments.contract_spec` 로 직접 해석한다(§5.9).

### 2.4 결과 디렉터리

`tools/broker_probes/results/` — `.gitignore:89`의 `results/` 규칙으로 **커밋되지
않는다.** 이는 시크릿 유출 방지에는 옳지만 §6.3의 증거 보존과 충돌하므로, 인용 전
반드시 승인 패키지로 **복사**한다.

---

## 3. 프로브 전수 표 (12 정본 + 4 census = 16, + 후속 8 = 24)

공통 인자: `--asset {stock,futures}` · `--symbol` · `--quantity`(기본 1) ·
`--price-offset-pct`(기본 10 — 미체결 유지용, **지정가 경로 전용**) · `--samples` ·
`--margin-pct`(기본 50) · `--out-dir` · `--note`. 전수 목록은 `run.py ... --help`.

P-11 전용 인자 2건: `--stock-order-type {market,limit}`(기본 **market**) ·
`--balance-timeout-s`(기본 **120**, 공유 `--visibility-timeout-s` 30초와 별개).

| ID | 차원 | 종류 | 환경 | 명령 | 소요 | 위험 | 주문 발생 |
|---|---|---|---|---|---|---|---|
| **P-1** | ORDER_IDENTITY | SPEC_CROSSCHECK | NONE | `python -m tools.broker_probes.run P-1` | ~0 (offline) | LOW | 아니오 |
| **P-2** | SUBMISSION_IDEMPOTENCY | ORDER | MOCK_VTS | `python -m tools.broker_probes.run P-2 --confirm` | ~5 min | HIGH | 예 |
| **P-5** | OPEN_ORDER_QUERY | ORDER | MOCK_VTS | `python -m tools.broker_probes.run P-5 --confirm` | ~20 min at N=100 | HIGH | 예 |
| **P-5b** | OPEN_ORDER_QUERY | QUERY | MOCK_VTS | `python -m tools.broker_probes.run P-5b --confirm` | ~2 min | LOW | 아니오 |
| **P-8** | REPLACE_OR_AMEND | ORDER | MOCK_VTS | `python -m tools.broker_probes.run P-8 --confirm` | ~10 min | HIGH | 예 |
| **P-11** | POSITIONS_BALANCES_MARGIN | ORDER | MOCK_VTS | `python -m tools.broker_probes.run P-11 --asset stock --symbol 005930 --confirm --allow-fill` | ~15 min | HIGH | 예 |
| **P-13** | RATE_LIMITS | QUERY | MOCK_VTS | `python -m tools.broker_probes.run P-13 --confirm` | ~10 min | MEDIUM | 아니오 |
| **P-14** | SESSION_CONNECTION_MODEL | SESSION | MOCK_VTS | `python -m tools.broker_probes.run P-14 --confirm` | ~10 min | HIGH | 아니오 |
| **P-15** | CREDENTIALS_AUTHORIZATION | AUTH | MOCK_VTS | `python -m tools.broker_probes.run P-15 --confirm` | ~3 min | HIGH | 아니오 |
| **P-16** | BROKER_TIME | QUERY | MOCK_VTS | `python -m tools.broker_probes.run P-16 --confirm` | ~5 min | LOW | 아니오 |
| **P-EXT** | POSITIONS_BALANCES_MARGIN | MANUAL | MOCK_VTS | `python -m tools.broker_probes.run P-EXT --confirm` | ~15 min/trial (운영자 개입) | MEDIUM | 아니오 |
| **P-FQP** | CANCELLATION | ORDER | MOCK_VTS | `python -m tools.broker_probes.run P-FQP --confirm` | ~20 min | HIGH | 예 |
| **N-15** | CREDENTIALS_AUTHORIZATION | AUTH | MOCK_VTS | `python -m tools.broker_probes.run N-15 --symbol A05608 --trials 1 --confirm` | ~18 min/trial (지수 백오프 12콜 = 15·30·60·120×8s, 12번째 시도 t=1065s; `--blackout-timeout-s` 기본 1200s가 이를 자르지 않도록 맞춰져 있다) | HIGH | 아니오 |
| **N-16** | POSITIONS_BALANCES_MARGIN | REAL_READ_ONLY | REAL_PROD | `python -m tools.broker_probes.run N-16 --confirm` | 1 call | MEDIUM | 아니오 |
| **N-17** | MARKET_INSTRUMENT_CONSTRAINTS | SPEC_CROSSCHECK | NONE | (스크립트 아님 — **§7 체크리스트**) | ~1 h 데스크워크 | LOW | 아니오 |
| **N-18** | MARKET_INSTRUMENT_CONSTRAINTS | REAL_READ_ONLY | REAL_PROD | `python -m tools.broker_probes.run N-18 --confirm` | 3 calls | MEDIUM | 아니오 |
| **P-NMPR** | MARKET_INSTRUMENT_CONSTRAINTS | ORDER | MOCK_VTS | `python -m tools.broker_probes.run P-NMPR --confirm --asset futures` | ~2 min | HIGH | 예 |
| **P-BAL** | POSITIONS_BALANCES_MARGIN | REAL_READ_ONLY | REAL_PROD / MOCK_VTS (`--env`) | `python -m tools.broker_probes.run P-BAL --asset stock --env real --confirm` | ~1 min | LOW | 아니오 |
| **P-R5-PRE** | OPEN_ORDER_QUERY | REAL_READ_ONLY | REAL_PROD | `python -m tools.broker_probes.run P-R5-PRE --symbol <mini> --expect-account-fingerprint <hex> --confirm` | 5 GET (~10 s) | MEDIUM | 아니오 |
| **P-R5** | OPEN_ORDER_QUERY | ORDER | REAL_PROD | **§5.7 전용 절차** (`--i-understand-this-places-real-orders`) | ~5 min at N=3 | **HIGH — 실자금** | **예 (실전)** |
| **N-19** | CORPORATE_ADMINISTRATIVE_EVENTS | SPEC_CROSSCHECK | NONE | (스크립트 아님 — 명세 대조 · 산출 `docs/plans/2026-09-10-tos-p02-n19-ca-spec-collation.md`) | ~2-3 h 데스크워크 | LOW | 아니오 |
| **P-CA** | CORPORATE_ADMINISTRATIVE_EVENTS | MANUAL (GET 전용) | MOCK_VTS / REAL_PROD (`--env`) | `python -m tools.broker_probes.run P-CA --asset stock --symbol <종목> --event-class <class> --effective-time <ISO> [--payable-time <ISO>] [--reference-check] --confirm` (2026-09-10 구현 착지 — **§5.8**) | 이벤트 창 전후 폴링 · 운영자 7-시각 기록 | LOW | 아니오 |
| **P-VL** | MARKET_INSTRUMENT_CONSTRAINTS | QUERY (GET 전용) | MOCK_VTS | `python -m tools.broker_probes.run P-VL --asset futures --symbol <현재 잎> --confirm` (**§5.9**) | GET 4 + 토큰 1 (~10 s) | LOW | 아니오 |
| **P-SC** | CANCELLATION | ORDER | MOCK_VTS | `python -m tools.broker_probes.run P-SC --asset stock --symbol 005930 --confirm` (**§5.10**) | ~5 min (주문 ≤5 + GET 폴링 60 s×2, 2 s 페이싱) | HIGH | 예 |

> **P-NMPR·P-BAL·P-R5-PRE·P-R5·N-19·P-CA·P-VL·P-SC는 정본 16에 속하지 않는다.** 각각
> N-17 대조, wave-3b 런타임 트레이스(H4), wave-3b D-2의 NOT-IN-SCOPE 항목,
> 2026-08-07 non-trade 프로브 정의서, CP-3 결정 9(2026-10-08 설계 §4), 그리고
> issue #948 순서 1에서
> 파생된 **후속 8건**이며, `registry.py`의 `source`가 "draft"·"plan" 어느 쪽으로도
> 시작하지 않아 `--coverage`의 정본 12 / census 4 카운트를 **바꾸지 않는다**. 캠페인
> 집계에서 "24건 실행"을 "정본 전건 실행"으로 읽지 말 것.
>
> **⚠ `P-R5`는 이 표에서 유일하게 실전 계좌에 주문을 내는 프로브다.** 다른 모든
> `주문 발생 = 예` 행은 **모의투자 전용**이며 `assert_mock_host()`로 구조적으로
> 강제된다. `P-R5`만 그 규칙 밖에 있으므로, 실행 전 **§5.7**을 전부 읽는다.
> 절대 `--confirm`만으로 실행되지 않는다(**§5.7.2**의 5중 게이트).
>
> **P-BAL의 표상 `환경`은 두 값을 가질 수 있는 유일한 프로브다.** `registry.py`의
> `environment`는 기본 대상인 `REAL_PROD`이지만, 아티팩트의 `environment`는
> **`--env`가 실제로 접촉한 환경**으로 기록된다(§6.2가 MOCK_VTS 아티팩트의
> REAL_PROD 문서 인용을 금지하므로 spec 값을 그대로 쓰면 안 된다). 인용 전 아티팩트
> 필드를 직접 확인할 것.

### 3.1 프로브별 목적 (한 줄)

| ID | 무엇을 확정하는가 |
|---|---|
| P-1 | 클라이언트 주문번호 필드 존부 — 우리가 안 보낸다는 사실은 broker가 안 준다는 증거가 **아니다**. 판정은 N-17 |
| P-2 | 동일 본문 2회 전송 → ODNO 2개면 dedup 없음. 1개면 창 길이를 **구간**으로 브래킷 |
| P-5 | 주문 수락(t0) → 조회 가시(t1) 수렴 지연. `B_broker_query_consistency`의 유일한 원천 |
| P-5b | 연속조회 키가 실제로 전진하는가 (Q-OOQ-1 — 런타임은 항상 1페이지만 읽는다) |
| P-8 | `RVSE_CNCL_DVSN_CD="01"` 정정의 신/구 ODNO 관계와 **중첩 구간**(비원자성 = 보호 중첩 위험). 정리 단계에서 **원주문 취소가 `정정/취소할 수량이 없습니다`로 거부되는 것은 실패가 아니라 관측이다** — 정정이 원주문 잔량을 가져갔다는 뜻이며, 폴 해상도(`poll_granularity_ms`)보다 강한 replace 증거로 `original_quantity_consumed_by_amend`에 기록된다. 단, 이 격하의 인가 조건은 **문언이 아니라 구조**이며 3중이다: (i) 조회면이 **`rt_cd=0`으로 긍정 응답** — 이 브로커는 빈 결과를 `rt_cd='7'`+`KIOK0560`으로 표기하므로(`P-BAL-20260731T114344Z`) `output1`만 보면 거부를 "없음"으로 오독한다, (ii) **연속조회 키를 끝까지 걸어 책 전체를 확인** — 같은 면이 `P-5b-20260731T014917Z`에서 15행/page·continuation=true로 실측됐으므로 1페이지 읽기는 16번째 주문을 구조적으로 못 본다(`liveness_evidence.outcome`·`pages_walked` 기록), (iii) **스로틀 거부는 liveness를 조회하지 않고 재시도** — 엔진에 도달하지 않았으므로 주문은 정의상 살아 있다. 셋 중 하나라도 불충족이면 종전대로 `errors`에 남아 `NOT_MEASURED`가 된다. 또한 `original_not_cancellable_after_amend`는 **구조적 사실만** 진술하며 원인을 지목하지 않는다 — 체결도 동일 관측을 만들고 P-8은 체결면을 조회하지 않는다(`amend_consumption_note`) |
| P-11 | 체결 → 잔고 반영 지연. **주식 전용**(모의는 선물 잔고 미제공 — `client.py:1026` NOTE + 가드 `:1031-1033`). **기본 시장가**(`--stock-order-type market`, `ORD_DVSN=01`) — 지정가는 모의에서 체결되지 않았다(§5.2 주석). 잔고 baseline은 **제출 전**에 읽는다(시장가는 ms 내 체결 → 제출 후 baseline은 자기 체결을 이미 포함, §5.5). 체결 여부는 잔고와 **독립**으로 읽기전용 주식일별주문체결조회(`VTTC0081R`)가 확정하며 `fill_case`는 4상태다. 폴 간격이 `--pace-s`로 하한되므로 산출은 "반영 ≤ 실효 폴 1간격"의 **상한**이지 점추정이 아니다(§8.3) |
| P-13 | 최초 스로틀 지점과 회복 시간. repo의 5/20 rps는 **자가 상한**이지 broker 한도가 아니다 |
| P-14 | 동시 세션 수·구독 상한. `streaming.yaml:50`의 "KIS 제한: 41" 주석을 사실화하거나 반증 |
| P-15 | 1분 내 토큰 재발급 2회 → 거부 코드/메시지 **축자** 확정 |
| P-16 | broker 시각 대 로컬 KST 편차. 시각 미노출이면 그 자체가 결론(BROKER_TIME=UNKNOWN) |
| P-EXT | HTS/MTS 수동 주문의 탐지 지연. push 구독 0건이므로 **폴링 간격이 하한** |
| P-FQP | 취소 직후 late-event 창. 관측 0건은 `0`이 **아니라** "미확립" |
| N-15 | invalidate→재발급 사이 **토큰 공백 창** (계획 §2:68 상호작용 리스크 실측). **두 값을 분리해 측정한다**: ① 재발급 거부 창, ② 그 동안 **이미 보유한 토큰이 계속 인증되는가**(`held_token_usability_samples`). `invalidate()`는 로컬 캐시 파일만 지우고 broker 측 revoke가 아니므로, ①만 크고 ②가 `ACCEPTED`면 그것은 재발급 쿨다운이지 egress blackout이 아니다 — `B_egress_hard_fence`에 기입 금지. ②를 얻으려면 **`--symbol` 필수**(없으면 아티팩트에 명시적 skip이 남는다). **기입 경계 3건**: (i) ②의 `UNDETERMINED`는 "질문에 답하지 못함"이지 "토큰이 살아 있었음"이 **아니다** — `REJECTED`는 401/403에서만 성립하고 KIS는 `200+rt_cd≠0`으로도 실패를 신호하므로 **구조적으로 도달 불가일 수 있다**(`held_token_rejection_reachability`). 전건 `UNDETERMINED`면 기입 금지. (ii) `PRE_EXISTING_REFUSAL` origin trial은 시작 시점이 미관측이라 **전부 UNDETERMINED**가 되고, 그 창 값은 `pre_existing_refusal_lower_bound_ms`(하한·CENSORED)로만 인용한다 — `token_blackout_window_candidate`에는 **clean origin만** 집계된다. (iii) censored trial이 있으면 아티팩트는 `NOT_MEASURED`이며 `reissue_refusal_lower_bound`는 그 사실과 함께만 인용 |
| N-16 | `CTFN6118R` 야간 잔고 응답 **스키마만** 포착 (`tr_ids.yaml` 편입은 별도 커밋) |
| N-17 | 공식 명세 대조 — 주문 요청 필드·TIF·정정취소 값집합 (**§7**) |
| N-18 | 실전 조회 3건: program-trade 행 상한 / SOX 표기 / 야간 코드 응답 |
| P-BAL | 잔고 조회의 **페이지 크기**와 연속조회 키 거동, 그리고 truncation 위험의 **3값 판정**. 런타임은 잔고를 1페이지만 읽고(`client.py:931-932`·`:1055-1056`) 그 사실을 감지할 수단이 없다. 소비자 `services/trading/broker_verification.py`는 잔고에 없는 포지션을 `remove_position(reason="broker_absent")`로 **파괴**한다(`:187-190`) — 지금까지 그 인과는 **추론뿐**이었고 페이지 크기는 한 번도 측정되지 않았다. **1페이지 k행은 페이지 크기 k가 아니다** — `page_size_lower_bound`만 성립 |
| P-R5-PRE | **P-R5의 선행 관문(GET 전용, 위험 0)**. 계좌 지문 일치 / 실전 **trading** TR 도달성(시세 TR 성공은 trading 자격증명의 증거가 **아니다** — 캠페인 wave-3) / 주문가능금액 / 현재 포지션 / 당일 기존 주문 / 세션 상태 / 터치·일일 가격제한폭·틱·승수를 한 번에 확립한다. 산출은 `preflight_verdict` 단일 문자열이며 **`READY_FOR_STAGE_2`만** 2단계를 허가한다. **중단(ABORT)도 결과다** — 아티팩트를 남긴다 |
| P-R5 | **실전 환경의 P-5.** 수락(t0)→조회 가시(t1) 지연을 모의 P-5와 **동일한 계산**으로 측정해 비교 가능하게 만든다. 존재 이유는 `config/execution.yaml::futures_fill_check_timeout_seconds`(1.0s)와 모의 p50 2632.9ms의 모순이며, 그 모순은 **실환경 측정 없이는 해소 불가**다(wave-3b D-2가 이 프로브를 명시적으로 지목). 부수 산출 2건: **submit 클래스** 페이싱 브래킷(P-13은 query 클래스만 측정 — 외삽 금지)과 실전 **페이지 크기** 1회 관측. n은 설계상 작다(실노출 비용) → `candidate_only` + 소표본 |
| P-VL | 가격제한폭 **의미론**: 기준가격이 전일 **정산가**인지(`futs_sdpr` vs `futs_prdy_clpr`), 관측 band 가 시행세칙 제56조 산식(기준가격×비율 · 상한가 **내림** / 하한가 **올림**)을 재현하는지, 브로커 호가가 등록 틱의 배수인지. **호가수량한도는 주지 않는다** — `ord_psbl_qty` 는 공식 명세상 「주문가능수량」으로 예수금·증거금 **과 그 레그의 가격·방향·주문유형 파라미터**의 함수다(`probes_real_order.py::_preflight_instrument_state` 의 `interpretation` 키 — 「약어가 아니라 심볼로 인용한다」, 아래 §5.9 참조). ⚠ 이 레포에 `ord_psbl_qty` 관측은 **아직 없다** — P-R5-PRE 08-03 은 예수금 레그(`CTRP6550R`)에서 **그 전에** ABORT 했다(설계 v2 §4.3). 호가수량한도(별표 17의2 제1호 — **미니 정규 10,000 / 전체 정규 2,000**, `--symbol` 의 상품에 따라 다른 행)는 주문을 넣어 거부 코드를 받아야 보인다. 틱도 상품별이다 — 미니 0.02 · 전체 0.05(`config/execution.yaml`), 그리고 **배포된 paper 정책의 `tick_size: 5` 는 미니 잎과 불일치**하므로 프로브가 둘을 나란히 적고 판정하지 않는다. 1차 출처는 **규정 문서**이고 이 프로브는 **보강**이다(CP-3 결정 9 (a)). 2/3단계 확대는 기준종목 도달 사건에 달려 있어 프로브가 일으킬 수 없다 — 관측되면 기록, 아니면 미관측. 처분은 한 단어 상태가 아니라 **판정에서 파생된 자기 서술 복합 토큰**이다(설계 v2 §5 — 프로파일 `:4432` 꼴). L1·L2 PASS 면 `BAND_SEMANTICS_OBSERVED_ON_MOCK__TICK_FROM_REGULATION_NOT_BROKER__QUANTITY_CAP_RULE_VALUE_BROKER_UNCONFIRMED`; L2 가 통과하지 못하면 **band 축이 OBSERVED 를 주장할 수 없다** |
| P-NMPR | [필수] 2필드 빈 문자열 vs 명시 코드 A/B — 수락/거부와 등가성 직접 판정. B-arm(빈 값) 거부 = 수정 전 런타임이 계약 위반이었음을 확정 (N-17 소견 2). **수락 동수는 등가성이 아니다** — 조회면이 두 필드를 되돌려주지 않으면 "blank == 01/0"은 UNKNOWN으로 남는다 |
| P-SC | **주식 모의 취소가 조회면에서 어떤 모양으로 오는가** — 원주문 행의 `cncl_yn='Y'` 인가, `orgn_odno` 가 원주문을 가리키는 **별도 행**인가, 둘 다인가. 브로커 프로파일 `capabilities.replace_semantics._kis.replace_probe_2026_07_31.orgn_odno_wire_form.reading` 이 「정정으로 생성된 행에서 이 필드가 실제로 원주문 ODNO 를 담는지는 **확인하지 않았다** — 추정 금지」라고 적은 그 필드의 첫 측정이다. **판정 5값**이고 `NEITHER_OBSERVED`(조회면이 답했고 둘 다 없었다)와 `UNDETERMINED`(조회면이 답하지 못했다)는 **다른 값**이다 — #948 순서 2·3 과 #980 이 전자를 후자로 읽으면 fail-open 이 된다. 부수 산출: 취소 ack **뒤** 체결이 더 붙는가(60 s 창 1회 관측 — 0건은 `0 ms` 가 **아니라** 미확립, P-FQP 와 같은 규율) · 모의에서 부분체결을 만들 수 있는가(P-11 실측상 기대값은 `NOT_PRODUCIBLE__NO_FILL` 이고 그것도 기록 대상). 실주문 0 · 한도 전량 YAML (`config/broker_probes/stock_cancel_probe.yaml`) |

---

## 4. 결과 → broker bounds 10키 / INSTANCE 필드 매핑

### 4.1 bounds 매핑 (설계 #10 `:1168-1171` 10-bullet 전수 = distinct 11키)

`B_external_activity_detect`/`_contain`이 한 bullet을 공유하므로 10 bullet = 11키다.
현재값·semantics·failure_response·measurement_source는 VERIFICATION-PROFILE-002.yaml
직독(행번호 표기).

> **⚠ "broker bounds 10키"는 판본이 둘이고 두 집합은 서로 다르다 — 혼용 인용 금지.**
>
> - **판본 ①(본 절)** = 설계 #10 10-bullet 유래 = 아래 표의 **distinct 11키**.
> - **판본 ②** = VERIFICATION-PROFILE-002 측 `value_ms: null` **브로커 10키**
>   (`docs/plans/2026-08-06-tos-phase0-p01-residual-17key-disposition-draft.md:60-71`).
>
> 두 집합의 **교집합은 6키뿐**이다:
>
> | 구분 | 키 | 비고 |
> |---|---|---|
> | **공통 6** | `B_external_activity_detect` · `B_broker_query_consistency` · `B_final_quantity_proof` · `B_late_fill_observation` · `B_rate_limit_recovery` · `B_protective_request_complete` | 양 판본에 모두 존재 — 이 캠페인이 실제로 채우는 대상 |
> | **판본 ① 전용 5** | `B_external_activity_contain` · `B_startup_reconciliation` · `B_capability_claim_to_send` · `B_egress_hard_fence` · `B_venue_constraint_loss_detect` | 전부 our-side이고 값이 **이미 APPROVED(비-null)** ⇒ 판본 ②(null 집합)에 구조적으로 들어갈 수 없다 |
> | **판본 ② 전용 4** | `B_protection_gap` · `B_protection_overlap` · `B_non_trade_event_detect` · `B_non_trade_reconcile` | 본 런북에서는 §4.2 **인접 키**로 분리 등재된 것들 |
>
> ⇒ **"10키를 커버했다"는 문장은 어느 10인지 명시하지 않으면 커버리지 주장이
> 어긋난다.** 판본 ①의 11키 중 프로브가 공급하는 것은 broker 소유 6키뿐이고, 판본
> ②의 10키 중 4키(위 마지막 행)는 이 런북에 **정의된 프로브 자체가 없다**.
>
> **코드 정본**: `tools/broker_probes/registry.py`의 `BOUND_KEYS`(:58-172, 11키 =
> 판본 ①)와 `ADJACENT_BOUND_KEYS`(:176-228, 5키 = 판본 ② 전용 4키 +
> `B_post_trade_effect_to_obligation_commit`). `--coverage`의
> `bound_keys_not_touched`는 **`BOUND_KEYS`(판본 ①)만** 대상으로 계산한다
> (`registry.py:885`) — 이 출력을 판본 ② 커버리지로 읽지 말 것.

| bound key | VP-002 행 | 현재값 | semantics | failure_response | measurement_source | 소유 | 공급 프로브 |
|---|---|---|---|---|---|---|---|
| `B_external_activity_detect` | :221 | `null` | hard_maximum | CONTAIN | broker_capability_profile | **broker** | **P-EXT** |
| `B_external_activity_contain` | :230 | 1000 | hard_maximum | CONTAIN | reconciliation_log | our-side | P-EXT (실현가능성 반증만) |
| `B_broker_query_consistency` | :752 | `null` | broker_specific | CONSERVATIVE_UNKNOWN | broker_capability_profile | **broker** | **P-5** (주, MOCK), P-5b, P-11, **P-R5** (REAL — 아래 ⚠) |
| `B_final_quantity_proof` | :716 | `null` | broker_specific | QUARANTINE_UNKNOWN | broker_capability_profile | **broker** | **P-FQP** |
| `B_late_fill_observation` | :725 | `null` | broker_specific | PROFILE_CONTRADICTORY | broker_capability_profile | **broker** | **P-FQP** |
| `B_rate_limit_recovery` | :761 | `null` | broker_specific | RESTRICT_OR_CONTAIN | broker_capability_profile | **broker** | **P-13** |
| `B_protective_request_complete` | :743 | `null` | broker_specific | CONTAIN | broker_capability_profile | **broker** | **P-8** |
| `B_startup_reconciliation` | :239 | 60000 | operational_target_and_hard_gate | REMAIN_HALTED | recovery_coordinator_log | our-side | P-11 (실현가능성만) |
| `B_capability_claim_to_send` | :194 | 500 | hard_maximum | QUARANTINE_UNKNOWN | egress_journal_and_broker_transport_trace | our-side | — (egress 소유·프로브 불가) |
| `B_egress_hard_fence` | :203 | 1000 | hard_maximum | HALT | egress_identity_route_session_and_broker_denial_log | our-side | P-15, N-15 (**broker 거부 측면만**) |
| `B_venue_constraint_loss_detect` | :293 | 2000 | source_specific_hard_maximum | STOP_NEW_RISK | venue_constraint_source_and_generation_trace | our-side | — (승인 완료·broker capability 상실은 소스 중 하나) |

**읽는 법**:

- **broker 소유 7키** 중 `value_ms: null`인 6키(`_detect`·`query_consistency`·`fqp`·
  `late_fill`·`rate_limit_recovery`·`protective_request_complete`)가 이 측정 캠페인이
  실제로 채우는 대상이다.
- **our-side 5키는 이미 APPROVED**다. 프로브는 이 값들을 *바꾸지 않는다.* 할 수 있는
  일은 **실현가능성 반증**뿐 — 예: P-EXT의 탐지 지연이 이미 승인된
  `B_external_activity_contain: 1000`과 합쳐 Hard Safety Envelope를 넘기면, 그것은
  detect 값의 문제가 아니라 **봉투 자체의 모순**으로 보고해야 한다.
- 프로브가 공급하지 못하는 2키(`B_capability_claim_to_send`·
  `B_venue_constraint_loss_detect`)를 **커버한 것처럼 기록하지 말 것.**
  `python -m tools.broker_probes.run --coverage`가 이 사실을 기계적으로 출력한다.
- ⚠ **`B_broker_query_consistency`는 이제 환경이 다른 두 원천을 갖는다.**
  P-5는 `MOCK_VTS`, `P-R5`는 `REAL_PROD`다. **한 키에 두 환경의 값을 섞어 쓰면 안 된다** —
  상속 금지는 양방향이다(§8.4 · ADR-002-004 §13.14 / BC-INV-009). 어느 환경의 값을
  선언면에 쓰는지, 혹은 환경별로 분리 기입해야 하는지는 **승인 사슬의 판단**이며 이
  런북의 권한이 아니다. 인용 시 아티팩트의 `environment`와
  `measurements.scope_and_transfer`를 함께 옮긴다. 표본 규모도 다르다 —
  P-5는 n=100, `P-R5`는 설계상 n ≤ 10(실노출 비용)이므로 `P-R5`의 후보는 **소표본
  후보**로 명시해야 한다.

### 4.2 인접 키 (10-bullet 밖 — 과대 커버리지 주장 방지)

`registry.py::ADJACENT_BOUND_KEYS`에 별도 등재: `B_protection_gap`(:788)·
`B_protection_overlap`(:797)은 P-8이 **부분 정보만** 준다.
`B_non_trade_event_detect`(:815)·`B_non_trade_reconcile`(:833)은 corporate-action
표면이 repo에 부재(grep 0)하여 **정의된 프로브가 없다.**
`B_post_trade_effect_to_obligation_commit`(:662)는 우리 측 경로로 승인 완료.

### 4.3 INSTANCE 필드 매핑

**갭 해소 완료(Patch-0057, 2026-07-29)**: 아래 표에 "부재"는 더 이상 없다. §9.1이
보고한 8건은 **신설 6 + 재매핑 2**로 처분됐고, 재매핑 2건은 원래 이름 대신 **기존 키**를
기입면으로 쓴다(한 사실에 이름 둘을 만들지 않는다). 처분 근거는 §9.1.

| 프로브 | INSTANCE 필드 (`KIS-BROKER-CAPABILITY-PROFILE-draft.yaml`) | 상태 |
|---|---|---|
| P-1 | `capabilities.client_generated_order_id.status` | 존재 |
| P-2 | `capabilities.submission_idempotency.status` / `.deduplication_window_ms` | 존재 |
| P-5 | `capabilities.open_order_query.eventual_consistency_bound_ms` / `.status` | 존재 |
| P-5b | `capabilities.open_order_query.completeness` / `.pagination` | 존재 |
| P-8 | `capabilities.replace_semantics.mode` / `.status` | 존재 |
| P-11 | `capabilities.position_balance_margin.consistency_model` | 존재 |
| P-13 | `capabilities.rate_limits.hard_limits` / `.scope` / `.sustained_and_burst_semantics` | 존재 |
| P-14 | `capabilities.sessions.concurrent_sessions` | 존재 |
| P-14 | `capabilities.sessions.subscription_limit` | 존재 — **Patch-0057 신설** (`null`) |
| P-15 | `capabilities.credentials_and_revocation.reissue_rejection_semantics` | 존재 — **Patch-0057 신설** (`UNKNOWN`) |
| P-16 | `capabilities.broker_time.timezone` / `.precision` | 존재 |
| P-16 | `capabilities.broker_time.skew_bound_ms` | 존재 — **Patch-0057 신설** (`null`) |
| P-EXT | `external_activity.detection_bound_ms` / `.containment_bound_ms` | 존재 |
| P-FQP | `final_quantity_proof.recipes[]` / `.late_event_window_ms` | 존재 |
| N-15 | `capabilities.credentials_and_revocation.token_blackout_window_ms` | 존재 — **Patch-0057 신설** (`null`) |
| N-16 | `capabilities.position_balance_margin.evidence_refs` (+ `.status`) | 존재 — **재매핑** (was `schema_captured`) |
| N-17 | `live_scope.time_in_force_values` | 존재 |
| N-17 | `capabilities.command_construction_and_wire_semantics.required_and_default_field_semantics` (+ `.duplicate_unknown_and_omitted_field_behavior`, `.unit_multiplier_currency_and_numeric_encoding`) | 존재 — **재매핑** (was `field_inventory`) |
| N-17 | `capabilities.replace_semantics.value_set` | 존재 — **Patch-0057 신설** (`[]`) |
| N-18 | `capabilities.market_and_instrument_constraints.instrument_coverage` | 존재 — **Patch-0057 신설** (`UNKNOWN`) |
| P-NMPR | `capabilities.command_construction_and_wire_semantics.required_and_default_field_semantics` (+ `.duplicate_unknown_and_omitted_field_behavior`) | 존재 — N-17 재매핑분과 **동일 기입면** (§9.1 #8) |
| P-BAL | `capabilities.position_balance_margin.evidence_refs` (+ `.status`) | 존재 — **전용 슬롯 부재** (§9.4) |
| P-R5-PRE | — (**없음**) | 선행 관문은 능력 관측이 아니다 — 기입면을 주장하지 않는다 |
| P-R5 | `capabilities.open_order_query.eventual_consistency_bound_ms` / `.status` / `.pagination`, `capabilities.rate_limits.hard_limits` | 존재 — **단, 환경이 P-5·P-5b·P-13과 다르다**(⚠ 아래) |

> ⚠ **`P-R5`는 기존 기입면을 쓰지만 값의 환경이 다르다.** 위 4개 필드는 지금까지
> `MOCK_VTS` 관측만 받아 왔고, `P-R5`가 처음으로 `REAL_PROD` 관측을 같은 이름 위로
> 가져온다. 이 스키마에는 환경별 분리 슬롯이 없으므로 — **§9.4와 같은 결함 클래스** —
> 이 런북은 슬롯을 신설하지 않고 사실만 등재한다: 기입 시 `environment`와
> `measurements.scope_and_transfer`를 함께 옮기고, **모의 값을 실전 값으로 덮거나 그
> 반대로 하지 않는다.** 환경별 분리 기입이 필요한지는 승인 사슬의 판단이다.
> `rate_limits.hard_limits`는 특히 주의 — `P-R5`가 공급하는 것은 **submit 클래스
> 구간**이고 P-13이 공급한 것은 **query 클래스**다. 한 필드에 두 클래스를 섞으면
> 2026-07-31 의미론 #3이 금지한 외삽을 스키마 안에서 저지르는 셈이 된다.

> P-NMPR은 N-17이 **문서로** 확정한 것(두 필드가 [필수]다)을 **실측으로** 보강한다
> — 같은 기입면에 들어가되 근거 등급이 다르다(OFFICIAL-DOC vs 실측). 기입 시
> `_kis.measurement`와 `evidence_refs`를 분리해 적어 두 근거가 뭉개지지 않게 할 것.
>
> **P-NMPR은 `live_scope.time_in_force_values`를 채우지 않는다.** 두 arm 모두
> `KRX_NMPR_CNDT_CD` ∈ {`0`(없음), 빈 값}만 보내고 `3`(IOC)·`4`(FOK)는 **전송하지
> 않는다.** TIF 값집합 확정은 N-17(§7 항목 2) 소관이다 — §4.1의 "공급하지 못하는 키를
> 커버한 것처럼 기록하지 말 것"이 여기에 그대로 적용된다.

> **P-BAL은 전용 기입면이 없다 — 신설 여부는 이 런북의 권한이 아니다.**
> `open_order_query`에는 `.completeness`/`.pagination` 2키가 있으나(INSTANCE 초안
> `:3294`·`:3296`) `position_balance_margin`에는 **둘 다 없다**(`:1290-1305` /
> `:3374-…`). 따라서 P-BAL 산출은 N-16의 Patch-0057 재매핑과 **같은 방식**으로
> `evidence_refs`(+ `.status`)에 들어간다. 이는 임시 처분이며 §9.1과 **같은 결함
> 클래스**다 — §9.4에 미처분 항목으로 등재했다. `registry.py`는 없는 필드명을
> **발명하지 않는다**.

---

## 5. 실행 순서와 리스크 규율

### 5.1 원칙

**조회 → 토큰 → 주문** 순. 파괴력이 낮고 되돌릴 수 있는 것부터 한다. 앞 단계가
실패하면 뒤 단계는 **해석 불가**가 되므로 (예: 조회 경로가 안 되면 P-5의 t1을 정의할
수 없다) 순서는 편의가 아니라 **의존성**이다.

### 5.2 모의투자 캠페인 순서

| 순서 | 프로브 | 왜 이 자리인가 | 선행 조건 |
|---|---|---|---|
| 0 | **P-1** | 오프라인. 네트워크 없이 코드 사실만 기록 | 없음 |
| 1 | **P-16** | 조회 전용. 인증 경로와 시각 기준선을 먼저 확립 | `--symbol` |
| 2 | **P-13** | 조회 클래스 rate 측정. 이후 모든 프로브의 호출 예산 판단 근거 | **페이퍼 정지** |
| 3 | **P-15** → **N-15** | 토큰 계열. 연속 실행(둘 다 재발급을 소모) | 앱키 공유 워커 **전부 정지** |
| 4 | **P-14** | WS 세션. 스트리밍 워커 축출 위험 | 스트리밍 워커 정지 |
| 5 | **P-5** | 주문 계열 첫 단추. 이후 P-5b/P-8/P-FQP의 관측 경로를 검증 | 모의 개장·선물 계좌 |
| 6 | **P-5b** | P-5가 만든 이력이 있어야 페이지 경계가 생김 | P-5 선행 |
| 7 | **P-2** | 중복 전송. 실패 시 미체결 2건이 남을 수 있어 정리 여유 필요 | 모의 개장 |
| 8 | **P-NMPR** | A/B 2건 모두 미체결로 남긴 뒤 취소. P-5 의존 없음 — P-2와 같은 "모의 개장·선물 계좌"만 필요하므로 정리 부담이 비슷한 이 자리 | 모의 개장·선물 계좌 (`--asset futures`) |
| 9 | **P-8** | 정정. 신/구 ODNO 2건이 동시 생존할 수 있음 | P-5 선행 |
| 10 | **P-FQP** | 취소 후 창 관측. 가장 김 | P-5 선행 |
| 11 | **P-EXT** | 운영자 수동 개입 필요. 반복 ≥5회 | 운영자 HTS/MTS 대기 |
| 12 | **P-11** | **의도적 체결**. 포지션이 남는다 — 마지막에 배치 | `--asset stock` · `--allow-fill` (주문구분은 기본 **시장가**) |

> **P-11은 시장가로 낸다** (`--stock-order-type` 기본값 `market`,
> `ORD_DVSN=01` 시장가 · `ORD_UNPR=0`). 지정가는 **모의투자에서 체결되지 않았다**:
> 아티팩트 `P-11-20260730T002715Z`는 터치(211,000) 대비 +10%를 호가단위로 정확히
> snap 한 지정가(`ORD_DVSN=00`, `ORD_UNPR=232500`)로 **접수까지 성공**했으나
> (`rt_cd=0`, ODNO `0000008686`) 잔고는 30초 창 안에서 움직이지 않았고, 약 18분 뒤
> 장외 재조회에서도 기준 보유량 그대로였다. 즉 CENSORED의 원인은 잔고 지연이 아니라
> **미체결**이었고, P-11은 실제 모의 주문 1건을 쓰고 측정값을 얻지 못했다.
> `--stock-order-type limit`으로 옛 형태를 재현할 수 있다(비교용).
>
> 시장가 경로는 시세 조회를 하지 않으므로 호가단위에 **의존하지 않는다**(§5.5) —
> `--price-offset-pct`와 snap은 지정가 경로 전용이다. 잔고 폴링 창은
> `--balance-timeout-s`(기본 120초)이며, 만료는 여전히 **CENSORED**로 남는다.
> 관측되지 않은 반영을 측정값으로 바꾸지 않는다. 어느 경우였는지는 아티팩트
> `measurements.fill_case`가 명시한다 — 체결+반영(`FILLED_AND_REFLECTED`)이거나,
> 구분 불가(`UNDETERMINED_NON_FILL_OR_LAG_BEYOND_WINDOW`, 미체결과 창 초과 지연이
> 잔고만으로는 동일하게 보임)이며 후자에는 무엇이 있으면 판별되는지가 함께 적힌다.

### 5.3 rate-limit 프로브(P-13) 특칙

- **점진 상승만**: `--start-rps`(1) → `--step-rps`(1)씩, 각 단계 `--hold-seconds`(3) 유지
- **즉시 중단**: 최초 429 / `EGW00201` 신호에서 램프 전체를 멈춘다. 한계 돌파 모드도,
  스로틀된 호출의 자동 재시도도 **없다**
- **상한 고정**: `--max-rps`(기본 25)를 넘지 않는다. 상한까지 신호가 없으면 결론은
  "한도는 시험 천장보다 **위**" 이며, **천장을 한도로 기록하지 않는다**
- **회복 측정은 단발 간격 호출**로만 (버스트 금지)
- `--endpoint-class`는 `query`만 구현돼 있다. `submit`/`cancel` 클래스는 주문을
  발생시키므로 **별도로 리뷰된 전용 실행**이 필요하다 (HIGH risk)
- 보고 규율: `highest_clean_rps`는 broker 한도의 **하한**, `throttled_at_rps`는
  **상한**이다. 점추정이 아니라 **구간**으로 기록한다

### 5.3.1 주문 계열 프로브의 호출 간격 강제 (`--pace-s`)

P-13이 측정한 구간(clean 하한 **1.0 rps** / 스로틀 상한 **2.0 rps**, `EGW00201`,
아티팩트 `P-13-20260729T063120Z`)은 주문 계열 프로브에도 그대로 적용된다. 이 계좌에서는
호가 조회 직후 주문 전송처럼 **두 호출을 연달아 보내는 것만으로 이미 clean 구간을 벗어난다.**

- **강제 지점**: `MockTradingClient`의 단일 전송 지점에서 `--pace-s`(기본 **1.1초**)
  간격을 **모든 호출 종류**(호가·주문·취소·정정·조회)에 적용한다. 기본값 1.1초는 추정이
  아니라 P-13이 측정한 clean 상한(1.0 rps) 바로 위 값이다.
- **왜 "예의"가 아니라 필수인가**: 한도를 넘긴 주문은 측정값을 흔드는 게 아니라
  **측정을 무효화한다.** 미적용 상태로 실행된 `P-5-20260729T235001Z`는 trial 0에서
  `초당 거래건수를 초과하였습니다`로 거부되어 `n=0` · `NOT_MEASURED`로 끝났다.
- **`--poll-ms`는 조용히 올림된다**: 페이싱 간격보다 작은 `--poll-ms`·`--gap-ms`는
  실제로 일어나지 않는다. 따라서 아티팩트의 `poll_granularity_ms`·`poll_interval_ms`·
  `gap_ms`는 요청값이 아니라 **실효값** `max(--poll-ms, --pace-s)`로 기록된다. 요청값을
  기록하면 §8.3의 가산 오차를 과소평가하게 되고, 그 방향의 오류가 곧 **fail-open**이다.
- **레이턴시 창은 오염되지 않는다**: 페이싱 sleep은 전송 **직전**에 끝나고 t0은 그
  이후에 찍힌다(`MockTradingClient.last_send_instant()`). P-5/P-8/P-11/P-FQP의 t0은
  모두 이 값을 쓰므로 페이싱 대기가 broker 레이턴시로 계상되지 않는다. 호출 앞에서
  `time.monotonic()`을 찍는 형태로 되돌리면 표본마다 약 `--pace-s`만큼 부풀려진다.
- **그래도 스로틀이 보이면 보고한다**: 페이싱을 적용한 실행에서 여전히
  `초당 거래건수를 초과` 또는 `EGW00201`이 나오면 **재시도하지 말고** §5.5에 따라
  보고한다. 측정된 한도와 관측이 불일치한다는 뜻이므로, 한도 가정 자체를 다시 세워야 한다
  (자동 재시도는 P-13 특칙과 동일하게 **없다**).
- **`--pace-s`를 낮추는 것**은 위 실패를 다시 여는 행위다. P-2에서 `--pace-s`보다 짧은
  gap을 시험해야 할 때만 의도적으로 내리고, 그 사실을 아티팩트 `note`에 남긴다.

### 5.4 실전 조회 절차 (N-16 · N-18 · P-BAL) — 분리 실행

1. **운영자 승인**을 먼저 받는다 (실전 자격증명 소비)
2. **별도 셸**에서 실전 자격증명을 export한다 (§2.2 경고)
3. N-16은 **야간 세션 18:00–05:00 KST** 안에서만 실행한다. 창 밖에서는 프로브가
   스스로 거부한다 (`--ignore-session-window`로 강행 시 아티팩트에 라벨 필수)
4. 두 프로브 모두 **GET + allowlist**로 구조적 조회 전용이다. 모듈에 주문 경로가
   존재하지 않는다
5. 실행 후 그 셸을 **종료**한다. 실전 자격증명이 남은 셸에서 모의 프로브를 돌리지 않는다
6. N-16 결과에 따른 `config/kis/tr_ids.yaml` 편입은 **별도 커밋**이다
7. **P-BAL(`--env real`)도 이 절차에 종속된다.** 야간 창 제약은 없고(주간 잔고 TR)
   대상별 자격증명 배선과 계좌 지문 대조가 추가로 필요하다 — **§5.6**

### 5.5 사고 시 대응

> **이 절은 모의투자 프로브 기준이다.** 실전 계좌에서 주문이 남거나 체결된 경우
> (=`P-R5`)는 대응이 다르고 더 급하다 — **§5.7.6**을 볼 것.

- **미체결 잔여**: 프로브는 `finally`에서 자기가 만든 주문을 취소하고, 실패하면
  ODNO를 찍고 `errors[]`에 남긴다. `CLEANUP FAILED`가 보이면 **HTS/MTS로 수동 취소**
- **P-11 포지션 잔존**: 프로브는 청산하지 않는다. 모의 계좌에서 수동 청산
- **`호가단위 오류`** (`모의투자 주문처리가 안되었습니다(호가단위 오류)`, `rt_cd=1`):
  지정가가 해당 종목의 호가단위 배수가 아니라는 뜻 — 주문이 아예 접수되지 않으므로
  그 trial은 열화가 아니라 **표본 0**이다(`P-5-20260730T000608Z.json`). 프로브의
  지정가는 선물은 `config/execution.yaml::futures_contract_spec`의
  `tick_size_points`(심볼 prefix로 해석: `A01`/`101`→full, `A05`→mini), 주식은
  broker가 응답한 호가단위(TR `FHKST01010100`의 `output.aspr_unit`)로 snap 되며,
  snap 방향은 항상 **터치 반대쪽**(resting은 미체결 유지, P-11은 체결 유지)이다.
  사용한 tick과 출처는 아티팩트 `measurements.limit_price_tick`에 남는다.
  이 거부가 다시 보이면 **가격을 손으로 조정해 재시도하지 말고 그대로 보고한다** —
  tick 출처(YAML 등록 누락 / broker 미응답)가 원인이므로 손댄 가격은 증거를 오염시킨다.
  주식에서 호가단위를 확정할 수 없으면 프로브는 `ProbeError`로 멈춘다. 단 **P-11의
  기본 경로(시장가)는 지정가를 보내지 않으므로 호가단위를 조회조차 하지 않는다** —
  이 거부에 걸리는 것은 `--stock-order-type limit`뿐이다. 시장가 실행의
  `measurements.limit_price_tick`은 `applicable: false`로 남아 tick 기계를 의도적으로
  우회했음을 기록한다(키를 비우지 않는다)
- **주문은 수락됐고 취소도 되는데 조회에서 영원히 안 보임** → 브로커 정합성 문제로
  결론짓기 전에 **ODNO 정규화를 먼저 의심한다.** 두 표면의 인코딩이 다르다:
  수락 응답은 `output.ODNO`를 **0 패딩**(`"0000000762"`)으로, `inquire-ccnl` 행은
  같은 주문을 **공백 패딩·선행 0 제거**(`"        762"`)로 돌려준다
  (`P-5-20260731T002112Z`). `.strip()` 문자열 비교는 `"762" == "0000000762"`를
  묻는 셈이라 **항상 거짓**이고, 그 결과는 30초 폴링 후 censored·`n=0`인데 **같은
  ODNO의 정리 취소는 성공**한다 — 이 조합이 곧 진단 지문이다. 현재는
  `odno_key()`가 양쪽을 런타임과 동일 규칙
  (`shared/execution/executor.py::_normalize_odno`)으로 정규화한다. 비교만
  정규화하며, 취소는 브로커가 수락한 형식인 **0 패딩 원문**을 그대로 보낸다.
  이 지문이 다시 보이면 폴링 창을 늘리지 말고 **정규화 경로를 확인**하라 —
  창 확대는 증상을 늦출 뿐이다
- **주문이 체결됐는데 잔고 폴링이 영원히 censored** (P-11) → 창을 늘리기 전에
  **측정 순서를 의심한다.** 지문: `fill_case`가 UNDETERMINED인데
  `baseline_holding_qty == final_holding_qty`이고 폴 수가 창을 다 소진했다
  (`P-11-20260731T015709Z`: baseline 1 / final 1 / 95 polls / 120 s). 원인은
  브로커 지연이 아니라 **잔고 baseline을 제출 후에 읽은 것**이다 — 시장가는 ms 내
  체결되므로 그 baseline에는 프로브 자신의 체결이 이미 들어 있고, `qty > base_qty`는
  창 길이와 무관하게 **영원히 참이 되지 않는다**. 같은 주문은 실제로 체결돼 있었다:
  읽기전용 주식일별주문체결조회(`VTTC0081R`, ODNO `0000018925`,
  `ord_dvsn_name=시장가`, `tot_ccld_qty=1`, `rmn_qty=0`, `cncl_yn=N`, 248,500,
  `ord_tmd=105710`)와 정확히 그 금액만큼의 예수금 변동이 이를 확정했다.
  현재 P-11은 (a) baseline을 **제출 전**에 읽고, (b) 폴링과 **독립적으로** 그
  체결조회를 1회 호출해 `fill_case`를 4상태로 판정한다 — 체결+반영 / 체결+창 내
  미반영(정직한 음성) / 미체결(측정 대상 없음 — censored가 아니라 **부재**) /
  조회 불가(UNDETERMINED, 무엇이 없는지 명시). 이 지문이 다시 보이면
  `--balance-timeout-s`를 늘리지 말고 **baseline이 제출 전에 읽히는지 확인**하라.
  덧붙여 폴 간격은 `--pace-s`로 하한되므로 첫 폴에서 이미 반영된 반영은
  `measurements.resolution_floor`가 **탐지 하한**으로 표시한다 — 그 값(~1100 ms)을
  측정된 지연으로 bound에 넣지 말 것(§8.3)
- **`SafetyViolation`**: 아티팩트를 쓰지 않고 exit 3. 관측이 일어나지 않았으므로
  기록할 것이 없다는 뜻이다 — 재시도하지 말고 **원인을 먼저 밝힌다**
- **exit code**: 0 정상 / 2 미지 프로브 / 3 안전 위반 / 4 선행조건 미충족 /
  5 실행 실패(**아티팩트는 남는다** — 조용한 실패를 "미실행"으로 오인하지 않기 위함)

### 5.6 P-BAL 실행 절차 (잔고 페이지네이션) — 대상 3종

#### 목적

측정 대상은 **잔고 조회의 페이지 경계**다. `shared/kis/client.py`는 잔고를
1페이지만 읽는다 — 주식은 빈 `CTX_AREA_FK100`/`NK100`을 보내고(`:931-932`), 선물은
빈 `CTX_AREA_FK200`/`NK200`을 보내며(`:1055-1056`), 어느 쪽도 응답의 연속조회 키를
읽지 않고 `tr_cont` 응답 헤더를 보지 않고 행 수를 세지 않으며 성공 경로에 로그가
없다. 올바른 walk는 **같은 파일에 이미 있다**(`:303-356` `fetch_invest_opinion`,
`tr_cont != "M"`까지 루프 — `:354`).

이것이 왜 위험한가: `services/trading/broker_verification.py`가 그 잔고를 소비하고
(`:78` 주식 / `:80` 선물), `remove_redis_only`가 켜진 경우(`:105`, 게이트
`:121-127`) 잔고에 없던 포지션을 `remove_position(reason="broker_absent")`로
**트래킹에서 제거**한다(`:187-190`). 읽기가 절단됐다면 페이지 경계 밖의 실보유
포지션은 "부재"와 구분되지 않는다. **이 인과는 현재 추론뿐이며 페이지 크기는 한 번도
측정된 적이 없다.** P-BAL이 그 하나를 측정한다.

#### 선행 조건

- **조회 전용**이다. `probes_balance.py`에는 주문 경로가 없고 POST/PUT/PATCH/DELETE
  리터럴조차 없다(§2.3 강제 5, AST 테스트로 강제). 그래도 `--confirm` 없이는 브로커에
  접촉하지 않는다 — 이 하네스의 모든 네트워크 프로브와 동일 규율이다.
- **`--env real`은 운영자 승인이 먼저다** (실전 자격증명 소비). §5.4의 분리-셸 규율이
  그대로 적용된다: 실전 자격증명을 export한 셸에서 모의 프로브를 돌리지 않고, 실행 후
  그 셸을 종료한다.
- **포지션을 실제로 보유한 계좌**여야 한다. 0행은 "단일 페이지"도 "위험 없음"도
  아니고 **아무것도 확립하지 않는다**(프로브가 명시 `skip`을 남긴다).
- 페이퍼 워커 정지는 **불필요**하다. 주문을 내지 않고 호출이 `--max-pages`회(기본 10)
  뿐이며 페이지 간 간격이 `--inter-page-s`(기본 1.1초, P-13 측정 clean 1.0 rps 바로
  위)로 하한된다. 그래도 `EGW00201`이 보이면 §5.5대로 **재시도하지 말고 보고**한다.
- **자산 교차 배선 금지.** `resolve_credentials`는 `KIS_STOCK_*` / `KIS_FUTURES_*`
  접두를 자산별로 읽으므로 정상 배선에서는 교차가 구조적으로 불가능하다. **단
  자산별 변수가 없고 legacy `KIS_APP_KEY`/`KIS_APP_SECRET`만 export된 셸에서는 폴백이
  두 자산에 동일 키를 공급한다**(`common.py:297-304`) — P-BAL 실행 시에는 반드시
  **자산별 변수를 export**하고 legacy 폴백에 의존하지 말 것.

#### 대상별 명령과 자격증명 배선

자격증명 census는 캠페인 README
(`docs/broker-profiles/evidence/2026-07-29-p02-t2-campaign/README.md` §wave-3 배선
검증 + 2026-07-31 세션)에서 확정된 것이다. **프로브는 자격증명 파일 경로를
하드코딩하지 않는다** — 아래 파일을 소싱해 환경에 올리는 것은 운영자의 단계다.

| # | 대상 | 명령 | 소싱할 파일 |
|---|---|---|---|
| 1 | **실전 주식** (중요한 대상) | `python -m tools.broker_probes.run P-BAL --asset stock --env real --confirm` | **`.env.real`** (Plan A, 2026-07-31 — 실전 주식 쌍 지문 `a43943c80cc3`, 운영자 확정. 종전 `.env.paper` 소싱은 런타임 파일과의 결합 때문에 폐기) |
| 2 | 모의 주식 | `python -m tools.broker_probes.run P-BAL --asset stock --env mock --confirm` | **`.env.mock`** (Plan A — 모의 주식 쌍, 계좌 `50187672-01`. 레포 밖 p11 사본은 rotate 전까지 백업으로만 보존) |
| 3 | 실전 선물 | `python -m tools.broker_probes.run P-BAL --asset futures --env real --confirm` | **`.env.real`**의 `KIS_FUTURES_*` (2026-07-29 발급된 실전 키, 계좌 지문 `00bcc5b3a87b`) |
| — | 모의 선물 | (실행해도 됨 — 자동 **SKIP**) | 없음. 브로커가 모의에서 선물 잔고를 서비스하지 않는다 (`client.py:1026` NOTE + 가드 `:1031-1033`). 오류가 아니라 스킵으로 남으며, **"위험 없음"으로 읽으면 안 된다** |

> **⚠ 실행 전 반드시 확인 — wave-4(2026-07-31)에서 해소된 항목.** 지문 대조
> 결과(캠페인 README §wave-4 census 갱신): **`.env`의 `KIS_STOCK_ACCOUNT_NO`는 모의
> 주식 계좌번호(`50187672-01`, 지문 `54e7f8a5d841`)와 동일**하다 — 이 런북 초판이
> 경고했던 혼동이 실재였다. 실전 주식 앱키 + 단일 파일 정합 계좌 쌍은
> **`.env.paper`**(계좌 지문 `a43943c80cc3`, 마스킹 `47******01`)이며 wave-4가 이
> 배선으로 실행했다. **운영자 확인 완료(2026-07-31 야간): `a43943c80cc3` = 의도한
> 실전 주식 계좌가 맞다** — 모의계좌 API가 일부 데이터를 제공하지 않아 실전 주식
> 계좌로 테스트해 온 것이 배경. 계좌 귀속 조건부 인용은 해제된다. 실행 후
> 아티팩트의 `credentials.account_masked` / `account_fingerprint` 대조 의무는
> 그대로다. (실전 도메인에 모의 앱키를 쓰면 trading 계열은 `EGW02004`로 거부되므로
> 그 방향의 오배선은 시끄럽게 실패한다. 반대로 **맞는 앱키 + 다른 계좌**는 조용히
> 성공하므로 지문 대조가 유일한 방어다.)

선택 인자:

- `--max-pages`(기본 10) — 상한. 여기서 멈추면 종료 원인이 **우리 캡**으로 기록되고
  총 행수는 보고되지 않는다.
- `--known-page-size` + `--known-page-size-source` — 이전 측정의 페이지 크기를
  들여올 때만. **출처 없이는 `ProbeError`로 거부**되며, 이번 실행에서 측정된 값이
  있으면 항상 측정값이 이긴다(불일치는 `page_size_disagreement`로 보고).
- `--record-raw-continuation-keys` — 연속조회 커서 원문을 아티팩트에 넣는다. 기본
  꺼짐(커서는 브로커 불투명 값이고 `redact()`는 그 필드명을 모른다). 기본 상태에서도
  키별 **지문**이 기록되므로 "이 키가 전진했는가"는 답할 수 있다.

#### 확립하는 것

1. **페이지 1 행 수** — 원시 행 수와, 런타임이 실제로 보게 되는 행 수
   (`hldg_qty > 0` 주식 `client.py:1002` / `cblc_qty > 0` 선물 `:1091`)를 **분리
   기록**한다. 페이지네이션은 원시 행 단위이지만 파괴적 소비자는 필터된 행만 본다.
2. **연속조회 거동** — 비어있지 않은 연속조회 키가 돌아왔는지, **어디서** 발견됐는지
   (`body:ctx_area_fk100` 등 실제 스펠링·위치를 기록 — 런타임이 이 키를 읽지 않으므로
   레포에 케이싱 증거가 없다), 그리고 `tr_cont` **응답 헤더** 값. 헤더는 이 모듈의
   `_get()`이 트랜스포트에서 직접 읽는다 — `common.http_json`은 응답 헤더를 버리므로
   그 헬퍼로는 이 질문에 답할 수 없다. `"M"`/`"F"`를 "더 있음"으로 해석하고
   (`client.py:354` + KIS 공식 `inquire_balance` 예제의 `tr_cont in ("M","F")` 재귀
   근거), **비어있지 않은 그 외 값은 브로커의 종료 신호**로 존중해 즉시 걷기를
   멈춘다(wave-4 실측: 실전·모의 주식 잔고가 마지막 페이지에서 `"D"` 반환 — 결함 #6,
   `af00ad22`). 헤더 부재("")는 아무것도 확립하지 않으며 키 기반 판단으로 폴백한다.
   모든 값은 여전히 페이지별 **축자 기록**된다.
3. **walk** — 페이지별 행 수와 **키별** 전진 여부. 두 키를 **매 페이지 각각** 기록한다
   — 이전 캠페인에서 두 키 중 **하나만** 움직인 사례가 있었고, boolean 하나로는 그것이
   사라진다. 한쪽만 전진한 페이지는 `continuation_key_asymmetry`에 모인다.
4. **종료 원인** — `BROKER_END_OF_SET` / `OUR_MAX_PAGES_CAP` / `ERROR` 중 하나로
   **명시**. 이 구분이 프로브의 요점이다: P-5b는 우리 캡에서 멈춰 총 행수를 미확립으로
   남겨야 했다. **캡으로 끝난 walk는 총 행수를 절대 보고하지 않는다** — 하한만 남는다.
5. **truncation 위험 3값 판정** (`measurements.truncation_risk.verdict`):
   `TRUNCATION_RISK_DEMONSTRATED`(관측 행수가 페이지 크기를 초과 — 인과가 추론에서
   실증으로 이동) / `TRUNCATION_RISK_NOT_DEMONSTRATED`(페이지 크기가 알려져 있고
   **브로커가** end-of-set을 알린 지점이 그 아래) / `TRUNCATION_RISK_UNESTABLISHED`.
   판정은 관측에서 **계산**되며 자기신고가 아니다.

#### 확립하지 **않는** 것

- **소액 계좌에서는 페이지 크기를 확립할 수 없다.** 8행 1페이지는 페이지 크기 ≥ 8인
  **모든** 값과 정합한다. 아티팩트는 이 경우 `page_size: null` ·
  `page_size_lower_bound: 8` · `verdict: TRUNCATION_RISK_UNESTABLISHED`로 남는다.
  이것을 "페이지 크기 = 8"이나 "절단 위험 없음"으로 옮겨 적는 것은 **§8.4 위반**이다.
- **`NOT_DEMONSTRATED`는 코드의 속성이 아니다.** 그것은 *이 계좌의 현재 보유량*에 대한
  경계이고 포지션이 하나 열리는 순간 만료된다. `client.py:931-932`의 결함은 그대로다.
- **우리 캡에서 멈춘 walk는 총 보유량을 확립하지 않는다.** "지금까지 본 행수가 페이지
  크기보다 적다"는 "보유량이 적다"의 증거가 **아니다** — 그 방향의 결론이 곧
  fail-open이며 프로브는 그 조합을 `UNESTABLISHED`로 강제한다.
- **파괴적 분기를 바꿀 근거가 되지 않는다.** `remove_redis_only`
  (`broker_verification.py:105`·`:187-190`)는 이 아티팩트만으로 손대지 않는다.
  `verdict: DEMONSTRATED`가 나왔다면 그것은 **수정 근거의 시작**이고, 수정 자체는
  `client.py`의 continuation walk 부재를 고치는 별도 변경이다.
- **MOCK 관측의 REAL 외삽 금지.** 모의 주식 페이지 크기는 실전 페이지 크기에 대해
  아무것도 말하지 않는다(ADR-002-004 §13.14 / §6.2 마지막 항목).
- **거부된 호출은 아무것도 확립하지 않는다.** `rt_cd != "0"`이면 종료 원인은 `ERROR`이고
  판정은 `UNESTABLISHED`다.

#### 아티팩트 처리

- 경로·`artifact_id` 규칙과 `UNAPPROVED_CANDIDATE` 규율은 §6.1과 동일하다.
- **인용 전 §6.2 체크리스트 전건**, 특히 `environment`가 `--env`와 일치하는지
  (P-BAL은 spec 값 대신 실제 접촉 환경을 기록한다) 와 `credentials.account_fingerprint`
  대조(위 ⚠ 항목).
- `results/`는 gitignored이므로 §6.3대로 **승인 패키지로 복사**한 뒤 `evidence_refs`에
  `artifact_id` + 보존 위치를 함께 적는다.
- 기입면은 §4.3의 `capabilities.position_balance_margin.evidence_refs`(+ `.status`)이며
  전용 pagination 슬롯은 **부재**다(§9.4). 값 승격은 자동이 아니다(§6.4).

---

### 5.7 ⚠⚠ P-R5 실행 절차 — **실전 계좌 · 실자금 주문** (2단계 필수)

> **이 절은 이 런북에서 유일하게 실자금이 걸린 절차다.** 다른 모든 주문 프로브는
> `assert_mock_host()`로 모의투자에 구조적으로 묶여 있고, 다른 모든 실전 프로브는
> GET + allowlist로 조회에만 묶여 있다. **P-R5는 둘 다 아니다.**
> 읽지 않고 실행하지 말 것.

> **⚠⚠ 미해소 불일치 — 실전 선물 계좌 지문. P-R5-PRE 실행 전 운영자 확인 필수.**
>
> 이 계좌의 지문에 대해 리포 안에 **서로 다른 두 값이 살아 있고, 문서만으로는 어느
> 쪽이 옳은지 판정할 수 없다.** 해소는 운영자의 실계좌 확인 사항이다.
>
> | 값 | 좌표 | 어떤 종류의 표면에서 왔는가 |
> |---|---|---|
> | `00bcc5b3a87b` | 본 런북 5곳(`:538` §5.6 소싱표 · `:655` 아래 조건 3 · `:733`/`:774` 커맨드 예시 · `:751` 아티팩트 필드) + 실행 아티팩트(`N-16-20260729T132547Z.json:40` 등) + INSTANCE draft(`KIS-BROKER-CAPABILITY-PROFILE-draft.yaml` — REAL_PROD 문서의 N-16 아티팩트 등재 `account_fingerprint` 2곳; 이 파일은 행번호 드리프트가 잦아 필드명으로 인용한다) + 캠페인 README 2026-07-31 Plan A census 4지문(`README.md:475`) | **프로브 실행 산출**(아티팩트 `credentials.account_fingerprint`)과 그 전재 |
> | `8304d859b87f` | 캠페인 README `:575`(2026-08-04 운영자 결정 기록, "`.env.real` 배선 일치 2026-08-04 재검증") | **운영자 문언**의 전재 |
> | `39a004459922` | 캠페인 README `2026-09-11-p02-t3-campaign/README.md:124-125`(2026-09-23 19:13 운영자 키 교체 기록 — **모의 선물** 앱키) | **운영자 문언**의 전재. 2026-10-08 `secret_fingerprint` 로 `.env.mock` 에서 재계산해 일치 확인 |
> | ⛔ `cf6e5f9480ad` | PR #881 README §4.3 초판(2026-10-08) — **철회됨** | **어떤 키의 지문도 아니다.** dotenv 값의 **단일 인용부호를 벗기지 않은** 즉석 one-liner 가 `'<앱키>'`(38자)를 해시한 산물이다. 올바른 값은 위 `39a004459922`(36자). 교훈: 지문은 **커밋된 `secret_fingerprint`** 로만 만들고, 벡터 테스트로 방법을 고정한다(`test_secret_fingerprint_pins_its_method_with_a_known_vector`) |
>
> **출현 빈도는 정확성의 근거가 아니다** — 위 표는 어느 값이 옳은지 말하지 않는다.
> 참고로 as-of 실측: HEAD `670aef6a` 기준 `8304d859b87f`는 리포 전역 **1회**(README `:575`)였고,
> 현재 워킹트리에는 병렬 레인이 추가한 **양기록**이 더 있다(draft YAML `fingerprint_note` — 두 지문을
> 나란히 적고 "**두 지문의 계좌 동일성은 판정하지 않는다**"고 명시 · README `:724` 동일 취지).
> **이 카운트는 커밋 시점마다 달라진다. 인용 전 직접 재실측할 것** — 위 숫자를 census로 굳히지 말 것.
>
> **규율**: 위 5곳의 `00bcc5b3a87b` 본문은 *당시-기록*이므로 재작성하지 않는다.
> `P-R5-PRE`를 실행할 때 `--expect-account-fingerprint`에 넣을 값은 **런북 예시를
> 복사하지 말고 운영자가 그날 확인한 값**을 쓴다. 불일치하면 프로브가
> `ABORT_ACCOUNT_FINGERPRINT_MISMATCH`(`tools/broker_probes/probes_real_order.py:321`)로
> 스스로 중단하며, **그 중단은 오류가 아니라 이 불일치가 아직 살아 있다는 신호다** —
> 플래그 값을 바꿔가며 재시도하지 말고 운영자에게 되돌린다.

#### 5.7.0 절대 선행 조건 (하나라도 미충족 → 실행 금지)

| # | 조건 | 확인 방법 |
|---|---|---|
| 1 | **실전 라이브 선물 매매가 무장 해제 상태** | `config/futures_live.yaml::enabled == false` **그리고** Redis `futures:live:suspended` 상태 확인. 아래 ⚠ 참조 |
| 2 | **소싱할 env 파일 = `.env.real`** (`KIS_FUTURES_*`가 실전 키; Plan A 이전 문서는 `.env.paper`라 했으나 2026-07-31 분리됨) | §wave-3 census + Plan A: 실전 선물 앱키는 `.env.real`(원본은 `.env.paper`)의 `KIS_FUTURES_*`에 있다. `.env`/`.env.mock`의 선물 키는 **모의**다 — 모의 키로 실행하면 `EGW02004`로 거부되고 실주문은 나가지 않지만, 그것은 **운이지 설계가 아니다** |
| 3 | **계좌 지문 `00bcc5b3a87b`** (신규 실전 선물 계좌) | `--expect-account-fingerprint 00bcc5b3a87b`. 지문은 프로브가 스스로 추론하지 않는다 — 플래그로 주지 않으면 거부한다 |
| 4 | **포지션이 완전히 비어 있다** — 단 **"자금이 있다"는 정책상 충족 불가**(2026-08-03 갱신) | **비어 있음**: 1단계가 라이브로 판정한다(`assert_flat_account`). 이 계좌의 초기 접촉은 빈 잔고를 돌려준 야간 GET 1회였다. **자금**: 무증거금 운영자 지시(`CLAUDE.md:36`)로 이 실전 선물 계좌에는 증거금을 **의도적으로 넣지 않는다.** 1단계는 주문가능금액이 0이면 `ABORT_ORDER_AVAILABLE_ZERO_OR_UNREADABLE`을 내고 코드가 그것을 **terminal verdict**로 명시한다(`tools/broker_probes/probes_real_order.py:324` 상수 정의 · `:616-626` 발화부, 커밋 `7389f727`) — "입금 대기" 상태가 아니다. ⇒ **이 조건은 실행 전제가 아니라, 2단계(실주문)가 정책상 영구 도달 불가임의 근거다.** 금액이 *판독 불가*(genuine zero가 아님)일 때만 배선을 고쳐 1단계를 재실행한다 |
| 5 | **선물 정규장 08:45–15:45 KST, 종료까지 ≥30분** | 1단계가 판정한다. **강행 플래그는 없다**(§5.4의 `--ignore-session-window`는 조회 전용 개념이다) |
| 6 | **1단계 아티팩트를 사람이 읽고 승인** | §5.7.3 |

> ⚠ **이 프로브는 런타임의 live-mode 가드를 우회한다.** `shared/execution/live_mode_guard.py`가
> 읽는 `config/futures_live.yaml::enabled`와 Redis `futures:live:suspended`는
> **트레이딩 런타임 내부의 게이트**다. P-R5는 런타임 밖의 도구이므로 그 게이트를
> 통과하지 않는다. 프로브는 방어적으로 `assert_no_live_futures_config()`를 호출해
> `enabled: true`면 스스로 거부하지만, **Redis 플래그는 보지 않는다.**
> 따라서 **라이브 선물이 무장된 상태에서 이 프로브를 실행하면 한 계좌에 주문 소스가
> 둘이 된다** — 프로브가 낸 주문을 런타임이 자기 것으로 오인하거나, 런타임의 포지션을
> 프로브의 "포지션 없음" 전제가 깨뜨린다. 무장 상태 확인은 **운영자의 책임**이다.

#### 5.7.1 자본 노출 계산 (실행 전에 직접 계산할 것)

`--max-notional-krw`에 넣을 값은 아래 산식으로 **직접 계산**한다. 기본값은 없다 —
기본값이 있는 상한은 아무도 선택하지 않은 상한이다.

```text
1 trial 명목금액 = max(터치, 지정가) × multiplier_krw_per_point × 수량

mini (kospi200_mini, config/execution.yaml:271-276):
  multiplier_krw_per_point = 50,000
  tick_size_points         = 0.02       (tick_value_krw = 1,000)
  symbol_prefix            = "A05"

KOSPI200 ≈ 350.00 포인트를 대표값으로 두면 (repo 픽스처 기준,
tests/unit/collector/test_krx_daily_futures.py:124 계열):

  명목금액 = 350.00 × 50,000 × 1 = 17,500,000 KRW   ← 체결 시 노출되는 계약가치
  1틱 역행  = 0.02 × 50,000       =      1,000 KRW   ← 체결 후 1틱 불리하게 움직일 때
  5% 이격 지정가 = 350.00 × 0.95  =     332.50 포인트 (0.02의 배수 — 그대로 유효)

full (kospi200_full) 은 multiplier 250,000 = mini의 5배:
  명목금액 = 350.00 × 250,000 × 1 = 87,500,000 KRW
  → 그래서 프로브는 **등록된 최소 승수 계약만** 허용하고, full 심볼을 주면
    ABORT_NOT_SMALLEST_REGISTERED_CONTRACT로 거부한다.
```

- **실제 노출은 "체결되면"에만 발생한다.** 프로브는 터치에서 **5% 떨어진 미체결
  지정가**를 내고 측정 직후 취소한다. 5% 역행은 KOSPI200에서 서킷브레이커가 먼저
  걸리는 크기다. 그래도 **0이 아니다** — 그래서 체결은 데이터가 아니라 **안전 사건**으로
  취급되고 즉시 전체 중단이다.
- **동시 노출은 구조적으로 1계약이다**: 다음 주문은 이전 주문의 취소가 **검증된 뒤에만**
  계획된다. `--max-cumulative-notional-krw`가 제한하는 것은 **누적 회전액**이며
  동시 노출이 아니다(아티팩트가 이 구분을 명시한다).
- **증거금은 명목금액이 아니다.** 위 값은 계약가치이고, 실제로 묶이는 증거금은 그보다
  훨씬 작다. `--max-notional-krw`는 **계약가치 상한**으로 세우고, 증거금 여력 판정은
  1단계의 `order_available`(`ord_psbl_tota`)과 `order_available_quantity`
  (`ord_psbl_qty`)를 보고 운영자가 한다.
- 실행 직전 **1단계 아티팩트의 `resting_plan.notional_krw`를 그대로 읽어** 상한을
  정하는 것이 가장 정확하다. 위 350.00은 대표값이지 그날의 터치가 아니다.

#### 5.7.2 5중 게이트 (하나라도 없으면 주문은 나가지 않는다)

1. `--confirm` — 캠페인 공통 게이트
2. `--i-understand-this-places-real-orders` — **이 프로브 전용, 축약 불가**.
   argparse의 접두어 축약이 이 파서에서 **끈다**(`allow_abbrev = False`), 그래서
   `--i-understand`는 `unrecognized arguments`로 실패한다. 근육기억으로 `--confirm`만
   치면 dry-run으로 떨어진다
3. `--expect-account-fingerprint <hex>` — 불일치 시 중단
4. `--max-notional-krw <krw>` — 기본값 없음, 없으면 중단
5. `--stage1-artifact <path>` — 신선한(기본 30분, 하드 상한 1시간) `READY_FOR_STAGE_2`
   1단계 아티팩트. **2단계는 그 파일을 신뢰하지 않고 모든 단정을 라이브로 다시 취한다**

추가 하드 상한(플래그로 **올릴 수 없다**): `--quantity` 1 · `--samples` ≤ 10 ·
`--order-class-ramp-attempts` ≤ 4 · `--cancel-retry-attempts` ≤ 5 ·
`--stage1-max-age-s` ≤ 3600 · `--max-pages` ≤ 10.

#### 5.7.3 실행 — 1단계 (GET 전용, 위험 0). **먼저 이것만 돌리고 읽는다**

```bash
# 실전 자격증명 전용 셸에서
set -a; . ./.env.real; set +a           # KIS_FUTURES_* = 실전 선물 키 (Plan A, 2026-07-31)

python -m tools.broker_probes.run P-R5-PRE \
  --symbol A05609 \
  --expect-account-fingerprint 00bcc5b3a87b \
  --token-cache-dir ~/.cache/kis-probes/real-futures \
  --confirm
```

`--symbol`은 그날의 **mini 근월물 코드**로 바꾼다(prefix `A05`). full(`A01`/`101`)을
주면 프로브가 거부한다. 근월물 확인은 Redis DB1 `futures:contract:latest`의
`front_symbol`(P5 컨트랙트 read-model, calendar 소스)이 가장 빠르다 — 위 예시의
`A05609`를 그대로 쓰지 말 것(작성 시점에도 그것은 **차월물**이었다. 2026-07-31 기준
front=`A05608` 만기 08-13).

**2단계가 정당해지기 위해 1단계 아티팩트가 보여야 하는 것 — 전건:**

| 필드 | 요구 값 | 왜 |
|---|---|---|
| `measurements.preflight_verdict` | **정확히** `READY_FOR_STAGE_2` | 다른 어떤 문자열도 2단계가 거부한다 |
| `errors` | `[]` | 하나라도 있으면 2단계가 거부한다 |
| `mode` / `environment` | `live` / `REAL_PROD` | dry-run은 계좌에 대해 아무것도 관측하지 않았다 |
| `credentials.account_fingerprint` | `00bcc5b3a87b` | 원 계좌번호는 아티팩트에 **절대** 들어가지 않는다 |
| `credentials.app_key_fingerprint` | 12자 hex | 2026-10-08 신설(`common.py::secret_fingerprint`). **모든 프로브**의 아티팩트에 들어간다 — `describe()` 가 공유 표면이다. 앱키 자체는 들어가지 않고 `sha256(앱키)[:12]` 만. 빈 키는 `""` (없는 키의 지문은 팬텀). 용도는 「이 프로브의 키가 상주 paper 세션의 키와 같은가」를 **증거만으로** 재확인하는 것(설계 §4.2 선행조건) |
| `measurements.trading_tr_reachable.rt_cd` | `"0"` | **실전 trading TR이 응답했다는 증거**. 시세 TR 성공은 이 증거가 아니다 — 실전 도메인은 모의 앱키의 시세 TR에도 정상 응답한다(캠페인 wave-3 부수 관측) |
| `measurements.order_available.order_available_krw` | 0보다 큼 | 0이거나 읽히지 않으면 1단계가 중단한다 |
| `measurements.positions.held_rows` | `[]` | 포지션이 있으면 체결 귀속이 불가능해진다 |
| `measurements.preexisting_open_orders.row_count` | `0` | 당일 주문 이력이 있으면 취소 검증과 체결 귀속이 무너진다 |
| `measurements.contract.resolved_multiplier_krw_per_point` | 등록 최소값(현재 50,000) | 최소 계약만 허용. `multiplier_ratio_to_largest`가 `50000/250000`로 기록된다 |
| `measurements.tick_corroboration.corroborated` | `true` | 선물 시세 TR은 **호가단위를 응답하지 않는다** — 그래서 틱은 레지스트리에서 오고, broker가 호가한 값들이 그 틱의 배수인지로 **교차검증**한다. `false`면 레지스트리가 반증된 것이므로 실행 금지 |
| `measurements.resting_plan` | `distance_pct_from_touch` ≥ `min_distance_pct_required`, `resting_price`가 `daily_band` 안 | 2단계가 쓸 가격이 미리 검증된 상태로 기록된다 |
| `measurements.market_session.open` | `true`, `seconds_remaining` ≥ 1800 | 종료 후에는 취소가 수락되지 않는다 |

> **1단계는 하루 한 번만 깨끗하게 돈다.** `preexisting_open_orders`가 **당일 주문 행이
> 하나라도 있으면 중단**하므로, 2단계를 한 번 돌린 뒤 같은 날 1단계를 다시 돌리면
> 반드시 중단된다. 이것은 결함이 아니라 의도다 — 조회 행 스키마에는 취소 가능 여부를
> 알려주는 상태 필드가 없어서(2026-07-31 의미론 #2: `qty>0`인 6행 중 5행이 취소 거부,
> 취소 가능 0건) "남아 있는 주문"과 "끝난 주문"을 행만 보고 구분할 방법이 없다.
> 실자금 프로브에서 그 모호성은 중단 사유다. **하루 1 세션**으로 계획할 것.

#### 5.7.4 실행 — 2단계 (실주문). 1단계를 읽고 승인한 **뒤에만**

```bash
# 같은 셸, 1단계 직후 (아티팩트 신선도 기본 30분)
python -m tools.broker_probes.run P-R5 \
  --symbol A05609 \
  --expect-account-fingerprint 00bcc5b3a87b \
  --stage1-artifact tools/broker_probes/results/P-R5-PRE-<STAMP>Z.json \
  --max-notional-krw 20000000 \
  --samples 3 \
  --order-class-ramp-attempts 2 \
  --token-cache-dir ~/.cache/kis-probes/real-futures \
  --confirm \
  --i-understand-this-places-real-orders
```

- `--max-notional-krw 20000000`은 §5.7.1의 17,500,000에 약간의 헤드룸을 둔 값이다.
  **그날의 터치로 다시 계산할 것** — 지수가 크게 오르면 이 값이 먼저 걸려 중단된다
  (그것이 올바른 방향의 실패다).
- **dry-run으로 형태만 먼저 볼 수 있다**: 위 명령에서 `--confirm`과
  `--i-understand-this-places-real-orders`를 빼면 소켓을 열지 않고 라이브 모드가
  요구하는 것들을 출력한다.
- 실행 중 나가는 주문은 **매 trial: 시세 1 → 주문 1 → 가시성 폴 n → 취소 1 → 취소 검증
  조회 1**이며, 모든 호출이 `--pace-s`(기본 1.1s)로 간격이 강제된다.

#### 5.7.5 산출물과 정직성 규율

- `B_broker_query_consistency_candidate_real` — 모의 P-5와 **동일한 계산**(t0 = pacer가
  전송을 릴리스한 순간, t1 = 우리 ODNO가 조회에 처음 보인 순간, 양쪽 ODNO를
  `odno_key()`로 정규화). 그래서 두 환경의 숫자가 비교 가능하다.
- **`candidate_only`이고 소표본이다.** 표본 적정성은 Bounds-Approver의 판단이며
  프로브의 것이 아니다. n이 작은 것은 설계이지 결함이 아니다 — 표본 1개가 실노출 1건이다.
- **환경 간 상속 금지는 양방향이다.** 이 아티팩트의 값은 `REAL_PROD` 관측이며 모의
  선언면에 쓰면 안 되고, 모의 캠페인의 값을 여기에 써도 안 된다. 아티팩트의
  `measurements.scope_and_transfer`가 이를 명시한다.
- `order_class_rate_observation` — **submit 클래스만**. 램프는 submit 간격만 좁히고
  취소는 항상 정상 페이싱으로 낸다(스로틀된 취소가 곧 주문 잔존이므로). 따라서
  **submit 값을 cancel 클래스로 외삽하지 말 것** — P-13의 query 값을 주문 클래스로
  외삽하지 말라는 규칙(§5.3, 2026-07-31 의미론 #3)과 같은 이유다. 산출은 **구간**이며
  점추정이 아니고 승인값이 아니다.
- `real_page_size` — `walk_terminated_by_our_max_pages`가 `true`면 **총 행수는 미확립**이다
  (브로커가 끝을 알린 게 아니라 우리가 멈췄다). 모의의 15행/페이지는 모의 관측이며
  여기에 상속되지 않는다.
- `futures_fill_check_timeout_seconds` 는 **이 프로브가 바꾸지 않는다.**
  아티팩트의 `runtime_calibration_target`이 측정값과 함께 그 사실을 적는다 — 값 변경은
  별도로 리뷰되는 커밋이고, 어떤 값이어야 하는지는 런타임 체결 정책의 결정이지
  프로브가 내놓는 숫자가 아니다.
- **중단(ABORT)도 결과다.** 중단된 실행은 빈 파일이 아니라 `measurements.verdict`에
  `ABORT_*` 이름과 `errors[]`에 사유를 담은 아티팩트를 남긴다. `errors`가 비지 않으므로
  `provenance_class`는 자동으로 `NOT_MEASURED`가 되고, 그 실행의 어떤 숫자도 인용
  대상이 아니다. 중단 자체는 보존되는 증거다.

#### 5.7.6 사고 대응 — **취소 실패 / 체결 발생**

**즉시 확인**: 프로브는 `errors[]`와 stderr에 ODNO를 찍는다. 다음 두 문자열을 찾는다.

- `ABORT_CANCEL_FAILED_ORDER_MAY_BE_RESTING` 또는 `⚠ UNRESOLVED REAL ORDERS: <ODNO>`
  → **실전 계좌에 주문이 남아 있을 수 있다.**
  1. **재시도하지 말 것.** 프로브는 이미 bounded retry(기본 3회, 하드 상한 5회)를
     소진하고 나머지 trial을 **전부 포기**했다. 같은 프로브를 다시 돌리는 것은
     주문 소스를 하나 더 만드는 일이다.
  2. **HTS/MTS로 해당 ODNO를 수동 취소한다.** 브로커의 취소 응답만이 취소 가능 여부의
     권위다(2026-07-31 의미론 #2) — 조회 화면의 잔량 숫자로 판단하지 말 것.
  3. 취소가 안 되면 **이미 체결된 것**이므로 아래 체결 절차로 넘어간다.
  4. 처리 결과를 아티팩트 옆에 기록한다. `errors[]`는 지우지 않는다.
- `ABORT_FILL_DETECTED`
  → **체결됐다. 계좌에 포지션이 있다.**
  1. 프로브는 그 지점에서 **더 이상 주문을 내지 않고** 멈췄다. 이것이 설계다.
  2. **수동 청산한다.** 프로브는 청산 기능을 갖고 있지 않다(청산은 다른 능력이고
     다른 안전 논거가 필요하다).
  3. 아티팩트의 `errors[]`에 체결 행(`tot_ccld_qty`·`qty`·`avg_idx`·`odno`)이 축자로
     남아 있다. 그것을 그대로 보고한다.
  4. **왜 체결됐는지 규명하기 전에 재실행 금지.** 터치에서 5% 떨어진 지정가가 체결됐다면
     이격 계산·틱·가격제한폭 중 하나에 대한 우리 이해가 틀렸다는 뜻이다.
- `ABORT_FILL_STATE_UNKNOWN`
  → 우리 주문 행에서 체결수량 필드를 **읽을 수 없었다**. 실자금에서 "모르겠다"는
  "체결 안 됐다"로 접히지 않는다. 계좌를 직접 확인하고 행을 축자로 보고한다.
- `SafetyViolation` (exit 3, 아티팩트 없음)
  → 하네스 오용이다(권한 플래그 누락 / 잘못된 호스트 / 모의 TR). 관측이 일어나지
  않았으므로 기록할 것이 없다. 재시도 전에 **원인을 밝힌다**.

**세션 종료 시 운영자 체크리스트**: ① 계좌 포지션 0 확인 ② 당일 잔존 주문 0 확인
③ 실전 자격증명 셸 **종료**(§5.4 규칙 5 — 실전 자격증명이 남은 셸에서 모의 프로브를
돌리지 않는다) ④ 아티팩트를 §6.3대로 승인 패키지로 복사.

---

### 5.8 P-CA 실행 절차 (corporate-action 반영 지연) — GET 전용·operator t0

#### 목적

측정 대상은 CA(기업행위)가 **경제적으로 실효된 시점**(ADR §8 7-시각 중 하나)부터
**broker가 잔고에 반영하기까지의 지연**이다. N-19
(`docs/plans/2026-09-10-tos-p02-n19-ca-spec-collation.md`)가 문서 대조로 확립한 것:
KIS는 12개 예탁원정보(ksdinfo) GET TR로 CA **일정**을 노출하지만(§2.1
VERIFIED/E1), 그 일정이 잔고·포지션에 **언제** 반영되는지는 어느 TR도 서술하지
않는다(§2.2 UNKNOWN). 따라서 P-CA는 `hldg_qty`(수량)·`dnca_tot_amt`(예수금총금액 —
현금)를 폴링해 그 반영을 **간접 관측**한다.

#### 선행 조건

- **N-19 선착지 완료.** CA-API 존부는 VERIFIED(E1)이나 모의(VTS) 처리 여부는
  UNKNOWN — `--reference-check`가 그 1차 관측이다.
- **대상 종목 선행 보유.** baseline `hldg_qty <= 0`이면 프로브는 폴링 없이
  즉시 `skip`한다(P-BAL 문형) — 모의는 KIS 모의투자 주문 산물, 실전은 기존
  실주식 보유.
- **선물 제외.** `--asset futures`는 `ProbeError`로 즉시 거부된다(모의 선물잔고
  미지원 `shared/kis/client.py:1031` NOTE·가드 `:1047`, 실선물 무증거금 —
  CLAUDE.md Non-Negotiable Rules).
- **READ-ONLY.** `probes_ca.py`에는 주문 경로가 없고 GET 외 HTTP 메서드
  리터럴조차 없다(AST 테스트로 강제, P-BAL과 동일 규율).
- **관측 창 동안 계좌 정적 유지(operator attest).** 감지는 `hldg_qty`/`dnca_tot_amt`
  의 **계좌 단위** 최초 변화이므로 CA 와 무관한 주문·입출금·타 CA 가 같은 창에
  겹치면 그 변화가 leg 의 latency 로 잡힌다. 창 동안 해당 계좌에 다른 활동이 없어야
  하며, 각 leg 행은 `attribution: UNVERIFIED_ACCOUNT_LEVEL_CHANGE` 와 아티팩트
  `observations.attribution_caveat` 로 이 한계를 명시한다(리뷰 F3).
- **operator가 관련 7-시각을 미리 확보**해 둔다(N-19 참조원 또는 외부 CA
  캘린더) — in-repo CA 캘린더는 부재하므로 `--ex-time`/`--effective-time`/
  `--payable-time`을 ISO-8601 KST(`YYYY-MM-DDTHH:MM:SS+09:00`)로 직접 공급한다.

#### 절차

1. `--confirm` 없이 실행해 dry-run 배너와 `would_send`를 확인한다(네트워크 0건).
2. 베이스라인 잔고 스냅샷 1회(GET) — `hldg_qty`·`dnca_tot_amt` 기록. 보유 0이면
   여기서 종료(`skip`).
3. `--reference-check` 지정 시, `--event-class`에 대응하는 ksdinfo TR을 폴링
   전 1회 GET해 `observations.reference_dates`에 원문을 기록한다. 모의에서
   오류/거부면 `observations.mock_reference_support`에
   `UNSUPPORTED_OR_ERROR:<rt_cd/msg>`를 남긴다 — 이것이 N-19 §3이 요구한 1차
   MOCK feasibility 관측이다.
   `--reference-rows-from <아티팩트>`를 주면 **GET 없이** 그 아티팩트의
   `reference_dates`·`reference_window`·`mock_reference_support`를 축자로
   물려받는다(출처는 `observations.reference_rows_provenance`). 러너가
   폴링 전에 지급일 대조용으로 이미 같은 GET을 했을 때 쓰는 경로이고,
   **아티팩트에 남는 관측 키는 동일하다**(#830 · #831 round 2 F5).
   `--reference-only`는 이 GET **만** 하고 끝낸다 — 잔고 호출·보유 요구·폴링
   없음, 미래 t0 허용, leg는 `REFERENCE_ONLY`로 명시 skip.
4. 추적할 leg가 하나도 없으면(7-시각 전부 미공급) `skip`하고 폴링하지 않는다.
5. operator 프롬프트(`[Enter when the first relevant time has passed]`, P-EXT
   문형) — 관련 시각이 지난 뒤 Enter.
6. `--poll-ms`(하한 `--pace-s`)로 잔고를 폴링한다. `hldg_qty` 최초 변화 =
   수량 leg 감지(t0 = `--event-class cash_dividend`면 `ex_time`, 그 외는
   `effective_time`). `dnca_tot_amt` 최초 변화 = 현금 leg 감지(t0 =
   `payable_time`). `--window-s` 만료 시 미감지 leg는 **`CENSORED`**로
   기록되며 값(0 포함)을 절대 쓰지 않는다.
7. `measurements.class_leg_table`(class×leg 표, OBSERVED/CENSORED)이 유일한
   집계다 — `B_non_trade_event_detect`/`_reconcile` 단일 스칼라는 **절대
   쓰지 않는다**(estimand 미정의, 설계 문서 §11).

#### CENSORED 의미론

leg가 창 안에서 관측되지 않았다는 것은 지연이 0이라는 증거가 **아니다**
(VP-002:772 "관측 0건 ≠ 0"). `class_leg_table`의 해당 행은 `status: "CENSORED"`
+ `window_s`만 담고 `latency_ms`를 쓰지 않는다.

#### 아티팩트 처리

경로·`artifact_id`·`UNAPPROVED_CANDIDATE` 규율은 §6.1과 동일하다. 기입면은
§5.1/§5.2 정의서와 동일하게 `capabilities.corporate_actions.evidence_refs`
(+ `.status`) — 전용 수치 슬롯은 없다(§6). 값 확립(`value_ms`)은 이 프로브
단독으로는 불가하며 N-19 문서 모델 + Bounds-Approver 판단이 함께 필요하다
(설계 문서 §7 연언 요건).

---

### 5.9 P-VL 실행 절차 (venue 가격제한폭 의미론) — GET 전용·모의 전용

#### 목적

CP-3 결정 9 는 `max_quantity` 의 **1차 출처를 KRX 규정 문서**로 삼았다(파생상품시장
업무규정 제71조 → 시행세칙 제61조제1항 → 별표 17의2 제1호). 이 프로브는 그 결정의
**보강**이고, 규정값을 주지도 확인하지도 않는다.

설계: `docs/plans/2026-10-08-tos-cp3-venue-limit-source-and-probe-design.md`
**v2**(PR #879 head `de3c7e98`) §2.0(어느 상품의 별표 행인가) · §4(레그) · §5(판정).
규정값의 1차 증거는 같은 PR 의
`docs/broker-profiles/evidence/2026-10-08-krx-venue-limits/` 파싱 텍스트이고,
프로브의 상수마다 그 파일의 **행 범위**를 인용한다 — 미니 행과 전체 행은 **다른 행
범위**다(v1 의 2,000 은 전체 행을 미니 상품에 붙인 오독이었다).

#### 선행 조건

1. **`--symbol` 은 필수이고 기본값이 없다.** 상주 paper 세션이 **실제로 돌고 있는**
   결제월을 넣는다 — 호스트의 `~/.local/state/tos/paper-data/<종목>` 잎 이름. 리터럴
   기본값을 두면 관측 대상이 아닌 월물을 조용히 찍는다. **허용 접두는 KOSPI200
   지수선물 두 계열뿐**: `A05`(미니) · `101`·`A01`(전체). 그 밖은 거부된다 — 이
   프로브의 TR 과 별표 행은 주가지수선물거래 전용이다.
2. **거래일 CONTINUOUS 창**(08:45-15:45 KST ·
   `config/tos_runtime/paper/calendar.yaml:56`). 두 번 찍고 **아티팩트를 분리**한다:
   ① **08:50±3분** — 시행세칙 제56조의2제2항이 08:45~09:00 에 단계 확대를 금지하므로
   **1단계가 보장되고 L2 의 기대값이 정해진다**. ② **09:20 이후** 1회 — 확대 가능
   창이다. 보통 여전히 1단계이고, 다르면 그날의 확대 **사실만** 기록된다.
3. **`.env.mock` 의 앱키가 상주 paper 세션의 키와 다른지** 실행 전 지문으로 확인한다.
   같으면 토큰 1분 재발급 한도(N-15)에 걸릴 수 있으므로 **09:20 샘플 하나만** 찍는다.
4. **분리 워크트리**(origin/main detached)에서 돈다. 공용 체크아웃은 병렬 레인이
   브랜치를 바꿔 아티팩트의 `repo_commit` 이 비-main 으로 찍힌다(#793 HIGH).
   워크트리에 `.env.mock` 이 없으면 기본 체크아웃에서 복사한다(권한 600).
5. `--asset` 은 `futures` 뿐이다. `--asset stock` 은 **거부된다** — 이 프로브의 TR 은
   전부 선물옵션이고 자격증명도 futures 로 해석되므로, 통과시키면 아티팩트가 무엇을
   측정했는지 거짓으로 말한다.
6. `--confirm` 없이는 브로커에 접촉하지 않는다(§2.3 강제 4). `--confirm` 을 빼고 한
   번 돌리면 **네트워크 없이** 틱 해석과 별표 행을 확인할 수 있다 — 실행 전 점검으로
   권장한다.

#### 명령

```bash
# 먼저 (네트워크 0) — 해석된 틱과 별표 행을 읽는다
python -m tools.broker_probes.run P-VL --asset futures --symbol <현재 잎>

# 그 다음 (GET 4 — 시세 1 + 주문가능 3; L2 는 네트워크 0)
python -m tools.broker_probes.run P-VL --asset futures --symbol <현재 잎> --confirm
# 페이싱 기본 1.1 s — P-13 실측 clean rate.
```

#### 틱은 상품별로 해석된다 — 정책값도, 리터럴도 아니다

배포된 paper 상품은 **코스피200 미니**(`A056xx`)다. 따라서 호가가격단위는 **0.02**
이고, 전체 계약의 0.05 가 아니다.

| 출처 | 미니(`A05`) | 전체(`101`·`A01`) |
|---|---|---|
| 규정 조문 | 시행세칙 제4조의9**제2호** | 시행세칙 제4조의9**제1호** |
| `config/execution.yaml::futures_contract_spec` (프로브가 쓰는 값) | **0.02** | 0.05 |
| 배포된 paper 정책 `venue_constraint_policy.yaml` `tick_size` | 5 (= 0.05) | 5 (= 0.05) |

⚠ **미니 잎에서 둘은 불일치한다.** 프로브는 `shared.instruments.contract_spec` 으로
`--symbol` 접두에 맞는 값을 해석해 그것으로 `corroborate_tick` 과 L2 의 내림/올림을
돌리고, 정책값을 **나란히 기록**한 뒤 `tick_registry_matches_policy` 를 적는다.
`False` 는 **관측**이지 프로브 실패가 아니다 — 배포 정책이 어느 값을 가져야 하는지는
운영자 결정이다. 리터럴 0.05 로 미니 잎을 재면 **없는 band 불일치가 만들어진다.**

⚠ 이 드리프트를 미용 문제로 읽지 말 것(설계 v2 §2.0). 오늘은 band 가 null 이라
step 3 이 UNKNOWN 이고 불일치가 **가려져 있다**. band 가 들어오는 순간(설계 §6)
`tos/src/tos/venue/predicates.py` 가 미니 잎의 **정상** 0.02 격자 호가를 0.05 정책
틱에 대해 INADMISSIBLE 로 판정한다. 처분은 §6 웨이브의 운영자 항목이고 이 프로브의
일이 아니다 — 아티팩트가 `why_the_drift_matters_later` 로 그 사실만 적는다.

#### 레그와 판정 (설계 §4.1 / §5)

| # | TR | 입력 | 판정 |
|---|---|---|---|
| L1 | `FHMIF10000000` | `F` · `<symbol>` | PASS/FAIL. `rt_cd≠0` · 다섯 필드 중 부재/0 · 틱 불일치는 `VenueLimitAbort` → `run.error` + `leg_verdicts.L1=FAIL` 로 기록하고 **정상 반환**하므로 **exit 0 + 아티팩트**다(§5.5 exit code 표의 「5 실행 실패」가 아니다). 설계 §5 의 「아티팩트에 그대로」가 이렇게 지켜진다 |
| L2 | (네트워크 없음) | L1 의 `futs_sdpr` | **3값**. 확대 불가 창 안: PASS/FAIL. 창 밖: 판정 없음(`OBSERVATION_ONLY_NO_VERDICT`) + 맞은 단계만 기록 — 2/3단계 band 는 정당한 시장 상태다(설계 v2 §4.2) |
| L3 | `VTTO5105R` | `UNIT_PRICE=futs_prpr` | PASS/FAIL — `ord_psbl_qty ≥ 1` |
| L4 | `VTTO5105R` | `UNIT_PRICE=futs_llam` | **관측 전용, 판정 없음** |
| L5 | `VTTO5105R` | `UNIT_PRICE=futs_mxpr + 1 해석틱` | **관측 전용**. 거부/수락을 축자 기록하고 **해석하지 않는다** |

L2 는 비율 {8, 15, 20}%(별표 14 제1호 주가지수선물거래 — 두 상품 공통)를 훑어 **어느
단계가 관측 band 를 재현하는지만** 적는다. 전부 `Decimal` 이고 비교 경로에 float
산술은 없다. 불일치 시 「기준가격이 정산가가 아니거나 내림/올림 규칙이 다르다」를
**가능성으로 열거**하고 그중 하나를 고르지 않는다.

⚠ **판정 읽기 함정 둘.**
(i) L3 의 `ord_psbl_qty = 0` 은 「예수금 0 또는 증거금 제약」이고 **venue 상한과
무관**하다. `rt_cd≠0` 은 **조회 거부**이지 「가용 수량 0」이 아니다 — 두 경우는
아티팩트에서 `l3_zero_quantity_record` 와 `l3_refusal_record` 로 **갈라져**
기록된다(P-CA 의 `held=0` 오판 재발 방지).
(ii) L1/L2 PASS 는 **모의에서 band 의미론이 관측됐다**는 것뿐이다. 수량 상한은
**규정값·broker 미확인**으로 남는다.

#### 확립하지 **않는** 것 (먼저 읽을 것)

- **KIS 측 호가수량한도.** GET 으로 관측 불가. `ord_psbl_qty` 는 예수금·증거금
  **과 그 레그의 가격·방향·주문유형 파라미터**의 함수이고
  (`probes_real_order.py::_preflight_instrument_state` 의 `interpretation` 키 —
  **행 번호가 아니라 심볼로 인용한다**: 이 PR 이 그 파일에서 헬퍼 둘을 옮겨
  `1651-1658` 을 **스스로 낡게 만들었다**. 함수명은 위쪽 편집에 살아남고 행 범위는
  살아남지 못한다. 프로브 테스트가 그 문장이 해당 함수 **안**에 있는지 AST 로
  확인하므로 심볼 앵커도 조용히 썩지 않는다),
  ⚠ 이 레포에 그 필드의 관측은 **아직 없다**(P-R5-PRE 08-03 은 예수금 레그에서 먼저
  ABORT — 설계 v2 §4.3). 구조 상한(별표 17의2 제1호: **미니
  정규 10,000 / 야간 5,000 · 전체 정규 2,000 / 야간 1,000**, 해당 상품이
  **유동성관리상품으로 지정되면** 괄호 값 미니 1,000/500 · 전체 200/100 — 지정
  여부는 이 프로브가 관측하지 않으므로 두 조건을 **별 필드로** 적는다. 또는 KIS 가
  시행세칙 제61조제3항으로 낮춘 값)은 주문을 보내 거부 코드를 받아야 보인다 → 원하면 별도
  프로브(설계 §7 ④ `P-VL-2`), 운영자 결정 사항. 아티팩트는 `--symbol` 에 해당하는
  **행만** 맥락으로 적고 어떤 판정에도 쓰지 않는다. 누적호가수량한도(제61조제2항)는
  위탁계좌에 적용되지 않으므로 기록하지 않는다.
- **2/3단계 확대 의미론.** 프로브가 일으킬 수 없다.
- **런타임의 band 공급 경로.** 설계 §6 의 별도 결정이다. 이 프로브는 값을 **관측**할
  뿐 런타임에 넣지 않는다.

#### 아티팩트 처리

L1 이 거부·필드 부재·틱 불일치로 멈추면 `VenueLimitAbort` 가 `run.error` 로
기록되고 런은 **정상 반환**된다 — 즉 **exit 0 에 아티팩트가 남는다**. §5.5 exit
code 표의 「5 실행 실패」 경로가 아니고, `ProbeError` 의 exit 4(아티팩트 없음)도
아니다. FAIL 판정은 모두 `run.error` 로도 적히므로 `errors == []` 는 「어떤 레그도
실패하지 않았다」를 뜻하고 `provenance_class: MEASURED` 가 그 뜻을 갖는다.

경로·`artifact_id`·`UNAPPROVED_CANDIDATE` 규율은 §6.1 과 동일하다. 두 샘플은 **각각
별도 아티팩트**이며, 증거 디렉터리
`docs/broker-profiles/evidence/2026-10-xx-cp3-venue-limits/` 로 복사하고 README 에
인용 토큰(`CITATION-RULE.md` 형식)을 적어 `tools/tos_evidence_citation_check.py` 를
통과시킨다. 기입면은
`capabilities.market_and_instrument_constraints.price_band_tick_lot_and_quantity_semantics`
이고 제안 처분은 **판정에서 파생된 복합 토큰**이다(설계 v2 §5 — 한 단어 상태는
프로파일 어휘에 없다). 아티팩트의 `p02_disposition_proposal.proposed` 가 그 토큰,
`.derived_from` 이 그것을 만든 레그 판정이다 — L2 가 통과하지 못하면 band 축은
`OBSERVED_ON_MOCK` 를 주장하지 못하고 `L2_STAGE_RECORDED_ONLY` 또는
`CONTRADICTED_ON_MOCK` 가 된다.

### 5.10 P-SC 실행 절차 (주식 취소 행 모양) — 모의 주식 전용 · 실주문 0

#### 목적

**주식 MOCK 에서 취소가 조회면에 어떤 모양으로 나타나는지**를 측정한다. 이것이
없어서 #939(PR-3b)는 취소 경로를 fail-closed 로 남겼고(`FILL_OBSERVER_CANCEL_
UNSUPPORTED` 1회 기록 + 예약 유지), #948 순서 2·3 과 #980 은 추측 없이는 만들 수
없다. 브로커 프로파일이 그 공백을 명시한다 —
`capabilities.replace_semantics._kis.replace_probe_2026_07_31.orgn_odno_wire_form
.reading`: 「정정으로 생성된 행에서 이 필드가 실제로 원주문 ODNO 를 담는지는
**확인하지 않았다**(P-8 은 조회 행을 아티팩트에 남기지 않았다) — 추정 금지.」

이 프로브는 **값을 기입하지 않는다**. 관측만 남기고, 기입은 §6 의 승인 사슬이 한다.

> ⛔ **CP-3 주식 MOCK 세션일(`tos-paper-boot.md` §7.2-f)에는 돌리지 않는다.** 같은 모의 계좌·종목에 FILLED 가 아닌 주문(이 프로브의 취소된 주문)이 남으면 TOS 보유 증명이 그날 내내 None 이 되어 세션의 CLOSE 가 모두 UNKNOWN 이다(review-1007 L4, #1012). 세션이 없는 날에 돌린다.

#### 선행 조건

| 조건 | 어디서 강제되는가 |
|---|---|
| 모의 호스트·모의 TR | `assert_mock_host()` · `assert_mock_trading_tr()` — 클라이언트의 단일 전송 지점, 우회 불가 |
| 모의 **자격증명** | `assert_mock_only_env()` — `KIS_STOCK_MARKET`/`KIS_FUTURES_MARKET` 이 `mock` 이 아니거나 `KIS_REAL_TRADING` 이 참이면 첫 소켓 전에 거부. paper 스택은 실제로 `KIS_STOCK_MARKET=real` 로 돈다(주식 시세가 실전 키를 요구한다) — 즉 paper `.env` 를 소싱한 실수가 실주문 자격증명이 된다 |
| `--asset stock` | 취소 TR(`VTTC0013U`)과 두 조회면(`VTTC0081R`·`VTTC8434R`)이 전부 국내주식. 선물은 거부 |
| 거래일 09:00-15:20 KST | `assert_session_window()` — 휴장일은 `config/tos_runtime/paper/calendar.yaml` 의 `holidays`(`tools/tos_cp3/session_day.py` 가 유일한 판독기), 창은 YAML `session.window`. 늦은 창은 `--late-window`와 YAML `session.window.late_end`를 함께 지정할 때만 열리며, 종료 시각은 15:30 KST 이하여야 한다. 거래일 판정은 **두 단계**다(#1149): 달력이 거부하지 않은 날은 KIS 국내휴장일조회(`CTCA0903R`, GET 전용·하루 1회 캐시 — `tools/tos_cp3/ops/market_open.py`, CP-3 cron tenant 게이트와 같은 캐시)에 묻고 `opnd_yn=N` 이면 거부한다. 달력에 **적히지 않은** 휴장일(예: 2027-01-01 신정)에 닫힌 시장으로 MOCK 주문을 보내지 않기 위해서다. KIS 를 읽지 못하면 달력 규칙(주말·적힌 휴장일)만으로 판정하고, 아티팩트의 `session_gate.market_open` 이 어느 쪽이 답했는지 남긴다 |
| 늦은 창은 시행 A 만 · 운행 시간만큼의 여유 | `assert_late_window()` — `--late-window` 는 (1) `--trial a` 외의 선택을 거부하고(B 는 체결을 쓰고 S 는 1주를 산다 — 남은 몇 분 안에 되돌릴 수 없다), (2) 「지금 + 이 설정이 필요한 운행 시간」이 `session.window.late_end` 를 넘으면 거부한다. 그 시간은 설정에서 도출한다(`Config.run_duration_s` = 켜진 시행 수 × `observation.cancel_window_s` + `limits.cleanup.cancel_attempts` × `retry_s`) — 코드 상수가 아니다. 둘 다 **브로커 호출 0회**의 로컬 거부이고, 자격증명을 쓰는 `assert_session_window()` 보다 먼저 돈다 |
| 계좌가 비어 있음 | `assert_flat_start()` — 대상 종목 보유 0 **과** 미결 주문 0 을 GET 으로 증명해야 시작한다. 잔고는 연속조회 키를 걸어 페이지를 넘긴다(1페이지만 읽으면 2페이지 보유가 「미보유」로 읽힌다 — P-BAL 실측). 읽기가 **답하지 못하면**(페이지 캡·거부·스로틀·꽉 찬 페이지) 그것도 거부다. 시행 B 뒤 시행 S 앞에서 이 확인이 실패하면(B 가 체결·미결 행을 남겼다) S 는 `trial_s_skipped.reason=not_flat_after_b` 로 **건너뛴다** — `probe_error` 가 아니다. 주문은 하나도 더 나가지 않고 정리는 평소대로 돈다 |
| 주문 호출 예산 | `OrderBudget` — YAML `limits.max_order_calls`. 배포값은 A·B·S 시행 8회와 정리 취소 3회, 되팔기 예비 2회를 합한 13회다. 한 운행의 주문성 POST 상한은 선택에 따라 `--trial a`·`b` 6회, `both` 12회, `s` 8회, `all` 13회(= 예산 전부)다. 초과 시도는 `SafetyViolation`(아티팩트 없음, exit 3) |
| 정리 | `_cleanup()` 이 `finally` 에서 돈다 — 남은 주문 취소 → 체결분 **시장가** 되팔기 → 잔고 GET 으로 flat 확인. 자기 결과를 기록하고 예외를 올리지 않는다(정리 traceback 이 측정 결과를 덮어쓰면 운영자는 계좌 상태를 알 수 없게 된다) |

#### 명령

```bash
# 분리 워크트리에서, 주 체크아웃의 .venv 로 (워크트리에 .venv 를 설치하지 않는다)
python -m tools.broker_probes.run P-SC --asset stock --symbol 005930 --confirm \
  --token-cache-dir ~/.config/kis-probes/p-sc-<날짜>-token-cache \
  --note "..."

# 한도만 바꿔 돌릴 때 (기본 config/broker_probes/stock_cancel_probe.yaml)
#   --config <다른 YAML>
# 기본값은 --trial both = 시행 A+B 다. 시행 S 는 1주를 실제로 사므로 **옵트인**이고,
# 명시해야 돈다 — 그것만으로도 모자라 YAML `trials.s.enabled` 가 true 여야 한다.
# 시행 B 도 같은 규칙(`trials.b.enabled`)이다. 이 플래그는 **좁히기만** 하고
# 절대 넓히지 않는다.
#   --trial a | b | s        해당 시행만
#   --trial both             A+B (기본값)
#   --trial all              A+B+S
# 늦은 창(YAML `session.window.late_end`, 15:30 KST 이하)에서는 **시행 A 만** 받는다:
#   --late-window --trial a
```

`--confirm` 없이 돌리면 네트워크 0 의 dry-run 이고, 보낼 **취소 본문**을 그대로
찍는다. 그 경로에서는 세션/거래일 게이트가 명시적 skip 으로 남는다 — dry-run 은
어느 시각에도 돌 수 있어야 한다.

#### 시행 A · B · S

- **A — 쉬는 주문 취소.** 시세에서 YAML `trials.a.price_offset_pct` 만큼 **아래**
  지정가 매수 1주. 가격은 런타임 GET 시세와 브로커가 보고한 호가단위(`aspr_unit`)로
  도출하고 터치에서 **멀어지는 방향**으로 스냅한다 — 리터럴 가격은 어디에도 없다.
  제출 → `VTTC0081R` 조회(취소 전 원문) → 취소(`VTTC0013U`) → t+0 즉시 + 창이
  닫힐 때까지 반복 조회.
- **B — 부분체결 뒤 취소(최선 노력).** 터치를 넘어가는 지정가 2주. P-11 실측상
  모의에서 marketable limit 은 체결되지 않았고(`P-11-20260730T002715Z`) 시장가는
  즉시 전량 체결됐으므로(`P-11-20260731T015709Z`), **기대 결과는
  `NOT_PRODUCIBLE__NO_FILL`** 이다. 전량 체결되면 `NOT_PRODUCIBLE__FILLED_FULLY`.
  「모의에서 부분체결은 만들 수 없다」도 유효한 측정이며, 그 경우 #980 은 모의
  증거 없이 처분해야 한다. 체결분은 정리 단계가 시장가로 되팔아 계좌를 비운다.
- **S — 청산 매도 취소(옵트인: `--trial s` 또는 `all` + `trials.s.enabled`).**
  시장가로 1주를 매수해 원주문의 전량 체결과 잔고 1주를 확인한다. 확인이 끝나면 그
  매수 주문에 취소를 한 번 보내고, 전후 원주문 행을 대조한다. 이어서 현재가보다
  `trials.s.price_offset_pct` 만큼 높은 지정가로 1주를 매도한다. 매도 취소 전후에는
  A 와 같은 주기로 관측하고, 남은 보유분은 `_cleanup` 에서 되판다.
  - **가격은 «도착 가격»의 호가단위로 내림한다.** 상한가(`stck_mxpr`)로 먼저 자르고,
    그 가격이 떨어지는 사다리 칸의 틱으로 **내림**한다(내림은 가격을 낮추기만 하므로
    결과는 구조적으로 상한가 이내다). 현재가의 `aspr_unit` 하나로 스냅하면 더 거친
    칸에서 거부된다 — 현재가 170,100원(틱 100원)의 +25% 는 212,700원이지만
    200,000~500,000원 구간의 격자는 500원이라 주문이 거부되고 시행은 아무것도 측정하지
    못한다. 사다리의 출처는 YAML `trials.s.tick_ladder_policy` 가 가리키는 tenant
    `venue_constraint_policy.yaml::price_band_ticks` — 이 저장소에서 그 표가 있는
    **유일한 곳**이고, 프로브는 자기 표를 들고 있지 않다. 두 출처(브로커 `aspr_unit` ·
    사다리 칸)가 다르면 **거친 쪽**을 쓴다(거친 틱의 배수는 고운 틱의 배수이기도 하다).
  - 상한가 이내에 현재가보다 **높은** 틱이 하나도 없으면 매도를 **보내지 않고**
    `PSC_STOP=no_sell_price` 로 멈춘다(`trial_s.no_sell_price_because` 가 이유).
    자금 매수로 받은 1주는 정리 단계가 시장가로 되판다.

#### 아티팩트 읽는 법

경로·`artifact_id`·`UNAPPROVED_CANDIDATE` 규율은 §6.1 과 동일하다. 읽는 순서:

1. **`measurements.mock_only_env_gate.verdict`** 와 **`credentials.environment`**
   — `MOCK_ONLY` / `MOCK_VTS` 가 아니면 더 읽지 않는다.
2. **`measurements.flat_start.verdict`** — `FLAT` 이어야 한다. 이게 없는 아티팩트는
   시작 상태를 모르는 런이므로 어떤 행도 이 프로브 것이라고 말할 수 없다.
3. **`measurements.trial_a.cancel_shape.shape`** — 측정의 본문. 5값이고 두 쌍이
   서로 다르다는 것이 요점이다:
   - `ORIGINAL_ROW_FLAGGED` — 원주문 행에 `cncl_yn='Y'`, 별도 행 없음.
   - `SEPARATE_ROW_WITH_ORGN_ODNO` — `orgn_odno` 가 원주문을 가리키는 별도 행.
     이 경우 `derived_row_orgn_odno_forms` 가 프로파일이 미확인이라 적은 그
     필드의 **첫 실측**이다(`verbatim`·`length`·`leading_pad`).
   - `BOTH` — 둘 다 관측(같은 스냅샷이 아니어도 된다 — 판정은 창 전체에서 낸다).
   - `NEITHER_OBSERVED` — 조회면이 **답했고**(`rt_cd=0`, 잘리지 않은 페이지) 둘 다
     없었다.
   - `UNDETERMINED` — 조회면이 답하지 못했다, 또는 답한 페이지가 전부 꽉 차
     있었다(행이 잘렸을 수 있다). **`NEITHER_OBSERVED` 로 읽지 말 것** — 그것이
     #948 순서 2 가 fail-open 으로 넘어가는 경로다.
   ⚠ **모양과 「취소 확인」은 다른 질문이다.** `cancel_shape` 는 「이 조회면에서
   취소가 어떻게 보이는가」(측정)이고, `measurements.trial_a.cancel_confirmed`
   는 「이 계좌에 주문을 더 올려도 되는가」(안전)다. 그래서
   `NEITHER_OBSERVED` + `rmn_qty=0` 은 측정으로서 유효하면서 안전하고,
   `NEITHER_OBSERVED` + 잔량 생존은 유효한 측정이면서 **안전하지 않다** —
   후자면 시행 B 를 돌리지 않고 `PSC_STOP=cancel_not_confirmed` 로 멈춘다.
   둘을 한 값으로 합치면 측정을 버리거나(NEITHER 를 실패로 취급) 살아 있는
   주문 위에 주문을 올린다(NEITHER 를 성공으로 취급).
   보조 필드: `snapshots_answered` / `snapshots_untruncated` 가 0 이면 판정의 근거가
   없다는 뜻이고, `first_flagged_t_offset_ms` / `first_derived_t_offset_ms` 는 취소
   ack 의 **페이서 릴리스 시점**부터의 ms 다(페이싱 수면을 브로커 지연으로 계상하지
   않는다).
4. **`measurements.trial_a.late_fill.verdict`** —
   `LATE_FILL_OBSERVED_AFTER_CANCEL_ACK` / `NO_LATE_FILL_OBSERVED` /
   `UNDETERMINED_*`. 0건은 `0 ms` 가 **아니라** 미확립이다(VP-002:756 · P-FQP 와
   같은 규율). `measurement_gap_note` 가 불확실성을 명시한다 — 취소 전 체결수량은
   취소 POST 보다 한 페이싱 간격 앞서 읽혔으므로, 직후에 처음 보인 증가는 그
   간격 안에서 일어났을 수도 있다.
5. **`measurements.trial_b.partial_fill.outcome`** — #980 용. 위 시행 B 참조.
6. **`measurements.cleanup.status`** — `FLAT` 이어야 한다. 단계별 기록이 따로
   남는다: `cancels` · `own_filled_qty` · `holding_after_cancels` ·
   `sell_back`(상한 초과 수량은 `limits.max_quantity` 단위로 **쪼개져** 나가고
   `chunks` 에 각 건이 남는다) · `orders_final_*`. 한 단계가 실패해도 다음
   단계는 돈다 — 실패는 `*_exception` 으로 적힌다. `SHARES_STILL_HELD` ·
   `ORDER_STILL_LIVE` · `UNDETERMINED` 면 **계좌를 손으로 확인**한다.
   `holding_final` / `orders_final_live` 가 마지막으로 본 상태다.
7. **`measurements.order_call_budget`** — 보낸 주문성 POST 전부가 `calls` 에
   라벨로 남는다. 이 리스트가 실주문 0 과 「무엇을 몇 번 보냈는가」의 증거다.
8. **`measurements.config`** — 그 런이 **허용받은** 한도. YAML 이 그 뒤 바뀌어도
   아티팩트가 자기 한도를 들고 있다.

취소 POST마다 응답의 `rt_cd` · `msg_cd` · `msg1`, `output`의 키 목록과 `ODNO` · `KRX_FWDG_ORD_ORGNO`를 기록한다. `PSC_ORGNO_MATCH`는 주문 접수의 조직번호와 동일 주문 조회 행의 `ord_gno_brno` 대조 결과다. 관측한 쌍 중 하나라도 다르면 `differ`, 비교한 쌍이 모두 같으면 `match`, 비교 가능한 쌍이 없으면 `unseen`이다. 시행 S의 스냅샷에는 원주문·취소 행의 매도 구분과 취소·잔량 필드가 남는다. `PSC_CANCEL_OF_FILLED`의 거부 코드는 전량 체결된 매수 주문에 대한 응답이다.

러너 로그의 요약 줄

```
PSC_STOP=<none | dry_run | rejected | rate_limited | order_state_unknown
        | query_unanswered | cancel_not_confirmed | cancel_not_sendable
        | holding_not_confirmed | no_sell_price | probe_error>
PSC_CANCEL_SHAPE=<위 5값>
PSC_SELL_CANCEL_SHAPE=<위 5값>
PSC_ORGNO_MATCH=<match | differ | unseen>
PSC_CANCEL_OF_FILLED=<accepted | rejected:msg_cd | unknown>
PSC_FLAT_AT_END=<yes | no | unknown>
```

- `order_state_unknown` — 주문성 POST 가 전송 중 사라졌다. 접수되어 지금 책에
  걸려 있을 수 있고 **재전송은 하지 않는다**(중복 주문 위험). 정리 기록과 계좌를
  손으로 확인한다.
- `holding_not_confirmed` — 시행 S의 시장가 매수 전량 체결과 잔고 1주를 폴링 창 안에서 함께 확인하지 못해 정리 단계로 넘어갔다.
- `no_sell_price` — 상한가 이내에 현재가보다 높은 **틱 유효** 가격이 없어 시행 S 가
  매도를 보내지 않았다. 자금 매수분 1주는 정리가 되팔았는지 `PSC_FLAT_AT_END` 와
  `measurements.cleanup.sell_back` 으로 확인한다.
- `rejected` — 신규 주문 또는 일반 취소가 거부돼 시행을 멈췄다. 전량 체결을 확인한 매수의 취소 거부는 `PSC_CANCEL_OF_FILLED`에 별도로 기록한다.
- `cancel_not_confirmed` — 취소는 **수락**됐는데 원주문이 멈춘 것을 끝까지 보지
  못했다. 모양 판정은 여전히 유효한 측정일 수 있다(§3 위 「두 질문」 참조).
- `cancel_not_sendable` — 수락 응답에 `KRX_FWDG_ORD_ORGNO` 가 없어 취소 본문을
  **만들 수조차** 없었다. 손으로 취소해야 하고, 이것 자체가 수락 응답에 대한
  측정 결과다.
- `probe_error` — 주문이 하나 접수된 **뒤에** 선행조건 실패나 조회 유실이 났다.
  아티팩트는 **남는다** — `measurements.aborted_after_first_order` 와 `errors[]`.

증거 디렉터리로 복사할 때는 README 에 인용 토큰(`CITATION-RULE.md` 형식)을 적어
`tools/tos_evidence_citation_check.py` 를 통과시킨다.

#### 확립하지 **않는** 것

- **실전 거동.** 모의 아티팩트는 `REAL_PROD` 문서에 인용할 수 없다(§6.2 ·
  ADR-002-004 §13.14).
- **늦은 체결의 한도.** 한 세션의 60초 창 1~2회는 `B_late_fill_observation` 의
  hard maximum 을 정하지 못한다. 관측으로만 인용한다.
- **다른 종목·다른 주문유형.** 한 계좌·한 종목·한 세션이다.

---

## 6. 결과 기입 절차

### 6.1 아티팩트

경로: `tools/broker_probes/results/{probe_id}-{YYYYMMDDTHHMMSS}Z.json`
(= `artifact_id`). 포함: `mode`·`environment`·`repo_commit`·`credentials`(마스킹·
지문)·`measurements`·`observations`·`skips`·`errors`·`targets`.

모든 아티팩트는 `approval_status: UNAPPROVED_CANDIDATE`로 태어난다. 이 값을 손으로
고치는 것은 절차가 아니다 — 승인은 아티팩트 밖에서 사람이 한다.

### 6.2 인용 적격성 (기입 전 필수 확인)

아래를 **전부** 만족해야 INSTANCE에 인용할 수 있다.

- [ ] `mode: "live"` — `dry-run` 아티팩트는 관측이 아니다
- [ ] `provenance_class: "MEASURED"`
- [ ] `errors: []` — 에러가 있으면 부분 관측이므로 사유와 함께만 인용
- [ ] `skips[]` 검토 — 명시적 스킵은 결측이지 음성이 아니다
- [ ] `repo_commit`이 캠페인 커밋과 일치
- [ ] `environment`가 기입 대상 문서와 일치 (**MOCK_VTS 아티팩트를 REAL_PROD 문서에
      인용 금지** — ADR-002-004 §13.14)

> **예외**: P-1은 오프라인 구조 프로브라 `mode: "live"`·`MEASURED`로 나오지만
> `environment: NONE`이다. 이는 "broker를 측정했다"가 아니라 "**repo 코드 사실을
> 측정했다**"는 뜻이다. P-1 단독으로 capability status를 승격할 수 없다 (판정은 N-17).

### 6.3 증거 보존 (`results/`는 gitignored)

`evidence_refs`가 gitignore된 경로를 가리키면 리뷰어가 재현할 수 없다. 인용 전에
아티팩트를 **승인 패키지로 복사**하고, `evidence_refs`에는 `artifact_id`와 그
보존 위치를 함께 적는다.

### 6.4 INSTANCE 기입

1. 해당 capability 블록의 `_kis.measurement`를 3분류 중 하나로 갱신
   (`CODE-EVIDENCED` / `OFFICIAL-DOC` / `NEEDS-LIVE-MEASUREMENT`) — 실측 완료 시
   `NEEDS-LIVE-MEASUREMENT`에서 벗어난다
2. `evidence_refs[]`에 `artifact_id` 추가
3. `status` / `assurance_level` 승격은 **자동이 아니다**:
   - 측정 1건이 `LEVEL_2_CONTROLLED_TEST_VERIFIED`를 보장하지 않는다 —
     "설계된 통제 시험"이어야 한다
   - `VERIFIED_WITH_RESTRICTION`은 `restriction_approved: true`라는 **명시 승인**이
     동반돼야 한다
4. 값이 확립되지 않았으면 **`null`을 유지**한다. "관측 0건"은 `0`이 아니다
   (VP-002:756 — 창 안의 부재는 비존재의 증명이 아니다)

### 6.5 bound 값 기입 — Bounds-Approver 전용

`VERIFICATION-PROFILE-002.yaml`의 `value_ms`를 쓰는 행위는 **Bounds-Approver의
독점 권한**이다 (Live-Armer와 분리 — IMPLEMENTATION-PLAN §3). 프로브가 내놓는
`recommended_bound_ms`는 `candidate_only: true`가 붙은 **후보**일 뿐이다.

승인 신청 시 함께 제출:

- `artifact_id`(들) 및 보존 위치
- `n`(표본 수)과 관측 창 — 작은 표본의 최대값은 참 최대값을 **과소평가**한다
- 폴링/헤더 해상도 등 **가산 오차항** (예: P-5는 표본마다 최대 1 폴 간격의 오차)
- `applicable_scope` — 계좌·세션·엔드포인트 클래스·자산·환경
- censored(미관측 종료) trial 수 — **버리지 말고 보고한다**

---

## 7. N-17 명세 대조 체크리스트

N-17은 스크립트가 아니라 **문서 대조**다. 모의서버가 필요 없고, 측정으로는 답이
나오지 않는다 (필드의 *부재*는 요청을 보내서 확인할 수 없다).

**수단**: `kis-code-assistant-mcp` (조회 전용 — 주문 발생 없음). **실행 계획 §1 T3의
D6 조건문은 해소됐다** — 2026-07-29 **운영자가 MCP 재가동 완료를 직접 보고**했고
(대화 수준의 행위이며 **리포 안에 사본은 없다**), 그것이 "재가동 가능 여부"라는
조건문을 해소했다. 아래 16항목은 그 수단으로 실제 대조돼
`docs/plans/2026-07-29-tos-p02-n17-spec-collation.md`(커밋 `239b175a`)에 산출됐다:
**확정 5 · 부분 6 · 미확인 5**. 따라서 "재가동 불가 시 공식 문서 수동 대조"라는
조건부 대체 경로는 **발동되지 않았고 더 이상 미결이 아니다**. 처분 기록과 귀속
근거의 정직 표기는 `docs/plans/2026-08-07-tos-p02-d5-d6-decision-record.md` §2.

> 아래 표의 **"현재 상태" 열은 repo 측 상태**(런북이 실측한 `file:line`)이며, 산출
> 문서가 이를 그대로 전재했다. **KIS 명세 측 대조 판정(확정/부분/미확인)은 산출
> 문서가 정본**이고 이 표에는 반영돼 있지 않다 — 두 문서를 함께 읽을 것.

**원전**: KIS 공식 API 포털 / `github.com/koreainvestment/open-trading-api`.
pykis·mojito 등 2차 커뮤니티 원천은 **값 확정 근거로 쓰지 않는다**.

### 대조 항목 (전수)

| # | 항목 | 확정 대상 | 현재 상태 | 관련 |
|---|---|---|---|---|
| 1 | **주문 요청 필드 전수** — 클라이언트 주문번호 필드 존부 | `capabilities.client_generated_order_id.status` UNKNOWN → UNSUPPORTED/VERIFIED | UNKNOWN. 우리는 안 보냄(P-1 grep 0) — 하지만 **broker가 제공하지 않는다는 증거는 아님** | P-1 |
| 2 | **TIF 허용값 집합** | `live_scope.time_in_force_values` | 빈 리스트 | — |
| 3 | **`RVSE_CNCL_DVSN_CD` 값집합** | 정정/취소 코드 전수 (우리는 `"01"`/`"02"`만 사용) | 코드에 2값만 등장 | P-8 |
| 4 | **`ORD_DVSN`(주식) / `ORD_DVSN_CD`(선물) 값집합** | 주문유형 코드계가 자산군 간 다름(주식 `01`=시장가 vs 선물 `01`=지정가). 미지 값을 `"01"`로 조용히 폴백하던 동작은 **제거됨** — 양 경로 모두 명시 테이블 매핑 후 HTTP 이전에 `OrderExecutionError`로 **거부**(fail-closed) | Q-MIC-3 — 코드 측면 **해소**(`76d43ae9`). 값집합 자체의 공식 전수는 확정 | `executor.py:857-919` (`_map_stock_order_type`·`_map_futures_order_type`) |
| 5 | **숫자 인코딩 파서 동작** | 주식 `ORD_UNPR=str(int(price))`(정수 절단) vs 선물 `UNIT_PRICE=str(price)`(float 문자열) — broker 파서가 어느 쪽을 어떻게 받는가 | Q-WIRE-1 미확인 | `executor.py:321`, `:393` |
| 6 | **필수/선택 필드 구분과 기본값 의미론** | `NMPR_TYPE_CD`·`KRX_NMPR_CNDT_CD`는 공식 명세 **[필수]**이며 이제 `ORD_DVSN_CD`에서 파생 전송된다(`executor.py:104-115`, `76d43ae9`) — 빈 문자열 전송 아님. **여전히 빈 값**인 것은 [선택] `CTAC_TLNO`·`FUOP_ITEM_DVSN_CD` 2필드이고, 이들의 **생략 시 broker 기본값**은 미확인 | 명세 측면 확정([필수] 2 + [선택] 2). **빈 값의 broker 해석**은 미확인 | **P-NMPR**이 [필수] 2필드에 한해 실측 판정 |
| 7 | **중복/미지/누락 필드 동작** | 미지 필드 무시인가 거부인가 (permissive 파서면 오타가 조용히 통과) | 미확인 | — |
| 8 | **토큰 `expires_in` 공식 값** | 우리 fallback 86400은 **우리 기본값**이지 broker 보증이 아님 | 미확인 | `auth.py:472`, `:583` |
| 9 | **`approval_key` 유효기간** | repo 주석 "~24h"는 공식 미확인 | 미확인 | `approval_cache.py:3,22` |
| 10 | **WebSocket 동시 구독 상한** | `streaming.yaml:50` 주석 "KIS 제한: 41" — 커뮤니티 출처만 존재 | 미확인 | P-14가 실측 시도 |
| 11 | **REST 유량 수치 (실전/모의)** | "실전 20건/s·모의 2건/s" 통설의 **공식 원전 부재 확인**. 확인된 공식 진술은 정성적 방향뿐("모의투자 계좌는 REST API 호출 제한이 낮습니다") | folklore 철회 확정 | P-13이 실측 |
| 12 | **자격증명 폐기 API / 전파 시한** | `capabilities.credentials_and_revocation.revocation_bound_ms` | 미확인 | — |
| 13 | **야간 세션 TR 계열** | 모의에 야간 TR **부재**(order/cancel/inquire 3계열 모두 `*_night_real`만) — MOCK→REAL 외삽 금지의 구체 근거 | Q-MIC-1 확정 | `tr_ids.py:40-50` |
| 14 | **SOX 해외지수 TR id·경로** | 로드맵 `:395`가 `HHDFC55020100`을 **후보로만** 언급 — 검증된 TR id 아님. 확정 후 `probes_real.py::ALLOWLIST` 추가 → N-18b 재실행 | N-18b 스킵 사유 | N-18 |
| 15 | **ATS(넥스트레이드) 주문 경로** | TR 4종 + `order-ats` 엔드포인트 존재하나 `ats_routing.enabled: false`로 실사용 증거 없음 | Q-MIC-2 | `tr_ids.py:35-38` |
| 16 | **잔고 조회 TR 정본** | `config/kis/tr_ids.yaml`에 잔고 TR **0건** — 실사용 TR은 `client.py` 인라인, `CTFN6118R`은 문서만. `futures-legal-review.md` §3 의 「잔고 조회」 감사 항목이 구조적으로 충족 불가 | SoT 결손 | N-16 |

각 항목의 결론은 **출처 URL + 접근 일자**와 함께 기록한다. 확인 실패는
"미확인"으로 남기며, **추정값으로 채우지 않는다.**

---

## 8. 통계 규율 (bounds semantics = hard_maximum)

이 캠페인이 채우는 bound들은 `hard_maximum` 또는 `broker_specific` **최대값**이다.
백분위수가 **아니다.**

### 8.1 규칙

```
recommended_bound_ms = ceil( max_observed × (1 + margin_pct/100) )
```

- 기본 마진 50% (`--margin-pct`). Bounds-Approver가 조정할 수 있다
- **p95/p99는 분포 모양 진단용으로만** 기록한다. 백분위수를 bound로 제안하는 것은
  "어떤 사건도 이를 넘지 않는다"는 계약을 "대부분의 사건은 넘지 않는다"로
  **바꿔치기**하는 것이다
- `summarize_latencies()`가 이 규칙을 코드로 강제하고, 결과에
  `candidate_only: true`와 규칙 문자열을 함께 박아 넣는다

### 8.2 표본 적정성

작은 표본에서 추정한 최대값은 **참 최대값을 과소평가한다.** 따라서 값과 함께
`n`·관측 창·관측 조건을 반드시 남기고, `n`이 충분한지는 Bounds-Approver가 판단한다.
P-5는 N≥100, P-8은 N≥5, P-EXT는 ≥5 trial을 권고한다.

### 8.3 가산 오차

폴링 기반 관측은 표본마다 최대 1 폴 간격의 오차를 갖는다. 승인 bound는
`max_observed + poll_granularity_ms`를 **넘어야** 하며 `max_observed`만으로는 부족하다.
여기서 `poll_granularity_ms`는 아티팩트에 기록된 **실효** 폴 간격
`max(--poll-ms, --pace-s)`이다 (§5.3.1) — 요청한 `--poll-ms`가 아니다.
P-16의 HTTP `Date` 헤더는 1초 해상도이므로 |skew| < 1000 ms는 "헤더 해상도 이내"이지
측정값이 아니다. P-EXT의 t0은 사람의 키 입력이므로 수백 ms 오차를 마진에 접는다.

### 8.4 정직한 음성 (가장 중요)

- **관측 0건 ≠ 0.** P-FQP에서 late change가 하나도 안 보였다면
  `late_event_window_ms: 0`이 아니라 **"미확립"**이며 필드는 `null`, capability는
  UNKNOWN을 유지한다 (VP-002:756 — "absence within it is not proof of non-existence")
- **천장까지 무신호 ≠ 한도.** P-13이 `--max-rps`까지 스로틀을 못 봤다면 결론은
  "한도는 시험 천장보다 위"이고 `hard_limits`는 **비운 채로 둔다**
- **미관측 종료(censored) trial을 버리지 않는다.** 최대값 계산에서 censored를
  제외하면 최대값이 체계적으로 낮아진다 — 그 방향의 오류가 곧 fail-open이다
- **단발 관측으로 원자성을 주장하지 않는다.** P-8에서 중첩 0으로 나와도 폴링 간격보다
  짧은 중첩은 못 본다. 원자적 replace 모드 선언은 N≥5 합치 후에만
- **한쪽으로 치우친 skew와 양쪽 jitter를 합치지 않는다** (P-16) — 전자는 보정 가능한
  체계 오차, 후자는 보정 불가한 흔들림으로 처방이 다르다

---

## 9. 알려진 갭 (실행 전 처분 필요)

### 9.1 INSTANCE에 대응 필드가 없던 프로브 산출 8건 — **처분 완료 (Patch-0057)**

§4.3에서 **부재**로 표시됐던 필드들이다. 템플릿(Patch-0056 반영 후 기준)에 대응 키가
없어 **측정해도 기입할 곳이 없었다**. 이는 T1 blocker B-1~B-4와 **같은 결함 클래스**다
(템플릿만으로는 모델의 안전 게이트를 표현하지 못함).

**2026-07-29 Patch-0057이 8건 전건을 처분했다: 신설 6 · 재매핑 2.** 신설분은
`BROKER-CAPABILITY-PROFILE-template.yaml`에 슬롯으로 등록되고 INSTANCE 초안 2문서
(MOCK_VTS·REAL_PROD)에 보수 기본값으로 동기화됐다. **값은 하나도 채워지지 않았다** —
슬롯 등록은 승인이 아니다.

| # | 프로브 산출 | 처분 | 기입면 (확정) | 기본값 |
|---|---|---|---|---|
| 1 | `sessions.subscription_limit` (P-14) | **신설** | 동명 | `null` |
| 2 | `credentials_and_revocation.reissue_rejection_semantics` (P-15) | **신설** | 동명 | `UNKNOWN` |
| 3 | `credentials_and_revocation.token_blackout_window_ms` (N-15) | **신설** | 동명 | `null` |
| 4 | `broker_time.skew_bound_ms` (P-16) | **신설** | 동명 | `null` |
| 5 | `replace_semantics.value_set` (N-17) | **신설** | 동명 | `[]` |
| 6 | `market_and_instrument_constraints.instrument_coverage` (N-18) | **신설** | 동명 | `UNKNOWN` |
| 7 | `position_balance_margin.schema_captured` (N-16) | **재매핑** | `capabilities.position_balance_margin.evidence_refs` (+ `.status`) | 기존 `[]` |
| 8 | `command_construction_and_wire_semantics.field_inventory` (N-17) | **재매핑** | `…command_construction_and_wire_semantics.required_and_default_field_semantics` (+ `.duplicate_unknown_and_omitted_field_behavior`, `.unit_multiplier_currency_and_numeric_encoding`) | 기존 `UNKNOWN` |

**재매핑 2건의 근거 (§9.1 초판의 "재매핑 검토 우선" 지시를 실측 재확인한 결과)**:

- **#7 N-16**: 산출은 응답 스키마 키 목록(`top_level_keys`/`output1_keys`/
  `output2_keys`)이다. ADR §8.10:408-417의 8개 항목에 "스키마"는 **없다** — 즉 이것은
  프로파일 *속성*이 아니라 *증거 아티팩트*다. 공통 블록 `evidence_refs`가 정확히 그
  자리이고(§6.3의 보존 규율이 그대로 적용된다), 도달 가능성 자체는 `status`가 담는다.
  전용 키를 신설하면 증거를 속성으로 승격시키는 셈이 된다.
- **#8 N-17**: 산출은 주문 요청 필드 전수(필수/선택 구분과 생략 시 기본값)다. 이는
  §7 대조표 항목 6과 **같은 사실**이고, 템플릿 `required_and_default_field_semantics`가
  이미 그 이름이다 (ADR §8.17:512 "evidenced API/SDK defaults, field-presence rules").
  잔여 성분도 전부 기존 키로 간다 — 항목 7 → `duplicate_unknown_and_omitted_field_behavior`,
  항목 5 → `unit_multiplier_currency_and_numeric_encoding`, 항목 1 →
  `client_generated_order_id.status`. **잔여 0**이므로 신설은 중복 명명이다.

**#6 N-18은 재매핑하지 않았다 (초판 판정 정정).** §9.1 초판은 N-18도 "기존 키로 재매핑
검토 우선"으로 적었으나, 실측 결과 기존 4키 중 어느 것도 N-18a(1회 조회 행 상한)와
N-18b(해외지수 심볼 표기)를 담지 못한다. `session_phase_semantics`로 N-18c만 부분
매핑하면 나머지 두 산출이 **조용히 사라진다** — Patch-0056 §1이 지목한 바로 그
"표현 불가능한 판단이 소리 없이 증발하는" 결함이다. 따라서 신설이 정답이다.

**주의 (변함없음)**: 이 8건은 `docs/broker-profiles/` 및 tos-spec 템플릿 소관이며
병렬 트랙과 겹친다. 처분은 Patch-0057 문서와 그 병합 기록(ARCHITECTURE-GATE-STATUS
§3.24)이 정본이며, 이 런북은 **매핑을 표기**할 뿐 승인 권한을 갖지 않는다.

**남은 사실**: 슬롯이 생겼다는 것은 **기입면이 생겼다**는 뜻이지 값이 생겼다는 뜻이
아니다. 6건 전부 §6.4의 "값이 확립되지 않았으면 `null`을 유지한다" 상태이며, 실측
후에도 `status`/`assurance_level` 승격은 자동이 아니다.

### 9.2 프로브가 정의되지 않은 broker 관련 키 — **처분 완료 (2026-09-10 등재)**

`B_non_trade_event_detect`(VP-002 :922) / `B_non_trade_reconcile`(:940) 은 2026-08-07
정의(`docs/plans/2026-08-07-tos-p02-nontrade-probe-definition.md`)에 따라 **N-19**(명세
대조 · `SPEC_CROSSCHECK` · `ENV_NONE` · 서버 불요 · 개발 측 데스크워크 · 산출
`docs/plans/2026-09-10-tos-p02-n19-ca-spec-collation.md`)와 **P-CA**(기회주의 관측 ·
`MANUAL` · GET 전용 · 선행 보유 · 선물 제외 · N-19 선행)로 `registry.py` 에 등재됐다.
등재 시점에는 둘 다 `supported=False`였다. **`1f944ad9`(2026-09-10) 이후 P-CA는
`supported=True`**로 착지했다(`probes_ca.py::probe_pca`, §5.8) — N-19는 문서 대조라
여전히 `supported=False`(스크립트가 아님, `--coverage`의 `unsupported`에 사유와 함께
노출)이지만, P-CA는 더 이상 `unsupported`에 나타나지 않는다. 두 키의 bound 는 P-CA
실행·N-19 문서 모델 + Bounds-Approver 판단이 함께 갖춰지기 전까지 **NOT_ESTABLISHED**
로 남으며, "P-CA가 실행 가능해졌다 = 두 키가 확보됐다"가 아님은 여전히 승인 패키지에
명시할 것. 집계값은 스칼라가 아니라 class×leg 표다(정의서 §5.2).

### 9.3 결과 디렉터리 잔재

`results/`에 하네스 스모크 테스트 산출물이 남아 있을 수 있다(dry-run 14건 +
P-1 오프라인 1건). 전부 gitignored이며 `NOT_MEASURED`(P-1 제외)라 §6.2 적격성을
통과하지 못하지만, **캠페인 시작 전 비우는 것을 권고**한다 — 오래된 `repo_commit`을
가진 아티팩트가 증거로 오인될 여지를 없애기 위함이다.

### 9.4 P-BAL 전용 기입면 부재 — **미처분** (§9.1과 같은 결함 클래스)

`position_balance_margin`에는 `open_order_query`가 가진
`.completeness`/`.pagination` 쌍이 **없다**(INSTANCE 초안: `open_order_query`
`:3294`·`:3296` 존재 / `position_balance_margin` `:1290-1305`에 둘 다 부재). 따라서
P-BAL의 산출 — 페이지 크기·연속조회 거동·truncation 3값 판정 — 은 **전용 슬롯이
없다.**

임시 처분: N-16의 Patch-0057 재매핑(§9.1 #7)과 동일하게 `evidence_refs`(+ `.status`)에
기입한다. 그 근거는 같다 — 아티팩트는 증거이며, 도달 가능성은 `status`가 담는다.

**남은 판단(이 런북의 권한 밖)**: truncation 위험 3값 판정은 증거가 아니라 **속성**에
가깝다(`open_order_query.completeness`가 정확히 그 성격의 키다). 신설이 옳은지
`consistency_model`로 흡수하는 것이 옳은지는 `docs/broker-profiles/` 및 tos-spec
템플릿 소관이며, §9.1이 세운 규율("한 사실에 이름 둘을 만들지 않는다" vs "표현 불가능한
판단이 조용히 증발하게 하지 않는다")로 판정해야 한다. **판정 전까지 P-BAL의 판정값은
`evidence_refs`가 가리키는 아티팩트 안에만 존재하고 INSTANCE 본문에는 올라가지
않는다** — 그것이 조용한 증발을 막는 최소 조치다. `registry.py`는 없는 필드명을
발명하지 않는다.

---

## 부록 A — 사전 점검 명령

```bash
# 프로브 목록과 위험도
python -m tools.broker_probes.run --list

# 커버리지 (12 정본 + 4 census, 미커버 bound 키 포함)
python -m tools.broker_probes.run --coverage

# 개별 프로브 도움말 (--confirm 없이 — 브로커 무접촉)
python -m tools.broker_probes.run P-5 --help

# 드라이런 (요청 형태만 출력, 소켓 미개방)
python -m tools.broker_probes.run P-5 --symbol 101S6000
python -m tools.broker_probes.run P-BAL --asset stock --env real
```

## 부록 B — 축약 인용 해소표

본문의 `파일명:행` 축약(초안 메모 §5와 동일 관례)은 아래로 해소한다.

⛔ 표시한 셋은 **더 이상 존재하지 않는다** — 레거시 런타임 제거(2026-11, L1–L7)와 명세 코퍼스
은퇴(2026-11-13)로 사라졌다(`git log --diff-filter=D`). 본문에서 그 파일을 행 번호로 인용하는
문단(§5.6 P-BAL 의 동기 · §5.7.6 의 `_normalize_odno`)은 **측정 당시의 기록**이고, 오늘의
소비자를 설명하지 않는다. 프로브 자체는 그대로 돈다 — 프로브는 그 모듈들을 import 하지 않는다.

| 축약 | 실제 경로 |
|---|---|
| `executor.py` | ⛔ `shared/execution/executor.py` — **2026-11-13 삭제** |
| `client.py` | ⛔ `shared/kis/client.py` — **2026-11-13 삭제** |
| `auth.py` | `shared/kis/auth.py` |
| `approval_cache.py` | `shared/kis/approval_cache.py` |
| `tr_ids.py` | `shared/execution/tr_ids.py` |
| `tr_ids.yaml` | `config/kis/tr_ids.yaml` |
| `streaming.yaml` | `config/streaming.yaml` |
| `common.py` · `registry.py` · `probes_*.py` · `run.py` | `tools/broker_probes/` |
| `broker_verification.py` | ⛔ `services/trading/broker_verification.py` — **2026-11 삭제(L2)** |
| `futures-legal-review.md` | `docs/runbooks/futures-legal-review.md` |

## 부록 C — 관련 문서

- 실행 계획: `docs/plans/2026-07-29-tos-phase0-p02-execution-plan.md`
- 프로브 정본·quirk 17건: `docs/plans/2026-07-29-tos-broker-capability-profile-kis-draft.md`
- 설계 #10 (bounds 10-bullet 열거 `:1168-1171`): `docs/plans/2026-07-25-tos-broker-capability-design.md`
- 인간 게이트 레지스터 (P0-2 행): `docs/plans/2026-07-29-tos-phase0-human-gate-register.md:50`
- INSTANCE: `docs/broker-profiles/KIS-BROKER-CAPABILITY-PROFILE-draft.yaml`
- bounds: `VERIFICATION-PROFILE-002.yaml` (2026-11-13 은퇴 — git 이력)
