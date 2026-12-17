# Kimi 에게 줄 UX 작업 지시문 (`/tos` 운영자 화면)

상태: Kimi 에게 줄 `/tos` 화면 작업 지시문 K1–K5(거래 일지 · 포지션 표시 · 거래 없는 이유 · 안 닫힌 것 경고 · 휴대폰). `tos-days/1` 문서 계약 포함.

작성 2026-11-29 · [한 바퀴 계획](2026-11-29-tos-full-loop-trial-plan.md) §6 의 D6 · D7 · D8 과 그 주변.
작업 하나 = 브랜치 하나 = PR 하나. **「공통 지시」 전체 + 작업 하나의 블록**을 그대로 붙여 넣으면 된다.
순서 추천: K1 → K2 → K4 → K3 → K5. K1 · K2 · K4 는 서로 독립이라 동시에 줘도 된다.

## 왜 이 작업들인가

운영자는 12-03 부터 5거래일 동안 모의 거래를 손대지 않고 돌리고, 매일 저녁 «오늘 무엇을 사고팔았고 얼마였고
무엇이 안 닫혔나» 를 읽는다. 지금 화면은 오늘 하루와 봉 단위 근거는 보여 주지만 **며칠치를 한 표로**,
**지금 들고 있는 포지션과 손절까지의 거리**, **안 닫힌 주문**을 한눈에 보여 주지 않는다.

## 공통 지시 (모든 작업에 붙인다)

```text
저장소: kis_unified_sts (GitHub 공개 저장소). 이 작업은 읽기 전용 운영자 화면 `/tos` 를 고친다.

읽을 것(먼저):
- 루트 CLAUDE.md 의 「Web/API Surface」「Official Layer Names」
- strategy-builder-ui/src/app/tos/page.tsx  (화면 구성과 각 구역이 답하는 질문)
- strategy-builder-ui/src/app/tos/queries.ts (읽기 모델마다 키 하나 · 수락 단계 하나)
- strategy-builder-ui/src/lib/dashboard/tosSymbols.ts, tosBars.ts, tosGlossary.ts, tosMoney.ts
- services/dashboard/routes/tos_symbols.py  (문서를 «경로로만» 여는 읽기 전용 라우트의 본보기)
- strategy-builder-ui/src/test/tosFixture.ts, tosBarsFixture.ts (고정본 쓰는 법)

구조(바꾸지 않는다):
  호스트의 내보내기 도구(sts tos export-*)가 JSON 문서를 디렉터리에 쓴다
  → services/dashboard 의 GET 라우트가 그 파일을 경로로만 열어 pydantic 으로 검증해 돌려준다
  → strategy-builder-ui 가 react-query 로 읽어 그린다.

지켜야 할 것:
1. 화면과 API 는 읽기 전용이다. 주문 · 재시작 · 설정 변경 버튼을 만들지 않는다. POST/PUT/DELETE 라우트 금지.
2. services/ 와 strategy-builder-ui/ 는 `tos`, `tos_runtime` 을 import 하지 않는다(CI 의 방화벽이 막는다).
   `tos/`, `tools/`, `config/tos_runtime/`, `shared/`, `cli/` 는 이 작업의 범위 밖이다. 고쳐야 할 것 같으면
   고치지 말고 PR 본문에 «필요한 것» 으로 적는다.
3. 라우트는 문서가 없거나 못 읽거나 스키마가 다르면 5xx 가 아니라 `available: false` + `reason` 을 돌려준다
   (tos_symbols.py 와 같은 모양). 예외 메시지에 파일 내용 · 경로 · 계좌 모양 값을 싣지 않는다.
4. 새 읽기 모델은 queries.ts 에 키 하나와 수락 함수 하나를 더한다. 같은 문서를 두 키로 읽지 않는다.
5. 화면 문구는 한국어, 운영자가 읽는 말로 쓴다. 내부 용어(잎 · capsule · seal 등)는 `Term` 컴포넌트와
   tosGlossary.ts 로 풀어 쓴다. 상승 · 이익은 빨강, 하락 · 손실은 파랑이다(globals.css 의 --color-profit).
6. 금액은 tosMoney.ts 의 포매터를 쓴다. 손익에는 항상 «수수료 · 세금 · 슬리피지 전» 표시를 붙인다.
   모의 체결과 리플레이 가상 손익을 한 합계로 더하지 않는다.
7. 공개 저장소다. 실제 시세 · 실제 체결 · 계좌번호 · 실제 손익 숫자를 고정본이나 테스트에 넣지 않는다.
   고정본은 지어낸 값으로 만든다(가격은 100,000 근처의 둥근 수).
8. 새 의존성(npm · pip)을 더하지 않는다. 차트가 필요하면 기존 BarsChart.tsx 의 방식을 따른다.
9. 이 저장소의 git 이력 · 설정 파일에 있는 비밀값을 출력하거나 옮기지 않는다. `.env*` 를 읽지 않는다.

확인(전부 통과해야 한다):
  cd strategy-builder-ui && npm run lint && npm test && npm run build
  pytest tests/unit/dashboard -q
  ruff check services/ tests/unit/dashboard

PR 본문에 적을 것: 무엇을 · 왜 · 화면 캡처 또는 렌더된 구조 설명 · 위 명령의 결과 · 등급 B ·
«범위 밖이라 손대지 않은 것». 커밋 메시지는 `feat(ui): …` / `feat(dashboard): …` 꼴의 한국어 한 줄.
main 에 직접 푸시하지 않는다. 머지는 하지 않는다(리뷰는 다른 레인이 본다).
```

## K1 — 거래 일지: 며칠치 진입 · 청산 · 손익을 한 표로

```text
작업: `/tos` 에 「거래 일지」 구역을 더한다. tenant · 날짜별로 진입 · 청산 · 왕복 · 손익 · 보유 · 미해결을 보여 준다.

데이터 계약(새 문서 `tos-days/1` — 내보내기 도구(`sts tos day --json` · `sts tos export-days`)가
`<projection>/days/window.json` 에 **같은** 문서를 쓴다. 너는 라우트와 화면을 이 계약의 고정본으로 만든다):
{
  "schema": "tos-days/1",
  "generated_at": "2026-12-03T16:05:00+09:00",
  "window": {"from": "2026-12-03", "to": "2026-12-09"},
  "revision": {"sha": "0123abcd4567", "pinned": true,    // sha 는 null 일 수 있다(아래 ③)
               "unreadable_sessions": 0},                // 아래 ⑭
  "pnl_basis_note": "수수료·세금·슬리피지 전",
  "strategy_summary": {              // 아래 ⑲ — 전략 tenant 만의 합계. 생산자가 한 번 싣는다
    "days": {"clean": 3, "total": 4, "pending": 1},
    "transports": [
      {"transport": "KIS_MOCK", "source": "real", "tenants": 2, "round_trips": 7, "wins": 4,
       "pnl_krw": 12345, "commission_krw": null, "tax_krw": null, "pnl_after_costs_krw": null,
       "cost_contracts": ["…"], "days": {"clean": 3, "total": 4, "pending": 1}}
    ]
  },
  "tenants": [
    {"tenant": "cp3-setup-d-stock-000660", "symbol": "000660", "label": "SK하이닉스",
     "role": "strategy",            // "strategy" | "canary" | "signal_only"
     "transport": "KIS_MOCK",       // "KIS_MOCK" | "SYNTHETIC" (둘 다 null 일 수 있다)
     "error": null,                 // 잎을 읽지 못해 수를 셀 수 없을 때의 한 문장(아래 ⑩)
     "generations": [               // 아래 ⑯ — 잎 세대. 보통 하나, 규칙을 바꾼 구간에는 여럿
       {"tag": "live", "from": "2026-12-03", "to": "2026-12-09", "days_in_window": 5,
        "fills": 4, "open_quantity_end": 0, "decisions_read": true}
     ],
     "unresolved_outside_days": [], // 아래 ⑬ — 날짜 행에 설 수 없는 미해결 주문
                                    // 각 항목에 "generation_state": "live"|"archived" · "taints": bool (2차 개정)
     "unattributed_fills": [],      // 아래 ⑮ — perf 가 집계에 넣지 못한 체결(같은 두 키가 붙는다)
     "unmatched_sell_fills": [],    // 아래 ⑮
     "days": [
       {"date": "2026-12-03",
        "boot": "ok",               // "ok" | "refused" | "not_run" | "running"(아래 ⑫)
        "boot_reason": null,
        "entries": 1, "exits": 1, "round_trips": 1, "wins": 1,
        "pnl_krw": 1500, "pnl_has_limit_price_fallback": false,
        "exits_by_rule": {"R6-EXIT-TAKE-PROFIT": 1},
        "holding_at_close": 0,
        "end_check": {"outcome": "flat", "holding_qty": 0, "open_order_count": 0, "reason": null},
                                    // 아래 ⑰ — 그 저녁의 브로커 조회. null 이면 기록 없음(3차 개정)
        "unresolved": [],           // [{"side": "BUY", "qty": 1, "limit_price": 100000, "reason": "접수 불명 · …"}]
        "broker_flat_releases": [], // 아래 ⑳ — 잔고 평탄으로 푼 예약(체결 증명이 아니다 · 5차 개정)
        "broker_flat_release_refusals": [], // 아래 ⑳ — 시도했으나 원장이 거부해 남은 예약(5차 개정)
        "position_absent": [{"reason": "QUANTITY_UNSETTLED", "bars": 2}],
        "decisions": {"proposals": 12, "sends": 2,
                      "halt": {"reason": "STAGE_DENIED", "step": "INDEPENDENT_APPROVAL", "time_kst": "13:02"}},
        "leaf_generation": "live",      // 아래 ⑪ — 그 날의 수를 읽은 세대(null 일 수 있다)
        "leaf_generation_note": null,   // 아래 ⑪
        "clean": true                   // 아래 ⑫ — true | false | null(판정 보류)
       }
     ],
     "totals": {"round_trips": 1, "wins": 1, "pnl_krw": 1500, "days_clean": 1, "days_total": 1,
                "days": {"clean": 1, "total": 1, "pending": 0}}   // 아래 ⑲
    }
  ]
}
`days_clean` = 그 tenant 의 날 중 `clean === true` 인 날의 수(아래 ⑫).

계약 주석(2026-11-29 · D1 구현이 증거에서 **실제로 도출되는 것**에 맞춰 고친 자리. 바꿀 일이 생기면 이 블록을
먼저 고친다):

**2026-11-29 개정** — D1 리뷰(잎 세대·셀 수 없는 것)로 바뀐 자리. 새 키는 `tenant.generations` ·
`tenant.unresolved_outside_days` · `tenant.unattributed_fills` · `tenant.unmatched_sell_fills` ·
`revision.unreadable_sessions` · 날짜 행의 `leaf_generation` · `leaf_generation_note` · `clean`.
`boot` 에 값 하나(`"running"`)가 늘었다. `pnl_krw` 가 null 인 경우가 늘었고(①), «깨끗한 날» 의 분모에서
진행 중인 날을 뺀다(⑨ · ⑫). 지워진 키는 없다. 원칙 하나다 — **셀 수 없는 것은 0 이 아니라 모름이다**.

**2차 개정(2026-11-29)** — D1 2차 리뷰로 `clean` 의 정의가 바뀌었다. 지워진 키는 없고, `unresolved_outside_days` ·
`unattributed_fills` · `unmatched_sell_fills` 의 각 항목에 `generation_state`(`"live" | "archived"`)와
`taints`(bool)가 **늘었다**.
  **판정은 구간과 무관하다.** 같은 날은 어떤 `--from`/`--to` 로 봐도 같은 `clean` 이어야 한다(전에는 구간 밖의
  미해결 하나가 그 tenant 의 **모든** 날을 `false` 로 만들어서, 같은 날이 구간에 따라 깨끗/더럽으로 뒤집혔다).
  규칙은 세대로 갈린다. **라이브 세대**(지금 쓰는 잎)의 미해결 주문은 브로커에 아직 살아 있을 수 있어 뒷날에도
  체결될 수 있으므로 **그 날과 그 뒤의 모든 날**을 깨끗한 날에서 뺀다(잎이 그 주문을 해결로 적으면 그때부터
  빠진다). 라이브 세대에서 날을 정할 수 없는 미해결은 모든 날을 뺀다. **보관된 세대**의 미해결은 **이력**이고 자기
  날만(그 날이 구간 안일 때만) 뺀다 — 잎은 모의 계좌가 빈 것을 확인한 뒤에만 보관되고(런북 §7.2-f-1 ·
  `restart_stock_tenant.sh`) 런타임은 보관 잎을 더 추적하지 않으므로 그 주문은 증거에서 **결코** «해결됨» 이 될 수
  없다. 라이브처럼 다루면 그 tenant 의 깨끗한 날이 영구히 0 에 묶인다(005930 카나리아의 실제 상태다 — 2026-11-05 ·
  11-13 의 미해결 둘, 모의 계좌는 비어 있음을 확인). 보관된 세대의 날짜 없는 미해결은 목록에만 서고 아무 날도
  빼지 않는다. 집계 밖 체결(`unattributed_fills` · `unmatched_sell_fills`)도 같이 갈린다 — 이미 **관측된** 체결이라
  앞으로 번지지는 않고, 날이 있으면 그 날만, 라이브 세대에서 날이 없으면 그 tenant 의 모든 날을 뺀다.
  **`generation_state`** 는 그 항목이 어느 세대의 것인지다. **`taints`** 는 그 한 건이 이 구간의 어느 날을 실제로
  깨끗한 날에서 빼는지다 — 목록에 **있다**는 것과 수를 바꾼다는 것은 다르다. 구간 뒤의 날(`--to` 보다 뒤)에 열린
  미해결은 그 전 날들을 더럽히지 않으므로 `taints: false` 다. 화면은 `taints: false` 인 항목을 «이력 · 이 구간의
  깨끗한 날 수에 영향이 없다» 로 따로 묶고, tenant 합계의 경고 표시는 `taints: true` 가 하나라도 있을 때만 붙인다.
**3차 개정(2026-11-29)** — A4 리뷰로 날짜 행에 `end_check` 가 **늘었다**(아래 ⑰). 지워진 키는 없고
`clean` 의 정의에 한 항이 붙었다: 그 날 세션의 종료 점검이 `not_flat` 이거나 「모름」이면 그 날은 깨끗한 날이
아니고, `null`(기록 없음)이면 아무 영향이 없다. 「평탄」인데 증거의 `holding_at_close` 가 0 이 아니면(또는
브로커가 주식이 남았다는데 증거가 0 이면) **갈렸다는 것 자체가 발견**이라 그 날도 깨끗한 날이 아니다.
판정은 여전히 **구간과 무관**하다 — 그 날 세션 디렉터리의 성질이기 때문이다.
**4차 개정(2026-12-03)** — 일지 합계 단일화(M11)로 문서에 `strategy_summary` 와 tenant `totals.days` 가 **늘었다**(아래 ⑲ — 요약은 묶음의 이름표만 먼저 가린 tenant 블록에서 만들고, 있으면 온전해야 하며, 금액은 Decimal 합이라 표시가 한 단위 다를 수 있다).
지워지거나 뜻이 바뀐 키는 없다.
**5차 개정(2026-12-04 · 12-05 보강)** — 날짜 행에 `broker_flat_releases` 와 `broker_flat_release_refusals` 가
**늘었다**(아래 ⑳). 지워진 키는 없고 `clean` 의 정의도 그대로지만, 뜻이 한 자리에서 넓어졌다: 세대가 그 날
**해제 행만** 가지고 있어도 그 날은 그 세대의 날이다(⑪ 의 «부팅했는데 어느 세대에도 그날의 기록이 없다» 가
그 날에는 거짓이기 때문이다 — 그 세대가 그 날의 행을 가지고 있다). 화면 쪽 문구 하나를 고쳤다:
`fill_states.never_sent` 의 이름표는 CLI 일지와 같은 «브로커 미접수» 다(전에는 «미전송» 이었는데, 그 키가
세는 두 모양 중 하나는 전송이 **나간** 주문이다).
**6차 개정(2026-12-05)** — 늘거나 지워진 키는 없고 `clean` 의 정의가 **좁아졌다**: 그 날 `broker_flat_release_refusals`
에 한 건이라도 있으면 그 날은 `clean: false` 다(진행 중인 날은 그대로 `null`). 두 증거 행의 짝짓기 단위도
`command_id` 에서 `(거래일, command_id)` 로 바뀌었다 — 거부 행에 `trading_date` 가 없어 날은 바로 앞의 해제
행이 말하고, D 에 거부되고 D+1 에 풀린 예약은 D 의 거부 한 항목과 D+1 의 해제 한 항목이 된다(전에는 D 가
아무 일 없던 날로 보였다). 거부 줄의 문구도 「예약이 남아 있다」 가 아니라 아는 것만 적는다(⑳).
① `pnl_krw` 는 `number | null` 이다. `null` 은 ⑴ 체결 가격을 모르는 날(증거에 가격이 없는 체결이 섞인 날),
  ⑵ 실현 손익이라는 것이 **없는 tenant**(전송이 주문에 이르지 않는 `signal_only`), ⑶ 세션이 아예 없는 날
  (`boot: "not_run"` — 아무것도 측정하지 않았다), ⑷ 부팅했는데 어느 세대에도 그 날의 기록이 없는 날(⑪),
  ⑸ 아직 체결이 하나도 없는 진행 중인 날(⑫)이다. 0 을 쓰지 않는다 — 0 은 «오늘 본전» 으로 읽힌다.
  `totals.pnl_krw` 도 같다(구간의 어느 날이 null 이면 합계도 null). 부팅이 거부된 날의 0 은 0 이다 —
  러너가 «잎을 열지 않았다» 를 적었고 그것이 그 0 의 근거다(그 날은 `clean: false` 다).
② `decisions` 는 새 키다. `proposals` = 그날 **결정된 제안** 수, `sends` = 봉인된 주문 수, `halt` = 그날 마지막
  흐름 정지(없으면 null). 제안이 있고 전송이 0 인 날은 «거래 없음» 이 아니라 «주문에 이르지 못함» 이다 —
  선물 두 트리가 늘 그렇고, 화면은 그 줄을 그렇게 적어야 한다(예: «결정 12 · 전송 0 — INDEPENDENT_APPROVAL»).
  그런 tenant 의 `entries` · `exits` · `round_trips` 는 0 이고, 그 0 은 «체결이 없었다» 라는 뜻일 뿐이다.
③ `revision.sha` 는 호스트의 고정 파일(`~/.config/kis-probes/tos-session-ref`, 환경변수 `CP3_DAILY_SESSION_REF` 로
  덮을 수 있다)이 가리키는 커밋이고, 그 파일이 없으면 구간의 세션이 실제로 돈 리비전(세션의
  `finality.yaml::source_revision`)이다. 둘 다 없으면 `null`. `pinned` 는 «고정 파일이 있고 구간의 모든 세션이
  그 커밋에서 돌았다» 다 — false 면 구간 중 리비전이 바뀌었거나 고정이 없었거나 **어떤 세션의 리비전을 읽지
  못했다**(⑭)는 뜻이고, 화면은 경고한다.
④ `exits_by_rule` 은 **빈 객체일 수 있다**. 청산을 닫은 규칙 id 는 durable evidence 에 없다(런타임이 적지
  않는다 — `session_inputs.build_live_lineage` 의 `rule_id`: always null). 내보낸 봉 문서
  (`<projection>/bars/<session>.json`)가 있는 날만 규칙별로 갈린다. 값의 합이 `exits` 보다 작을 수 있고, 그
  차이는 «규칙 미상» 이다 — 0 으로 그리지 말고 미상으로 그린다.
⑤ `holding_at_close` 는 그날 마감에 **TOS 원장이 아는 미청산 수량**(FIFO)이다. 체결이 없는 날에도 직전에
  남아 있던 수량이 그대로 적힌다(익일 보유가 사라지지 않게). 브로커 잔고 조회가 아니다.
⑥ `unresolved[].limit_price` 와 `qty` 는 null 일 수 있다(증거가 그 값을 담지 않은 주문). `reason` 은
  `sts tos perf` 의 «집계 밖» 과 **같은 문장**이다.
⑦ `position_absent[].bars` 는 그 사유가 서 있는 동안 **결정이 돈 봉 수**다(행 수가 아니다 — 사유는 변할 때만
  기록된다).
⑧ `label` 은 종목명(`config/tos_stock_tenants/TENANTS.yaml`)이고, 선언이 없는 트리(선물)는 null 이다.
⑨ 맨 위 «깨끗한 날 n / m» 은 **전략 tenant 의 날**이다 — 그 날의 전략 tenant 행이 모두 `clean === true` 면
  한 날로 세고, m 은 전략 tenant 의 거래일 수에서 **판정 보류인 날**(그 날의 어느 행도 false 가 아니고 하나
  이상이 `clean === null`)을 뺀 수다. 화면은 그 수를 «깨끗한 날 3 / 4 (진행 중 1일 제외)» 처럼 적는다.
  tenant 마다의 `days_clean` 을 더하지 않는다(세 tenant 가 도는 날이 세 날이 된다). 행은 그 tenant 의 캘린더가
  말하는 **거래일**만 난다(주말·휴장일은 행이 없다).
⑩ tenant 에 `error`(새 키)가 있다. 그 tenant 의 **어떤 세대의 체결을** 읽지 못해 수를 셀 수 없을 때의 한
  문장이고, 그때 그 tenant 의 `pnl_krw` 는 전부 null 이고 `days_clean` 은 0 이다. 0 원 · 깨끗한 날로 그리면
  «셀 수 없는 구간» 이 «성과 0 · 무사고» 로 읽힌다. 화면은 그 블록에 경고를 띄운다.
⑪ 날짜 행에 `leaf_generation` · `leaf_generation_note` 가 있다. 규칙을 바꿔 잎을 새로 열면 이전 잎은
  `archive/<종목>.<꼬리표>` 로 가고 **새 잎이 같은 자리에 생긴다** — 세션이 적은 잎 경로는 그대로이므로 그 전
  날들이 새 잎에서 «거래 0 · 손익 0 · 깨끗» 으로 읽혔다(2026-11-29 리뷰의 HIGH). 도구는 이제 세대를 전부 찾아
  날마다 **그 날의 기록을 가진 세대**에서 수를 읽는다. `leaf_generation` 은 그 세대의 꼬리표(라이브 잎은
  `"live"`)이고, **null** 이면 ⑴ 한 날에 두 세대 이상이 걸쳤거나(장중 재창세 — 수는 합치고 손익은 전부 알 때만
  더한다) ⑵ 어느 세대에도 그 날의 기록이 없다(부팅했는데 기록이 없으면 그 날은 **모름**이다 — `pnl_krw` null ·
  `clean: false` · 종료코드 1). `leaf_generation_note` 는 그 두 경우와 세대가 바뀐 날(«새 잎 — 이전 세대 … 는
  여기서 끝난다»)에 뜨는 한 문장이다. FIFO 와 보유는 세대를 넘지 않는다 — 새 잎은 빈 장부로 시작하므로, 이전
  세대가 미청산으로 끝났으면 그 사실을 이 문장이 적고 그 날은 깨끗한 날이 아니다.
⑫ 날짜 행에 `clean`(`true | false | null`)이 있다. 판정의 **단일 정의**다 — 화면은 다시 계산하지 말고 이 값을
  쓴다. `true` 는 부팅 ok · 보유 0 · 그 날의 집계 밖 체결 없음 · 세대 경계의 미청산 없음 · 잎을 읽지 못한 tenant
  아님(⑩) · 그 날을 더럽히는 미해결 없음(2차 개정의 세대 규칙 — 라이브는 그 날부터 앞으로, 보관은 그 날만) ·
  그 저녁의 종료 점검이 「모름」도 `not_flat` 도 아니고 증거와 갈리지도 않음(3차 개정 · ⑰) ·
  그 날 거부로 끝난 잔고 평탄 해제 시도 없음(6차 개정 · ⑳)이다. `null` 은 **아직 판정할 수 없는 날**(세션이 그 날 아직 끝나지 않았다)이고
  그때 `boot` 은 새 값 `"running"` 이다(아직 부팅 전인 오늘 아침도 이 값이다 — 지난 날짜의 비종료 세션은
  `"refused"` 다). 화면은 «진행 중» 으로 그리고 깨끗/더럽 어느 쪽으로도 세지 않는다.
⑬ tenant 에 `unresolved_outside_days` 가 있다. 날짜 행에 설 수 없는 미해결 주문이다 —
  `{"date": "2026-12-02"|null, "side", "qty", "limit_price", "reason", "why", "leaf_generation",
  "generation_state", "taints"}` 이고 `why` 는 «구간 이전부터 열려 있다» · «구간 뒤의 날이다» · «구간 안이지만 그
  tenant 의 거래일 행이 아니다» · «날짜를 정할 수 없다» 중 하나다. 전에는 이것들이 조용히 버려져서 «구간 전부
  미해결 0» 이 됐다. 판정에 미치는 영향은 항목마다 `taints` 가 말한다(2차 개정) — 목록이 비어 있지 않다는 것만으로
  그 tenant 의 모든 날을 `false` 로 만들지 **않는다**. 화면은 `taints: true` 가 하나라도 있을 때 경고를 띄운다.
⑭ `revision.unreadable_sessions` 는 구간에서 **부팅한** 세션 중 리비전을 읽지 못한 수다. `pinned` 는 이제
  «고정 파일이 있고, 리비전을 읽지 못한 세션이 0 이고, 읽힌 리비전이 모두 그 커밋» 일 때만 true 다 — 전에는
  읽히지 않은 세션이 조용히 무시돼서 «읽힌 것 중에 다른 게 없다» 가 «고정됨» 으로 적혔다.
⑮ tenant 에 `unattributed_fills` · `unmatched_sell_fills` 가 있다
  (`{"date": …|null, "side", "qty", "reason", "leaf_generation", "generation_state", "taints"}`).
  `sts tos perf` 의 «집계 밖» 과 같은 것이고, 전에는 날짜 행까지 오지 않아 그 날이 «왕복 0 · 깨끗» 으로 읽혔다.
  날이 있는 항목은 **그 날**을 `clean: false` 로 만들고, 날이 없는 항목은 **라이브 세대의 것일 때만** 그 tenant 의
  모든 날을 `clean: false` 로 만든다(2차 개정 — 보관된 세대의 것은 이력이다). `taints` 가 그 결과다.
⑯ tenant 에 `generations` 가 있다 — 찾은 잎 세대 전부(오래된 것부터). `decisions_read` 가 false 인 세대는
  구간에 닿지 않아 **체결만** 읽은 세대다(결정·전송·포지션 사유를 세지 않았다는 뜻이고, 그 세대의 날은 구간
  안에 없다). 세대가 하나뿐이면 화면은 이 블록을 그리지 않아도 된다.
⑰ 날짜 행에 `end_check` 가 있다(3차 개정) — 그 저녁 cron 래퍼가 모의 계좌를 **조회해서** 적은 것이고
  (`<세션>/session_end_check.json` · 런북 §7.2-f-2), ⑤ 의 `holding_at_close` 와 **다른 출처**다(그쪽은 TOS
  원장의 FIFO). `{"outcome": "flat"|"not_flat"|"unknown", "holding_qty": number|null,
  "open_order_count": number|null, "reason": string|null}` 이거나 **`null`** 이고, `null` 은 「기록이 없다」다 —
  이 점검 전의 날이거나 물어볼 브로커가 없는 선물 tenant 다(그 날들의 판정은 전과 같다). `holding_qty` ·
  `open_order_count` 의 `null` 은 **모름**이고 0 이 아니다. `reason` 은 조회가 아예 돌지 않은 이유로,
  `"interrupted"`(세션이 점검 전에 끊겼다) · `"tool_absent"`(그 리비전에 점검 도구가 없다) ·
  `"unreadable_record"`(기록이 아는 모양이 아니다 — 그런 기록은 **결코** 평탄으로 읽지 않는다)다.
  화면은 `flat` 이고 ⑤ 와 어긋나지 않는 날에는 **아무것도 그리지 않고**(괜찮은 저녁은 조용하다), 그 밖의
  날은 한 줄 적는다. 갈린 날은 «증거와 브로커 조회가 어긋난다» 로 적고 두 수를 나란히 보인다.

⑱ M4가 더한 비용·위험·집행 키도 같은 `tos-days/1` 계약을 쓴다. 아래 키는 중첩 키까지 모두 생략하거나
  null로 보낼 수 있다. 옛 문서에 없는 키는 대시보드에서 null이다. 0은 관측하거나 계산한 값이고, 빈 목록은
  목록을 냈지만 항목이 없다는 뜻이다. 표의 금액·가격·bp는 소수를 허용하는 JSON 수다.

| 위치 | 더한 키와 타입 | 값과 null의 뜻 |
| --- | --- | --- |
| 문서 | `cost_assumptions` 객체 | 이 문서를 계산할 때 쓴 비용 가정. null이면 가정 블록이 없다. |
| cost_assumptions | `contracts` 객체 배열, `after_costs_excludes` 문자열 배열 | 사용한 계약별 가정과 비용 후 손익에서 제외한 항목. |
| contracts[] | `contract`, `commission_rate`, `sell_tax_rate`, `slippage` 문자열 | 계약 식별자와 십진 문자열로 기록한 율. 율이 null이면 미설정이거나 해당 세금이 적용되지 않는다. |
| contracts[] | `sell_tax_applicable` 불리언, `sources` 문자열→문자열 맵, `unset` 문자열 배열 | 매도세 적용 여부, 각 율의 설정 출처, 적용 대상 중 미설정인 키. |
| tenant | `source`, `cost_contract` 문자열 | 전송 방식이 가리키는 체결 출처와 머리의 계약 식별자. 각각 출처 또는 계약을 식별할 수 없으면 null. |
| generations[] | `risk` 객체 | 해당 세대의 비용 후 일별 손익으로 계산한 위험 통계. |
| risk | `days_counted`, `max_loss_streak_days` 정수, `mdd_krw`, `worst_day_krw` 금액, `basis_note` 문자열 | 대상 일수, 최장 연속 손실 일수, 최대 낙폭, 최악 일손익, 계산 기준. 대상 일이 없거나 손익을 모르는 날이 끼면 세 통계는 null이다. |
| days[] 및 totals | `commission_krw`, `tax_krw`, `pnl_after_costs_krw` 금액 | 닫힌 왕복의 수수료·세금·비용 후 손익. 필요한 율이나 손익을 모르면 해당 칸은 null. 날짜값이 하나라도 미상이면 그 칸의 합계도 null이다. |
| days[] | `unresolved_waited_ms_max_lower_bound` 정수 | 기록된 최대 대기 시간의 하한(ms). 대기 기록이 없으면 null. |
| days[] | `exit_evaluability` 객체 | 청산 평가 가능 여부. 포지션 사유 행이 없으면 null. |
| exit_evaluability | `bars`, `possible`, `impossible`, `unrecorded` 정수, `impossible_by_reason` 문자열→정수 맵 | 전체 봉 수와 가능·불가능·미기록 봉 수, 불가능 사유별 봉 수. |
| days[] | `risk_stage_proof` 객체 | 위험 단계에서 멎은 봉의 보유 증명. 대상 봉이 없으면 null. |
| risk_stage_proof | `bars`, `without_close_effect` 정수, `by_proof_status` 문자열→정수 맵 | 대상 봉 수, 청산 효과가 없는 봉 수, 증명 상태별 봉 수. |
| days[] | `price_paths` 객체 배열 | 전송별 가격 경로. 브로커 미접수 주문은 이 목록에서 빠진다. |
| price_paths[] | `side`, `decision_bar_id`, `decision_bar_precision` 문자열 | 방향, 결정 봉과 정밀도. 대응하는 봉을 모르면 식별자는 null. |
| price_paths[] | `decision_price_krw`, `sent_price_krw`, `fill_price_krw`, `decision_to_send_krw`, `decision_to_send_bp`, `send_to_fill_krw`, `send_to_fill_bp` 수 | 결정·전송·체결 가격과 두 구간의 차이(불리한 쪽이 양수). 관측하지 못한 가격과 그 가격이 필요한 차이는 null. |
| days[] | `fill_states` 객체 | 그날의 체결 상태와 재시도 집계. |
| fill_states | `full`, `partial`, `unfilled`, `unknown`, `never_sent`, `attempts_unreadable`, `same_side_retries_estimated` 정수 | 전량·부분·미체결·결과 미상 전송, 별도로 센 브로커 미접수 주문, 판독 불가 전송, 같은 방향 재시도 추정 건수. |
| days[] | `stop_execution` 객체 | 그날의 손절 규칙·증거 범위·판정과 개별 발화. |
| stop_execution | `rule_ids_declared`, `stop_rule_in_tree`, `decision_bars_covered` 불리언, `verdict` 문자열, `firings` 객체 배열 | 규칙 선언 여부, 트리에 규칙이 있는지(판독 불가면 null), 결정 봉 전체가 확인됐는지. 판정값은 여섯 — `UNOBSERVED`(발화 없음) · `OBSERVED`(전량 체결 관측) · `UNFILLED`(그날 닫히지 않음) · `QUERY_FAILED`(결과를 조회하지 못함) · `NOT_SENT`(발화했으나 주문이 나가지 않음) · `PARTIAL`(일부만 체결). 미실행·봉이 돌지 않은 부팅 거부(부팅한 뒤 장중에 죽거나 rc 가 불량한 날은 봉이 돌았으므로 판정한다)·진행 중(세션이 닫히기 전에는 발화별 판정만 읽는다)·규칙 부재·증거 부족(그 날 뒤에 트리의 규칙이 바뀐 경우와, 봉인 행을 다 읽지 못한 세대가 그 날에 있는 경우를 포함한다)·여러 세대 또는 합칠 수 없는 발화 결과이면 일별 판정은 null. |
| firings[] | `rule_id`, `leaf_generation`, `decision_bar_id`, `decision_bar_precision`, `send_started_time`, `send_started_time_precision`, `fill_observed_bar_id`, `fill_observed_bar_precision`, `verdict` 문자열 | 규칙과 세대, 결정 봉·전송 시각·체결 관측 봉과 각각의 정밀도. 관측하지 못한 시각·봉은 null. 판정값은 위의 여섯과 같다. 전송됐는데 체결 수량을 모르거나, 체결은 있고 주문 수량을 몰라 부분·전량을 가를 수 없거나, 전송이 있었는지 자체를 모르는(봉인 행을 다 읽지 못한 세대 · 진행 중인 날의 마지막 결정 봉) 발화만 판정이 null 이다. |

⑲ **일지 합계 단일화(M11)** — 문서에 `strategy_summary` 와 tenant `totals.days` 가 **늘었다**(둘 다 옛 문서에는
  없다 — 소비자는 없을 때 null 로 읽는다). 지워지거나 뜻이 바뀐 키는 없다(`days_clean` · `days_total` 그대로).
  - `totals.days` = `{"clean","total","pending"}` — 그 tenant 하나의 행을 ⑨ 의 규칙으로 센 값이다(역할과 무관 —
    카나리아 · 신호만에도 있다). `pending` 은 `clean === null` 인 날이고 `total` 에서 빠져 있다.
  - `strategy_summary` 는 `role == "strategy"` tenant 만의 합계다. `days` 는 **날짜로** 센다(⑨ — tenant 의
    `days_clean` 을 더하지 않는다). `transports` 는 전송별 한 줄이고 전송 이름 오름차순, 전송이 null 인 묶음은
    맨 뒤다(`"transport": null` — «전송 모름» 은 화면이 붙이는 말이다). `source` 는 전송이 가리키는 체결 출처다.
  - `round_trips` · `wins` 는 정수 합이고, `pnl_krw` · `commission_krw` · `tax_krw` · `pnl_after_costs_krw` 는 그
    묶음 tenant `totals` 값의 합이되 **하나라도 null 이면 그 칸은 null** 이다(아는 것만 더해 0 으로 메우지 않는다).
    `cost_contracts` 는 그 묶음 tenant 들의 `cost_contract` 를 tenant 순서대로 담는다. `tenants` 는 그 묶음의 수.
  - 전략 tenant 가 없으면 `days` 는 0 · 0 · 0 이고 `transports` 는 빈 배열이다.
  - 요약은 묶음의 이름표(전송 · 비용 계약)만 먼저 가린 tenant 블록에서 만든다 — 계좌형 전송 이름이 가려져 같아지면 한 묶음으로 세고, 그 이름은 발행된 tenant 블록의 이름과 같다.
  - 요약의 금액은 tenant `totals` 의 값을 **Decimal 로 정확히 더한 뒤 한 번 변환**한다. 변경 전 화면의 부동소수
    합과 반올림 경계에서 표시가 한 단위 다를 수 있다(100.005 + 100.02 는 200.025 이고, 부동소수 합은 200.02499…).
  - 요약이 있으면 `days` · `transports` 가 둘 다 있어야 하고 모든 수는 0 이상의 정수다(`tenants` · `round_trips`
    · `wins` · 날 수; 금액은 숫자 또는 null) — 어긋난 문서는 통째로 거부된다(`schema mismatch`).
  - 대시보드는 요약이 tenant 행과 모순되면(없는 날을 세거나 더러운 날이 있는데 전부 깨끗하다고 하면) 문서를 통째로 거부한다(`schema mismatch`).
  - 서로 다른 transport 의 손익은 여전히 더하지 않는다. 화면과 `sts tos day` 텍스트는 이 값을 **읽기만** 하고 다시
    세지 않는다.

⑳ **잔고 평탄 해제(DR-0006)** — 날짜 행에 `broker_flat_releases` 와 `broker_flat_release_refusals` 가
  **늘었다**. 출처는 증거 행 `BROKER_FLAT_RELEASE` 와 `BROKER_FLAT_RELEASE_HELD` 다
  (`tos/runtime/src/tos_runtime/posttrade/broker_flat_release.py`).
  - **왜 키가 필요한가.** 커널은 `RELEASED` 로 가는 전이를 `FINAL_QUANTITY_PROOF` 하나로만 받으므로, 이 해제의
    원장 행은 체결로 증명된 해제와 **글자 그대로 같다**. 둘을 가르는 것은 이 목록뿐이다
    (`docs/plans/2026-12-04-tos-reservation-release-amendment.md` §4-2 · §6-4).
  - **증거 행은 원장 전이보다 먼저 적힌다**(`_release`). 그래서 `BROKER_FLAT_RELEASE` 한 줄은 **시도**이고
    결과가 아니다. 전이가 거부되면 예약은 `POSITION_CONSUMED` 로 남고 런타임이 `BROKER_FLAT_RELEASE_HELD` 에
    `verdict: "RCL_REFUSED"` 를 적으며, 다음 폴이 다시 시도해 또 한 줄을 남긴다. 그래서 내보내는 쪽이 두 종류를
    기록된 순서대로 `(거래일, command_id)` 로 짝지어, **그 날의 마지막 시도**만 본다: 거부 줄이 붙지 않았으면
    `broker_flat_releases`, 붙었으면 `broker_flat_release_refusals` 다. 어느 쪽이든 **거래일·예약 하나는 항목
    하나**다. 거부 행에는 `trading_date` 가 없으므로 날은 같은 명령의 바로 앞 해제 행이 말한다(`_release` 가 두
    줄을 잇따라 적는다). D 에 거부되고 D+1 에 풀린 예약은 D 의 거부와 D+1 의 해제로 **둘 다** 선다(6차 개정 —
    전에는 명령 하나의 마지막 시도만 봐서 D 가 아무 일 없던 날로 읽혔다).
    거부 줄이 없어도 같은 명령의 **다른 날 뒤 시도**가 있으면 앞 시도는 풀리지 않은 쪽에 선다(런타임은 풀리지
    않은 예약만 다시 시도한다) — `detail` 이 «거부 줄 없이 끝난 시도» 라고 적는다.
  - **거부가 있는 날은 깨끗한 날이 아니다**(6차 개정 · ⑫). 목록이 비어 있지 않으면 `clean: false` 이고, 진행
    중인 날은 그대로 `null` 이다. 판정은 여전히 **구간과 무관**하다 — 두 목록은 잎 전체를 읽어 거래일로 가른
    것이다. 이 도구는 `rcl.sqlite3` 를 열지 않아 그 예약이 뒤에 풀렸는지 모르고, 모르는 것을 «무사고» 로 세면
    운영자가 그 줄을 찾아 읽을 이유가 없어진다. 그래서 문구도 「예약이 남아 있다」 가 아니라 **그 시도가 거부로
    끝났다 · 뒤의 원장 상태는 읽지 않는다 · 그 날은 깨끗한 날이 아니다** 다. 깨끗하지 않은 **이유**를 따로 싣는
    키는 없다 — 이웃한 사유들과 같이(`end_check` · `unresolved`) 이 목록 자체가 그 설명이다.
  - **왜 한 목록에 섞지 않는가.** 섞으면 `broker_flat_releases` 의 길이가 해제 건수가 아니게 되어 화면이 다시
    세야 한다. 거부는 해제가 **아니고** 사유(`detail`)라는 다른 칸을 들고 오는 다른 사실이다.
  - 해제 항목은 `{"reservation_id", "command_id", "trading_date", "rcl_writer_epoch", "rcl_last_seq",
    "balance_reads_gap_ms"}`, 거부 항목은 `{"reservation_id", "command_id", "trading_date", "detail"}` 이고 각
    값은 null 일 수 있다. 행에 **없는 것**은 싣지 않는다 — 수량도, 관측된 브로커 수량도, 시각도 그 행에 없다.
    `balance_reads_gap_ms` 는 그 해제를 낸 폴의 잔고 **두 읽기 사이 간격**(ms)이고 프로세스-로컬 단조 시계에서
    뺀 값이다(시각이 아니다). 한 읽기를 읽지 못하면 0 이 아니라 null 이다.
  - **계좌 번호는 식별자 안에 들어 있다.** 런타임은 예약 id 를 `resv-{계좌}-{종목}-{permit}` 로 짓고
    (`tos_runtime/rcl/reservation_identity.py` `permit_reservation_id`), 명령 id 는
    `broker-flat-release-<그 예약>` 이다. `account` 칸을 싣지 않는 것으로는 부족해서, 내보내는 쪽이 그 행이 적은
    계좌 값을 식별자에서 지우고 `<계좌>` 로 바꾼다. 문서를 걷는 redactor 에 기대지 않는 이유는 그 패턴 규칙이
    이름표 없는 8자리 계좌를 가리지 못하고 값 규칙은 그 과정에 `*ACCOUNT*` 환경변수가 있어야 하기 때문이다.
    그래서 실린 두 식별자는 원장 행과 **글자 그대로 같지 않다** — permit 과 종목이 어느 예약인지를 말한다.
  - `[]` 는 «그 날의 행을 읽었고 한 건도 없었다» 이고, 키 자체가 없으면(옛 문서) 소비자는 null 로 읽는다.
    화면은 `[]` 인 날에 **아무것도 그리지 않는다** — 해제도 거부도 없는 날은 조용하다(빈 테두리 줄도 없다).
  - 날은 그 행의 `trading_date` 다. 거부 줄에는 그 칸이 없어 짝지은 해제 행의 날을 쓴다. 짝지을 해제 행이 없는
    거부는 날을 정할 수 없어 세우지 않는다. 날을 정할 수 없는 해제·거부는 어느 날짜 행에도 서지 않고 도구의
    사유 줄로 난다(종료코드를 올리지는 않는다).
  - 이 해제는 체결도 전송도 아니다 — `entries` · `exits` · `round_trips` · `fill_states` 를 건드리지 않고
    `fill_states.never_sent` 와도 다른 사실이다. `clean` 의 정의는 바뀌지 않았다: DR-0006 이 Non-Live 범위에서
    받아들인 경로이므로 해제 자체는 그 날을 더럽히지 않는다.
  - **열린 물음(운영자 결정 대기).** 구간 끝까지 거부로 남은 예약이 `clean` 을 깨야 하는가. 지금의 `clean`
    규칙(⑫)에 「한도를 문 예약」 이라는 항이 없어 정의를 늘리지 않았다 — 그 날은 줄과 키로 보이지만 판정은
    지금의 규칙 그대로다.
  - **남는 불확실.** 두 쓰기 사이에서 프로세스가 멈추면 해제 행만 남고 거부 줄도, 원장 전이도 없다. 증거만으로는
    그것과 성공한 해제를 가를 수 없다. `command_id` 로 원장에서 확인하면 가려지겠지만 이 도구는
    `rcl.sqlite3` 를 열지 않는다(`session_inputs` 는 marketfeed · evidence · inbox 셋만 읽는다) — 새 장치를
    만들지 않고 이 한계를 적어 둔다.
  - **`BROKER_FLAT_RELEASE_HELD` 의 나머지 판정은 싣지 않는다.** `RCL_REFUSED` 가 아닌 판정(`NOT_ELIGIBLE` ·
    `NOT_FLAT` · `SETTLING` …)은 **풀 예약이 없었거나 아직 조건이 아니었던** 평가이고 `trading_date` 칸이
    **없다** — 날짜 행에 세울 근거가 없고, 지배적인 판정이 「풀 예약이 없다」 라서 거의 모든 날에 아무 뜻 없는
    줄이 난다. 그 판정들만 `_note` 의 «판정당 프로세스당 한 번» 중복 제거에 걸린다. `RCL_REFUSED` 는 `__call__`
    이 `_note` 로 보내지 않으므로 **거부마다** 한 줄씩 난다.

만들 것:
1. services/dashboard/routes/tos_days.py — GET /api/tos/days. tos_symbols.py 와 같은 방식(경로 설정 · 읽기 ·
   _redact · pydantic 검증 · available/reason). app.py 에 라우터 등록. tests/unit/dashboard/test_tos_days.py.
2. strategy-builder-ui/src/lib/dashboard/tosDays.ts (타입 · 수락 함수 · 상태 함수 · api) + 테스트.
3. strategy-builder-ui/src/app/tos/DaysJournal.tsx + 테스트, src/test/tosDaysFixture.ts, queries.ts 에 DAYS_KEY.
4. page.tsx 에서 「종목별 현황」 아래, 「판단 근거」 위에 놓는다.

화면이 답해야 할 것(위에서 아래로):
- 맨 위 한 줄: «고정 리비전 0123abcd · 12-03 ~ 12-09 · 깨끗한 날 3 / 5». pinned 가 false 면 «고정 안 됨» 경고.
- tenant 마다 한 블록. 역할 배지(전략 / 카나리아 / 신호만). 카나리아와 신호만은 접혀 있고 합계에서 빠진다.
- 날짜 행: 부팅 · 진입 · 청산 · 왕복(승) · 손익 · 보유 · 미해결. 손절로 닫힌 수와 목표로 닫힌 수를 따로 보인다.
- 보유가 0 이 아니거나 미해결이 있는 날은 행 전체를 경고색으로, 사유 문장을 그 행 아래에 편다.
- 부팅이 거부된 날은 사유를 그대로 보인다. 거래가 0 인 날과 «안 돈 날» 과 «셀 수 없는 날» 을 구분한다
  (`clean`/`pnl_krw` 의 null · `leaf_generation_note` — ⑪ · ⑫). `clean === null` 인 날은 «진행 중» 이다.
- tenant 블록 위에 경고 줄: `error`(⑩) · `unresolved_outside_days`(⑬) · 집계 밖 체결(⑮) · 세대가 둘 이상일 때
  그 목록(⑯). 경고 표시는 `error` 가 있거나 `taints: true` 인 항목이 하나라도 있을 때만 붙이고, `taints: false` 인
  항목은 «이력 · 이 구간의 깨끗한 날 수에 영향이 없다» 로 따로 묶는다(2차 개정).
- 전략 tenant 합계 한 줄. 서로 다른 transport 의 손익은 더하지 않는다.
- 문서가 없으면: «아직 거래 일지가 없습니다 — 장 마감 뒤 만들어집니다».

합격 기준:
- 고정본(전략 2 · 카나리아 1 · 신호만 2, 5일, 그중 하루는 미해결 1건 · 하루는 부팅 거부)으로 위 항목이
  전부 렌더되는 테스트.
- 라우트: 정상 · 파일 없음 · 깨진 JSON · 스키마 불일치 · 계좌 모양 값이 섞인 문서(가려진다) 테스트.
- 공통 지시의 확인 명령 전부 통과.
```

## K2 — tenant 카드에 지금 포지션: 보유 · 진입가 · 손절과 목표까지의 거리

```text
작업: TenantCards.tsx 의 각 카드에 «지금 포지션» 한 구역을 더한다.

먼저 확인할 것: 세션의 bars 문서(services/dashboard/routes/tos_bars.py::TosBarsDocument, 고정본
src/test/tosBarsFixture.ts)에 봉마다의 포지션 값이 실려 있는지 본다. 커널이 내는 값은
side · held_qty · entry_price · entry_price_basis · unrealized · unrealized_bp · bars_held 일곱 개이고,
값을 못 읽은 봉에는 그 대신 사유(reason)가 있다. 문서에 이 값이 없으면 **내보내기 도구를 고치지 말고**
아래 «계약» 대로 라우트 모델과 화면을 선택 필드(optional)로 만들고, PR 본문에 «내보내기 쪽에 필요한 것» 을 적는다.

계약(bars 문서의 각 bar 에 선택 필드 하나):
  "position": {"state": "held", "side": "LONG", "held_qty": 1, "entry_price": 10000000,
               "entry_price_basis": "ORDER", "unrealized_bp": -42, "bars_held": 7}
  | {"state": "flat"}
  | {"state": "absent", "reason": "QUANTITY_UNSETTLED"}
그리고 문서 머리의 bindings 에 손절 · 목표가 있으면 `stop_loss_bp`, `take_profit_bp` 로 온다.
가격 정수는 문서의 price_scale 로 나눠 표시한다(기존 봉 가격과 같은 처리).

화면:
- 보유 중: «LONG 1주 · 진입 100,000원(주문가 기준) · 지금 −42bp · 7봉째».
  그 아래 가로 막대 하나: 왼쪽 끝이 손절(−100bp), 오른쪽 끝이 목표(+150bp), 지금 위치에 표시.
  손절 · 목표가 선언되지 않은 tenant 는 막대 대신 «이 전략은 손절을 선언하지 않았습니다».
- 평탄: «보유 없음».
- 값 없음: 경고색으로 «포지션 값을 읽지 못함 — <사유를 풀어 쓴 문장>. 이 동안 손절 · 목표 규칙은 발화하지
  않습니다». 사유 코드의 한국어 풀이는 tosGlossary.ts 에 더한다(코드 12개 — 모르는 코드는 코드 그대로 보인다).
- 필드가 아예 없는 문서(포지션 기능을 끈 tenant · 옛 세션): 이 구역을 그리지 않는다.
- entry_price_basis 가 "ORDER" 면 «주문가 기준», "EXECUTION" 이면 «체결가 기준» 이라고 반드시 적는다.

합격 기준: 네 상태(held · flat · absent · 필드 없음)와 손절 미선언 각각의 렌더 테스트, 막대의 위치 계산
단위 테스트(경계값: 손절 정확히 · 목표 정확히 · 범위 밖은 끝에 붙는다), 공통 확인 명령 통과.
```

## K3 — «오늘 왜 거래가 없었나» 한 문장

```text
작업: 각 tenant 카드와 SymbolsPanel 에, 그날 진입이 0 이면 그 이유를 한 문장으로 보인다.

재료: bars 문서의 summary(BarsSummary — 규칙별 · 비교별로 «참이었던 봉 수»)와 BlockingConditions.tsx 가 이미
쓰는 계산. 새 API 는 만들지 않는다. BlockingConditions 의 계산을 lib 로 옮겨 두 곳이 같이 쓰게 한다.

화면: «오늘 진입 0 — 진입 조건 5개 중 `z 점수 ≤ −1.8` 이 380봉 중 3봉만 참이었습니다(가장 좁은 조건)».
- 조건 이름은 tosGlossary / bars 문서의 explain 을 써서 사람이 읽는 말로.
- 진입이 있었던 날은 이 문장을 그리지 않는다.
- 진입 조건이 전부 참이었는데 주문이 없었던 봉이 있으면(다른 단계가 막음) 그 수를 따로 적는다:
  «조건은 12봉에서 맞았으나 주문 단계에서 막혔습니다 — 사건 기록을 보세요».
- 세션이 아직 도는 중이면 «지금까지» 를 붙인다.

합격 기준: 고정본 세 가지(조건이 좁아서 0 · 조건은 맞았는데 막힘 · 진입 있음)의 렌더 테스트,
옮긴 계산의 단위 테스트가 기존 BlockingConditions 테스트와 같은 결과, 공통 확인 명령 통과.
```

## K4 — 안 닫힌 것 경고 띠: 미해결 주문과 익일 보유

```text
작업: 화면 맨 위 StatusStrip 바로 아래에, 안 닫힌 것이 있을 때만 나타나는 경고 띠를 더한다.

재료: 이미 있는 symbols 문서(tosSymbols.ts)의 종목별 holding 과 unresolved. 새 API 없음.

화면:
- 조건: 어느 종목이든 (세션이 끝났는데 보유 > 0) 또는 (unresolved 가 1건 이상).
- 문장: «안 닫힌 것 2건 — 000660 보유 1주(세션 종료 뒤) · 005930 매수 1주 접수 불명».
  각 항목을 누르면 그 종목의 SymbolsPanel 행으로 스크롤한다.
- 세션이 도는 중의 보유는 정상이다 — 경고하지 않는다(queries.ts 의 sessionPhase 를 쓴다).
- 아무것도 없으면 띠를 그리지 않는다. «이상 없음» 띠를 만들지 않는다.
- 문서가 오래됐으면(기존 stale 판정) 띠에 «n분 전 기준» 을 붙인다.

합격 기준: 다섯 경우(없음 · 종료 뒤 보유 · 장중 보유 · 미해결 · 둘 다)의 렌더 테스트, 공통 확인 명령 통과.
```

## K5 — 휴대폰에서 읽기

```text
작업: 운영자는 이 화면을 휴대폰(폭 360~430px)으로 자주 본다. 가로 스크롤 없이 읽히게 한다.

범위: StatusStrip · TenantCards · SymbolsPanel · (있으면) DaysJournal · 경고 띠. 봉 차트와 봉 표는 가로
스크롤을 그 구역 안에서만 허용한다. 구성 순서와 문구는 바꾸지 않는다.

- 표는 좁은 폭에서 «행 = 카드» 로 접는다. 숫자 열은 오른쪽 정렬을 유지한다.
- 누를 수 있는 것의 크기는 44px 이상. 색만으로 상태를 전하지 않는다(글자나 기호를 같이).
- 기존 Tailwind v4 토큰과 다크 모드를 그대로 쓴다. 새 CSS 프레임워크 · 새 폰트를 더하지 않는다.

합격 기준: 폭 360px 에서 문서 전체에 가로 스크롤이 없다는 테스트(컨테이너 클래스 단언으로 충분),
기존 테스트 전부 통과, 공통 확인 명령 통과. PR 에 360px · 1280px 캡처를 붙인다.
```

## 받은 뒤에 이쪽에서 하는 일

- 독립 리뷰(등급 B) 한 번 → CI green → 머지. LOW 는 고쳐서 머지하거나 이슈로.
- K1 의 `tos-days/1` 문서는 `sts tos day --json`(한 바퀴 계획 A3)이 같은 계약으로 낸다. 계약을 바꿔야 하면
  **이 문서의 K1 블록을 먼저 고친다** — 두 작업자가 같은 글을 본다. 2026-11-29 에 D1 구현이 그렇게 고쳤고
  (K1 의 «계약 주석» ①~⑩ · `sts tos export-days` 가 쓰는 자리는 `<projection>/days/window.json`), 같은 날
  D1 리뷰 대응이 ⑪~⑯ 과 «2026-11-29 개정» 줄을, D1 2차 리뷰 대응이 «2차 개정» 줄(`generation_state` ·
  `taints` · 구간과 무관한 `clean`)을, A4 리뷰 대응이 «3차 개정» 줄과 ⑰(`end_check` — 그 저녁의 브로커
  조회)를 더했고, 2026-12-03 일지 합계 단일화가 «4차 개정» 줄과 ⑲(`strategy_summary` · `totals.days`)를 더했다.
  2026-12-04 에 DR-0006 의 잔고 평탄 해제가 «5차 개정» 줄과 ⑳(`broker_flat_releases`)을 더했고, 12-05 리뷰
  대응이 같은 ⑳ 에 `broker_flat_release_refusals` 와 두 증거 행의 짝짓기를 보탰다. 같은 날 운영자 판단(이슈
  #1317)이 «6차 개정» 줄을 더했다 — 짝짓기를 날짜별로 바꾸고, 거부가 있는 날을 `clean` 에서 뺀다.
- K2 가 «내보내기 쪽에 필요한 것» 을 적어 오면 그 부분(`tools/tos_cp3/export_bars.py`)은 이쪽에서 잇는다.
