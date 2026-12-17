# TOS 운영 필요성과 모듈화 개선 계획

상태: **로드맵 편입(운영자 결정 2026-12-06) — 운영 필요성과 모듈화.** 12-05 실측상 backtest 2,574줄을 제외한 409모듈이 `compose.cli` import 시 모두 적재된다. 시험·명세 표면과 재노출을 먼저 정리하고 composition·전송·체결을 결정/증거/복구 동등성 아래 단계적으로 분해한다. M0·M1은 12-10 승격 뒤에, 동결 대상인 M2~M4는 문서 §8의 조건 뒤에 착수한다(M3·M4는 등급 A). 크기 예산 예외 11건의 만료일은 2027-03-31.

- 작성: 2026-12-05 · 측정 기준 `6e047f6a` · 최신 상위 검토 `c1948d33` · 상태: **로드맵 편입 — 운영자 결정 2026-12-06, 단계별 착수 조건은 §8**
- 등급 B: 운영 판단의 근거가 되는 조사·계획 문서. 이번 변경은 이 문서와 색인만 커밋한다.
- 상위: [실운영 유효 코드 중심 재편](2026-12-03-operational-valid-code-realignment-plan.md),
  [코드 절반 이하](2026-11-13-tos-code-halving-plan.md),
  [아키텍처 조사](2026-12-03-tos-rfc-alignment-and-modularization.md),
  [RFC 실행 계획](2026-12-03-tos-rfc-alignment-execution-plan.md),
  [예약 해제 개정](2026-12-04-tos-reservation-release-amendment.md)

## 1. 결정할 문제와 원칙

질문은 “커널 3.1만 줄과 런타임 5.4만 줄이 모두 필요한가”다. 답은 **아니오**다.
다만 정적 참조가 없는 파일을 한꺼번에 지우는 방식도 아니다. 현재 남은 비용은 고립 파일보다
**운영 중 적재되는 과도한 공개 표면, 시험·명세 전용 구현, 중앙 결선과 상태기계의 결합**에 있다.

1. 줄 수 감소 목표는 정하지 않는다. 같은 입력에서 결정·주문·증거·복구가 같아야 한다.
2. 고립 파일, 운영 미사용 공개 함수, 테스트 전용 구현, 지원되는 공개 API를 구분한다.
3. 마이크로서비스 분리나 전면 재작성은 하지 않는다. 기존 커널·런타임·import 방화벽을 유지한다.
4. 실전 주문 0, 실전 키 GET 전용, 실전 선물 주문·증거금 영구 차단을 유지한다.
5. 운영 pin, tenant 트리, 잎, 세션 래퍼·cron은 바꾸지 않는다. 구현은 해당 시점의 Gate 1·R2 소유 규칙을 따른다.
6. Kernel 재작성, 주문 전송 경로 변경, 대규모 리팩터링은 현재 동결 대상이다. M2·M3·M4와 M5의 4는 §8의 조건이 충족된 뒤에만 착수한다. M3·M4는 등급 A다.

## 2. 2026-12-05 실측 기준선

물리 줄에는 공백·주석·docstring이 포함된다. 테스트 디렉터리는 이 84,478줄에 포함하지 않았다.

| 구분 | 모듈 | 줄 | 해석 |
| --- | ---: | ---: | --- |
| Kernel `tos/src/tos` | 188 | 30,792 | 순수 결정·권한·위험·증거와 시험 하네스 |
| Runtime `tos/runtime/src/tos_runtime` | 236 | 53,686 | 결선·I/O·전송·체결·복구·운영 |
| 합계 | 424 | 84,478 | 전수 조사 분모 |
| `tos.backtest` + `tos_runtime.backtest` | 15 | 2,574(3.0%) | **wheel 제외 시험 하네스**, 삭제 대상이 아니라 유지 |
| wheel 제외 후 나머지 | 409 | 81,904 | 아래 실제 import 대상 |

AST로 `tos_runtime.compose`·`compose.cli`의 import 문이 직접 가리키는 모듈만 따라가면 387모듈·81,296줄이다.
하위 모듈을 import할 때 함께 실행되는 부모 패키지 `__init__` 21개와 그런 `__init__`만 가져오는 모듈 1개를 더하면
backtest를 뺀 409모듈·81,904줄 전부이고, 아래의 실제 적재 수와 같다. `TYPE_CHECKING`만 제외한 정적 도달 집합이며
CP3가 추가로 요구하는 모듈은 0개다. 테스트까지 포함하면 정적 소비자가 없는 파일도 0개다.
**이것은 모든 파일이 참조된다는 뜻이지 모든 함수가 필요하다는 뜻은 아니다.**

새 Python 3.12.12 프로세스에서 `from tos_runtime.compose.cli import main`을 다섯 번 실행했다.
매번 backtest를 제외한 **409개 TOS 모듈이 모두 `sys.modules`에 적재**됐고 import 시간은
847.1·860.5·874.4·892.6·905.9ms(중앙값 874.4ms)였다. 실제 부팅 시간이나 개선 가능 시간은 아직 아니다.

검토 리비전 `09eb12b7`에서 소스 규모와 정적 도달 수가 일치했다. 같은 CLI import를 새 프로세스에서 5회 재측정한 결과도 매회 409모듈이었다. 시간 중앙값은 1,929.9ms여서 import 시간은 환경과 함께 참고값으로 기록한다.

## 3. 필요성과 모듈화 판단

### 3.1 파일 수준 모듈화는 이미 되어 있다

- 파일 줄 수 중앙값 134, 평균 199줄이다. 91.0%(386/424)가 500줄 이하이고 1,000줄 초과는 한 파일이다.
- 함수 본문이 8개 statement·30 AST 노드 이상인 함수를 비교한 완전 동일 본문 그룹은 0개다.
  부분 중복, 유사 정책, 테스트 중복은 이 검사에 잡히지 않는다.
- 따라서 “모듈이 없다”거나 “대량 복사가 주 원인”이라는 진단은 맞지 않다.

### 3.2 필요하지 않은 표면이 운영 import에 섞여 있다

`__init__`의 넓은 재노출 때문에 패키지 일부만 필요한 경우에도 하위 모듈 전체가 로드된다.
커널의 `engine.standins`은 101줄의 시험용 stand-in인데 `tos.engine`이 재노출하고 테스트만 사용한다.
`egressgw.NullGatewayEvidenceSink`는 정의와 재노출 외 저장소 소비자가 없는 1차 삭제 후보다.

분모는 해당 파일에서 직접 정의한 최상위 공개 함수·클래스 수다. 분자는 시험 하네스를 제외한 다른 운영 모듈에서 직접 또는 패키지 재노출을 거쳐 import한 흔적이 없는 정의 수다. 패키지가 이름만 재노출하는 경우는 운영 사용에 포함하지 않았다.

| 파일 | 다른 production module이 import하지 않는 public 정의 | 판단 |
| --- | ---: | --- |
| `tos/evidence/predicates.py` | 22개 중 22개 | 현재 운영 대신 명세·테스트를 위한 표면 후보 |
| `tos/capsule/predicates.py` | 23개 중 19개 | 동일 |
| `tos/cur/predicates.py` | 22개 중 15개 | 7개는 다른 운영 모듈이 import |
| `tos/rcl/predicates.py` | 17개 중 15개 | 동일 |
| `tos/afg/state.py` | 14개 중 13개 | 실제 사용 `generation_fenced` 등과 분리 검토 |

`evidence/predicates.py`가 다른 모듈에서 가져와 노출하는 `Ordering`, `OrderingEvent`, `compare_order`, `RecordPairKind`는 M0에서 재노출 경로로 따로 추적한다.

이 개수는 **삭제 가능 함수 수가 아니다.** 삭제 전에 같은 모듈 안에서의 사용, attribute 접근, subprocess,
외부 배포 소비자, 독립 안전 오라클을 확인한다. 테스트가 있다는 것만으로 production 유지가 정당화되지도 않는다.

표의 다섯 파일은 합쳐 1,665줄이고 `engine.standins` 101줄을 더해도 분모 84,478줄의 약 2%다. 이 계획에서 줄어드는
양의 상한이 그 정도이고, M2~M4는 축소가 아니라 분해다.

### 3.3 실제 유지보수 난점은 중앙 결선과 상태기계다

| 대상 | 실측 | 문제 |
| --- | --- | --- |
| `compose/` 전체 | 44모듈·10,193줄 | 부팅 단계와 결과 객체가 서로 많은 남은 서비스에 의존한다 |
| `compose/_wiring.py` | 950줄·서로 다른 모듈 54개에 대한 import | infra·RCL·construction·stage·boot가 한 파일에 결합 |
| `compose/root.py::compose_paper_runtime` | 354줄 | 생성 순서와 late binding을 한 함수에서 관리 |
| `compose/_types.py::ComposedRuntime` | 41개 annotated field | 운영 전체 서비스를 하나의 가변 service locator에 수집 |
| `egressgw/gateway.py` | 1,037줄·`__call__` 227줄 | 검증·단일 사용·봉인·네트워크·결과 처리가 결합 |
| `posttrade/` 전체 | 22모듈·7,972줄 | 체결 관측·증거 해석·해제 판정이 서로 침투 |
| `fill_observer.py` / `close_history.py` / `release_consumer.py` | 995 / 983 / 844줄 | I/O와 순수 판정을 독립 변경하기 어려움 |

`compose/context.py`가 `step14_stage._log`·`_writer_epoch`·`_scheme`에 접근하는 것처럼 private
협약 우회도 있다. 파일을 더 쪼개기 전에 공개 Port와 데이터 경계를 정해야 한다.

## 4. 목표 구조

```text
marketfeed → DSL/Engine Proposal → Order Construction → Risk/Authority → Egress Gateway
       ↘ durable inbox/evidence ↙             ↓
                    Post-trade projection → Reconciliation / Release

compose: 생성 순서만 소유, 판정은 소유하지 않음
test support: production wheel과 분리, 필요한 독립 오라클은 유지
```

- Kernel은 외부 I/O 없이 순수 판정을 유지하고 Runtime이 Port 구현을 공급한다.
- `compose`의 공개 진입점과 `ComposedRuntime` 소비자는 유지하되 부팅 단계를 typed context로 나눈다.
- 전송·체결은 I/O, 순수 상태 전이, 증거 기록을 분리한다. 기존 기록 순서와 거부 의미는 계약으로 고정한다.
- `__init__`은 지원 공개 API만 재노출한다. 동적 import는 허용 규칙상 대안으로 쓰지 않는다.

## 5. 단계별 실행 계획

### M0 — 소비자와 동등성 기준 고정

1. CLI·CP3 subprocess·broker probe·wheel·외부 소비자·`python -c` 호출을 대조한다.
2. 후보 함수별 `운영 사용 / 독립 시험 오라클 / 지원 API / 미사용`을 기록한다.
3. 정상 진입·청산, 부분 체결, 미확정 전송, 재시작의 기존 정답을 고정한다. M3의 전송 단계별 증거와 M4의 두 해제 경로별 증거 행·사유·예약 ID 연결도 이때 기록한다.
4. import 모듈 수·시간과 크기 예산 11건을 기록하되 감소량을 승격 조건으로 삼지 않는다.

완료: 각 후보의 삭제 근거와 잃을 수 있는 행동 증거가 PR에서 재현된다.

### M1 — 저위험 표면 정리

1. `NullGatewayEvidenceSink`처럼 소비자 0인 잎부터 개별 PR로 제거한다.
2. `engine.standins`은 `tos.backtest` 같은 wheel 제외 test-support 영역이나 기존 테스트 트리로 옮긴다.
   새 최상위 package는 만들지 않고 테스트 import와 wheel을 확인한다.
3. M0가 시험·명세 전용 적재를 확인한 패키지에 한해 `__init__` 재노출을 지원 표면으로 줄이고 남은 import를
   구현 모듈로 좁힌다. 전 패키지를 한꺼번에 바꾸지 않는다.
4. 명세·테스트 전용 predicate는 M0 분류에 따라 유지·test support 이동·삭제를 함수 단위로 결정한다.

완료: 지원 진입점의 import·CLI·golden·복구가 같고 새 skip/xfail·검증 공백이 없다.

### M2 — Composition 분해 (Runtime, §8의 조건 뒤)

1. `_wiring.py`를 infra, RCL/authority, construction, realized stages, context로 나눈다.
2. `compose_paper_runtime`은 단계 호출 순서만 남기고 late-bound 셀 대신 명시적 단계 결과를 전달한다. 주입한 위험 provider를 우선 호출하고, 기본 provider가 아직 서비스에 연결되지 않았을 때는 기존처럼 `None`을 반환한다. [위험 provider 결선](../../tos/runtime/src/tos_runtime/compose/_riskstate_provider_wiring.py)
3. `ComposedRuntime`은 공개 소비자를 유지하면서 infra·execution·risk·operations context로 나눈다.
4. 파일 분할과 권한 조회 변경을 별도 PR로 나눈다. 조회 Port는 시도별 nonce를 확인한 뒤 해당 시점에 `read_linearizable(writer_epoch=...)`로 읽은 epoch와 마지막 revision에 권한을 묶는다. nonce 또는 유효한 epoch가 없으면 기존처럼 `None`을 반환한다. 권한 생성·최신성 의미가 달라지는 변경은 등급 A로 별도 검토한다. [권한 재구성](../../tos/runtime/src/tos_runtime/compose/context.py)
5. `wire_engine_and_driver`·`_finalize`도 같은 단계 경계로 옮겨 세 개의 composition 예외를 함께 해소한다.

완료: 공개 `compose_paper_runtime` 계약과 부팅 replay가 같고 root가 기존 100줄 함수 예산으로 돌아온다.

### M3 — 실행·전송 경로 분해 (Kernel, 등급 A, §8의 조건 뒤)

1. verify list를 `verification`, attempt/nonce를 `attempts`, seal/claim을 `sealing`으로 분리한다.
2. `BrokerEgressGateway`는 façade로 유지하고 네트워크 진입·결과·불확정 전이를 작은 상태기계로 둔다.
3. 검증 통과 후 정상 전송의 증거 순서는 `SEND_SEALED → SEND_STARTED → POTENTIALLY_LIVE_OBSERVED → NETWORK_CALL_ENTERED → EGRESS_RESULT_RECORDED`로 고정한다.
   transport가 없으면 `POTENTIALLY_LIVE_OBSERVED` 뒤에, 호출이 예외를 내면 `NETWORK_CALL_ENTERED` 뒤에 `SEND_REFUSED`를 기록한다. 각각의 거부 사유와 시도 소비 상태를 보존하고 같은 시도를 재전송하지 않는다. [전송 순서·재전송 회귀 테스트](../../tos/tests/egressgw/test_egressgw_gateway.py)
4. `RecordingGatewayEvidenceSink` 등 테스트 전용 구현은 test support로 이동한다.
5. `derive_order_size`·`construct_candidate_command`·`send_boundary_context`·
   `run_decision_pipeline`·`run_commitment_flow`도 Construction·Coordinator 경계로 분해한다.

완료: 모든 verify 거부, 단일 사용, 전송 예외, 결과 지연·불일치의 증거가 기존과 같고,
Kernel 변경에 등급 A 독립 리뷰가 적용된다. RFC 개정이나 해제 문 확대는 범위가 아니다.

### M4 — 체결·해제 분해 (Runtime, 등급 A, §8의 조건 뒤)

1. `fill_observer`를 fetch, tracked projection, 분류, evidence emit으로 나눈다.
2. `close_history`를 receipt reader, 증명 계산, candidate 선택으로 나눈다.
3. `release_consumer`를 full/non-execution/partial 처리와 release gate로 나눈다.
4. DB 읽기 결과를 immutable snapshot으로 만들어 순수 판정 테스트가 I/O 없이 돌게 한다.
5. [DR-0005·DR-0006](2026-12-04-tos-reservation-release-amendment.md)의 원장 원인과 증거 행 구분을 유지한다.
   두 경로 모두 원장 전이 원인은 `FINAL_QUANTITY_PROOF`다. 미접수 해제는 `RESERVATION_DISCARDED_UNSENT` 행의 `reason=UNCERTAIN_SEND_NEVER_ACCEPTED`와 해제 의도 행의 예약 ID를 대조한다. 잔고 평탄 해제는 `kind=BROKER_FLAT_RELEASE` 행의 예약 ID와 명령 ID를 원장 전이에 연결한다. [미접수 기록](../../tos/runtime/src/tos_runtime/posttrade/unsent_release.py) · [잔고 평탄 기록](../../tos/runtime/src/tos_runtime/posttrade/broker_flat_release.py)
   평탄 판정은 잔고 조회 후 해제 시점의 원장 끝을 다시 대조한다. 오래된 조회와 호환되지 않는 원장 변경은 해제를 거부하고, 승인 기록만 추가된 호환 가능한 변경은 기존처럼 허용한다. [평탄 해제 회귀 테스트](../../tos/runtime/tests/posttrade/test_broker_flat_release.py)
   해제 원인 변경이나 측정 전 `uncertain_send_settle_ms` 조정을 이 분해에 섞지 않는다.

완료: full/partial/cancel/timeout/late fill, foreign order, 재시작·해제·청산 수량이 모두 같고,
두 해제 경로가 승인된 조리법·증거 행으로 구분된다.

### M5 — 문서와 개발 경험 정리

1. 문장 중간에 끊긴 public docstring을 책임·입출력·실패 의미 중심의 짧은 문장으로 고친다.
2. 이력성 장문은 git 이력에 두고 `# SAFETY:`에는 잘못될 결과만 남긴다.
3. `.worktrees` 아래를 외부 코드로 오인하는 로컬 firewall 스캔과 clean CI의 차이를 해소한다.
4. Kernel 함수 `publish_context_value_view`는 M3와 같은 조건(§8)·등급 A를 적용해 시세 값 발행 경계로 나눠 마지막 크기 예외를 해소한다.

완료: 새 작업자가 시그널·주문·청산 경로를 public 문서만으로 추적하고 로컬·CI 게이트가 일치한다.

## 6. PR·검증·중단 조건

계획 검토 리비전 `09eb12b7`에서 게이트웨이 테스트 파일 전체와 위험 provider·평탄 해제 관련 런타임 선별 테스트 6개가 통과했다. 크기 예산은 위반 0건·등록 예외 11건이었다. 전체 golden·복구 훈련과 외부 wheel 소비자 호환성은 구현 PR에서 확인할 항목으로 남는다.

각 M1~M4는 독립 PR로 나누고 운영 pin 적용과 분리한다. 필요한 code digest는 같은 PR의 별도 커밋으로 재도출한다.
무거운 전체 검사는 조정자가 한 번에 하나만 실행한다.

```bash
ruff check .
python tools/tos_firewall_check.py && lint-imports
python tools/tos_redigest.py --check
python tools/tos_size_budget.py --check
PYTHONPATH=tos/src python -m pytest tos/tests -q
PYTHONPATH=tos/runtime/src:tos/src python -m pytest tos/runtime/tests -q
PYTHONPATH=tos/runtime/src:tos/src python -m pytest tos/runtime/cp3/tests -q
python -m tools.tos_cp3.replay --golden check
```

- 전송·복구 변경은 `tos-recovery-drill`, MOCK/SYNTHETIC e2e와 실제 잎 **복사본** replay를 추가한다.
- composition 변경은 `compose_paper_runtime` 외부 계약, digest, 백업·복원을 확인한다.
- 표면 축소는 wheel 멤버와 `compose.cli` import·지원 CLI를 확인한다.
- 실패 테스트 삭제, 기대값 완화, skip/xfail 추가로 green을 만들지 않는다.
- 결정·전송·증거·복구 차이가 설명되지 않으면 해당 PR을 중단하고 `git revert`로 되돌린다.
- 크기 예산은 새 등록 없이 기존 11건을 단계별로 해소한다. 11건의 만료일은 모두 2027-03-31이다(§8).
  총줄 수·import 시간은 보고 지표일 뿐이다.

## 7. 이번 문서에서 하지 않는 것

- production 코드·tenant·pin·cron 변경과 실제 주문은 하지 않는다.
- 정적 분석만으로 함수를 일괄 삭제하거나 테스트 수를 목표로 줄이지 않는다.
- backtest·golden·복구 오라클을 제거하지 않는다.
- 계좌 위험·보호 청산·전략 성과 기능을 이 정리 작업에 섞지 않는다.
- 계획 커밋을 운영 배포 승인으로 간주하지 않는다. 착수 승인의 범위는 §8이 전부다.

## 8. 착수 조건과 순서 — 운영자 결정 2026-12-06

현행 [위험 우선 계획](2026-11-30-tos-risk-first-realignment-plan.md) §2는 «커널 재작성, 저장소 분리, 성능을 위한 대규모
리팩터링»을 동결했고 그것을 푸는 게이트를 두지 않았다. M2는 성능이 아니라 구조를 위한 런타임 분해지만 같은 동결
대상으로 본다. [한 바퀴 계획](2026-11-29-tos-full-loop-trial-plan.md) §5가 적었던 «크기 예산 분해 — 구간 2~3 사이»는
2026-12-01 갱신으로 대체됐다. 그래서 단계별 착수 조건을 여기서 정한다.

`tos/src`·`tos/runtime/src`는 2026-12-06 기준으로 `r2/integration`(`78071a34`)과 `main`(`c1948d33`)이 같다.
승격 전에 두 트리가 바뀌면 M0에서 §2를 다시 잰다.

| 단계 | 착수 조건 | 비고 |
| --- | --- | --- |
| M0 | 2026-12-10 승격 뒤 | 코드 변경 없음 |
| M1 | M0의 분류 뒤. 구간 2 중 `main`에 머지하고 다음 구간 경계에서 승격한다 | 등급 B |
| M2 | 동결 대상. 계좌 위험 2단계(세션 적용) 설계가 승인된 뒤 | 그 설계가 위험 결선의 어느 자리를 쓰는지 정해진 뒤에 나눈다 |
| M4 | 동결 대상. R2 완료(Gate 2 + UX Gate)와, [예약 해제 개정](2026-12-04-tos-reservation-release-amendment.md) §6의 런타임 변경(3번 — `posttrade/unsent_release.py` 증거 행에 조리법 식별자·읽기 시각·페이지 수)이 착지한 뒤 | 등급 A. 같은 `posttrade` 파일이다. 주식 P-5 측정은 2026-12-11 에 취소돼(그 문서 §8-5) 조건에서 빠졌고, 그 표의 2번도 없어졌다 |
| M3 · M5의 4 | 동결 대상. R2 완료(Gate 2 + UX Gate)와, 같은 파일에 대기 중인 기능 변경이 착지한 뒤 | 등급 A. 구간 경계 하나에 구조 변경 하나만 올린다 |

- 같은 파일에 대기 중인 기능 변경이 먼저고 분해가 나중이다. 위험 우선 순서(측정 → 청산 안전 → 계좌 위험)를 따른다.
- 크기 예산 예외 11건(M2 3건 · M3 7건 · M5 1건)은 모두 2027-03-31에 만료되고, 그 뒤에는 `tos-firewall` 워크플로의
  크기 예산 검사가 실패한다. 한 건만 남아도 실패하므로, 2027-02 말에 남은 예외와 남은 구간 경계 수를 대조해
  3월 31일 전에 다 해소할 수 없으면 만료일 연장 여부를 운영자가 정한다.
- 미결: 분해 전 코드로 돈 운영 구간을 네 구간 운영 안정성 증거(위험 우선 계획 R5)에 계속 셀지는 운영자가 아직
  정하지 않았다. M3·M4의 승격이 그 구간에 닿으므로 착수 전에 묻는다.
