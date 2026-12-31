# Project Status — KIS Unified STS

기준: 2026-12-25(계좌 위험 2단계 · R3 · R4 세 행의 운영자 결정은 2026-12-31). **지금 도는 것만 적는다.** 끝난 일의 서사는 git 이력에 있다
(`git log --diff-filter=D -- docs/`). 계층 이름과 비협상 규칙은 루트
`CLAUDE.md`, tos 작업 규율은 `tos/CLAUDE.md` 가 정본이다.

## 무엇이 돈다

| 축 | 지금 | 정본 |
| --- | --- | --- |
| 실행 권한 | TOS 커널(`tos/`) + 런타임(`tos/runtime/`). 레거시 거래 런타임은 없다(L1–L7). 그 코드와 태그 `legacy-final` 은 2026-11-25 squash 이전 이력에만 있다 — 꺼내는 법은 [INDEX](INDEX.md) 머리말 | [legacy removal](plans/2026-11-07-legacy-removal-plan.md) |
| 운영자 표면 | `sts tos status` · `inspect` · `replay` · `perf` · `day` · `account-risk` · `ingest-bars` · `export-bars` · `export-days` · `export-symbols` · `export-status`, 대시보드 `/api/tos/*`+`/health`, UI `/tos`(상태 띠 · tenant 카드 · 판단 근거 · 거래 현황 · 사건 기록 · 계좌 위험 · 시스템 내부 — 호스트 내보내기는 장중 5분 주기, 화면 조회는 15초). 전부 읽기 전용이다 | [public interfaces](architecture/tos-public-interfaces.md) |
| 웹 입구 | Caddy 호스트 `DASHBOARD_HOST_PORT=5081` 하나. `dashboard:8001` · `strategy-builder-ui:3100` 은 내부 전용 | [ports](ports.md) |
| 실주문 | **0.** 실전 키는 GET 전용, 선물은 SYNTHETIC(결정만 · 전송 꺼짐), 실전 선물 주문·증거금은 영구 정책 차단 | CLAUDE.md 비협상 규칙 |

## 도는 tenant (`config/tos_runtime/`)

| 트리 | 전송 | 역할 | cron(KST, 평일) |
| --- | --- | --- | --- |
| `paper` | SYNTHETIC | 상주 부팅증명 세션 | 08:45 start · 15:45 stop |
| `cp3-setup-d-long` | SYNTHETIC 미니선물 | Setup D LONG 신호 관측 | 08:38 |
| `cp3-setup-d-short` | SYNTHETIC 미니선물 | 대칭 관측 | 08:40 |
| `cp3-setup-d-stock-005930` | KIS **MOCK** 주식 | 카나리아 — 주문 경로가 매일 살아 있는지(R4 프로브 진입 · `position_context` 없음) | 08:53 |
| `cp3-setup-d-stock-000660` | KIS **MOCK** 주식 | 실험 A — Setup D LONG · YAML 손절 −100bp · 목표 +150bp | 08:55 |
| `cp3-setup-d-stock-005380` | KIS **MOCK** 주식 | 실험 B — RSI / Williams %R 되돌림 · YAML 손절 −300bp · 목표 +100bp | 08:57 |

- 주식 셋은 1주 단위다. 시간 청산과 일괄 장 마감 청산은 없고, 청산은 tenant 가 선언한 규칙이 낸다.
- **전략은 tenant YAML 뿐이다.** 전략 파라미터의 정본은 그 트리 안(`fields.yaml` · `strategies/` ·
  `strategy_bindings.yaml`)에만 있다.
  레거시 Setup D 증인과 전략 파일은 퇴역했다(YAML 단일화 Y0–Y2 · #1380 · #1383 · #1392).
- **tenant 다섯은 고정 리비전에서 부팅한다**(`~/.config/kis-probes/tos-session-ref` ·
  `tools/tos_cp3/ops/session_pin.sh` · [런북](runbooks/tos-paper-boot.md) §7.2-e-1). 상주 paper 세션과 콜드
  백업 래퍼는 매일 `origin/main` 이다. 그래서 main 의 머지는 고정을 옮기기 전까지 tenant 에 닿지 않는다.
- 주식 트리는 `config/tos_stock_tenants/TENANTS.yaml` 에서 렌더한다(생성물은 손으로 고치지 않는다 —
  `python scripts/tos/render_stock_tenant_trees.py` 가 검사, `--write` 가 재생성).
- 콜드 백업은 18:00(paper) · 18:20(LONG) · 18:40(SHORT) · 19:00/19:05/19:10(주식 셋)에 돈다. 바뀌지 않은 잎은
  다시 뜨지 않는다(#1451 · [런북](runbooks/tos-evidence-cold-backup.md)).

## 로드맵의 어디인가

순서는 측정 → 청산 안전 → 계좌 위험 → 독립 표본 연구다
([재정렬 계획](plans/2026-11-30-tos-risk-first-realignment-plan.md) · [게이트](plans/2026-12-01-tos-risk-first-gates.md)).
`TOS_PAPER_READY` 는 2026-11-18 에 선언됐다. **전략의 우위는 증명되지 않았다**(`STRATEGY_ALPHA_UNPROVEN`).

| 단계 | 상태 | 근거 |
| --- | --- | --- |
| R0 기준선 | 끝 | [R0 기준선](plans/2026-12-01-tos-r0-baseline.md) |
| R1 구간 1(12-03~12-09) | 000660 · 005380 둘 다 `WINDOW_INCOMPLETE`(12-04 호스트 재부팅) · `ORDER_PATH_PASS` | [구간 1 기록](plans/2026-12-09-tos-window1-gate-record.md) |
| R2 측정 · 청산 가시성 · 계좌 위험 1단계(표시) | 코드는 12-11 승격(#1340). **완료 판정은 아직 없다** — Gate 2 설계 검증은 근거가 있고 UX Gate 에 빠진 것이 있다 | #1470 |
| 계좌 위험 2단계(세션에서 실제 거부) | 설계 전. 별도 등급 A 설계와 운영자 승인. 순서(운영자 결정 2026-12-31): #1577 의 리뷰 잔여 두 건을 고친다 → 고친 판정을 한 구간(5거래일 · 2027-01-04 ~ 01-08) 본다 → 그 구간 뒤에 설계 문서 | [계좌 위험 설계](plans/2026-12-05-tos-account-risk-design.md) |
| YAML 단일화 Y3(연구용 체결 · 비용 · 지표 · mini 데이터 장부) | 진행 중 | [YAML 단일화 계획](plans/2026-12-12-tos-yaml-native-futures-strategy-plan.md) |
| R3 = Y4 독립 표본 연구(Gate 3) | **1차 판정 기각(2026-12-27)** — 합산의 최악일과 낙폭이 운영자 한도(200만 원)를 넘었다. 선물 Setup D 는 전략 개발을 멈추고 관측 · 안전 집행 용도로 둔다(세션 · 트리 · 고정은 그대로). 경과: 최소 표본 · 표본 출처(KIS 원문 연구용 저장본) · 비용과 미체결 가정은 고정했다(2026-12-26). 연구용 저장본을 호스트에 지었고(결정 세션 223 · 진입 조건이 마지막으로 바뀐 뒤 109 · 손절과 청산까지 지금 꼴이 된 뒤 49), 기준선 · 판정 구간(109) · 합격선을 적은 [사전 등록 문서](plans/2026-12-26-tos-gate3-setup-d-preregistration.md)를 운영자가 승인했고(2026-12-27), 그 문서 §6 대로 한 번 돌린 결과가 §9 다. **새 가설은 등록하지 않는다(운영자 결정 2026-12-31)** — R3 는 멈춘 채 둔다 | 게이트 §6 |
| R4 LLM 파일럿(Gate 4) · R5 고정 구간 넷 | 시작 전. R4 는 고정 구간 누적과 계좌 위험 2단계가 끝날 때까지 동결을 유지한다(운영자 결정 2026-12-31 — Gate 4 채택선 문서를 미리 쓸지 물은 데 대한 답) | 재정렬 계획 |

동결(게이트가 열릴 때까지): 신규 전략 · 추세 필터 · 위험 기반 수량(#1199) · SYNTHETIC 선물 전송(#1212) ·
LLM 주문 도구 · 커널 재작성 · 모듈화 M2~M4.

**고정은 «준비되는 대로 그날 밤» 옮긴다**(운영자 결정 2026-12-11 — 리뷰 1회 + CI + 장 마감 뒤). 그 대신 R5 가
요구하는 5거래일 고정 구간은 12-11 뒤로 쌓이지 않았다. 구간은 #1446 의 고침이 고정에 실린 뒤의 첫 부팅부터
센다(운영자 결정 2026-12-25 · 게이트 §1).

## 지금 열려 있는 결손

| 무엇 | 영향 | 자리 |
| --- | --- | --- |
| 청산 지정가가 미체결로 걸리면 그날의 청산이 전부 막힌다 | 손절이 필요한 날 포지션이 다음 날로 넘어간다(12-23 005930 실제 발생). 다음 거래일 부팅에서 만료로 풀린다 | #1446 — 청산 주문만 종가에서 불리한 쪽 5틱의 지정가로 낸다(운영자 결정 2026-12-25 · [설계](plans/2026-12-25-tos-exit-limit-adverse-ticks-design.md) · 구현 전 · 잎은 이어 쓴다) |
| 재시작을 건넌 체결 · 취소 첫 관측이 신규 위험 정지에 걸린다 | 발생 0건 | #1413 — 코드로 고치지 않는다(운영자 결정 2026-12-25) · 확인 → 재무장 절차를 런북에 쓰는 중 |
| 부분 체결된 진입은 잔량이 닫힐 때까지 청산도 진입도 막힌다 | 수량 1주인 동안 닿지 않는다 | #1244 |
| 체결 뒤 예약 해제가 늦다(해제 스냅샷 나이 상한) | 상한을 6초 → 20초로 올렸다(#1459). 효과는 그 고정의 첫 거래일에 다시 잰다 | #1449(닫힘) · #1459 |

## CI 가 막는 것

`tos-gate`(`tools/tos_redigest.py --check`) · `tos-firewall` · `ruff` 가 필수 체크다.
방화벽 계약은 [boundary design](plans/2026-07-20-tos-boundary-and-import-firewall-design.md)
§3, 테스트 병렬 규칙은 [CI_PARALLEL_NOTES](CI_PARALLEL_NOTES.md). UI 검사(`npm test` · `build` · `lint`)는
경로 조건부이고 필수 체크가 아니다.

## 알려진 위험

- **달력은 «알려진 휴일» 목록일 뿐이고, 그날 장이 열리는지는 아침에 KIS 가 답한다**(운영자 결정
  2026-11-29, #1194). `config/tos_runtime/*/calendar.yaml` 여섯 트리와 `config/market_schedule.yaml` 에
  2027 휴장일 25건이 들어 있다(출처: 2027년 월력요항). 목록에 없는 휴장은 아침 확인이 잡고, 잘못 들어간
  날은 하루 쉬는 것으로 끝난다. 2026 목록에는 평일 휴장 셋(05-01 · 06-03 · 07-17)이 빠져 있어 그 구간의
  리플레이 거래일 판정은 틀린다.
- **지속 잎은 규칙이 바뀌면 이어 쓸 수 없다.** 부팅은 잎의 전 이력을 재도출하므로
  (`engine_driver.yaml::replay_window_events: 1000000`), 리플레이가 재해석하는 배선이나 결정 계약을 바꾼
  리비전으로 고정을 옮기려면 잎 절차가 먼저다(런북 §7.2-f-1). 잎당 부팅 재도출이 60초를 넘으면 창을 줄일지
  다시 논의한다(운영자 결정 2026-11-28).
- **paper 잎은 genesis 없이 이어 쓴다.** 이력에 비례하는 비용이 여기서 먼저 드러난다 — 소비 영수증 조회가
  4만 행 무렵부터 패스 예산을 넘겼고(#1450 · #1465 로 고침), 저널 다시 읽기가 남아 있다(#1467).
- **모의 계좌는 만료된다.** 2026-12-18 에 주식 모의 계좌를 새로 받았고, 12-21 세션부터 주식 잎 셋이 새 잎이다.
  주문이 계좌 오류로 거절되면 그날 계좌부터 의심한다.
- **호스트는 WSL 한 대다.** Windows 쪽 디스크가 가득 차면 세션이 통째로 죽는다(2026-12-22 · #1445).
- 크기 예산 등재 11건의 기한은 **2027-03-31** 이다(`config/tos_size_budget.yaml`). 지나면 필수 체크
  `tos-firewall` 이 모든 PR 에서 빨갛다.
