# TOS R2.1 · R2.2 병렬 구현 보드

상태: R2.1 · R2.2 병렬 구현 보드 — 파일이 겹치지 않는 작업 아홉(M1–M5 · F1–F4), 레인(Claude · Codex · Kimi), 통합 브랜치 `r2/integration`, 물결 사이 접점, 멈춤 조건.

작성 2026-12-01 · 등급 C(계획). 설계는 [R2 설계](2026-12-01-tos-r2-measurement-and-failure-design.md),
판정 기준은 [게이트 문서](2026-12-01-tos-risk-first-gates.md). 이 문서는 설계 §5 의 묶음 여섯을
**파일이 겹치지 않는 작업 아홉**으로 다시 나눈 것이다. 붙여 넣을 지시문은
[측정 지시문](2026-12-01-tos-r2-briefs-measure.md) · [실패 시나리오 지시문](2026-12-01-tos-r2-briefs-failure.md).

## 1. 확정된 결정 (운영자 2026-12-01 «추천대로»)

| # | 결정 | 확정 |
| --- | --- | --- |
| 1 | 거래세율 · 가상 손익 슬리피지 가정 | **2026-12-02**: 주식 매도 세율 0.20%(코스피 거래세 0.05% + 농특세 0.15%). 슬리피지는 구간 1 의 실측을 볼 때까지 «미설정». 0 으로 채우지 않는다 |
| 2 | 체결 시각 정밀도 | 도구만 — 결정=봉, 전송=초, 체결=관측한 봉(1분) |
| 3 | 설계 §3 의 1 · 3 을 고칠 등급 A 설계 | **2026-12-02**: 설계 문서는 지금 쓴다(#1242 · #1243 · #1244). 커널 · 런타임 적용은 Gate 1 판정 뒤 |
| 4 | VI | R2 범위 밖. `NOT_MODELLED` 로 적는다 |
| 5 | 손절 집행 판정에 없던 두 경우 | **2026-12-02**: 게이트 문서 §3 에 `NOT_SENT` · `PARTIAL` 을 더한다 |

## 2. 작업 나눔

한 작업 = 브랜치 하나 = PR 하나. **«소유 파일» 밖은 고치지 않는다** — 이것이 병렬의 조건이다.

| ID | 작업 | 소유 파일 | 물결 | 레인 |
| --- | --- | --- | --- | --- |
| M1 | `perf` 가 전송 시각 · 부분 체결 가격 · 미해결 시간을 읽는다 | `tools/tos_cp3/perf.py` · `tests/tools/test_cp3_perf.py` | 1 | Claude |
| M2 | 비용 가정 읽기 · 비용 계산 · 가상 손익 적용 | 새 `tools/tos_cp3/costs.py` 와 그 테스트 · `hypothetical_pnl.py` 와 그 테스트 · `config/execution.yaml`(세율 키) | 1 | Codex |
| M3 | 위험 통계 · 가격 차이 순수 함수 | 새 `tools/tos_cp3/risk_stats.py` 와 그 테스트 | 1 | Kimi |
| M5 | 청산 가능 여부 · 보유 증명 상태 표시(상태판 · inspect) | `status_board.py` · `inspect_session.py` · `bars_explain.py` · `export_status.py` 와 그 테스트 | 1 | Claude |
| F1 | 설계 §3 의 1 · 3 을 고정하는 테스트 | `tos/runtime/tests/compose/test_r2_exit_*.py`(새 파일) | 1 | Claude |
| F2 | compose 시나리오 5종 | `tos/runtime/tests/compose/test_r2_scenario_*.py`(새 파일) | 1 | Claude |
| F3 | 리플레이 시나리오(갭 하락 · 연속 하락봉) | 새 `tests/tools/test_cp3_replay_r2_scenarios.py` 와 합성 고정본 | 1 | Codex |
| F4 | 선물 LONG · SHORT 거울 초안 | `tos/runtime/cp3/tests/` 의 새 테스트 · 새 고정본 트리 | 1 | Claude |
| M4 | 일지 통합 — 새 열 · 출처 · 결정가 · 손절 집행 · 계약 | `day_report.py` · `session_day.py` 와 그 테스트 · 대시보드 라우트 모델 · 화면 타입 · 계약 원문 | 2 | Claude |
| R2.3 | 계좌 위험 1단계 — 설정 · 순수 판정 · 사실 수집 · 운영자 기록 · 표면(A1 ~ A5, [작업 지시](2026-12-05-tos-r2-3-briefs.md)) | 새 `config/tos_account_risk.yaml` · 새 `tools/tos_cp3/account_risk*.py` 와 그 시험 · `perf.py`(lot 별 손익 내보내기만) · A5 에서 `status_board.py` · `export_status.py` · `day_report.py` · 대시보드 라우트 · 화면 | 3 | Claude |

- 물결 1 의 여덟은 서로의 파일을 건드리지 않으므로 동시에 돈다. M4 는 M1 · M2 · M3 가 통합 브랜치에 들어온
  뒤에 시작한다(§4 의 접점을 쓴다).
- 설계 §5 와의 대응: 묶음 1=M1, 2=M2, 3=M3+M4, 4=F1, 5=F2+F3+F4, 6=M5(+일지 줄은 M4).
- `tos/runtime/tests` · `tos/runtime/cp3/tests` 는 Claude 레인만 맡는다(외부 에이전트는 커널 · 런타임
  나무에 손대지 않는다는 2026-11-29 규칙). Codex · Kimi 의 작업은 `tools/` · `tests/tools` · 설정 키 하나다.
- R2.4(화면)는 M4 의 계약이 굳은 뒤 따로 나눈다. 여기에 없다.
- **물결 2(2026-12-02)**: 물결 1 의 여덟이 리뷰를 통과해 M4 를 넷으로 나눴다 — M6(Kimi · 집행 통계 순수 함수),
  M7(Codex · 상태 · 봉 문서의 새 키를 대시보드 모델 · 화면 타입에), M8(Claude · `inspect` 봉 줄), M4(Claude · 일지).
  지시문은 [물결 2 지시문](2026-12-02-tos-r2-wave2-briefs.md). 외부 에이전트 몫에 대시보드 모델 · 화면 타입이 더해진다.
  그 뒤 M9(Codex · 일지 키를 모델 · 타입 · 계약 원문에)와 M10(Claude · 판정 값 둘) · 세율 설정이 더해졌다(같은 문서 끝).
- **M11(2026-12-03)**: 일지 합계 단일화 — 생산자가 `strategy_summary` 와 tenant `totals.days` 를 싣고 CLI · 화면이 읽는다.
  M4 · M9 의 파일을 잇는다(Claude). 계약과 검증은 [실행 계획 §4 · §5](2026-12-03-tos-rfc-alignment-execution-plan.md).
  이에 앞서 통합 브랜치에 `main` 을 병합한다(`chore/r2-sync-main-1203`).

## 3. 브랜치와 머지

- **착수 시점(운영자 2026-12-01 확정): 12-02 운영 고정 직후.** Gate 1 을 기다리는 것은 구현 착수가 아니라
  `main` 승격이다. 게이트 문서의 «앞 게이트의 증거 없이 다음 단계를 시작하지 않는다» 는 R2 의 **적용**(main ·
  운영 도구 · 화면)에 그대로 걸린다.
- 통합 브랜치 `r2/integration` 을 **운영 고정(12-02) 뒤의 `main`** 에서 만든다. 작업 브랜치는 거기서 따고
  PR 의 기준도 거기다. 필수 체크 셋(`tos-gate` · `ruff` · `tos-firewall`)은 기준 브랜치와 무관하게 PR 에서 돈다.
- **`main` 으로는 Gate 1 판정 뒤에 한 번** 올린다(통합 브랜치 → `main` PR 하나). 이유: 운영자가 구간의 판정에 읽는
  `sts tos day` 는 메인 체크아웃의 `tools/` 로 돈다 — 구간 중에 `day_report` · `perf` 가 바뀌면 구간의 측정 도구가
  중간에 바뀐다. (2026-12-04 정정: 세션 종료 때의 일지 **내보내기**는 메인 체크아웃이 아니라 세션의 고정 리비전
  워크트리에서 돈다 — `cp3_tenant_daily.sh`. 화면 승격과 고정 이동의 순서는
  [실행 계획 §5](2026-12-03-tos-rfc-alignment-execution-plan.md).)
- 리뷰: 작업 PR 마다 작성자와 다른 Claude 측 리뷰 한 번(등급 B, 두 회차 이내). 외부 에이전트 PR 도 같다.
  외부 에이전트는 머지하지 않는다.
- 통합 브랜치가 앞서가면 작업 브랜치는 rebase 가 아니라 merge 로 따라온다(리뷰 중 이력 보존).

## 4. 물결 사이의 접점 (먼저 고정한다)

M4 가 기다리지 않고 설계를 읽을 수 있게, 물결 1 이 내놓을 모양을 여기서 정한다. 이름을 바꿔야 하면
작업자가 PR 본문에 적고 보드를 고친다.

**M1 — `perf` 의 시도(attempt) 항목에 더하는 키.** 기존 키의 이름 · 뜻 · 순서는 그대로 둔다.

| 키 | 값 | 없을 때 |
| --- | --- | --- |
| `send_started_time` | `"HHMMSS"` (KIS_MOCK 전송만) | `null` |
| `send_latency_ms` | 정수 | `null` |
| `partial_fills` | `[{quantity, avg_price, amount}]` — 관측 순서. **줄마다 그때까지의 브로커 누계**(누적 수량 · 러닝 평균 · 누적 금액)다. 줄끼리 더하지 않는다 | `[]` |
| `unresolved_waited_ms` | 그 시도의 최대 대기(하한) | `null` |

**M2 — `tools/tos_cp3/costs.py`.**

```python
@dataclass(frozen=True)
class CostAssumptions:
    commission_rate: Decimal | None      # 편도
    sell_tax_rate: Decimal | None        # 주식 매도(`cost_assumptions.stock_sell_tax_rate`). 미설정이면 None
    slippage: Decimal | None             # 가상 손익 · 리플레이에만. 미설정이면 None
    sources: dict[str, str]              # 값마다 «파일::키 경로»

def load_cost_assumptions(config_path: Path, spec_key: str) -> CostAssumptions: ...
def round_trip_costs(buy_amount: Decimal, sell_amount: Decimal,
                     a: CostAssumptions) -> dict[str, Decimal | None]:
    # {"commission": …, "tax": …, "total": …} — 필요한 율이 None 이면 그 값과 total 이 None
```

**M3 — `tools/tos_cp3/risk_stats.py`.**

```python
def drawdown_stats(daily_pnl: Sequence[Decimal | None]) -> dict[str, Decimal | int | None]:
    # {"mdd": …, "worst_day": …, "max_loss_streak": …} — None 이 하나라도 끼면 셋 다 None
def adverse_diff(side: str, reference: Decimal, price: Decimal) -> tuple[Decimal, Decimal]:
    # (원, bp). 불리한 쪽이 양수: BUY 는 price-reference, SELL 은 reference-price
```

경계: 누적의 시작점(0)도 고점 후보다. 손익 0 인 날은 손실이 아니고 연속을 끊는다. `adverse_diff` 는
반올림하지 않는다.

세 모듈 모두 `tos` · `tos_runtime` 을 import 하지 않는다. 금액은 `Decimal`, 출력 직전에만 문자열로 바꾼다.

## 5. 검사와 호스트 규율

- 작업자는 **자기 테스트 파일만** 돌린다(`pytest <파일> -q`)와 `ruff check .`, `python tools/tos_firewall_check.py`,
  `python tools/tos_redigest.py --check`, `python tools/tos_size_budget.py --check`.
- `pytest tests/tools -q`(20분쯤) · compose 전체 · `replay --golden check` 는 **통합 브랜치에서 지휘자가
  한 번에 하나씩** 돌린다. 여덟 레인이 각자 돌리면 호스트가 멈춘다(무거운 실행은 호스트 전체에서 하나).
- 공유 venv 에 `pip install` 금지, `git stash` 금지, 메인 체크아웃에서 작업 금지 — 레인마다 분리 워크트리.
- 공개 저장소다. 테스트 값은 `random.Random(seed)` 합성값만 쓴다.

## 6. 멈춤 조건

- 커널 · 런타임 소스(`tos/src` · `tos/runtime/src`)를 고쳐야 통과한다는 결론이 나오면 그 작업은 멈추고
  사실만 보고한다. 등급 A 설계로 올린다.
- F1 이 설계 §3 의 1 · 3 과 **다른** 동작을 관측하면(예: 청산이 실제로는 나간다) 테스트를 맞춰 고치지 말고
  관측한 동작을 고정한 뒤 보고한다 — 설계 문서를 고친다.
- 기존 테스트를 느슨하게 해야 통과하면 멈춘다.
- 동결 목록(새 전략 · 추세 필터 · 위험 기반 수량 · SYNTHETIC 선물 전송 · LLM 주문 도구 · 커널 재작성)에
  닿으면 멈춘다. F4 의 선물 거울은 테스트 고정본이지 출하 트리가 아니다.

## 7. 지휘

Claude Code 세션이 지휘한다: 통합 브랜치 생성, Claude 레인 서브에이전트 배정, Codex 작업 전달, 리뷰 배정,
통합 브랜치의 무거운 검사, Gate 1 뒤 `main` 승격 PR. Kimi 는 운영자가 지시문(M3)을 건네고, PR 이 열리면
지휘자가 리뷰한다.

완료: 아홉 PR 이 통합 브랜치에 들어가고, 통합 브랜치에서 §5 의 무거운 검사가 통과하고, 설계 §1.6 · §2.1 의
문장이 테스트로 확인된다. F1 의 결과는 운영자에게 따로 보고한다(설계 §3).
