# Plans Index

> **2026-11-20 — CP-0~CP-4 통합 계획 은퇴.** `2026-10-06-tos-control-plane-and-first-tenant-plan.md`
> 를 지웠다 — CP-0~CP-2 는 끝났고 CP-4 는 착수하지 않았으며, 본문이 2026-11-12 에 퇴역한
> 검사기(`tos_spec_status` · `tos_completion_status`)의 GREEN 을 현재 상태로 적고 있었다.
> 저장소의 어떤 코드·설정·CI 도 그 경로를 인용하지 않는다. 내용은 git 이력에 있다:
> `git log --diff-filter=D -- docs/plans/`.

> **2026-11-14 — 역사 계획 은퇴.** 끝난 2026-07~09 커널·런타임 착지 기록과
> 상위 제안·측정 계획 35건을 지웠다. 남긴 것은 지금 도는 것(CP-3 테넌트 트리 ·
> 합성 venue 원장 · P2 선언형 필드)의 결정 기록, `TOS_PAPER_READY` 기준,
> 방화벽 설계 계약뿐이다.

## 지금 도는 것의 결정 기록

- [CP-3 kickoff — first tenant candidate comparison and operator decisions](2026-10-07-tos-cp3-first-tenant-kickoff.md): operator-approved 2026-10-07 (all nine decisions as recommended; decision 9 re-decided 2026-10-08 as (a) rulebook-primary — see the next entry); first tenant = Setup D; DSL can only compare published scalars, so indicator math moves upstream; same-input parity needs new builds on both sides of the import firewall (JSONL indicator producer, in-tree Bar loader/driver runner, legacy reject emitter, decision-level diff, one-order-per-scope disposition); paper venue `max_quantity` is null today so paper can only observe decisions until sourced; §5 steps 1-2 implemented (B1a shared indicator producer, B2 legacy per-bar candidate/reject emitter and B3 decision-level diff, all `tools/tos_cp3/`), B1b in #877; B3's first real run over 101S6000 2025-12-01~2026-04-30 (35,612 bars) reports rule-level entry agreement 374/374 and 0 UNRESOLVED bars, with the 18 extra TOS actions attributed to B1a-D1/B2-L9 (min_confidence unpublished) and 176 legacy short fires to B1b-D5 (LONG-only render); the SHORT half closed 2026-10-09 (B1b SHORT render under `tos/runtime/cp3/short/`, B3 attribution made direction-aware from B1b's lineage rather than a caller flag): rule-level entry agreement 176/176, position-model 56/56, 0 UNRESOLVED, 12 extra TOS actions to B1a-D1/B2-L9 and 374 legacy long fires to B1b-D5; the LONG artifacts reproduce byte-for-byte under the new tool; `short_blocked_regimes` (decision 5) is declared but absorbs zero bars because the guard lives in `setup_d_adapter` after `check()` returns and B2 drives `check()` directly; B4 disposed as 체결 비교 포기 and stated in B3's summary.json scope block.
- [CP-3 decision 9 — venue quantity-limit source and mock GET probe design](2026-10-08-tos-cp3-venue-limit-source-and-probe-design.md): operator chose (a) 2026-10-08, superseding the 10-07 probe-as-source recommendation; primary source = KRX 시행세칙 별표 17의2 **미니코스피200선물거래** row (the deployed/tenant product is mini `A056xx`): 정규거래 10,000 contracts (full `101xxxx` row 2,000 applies only to the parity dataset), 제164차 in force 2026-07-06; evidence `docs/broker-profiles/evidence/2026-10-08-krx-venue-limits/`; `VTTO5105R` is deposit/parameter-derived so the probe only corroborates (≥1 orderable, band matches 제56조 arithmetic); `price_min/max` are per-day dynamic, so decision 9 alone leaves `order_shape_admissible` UNKNOWN — the band-source wave is a separate operator decision (§6), with a prerequisite finding that the deployed `tick_size: 5` is the full contract's 0.05 while mini's regulation tick is 0.02. Design only; probe `P-VL`, evidence and tenant-tree values land in later PRs.
- [CP-3 band-source wave — tick 5→2 + band (i) broker read](2026-10-08-tos-cp3-band-source-wave-plan.md): operator decisions 2026-10-08 (max_quantity 10000 tenant-only · tick 5→2 · band (i) broker GET first). Runtime `VenueConstraintService` fills effective `price_min/max` from a policy-declared `_runtime.band_source` read at boot/phase change, bound to the snapshot's existing provenance fields; no kernel change. Intraday band only widens (제56조의2) so one boot read is conservative; three fail-open guards (validation set · trading-date · contract binding — v2 after review #883). Resident paper stays off (synthetic prices). §6 (A) first runtime network egress/token and (B) `_runtime` outside activation digest — both approved as recommended 2026-10-08.
- [CP-3 ③ live field producer](2026-10-10-tos-cp3-live-field-producer-plan.md): operator decisions 2026-10-10 — ③ accepted, data source = REAL-key GET-only `FHKIF03020200` minute chart for both seed (prior 3 sessions) and intraday. Re-runs B1a `produce_bars` over seed+today each minute (no second field implementation); `as_of_ms` = append time (800 ms budget), `source_id` `tos-cp3-live/<ver>`, atomic whole-file replace. PR-1 market-hours probe (M1–M4, 10-12) → PR-2 producer → PR-3 runner wiring → first genesis (approved) → band source on.
- [CP-3 band via producer (i-b′)](2026-10-15-tos-cp3-band-via-producer-plan.md): operator decision 2026-10-15 — band switch-on path (c). The band plan's §9 3 was not executable (host seal and token bound to the active ORDER scope, SYNTHETIC in every tree; runtime holds no KIS credentials by design). The ③ producer GETs `FHMIF10000000` REAL GET-only and appends `band.jsonl`; the runtime reads it via a new `band_source.kind: producer_journal` (zero sockets, zero credentials kept). Contract binding becomes a real read-side guard; new source-allowlist guard. PR-A producer → PR-B runtime + LONG switch-on (`expected_code_digest` re-derive).
- [CP-3 ④ tenant render and boot-path redesign](2026-10-09-tos-cp3-tenant-render-and-boot-path-plan.md): operator directive 2026-10-09 「다시 설계」. Renderer rule table → per-tree committed `RENDER.yaml` manifest (closed value-source set; members still always derived); exact-once anchor rule kept by collapsing repeated tenant coordinates with YAML anchors/aliases (missed alias → existing loader TBD refusal); tenant direction declared+verified, not substituted; journal split synthetic (resident) vs external (③, required `--journal-path`); pre-③ boot-proof only in a scratch data dir. Resident render must stay byte-identical. No kernel/runtime change.
- [Legacy removal (2026-11-07, #1040)](2026-11-07-legacy-removal-plan.md): **operator-approved 2026-11-07.** Removes legacy code outside the import closure of the TOS-side roots (`tools/tos_cp3`, `tools/broker_probes`, `sts tos`, the dashboard `/tos` route) in seven PRs L1–L7. Measured: `tos/` reaches 0 legacy modules, `tools/tos_cp3` 240/739. The session code digest covers only `tos`/`tos_runtime`. The legacy Setup D code that B3 compares against stays byte-for-byte until `TOS_PAPER_READY`. Merges after the close only; none on 11-11–11-13 (roll) or 11-19.
- [예약 해제 두 경로의 개정 — DR-0005 · DR-0006 (2026-12-04)](2026-12-04-tos-reservation-release-amendment.md): **운영자 승인 2026-12-04.** «받지 않았다» 판정은 ADR-002-004 §15 의 프로파일 조리법으로(대기 간격 30초는 운영자 결정 2026-12-11 로 유지 — 주식 실측은 취소), 잔고 평탄 해제는 §14.7 의 인식된 비거래 변화로 본다. 원장 원인은 커널이 받는 `FINAL_QUANTITY_PROOF` 로 유지하고 실제 해제 사실은 `UNCERTAIN_SEND_NEVER_ACCEPTED` · `BROKER_FLAT_RELEASE` 증거 행으로 구분한다. 모의 주식 범위 한정. 런타임 변경은 구간 뒤.
- [TOS FLAT exit held quantity (2026-11-04, #1025)](2026-11-04-tos-flat-exit-held-quantity-plan.md): **operator-approved 2026-11-03 (option A).** Exit (FLAT/`ZERO_POSITION`) proposals were refused at step 2 in every CP-3 tree. The cause is twofold: the admitted set holds only `RISK`, and step 2 reads the held position from the in-memory engine ledger, which the entry fill releases (#966). The runtime step-2 wrapper now feeds FLAT proposals the same durable entry remainder step 6 uses (no kernel change), and the three trees admit `ZERO_POSITION`.
- [TOS unsent reservation release (2026-11-01, #974)](2026-11-01-tos-unsent-reservation-release-plan.md): **operator-approved 2026-11-01** (replaces the 10-29 hold; kernel change approved; no Codex). A CLOSE halted after step 9 but before send leaves a `NOT_SENT` reservation, and every later close is denied. Synthetic trees have no manual fallback, and the venue ledger (on after 11-13) makes this reachable. Option A: release only reservations proven unsent by a five-condition evidence predicate (kernel `discard_unsent` + RCL `FINAL_QUANTITY_PROOF` qty 0). Re-measured 11-01: 0 occurrences.
- [TOS synthetic venue ledger (2026-10-31, #1011)](2026-10-31-tos-synthetic-venue-ledger-plan.md): **operator-approved 2026-10-31 (option A; switch on after 11-13).** Synthetic trees seal their scope after the first entry because the only witness re-reads the evidence store (`WITNESS_NOT_INDEPENDENT`), so the fill never reaches `POSITION_CONSUMED`. Recommended option A: the runtime records synthetic fills at the transport boundary into a separate `venue_ledger.sqlite3`, and a new witness reads only that file. The W2-R rule stays, the kernel is untouched, and #1015's close bound goes live. Also splits the `WITNESS_NOT_INDEPENDENT` hold reason from the POST_TRADE "conflict" reading.
- [TOS_PAPER_READY relaxation (2026-11-11)](2026-11-11-tos-paper-ready-relaxation.md): operator directive — sentence 1 becomes 5 cumulative clean LONG trading days in a 40-day window (no streak reset, B3 must only run), sentence 2 accepts one MOCK entry through the full boundary from any signal (R4 probe rule), M4's 10-day window with the 12-10 roll is dropped. Sentences 3–5 unchanged.
- [TOS platform roadmap (2026-11-11, adopted)](2026-11-11-tos-platform-roadmap.md): after `TOS_PAPER_READY` — P1 observation (`sts tos inspect`, per-rule pass/fail), P2 declarative indicator fields (`fields.yaml` + versioned catalog, second strategy YAML-only), P3 replay + CI golden decisions, P4 execution in MOCK/SYNTHETIC (position fields in capsule, stop/size as YAML), P5 performance. Principle: strategies are tenant YAML, never per-strategy code.
- [TOS P2 declarative fields (2026-11-11)](2026-11-11-tos-p2-declarative-fields.md): `fields.yaml` + catalog `tos-field-catalog/1` in `shared/indicators/fields/`; P2-a catalog/evaluator, P2-b byte-identical equivalence vs the legacy-driven producer on 20 days × 3 trees, P2-c producer switch after `TOS_PAPER_READY`, P2-d second strategy config-only. The early-return chain is reproduced first, untangled into DSL only after P3 goldens.
- [Phase-0 판정 장치 퇴역 (2026-11-12)](2026-11-12-phase0-retirement-plan.md): Phase 0 는 2026-10-22 서명(#920)으로 닫혔고 완료 기준은 `TOS_PAPER_READY` 다. P1 — 완료 계약서·인덱스 도구·완료/계약 검사기·U-17 예방 통제와 그 CI 단계를 지운다(`tos-gate` 체크 이름은 유지하고 내용만 `tos_redigest --check` 로 교체). P2(이력 합치기)는 운영자 실행.
- [TOS 활용 계획 (2026-11-19)](2026-11-19-tos-usage-plan.md): 11-13 효용성 문서를 대체. 단위는 «종목 하나 × 전략 하나 = tenant 하나». 이번 주 3대형주(005930 · 000660 · 005380) 왕복 이틀 연속 = 거래 경로 확정. 운용 규칙 U1~U6(tenant 당 포지션 하나 · 종목당 전략 하나 · 장중 수동 주문 금지 · 모의 키당 tenant 3개 · 부팅 70초 엇갈림 · 막힌 잎은 보관). 성과 집계 최소판·종목별 화면을 P3 보다 앞당김. 역할: 005930 카나리아(R4) · 000660 Setup D · 005380 RSI/%R. 판정 네 문장.
- [TOS 코드 절반 이하 (2026-11-13)](2026-11-13-tos-code-halving-plan.md): 운영자 지시 — S1 안 쓰는 커널 패키지·B3·시간 스냅샷 부피, S2 안 터진 판정 장치(안전망 wdr/sir/spg/protective/liveauth/hag/stm, verify 17→8, currentness 21→12) 합치기·제거, S3 tos-spec·tos-evidence·역사 문서 은퇴, S4 docstring 첫 줄·주석 제거. 지킬 것: 중복 주문 방지·#998·리스크 한도·GET 전용.
- [`/tos` 운영 페이지 가독성 개선 (2026-11-25)](2026-11-25-tos-operator-page-legibility-plan.md): 운영자 지시 — 페이지가 답할 세 질문(왜 진입했나/안 했나 · 각 tenant 가 어디에 있나 · 무엇을 사고팔았나). 여섯 구역, 조건 체크리스트와 한 줄 식, 게이트와 신호 분리. P1 화면만 · P2 내보내기 확장(손익 · 상태판 · 선물 가상 손익) · P3 장중 갱신.
- [TOS P4 포지션 값 · 손절/수량 YAML (2026-11-27)](2026-11-27-tos-p4-position-fields-plan.md): 로드맵 §P4 의 실행 계획. 커널이 증거(RCL · finality)에서 포지션 값 일곱(`side` · `held_qty` · `entry_price` · `entry_price_basis` · `unrealized` · `unrealized_bp` · `bars_held`)을 투영해 `capsule.position` 으로 DSL 에 준다 — 값은 결정 이벤트 payload 에 실려 들어가므로 재부팅 리플레이가 같은 결정을 낸다. 트리마다 켜고 기본은 꺼짐(꺼진 트리는 바이트 동일). 수량은 `per_unit_risk_field_key` 로 카탈로그 필드를 읽되 «범위 밖은 거부, clamp 없음» 은 유지. 리플레이는 같은 순수 함수로 포지션을 시뮬레이션한다. 단계 S0(실측)~S6(종목 목록 렌더), 첫 적용은 000660. 손절은 봉 마감 판단 + LIMIT — 브로커 조건부 주문은 하지 않는다.
- [TOS 리플레이 (2026-11-27)](2026-11-27-tos-replay-plan.md): 로드맵 §P3 의 실행 계획. `sts tos replay --tree <tree> --from D --to D` 가 과거 분봉 위에서 그 tenant 의 봉별 결정과 가상 손익을 내고, CI 잡 `tos-replay-golden` 이 출하 트리 다섯을 커밋된 **합성** 분봉 고정본에서 돌려 결정 정답과 대조한다(경로 게이팅 없음 — tenant YAML 한 줄 변경에서도 돈다). 저장소가 공개이므로 시세 데이터는 커밋하지 않는다: 고정본은 `tools/tos_cp3/synthetic_bars.py` 가 설정의 씨앗으로 만들고, 실제 분봉 리플레이는 호스트에서 `--data-root data/market` 으로만 한다. 커널 `BacktestDriver` 는 기각(§5): 결정 diff 는 엔진이 부르는 것과 같은 `evaluate_policy` 로 충족된다. 새 코드는 `tools/tos_cp3/{replay,synthetic_bars}.py` 둘이고 커널·런타임 변경 0.
- Current implementation/check snapshot: [PROJECT_STATUS](../PROJECT_STATUS.md).
- The dated update paragraphs below are historical observations, not current entry-gate verdicts. Consult the current checkers and normative sources for authorization.

## Historical index updates

- **2026-11-14 — 역사 계획 은퇴** (`2026-11-13-tos-code-halving-plan.md` §S3/§4).
  끝난 착지 기록 35건(2026-07~09 커널·런타임, 상위 제안표, 측정 계획)과 끝난
  측정 캠페인 증거 5건을 지웠다. 런북은 **하나도 지우지 않았다** —
  `tos-paper-boot-history.md` 는 2026-11-20 에 **다른 문서·코드·설정이 절 번호로
  가리키는 조각만 남기고** 2,250 줄을 줄였다(§1 · §4 · §4-A · §4-B · §5 ④⑤ ·
  §7.2 · §7.9-leaf · §7.10). 내용은 git 이력에 있다.
- **2026-11-13 — 역사 문서 은퇴** (`2026-11-13-tos-code-halving-plan.md` §S3).
  2026-04 · 2026-07 · 2026-08 의 RFC 설계 코퍼스(약 48k 줄)와 끝난 Phase 1~5
  구현 기록, 레거시 런북·루트 문서를 지웠다. 남긴 것은 코드·CI·설정이 인용하는
  문서와 현재 런북뿐이다. 내용은 git 이력에 있다:
  `git log --diff-filter=D -- docs/`.
- **2026-11-12 — Phase-0 판정 장치 퇴역** (`2026-11-12-phase0-retirement-plan.md`).
  완료 계약 에라타·재심 기록과 그 설계 문서를 지웠다 — Phase 0 는 2026-10-22
  서명(#920)으로 닫혔고 완료 기준은 `TOS_PAPER_READY` 다.

현재 런타임 스냅샷은 [../PROJECT_STATUS.md](../PROJECT_STATUS.md), TOS 로드맵은
[2026-11-11-tos-platform-roadmap.md](2026-11-11-tos-platform-roadmap.md) 다.

## 모든 계획 문서 (생성됨)

<!-- plans-index:begin -->
| Plan | Status |
|---|---|
| [2026-07-20-tos-boundary-and-import-firewall-design.md](2026-07-20-tos-boundary-and-import-firewall-design.md) | **설계 문서 #1 — tos/ 경계 & import-firewall 계약 (v2, 비준 대상)** — IMPLEMENTATION-PLAN-002 §2 그린필드 경계의 프로젝트 측 확정 입력물. §1 관계 모델(격리 동거→콘텐츠 이주→역전; 운영↔tos 양방향 import 금지, dual-use는 커먼즈 승격), §2 경계 3분류, §3 import 정의(직접=default-deny/내부 금지=전이 포함) + 허용목록 v2 + 3층 강제(커스텀 AST 게이트·import-linter 전이 검출·required CI check) + §3.4 `shared/determinism` 추출 선행 작업, §4 SAFE-045 계층 방어(자격증명·라우트 부재 1차, 잔여 리스크 정직 기록), §5 독립 배포 단위+VER §2.3/§3/§9 정렬 run manifest 7항목, §6 개정 로그+repo 분리 트리거, §7 비준 체크리스트 8항목. v1은 독립 비평 리뷰 REJECT(CRITICAL 2 실증: backtest 허용 모듈의 `shared.execution`·MLflow 전이 import) → v2 전 findings 반영. **2026-07-20 운영자 비준(v2) — 효력 발생.** Phase 1(EV-L1 비전송) 코드/테스트 착수 승인. §6.3 선행 작업 2건 완료(2026-07-20): `shared/determinism` 신설(+`ContractSpec`→`shared/instruments`), 3층 게이트(`tools/tos_firewall_check.py`·`.importlinter`·CI `tos-firewall`)+최소 `tos/` 스켈레톤. **다음(설계 #2)도 2026-07-20 비준 완료.** |
| [2026-10-07-tos-cp3-first-tenant-kickoff.md](2026-10-07-tos-cp3-first-tenant-kickoff.md) | **조사 완료 · 운영자 승인 2026-10-07 · 결정 9 는 10-08 (a) 로 재결정 · §5 1 (B1a)·2 (B1b·B2·B3) 구현** (6회차: #874·#876·#877 리뷰 처분 + #879 결정 9 + B3 반영). 상위 계획(`2026-10-06-tos-control-plane-and-first-tenant-plan.md` §3 CP-3 — 2026-11-20 은퇴, `git log --diff-filter=D -- docs/plans/`)이 「전략 선택은 미정 · 후보 비교표 필요」로 남긴 자리를 이 문서가 채운다. 이 문서는 실행·배포·live 승인 문서가 아니다. 실전 선물 주문·증거금 투입은 영구 정책 차단이다. |
| [2026-10-08-tos-cp3-band-source-wave-plan.md](2026-10-08-tos-cp3-band-source-wave-plan.md) | 상태 없음 |
| [2026-10-08-tos-cp3-venue-limit-source-and-probe-design.md](2026-10-08-tos-cp3-venue-limit-source-and-probe-design.md) | 상태 없음 |
| [2026-10-09-tos-cp3-tenant-render-and-boot-path-plan.md](2026-10-09-tos-cp3-tenant-render-and-boot-path-plan.md) | 상태 없음 |
| [2026-10-10-tos-cp3-live-field-producer-plan.md](2026-10-10-tos-cp3-live-field-producer-plan.md) | v8 (2026-10-14, §3.2a 월물 교차 시드 추가 — §6.2 운영자 결정 반영, 독립 리뷰 세 라운드 처분 §9; v4 = 2026-10-10 독립 리뷰 세 라운드 처분 — §8, 그 LOW 반영분이 「v5」) · 저자: 세션 모델 단독(운영자 지시 2026-09-04) · 검토: 운영자 |
| [2026-10-15-tos-cp3-band-via-producer-plan.md](2026-10-15-tos-cp3-band-via-producer-plan.md) | 상태 없음 |
| [2026-10-22-tos-rescope-plan.md](2026-10-22-tos-rescope-plan.md) | 채택 — 운영자 2026-10-22 「계획 채택해, R1~R7 CLAUDE.md 반영 PR 진행해.」 (§6 결정 1·3 처분됨, 2·4 는 남음) |
| [2026-10-24-tos-stock-mock-activation-record.md](2026-10-24-tos-stock-mock-activation-record.md) | **운영자 승인 기록 (2026-10-24).** KIS 모의 주식 테넌트 활성화 — `tests/unit/scripts/test_render_stock_tenant_mock_boot.py` 가 이 승인을 인용한다. |
| [2026-10-31-tos-synthetic-venue-ledger-plan.md](2026-10-31-tos-synthetic-venue-ledger-plan.md) | **운영자 승인 2026-10-31** — §6 결정 1 안 A 채택 · 2 독립성 의미 인정 · 3 켜는 날 11-13 이후 첫 거래일(추천대로). |
| [2026-11-01-tos-unsent-reservation-release-plan.md](2026-11-01-tos-unsent-reservation-release-plan.md) | **운영자 승인 2026-11-01** — §6 결정 1 지금 구현(10-29 보류 결정 대체) · 2 커널 변경 승인 · 3 Codex 없음, Claude 측 1회(추천대로). |
| [2026-11-04-tos-flat-exit-held-quantity-plan.md](2026-11-04-tos-flat-exit-held-quantity-plan.md) | **운영자 승인 2026-11-03**(안 A — step 6 과 같은 원천을 step 2 에 준다). 커널 `tos/src` 변경 **없음**(§2 참고). |
| [2026-11-07-legacy-removal-plan.md](2026-11-07-legacy-removal-plan.md) | 채택 — 운영자 2026-11-07 «Approve, start with L1». §7 결정 처분됨(아래). 운영자 지시 2026-11-07 「TOS 를 만들기 전의 레거시 코드로 남아 있는 불필요한 코드들을 제거 정리 계획 진행해」. |
| [2026-11-11-tos-p2-declarative-fields.md](2026-11-11-tos-p2-declarative-fields.md) | 상태 없음 |
| [2026-11-11-tos-paper-ready-relaxation.md](2026-11-11-tos-paper-ready-relaxation.md) | 상태 없음 |
| [2026-11-11-tos-platform-roadmap.md](2026-11-11-tos-platform-roadmap.md) | 채택 — 운영자 2026-11-11 (§7 세 결정 모두 추천안) |
| [2026-11-12-phase0-retirement-plan.md](2026-11-12-phase0-retirement-plan.md) | 상태 없음 |
| [2026-11-13-tos-code-halving-plan.md](2026-11-13-tos-code-halving-plan.md) | 운영자 지시로 실행 중(계획 승인 위임, 메모리 11-11) |
| [2026-11-19-tos-usage-plan.md](2026-11-19-tos-usage-plan.md) | 상태 없음 |
| [2026-11-25-tos-operator-page-legibility-plan.md](2026-11-25-tos-operator-page-legibility-plan.md) | 상태 없음 |
| [2026-11-27-tos-p4-position-fields-plan.md](2026-11-27-tos-p4-position-fields-plan.md) | 상태 없음 |
| [2026-11-27-tos-replay-plan.md](2026-11-27-tos-replay-plan.md) | 상태 없음 |
| [2026-11-28-tos-crash-survival-plan.md](2026-11-28-tos-crash-survival-plan.md) | **리뷰 — 검증 반영(§11).** 변동성·급락장 생존 개선: F1~F7 · M0~M7 · 실전 주식 논의 게이트. 언제 하는지는 한 바퀴 계획 §5 가 정한다. |
| [2026-11-28-tos-wiring-legacy-retirement-plan.md](2026-11-28-tos-wiring-legacy-retirement-plan.md) | **리뷰 — 검증 반영(§10).** 배선 정합성·레거시 퇴역: 죽은 안전 설정 · 모니터링 · 테스트 오탐 · 생산자 import · 미사용 코드/패키지 · W0~W6. 언제 하는지는 한 바퀴 계획 §5 가 정한다. |
| [2026-11-29-codex-task-briefs.md](2026-11-29-codex-task-briefs.md) | (배정 종료 2026-12-01 — 재정렬 계획 §2) Codex 에게 줄 도구 · 정리 · 전략 초안 지시문 D1–D5 · D9–D11. |
| [2026-11-29-kimi-ux-briefs.md](2026-11-29-kimi-ux-briefs.md) | Kimi 에게 줄 `/tos` 화면 작업 지시문 K1–K5(거래 일지 · 포지션 표시 · 거래 없는 이유 · 안 닫힌 것 경고 · 휴대폰). `tos-days/1` 문서 계약 포함. |
| [2026-11-29-tos-full-loop-trial-plan.md](2026-11-29-tos-full-loop-trial-plan.md) | **구간 1 종료(2026-12-09) — 절차 기록.** 판정은 [구간 1 Gate 1 기록](2026-12-09-tos-window1-gate-record.md)이다. 운영자가 며칠 연속 거래를 돌려 진입 → 청산 → 성과를 직접 확인한다. 운영 리비전 고정 · 준비 A1–A6(11-30~12-02) · 운영 구간 1(12-03~12-09, 5거래일) · 두 리뷰 항목의 배치 · 외부 위임 D1–D11 · 운영자 결정 6건. |
| [2026-11-30-kimi-followup-briefs.md](2026-11-30-kimi-followup-briefs.md) | Kimi 에게 줄 `/tos` 화면 작업 2차 K6–K10(#1218 후속 · 남은 표 세 개의 휴대폰 읽기 · 일지 날짜에서 봉 근거로 내려가기 · K6–K8 리뷰 잔여와 포지션 카드의 봉 시각 · K10 선물 무전송 측정 메모(A6))과 이번에 주지 않는 것. |
| [2026-11-30-tos-risk-first-realignment-plan.md](2026-11-30-tos-risk-first-realignment-plan.md) | **현행 — 구간 1 뒤의 순서.** 신규 전략·예측·자율주문을 동결하고 운영 구간 1 만 마친 뒤 측정 → 청산 안전 → 계좌 위험 → 독립 표본 연구(R0~R5). `ORDER_PATH` 와 `STRATEGY_ALPHA` 를 따로 판정한다. Codex 검토 반영(§8). |
| [2026-12-01-tos-futures-no-send-memo.md](2026-12-01-tos-futures-no-send-memo.md) | A6 측정 기록 — 선물 LONG·SHORT의 날짜별 봉·진입·청산·전송과 정지 사유, 진입 차단 비교식, #1212 대응 및 잔여 막힘. |
| [2026-12-01-tos-r0-baseline.md](2026-12-01-tos-r0-baseline.md) | R0 측정 기록(12-01 저녁) — 고정 상태 · digest · golden · status · day · perf, A1–A6 착지, R1 `BLOCKED` 판정과 푸는 순서. |
| [2026-12-01-tos-r2-briefs-failure.md](2026-12-01-tos-r2-briefs-failure.md) | R2.2 작업 지시문 — F1–F4 블록. 관측한 동작을 고정한다. |
| [2026-12-01-tos-r2-briefs-measure.md](2026-12-01-tos-r2-briefs-measure.md) | R2.1 작업 지시문 — 공통 지시와 M1–M5 블록(붙여 넣는 용도). |
| [2026-12-01-tos-r2-measurement-and-failure-design.md](2026-12-01-tos-r2-measurement-and-failure-design.md) | R2.1 · R2.2 설계 — 비용·집행·위험 표의 열과 값의 원천, 실패 시나리오별 기존 테스트와 더할 것, 조사에서 드러난 청산 동작 넷, 운영자 결정 4건, 구현 묶음 6개(Gate 1 뒤). |
| [2026-12-01-tos-r2-parallel-board.md](2026-12-01-tos-r2-parallel-board.md) | R2.1 · R2.2 병렬 구현 보드 — 파일이 겹치지 않는 작업 아홉(M1–M5 · F1–F4), 레인(Claude · Codex · Kimi), 통합 브랜치 `r2/integration`, 물결 사이 접점, 멈춤 조건. |
| [2026-12-01-tos-risk-first-gates.md](2026-12-01-tos-risk-first-gates.md) | 재정렬 계획의 게이트 판정 기준 — R1 시작 조건 · Gate 1 의 두 판정 · 손절 증거 · R2.3 필수 입력 · UX Gate · Gate 3·4 사전 고정. |
| [2026-12-02-tos-exit-unblock-design.md](2026-12-02-tos-exit-unblock-design.md) | 청산 막힘 해소 설계(등급 A) — #1242 · #1243 · #1244. 적용은 Gate 1 뒤. |
| [2026-12-02-tos-r2-wave2-briefs.md](2026-12-02-tos-r2-wave2-briefs.md) | R2 물결 2 지시문 — M6(Kimi) · M7(Codex) · M8 · M4(Claude). |
| [2026-12-02-tos-resting-exit-cancel-design.md](2026-12-02-tos-resting-exit-cancel-design.md) | 떠 있는 청산 주문 취소 설계(등급 A) — 약정 흐름 밖의 취소 전송 경로 · 장 마감 전 쓸기. 적용은 Gate 1 뒤. |
| [2026-12-03-operational-valid-code-realignment-plan.md](2026-12-03-operational-valid-code-realignment-plan.md) | **수행 완료(12-03 라운드 · PR 22건, 기록 §8) — 실운영 유효 코드 중심 재편.** 남은 항목은 §8 의 «하지 않은 것» 표가 가리키는 곳으로 넘어갔다(R2 보드 M4 · M5 는 Gate 1 뒤, 세션 래퍼 문구는 승격 #1340 뒤). 기준선 재현 후 백업·복원과 보안 수정을 우선한다. 미사용 코드·중복·시험 경로는 독립적으로 정리하고, 이후 읽기 전용 replay/perf 조회를 확장한다. 줄 수보다 실제 위험 증거와 사용자 작업 완료를 게이트로 삼는다. |
| [2026-12-03-tos-rfc-alignment-and-modularization.md](2026-12-03-tos-rfc-alignment-and-modularization.md) | TOS 아키텍처 조사와 원본 RFC 대조 — 한 저장소를 유지하고 시세 · 전략 · 실행 · 조회 · 연구의 변경 범위를 좁힌다. 첫 후보는 거래 일지 집계, 둘째는 종목 식별 반복. 거래 실행 코어의 통합 범위는 보류. |
| [2026-12-03-tos-rfc-alignment-execution-plan.md](2026-12-03-tos-rfc-alignment-execution-plan.md) | 위 계획의 실행 계획 — 네 단계를 코드와 대조해 지금 할 수 있는 것(대조 · 일지 합계 단일화 M11)과 막힌 것(종목 등록 · 코어)으로 나눈다. 판정표는 [수행 기록](2026-12-03-tos-rfc-alignment-execution-record.md). |
| [2026-12-03-tos-rfc-alignment-execution-record.md](2026-12-03-tos-rfc-alignment-execution-record.md) | 상태 없음 |
| [2026-12-04-tos-reservation-release-amendment.md](2026-12-04-tos-reservation-release-amendment.md) | 상태 없음 |
| [2026-12-05-tos-account-risk-design.md](2026-12-05-tos-account-risk-design.md) | **운영자 승인 2026-12-05(1단계).** R2.3 계좌 위험 한도 설계 — 운영자 승인값(12-05) · 값의 원천 · 판정 규칙 · 1단계(읽기 전용 판정)와 2단계(세션 적용, 별도 승인) |
| [2026-12-05-tos-operational-necessity-and-modularization-plan.md](2026-12-05-tos-operational-necessity-and-modularization-plan.md) | **로드맵 편입(운영자 결정 2026-12-06) — 운영 필요성과 모듈화.** 12-05 실측상 backtest 2,574줄을 제외한 409모듈이 `compose.cli` import 시 모두 적재된다. 시험·명세 표면과 재노출을 먼저 정리하고 composition·전송·체결을 결정/증거/복구 동등성 아래 단계적으로 분해한다. M0·M1은 12-10 승격 뒤에, 동결 대상인 M2~M4는 문서 §8의 조건 뒤에 착수한다(M3·M4는 등급 A). 크기 예산 예외 11건의 만료일은 2027-03-31. |
| [2026-12-05-tos-r2-3-briefs.md](2026-12-05-tos-r2-3-briefs.md) | R2.3 작업 지시 — 계좌 위험 1단계의 구현 단위 A1 ~ A5 와 설계 리뷰 잔여 여섯(#1324)의 결정 |
| [2026-12-08-tos-modularization-m0-record.md](2026-12-08-tos-modularization-m0-record.md) | 위 계획의 M0 기록 — 소비자(프로세스 진입점 둘, 방화벽 예외 없음) · 후보 분류(다섯 파일의 운영 소비자 없는 공개 정의 78) · 행동 고정의 빈 곳 넷(C1 ~ C4) · 기준선 재측정 · M1 의 후보와 순서. M1 의 모든 항목은 `expected_code_digest` 를 바꾸므로 구간의 고정 뒤에 `main` 에 머지한다. |
| [2026-12-09-tos-day-order-expiry-design.md](2026-12-09-tos-day-order-expiry-design.md) | **구현됨 — 운영자 결정 2026-12-11 · #1382 로 머지 · #1385 로 주식 세 트리에 켜짐** — 날 넘긴 미체결 지정가 종결 설계(등급 A · DR-0007 안) — #1348. 거래일이 끝난 접수 주문을 그 날짜의 조회가 «체결 0» 을 두 번 말할 때 `EXPIRED` 로 닫는다. 증인과 관측자가 술어 하나를 함께 쓴다. 측정(12-09): 만료된 행은 잔여 수량이 그대로 남고 체결된 행은 체결로 보인다. |
| [2026-12-09-tos-window1-gate-record.md](2026-12-09-tos-window1-gate-record.md) | 구간 1(12-03 ~ 12-09) Gate 1 기록 — 000660 · 005380 모두 `WINDOW_INCOMPLETE`(12-04 호스트 재부팅) · `ORDER_PATH_PASS` · `STRATEGY_ALPHA_UNPROVEN`. 손절 집행 OBSERVED 8 · NOT_SENT 9. 계속 · 수정 · 중단은 운영자 결정(§6) |
| [2026-12-12-tos-yaml-native-futures-strategy-plan.md](2026-12-12-tos-yaml-native-futures-strategy-plan.md) | **Y0~Y2 완료(#1380 · #1383 · #1392) · Y3 진행 중** — 레거시 Setup D 백테스트·전략 클래스·과거 성과를 퇴역시키고 tenant YAML을 생산·리플레이·연구의 단일 정본으로 완성한다. fields 시드 선언, KIS GET-only mini 데이터, 다음 봉·비용·미체결·독립 표본 검증을 Y1 동등성 → Y2 삭제 → Y3 측정 → Y4 Gate 3 순서로 진행한다. |
| [2026-12-16-process-improvement-plan.md](2026-12-16-process-improvement-plan.md) | **운영자 지시 2026-12-16 — 과정 개선.** 11개월 이력 · 방어 코드 · 유사 코드 측정을 바탕으로: 재사용 우선(공식 KIS 예제 → 선언된 의존성 · 유지되는 라이브러리 → 직접 구현, PR 본문의 «재사용 확인») · 장부 줄이기(코드 지문 · 크기 예산 · 이 색인) · 리뷰와 시험의 반복 줄이기. 규칙은 루트 `CLAUDE.md` 에 반영. 운영자 결정 넷은 §8. |
| [2026-12-16-tos-stock-limit-price-tick-alignment-design.md](2026-12-16-tos-stock-limit-price-tick-alignment-design.md) | **구현 완료 — PR1 #1416(2026-12-17) · PR2 #1440(2026-12-18) 머지, #1390 닫힘** — 주식 지정가의 호가 맞춤 설계(등급 B · #1390). 후보 지정가가 봉 종가를 그대로 써서 종가가 호가 단위 밖인 봉(봉당 4~10%)은 진입 · 청산이 모두 전송되지 않는다. 운영자는 §9 의 넷을 모두 추천대로 정했다: 취소 설계 §9 의 결정 5 를 호가 맞춤에 한해 연다 · 자리는 «가»(생산자 발행, 진입 · 청산 함께) · 방향은 내림 · PR1 과 PR2 는 하루 간격으로 고정에 싣는다. |
| [2026-12-16-tos-yaml-native-y0-baseline.md](2026-12-16-tos-yaml-native-y0-baseline.md) | 위 계획의 Y0 기록 — 다섯 트리의 결정(정답 575 · 561 · 380 · 474 · 707 구간) · 시드 요구 780 과 첫 세션 제외 · 고정 프레임의 생산 저널 해시 다섯 · `sample_when` 후보 비교(`usable` 과 오늘의 `seed_capacity` 가 고정본·실데이터 양쪽에서 같은 4303 / 7944 / 662). Y1 이 `decision_digest` · `expected_code_digest` · 상주 paper 세션에 닿지 않는다는 조사(§6). |
| [2026-12-25-tos-exit-limit-adverse-ticks-design.md](2026-12-25-tos-exit-limit-adverse-ticks-design.md) | **결정됨(운영자 2026-12-25) · 구현 전** — 주식 청산 주문만 종가에서 불리한 쪽 5틱의 지정가로 내는 설계(등급 A · #1446). 새 전송 경로 없이 발행 선언 한 줄과 구성 설정 한 칸으로 한다. 잎은 이어 쓴다. |
| [2026-12-26-tos-gate3-setup-d-preregistration.md](2026-12-26-tos-gate3-setup-d-preregistration.md) | **운영자 승인 2026-12-27.** Gate 3 사전 등록: Setup D(VWAP 되돌림) 선언 그대로를 KIS 원문 연구용 저장본에서 한 번 판정한다. 판정 구간(진입 조건이 마지막으로 바뀐 2026-07-01 뒤의 109 결정 세션 — 손절과 청산은 2026-10 에 한 번 더 바뀌었고 그 뒤는 49) · 기준선(필터 없는 z 진입) · 기대값과 최악 손실의 합격선 · 두 번 보는 규칙 · 실행 절차. 손익 지표는 그 절차로 한 번만 읽는다. |
<!-- plans-index:end -->


## Adding A Plan

1. Add new plans at `docs/plans/2026-MM-DD-<slug>.md`, at most 300 lines
   (CLAUDE.md R4 — 넘으면 범위를 쪼갠다).
2. 문서 머리의 `상태:` 한 문단이 위 표의 칸이 된다(`tools/plans_index.py --write`
   가 다시 만든다) — 끝났으면 끝났다고 적는다.
3. 끝났고 코드·설정·CI 가 그 경로를 인용하지 않게 된 기록은 **지운다** —
   git 이력이 보존한다. `archive/` 는 2026-11-13 에 없어졌다.
