# R2 물결 2 작업 지시문 — M6 · M7 · M8 · M4

상태: R2 물결 2 지시문 — M6(Kimi) · M7(Codex) · M8 · M4(Claude).

작성 2026-12-02 · 등급 C(계획). [병렬 보드](2026-12-01-tos-r2-parallel-board.md)의 물결 2. 공통 지시는
[측정 지시문](2026-12-01-tos-r2-briefs-measure.md)의 「공통 지시」 를 그대로 쓰되 **브랜치 한 줄만 바꾼다**:
통합 브랜치가 아직 없으므로(12-02 운영 고정 뒤 생성) 아래 «기준» 에 적힌 브랜치에서 딴다. PR 은 열지 않고
push 까지만 한다 — 지휘자가 리뷰한 뒤 통합 브랜치에 올린다.

물결 1 의 여덟은 전부 리뷰를 통과했다(M1 · M2 · M3 · M5 · F1 · F2 · F3 · F4).

| ID | 작업 | 레인 | 기준 브랜치 | 작업 브랜치 |
| --- | --- | --- | --- | --- |
| M6 | 체결 상태 · 재시도 추정 · 손절 집행 · 가격 경로 순수 함수 | Kimi | `feat/r2-m3-risk-stats` | `feat/r2-m6-execution-stats` |
| M7 | 상태 · 봉 문서의 새 키를 대시보드 모델과 화면 타입에 싣는다 | Codex | `feat/r2-m5-exit-visibility-sq` (+M2) | `feat/r2-m7-status-contract` |
| M8 | `inspect` 봉 줄의 «평가 불가» 문구 | Claude | `main` | `feat/r2-m8-inspect-wording` |
| M4 | 일지 통합(도구 쪽) | Claude | `main` + M1 · M2 · M3 · M5 | `feat/r2-m4-days-contract` |

M4 는 M6 을 기다리지 않는다: 비용 · 위험 · 출처 · 미해결 · 평가 불가 줄을 먼저 만들고, M6 이 리뷰를 통과하면
가격 차이 · 체결 상태 · 손절 집행 열을 M6 의 함수로 잇는다. 일지의 대시보드 모델 · 화면 타입은 M4 의 키가
굳은 뒤 따로 낸다.

## M6 — 집행 통계 순수 함수 (Kimi)

```text
저장소: kis_unified_sts (GitHub 공개 저장소). 루트 CLAUDE.md 와
docs/plans/2026-12-01-tos-r2-parallel-board.md 를 먼저 읽는다.

작업 자리: 분리 워크트리 /home/deploy/worktrees/r2-m6 (브랜치 feat/r2-m6-execution-stats, 이미 만들어져 있고
네가 쓴 tools/tos_cp3/risk_stats.py 가 들어 있다). 공용 체크아웃 /home/deploy/project/kis_unified_sts 에서는
아무것도 하지 않는다.

소유(새 파일 둘만): tools/tos_cp3/execution_stats.py, tests/tools/test_cp3_execution_stats.py.
다른 파일은 고치지 않는다. risk_stats.py 도 고치지 않는다.

입출력만 있는 순수 모듈이다. 파일 · 시계 · 환경 · 네트워크를 읽지 않는다. tos, tos_runtime 을 import 하지
않는다. 금액은 Decimal, float 연산 없음. 같은 입력이면 같은 출력.

1) classify_fill(ordered_qty: int, filled_qty: int | None) -> str
   filled_qty 가 None → "UNKNOWN". 0 → "UNFILLED". 0 < filled < ordered → "PARTIAL". filled >= ordered → "FULL".
   ordered_qty <= 0 또는 filled_qty < 0 이면 ValueError.

2) fill_state_counts(fills: Sequence[tuple[int, int | None]]) -> dict[str, int]
   (ordered_qty, filled_qty) 열을 받아 {"full": n, "partial": n, "unfilled": n, "unknown": n}.
   키 넷은 항상 있고 순서도 이 순서다. 빈 열이면 전부 0.

3) same_side_retry_count_estimated(sends: Sequence[tuple[str, int | None]]) -> int
   하루의 전송을 시간순으로 (side, filled_qty) 로 받는다. side 는 "BUY" 또는 "SELL".
   «바로 앞 전송이 같은 방향이고 체결 수량이 0» 인 전송의 개수를 센다. 앞 전송의 filled_qty 가 None(모름)
   이면 세지 않는다. 이것은 재시도의 **추정**이다(재지정 사건은 증거에 없다) — 함수 이름의 _estimated 를
   지우지 않는다. side 가 BUY/SELL 이 아니면 ValueError.

4) stop_execution(*, stop_fired: bool, sent: bool, ordered_qty: int | None,
                  filled_qty: int | None, query_failed: bool) -> str | None
   게이트 문서(docs/plans/2026-12-01-tos-risk-first-gates.md §3)의 네 값만 낸다.
   - stop_fired 가 False → "UNOBSERVED"
   - stop_fired 이고 query_failed → "QUERY_FAILED"
   - stop_fired · sent 이고 filled_qty >= ordered_qty → "OBSERVED"
   - stop_fired · sent 이고 filled_qty == 0 → "UNFILLED"
   - 그 밖(발화했으나 전송되지 않음 · 부분 체결 · 수량을 모름) → None.
     게이트 문서가 값을 정하지 않은 경우다. 새 값을 지어내지 않는다. 이 줄 위에 `# SAFETY:` 한 줄로
     «게이트 문서에 없는 경우는 값을 만들지 않고 None 으로 둔다» 를 적는다.

5) price_path(side: str, decision_price: Decimal | None, sent_price: Decimal | None,
              fill_price: Decimal | None) -> dict[str, Decimal | None]
   키 넷, 이 순서: decision_to_send_krw, decision_to_send_bp, send_to_fill_krw, send_to_fill_bp.
   risk_stats.adverse_diff(side, reference, price) 를 그대로 쓴다(불리한 쪽이 양수):
   앞의 둘은 reference=decision_price · price=sent_price, 뒤의 둘은 reference=sent_price · price=fill_price.
   구간의 두 값 중 하나라도 None 이면 그 구간의 두 키가 None. 반올림하지 않는다.
   adverse_diff 가 내는 ValueError(잘못된 side · reference <= 0)는 삼키지 않는다.

수용 기준
- [ ] 다섯 함수가 위 서명 그대로다(M4 가 이 서명으로 부른다 — 바꿔야 하면 바꾸지 말고 보고한다).
- [ ] 각 분기마다 테스트가 있다. stop_execution 은 None 이 나오는 세 경우를 각각 고정한다.
- [ ] same_side_retry_count_estimated: [BUY 0, BUY 0, BUY 1] → 2, [BUY 0, SELL 0, BUY 0] → 0,
      [BUY None, BUY 1] → 0.
- [ ] price_path: BUY 를 결정가보다 비싸게 보내면 decision_to_send 가 양수, SELL 이 전송가보다 싸게
      체결되면 send_to_fill 이 양수, fill_price None 이면 뒤의 두 키만 None.
- [ ] 테스트 값은 손으로 쓴 작은 수와 random.Random(seed) 합성값만 쓴다. 실제 시세 · 계좌 · 호스트 경로 없음.
- [ ] 임계값 · 율 · 종목을 코드에 넣지 않는다.

확인(워크트리에서, 공유 venv 의 파이썬으로 — pip install 하지 않는다):
  cd /home/deploy/worktrees/r2-m6
  PYTHONPATH=$PWD /home/deploy/project/kis_unified_sts/.venv/bin/python -m pytest \
      tests/tools/test_cp3_execution_stats.py tests/tools/test_cp3_risk_stats.py -q
  /home/deploy/project/kis_unified_sts/.venv/bin/ruff check tools/tos_cp3/execution_stats.py \
      tests/tools/test_cp3_execution_stats.py
  PYTHONPATH=$PWD /home/deploy/project/kis_unified_sts/.venv/bin/python tools/tos_firewall_check.py
  PYTHONPATH=$PWD /home/deploy/project/kis_unified_sts/.venv/bin/python tools/tos_size_budget.py --check
tests/tools 전체는 돌리지 않는다(20분쯤 걸리고 호스트에서 무거운 실행은 하나뿐이다).

마무리: 커밋 하나(`feat(tools/tos_cp3): …` 꼴 한국어 한 줄), git push -u origin feat/r2-m6-execution-stats.
PR 은 열지 않는다. 머지하지 않는다. git stash 금지. 보고: 커밋 해시, 실행한 명령과 실제 출력, 하지 못한 것.
```

## M7 — 상태 · 봉 문서의 새 키를 모델과 타입에 싣는다 (Codex)

```text
작업 자리: /home/deploy/worktrees/r2-m7 (브랜치 feat/r2-m7-status-contract — M5 와 M2 가 들어 있다).
소유: services/dashboard/routes/tos_status.py · tos_bars.py 와 그 테스트, strategy-builder-ui/src/lib/dashboard/
의 tosStatus.ts · tosBars.ts(와 그 테스트 · src/test 의 고정본). 화면 컴포넌트(src/app/tos/*.tsx)는 고치지
않는다(R2.4). tools/ · tos/ · config/ 는 고치지 않는다.

M5 와 M2 가 내보내기 문서에 더한 키가 대시보드 모델의 extra="ignore" 에서 버려진다. 그대로 통과시킨다.
- tos-status: exit_evaluability, risk_stage_proof (tools/tos_cp3/export_status.py · status_board.py 가 낸다)
- tos-bars 의 explain: 필드 항목의 position_fields (tools/tos_cp3/bars_explain.py)
- tos-bars 의 가상 손익: cost_assumptions, after_costs_excludes, hypothetical_pnl_after_costs_krw(거래 · 문서)
  (tools/tos_cp3/hypothetical_pnl.py · costs.py)

키의 이름 · 타입 · null 가능 여부는 추측하지 말고 내보내는 쪽 코드와 그 테스트에서 읽는다. 전부 선택
키로 더한다(옛 문서에는 없다 — 없으면 null/빈 값이고 응답이 깨지지 않아야 한다). 기존 키의 이름 · 뜻 ·
순서는 바꾸지 않는다. 쓰기 API · 새 라우트 · 새 의존성 · 새 컴포넌트를 더하지 않는다. 모델의 가림(_redact)
규칙을 느슨하게 하지 않는다.

수용 기준
- [ ] 새 키가 있는 문서 → 응답에 그대로 나온다. 새 키가 없는 옛 문서 → 종전 응답과 같고 새 키는 null/빈 값.
- [ ] 값이 «미설정»(null)인 비용 칸이 0 이나 빈 문자열로 바뀌지 않는다.
- [ ] TS 타입이 모델과 같은 선택 · null 을 갖는다. 기존 vitest 가 수정 없이 통과한다.
- [ ] 키 집합을 고정한 기존 테스트는 «더한 키» 만큼만 바뀐다.

확인: pytest <고친 라우트의 테스트 파일> -q (PYTHONPATH=$PWD, 공유 venv 파이썬), ruff check 고친 파일,
strategy-builder-ui 에서 npx vitest run <고친 테스트 파일>, npx tsc --noEmit. npm install 은 하지 않는다 —
node_modules 가 없으면 TS 검사는 돌리지 않았다고 적는다.
```

## M8 — `inspect` 봉 줄 (Claude)

`tos/runtime/cp3/inspect_report.py` 의 봉 줄에 포지션 값이 없는 봉을 «관망 · 포지션 값 없음(<사유>) · 손절 ·
목표 평가 불가» 로 적는다. 결정 값과 증거는 바꾸지 않는다 — 이미 잎에 있는 사유 행을 줄에 잇는 표시만이다.
포지션 값이 있는 봉의 출력은 바이트 동일해야 한다(기존 테스트 수정 없이 통과).

## M4 — 일지 통합 (Claude)

[측정 지시문](2026-12-01-tos-r2-briefs-measure.md)의 M4 블록 그대로. 범위에서 9)의 대시보드 모델 · 화면
타입만 뒤로 뺀다(키가 굳은 뒤 Codex). M2 리뷰에서 나온 두 가지를 쓴다: `CostAssumptions.sell_tax_applicable`,
문서 키 `after_costs_excludes`(슬리피지 미설정 표시).

## 게이트 문서에 값이 없던 경우 — 운영자 결정 (2026-12-02 확정)

`STOP_EXECUTION` 의 네 값은 «손절이 발화했으나 전송되지 않음» 과 «부분 체결» 을 다루지 않았다. 운영자가
값 둘을 더했다: **NOT_SENT** · **PARTIAL**([게이트 문서](2026-12-01-tos-risk-first-gates.md) §3). 구현은 M10.
일별 합치기: 마지막을 뺀 발화가 모두 UNFILLED 또는 NOT_SENT 면 마지막 발화의 판정, 앞쪽에 PARTIAL 이
낀 섞임은 null.

## 물결 2 뒤에 더해진 작업

| ID | 작업 | 레인 | 브랜치 |
| --- | --- | --- | --- |
| M9 | 일지의 새 키를 대시보드 응답 모델 · 화면 타입 · K1 계약 원문에 | Codex | `feat/r2-m9-days-contract-models`(M4 위) |
| M10 | 손절 집행 판정 NOT_SENT · PARTIAL | Claude | `feat/r2-m10-stop-verdicts`(M9 위) |
| — | 주식 매도 세율 0.20% 설정(슬리피지는 미설정 유지) | Claude | `chore/r2-cost-tax-rate`(M9 위) |
