# R2.1 작업 지시문 — 측정 (M1 – M5)

상태: R2.1 작업 지시문 — 공통 지시와 M1–M5 블록(붙여 넣는 용도).

작성 2026-12-01 · [병렬 보드](2026-12-01-tos-r2-parallel-board.md)의 M 작업. 설계 근거는
[R2 설계](2026-12-01-tos-r2-measurement-and-failure-design.md) §1 · §3. **「공통 지시」 + 작업 블록 하나**를
붙여 넣는다.

## 공통 지시

```text
저장소: kis_unified_sts (GitHub 공개 저장소). 먼저 루트 CLAUDE.md, tos/CLAUDE.md,
docs/plans/2026-12-01-tos-r2-parallel-board.md 를 읽는다.

브랜치: origin/r2/integration 에서 딴다. PR 의 기준도 r2/integration 이다(main 이 아니다).
분리 워크트리에서 작업한다 — 공용 체크아웃(/home/deploy/project/kis_unified_sts)에서 브랜치를 바꾸지 않는다.

소유 파일: 작업 블록에 적힌 파일만 고친다. 다른 파일을 고쳐야 하면 고치지 말고 PR 본문 «필요한 것» 에 적는다.

범위 밖(손대지 않는다):
- tos/src, tos/runtime/src (커널 · 런타임). 고쳐야 한다는 결론이 나오면 멈추고 그 사실만 보고한다.
- config/tos_runtime/ 의 출하 트리, decision_generations.yaml.
- tools/tos_cp3/runners/, tools/tos_cp3/ops/, crontab, 운영 고정 파일.
- 동결된 증인(shared/decision/setups/vwap_reversion.py, shared/strategy/exit/setup_target_exit.py 와 그 의존).
- 실전 주문 경로, SYNTHETIC 선물 전송, 새 전략 · 추세 필터 · 위험 기반 수량, LLM 주문 도구.

지켜야 할 것:
1. 방화벽: tools/ 는 tos, tos_runtime 을 import 하지 않는다.
2. 임계값 · 율 · 종목을 파이썬에 넣지 않는다. 값은 설정에서 읽고, 없으면 0 이 아니라 None(«미설정»)이다.
3. 공개 저장소다. 실제 시세 · 체결 · 손익 · 계좌 · 호스트 경로를 코드 · 테스트 · 문서 · 커밋에 넣지 않는다.
   테스트 값은 random.Random(seed) 합성값. .env*, .kis_token_* 를 읽지 않는다.
4. 문서 계약은 키를 더하기만 한다. 기존 키의 이름 · 뜻 · 순서를 바꾸지 않는다.
5. 같은 입력이면 출력 바이트가 같아야 한다(정렬 · Decimal · 시각 의존 없음).
6. 남길 «왜» 는 그 줄 위 `# SAFETY:` 한 줄. 새 검사기 · 새 의존성 · 기존 테스트 완화 금지.
7. 공유 venv 에 pip install 금지. git stash 금지. 머지하지 않는다.

확인(가벼운 것만 — 무거운 묶음은 통합 브랜치에서 지휘자가 돌린다):
  ruff check .
  python tools/tos_firewall_check.py
  python tools/tos_redigest.py --check
  python tools/tos_size_budget.py --check
  pytest <소유 테스트 파일> -q

PR 본문: 무엇을 · 왜 · 실행한 명령과 실제 결과 · 등급(B) · 수용 기준 체크리스트 · 손대지 않은 것 ·
«필요한 것». 돌리지 않은 검사는 돌리지 않았다고 적는다. 커밋은 `feat(tools/tos_cp3): …` 꼴 한국어 한 줄.
```

## M1 — `perf` 가 전송 시각 · 부분 체결 가격 · 미해결 시간을 읽는다 (Claude)

```text
브랜치 feat/r2-m1-perf-reads · 소유: tools/tos_cp3/perf.py, tests/tools/test_cp3_perf.py

지금 perf 는 잎 증거에서 전송가와 평균 체결가만 읽는다. 시도(attempt) 항목에 아래 키를 더한다(보드 §4).
- send_started_time: TRANSPORT_SEND 행의 send_started_time("HHMMSS"). 그 행이 없거나 SYNTHETIC 이면 null.
- send_latency_ms: 같은 행의 latency_ms.
- partial_fills: FILL_OBSERVED 중 부분 체결 행을 관측 순서대로 {quantity, avg_price, amount}. 지금은 수량만
  남기고 가격 · 금액을 버린다 — 버리지 않게 한다. 없으면 [].
- unresolved_waited_ms: 그 시도에 딸린 FILL_OBSERVER_OVERDUE 행의 waited_ms 최댓값. 하한이라고 이름 옆
  주석(SAFETY 한 줄)에 적는다. 없으면 null.

기존 키(상태 FILLED/NO_FILL/UNRESOLVED, reopened, pnl_krw 등)의 값은 바뀌지 않아야 한다 — 기존 테스트가
그대로 통과해야 한다. 체결 시각은 증거에 없다. 만들지 않는다.

수용 기준
- [ ] 네 키가 모든 시도 항목에 항상 있다(값이 없으면 null / []).
- [ ] 부분 체결 두 번 뒤 전량 체결인 합성 잎에서 partial_fills 가 두 줄이다. 줄은 그때까지의 누계이므로
      줄마다 avg_price × quantity == amount 이고 줄끼리 더하지 않는다(구현 중 확인된 사실로 정정).
- [ ] SYNTHETIC 잎에서 send_started_time 이 null 이다.
- [ ] 같은 잎으로 두 번 돌린 JSON 이 바이트 동일하다.
```

## M2 — 비용 가정과 비용 계산 (Codex)

```text
브랜치 feat/r2-m2-costs · 소유: tools/tos_cp3/costs.py(새 파일), tests/tools/test_cp3_costs.py(새 파일),
tools/tos_cp3/hypothetical_pnl.py, tests/tools/test_cp3_hypothetical_pnl.py, config/execution.yaml

1) costs.py — 보드 §4 의 CostAssumptions, load_cost_assumptions, round_trip_costs 를 그 서명대로 만든다.
   - 수수료는 config/execution.yaml 계약 명세에 이미 있는 commission_rate 를 읽는다. 새 키를 만들지 않는다.
     YAML 을 직접 읽고 Decimal(str(값)) 으로 바꾼다 — ContractSpec 은 이 값을 float 로 들고 있다.
   - 거래세 · 슬리피지 가정: config/execution.yaml 에 **새 최상위 블록** cost_assumptions 를 더한다:
     stock_sell_tax_rate: null, hypothetical_slippage: null. **값은 넣지 않는다** — 운영자가 정한다.
     블록 위에 `# SAFETY:` 한 줄로 «값이 없으면 비용 후 손익은 미설정으로 나온다» 를 적는다.
   - **계약 명세 블록(stock_contract_spec · futures_contract_spec) 안에는 키를 더하지 않는다.**
     shared/instruments/contract_spec.py 의 로더가 ContractSpec(name=…, **fields) 로 읽어 모르는 키에서
     TypeError 가 나고, 그러면 생산자가 기동하지 않는다. 그 로더와 기존 slippage_model 은 건드리지 않는다.
   - config/execution.yaml 전체를 엄격한 스키마로 읽는 곳이 있는지 먼저 찾아본다. 새 최상위 블록을
     거부하는 곳이 있으면 멈추고 PR 본문에 적는다.
   - sources 에는 값마다 «config/execution.yaml::<키 경로>» 를 싣는다.
2) round_trip_costs — 수수료 = (매수 금액 + 매도 금액) × 편도율, 세금 = 매도 금액 × 세율.
   필요한 율이 None 이면 그 항목과 total 이 None 이다. 0 으로 바꾸지 않는다.
3) hypothetical_pnl.py — 문서에 비용 가정 블록(쓰인 율과 sources)과 비용 후 손익 키를 **더한다**. 기존 손익
   키(hypothetical_pnl_krw)의 뜻(비용 전)과 ASSUMPTIONS 튜플(NO_FEES · NO_SLIPPAGE 포함)은 바꾸지 않는다 —
   그것은 기존 키의 가정이다. 이 문서는 선물 계약 기준이므로 세금은 해당 없음(null)이다. 슬리피지 가정이 None 이면 적용하지 않고 «미설정» 으로 적는다.
   실제 MOCK 체결에는 슬리피지 가정을 더하지 않는다 — 이 파일(가상 손익)에만 쓴다.

수용 기준
- [ ] 세율 null: commission 은 숫자, tax 와 total 은 None.
- [ ] 세율을 테스트용 임시 설정으로 주면 tax 가 매도 금액 × 세율과 Decimal 로 정확히 같다.
- [ ] hypothetical_pnl 의 기존 테스트가 수정 없이 통과하고, 새 키는 추가로만 나온다.
- [ ] python tools/tos_redigest.py --check 가 통과한다(설정 키 추가가 digest 에 닿지 않음을 확인).
- [ ] float 가 금액 계산에 들어가지 않는다.
```

## M3 — 위험 통계와 가격 차이 순수 함수 (Kimi)

```text
브랜치 feat/r2-m3-risk-stats · 소유: tools/tos_cp3/risk_stats.py(새 파일),
tests/tools/test_cp3_risk_stats.py(새 파일). 다른 파일은 고치지 않는다.

입출력만 있는 순수 모듈이다. 파일 · 시계 · 환경을 읽지 않는다. 보드 §4 의 서명대로 만든다.

1) drawdown_stats(daily_pnl) — 날짜순 일별 손익(비용 후) 열을 받아
   - mdd: 누적 손익의 고점 대비 최대 낙폭(양수, 낙폭이 없으면 0)
   - worst_day: 가장 나쁜 하루 손익(손실이면 음수)
   - max_loss_streak: 손익 < 0 인 날이 이어진 최대 일수(0 은 손실이 아니다)
   열에 None(손익을 모르는 날)이 하나라도 있으면 셋 다 None. 빈 열이면 셋 다 None.
2) adverse_diff(side, reference, price) — (원, bp) 를 돌려준다. **불리한 쪽이 양수.**
   BUY: price - reference, SELL: reference - price. bp = 차이 / reference × 10000.
   reference 가 0 이하이거나 side 가 BUY/SELL 이 아니면 ValueError.

수용 기준
- [ ] 금액은 전부 Decimal. float 연산 없음.
- [ ] 손익 열 [+, -, -, +, -] 에서 max_loss_streak = 2, 낙폭이 손으로 계산한 값과 같다.
- [ ] None 이 낀 열 → 셋 다 None. 전부 이익인 열 → mdd 0, streak 0.
- [ ] adverse_diff: BUY 를 더 비싸게 사면 양수, SELL 을 더 싸게 팔면 양수, 같은 값이면 0.
- [ ] 테스트 값은 손으로 쓴 작은 수와 random.Random(seed) 합성값만 쓴다.
```

## M5 — 청산 가능 여부와 보유 증명 상태의 표시 (Claude)

```text
브랜치 feat/r2-m5-exit-visibility · 소유: tools/tos_cp3/status_board.py, inspect_session.py,
bars_explain.py, export_status.py 와 그 테스트(tests/tools/test_cp3_status_board.py, test_cp3_inspect.py,
test_cp3_bars_explain.py, test_cp3_export_status.py). day_report.py 는 M4 가 맡는다 — 고치지 않는다.

지금: 포지션 값이 없는 봉에서 손절 · 목표 규칙은 전부 거짓이 되고 결정은 NO_ACTION 인데, 사유는 옆 행
(POSITION_CONTEXT_ABSENT 등)에 따로 있어 «관망» 으로만 읽힌다. 또 청산이 위험 단계에서 막히면 화면에는
STAGE_UNKNOWN 만 나오고 보유 증명 상태는 나오지 않는다(설계 §3 의 2 · 4).

할 일(커널의 결정 값은 바꾸지 않는다. 도구가 이미 잎에 있는 행을 이어 읽는다):
1) 봉마다 «청산 평가 가능 여부» 를 낸다: 포지션 값이 있으면 가능, 없으면 불가와 그 사유 행의 코드.
   inspect 의 봉 줄과 상태판에 «관망 · 포지션 값 없음(<사유>) · 손절 · 목표 평가 불가» 로 읽히게 한다.
2) 청산 시도가 위험 단계에서 멎은 봉에는 STAGE_UNKNOWN 옆에 그 봉의 보유 증명 상태를 잎 증거에서 찾아
   싣는다. 증거에 그 값이 없으면 «증거에 없음» 이라고 적고, 어떤 행을 찾았는지 PR 본문에 적는다.
3) export_status 의 JSON 에는 키를 더하기만 한다.

수용 기준
- [ ] 포지션 값 부재 봉의 inspect 출력에 사유 코드와 «평가 불가» 가 함께 나온다(합성 잎 테스트).
- [ ] 포지션 값이 있는 봉의 기존 출력은 바뀌지 않는다(기존 테스트 수정 없이 통과).
- [ ] 2) 의 값을 증거에서 못 찾는 경우의 출력이 테스트로 고정돼 있다.
- [ ] 화면용 문자열은 한국어, 코드는 원문 그대로.
```

## M4 — 일지 통합 (Claude · 물결 2)

```text
브랜치 feat/r2-m4-days-contract · M1 · M2 · M3 가 r2/integration 에 들어온 뒤 시작한다.
소유: tools/tos_cp3/day_report.py, session_day.py, tests/tools/test_cp3_day_report.py, test_cp3_session_day.py,
services/dashboard 의 tos-days 라우트 모델, strategy-builder-ui 의 tos-days 타입,
docs/plans/2026-11-29-kimi-ux-briefs.md 의 K1 계약 블록.

tos-days/1 에 키를 더한다(버전은 그대로 — pnl_krw 의 뜻과 pnl_basis_note 는 바꾸지 않는다).
1) source: real(KIS_MOCK 잎) · synthetic(SYNTHETIC 잎). 출처가 다른 수치는 한 합계에 넣지 않는다.
2) 비용: costs.load_cost_assumptions / round_trip_costs 로 왕복마다 수수료 · 세금 · 비용 후 손익.
   율이 None 이면 그 칸은 null 이고 문서 머리의 비용 가정 블록에 «미설정» 과 설정 경로가 나온다.
3) 위험: 세대별 날짜 열을 risk_stats.drawdown_stats 에 넣어 MDD · 최악 일일손실 · 연속 손실 일수.
   세대를 넘겨 더하지 않는다. 손익을 모르는 날이 끼면 null(«모름»).
4) 가격 차이: 결정가(전송 seq 가 이어진 봉의 가격 필드 — 이 연결은 day_report 에 이미 있다) → 전송가 →
   체결가를 risk_stats.adverse_diff 로. 봉을 못 찾으면 null.
5) 체결 상태: 전량 · 부분 · 미체결 건수. 같은 방향 재시도는 «앞 주문이 비체결로 끝난 뒤 같은 날 같은
   방향의 새 전송» 으로 세고, 키 이름에 추정임을 드러낸다.
6) 손절 집행: 손절 규칙이 발화한 날은 결정 봉 시각 · send_started_time · 체결을 관측한 봉 시각과
   게이트 문서 §3 의 값(OBSERVED · UNFILLED · QUERY_FAILED). 발화가 없으면 UNOBSERVED. 정밀도(봉 · 초)를
   키 이름이나 옆 키에 적는다.
7) 미해결: 그날 최대 unresolved_waited_ms(하한).
8) 일지의 봉 줄에도 M5 와 같은 «청산 평가 불가(<사유>)» 를 싣는다.
   M5 가 만든 status_board.exit_evaluability · day_seq_span 을 쓴다. day_report._Index 의 «이 seq 의 사유»
   조회는 부팅 경계에서 초기화하지 않아 같은 날 재시작 뒤의 봉에 앞 부팅의 사유를 물려준다(#1241 의 3) —
   한 벌로 합치고 부팅마다 PRESENT 로 되돌린다. 하루에 부팅 둘인 회귀 테스트를 양방향으로 더한다.
   위험 단계에서 멎은 봉의 보유 증명 상태(risk_stage_proof)도 같은 방식으로 싣는다.
   M1 · M3 를 쓸 때: partial_fills 의 줄은 누계다 — 더하지 않고 마지막 줄과 최종 체결의 차이로 읽는다.
   risk_stats 의 두 함수에는 Decimal 만 넘긴다(int · float 를 넘기면 타입이 섞이거나 예외가 난다).
   perf --json 은 운영자가 볼 시도만 싣는다 — 전건은 perf.read_leaf(...).attempts 로 읽는다.
9) 라우트 모델 · 화면 타입 · 계약 키 집합 테스트 · K1 계약 블록을 같은 PR 에서 맞춘다. 화면 컴포넌트는
   고치지 않는다(R2.4).

수용 기준
- [ ] 기존 키 집합을 고정한 테스트는 «더한 키» 만큼만 바뀐다.
- [ ] 세율 미설정 잎: 비용 후 칸 null, 비용 전 칸은 종전과 같은 값.
- [ ] real 과 synthetic 이 섞인 입력에서 합계가 출처별로 따로 나온다.
- [ ] 같은 입력으로 두 번 내보낸 window.json 이 바이트 동일하다.
- [ ] 구간 1 의 실제 잎으로 한 번 내보내 보고(호스트에서만, 값은 커밋하지 않는다) 깨지는 칸이 없는지 본다.
```
