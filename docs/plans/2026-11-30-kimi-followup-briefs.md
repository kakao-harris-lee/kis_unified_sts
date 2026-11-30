# Kimi 병행 작업 지시문 2차 — K6–K9

작성 2026-11-30 · [1차 지시문 K1–K5](2026-11-29-kimi-ux-briefs.md)(#1216 으로 머지)의 후속.
[한 바퀴 계획](2026-11-29-tos-full-loop-trial-plan.md) §6 의 받는 방식 그대로다: 작업마다 브랜치 하나 · PR 하나,
머지 전 리뷰는 이쪽의 독립 레인이 본다.

## 지금 상태 (2026-11-30 아침)

- K1–K5 는 main 에 있고 운영 스택(`/tos`)에 배포됐다. 거래 일지는 `days/window.json` 을 읽어 실제로 그려진다.
- K2(지금 포지션)의 내보내기 쪽 — 봉별 `position` · `price_scale` · 손절/목표 — 은 **이쪽에서** 잇는 중이다
  (`tools/tos_cp3/export_bars.py`, 브랜치 `feature/tos-export-bars-position`). Kimi 범위가 아니다.
- #1216 리뷰에서 남은 화면 쪽 지적이 #1218 에 모여 있다. 아래 K6 이 그것이다.

## 공통 지시

1차 문서의 「공통 지시」 블록을 **그대로** 붙인다(읽을 것 · 구조 · 지켜야 할 것 1–9 · 확인 명령 · PR 본문).
이번 차수에서 더할 것은 세 줄이다.

```text
10. `tos-days/1` 계약은 docs/plans/2026-11-29-kimi-ux-briefs.md 의 K1 블록이 진실이다. 2차 · 3차 개정까지
    읽는다(#1216 의 첫 구현은 개정 전 판으로 만들어져 HIGH 3건이 났다). 문서를 실제로 내는 쪽은
    tools/tos_cp3/day_report.py 이고, 화면의 집계는 그 도구와 같은 규칙이어야 한다(읽기만 한다).
11. 고정본은 내보내기가 실제로 내는 모양을 따른다 — 부팅 거부 날의 0 은 0, 안 돈 날은 null.
12. 세 작업은 서로 다른 파일을 주로 건드리지만 DaysJournal.tsx 는 K6 과 K8 이 함께 고친다.
    K6 을 먼저 올리고 K8 은 K6 머지 뒤 main 에서 브랜치를 딴다. K7 은 언제든 병행할 수 있다.
```

## K6 — 거래 일지 · 경고 띠 후속 (#1218)

```text
작업: #1216 리뷰 라운드 2 가 남긴 화면 쪽 지적 다섯 건을 고친다. 이슈 #1218 이 원문이다.

1. [MEDIUM] tenant 표 바닥 줄의 «깨끗한 날 n / m» 이 문서의 totals.days_clean / days_total 을 그대로 쓴다.
   입력: 4일 깨끗 + 오늘 진행 중(boot "running", clean null) → 머리 줄은 «4 / 4 (진행 중 1일 제외)» 인데
   바닥 줄은 «4 / 5» 다. 진행 중인 날이 실패한 날로 읽힌다.
   고칠 것: DaysJournal.tsx 의 DayTable 합계 행을 cleanDaysLabel(cleanDays([tenant])) 로 그린다.
   카나리아 · 신호만 tenant 의 바닥 줄은 지금 어떻게 그려지는지 먼저 확인하고(cleanDays 는 전략 tenant 만
   센다) 그 tenant 들에서 «0 / 0» 이 새로 생기지 않게 한다.
2. [LOW] 합계 행의 «깨끗한 날» 셀이 넓은 화면에서 «부팅» 열 머리 아래에 놓인다. 칸을 합쳐(colSpan) 줄 전체의
   요약으로 읽히게 하거나 머리글과 맞는 열로 옮긴다. 좁은 폭의 data-label 은 그대로 둔다.
3. [LOW] UnclosedStrip 의 «n분 전 기준» 이 오래된 문서에서 «2880분 전 기준» 으로 찍힌다.
   60분 미만은 분, 24시간 미만은 «n시간 m분 전», 그 이상은 «n일 전» 으로. 같은 표기가 필요한 다른 구역
   (StatusStrip 등)에 이미 포매터가 있으면 그것을 쓴다 — 새로 만들지 않는다.
4. [LOW] symbols 조회가 실패했는데 react-query 가 이전 data 를 쥐고 있으면 띠가 옛 문서로 그려지고
   «안 닫힌 것 확인 불가» 가 뜨지 않는다(추정 — 먼저 queries.ts 의 SymbolsRead 가 error 일 때 document 를
   어떻게 두는지 확인한다). 실제로 그렇다면: 옛 문서로 그린 띠 위에 «최신 조회 실패 — 아래는 n분 전 문서»
   한 줄을 붙인다. 띠를 숨기지 않는다. 사실이 아니면 그 경로를 고정하는 테스트만 더한다.
5. [LOW · 선택] decisionsNote() 문장에 «—» 가 두 번 나온다. «결정 12 · 전송 0 — 주문에 이르지 못했습니다 ·
   독립 승인(INDEPENDENT_APPROVAL) 단계에서 거절 · 13:02» 순서로.

합격 기준: 1 · 3 · 4 각각에 위 입력을 그대로 넣은 테스트(1 은 머리 줄과 바닥 줄이 같은 분모를 말한다는 단언),
공통 확인 명령 통과. 손대는 범위는 strategy-builder-ui/ 뿐이다. 라우트는 고치지 않는다.
```

## K7 — 남은 표 세 개를 휴대폰에서 읽기

```text
작업: K5 가 SymbolsPanel 과 DaysJournal 을 좁은 폭에서 행 카드로 접었다. 같은 화면의 표 세 개는 아직
가로 스크롤이다: BarsSummaryTable.tsx · HypotheticalTrades.tsx · DecisionEvidence.tsx
(각각 `overflow-x-auto` 래퍼 안의 <table>). 운영자가 휴대폰에서 «오늘 무엇을 사고팔았나» 를 따라 내려가면
이 셋에서 다시 옆으로 밀어야 한다.

할 것:
- 세 표를 lg 미만에서 행 카드로 접는다. 방식은 K5 그대로다 — src/app/tos/responsive.ts 의
  RESPONSIVE_CELL_CLASS 와 data-label, 숫자는 오른쪽 정렬. 새 유틸을 만들지 말고 이 상수를 쓴다.
- display 를 바꾸는 표 요소에는 role 을 명시한다(table · rowgroup · row · columnheader · rowheader · cell).
  DaysJournal.tsx 의 DayTable 이 본보기다. 암묵 role 에 기대지 않는다.
- 조작 영역(펼치기 · 링크 · 버튼)은 sm 미만에서 44px 이상(min-h-11).
- 색만으로 전달하는 정보가 없게 한다 — 손익은 부호와 글자가 함께 있어야 한다.

바꾸지 않는 것: 봉 차트(BarsChart.tsx · BarsRuleBands.tsx)와 봉 표의 가로 스크롤. 그것은 시간축이라
옆으로 미는 것이 맞다. 세 표 중 열이 봉마다 늘어나는 것(시간축 표)이 있으면 그 표는 접지 말고
PR 본문에 «접지 않은 이유» 로 적는다.

합격 기준: 표마다 role 명시 테스트(toHaveAttribute('role', …)) 하나와 좁은 폭 클래스 단언 하나,
360px 에서 문서 · body 의 scrollWidth 가 뷰포트를 넘지 않는다는 브라우저 실측을 PR 본문에,
1280px 에서 기존 표 모양이 그대로라는 확인, 공통 확인 명령 통과.
```

## K8 — 거래 일지의 날짜에서 그 날의 봉 근거로 내려가기

```text
작업: 거래 일지(DaysJournal)의 날짜 행은 «그 날 진입 1 · 청산 1 · 손절» 까지만 말한다. 운영자가 다음에 묻는
것은 «그 거래가 어느 봉에서 왜 났나» 이고, 답은 같은 화면 아래 봉 근거 구역(BarsPanel)에 이미 있다 —
그런데 지금은 SessionPicker 에서 그 tenant · 그 날짜의 세션을 손으로 다시 골라야 한다.

먼저 확인할 것:
- GET /api/tos/sessions 의 목록 항목이 tenant(tree_id) · 날짜를 어떤 필드로 싣는지
  (services/dashboard/routes/tos_bars.py::TosSessionsResponse, src/test/tosBarsFixture.ts).
- page.tsx 와 SessionPicker.tsx 가 고른 세션을 어디에 두는지(상태 · URL). 지금 방식을 따른다.

할 것:
- 날짜 행에 «이 날의 봉 근거 보기» 링크 하나. 누르면 그 tenant · 그 날짜의 세션이 선택되고 봉 근거 구역으로
  이동한다. 같은 날 세션이 둘 이상이면(장중 재시작 r2 …) 가장 늦게 시작한 것을 고르고, 몇 개 중 어느 것인지
  링크 옆에 적는다.
- 세션 목록에 그 날 · 그 tenant 가 없으면(안 돈 날 · 보관돼 내려간 날 · 목록 조회 실패) 링크를 그리지 않는다.
  죽은 링크나 다른 날로 가는 링크를 만들지 않는다.
- 선택 상태를 URL 에 두는 구조가 아니면 이 작업으로 라우팅 구조를 바꾸지 않는다 — 기존 선택 상태를 그대로 쓴다.
- 새 라우트 · 새 읽기 모델은 만들지 않는다. 날짜와 tenant 를 세션에 잇는 데 목록에 없는 필드가 필요하면
  고치지 말고 PR 본문에 «필요한 것» 으로 적는다.

합격 기준: 렌더 테스트 넷 — 세션 하나인 날(링크가 그 세션을 고른다) · 둘인 날(늦은 쪽 · «2개 중 2번째») ·
세션 없는 날(링크 없음) · 목록 조회 실패(링크 없음, 일지는 그대로 그려진다). 공통 확인 명령 통과.
손대는 범위는 strategy-builder-ui/ 뿐이다.
```

## 이번에 주지 않는 것

| 무엇 | 왜 |
| --- | --- |
| K2 내보내기(`export_bars.py`) | `tools/` 는 Kimi 범위 밖. 이쪽에서 진행 중 |
| #1217 sha 가리기 | 가리기 규칙은 `tools/tos_cp3/redact.py` 와 대시보드 쪽이 한 fixture 를 공유한다 — 한쪽만 고치면 갈린다. 이쪽에서 한 PR 로 |
| #1219 `sts tos day` 텍스트 합계 | `tools/` |
| 성과표 화면(비용 · 슬리피지 · MDD) | 계획 §6 D3 의 문서 계약이 아직 없다. D3 가 계약을 내면 그때 K9 로 적는다 |
| D5 전략 후보 초안 | 1차 배정표에 «Kimi 또는 Codex» 로 이미 있다. 이 문서는 화면 작업만 다룬다 |

## 받은 뒤에 이쪽에서 하는 일

- 독립 리뷰(등급 B) 한 번 → CI green → 머지. 두 라운드까지, 남는 것은 이슈로.
- 머지 뒤 운영 스택 재배포(`scripts/deploy_paper.sh --services "dashboard strategy-builder-ui"`)는 이쪽에서 한다.
- K6 이 머지되면 #1218 을 닫는다.
