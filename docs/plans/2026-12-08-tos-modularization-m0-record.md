# TOS 모듈화 M0 기록 — 소비자 · 후보 분류 · 행동 고정 · 기준선

상태: 위 계획의 M0 기록 — 소비자(프로세스 진입점 둘, 방화벽 예외 없음) · 후보 분류(다섯 파일의 운영 소비자 없는 공개 정의 78) · 행동 고정의 빈 곳 넷(C1 ~ C4) · 기준선 재측정 · M1 의 후보와 순서. M1 의 모든 항목은 `expected_code_digest` 를 바꾸므로 구간의 고정 뒤에 `main` 에 머지한다.

작성 2026-12-08 · 기준 main `9ad334e7` · 등급 B(운영자 결정이 근거로 삼는 사실의 기록) · 코드 변경 없음.
[모듈화 계획](2026-12-05-tos-operational-necessity-and-modularization-plan.md) §5 의 M0 네 항목을 잰 기록이다.
M1 은 이 문서의 §5 순서로 시작한다. 계획의 단계 · 조건 · 동결 목록은 바꾸지 않는다.

측정은 `origin/main` 의 분리 워크트리에서 읽기 전용으로 했다. 커널 · 런타임 소스(`tos/src` · `tos/runtime/src`)는
`origin/main` 과 `origin/r2/integration`(`3e05a64c`)이 같다(`git diff --quiet`, 2026-12-08). 12-10 승격은 이 두 트리를
바꾸지 않으므로 아래 수치는 승격 뒤에도 같다. 둘 중 하나가 바뀌면 §4 를 다시 잰다.

**계획 §8 의 착수 조건(12-10 승격 뒤)보다 먼저 쟀다.** 운영자가 2026-12-08 에 남은 작업의 병렬 진행을 지시했고, 조정자가
그에 따라 코드를 바꾸지 않는 이 측정을 앞당겼다 — 운영자가 M0 의 시점을 따로 정한 것은 아니다. 승격 뒤 같은
`git diff --quiet` 로 두 트리가 그대로임을 확인하면 이 기록을 M0 로 쓴다.

표기: **[측정]** 은 명령의 출력, **[소스]** 는 코드에서 읽은 것, **[추론]** 은 판단이다.

## 1. 소비자 — 운영 코드가 TOS 에 들어가는 길

| 소비자 | 들어가는 방법 | 직접 import |
| --- | --- | --- |
| 세션 래퍼 셋 — `run_tenant_session.sh` · `cp3_tenant_daily.sh` · `ops/restart_stock_tenant.sh` | `python -c 'from tos_runtime.compose.cli import main; …'` | 아니오 — 프로세스 경계 [소스] |
| `scripts/tos/render_paper_config.py` · `tools/tos_redigest.py` | 같은 `-c` 프로그램을 subprocess 로 | 아니오 [소스] |
| `sts tos …`(`cli/commands/tos_status.py` → `tools.tos_cp3.*`) | `inspect` · `replay` · `perf` · `export-symbols` 가 `python -P -m cp3.inspect_session` 을 띄운다 | 아니오 [소스] |
| `tools/tos_recovery_drill.py` | `-m tests.recovery._kill9_child`(런타임 시험 트리) | 아니오 — 시험용 자식 [소스] |
| `tools/broker_probes/**` · `services/dashboard/**` | import 없음. 설정 경로와 내보낸 JSON 만 읽는다 | 아니오 [소스] |
| 호스트 스크립트 셋(세션 · 상주 paper · 콜드 백업)과 crontab | `tos_runtime.compose.cli:main` | 아니오 [소스 — 모듈 이름만 읽었다] |
| wheel 둘 | `src/tos` · `src/tos_runtime` 을 싣고 각 `backtest` 를 뺀다. 진입점(entry point) 없음. `tos/runtime/cp3` 는 어느 wheel 에도 없다 | 해당 없음 [소스] |

- `python tools/tos_firewall_check.py` 는 PASS 다. `tos/` 밖에서 `from tos…` 로 보이는 줄은 모두 subprocess 로 돌리는
  프로그램 **문자열** 안에 있다. 방화벽의 예외는 없다 [측정].
- 운영이 쓰는 프로세스 진입점은 둘이다: `tos_runtime.compose.cli:main`, `cp3.inspect_session`.
- `cp3.inspect_session` 도 TOS 모듈 407개를 적재한다(커널 176 · 런타임 224 · `cp3`). `tos.engine.standins` 와
  `tos.evidence.predicates` 가 그 안에 있다 [측정].
- import 가 아닌 이름 의존이 하나 있다: `config/tos_status_board.yaml` 이 상주 paper 프로세스를 알아보는 명령줄 문자열로
  `tos_runtime` 을 쓴다 [소스]. 진입 모듈의 이름을 바꾸면 이 값도 바꿔야 한다.
- 공유 venv 에는 설치된 `tos*` 배포판이 없다 [측정]. 다른 venv · 다른 호스트의 소비자는 **확인하지 않았다**.

## 2. 후보 분류

«운영» 은 운영 적재 집합(백테스트를 뺀 커널 · 런타임, 시험을 뺀 `tos/runtime/cp3`)의 모듈이 그 이름을 import 하거나
(직접 · 패키지 재노출 · 모듈 별칭의 속성), 같은 파일의 운영 정의가 부르는 것이다. 실행까지 증명한 것은 아니다 [추론].

| 파일 | 공개 정의 | 운영 | 독립 시험 오라클 | 지원 API | 운영 소비자 없음 | 계획 §3.2 의 수 |
| --- | --- | --- | --- | --- | --- | --- |
| `tos/evidence/predicates.py` | 22 | 0 | 0 | 0 | 22 | 22 |
| `tos/capsule/predicates.py` | 23 | 7 | 0 | 0 | 16 | 19 |
| `tos/cur/predicates.py` | 22 | 10 | 0 | 0 | 12 | 15 |
| `tos/rcl/predicates.py` | 17 | 2 | 0 | 0 | 15 | 15 |
| `tos/afg/state.py` | 14 | 1 | 0 | 0 | 13 | 13 |
| `tos/engine/standins.py` | 2 | 0 | 0 | 0 | 2(시험 지원) | — |
| `tos/egressgw/gateway.py` 의 sink 둘 | 2 | 0 | 0 | 0 | 2 | — |

- **계획과 다른 곳.** 계획의 수는 «다른 운영 모듈이 직접 import 하지 않는 정의» 이고 그대로 재현된다. 같은 파일 안의
  호출까지 세면 `capsule` 의 셋(`cut_compatible` · `effective_independent_path_count` · `has_unresolved_common_mode`)과
  `cur` 의 셋(`dimension_positively_established` · `single_revision_consistent` · `no_forbidden_placeholder`)이 운영 정의에서
  불리므로 운영 쪽이다 [측정]. 그래서 다섯 파일의 운영 소비자 없는 공개 정의는 계획의 수를 더한 84 가 아니라 **78** 이다.
- **독립 시험 오라클은 없다.** 운영 소비자가 없는 정의는 모두 자기 명세 시험만 받는다. 다른 패키지의 시험이
  가져다 쓰는 경우에도 운영 모듈의 출력을 그 predicate 와 비교하는 시험은 없다 [소스 — 시험 파일 다섯을 읽었다].
- **`rcl.predicates.apply_committed` · `fold_commands`** 는 예약 원장의 기준 리듀서다. 운영의 접기는
  `tos_runtime.rcl.gates.fold_reservations_from_entries` 이고 둘을 비교하는 시험은 없다 [소스]. 지우면 «준비된 오라클»
  하나가 사라진다 — §6 의 결정 1.
- **지원 API** — `docs/architecture/tos-public-interfaces.md` 는 후보 가운데 어느 것도 이름으로 싣지 않는다 [소스].
- **`NullGatewayEvidenceSink`** — 클래스 정의(5줄)와 재노출 · `__all__` 세 줄뿐이다. 운영도 시험도 쓰지 않는다 [측정].
  `RecordingGatewayEvidenceSink` 는 커널 시험 파일 다섯이 쓰는 시험 지원이다.
- **`tos.engine.standins`** — 운영에서는 `tos/engine/__init__.py` 의 재노출만 가져온다. 커널 · 런타임 시험 파일이 쓴다.

패키지 `__init__` 재노출 [측정]: 47개 패키지가 1,303개 이름을 재노출한다. 패키지를 거쳐 가져오는 쪽이 운영인 것이 400,
시험 · 백테스트뿐인 것이 512, 아무도 없는 것이 391 이다. 런타임의 17개 패키지(`authority` · `calendar` · `compose` ·
`currentness` · `custody` · `engine` · `evidence` · `marketfeed` · `operator` · `posttrade` · `rcl` · `recon` · `risk` ·
`strategy` · `transport.kis_mock` · `transport.kis_quote` · `venue_ledger`)는 어떤 이름도 패키지를 거쳐 가져가지 않는다.
**재노출을 줄여도 적재 모듈 수와 import 시간은 줄지 않는다** — 409개 모듈은 모두 직접 import(387)와 부모 `__init__`(22)로
닿는다.

확인한 사각 [측정]: 운영 코드의 동적 import 없음(`importlib.metadata.distributions()` 한 곳뿐) · 모듈에 대한 `getattr` ·
`globals()` · `sys.modules[...]` 없음 · `import *` 없음 · 이름을 문자열로 찾는 등록부 없음 · wheel 진입점 없음 · 운영 소비자
없는 후보의 이름이 `tos/` 밖이나 YAML 에 나오는 곳 없음(예시 YAML 의 주석 둘은 운영 정의 `vector_complete` ·
`generation_fenced` 의 이름이다).

## 3. 행동 고정 — 무엇이 이미 고정돼 있고 무엇이 비어 있는가

| 행동 | 고정하는 시험 | 빈 곳 |
| --- | --- | --- |
| 진입 → 체결 → 청산 | `compose/test_close_proposal_e2e.py::test_an_entry_then_its_close_then_a_re_entry_in_one_process` · `compose/test_run_e2e.py` · golden replay | golden 은 봉별 **결정**만 고정한다(주문 · 증거 행은 아님) |
| 부분 체결 | `posttrade/test_partial_fill.py`(12) · `compose/test_kis_mock_fill_finality_e2e.py` · `test_egressgw_gateway.py::test_a_partial_fill_is_retained_as_a_partial_fill` | 없음 |
| 미확정 전송 → «받지 않았다» | `posttrade/test_uncertain_send.py` · `compose/test_mock_fault_scenarios.py`(e · g) · 커널의 `engine/test_engine_discard_unsent.py` | **C1** |
| 미확정 전송 → 뒤늦게 확인 | `test_mock_fault_scenarios.py`(d) · `test_uncertain_send.py` · `engine/test_unmatched_late_fill_position.py`(5) | 없음 |
| 재시작 · 지속 잎의 재도출 | `engine/test_replay.py`(12) · `compose/test_kis_mock_fill_finality_recovery.py` · `tools/tos_recovery_drill.py` | 실제 잎 사본의 재도출은 저장소에 없다(계획 §6 의 PR 별 절차) |
| 잔고 평탄 해제 | `posttrade/test_broker_flat_release.py`(20) · `compose/test_broker_flat_release_e2e.py`(4) | **C2** |
| 게이트웨이 정상 전송 | `test_egressgw_gateway.py::test_the_baseline_send_records_the_commitment_step_sequence_exactly` 와 변이 시험 둘 | 없음 |
| 게이트웨이 정지 경로(12곳) | `test_egressgw_gateway.py::test_each_failure_path_stamps_the_step_where_it_actually_failed` 등 | **C3 · C4** |

시험 경로는 커널이 `tos/tests/`, 런타임이 `tos/runtime/tests/` 아래다.

- **C1** — «받지 않았다»(`UNCERTAIN_SEND_NEVER_ACCEPTED`) 해제에는 세 행의 연결 단언이 없다: `RESERVATION_DISCARDED_UNSENT`
  행과 `CAPACITY_RELEASE_INTENT` 행의 `attempt_id` 가 같고(폐기 행에는 예약 id 칸이 없다 — `proposal_id` · `reason` ·
  `attempt_id` 뿐이다), 의도 행의 `reservation_id` 가 RCL 해제 전이의 예약과 같으며, 그 전이의
  `command_id == unsent_release_command_id(reservation_id)` 라는 것. 같은 단언이 다른 두 사유에는 있다 —
  `UNSENT_FLOW_NON_EXECUTION`(`posttrade/test_unsent_release.py`)과 `SEND_REFUSED_BEFORE_TRANSPORT`
  (`posttrade/test_unsent_release_refused.py`) [소스 · 측정: «받지 않았다» 의 두 시험 파일에 해당 이름 0건].
- **C2** — 잔고 평탄 해제는 증거 행의 예약 id 와 `command_id` 연결을 이미 단언한다. 없는 것은 RCL 전이의 원인이
  `FINAL_QUANTITY_PROOF` 라는 한 줄이다 [측정: 두 시험 파일에 0건].
- C1 · C2 의 «원인» 은 약한 공백이다. 커널 시험 `rcl/test_rcl_transition.py::test_released_unreachable_without_final_quantity_proof`
  가 `RELEASED` 는 `FINAL_QUANTITY_PROOF` 로만 닿는다는 것을 모든 원인에 대해 단언하고, 두 경로의 시험은 상태 `RELEASED` 를
  본다. 무게가 있는 것은 C1 의 `command_id` 와 연결 단언이다.
- **C3** — 정지 경로 시험은 마지막 기록의 사유와 단계만 본다. `SEND_REFUSED` 앞의 기록 순서는 단언하지 않는다. 오늘 관측한
  순서: 전송기 없음 → `SEND_SEALED · SEND_STARTED · POTENTIALLY_LIVE_OBSERVED · SEND_REFUSED`, 전송기 예외 → 그 사이에
  `NETWORK_CALL_ENTERED` 가 더 있다 [측정].
- **C4** — 정지 사유 `VERIFY_LIST_INCOMPLETE` · `BROKER_APPLICABILITY_UNRESOLVED` 는 어느 시험에도 이름이 없다.
  `OUTBOUND_COORDINATE_DERIVATION_RAISED` 는 열거형에만 있고 소스가 내지 않는다 [측정: 시험 0건 · 소스 각 2줄].

C1 ~ C4 는 M3(전송 경로) · M4(두 해제 경로)를 나누기 전에 채워야 하는 단언이다. 시험만 더하는 PR 로 채운다
(`test/tos-m0-release-and-halt-pins` — 소스는 건드리지 않으므로 digest 가 바뀌지 않는다). C4 의 셋째는 소스의 일이라
M3 에서 다룬다.

## 4. 기준선

| 항목 | 값 | 명령 |
| --- | --- | --- |
| 커널 | 188 모듈 · 30,792 줄 | `git ls-files 'tos/src/tos/*.py'` |
| 런타임 | 236 모듈 · 53,686 줄 | `git ls-files 'tos/runtime/src/tos_runtime/*.py'` |
| 합계 / 백테스트 / 그 밖 | 424 · 84,478 / 15 · 2,574 / 409 · 81,904 | 같은 목록 |
| `compose.cli` 적재 모듈 | 409 (커널 176 · 런타임 233), 백테스트 0 | 새 프로세스에서 import 뒤 `sys.modules` |
| `cp3.inspect_session` 적재 모듈 | 407 | `python -P -c "import cp3.inspect_session"` |
| import 시간 | 1,358.0 · 1,357.0 · 1,222.7 ms — 중앙값 1,357.0 ms | `python -X importtime -c 'from tos_runtime.compose.cli import main'` 의 누적 값, 3회 |
| 크기 예산 | 위반 0 · 등록 예외 11(M2 3 · M3 7 · M5 1, 등록값 = 현재값, 만료 2027-03-31) | `python tools/tos_size_budget.py --check` |
| digest 고정 | `release.yaml` 여섯이 측정한 트리와 일치 | `python tools/tos_redigest.py --check` |

- 크기 · 모듈 수 · 예외 11건은 계획 §2 · §8 과 같다.
- **import 시간은 계획과 다르다.** 계획은 874.4 ms(`6e047f6a`)와 1,929.9 ms(`09eb12b7`)를 적었고 측정 방식(`-X importtime`
  누적인지 벽시계인지)은 적지 않았다. 세 리비전의 커널 · 런타임 소스는 같다(`git diff --quiet` [측정]). 소스가 같은데 값이
  갈리므로 이 수치는 호스트 부하에 따라 움직인다고 본다 [추론].
  계획대로 감소량은 승격 조건이 아니다.

## 5. M1 의 후보와 순서

**모든 항목이 `expected_code_digest` 를 바꾼다.** digest 는 두 패키지 루트 아래의 모든 `*.py`(백테스트 포함)를 해시한다
(`tos_runtime/operations/dependency_admission.py::observe_source_tree_digest`). 그래서 M1 의 어느 PR 이든 `config/tos_runtime/`
의 `release.yaml` 여섯(상주 paper 와 tenant 트리 다섯)을 다시 고정해야 한다. tenant 트리가 바뀌므로 **구간의 고정 리비전이
정해진 뒤에 `main` 에 머지하고 다음 경계에서 승격한다**(계획 §8 의 M1 행과 같다).

| 순서 | 후보 | 함께 움직이는 것 | 효과 | 확인하지 못한 것 |
| --- | --- | --- | --- | --- |
| 1 | `NullGatewayEvidenceSink` 삭제 | `gateway.py` 의 클래스와 `__all__`, `egressgw/__init__.py` 의 import 와 `__all__` | 클래스 5줄과 그 세 줄 | 없음 |
| 2 | `tos.engine.standins` → `tos.backtest` | `engine/__init__.py` 재노출, 시험 import 8곳, `test_engine_package.py`, 변이 시험의 monkeypatch 대상, 닫힘 표 | 적재 409 → 408(예상) | `tos/tests` 로는 못 옮긴다 — 런타임 시험이 쓰고, 두 시험 트리가 같은 패키지 이름 `tests` 다(`ImportPathMismatchError` 관측) |
| 3 | `tos.evidence.predicates` 모듈 전체(22 정의 · 262줄) | `evidence/__init__.py` 재노출, 명세 시험 다섯, 지나가는 이름 넷(`Ordering` 등)의 import 경로 | −1 모듈 · −262줄 | 설계 문서가 이 predicate 표면을 요구하는지 |
| 4 | `afg/state.py` 의 13 정의 | `afg/__init__.py` 재노출, 시험 여섯 | −186줄 | 같음 |
| 5 | `capsule/predicates.py` 의 16 정의 | 재노출, 시험 여덟의 해당 부분 | −163줄 | `aggregate_snapshot_validity` 의 운영 지위는 지연 import 에 기댄다 |
| 6 | `cur/predicates.py` 의 12 정의 | 재노출, 설계가 요구한 seam 시험 포함 | −99줄 | 같음 |
| 7 | `rcl/predicates.py` 의 15 정의와 내부 함수 둘 | 재노출, 시험 17 | −371줄 | 기준 리듀서를 지울지(§6 의 1) |
| 8 | 런타임 17개 패키지의 `__init__` 재노출 축소 | import 줄과 `__all__` | 표면만 — 모듈 수 · 시간 이득 없음 | `import *` 와 `vars()` 순회(`test_canonical_json_closure.py`) |

1 · 2 는 소비자가 0 이거나 시험 지원뿐이라 바로 할 수 있다. 3 ~ 7 은 계획 M1 의 4번대로 함수 단위로 «유지 · 시험 지원으로
이동 · 삭제» 를 정한다 — 정의마다 설계 문서의 요구 여부를 먼저 확인한다.

## 6. 정할 것

1. **`rcl` 기준 리듀서.** 지우면 운영 접기와 견줄 수 있는 유일한 기준 구현이 사라진다. 권고: M1 에서는 지우지 않는다.
   남길 값이 있으려면 운영 접기와의 비교 시험이 필요하고, 그것은 M4 앞의 별도 판단이다.
2. **3 ~ 7 의 predicate.** 설계 문서가 predicate 전용 표면과 seam 시험을 요구하는지 확인한 뒤에 삭제와 이동을 가른다.
   확인 전에는 1 · 2 · 8 만 한다.

## 7. 재현

- 크기 · 분포 · 도달: `git ls-files` 와 `ast` 로 센다. 후보 분류는 import 해석에 «모듈 별칭의 속성 접근 · 재노출의 원래
  자리 추적 · 같은 파일 안의 호출 닫힘 · 추적 파일의 문자열 검색» 을 더한 스크립트로 냈다. 스크립트는 이 문서의 PR 에
  붙인다(저장소에는 넣지 않는다 — M0 는 코드를 바꾸지 않는다).
- 이 문서를 쓰면서 다시 대조한 것: digest 가 해시하는 범위, `NullGatewayEvidenceSink` 의 참조(소스 4줄 · 계획 문서 2줄),
  C1 · C2 의 시험 파일에 해당 이름 0건, C4 의 세 사유(시험 0건), 파일별 분류 수.
- 독립 리뷰(2026-12-08)가 다시 잰 것: 후보 102행 전부를 운영 파일 416개에서 이름으로 찾아 운영 소비자 없는 82행에
  실제 도달이 없음을 확인했다(겹친 13건은 다른 정의의 같은 이름). 재노출 1,303개의 세 갈래 수(400 · 512 · 391)는
  리뷰가 다시 세지 않았다.
- 돌리지 않은 것: compose e2e, golden replay, 복구 훈련. 이 문서의 어느 수치도 그것에 기대지 않는다.
