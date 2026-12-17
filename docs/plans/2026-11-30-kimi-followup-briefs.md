# Kimi 병행 작업 지시문 2차 — K6–K10

상태: Kimi 에게 줄 `/tos` 화면 작업 2차 K6–K10(#1218 후속 · 남은 표 세 개의 휴대폰 읽기 · 일지 날짜에서 봉 근거로 내려가기 · K6–K8 리뷰 잔여와 포지션 카드의 봉 시각 · K10 선물 무전송 측정 메모(A6))과 이번에 주지 않는 것.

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

## K9 — K6–K8 리뷰 잔여와 포지션 카드의 봉 시각 (#1228 · #1222)

2026-11-30 오후 추가. K6(#1224) · K7(#1227) · K8(#1229)은 머지돼 운영 `/tos` 에 배포됐다. 세 리뷰가 남긴
화면 쪽 지적과 #1222 를 한 PR 로 받는다. 전부 `strategy-builder-ui/` 안이라 한 브랜치로 충분하다.

```text
작업: 아래 열한 건을 고친다. 원문은 이슈 #1228(본문 + 댓글 둘)과 #1222 다. A 가 먼저다.

A. 운영자가 틀리게 읽을 수 있는 것 (각각 테스트 필수)
 1. UnclosedStrip.tsx «최신 조회 실패 — 아래는 n분 전 문서» 의 n 이 멈춰 있다. age_seconds 는 마지막으로
    성공한 응답의 값이지 지금 기준이 아니다. 입력: 마지막 성공이 age_seconds 1500, 그 뒤 2시간 조회 실패
    → 계속 «25분 전 문서»(실제 약 2시간 25분).
    고칠 것: queries.ts 의 SymbolsRead 에 그 문서를 받은 시각(react-query 의 dataUpdatedAt)을 싣고, 표시할 때
    «age_seconds + (지금 − 받은 시각)» 으로 계산한다. 테스트는 시계를 고정해(vi.useFakeTimers 또는 now 인자)
    2시간 뒤 문구를 단언한다. 이 PR 에서는 UnclosedStrip 만 필수다.
 2. TenantCards.tsx «지금 포지션» 이 값이 나온 봉의 시각을 말하지 않는다(#1222). latestBarPosition 은
    position 이 있는 가장 최근 봉을 고른다 — 그 뒤 봉들에 position 이 없으면(검사가 기록을 읽지 못한 봉)
    카드가 한참 전 값을 지금 값처럼 보여 준다. 입력: 10:00 봉 held(+35bp), 10:01~15:30 봉은 position 키
    없음 → 15:30 화면이 «LONG … +35bp» 를 시각 없이 보여 준다.
    고칠 것: found.bar 의 시각을 «HH:MM 봉 기준» 으로 같이 찍는다. 그 봉이 문서의 마지막 봉이 아니면
    경고색으로 «이후 n봉은 포지션 값이 없습니다» 를 붙인다. 테스트 둘: 마지막 봉이 값을 가진 경우(시각만),
    뒤에 값 없는 봉이 이어진 경우(시각 + 경고).
 3. DaysJournal.tsx 의 sameTenantSession 이 role === 'strategy' 만 받아서 카나리아(005930, role "canary",
    세션 id `stock-r1-<날짜>`)의 날짜에는 «이 날의 봉 근거 보기» 링크가 생기지 않는다. 모의 주문을 실제로
    내는 tenant 다. 주식 분기를 strategy 또는 canary 로 넓힌다. 신호만(signal_only) tenant 인 선물
    long · short 에서 지금 링크가 그려지는지 확인하고 PR 본문에 적는다 — 봉 근거가 있으므로 있어야 한다.
 4. 3 과 함께 혼동 입력 회귀 테스트(DaysSessionLinks.test.tsx): 같은 날 `stock-r1-…`(instrument null →
    005930)과 `stock-000660-r1-…` 이 함께 있을 때 000660 tenant 는 000660 세션을, 005930 tenant 는 레거시
    세션을 고른다 / long tenant 는 같은 날의 `short-…` 를 고르지 않는다. 지금 코드는 셋 다 맞게 동작한다 —
    3 을 넓히면서 깨지지 않게 고정하는 것이다.

B. 문구 · 빈 칸
 5. UnclosedStrip: 마지막 문서에 안 닫힌 것이 0건인데 조회가 실패하면 «아래는 …» 아래에 목록이 없다
    → «마지막 문서(25분 전)에는 안 닫힌 것이 없었습니다».
 6. UnclosedStrip: 실패 상태에서 1분 미만 문서가 «1분 전 문서» 로 올려 적힌다 → «1분 이내».
 7. tosDays.ts decisionsNote: halt = {step: 'INDEPENDENT_APPROVAL', reason: null} → «… 독립 승인
    (INDEPENDENT_APPROVAL) 알 수 없음». reason 이 없으면 «… 단계에서 멈춤» 으로.
 8. DecisionEvidence.tsx «충족까지»: passed === true 이고 distance 가 없으면 좁은 폭 카드에 라벨만 있고
    값이 빈다 → '—'.

C. 넓은 화면 모양 (브라우저에서 먼저 확인하고, 사실이 아니면 «확인했고 문제없음» 으로 적는다)
 9. DecisionEvidence.tsx(이 봉의 값 · 기준) · HypotheticalTrades.tsx(포인트 · 가상 손익)의 숫자 칸은
    lg:text-right 인데 그 머리글은 왼쪽이다. 1280px 에서 실제로 어긋나 보이면 머리글에 text-right 를 붙인다.
10. RESPONSIVE_CELL_CLASS 의 lg:py-3 lg:pr-3 와 셀에 덧붙인 lg:py-2 / lg:py-1.5 / lg:pr-0 가 충돌한다.
    1280px 에서 K7 이전보다 행이 성겨졌는지 getComputedStyle 로 확인하고, 그렇다면 패딩을 상수 밖에서
    정하게 고친다. 상수 자체를 바꾸면 SymbolsPanel · DaysJournal 도 같이 변하니 그 두 표도 실측한다.
11. K8 의 링크를 누른 뒤 포커스가 봉 근거 구역으로 옮겨가지 않는다. 구역에 tabIndex={-1} 을 주고 이동 뒤
    포커스를 옮긴다.

합격 기준: A 의 네 건은 위 입력을 그대로 넣은 테스트. B 는 건마다 단언 하나. C 는 1280px · 360px 실측값을
PR 본문에. 공통 확인 명령 통과. 손대는 범위는 strategy-builder-ui/ 뿐이다 — 라우트 · tools/ 는 고치지 않는다.
```

## K10 — 측정 메모: 선물 두 트리는 왜 주문에 이르지 않는가 (한 바퀴 계획 A6)

2026-11-30 저녁 추가(운영자 지시). 화면 작업이 아니라 **읽기 전용 측정 한 장**이다. 그래서 위 「공통 지시」
대신 아래 블록이 전부다. K9(#1231)는 머지됐다.

```text
저장소: kis_unified_sts (GitHub 공개 저장소). 코드 · 설정 · 테스트는 한 줄도 고치지 않는다.
산출물은 문서 하나다: docs/plans/2026-12-01-tos-futures-no-send-memo.md (120줄 이내) + docs/plans/INDEX.md 한 줄.

배경: 선물 tenant 둘(cp3-setup-d-long · cp3-setup-d-short)은 매일 세션이 돌고 결정도 내지만 진입 → 청산이
한 번도 닫힌 적이 없다. 한 바퀴 계획(docs/plans/2026-11-29-tos-full-loop-trial-plan.md) §4 의 A6 가 그 이유를
한 장으로 적으라고 한다 — 구간 2(12-10~)에 선물을 넣을지 정하는 입력이다. 켜는 작업의 체크리스트는 이슈
#1212 에 이미 있다. 이 메모는 «무엇이 실제로 막고 있는가» 를 숫자로 대고 #1212 의 항목과 잇는다.

알아 둘 것: 두 tenant 의 전송 방식은 SYNTHETIC 이다. KIS 로 주문이 나가지 않으므로 모의투자 HTS 에 선물
거래가 없는 것은 설계다. 묻는 것은 «합성 체결조차 왜 한 건도 없는가» 다.

답할 질문 (tenant 별 · 날짜별로):
 1. 그날 봉 수, 진입 규칙(R1-ENTRY-LONG / R1-ENTRY-SHORT)이 발화한 봉 수, 청산 규칙이 발화한 봉 수.
 2. 발화한 제안이 어느 단계에서 어떤 사유로 멎었는가 — (halt_step, halt_reason) 조합별 건수.
    halt_detail 은 조합마다 대표 문장 하나만(원문 그대로, 150자 이내).
 3. 진입 규칙이 발화하지 않은 봉에서 어느 비교식이 가장 많이 막았는가 — 비교식별 거짓 비율 상위 셋.
    (`sts tos inspect <세션>` 끝의 요약이 이것을 낸다.)
 4. 원인 분류: 각 막힘을 다음 중 하나로 놓고 #1212 의 어느 항목이 그것을 푸는지 적는다.
    (가) 진입 조건이 참인 봉이 없다  (나) 거래소 허용 판정이 UNKNOWN/INADMISSIBLE — 밴드 · venue 설정
    (다) 독립 승인이 없다 — 합성 주문 클래스의 상시 승인(#1211)이 꺼져 있다
    (라) 보유가 없어 청산 명령을 만들 수 없다(진입이 없었던 결과)  (마) 그 밖 — 사유 코드를 그대로 적는다.
 5. 한 문단 결론: «#1212 의 항목이 전부 들어가면 전송에 이르는가, 그래도 남는 막힘이 있는가». 예를 들어
    LONG 의 진입 규칙이 구간 내내 0번 발화했다면 승인 · 밴드를 다 켜도 거래는 없다 — 그 경우 그렇게 적는다.
    결정(구간 2 에 넣는다/안 넣는다)은 적지 않는다. 운영자가 정한다.

읽어도 되는 것 (전부 읽기 전용):
 - 내보낸 봉 문서: ~/.local/state/tos/paper-projection/bars/long-<날짜>.json · short-<날짜>.json
   (2026-11-25 · 26 · 27 · 30 과 그 뒤에 생긴 것). 봉마다 decision_kind · decision_rule_id · rules[] ·
   evidence.halt_step / halt_reason / halt_detail 이 있다. 가장 싼 출처다 — 여기서 시작한다.
 - `sts tos inspect <세션> --json` (세션 이름은 long-YYYYMMDD · short-YYYYMMDD). 질문 3 의 비교식별 비율.
   `sts tos day --json` 의 decisions(제안 수 · 전송 수 · 마지막 정지)로 1 · 2 를 대조한다.
 - 설정: config/tos_runtime/cp3-setup-d-long/ · cp3-setup-d-short/ (strategies/ · strategy_bindings.yaml ·
   venue_constraint_policy.yaml · authority.yaml · marketfeed.yaml). 원인 분류의 근거로 인용한다.
 - 이슈 #1212 · #1211, 런북 docs/runbooks/tos-paper-boot.md 의 상시 승인 절.

하지 않는 것:
 - `.env*` · custody 디렉터리 · 토큰 캐시 · 계좌 관련 파일을 열지 않는다. KIS 를 호출하지 않는다.
 - ~/.local/state/tos 아래에 아무것도 쓰지 않는다. `export-*` · `ingest-bars --write` · `--export` 를 돌리지 않는다.
 - 세션 · cron · crontab · ~/.config/kis-probes 를 건드리지 않는다.
 - **주 체크아웃(/home/deploy/project/kis_unified_sts)에서 브랜치를 바꾸지 않는다.** 장중 내보내기 cron 과
   운영 배포가 그 작업 트리를 쓴다. `git worktree add ../wt-kimi-a6 -b docs/tos-futures-no-send-memo origin/main`
   으로 따로 연다. `sts` 는 주 체크아웃의 .venv/bin/sts 를 그대로 쓴다(읽기만 한다).
 - 공개 저장소다. 메모에 **가격 · 지수 값 · 필드 값 · 계좌 · 호스트 경로**를 옮기지 않는다. 적는 것은 건수 ·
   비율 · 단계와 사유 코드 · 규칙 id · 비교식 이름 · 시각(HH:MM)뿐이다. 내보낸 문서나 inspect 출력을
   파일로 저장해 커밋하지 않는다.
 - 무거운 테스트 · 빌드를 돌리지 않는다. 문서 PR 이라 필요 없다.

문서 모양 (R7 — 가벼운 측정 기록):
 - 머리: 무엇을 쟀나 한 문단, 잰 날짜 범위, 쓴 명령(그대로 다시 돌릴 수 있게).
 - 표 1: tenant × 날짜 — 봉 수 · 진입 발화 · 청산 발화 · 전송 수.
 - 표 2: tenant 별 (단계, 사유) 건수와 대표 문장, 원인 분류 (가)~(마), 대응하는 #1212 항목.
 - 표 3: 진입을 막은 비교식 상위 셋(tenant 별, 구간 합계).
 - 결론 한 문단(질문 5)과 «확인하지 못한 것» 목록.

참고 — 2026-11-30 하루만 미리 본 값(그대로 옮기지 말고 다시 재서 확인한다):
 LONG 364봉 중 진입 발화 0 · 청산 발화 9(전부 CANDIDATE_COMMAND_CONSTRUCTION 에서 정지).
 SHORT 365봉 중 진입 발화 8(전부 VENUE_ADMISSIBILITY_DECISION 에서 정지 — 본 한 건은 UNKNOWN) · 청산 발화 9.

PR: 브랜치 docs/tos-futures-no-send-memo, 제목 `docs(tos): 선물 두 트리가 주문에 이르지 않는 이유 — A6 측정 메모`.
본문에 무엇을 · 왜 · 쓴 명령 · 등급 C(측정 기록 — 인용한 수를 출처와 대조했다는 확인) · «하지 않은 것».
main 에 직접 푸시하지 않는다. 머지는 하지 않는다.
```

## 이번에 주지 않는 것

| 무엇 | 왜 |
| --- | --- |
| K2 내보내기(`export_bars.py`) | `tools/` 는 Kimi 범위 밖. 이쪽에서 끝냈다(#1221) |
| #1217 sha 가리기 | 가리기 규칙은 `tools/tos_cp3/redact.py` 와 대시보드 쪽이 한 fixture 를 공유한다 — 한쪽만 고치면 갈린다. 이쪽에서 끝냈다(#1226) |
| #1219 `sts tos day` 텍스트 합계 | `tools/`. 이쪽에서 끝냈다(#1225) |
| #1228 의 CLI 항목(`sts tos day` 텍스트의 tenant 별 `깨끗 n/m` 행) | `tools/` |
| 세션 목록에 `tree_id` 싣기(K8 의 선물 매칭이 tenant 이름 접미사에 기대는 것의 근원 수정) | 세션을 만드는 쪽과 라우트 계약이 함께 바뀐다. 이쪽에서 |
| #1223 가격 배수 일치 검사 | tenant 렌더 · 입장 단계. 실제 사고가 없어 보류(R5) |
| 성과표 화면(비용 · 슬리피지 · MDD) | 계획 §6 D3 의 문서 계약이 아직 없다. D3 가 계약을 내면 그때 적는다 |
| D5 전략 후보 초안 | 1차 배정표에 «Kimi 또는 Codex» 로 이미 있다. 이 문서는 화면 작업만 다룬다 |

## 받은 뒤에 이쪽에서 하는 일

- 독립 리뷰(등급 B) 한 번 → CI green → 머지. 두 라운드까지, 남는 것은 이슈로.
- 머지 뒤 운영 스택 재배포(`scripts/deploy_paper.sh --services "dashboard strategy-builder-ui"`)는 이쪽에서 한다.
- K6 이 머지되면 #1218 을 닫는다.
