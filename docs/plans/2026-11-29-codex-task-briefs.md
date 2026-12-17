# Codex 에게 줄 작업 지시문 (도구 · 정리 · 전략 초안)

상태: (배정 종료 2026-12-01 — 재정렬 계획 §2) Codex 에게 줄 도구 · 정리 · 전략 초안 지시문 D1–D5 · D9–D11.

작성 2026-11-29 · [한 바퀴 계획](2026-11-29-tos-full-loop-trial-plan.md) §6 의 D1–D5 · D9–D11.
작업 하나 = 브랜치 하나 = PR 하나. **「공통 지시」 + 작업 하나의 블록**을 붙여 넣는다.
급한 순서: D1 · D2(12-02 까지) → D9 → D10 → D3 → D4 → D11 → D5. 화면 작업은
[Kimi 지시문](2026-11-29-kimi-ux-briefs.md)에 있다.

## 공통 지시

```text
저장소: kis_unified_sts (GitHub 공개 저장소). 먼저 루트 CLAUDE.md 와 tos/CLAUDE.md 를 읽는다.

범위 밖(손대지 않는다 — 필요해 보이면 PR 본문에 «필요한 것» 으로 적는다):
- tos/src, tos/runtime/src (커널 · 런타임). 고치면 release digest 가 바뀌고 운영 잎이 깨질 수 있다.
- config/tos_runtime/ 의 출하 트리 6개, config/tos_runtime/decision_generations.yaml.
- tools/tos_cp3/runners/, tools/tos_cp3/ops/ (세션 래퍼 · 운영 스크립트), crontab.
- shared/decision/setups/vwap_reversion.py, shared/strategy/exit/setup_target_exit.py 와 그 의존(동결된 증인).
- 실전 주문 경로. 실전 선물 주문 · 증거금은 정책상 영구 차단이다 — 제안도 하지 않는다.

지켜야 할 것:
1. 방화벽: tools/ 와 services/ 는 `tos`, `tos_runtime` 을 import 하지 않는다. tos/ 밖의 것은 tos 를 못 읽는다.
2. 전략은 코드가 아니라 선언형 YAML 이다. 임계값 · 종목 · 수량을 파이썬에 넣지 않는다.
3. 공개 저장소다. 실제 시세 · 체결 · 손익 · 계좌 · data/ 유래 값을 코드 · 테스트 · 문서 · 커밋 메시지에 넣지
   않는다. 테스트 데이터는 `random.Random(seed)` 로 만든 합성값이다. `.env*`, `.kis_token_*` 를 읽지 않는다.
4. 남겨야 할 «왜» 는 그 줄 위의 `# SAFETY:` 한 줄이다. 긴 주석 · 긴 docstring 은 도구가 지운다.
5. 새 검사기 · 새 가드 · 새 의존성을 만들지 않는다. 기존 테스트를 느슨하게 하지 않는다 — 그래야 통과한다면
   멈추고 그 사실을 적는다.
6. 공유 venv 에 pip install 하지 않는다. git stash 를 쓰지 않는다. main 에 직접 푸시하지 않는다. 머지하지 않는다.

확인(전부):
  ruff check .
  python tools/tos_firewall_check.py
  python tools/tos_redigest.py --check
  python tools/tos_size_budget.py --check
  python -m tools.tos_cp3.replay --golden check
  pytest tests/tools -q            # 20분쯤. 다른 무거운 실행과 겹치지 않게
  (작업이 닿는 다른 테스트 묶음)

PR 본문: 무엇을 · 왜 · 어떻게 테스트했나(위 명령의 결과) · 등급(B) · 수용 기준 체크리스트 · 범위 밖이라
손대지 않은 것. 커밋 메시지는 `feat(tools/tos_cp3): …` 꼴의 한국어 한 줄.
```

## D1 — `sts tos day`: 하루 · 구간 성과를 한 표로 (기한 12-02)

```text
만들 것: `sts tos day [--from YYYY-MM-DD] [--to YYYY-MM-DD] [--json]` (cli/commands/tos_status.py 에 등록,
구현은 tools/tos_cp3/day_report.py). 읽기 전용 — 잎의 sqlite 는 `mode=ro` 로 연다(perf.py 가 하는 방식).

재사용: tools/tos_cp3/perf.py(체결 · FIFO 손익 · 집계 밖 미해결), status_board.py(부팅 결과 · 포지션 값 부재
사유 POSITION_CONTEXT_ABSENT), config/tos_stock_tenants/TENANTS.yaml(역할), 세션 디렉터리의 finality.yaml
(source_revision). 같은 계산을 두 번 만들지 않는다 — perf 의 함수를 불러 쓴다.

함께 고칠 것: perf.py 의 `TENANT_TREE_GLOB = "cp3-setup-d-stock-*"` 때문에 선물 두 트리가 안 보인다.
선물 잎도 읽되, 체결이 없는 잎은 «신호만» 으로 표시한다(지어낸 손익을 만들지 않는다).

출력: 사람이 읽는 표(기본)와 `--json`. JSON 은 `tos-days/1` 계약 — 2026-11-29-kimi-ux-briefs.md 의 K1 블록에
있는 그 모양 그대로다(화면 작업자가 같은 글을 본다. 바꿔야 하면 그 문서를 같은 PR 에서 고친다).
표의 맨 위: 고정 리비전 · 구간 · «깨끗한 날 n / m». tenant 마다 날짜 행과 합계. 역할이 canary · signal_only 인
tenant 는 전략 합계에서 뺀다. KIS_MOCK 과 SYNTHETIC 손익을 더하지 않는다. 손익에는 «비용 전» 을 적는다.
`sts tos export-days` 도 더한다 — export-symbols 와 같은 디렉터리에 JSON 을 쓴다(대시보드가 읽는다).

합격 기준: 합성 잎(테스트가 tmp_path 에 만든 sqlite)으로 — 왕복 있는 날 · 거래 0 인 날 · 안 돈 날 ·
부팅 거부 · 세션 종료 뒤 보유 · 미해결 1건 · 손절로 닫힘/목표로 닫힘 구분 · 선물 신호만. JSON 이 계약의
모든 키를 낸다. 기존 perf 테스트가 그대로 통과한다(주식 출력 바이트 동일).
```

## D2 — 호스트의 외부 파일이 테스트를 깨뜨린다 (기한 12-02)

```text
사실: 어떤 체크아웃에는 config/tos_runtime/cp3-setup-d-stock-005930/.omc/ 같은 도구 상태 디렉터리가 있다
(.gitignore 됨). 세 곳이 `rglob("*")` 로 그것을 설정 파일로 센다:
- tos/runtime/tests/compose/test_tenant_tree_stock.py::_files (123-124행) — 13 실패
- scripts/tos/render_stock_tenant_trees.py (226행 근처) — `--write` 가 .omc 를 형제 트리로 복사한다
- tests/tools/test_tos_stock_tenant_render.py (100행 근처) — 7 실패
그리고 tests/unit/storage/test_clickhouse_policy.py::test_shared_db_package_removed 는 디렉터리 존재를 본다 —
shared/db 에 오래된 __pycache__ 만 있어도 실패한다.

고칠 것: 세 곳이 «이름이 점으로 시작하는 디렉터리 아래» 와 `__pycache__` 를 세지 않는다. 한 군데의 작은
함수로. 렌더러는 그런 경로를 읽지도 쓰지도 않는다. test_shared_db_package_removed 는 `__pycache__` 를 뺀
실제 파일이 없음을 본다.

약화 금지: 점으로 시작하지 않는 알 수 없는 파일(예: 새 `extra.yaml`)이 tenant 트리에 생기면 지금처럼
실패해야 한다. 그것을 증명하는 테스트를 더한다. 파일을 지워서 통과시키지 않는다. git 을 subprocess 로
부르지 않는다(tos 테스트는 hermetic).

합격 기준: tmp_path 에 트리를 복사하고 `.omc/state/x.json` 을 넣은 입력에서 세 곳 모두 정상, `extra.yaml` 을
넣은 입력에서는 실패. tos/runtime/tests/compose 전체와 공통 확인 명령 통과.
```

## D3 — 비용 · 슬리피지 · MDD 를 넣은 성과표

```text
대상: tools/tos_cp3/hypothetical_pnl.py(`ASSUMPTIONS` 가 NO_FEES · NO_SLIPPAGE · FILL_ALWAYS_ASSUMED 로 고정),
tools/tos_cp3/perf.py(비용 전 · MDD 없음), day_report.py(D1 이 먼저 머지돼 있어야 한다).

만들 것: 설정 파일 하나(config/tos_cost_model.yaml — 수수료율 · 세율 · 슬리피지 틱 수 · 한 봉 지연 여부.
값은 지어낸 기본값이 아니라 **0 으로 두고** 운영자가 채운다)와 그것을 읽는 계산. 설정이 전부 0 이면 지금
출력과 바이트 동일해야 한다(정답 파일 다섯 개 불변). 최대 낙폭(MDD) · 최악의 하루 · 연속 손실 수를
perf 와 day 에 더한다 — 왕복 손익의 누적 곡선에서 계산한다.

합격 기준: 손계산한 합성 사례로 수수료 · 세금 · 슬리피지 · MDD · 연속 손실 검산. 0 설정에서 기존 테스트와
`--golden check` 불변. 대시보드 타입(services/dashboard/routes/tos_bars.py::HypotheticalTrade)과 UI 용어집에
닿는 변경이 필요하면 하지 말고 적는다.
```

## D4 — 급락 추세 필터와 재진입 조건의 YAML 초안

```text
배경: 되돌림 진입은 한쪽으로 계속 가는 날에 연달아 손절한다(docs/superpowers/specs/
2026-07-07-setup-d-trend-filter-design.md 의 사례). 지금 tenant 의 fields.yaml 에는 추세 필드가 없다.

만들 것(출하 트리는 건드리지 않는다): tests/fixtures 아래의 **시험용** 트리 하나에
- 필드: «가격이 VWAP 아래(위)에 최근 N 봉 내내 있었다» 를 기존 카탈로그 연산(ratio_z · gated_max/gated_min ·
  lt/gt · permissive)으로 표현한 bool 필드 둘(LONG 차단용 · SHORT 차단용, 대칭).
- 규칙: 진입 규칙에 그 bool 의 부정을 조건으로 더한 전략 YAML.
카탈로그(shared/indicators/fields/catalog.py)에 새 연산이 꼭 필요하면 최소 하나만 더하고, 기존 필드의 값이
바이트 동일함을 테스트로 보인다. N 과 임계값은 fields.yaml 의 params — 파이썬에 넣지 않는다.

합격 기준: 손계산 정답 테스트(지속이 N−1 봉이면 거짓 · N 봉이면 참 · 결측 봉 처리), LONG/SHORT 대칭 테스트,
한쪽으로만 가는 합성 분봉에서 필터 없이는 진입 n 회 · 필터가 있으면 0 회인 리플레이 테스트.
재진입 대기 · 연속 손실 중단은 커널에 값이 없어 이 작업으로는 못 한다 — 시도하지 말고 PR 에 그렇게 적는다.
```

## D5 — 되돌림이 아닌 전략 후보 한두 개 (초안)

```text
만들 것: 새 주식 tenant 역할 하나의 **초안**. config/tos_stock_tenants/ 의 레이어 방식으로
(layers/<새 역할>/ 에 strategy YAML · strategy_bindings.yaml · fields.yaml · README) — TENANTS.yaml 의 tenants
목록에는 **올리지 않는다**(출하하지 않는다). 후보: 시가 범위 돌파(개장 후 M 분의 고가를 넘으면 LONG,
손절 = 범위 하단 근처, 목표 = bp, 15:15 청산). 포지션 규칙은 000660 을 따른다(`capsule.position.side EQ
"FLAT"` 진입 가드, `side EQ "LONG"` 손절 · 목표 가드, R1 이 YAML 앵커를 정의하므로 첫 자리).

합격 기준: scripts/tos/render_stock_tenant_trees.py 로 tmp_path 에 렌더한 트리가 실제 적재기를 통과
(tests/tools/test_tos_stock_tenant_render.py 의 네 번째 종목 테스트와 같은 방식), 규칙 순서 · 경계값 테스트,
합성 분봉 리플레이에서 진입과 세 종류 청산이 각각 한 번 이상 나는 정답. 성과 주장은 하지 않는다 —
실데이터 평가는 호스트에서 따로 한다.
```

## D9 — 죽은 설정 퇴역

```text
코드 독자가 0 인 설정(2026-11-29 실측 — 저장소 전체 grep, crontab, ~/.config/kis-probes/*.sh):
  config/kill_switch.yaml          ← `enabled: true` 이고 머리말이 아직 «로드된다» 고 주장한다. 먼저.
  config/futures_margin.yaml       ← `enabled: true`, 게시하던 서비스는 없다. 먼저.
  config/streaming.yaml · config/night_futures.yaml · config/market_structure.yaml · config/macro_sources.yaml
  config/scheduled_events.yaml     ← 파서(shared/decision/context.py::load_scheduled_events)의 호출자는 테스트뿐
  config/exit/three_stage.yaml · config/tos_probes/cp3-pr1-20261012.yaml · cp3-pr2b-expired-20261014.yaml
지우지 않는 것: config/futures_live.yaml(실전 선물 주문 프로브를 거부하는 인터록 —
tools/broker_probes/common.py 가 읽는다), config/kis/auth.yaml(환경변수 계약 문서 역할 — 따로 정한다).

할 것: 파일마다 독자 0 을 PR 본문에 명령과 함께 다시 보이고 지운다. 그 파일을 가리키는 문서 · 주석 ·
`.env.*.example` 줄 · `--help` 문자열 · 죽은 파서와 그 테스트를 같이 정리한다. 루트 CLAUDE.md 의
«Runtime streams/state: Redis DB 1» 은 지금 TOS 런타임을 설명하지 않는다 — 고치지 말고 PR 에 적는다.
합격 기준: 공통 확인 명령 + pytest tests/unit -q 통과.
```

## D10 — 참조 없는 `shared/` 묶음 삭제

```text
대상(2026-11-29 실측 — 14개 진입점을 import 해도 하나도 적재되지 않는다):
  ① shared/indicators/streaming/ · shared/indicators/{daily,reference,series}.py · shared/exceptions/
     — 닫힌 묶음 3,094줄. 그 테스트 17개와 함께.
  ② shared/models/stream_models.py — 309줄, 참조 0.
  ③ shared/utils/ — 511줄, 생산 참조 0. 테스트 5개와 함께.
PR 은 ① ② ③ 셋으로 나눈다. 건드리지 않는 것: shared/streaming/ 과 shared/config/tls.py(테스트의 Redis
격리 가드가 쓴다 — 따로), shared/llm/(타입 참조 결정 필요), 증인과 그 의존.

확인된 것(다시 보일 필요는 있다): tos/ 아래에 `shared` import 는 0건이다. 방화벽 허용 목록
(tools/tos_firewall_check.py)과 .importlinter 는 이름 문자열이라 대상이 없어도 깨지지 않는다.

할 것: 삭제 전후에 진입점 import 폐포를 PR 본문에 남긴다(지운 모듈이 0개). `shared/indicators/__init__.py`
의 re-export 는 이 PR 에서 줄이지 않는다. 합격 기준: 공통 확인 명령 + pytest tests/ -q(레거시 test
워크플로와 같은 2-pass) + mypy shared/ 의 오류 수가 늘지 않는다.
```

## D11 — 쓰지 않는 패키지 제거

```text
pyproject.toml 에 선언돼 있으나 import 가 0건: matplotlib(54행과 161행 두 번) · mplfinance · statsmodels ·
structlog · rich · openai · anthropic · python-telegram-bot · beautifulsoup4 · feedparser · yfinance ·
asyncio(표준 라이브러리의 폐기된 백포트). 남기는 것: uvicorn(Dockerfile.dashboard 의 CMD 가 쓴다).
텔레그램 알림은 셸의 curl 이라 파이썬 패키지가 필요 없다.

할 것: pyproject.toml 과 uv.lock 을 함께 고친다. 로컬 공유 venv 를 건드리지 않는다 — 깨끗한 환경(CI 또는
`uv sync` 를 임시 디렉터리에서)으로 확인한다. Dockerfile 들이 그 패키지를 따로 설치하는지 본다.
D10 이 먼저 머지돼 있어야 한다(지워질 코드의 의존성을 같이 정리하기 위해).
합격 기준: 깨끗한 설치에서 `python -c "import cli.main, services.dashboard.app, tools.tos_cp3.replay"`,
공통 확인 명령, CI 의 docker 빌드 잡 green.
```
