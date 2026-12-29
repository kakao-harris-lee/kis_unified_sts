# TOS 선물 전략 YAML 단일화와 레거시 백테스트 퇴역 계획

상태: **Y0~Y2 완료(#1380 · #1383 · #1392) · Y3 진행 중 · Y4(Gate 3) 1차 판정 기각(2026-12-27)** — 레거시 Setup D 백테스트·전략 클래스·과거 성과를 퇴역시키고 tenant YAML을 생산·리플레이·연구의 단일 정본으로 완성한다. fields 시드 선언, KIS GET-only mini 데이터, 다음 봉·비용·미체결·독립 표본 검증을 Y1 동등성 → Y2 삭제 → Y3 측정 → Y4 Gate 3 순서로 진행한다. Y4 의 판정과 그 수는 [사전 등록 문서](2026-12-26-tos-gate3-setup-d-preregistration.md) §9 에 있다 — 새 가설은 새 사전 등록과 그 뒤의 세션이 있어야 한다([게이트 문서](2026-12-01-tos-risk-first-gates.md)).

- 작성: 2026-12-12 · 기준: main `6ea4b9ab99f4` · 등급 C(계획; 구현은 단계별 B/A)
- 상태: **Y0~Y2 완료(#1380 · #1383 · #1392) · Y3 진행 중 · Y4(Gate 3) 1차 판정 기각(2026-12-27)**
- 상위 계약: 루트 `CLAUDE.md`, [위험 우선 전환](2026-11-30-tos-risk-first-realignment-plan.md),
  [P2 선언형 필드](2026-11-11-tos-p2-declarative-fields.md), [P3 리플레이](2026-11-27-tos-replay-plan.md)

## 0. 결정

**과거 Setup D 백테스트 설정·전략 클래스·전용 walk-forward를 버리고, tenant YAML과
버전형 필드 카탈로그를 전략의 유일한 정본으로 만든다.** 과거 Sharpe/OOS 수치는 앞으로의
전략 채택·파라미터 선택·Gate 3 판정에 사용하지 않는다. git 이력은 참고 기록일 뿐 실행 정본이 아니다.

목표는 YAML 파일 하나로 합치는 것이 아니라, **하나의 YAML 전략 계열이 생산·리플레이·연구에서
그대로 소비되는 것**이다. KIS Lean/Strategy Builder/Backtester, 새 전략 레지스트리, 전략별
Python 클래스, 자동 최적화 도구는 도입하지 않는다. 실전 선물 주문과 증거금 투입은 영구 금지다.

2026-12-16 평가(체결 시뮬레이션 라이브러리 일곱과 공식 KIS backtester — 보고서는 호스트
`reuse-survey-20261216/research-tooling.md`) 뒤에도 이 미도입은 연구 단계까지 유지한다.
연구용 체결은 기존 `PositionSimulation` 에 더하고, 바깥에서 들이는 것은 일 단위 블록
부트스트랩 하나뿐이다(운영자 결정 2026-12-16).

## 1. 현재 문제와 완료 상태

### 1.1 확인된 사실

- `config/tos_runtime/<tree>/fields.yaml`이 지표와 대부분의 임계값을 갖고,
  `strategies/*.strategy.yaml`이 규칙을, `strategy_bindings.yaml`이 DSL 비교값을 갖는다.
- 그러나 실시간 생산자는 `config/tos_probes/cp3-live-producer*.yaml::strategy_yaml`을 통해
  다시 `config/strategies/futures/setup_d_vwap_reversion.yaml`을 읽는다.
- `tools/tos_cp3/produce_fields.py`는 `SetupDConfig`와 `SetupTargetExitConfig`를 만들고,
  `live_producer/frame.py`는 `entry_config.vol_window_bars`로 시드 길이를 정한다.
- `tools/tos_cp3/replay.py`도 `--strategy-yaml` 기본값이 같은 레거시 파일이다. 따라서 지금
  레거시 파일을 바로 지우면 생산자와 리플레이가 함께 멈춘다.
- RSI/%R 트리는 사용하지 않는 `vol_ref`를 시드 검사 때문에 선언한다
  (`config/tos_runtime/cp3-setup-d-stock-005380/fields.yaml:43-50`).
- 기존 `sts tos replay`는 동일한 선언형 필드·DSL을 쓰지만, ACTION/FLAT을 그 봉 가격에
  전량 체결한다. 비용·미체결·다음 봉 실행을 증명하지 않으므로 성과 우위 판정기가 아니다.
- 과거 walk-forward는 다른 기본값, full `101S6000`과 mini 포인트 가치, 비용 전 손익,
  비표준 Sharpe를 사용했다. 이 결과를 새 기준선으로 가져가지 않는다.

### 1.2 완료 정의

1. 실시간 생산자와 리플레이가 `config/strategies/` 및 `shared.decision.setups` 없이 부팅한다.
2. 전략 파라미터의 실행 정본은 tenant YAML뿐이며, RSI/%R의 미사용 `vol_ref`가 없다.
3. YAML 변경의 결정 diff는 기존 golden replay가 보장하고, 실제 봉 생산 결과는 고정 프레임에서
   기존과 바이트 동일하다.
4. 성과 연구는 동일 YAML 결정에 다음 봉 체결·계약 명세·수수료·슬리피지·미체결을 적용한다.
5. 실제 mini 월물별 데이터와 롤 계보가 있으며, full과 mini의 손익·데이터를 섞지 않는다.
6. 레거시 Setup D 파일과 그 전용 테스트·참조가 활성 코드·설정에서 제거된다.
7. 독립 표본과 Gate 3 사전 합격선이 없는 결과는 계속 `STRATEGY_ALPHA_UNPROVEN`이다.

## 2. KIS 공식 GitHub 조사 결과

조사 기준 저장소 리비전은 한국투자증권 공식
[`koreainvestment/open-trading-api` `f098dc73`](https://github.com/koreainvestment/open-trading-api/commit/f098dc73cd418042d74f3c09c8dc6b80ee50f6a0)다.
KIS Code Assistant MCP는 이 환경에 없어 공식 GitHub 원문을 `gh api`로 직접 대조했다.

- [선물옵션 분봉조회 예제](https://github.com/koreainvestment/open-trading-api/blob/f098dc73cd418042d74f3c09c8dc6b80ee50f6a0/examples_llm/domestic_futureoption/inquire_time_fuopchartprice/inquire_time_fuopchartprice.py):
  `FHKIF03020200`, 30초/1분, `FID_FAKE_TICK_INCU_YN=N`, 실전은 호출당 최대 102건,
  `FID_INPUT_DATE_1`·`FID_INPUT_HOUR_1`로 연속 조회한다. 현재 생산자와 같은 TR이므로
  기존 `quote_client`·파서·GET-only 키를 재사용한다.
- [분봉 응답 예제](https://github.com/koreainvestment/open-trading-api/blob/f098dc73cd418042d74f3c09c8dc6b80ee50f6a0/examples_llm/domestic_futureoption/inquire_time_fuopchartprice/chk_inquire_time_fuopchartprice.py):
  영업일·체결시각·OHLC·체결거래량을 제공한다. API 응답이 곧 완전한 데이터셋이라는 뜻은
  아니므로 중복·누락·밀도·월물을 별도 검증한다.
- [지수선물 실시간체결가](https://github.com/koreainvestment/open-trading-api/blob/f098dc73cd418042d74f3c09c8dc6b80ee50f6a0/examples_llm/domestic_futureoption/index_futures_realtime_conclusion/index_futures_realtime_conclusion.py):
  `H0IFCNT0`, 실전만 지원하며 가격·체결량·베이시스·호가를 제공한다. 이번 범위에서는
  REST 분봉 수집을 유지하고 WebSocket 전환은 하지 않는다.
- [KIS YAML 스키마](https://github.com/koreainvestment/open-trading-api/blob/f098dc73cd418042d74f3c09c8dc6b80ee50f6a0/backtester/kis_backtest/file/schema.py)와
  [평균회귀 YAML 예제](https://github.com/koreainvestment/open-trading-api/blob/f098dc73cd418042d74f3c09c8dc6b80ee50f6a0/backtester/kis_backtest/file/templates/short_term_reversal.kis.yaml):
  지표 alias, 조건, 위험, 파라미터 타입·범위·참조 검증을 YAML로 공유한다. 이 엄격한 검증
  아이디어만 참고한다.
- [KIS Backtester 안내](https://github.com/koreainvestment/open-trading-api/blob/f098dc73cd418042d74f3c09c8dc6b80ee50f6a0/backtester/README.md):
  `.kis.yaml`을 Strategy Builder와 Backtester가 공유하지만 실행은 Lean과 별도 클래스로
  변환된다. TOS의 커널·방화벽·승인 구조를 대체할 이유가 없어 채택하지 않는다.
- 선물 주문 예제도 확인했으나 호출·TR·실행 경로는 이 계획에서 사용하지 않는다. 모든 KIS
  접촉은 기존 실전 **GET-only** 시세 조회에 한정한다.

## 3. 목표 구조

```text
KIS GET-only 분봉 / 합성 고정본
              │
              ▼
tenant fields.yaml ── 동일 FieldEvaluator ──▶ journal 필드
tenant strategies/*.yaml + bindings ────────▶ 동일 evaluate_policy
marketfeed + position_context ──────────────▶ 봉별 포지션 문맥
              │
              ├─ 라이브: 기존 TOS 엔진·승인·위험 단계
              └─ 리플레이: 동일 결정 → 명시적 체결 모델 → 비용 후 연구 지표

execution.yaml: 상품·틱·승수·수수료
research YAML: 가설·기간·기준선·holdout·비용·최소 표본·합격선
```

YAML 계열의 책임은 다음과 같이 유지한다.

| 파일 | 유일한 책임 |
| --- | --- |
| `fields.yaml` | 지표 계산, 내부 관문, publish scale, 시드 요구 |
| `strategies/*.strategy.yaml` | 진입·청산 규칙, 방향, 설명 |
| `strategy_bindings.yaml` | DSL 비교 피연산자와 손절·목표 임계값 |
| `marketfeed.yaml` | 포지션 문맥 사용 여부와 봉 간격 |
| OCP·위험 YAML | 수량·명목·계좌 위험과 거부 행동 |
| `execution.yaml` | 계약 승수·틱·수수료·비용 가정 |
| `decision_generations.yaml` | 결정 계약 세대와 잎 재-genesis 판단 |

파라미터를 제3의 registry나 클래스 기본값으로 복제하지 않는다. KIS처럼 파일을 합치는 대신
기존의 전략 결정 권한과 주문·위험 권한 분리를 유지한다.

## 4. YAML 자급화 설계

### 4.1 시드 선언

`tos-fields/1`에 선택적 `seed` 블록을 추가한다. 지표 계산 카탈로그 버전은 바꾸지 않는다.

```yaml
seed:
  min_samples: 780
  sample_when: usable
  skip_first_session: true
```

- `sample_when`은 앞에 선언한 BOOL 필드여야 하고, `min_samples`는 양의 정수여야 한다.
- 생산자는 같은 `FieldEvaluator`로 `sample_when == true`인 표본을 센다. 현재 Setup D의
  780개 in-entry-window 표본과 첫 세션 제외 규칙을 그대로 유지한다.
- 시드가 부족하면 현재와 같이 기동을 거부한다. 과거 클래스 기본값이나 전용 `vol_ref` 이름은
  읽지 않는다.
- 모든 현재 트리는 동일 값으로 시작한다. 주식 생성물은 손으로 고치지 않고
  `config/tos_stock_tenants`의 원본·레이어를 고친 뒤 렌더한다.

### 4.2 생산자·리플레이

- `LiveProducerConfig.strategy_yaml`을 제거한다. 이미 필수인 CLI `--tenant-tree`가
  `fields.yaml`의 위치와 자산 구분을 제공한다.
- `load_declaration()`은 `tenant_tree`와 개장 앵커만 받는다. 기존 publish↔DSL↔Critical Input
  검사에 시드 선언 검사를 더하고, Setup D 전용 파라미터 비교는 삭제한다.
- `build_seed()`·`seed_capacity()`는 `StrategyInputs` 대신 `FieldsDocument.seed`를 받는다.
- `replay()`와 `sts tos replay`의 `--strategy-yaml` 의존을 제거하고, `_contract_spec` 같은
  공용 계약 해석은 레거시 비교 모듈 밖의 기존 생산 경로로 옮긴다.
- `produce_bars_declarative`·`evaluate_policy`·golden replay는 새로 만들지 않고 재사용한다.

### 4.3 성과·연구 계약

- 결정 시각 `t`에 계산한 신호는 가장 빨라도 `t+1` 봉에서 체결한다. 기존 당일 봉 전량 체결은
  참고 모델로만 남기고 알파 판정에 쓰지 않는다.
- 기본 연구 모델은 다음 봉 시가 체결로 단순하게 시작하되, 실제 TOS가 LIMIT라는 사실을 표시한다.
  LIMIT 미체결·부분 체결·갭 손절·재지정을 포함하는 보수 시나리오가 없으면 Gate 3를 열지 않는다.
- 체결 모델은 `PositionSimulation` 안에 둔다 — 결정이 포지션을 읽으므로 바깥 시뮬레이터에
  두면 포지션 모델이 둘이 된다.
- 연구에 쓰는 트리는 포지션 문맥(`position_context`)을 켠다.
- 손절·목표는 과거 브래킷 시뮬레이터가 아니라 YAML 규칙이 관측한 봉에서 발화하게 한다.
  다음 봉 갭은 정확한 손절가가 아니라 실제 모델의 불리한 가격으로 처리한다.
- 수수료·슬리피지는 `tools/tos_cp3/costs.py`, 일별 MDD·최악 일손실·연속 손실은
  `risk_stats.py`, 계약 승수는 `execution.yaml`을 재사용한다.
- 일별 비용 후 손익으로 Sharpe·MDD를 계산하고, 보유 중 평가손익과 미청산을 별도 보고한다.
  거래별 포인트에 `√252`를 곱한 과거 Sharpe는 쓰지 않는다.
- `decision`·`simulated`·`recorded`·`synthetic`·`MOCK`을 합산하지 않는다. 라이브 미결
  포지션 공백(`exit_first_visible_bar`·`reentry_next_bar`)도 그대로 보고한다.

## 5. KIS 데이터와 독립 검증

### 5.1 데이터 계약

- 대상은 실제 mini `A05xxxx`다. full `101xxxx`는 별도 상품 실험 없이는 입력으로 쓰지 않는다.
- 기존 생산자의 `FHKIF03020200` 조회·60초 봉·페이지·재시도·front-month 선택을 재사용해
  전체 세션을 누적한다. 새 SDK나 데이터 판매처는 추가하지 않는다.
- 호스트의 gitignored `data/market/manifest.yaml`에 월물·상품·기간·봉 수·세션 밀도·중복·
  누락·틱 위반·TR·수집 리비전·원문/정규화 해시·롤 접합을 기록한다.
- 롤 전후 서로 다른 월물임을 유지하고, 인위적 가격 차이를 실제 갭으로 합성하지 않는다.
  ATR·VWAP·시드가 월물 경계를 해석하는 규칙을 명시한다.
- 공개 저장소에는 실제 시세를 커밋하지 않는다. CI는 기존 합성 봉만 사용한다.

### 5.2 연구 절차

1. Gate 3 전에 가설 하나를 YAML 또는 계획 문서로 사전 고정한다: 기준선, IS/OOS 기간,
   마지막 holdout, 최소 독립 일자·이벤트 수, 비용, 기대값·최악 손실 합격선.
2. 파라미터 후보는 각각 완전한 tenant YAML로 만들고, IS에서만 선택한다. 자동 grid search는
   첫 단계에서 하지 않는다.
3. OOS는 선택 후 한 번 평가하고, holdout은 모든 선택·문서 조정이 끝난 뒤 한 번만 연다.
   OOS를 다시 튜닝에 사용하면 새로운 미래 기간이 필요하다.
4. Setup D는 단순 VWAP/ATR 기준선과 각 필터의 증분 기여를 LONG/SHORT·시간대·변동성·
   추세 지속 구간으로 나눠 본다. 신호 수를 늘리기 위한 임계값 완화는 하지 않는다.
5. 모든 후보와 실패 시도를 기록하고, 일 단위 블록 부트스트랩과 비용·미체결 스트레스를 본다.
   20거래일 MOCK이나 소수 왕복은 알파 증명이 아니다.

## 6. 단계별 실행

| 단계 | 작업 | 완료 조건 | 등급 |
| --- | --- | --- | --- |
| Y0 | 현재 결정·시드·고정 프레임·golden 기준선 기록 | 다섯 트리 결정, 780 표본, 생산 저널 해시 재현 | C |
| Y1 | fields `seed` 추가, 생산자·리플레이의 tenant YAML 자급화 | §4.1/4.2 완료, 결정·저널 바이트 동일, `vol_ref` 제거 | B |
| Y2 | 레거시 퇴역과 문서 정리 | §7 대상 삭제, 활성 참조 0, 전체 관련 테스트 통과 | B |
| Y3 | KIS mini 데이터와 연구 체결·비용·지표 보강 | 데이터 manifest, 다음 봉·비용·미체결·일별 지표 재현 | B |
| Y4 | Gate 3 독립 연구 | 사전 합격선 아래 IS 선택→OOS→미사용 holdout | B |

Y1~Y3는 새 전략을 추가하는 작업이 아니지만 생산 배선은 바뀌므로 활성 운영 구간 중간에는
배포하지 않는다. 고정 리비전 경계에서만 반영하고, 결정 계약이 바뀌면 잎 절차를 먼저 수행한다.
Y4는 현행 R2 측정·청산 안전과 Gate 3 사전 고정이 끝난 뒤 시작한다. 계좌 위험의 커널 적용은
별도 등급 A 설계·승인이며 이 계획이 열지 않는다.

## 7. 퇴역 대상과 유지 대상

Y1의 동등성이 입증된 뒤 Y2에서 다음을 삭제한다.

- `config/strategies/futures/setup_d_vwap_reversion.yaml`
- `scripts/analysis/walkforward_setup_d_vwap_reversion.py`
- `shared/decision/setups/vwap_reversion.py`와 전용 `tests/unit/decision/test_setup_d_*`
- `tools/tos_cp3/legacy_setup_d_driver.py`
- `produce_fields.py`의 `StrategyInputs`·`SetupDConfig`·`SetupTargetExitConfig` 의존과
  레거시 전용 생산·lineage 경로
- `fields_equivalence.py`의 레거시 비교 경로. 공용 계약 해석은 먼저 옮기고, 새로운
  declarative-vs-declarative 검사로 대체되지 않은 기능이 있으면 삭제를 멈춘다.
- 현재 문서에서 레거시 수치·설정을 실행 정본처럼 가리키는 참조

`shared/backtest/market_context_replay.py`, `shared/strategy/exit/setup_target_exit.py` 등은
이번 목표의 일괄 삭제에서 빼고 별도 import 측정 뒤에 퇴역시켰다 — 전자는 2026-12-25(#1490),
후자는 2026-12-17 에 운영 호출자 0 으로 지웠다.
과거 문서와 성과 JSON은 git 이력의 기록으로만 두고 현재 문서·판정 입력에서는 제외한다.

## 8. 검증과 중단 조건

최소 검증은 다음과 같다. 구현 범위에 맞는 기존 hermetic 테스트를 추가로 실행한다.

```bash
python -m tools.tos_cp3.replay --golden check
python scripts/tos/render_stock_tenant_trees.py
python tools/tos_firewall_check.py
python tools/tos_redigest.py --check
python tools/tos_size_budget.py --check
ruff check .
```

- Y1에서 결정·publish·생략 봉·시드 표본 수가 달라지면 **배포 중단**이다. 정답을 바꿔
  맞추지 않는다.
- RSI/%R에서 `vol_ref` 제거 전후 publish 필드와 시드 780이 같아야 한다.
- mini/full 혼합, manifest 부재, 롤 계보 불명, 비용·미체결 미설정이면 성과 판정 중단이다.
- 레거시 삭제 후 활성 코드·설정에서 위 경로와 클래스 참조가 0이어야 한다.
- 운영 리비전 불일치, 잎 재도출 불일치, 설명되지 않은 주문·중복 주문, 실전 선물 경로는
  즉시 중단한다. 이 계획의 어떤 단계도 SYNTHETIC 선물 전송을 켜지 않는다.

## 9. 확정된 기본값과 남은 운영자 결정

확정된 기본값: YAML 계열 단일 정본 · 과거 성과 폐기 · 현재 결정/780 시드 유지 · KIS Lean
미도입 · 실제 mini 사용 · GET-only · 다음 봉·비용 후 평가 · Y1 동등성 뒤 Y2 삭제다.

Y4 전에 운영자가 기존 Gate 3 절차에서 정할 값: 연구 기간과 holdout · 최소 유효 표본 ·
슬리피지·미체결 가정 · 기대값/최악 손실 합격선 · 계좌 위험 승인값이다. 이 문서가 임의로
채우지 않으며, 값이 없으면 연구 결과도 `STRATEGY_ALPHA_UNPROVEN`으로 남긴다.
