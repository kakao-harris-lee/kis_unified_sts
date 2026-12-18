# config/tos_runtime/cp3-setup-d-stock-{{SYMBOL}}/

CP-3 **주식 tenant** 설정 트리 — 종목 **{{SYMBOL}}({{SYMBOL_NAME}})**.

운영자 지시 2026-11-19: 「유동성이 큰 대형주들로 최종 모의투자에서 매수/매도가 잘 동작하게
완료해」. 운영자 결정: **종목당 열린 포지션 1개**(커널의 no-pyramiding 그대로) · 슬롯 3개
이상은 **종목 3개 이상**에서 나온다 · **1주 고정 그대로**.

이 트리는 `cp3-setup-d-stock-005930/` 에서 파생됐고, 주문 경로에 관한 한 **그 트리의 README 가
정본**이다 — MOCK 주문 scope, band 원천, 체결·완결·해제, 상시 승인, 하지 않는 것까지 전부
거기 적혀 있고 이 트리도 같다. 여기에는 **다른 것만** 적는다. 전략은 다르다(아래).

## 역할: 실험 B — RSI / Williams %R 되돌림, YAML 손절·목표 켬

`docs/plans/2026-11-19-tos-usage-plan.md` §4.1 의 역할 분담(운영자 결정 2026-11-19 §8-②):
005930 카나리아(R4 프로브 유지) · 000660 실험 A(Setup D LONG, R4 끔) · **{{SYMBOL}} 실험 B**.
이 트리는 Setup D 를 쓰지 않는다 — 전략 파일도 `strategies/rsi_wr_reversion_long.strategy.yaml`
로 바뀌었고(005930 의 `setup_d_long.strategy.yaml` 은 이 트리에 **없다**), 그래서 필드 선언과
그 필드 선언이 공개하는 집합도 다르다.

규칙 순서가 뜻이다(첫 일치가 결정):

| # | 규칙 | 조건 | 결정 |
| --- | --- | --- | --- |
| 1 | `R1-ENTRY-LONG-RSI-WR` | `position.side EQ "FLAT"` ∧ `entry_window` ∧ `rsi_oversold` ∧ `wr_oversold` | ACTION — LONG OPEN (수량 1주) |
| 2 | `R4-EXIT-STOP-LOSS` | `side EQ "LONG"` ∧ `unrealized_bp LE config.stop_loss_bp` | FLAT — CLOSE |
| 3 | `R5-EXIT-TAKE-PROFIT` | `side EQ "LONG"` ∧ `unrealized_bp GE config.take_profit_bp` | FLAT — CLOSE |
| 4 | `R2-EXIT-RSI-RECOVERED` | `rsi_recovered` | FLAT — CLOSE |
| 5 | `R3-EXIT-EOD` | `eod` | FLAT — CLOSE |
| 0 | `R0-DEFAULT-NO-ACTION` | 그 밖 | NO_ACTION |

R2 는 **교차가 아니라 수준**이다 — RSI 가 50 이상인 **모든** 바에서 청산을 제안한다
(Setup D 의 `vwap_reverted` 와 같은 모양). 기록 봉 실측으로 청산 제안 바가 42.5 %(Setup D
6.2 %)이고, 포지션이 없는 바에서는 아무것도 보내지 않는다. 그 대가로 청산 송신이 한 번
실패해도 다음 바에서 다시 제안한다 — 교차로 만들면 그 한 번을 놓친 포지션이 EOD 까지 남는다.

파라미터와 근거(한 줄씩 `fields.yaml` 에 적혀 있다): RSI 창 14 · 과매도 30 · 중앙선 50
(Wilder 1978, TA-Lib `TA_RSI` 기본값) · Williams %R 창 14 · 과매도 −80(−20/−80 밴드) ·
진입창 09:15~14:45 · EOD 15:15 — 뒤 둘은 005930 트리와 같은 값이다. 지표 연산 자체는
카탈로그의 `rsi` · `williams_r`(#1119, TA-Lib 참조 구현과 비트 동치)이고, 이 PR 은 코드를
건드리지 않는다.

**임계값이 `strategy_bindings.yaml` 이 아니라 `fields.yaml` 의 `const` 인 이유.** 공개 필드는
모든 바에서 값이 있어야 하는데(`tos_runtime/marketfeed/journal.py` 는 키 하나만 비어도 폴
전체를 거부) `rsi` · `williams_r` 는 웜업 동안 값이 없고, 값 없음을 해소하는 `permissive` 는
bool 전용이다. 그래서 RSI 수치를 공개할 수 없고 비교가 선언 쪽에서 끝난다 — 이 트리의
`strategy_bindings.yaml` 이 005930 의 `z_entry_max_x1000` · `m2_probe_entry_enabled` 를
물려받지 않은 이유다(쓰지 않는 키를 남기면 기동 거부). 그 대가로 저널에는 RSI 값이 아니라
관문 bool 만 남는다: `sts tos inspect` 로 보는 것은 「어느 비교식이 막았나」이지 「RSI 가
몇이었나」가 아니다. 아래 손절·목표 두 숫자는 이 규칙의 **예외가 아니다** — 그 둘의 출처는
시세가 아니라 포지션 이름공간이고 모든 봉에서 값이 있어서, 지표와 달리 바인딩에 둘 수 있다.

## 포지션 값을 읽는 둘째 tenant

`docs/plans/2026-11-27-tos-p4-position-fields-plan.md` §3 의 둘째 적용(첫째는 000660).
이 트리도 `marketfeed.yaml::position_context` 를 켜고(카나리아 005930 과 선물 두 트리는
꺼진 채로 — 그래서 그들의 payload·환경·서명이 그대로다), 손절과 목표를 **규칙 두 개와 숫자
두 개**로 선언한다. 규칙은 위 표의 순서다.

- **R1 이 첫 자리에 남는다.** 그 target 이 `&account`·`&instrument` 앵커를 **정의**하므로
  청산 규칙을 앞으로 옮기면 YAML 이 정의 전 별칭을 만나 파일이 통째로 로드되지 않는다.
  `side EQ "FLAT"` 가드가 있어 보유 중에는 발화하지 않으니 청산을 가리지 않는다.
- **시간 청산은 없다**(운영자 결정 2026-11-28 §11 #3: `bars_held` 는 벽시계로 세므로
  주식을 다음 날로 넘기면 첫 봉에 ~1,000봉이 된다).
- **청산 가드는 `side EQ "LONG"` 이다** — `NE "FLAT"` 이 아니다. 이 전략은 롱만 열지만
  `NE "FLAT"` 은 어떤 경로로든 SHORT 가 투영된 봉을 통과시키고, 그러면 두 규칙의
  `direction: SHORT` · `position_effect: CLOSE` target 이 숏을 **키우는** 주문이 된다.
- **손절이 R2 보다 위에 있다.** R2 는 RSI 수준이라 발화가 흔한데(위 42.5 % 실측), 손절에
  닿은 봉이 동시에 RSI 회복 봉이면 기록되는 사유가 「손절」이어야 그 폭의 성과를 읽을 수
  있다. 결정 자체(FLAT CLOSE)는 둘 다 같다.
- **이름공간이 없는 봉에서는 아무것도 발화하지 않는다.** 모르는 피연산자는 연산자와
  무관하게 그 비교를 거짓으로 만든다(`tos/src/tos/dsl/vocabulary.py::eval_compare`) —
  손절·목표도, 가드가 붙은 진입도 발화하지 않는다(계획 §2 D3). R2·R3 는
  `resolved_values` 만 읽으므로 그대로다.
- 두 숫자를 바꾸는 것은 `strategy_bindings.yaml` 두 줄 + generation 재도출이다.

## 005930 트리와 다른 것

| 파일 | 다른 값 | 이유 |
| --- | --- | --- |
| `RENDER.yaml` | `tree_id` · `instrument.pattern: "{{SYMBOL}}"` · 전략 슬롯 3개의 `file` | 트리는 단일 종목이다(아래) · 전략 파일 이름이 다르다 |
| `strategies/` | `rsi_wr_reversion_long.strategy.yaml` (005930 의 `setup_d_long.strategy.yaml` 없음) — R4·R5 와 R1 의 FLAT 가드 포함 | 실험 B — 위 두 절 |
| `strategy_bindings.yaml` | `rsi_wr_reversion_long.strategy` 에 `stop_loss_bp` · `take_profit_bp` 둘뿐(005930 의 두 키는 없음) | 같은 두 절 |
| `marketfeed.yaml` | `position_context: {enabled: true, bar_interval_ms: 60000}` | 포지션 값은 트리마다 켠다 — 위 절 |
| `fields.yaml` | RSI·%R 관문과 그 임계값; Setup D 의 z·stall·reversal 필드 없음 | 같은 절 |
| `critical_input_policy.yaml` | `policy_id` · `issuer_principal_id` · 공개 필드 15 → **13** | id 는 LONG 헤더의 규칙. 필드 목록은 `fields.yaml::publish` 와 **정확히 같아야** 한다(생산자가 기동 때 비교) |
| `engine.yaml` | 주석의 정적 스텝 수 31 → **35** | 예산 64 는 그대로(35 ≤ 64) |
| `venue_constraint_policy.yaml` | `policy_id` · `scope.instruments` 슬롯 · `approved_by` · `effective_from` · 헤더의 종목·근거 | 내용이 다르니 id 도 다르다. 호가단위 사다리는 **가격대별**이라 종목과 무관하게 같다 |
| `fill_observer.yaml` | 주석의 종목·생산자 설정 경로 | 런타임이 읽는 값은 005930 과 같다 |

나머지 파일은 005930 트리와 **바이트 동일**이다 — `authority.yaml` · `calendar.yaml` ·
`broker_scopes.yaml` · `broker_facts.yaml` · `egress_coordinates.yaml` · `release.yaml` ·
`construction.yaml`(`price_field_key: close_tick_x100` — 전략이 바뀌어도 주문 가격 칸은 같다) 포함.
이 분류는 `tos/runtime/tests/compose/test_tenant_tree_stock_siblings.py` 가 파일·키 경로
단위로 고정한다.

**decision digest 는 005930 과 다르다** — 전략·바인딩이 다르기 때문이다
(`config/tos_runtime/decision_generations.yaml` 가 그 이유와 이 tenant 의 `generation`
이력을 적는다). 이 tenant 는 `generation` **3**: 1 은 11-20 에 Setup D 계약으로 태어난 잎,
2 는 실험 B 계약, 3 이 손절·목표를 더한 지금의 계약이다.
⚠ generation 이 오른 잎은 **재-genesis** 해야 배포된다(`docs/runbooks/tos-paper-boot.md`
§7.2-f-1) — 이 종목이 모의 계좌에서 비었는지 GET 으로 확인하고(남아 있으면 모의 주문으로
정리) 잎을 `archive/` 로 옮긴다. 확인과 정리는 **정규장 안에서** 한다 — 모의 매도는 시간외에
접수되지 않는다. 새 잎의 증거는 비어 있어서, 남은 주식이 있어도 `side` 는 FLAT 으로 읽힌다 —
진입이 발화하고 그 주식의 손절은 영영 발화하지 않는다. 그래서 마감 뒤에 주식이 남은 것을
알게 됐으면 잎을 **옮기지 않고** 하루 미룬다.

## 호가단위 사다리는 종목별이 아니다

`venue_constraint_policy.yaml::_model_view.shape_constraints.price_band_ticks` 는 KRX **가격대별**
호가가격단위 표(1원~9,999,999.99원 7행)다 — 유가증권시장 업무규정 시행세칙 제32조제2항제1호
가~사목. 종목코드가 아니라 **그 순간의 가격**이 칸을 고르므로 005930 과 같은 표를 쓴다.
그날의 상·하한가(기준가 ±30 %)는 정적 값이 아니라 `_runtime.band_source` 가 세션마다
band 프로브의 주식현재가 GET 으로 읽는다. 그래서 이 트리에는 종목별 실측 가격이 없다.

## 계좌는 005930 과 **같다** — 무엇이 공유되고 무엇이 안 되는가

세 주식 tenant 는 하나의 KIS 모의투자 **주식 계좌**(`.env.mock::KIS_STOCK_ACCOUNT_NO`)와
하나의 모의 앱 키를 쓴다. 그래서:

- **증인은 이미 종목으로 좁혀져 있다.** `KisStockBrokerWitness._read_order_rows` 는
  주식일별주문체결조회를 `PDNO = scope.instrument_keys[*].instrument` 로 질의하고,
  `_read_balance` 는 그 종목 집합으로 잔고 행을 거른다. 해제·복구·체결 관찰의 모든
  `WitnessScope` 는 자기 tenant 의 종목 하나만 담는다(`posttrade/fill_observer_plan.py` ·
  `posttrade/release_consumer.py` · `recovery/reconciliation.py`). 다른 tenant 의 주문은
  이 tenant 의 읽기에 **나타나지 않으므로** `ORPHAN_BROKER_ORDER` 가 되지 않는다.
  종목이 겹치지 않는 것이 그 보장의 전제다 — 한 종목에 두 tenant 를 두면 안 된다.
- **요청률은 공유된다.** `fill_observer.yaml` 머리의 «TENANT COUNT» 주석을 읽을 것:
  관찰 주기는 단일 tenant 값의 3 배다.
- **custody 는 공유하지 않는다.** 상시 승인 산출물 경로는 custody 루트 기준 고정이고
  승인은 **렌더된 설정**에 묶이므로, tenant 마다 자기 custody 루트가 있어야 한다
  (`$STATE/cp3-setup-d-stock-{{SYMBOL}}-custody`). 데이터 잎 · 세션 디렉터리 · 락 · 크론 로그도
  tenant 마다 따로다 — `tools/tos_cp3/runners/cp3_tenant_daily.sh` 의 `STOCK:<종목>` 참조.
- **현금과 `nrcvb` 는 공유된다.** 1주 × 3종목은 운영자가 확인한 주문가능현금(~₩9.9M)
  안에 넉넉히 들어간다. 모자라면 브로커가 거부하고 그 시도는 fail-closed 로 끝난다.

## 시세

`config/tos_probes/cp3-live-producer-stock-{{SYMBOL}}.yaml` 의 생산자(주식일별분봉조회
FHKST03010230, GET 전용, 실전 시세 키). 세 주식 생산자는 **같은 실전 주식 앱 키**를 쓰므로
`token_cache_dir` 을 공유한다 — 캐시된 토큰을 재사용해 「앱 키당 분당 토큰 1회」에 걸리지
않게 한다(그래서 005930 생산자와 같은 디렉터리다).
