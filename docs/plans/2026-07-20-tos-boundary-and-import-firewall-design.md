# 설계 문서 #1 — `tos/` 경계 & import-firewall 계약 (2026-07-20, v2)

상태: **설계 문서 #1 — tos/ 경계 & import-firewall 계약 (v2, 비준 대상)** — IMPLEMENTATION-PLAN-002 §2 그린필드 경계의 프로젝트 측 확정 입력물. §1 관계 모델(격리 동거→콘텐츠 이주→역전; 운영↔tos 양방향 import 금지, dual-use는 커먼즈 승격), §2 경계 3분류, §3 import 정의(직접=default-deny/내부 금지=전이 포함) + 허용목록 v2 + 3층 강제(커스텀 AST 게이트·import-linter 전이 검출·required CI check) + §3.4 `shared/determinism` 추출 선행 작업, §4 SAFE-045 계층 방어(자격증명·라우트 부재 1차, 잔여 리스크 정직 기록), §5 독립 배포 단위+VER §2.3/§3/§9 정렬 run manifest 7항목, §6 개정 로그+repo 분리 트리거, §7 비준 체크리스트 8항목. v1은 독립 비평 리뷰 REJECT(CRITICAL 2 실증: backtest 허용 모듈의 `shared.execution`·MLflow 전이 import) → v2 전 findings 반영. **2026-07-20 운영자 비준(v2) — 효력 발생.** Phase 1(EV-L1 비전송) 코드/테스트 착수 승인. §6.3 선행 작업 2건 완료(2026-07-20): `shared/determinism` 신설(+`ContractSpec`→`shared/instruments`), 3층 게이트(`tools/tos_firewall_check.py`·`.importlinter`·CI `tos-firewall`)+최소 `tos/` 스켈레톤. **다음(설계 #2)도 2026-07-20 비준 완료.**

> **비준 기록**: **2026-07-20 운영자 비준 (v2)**. 효력 발생 — IMPLEMENTATION-PLAN-002
> §2 경계의 프로젝트 측 확정 + Phase 1(EV-L1, 비전송) 코드/테스트 작성 착수 승인.
> bounds 승인·독립 리뷰어 지정은 별도 게이트로 유지(§0).
>
> **문서 지위**: kis_unified_sts 프로젝트 측 설계 계약. **비준 대상** —
> 운영자(단일 운영자, DR-0001 거버넌스)의 본 문서 승인이
> `IMPLEMENTATION-PLAN-002`
> §0/§1이 요구하는 "greenfield TOS boundary + mechanism substrate 배치" 비준의
> 구체적 입력물이 된다. 본 문서는 tos-spec에 대해 **non-normative**이며 스펙 텍스트를
> 변경하지 않는다(broker-agnostic 원칙: KIS 언급은 프로젝트 측 문서인 여기에만 존재).
>
> **선행 문서**: `2026-07-20 tos-spec 재사용성 분석`
> — 본 계약은 그 분석의 판정(전략 B + 비협상 조건 C1/C2/C3)을 운영 가능한 규칙으로
> 고정한다.
>
> **리뷰 이력**: v1은 독립 비평 리뷰에서 **REJECT** (CRITICAL 2 — 허용목록의
> backtest 모듈이 금지 패키지 `shared.execution`·MLflow/Optuna를 전이 import함을
> 실증; MAJOR 5 — default-deny 미구현·역방향 엣지 불완전·C2 도구 미지정·manifest
> VER 미달·동적 import 사각). v2는 전 항목을 반영했다(§6.1 개정 로그).

---

## 0. 이 문서가 확정하는 것 / 하지 않는 것

**확정하는 것**
1. tos ↔ kis_unified_sts의 관계 모델(3단계, §1) — 이후 혼선 방지의 기준 서사.
2. 그린필드 경계의 정확한 배치(§2) — 무엇이 `tos/` 안이고 무엇이 밖인가.
3. import의 정의와 firewall 규칙, 기계적 강제 수단(§3) — C1.
4. SAFE-045 논증(§4) — C2. (계층 방어로 정식화; "코드 경로 전무" 과장 제거)
5. 아티팩트 분리·재현성 기록 계약(§5) — C3.
6. 경계 개정 절차와 (C) 추출 트리거(§6).

**하지 않는 것**
- ADR acceptance, restricted-live, production 어느 것도 승인하지 않는다
  (ARCHITECTURE-GATE-STATUS §8의 NO 3종은 그대로).
- tos/ 내부 컴포넌트 아키텍처를 정의하지 않는다 — 그것은 RFC-002가 이미
  정의했고, 구현 배치는 설계 문서 #2(Capsule)·#3(EV-L1 하네스)·#4(Evidence
  Store)가 이어받는다.
- VERIFICATION-PROFILE-002 bounds 승인·독립 리뷰어 지정을 대체하지 않는다
  (Phase 0의 별도 인간 게이트 — evidence *완결*의 선행 조건이며, 본 문서 비준으로
  Phase 1 *코드+property test 작성*은 착수 가능해진다).

---

## 1. 관계 모델 — tos와 kis_unified_sts (혼선 방지 기준 서사)

**요지**: "별개 프로젝트"도 아니고 지금 당장 "tos 위의 kis"도 아니다.
**지금은 의존 엣지가 없는 격리 동거, 최종 상태에서는 kis_unified_sts의 트레이딩
기능이 TOS 위에 올라가는 역전(inversion)** 관계다. `kis_unified_sts`라는 이름은
**repo/호스트**로 남고, 그 안의 트레이딩 기능이 단계적으로 TOS의 첫 번째
입주자(first tenant)가 된다.

### 1.1 1단계 — 현재 (Phase 1, EV-L1, 비전송): 격리 동거

```text
        shared/ 순수 커먼즈 (indicators·config·models·resilience·determinism[신설])
              ↑ import                        ↑ import
     ┌────────┴─────────┐          ┌──────────┴──────────────────┐
     │ tos/ (커널 건조 중)  │          │ 운영 시스템 (services/*, 현행 paper/live) │
     └──────────────────┘          └─────────────────────────────┘
             ← 양방향 import 금지 (CI hard gate) →
```

- `tos/` ↔ 운영 시스템 사이에는 **어느 방향으로도 import 엣지가 없다.**
  - tos → 운영 금지: SAFE-045·그린필드 위임(재사용 분석 S1~S5).
  - 운영 → tos 금지: 운영 시스템이 미검증 커널에 의존하면 tos의 아티팩트
    identity·hermetic 테스트·failure-domain 논증이 오염되고, 향후 repo 분리(전략
    C) 옵션이 막힌다. **금지 범위는 shared/services/cli만이 아니라 tos/ 밖의
    모든 파이썬 코드다**(§3.2 R-역방향).
- 둘이 공유하는 것은 **순수 커먼즈(§3.2 허용목록)** 뿐이다.
- **승격 규칙**: 양쪽에 필요한 코드가 생기면 cross-import가 아니라 **커먼즈로
  승격**한다. dual-use 리팩토링(지표 SoT, config artifact identity, 원장
  append-only 하드닝 등 — 재사용 분석 §5.1)은 전부 커먼즈에 떨어진다.
  첫 적용 사례가 §3.4의 `shared/determinism` 추출이다.

### 1.2 2단계 — 중기 (EV-L2~L4): 콘텐츠 이주

- `shared/kis`의 KIS 지식은 tos 쪽 **Broker Capability Profile(KIS 인스턴스) +
  Broker Adapter**로 재저작된다(§7 시퀀스 8단계, ADR-002-004). 전략의 알고리즘
  콘텐츠도 DSL 아티팩트로 추출되기 시작한다.
- 커먼즈는 **별도 빌드 가능한 배포 단위로 분리**한다(§5.2). 목표 의존 그래프:
  `tos → commons ← kis-app`. tos ↔ kis-app 엣지는 여전히 0.

### 1.3 3단계 — 최종 (ADR acceptance → restricted-live → production): 역전

- **kis_unified_sts의 트레이딩 기능이 TOS 위의 콘텐츠/프로파일로 올라간다**:
  KIS Broker Capability Profile + DSL 전략 아티팩트 + evidence-producing 모델 +
  오퍼레이터 UI.
- 이 역전은 선택이 아니라 스펙의 강제다: ARCHITECTURE-GATE-STATUS §7 시퀀스
  7단계가 **"remove every direct live broker-order path"** 를 요구하므로, 동일
  계좌/스코프에서 현행 `OrderExecutor` live 경로와 TOS Egress Gateway는 영구
  공존할 수 없다. **라이브 컷오버 = 레거시 이그레스 폐기**다. (백테스트·스크리너·
  대시보드 등 non-live 도구는 TOS 주변에 남을 수 있다.)
- repo 분리(전략 C) 재검토 시점도 정확히 여기다(§6.2).

### 1.4 기각한 대안 (기록)

- **처음부터 완전 별개 프로젝트**: 커먼즈 dual-use 이점 상실, 단일 운영자에게
  repo 2개 유지비를 즉시 부과. (재사용 분석 §4의 (C) 이연 사유와 동일.)
- **운영 시스템을 지금부터 점진적으로 tos 위로 마이그레이션**: 운영 중인
  paper/live가 미검증(EV-L1 미완) 커널에 의존하게 되고, tos가 운영 요구에
  역제약을 받아 그린필드 위임이 무너진다. 역전은 evidence가 쌓인 뒤(live gate)
  스코프 단위로 일어난다.

---

## 2. 그린필드 경계의 배치

배치 원칙(재사용 분석 §4.2): **authority · ordering · integrity · containment을
보유하면 경계 안(그린필드), 순수 · 무권한 · evidence-producing 계산이면 경계
밖(커먼즈, 단방향 import).**

### 2.1 경계 안 — `tos/`에서 신규 저작

- IMPLEMENTATION-PLAN §2의 9개 코어: RCL, Safety Authority, Trustworthy Time,
  Live Authorization, Egress Gateway, Reconciliation, Recovery Coordinator,
  Protective Action Controller, Safety Profile Validator.
- 본 분석이 추가로 경계 안에 넣는 것: **DSL runtime/Enforcement, Evidence Store,
  Currentness Sequencer, Safety Commit Log substrate(조달 가능), Intent Registry,
  Order Construction, Venue Constraint Gate, Action Flow Governor, 전
  governance/release-admission(ADR-002-025..030), 오퍼레이터 safety-critical
  control path.**
- Phase 1 범위는 이 중 EV-L1 대상의 **순수·비전송 모델 + property test**만이다
  (IMPLEMENTATION-PLAN §4 Phase 1).

### 2.2 경계 밖 — 커먼즈로 재사용 (tos가 import)

- `shared/indicators` (순수 계산, multi-backend + shadow)
- `shared/config`는 **재사용 대상에서 제외**한다(2026-07-20, §3.2/§6.1 개정):
  `__init__`이 `shared.config.secrets`(→ `os.environ`)를 무조건 전이 import하므로
  ConfigLoader만 쓰려 해도 ambient 자격증명 코드가 tos closure에 유입된다. 정책
  로딩은 설계 #2 §0.3대로 pyyaml 단일 수단.
- `shared/models` (어휘 수준 dataclass)
- `shared/exceptions` (`shared/resilience`·`shared/utils`는 **재사용 대상에서
  제외**한다 — 2026-12-17, §3.2/§6.1 개정: 두 패키지 모두 삭제됐다)
- `shared/determinism` — LookaheadGuard·결정론 리플레이 프리미티브의 무의존
  추출본(§3.4 추출 완료). 추출의 출처였던 `shared/backtest` 는 2026-12-25 에
  삭제됐다(§6.1) — v1의 모듈 한정 허용은 그 전에 전이 import 실증 문제로
  철회됐다.

### 2.3 경계 밖 — 운영 시스템 전용 (tos가 직접·전이 모두 import하지 않음)

- `shared/execution`, `shared/kis`,
  `shared/storage`, `services/*`, `cli/*` —
  사유는 재사용 분석 §2(F1·F2 판정, S1~S5). KIS 지식은 2단계에서 Capability
  Profile로 **재저작**되어 들어오지, import로 들어오지 않는다. LLM 값은 Capsule
  데이터로 pre-capture되어 들어온다(ADR-DEV-003) — 그 값을 담던 `shared/llm`은
  2026-12-25 삭제돼 이 목록에서 빠졌고, 같은 날 `shared/streaming`과
  `shared/backtest`도 삭제돼 함께 빠졌다(§6.1).

### 2.4 `tos/` 레이아웃 (초기)

```text
tos/
  pyproject.toml        # 독립 배포 단위 (배포명 "tos", requires-python ">=3.11", §5)
  src/tos/
    __init__.py
    models/             # EV-L1 순수 모델 (capacity·authority epoch·time health·...)
    capsule/            # Decision Context Capsule 계약 (설계 문서 #2)
    evidence/           # Evidence Store 계약 (설계 문서 #4)
    harness/            # property-test·fault-injection 하네스 (설계 문서 #3)
  tests/                # hermetic 전용 (.env 비주입, 외부 I/O 금지)
```

- 내부 세분화는 후속 설계 문서가 정의한다. 원칙: **subpackage는 RFC-002 §10
  컴포넌트 분해를 따른다** (스펙 용어 = 코드 용어).
- **firewall 적용 범위는 `tos/` 전체다** — `src/`뿐 아니라 `tests/`도 §3의 동일
  허용목록을 따른다(테스트가 금지 모듈을 import하면 hermetic 주장이 무너진다).

---

## 3. Import Firewall (C1)

### 3.1 "import"의 정의와 규칙 구조

- **직접 import**: `tos/` 내 소스가 문면에 적는 import 문. → **허용목록(§3.2)
  default-deny**: 목록에 없으면 전부 위반.
- **전이 import**: 허용한 모듈이 끌어오는 의존의 총체(import closure). → 내부
  금지 패키지(§2.3)에 대해서는 **전이 포함 금지**: 허용목록의 어떤 항목도 §2.3
  패키지를 closure에 포함해서는 안 된다. (v1 REJECT의 근원이 이 정의 부재였다.
  stdlib/서드파티의 전이 closure는 §4의 계층 방어와 잔여 리스크로 다룬다.)

### 3.2 허용목록 v2 (직접 import 기준)

| 분류 | 허용 항목 | 비고 |
|---|---|---|
| 표준 라이브러리 | 전체, **단 다음 직접 import 금지**: `socket`, `ssl`, `http`, `urllib.request`, `ftplib`, `smtplib`, `poplib`, `imaplib`, `telnetlib`, `subprocess`, `ctypes` | egress/프로세스/FFI 프리미티브 — C2(§4)와 DSL escape-closure 정신. `importlib`·`__import__`·`exec`/`eval` 동적 import는 §3.3-③에서 별도 금지 |
| 서드파티 | `pydantic`, `numpy`, `pandas`, `pytest`, `hypothesis`, `pyyaml` | EV-L1 최소. **버전은 `tos/pyproject.toml`에 고정(pin)**하고 run manifest에 기록(§5.1). 추가는 §6.1 개정 절차 |
| 커먼즈 | `shared.models`, `shared.indicators`, `shared.exceptions` | 패키지 단위 허용은 "그 패키지의 closure가 §2.3을 포함하지 않는다"는 검증(§3.3-②) 하에서만 유효. **`shared.config`는 허용목록에서 제외**(2026-07-20, §6.1): `__init__`이 `shared.config.secrets`(→ `os.environ`)를 무조건 전이 import하므로 패키지 전체가 미허용이다 — secrets 서브모듈만 카브아웃해도 AST 게이트(직접 import만 검사)를 통과하는 전이 유입을 막지 못하기 때문. 정책 로딩은 설계 #2 §0.3대로 pyyaml |
| 커먼즈(신설 후) | `shared.determinism` | §3.4 추출 완료 + §6.1 개정 로그 등재 후에만 |
| 자기 자신 | `tos.*` | — |

**R-역방향 (전면 금지)**: `tos/` **밖의 어떤 파이썬 코드도** `tos`를 import할 수
없다 — `shared/`, `services/`, `cli/`, `core/`, `jobs/`, `scripts/`, `tests/`,
repo 루트 모듈 전부 포함. (v1의 열거식 3개 패키지는 불완전 — §6.1.)

#### 3.2-R 런타임 범위 허용목록 R1 — `tos/runtime/**` (설계 #40 D1.3, 2026-09-08 운영자 비준)

`tos/runtime/` 은 별도 배포 단위 `tos-runtime`(import 이름 `tos_runtime`)이며,
위 §3.2 허용목록(이하 "커널 허용목록")과 **다른** 스캔 범위를 갖는다. 범위
판별은 경로 접두 하나: `tos/runtime/` 아래는 **런타임 범위**, `tos/` 아래
그 밖의 모든 경로(신설 형제 디렉터리 포함)는 **커널 범위**로 fail-closed.

> **v1.2 정정(2026-09-07, 같은 날, 운영자 결정)**: 최초 초안은 R1을 "커널
> 허용목록 전체(커먼즈 포함) ∪ ..." 로 정의해, 커널만 허용된 여섯 커먼즈
> 패키지(`SHARED_ALLOWED`)가 런타임 범위에도 그대로 유입되는 모순이 있었다
> — 바로 아래 D1.1 표의 "`tos_runtime → shared.*` ✘" 와 충돌. 운영자가 D1.1
> 손을 들어줬다: **R1은 `shared.*` 전체를 제외한다**, 커널이 허용하는
> 여섯 패키지도 예외 없이. 아래 표·규칙 (h)는 이 정정을 반영한 최종본이다.

| 분류 | 허용 항목 | 비고 |
|---|---|---|
| = 커널 허용목록 **빼기** `shared.*` | 위 §3.2 표에서 표준 라이브러리(비금지분)·서드파티·`tos.*` (커먼즈 여섯 패키지는 **제외** — 아래 규칙 (h)) | 신규 서드파티는 0(Phase 2 는 stdlib 로 닫는다 — 설계 #40 D2/D3). 커널 허용목록의 상위집합이 **아니다** — `shared.*` 는 빠지고 stdlib 카브아웃(아래)이 더해진다 |
| stdlib 카브아웃 | `socket`, `ssl`, `http`, `urllib.request` | 커널 허용목록에서는 금지(위 표)이지만 런타임 범위에서만 허용. `sqlite3`는 원래도 금지 목록에 없었으므로(이미 허용) 카브아웃 대상 아님. `hmac`·`hashlib`·`secrets` 도 원래 금지된 적이 없어 상태 변화 없음(설계 #40 §D1.3 item 2 는 완전성을 위해 열거) |
| 자기 자신 | `tos_runtime.*` | — |
| 커널 | `tos.*` | D1.1 이 정의한 유일한 기대 방향(`tos_runtime → tos`) |

**계속 금지(양쪽 범위 공통)**: `subprocess`, `ctypes`, `ftplib`, `smtplib`,
`poplib`, `imaplib`, `telnetlib`, `os.environ`/`os.getenv`(C2), 동적
import/`exec`/`eval`(§3.3-①d).

**신규 규칙 (g)**: 커널 범위의 어떤 파일도 `tos_runtime`을 import할 수 없다
— `tos → tos_runtime` 방향은 설계 #40 D1.1 이 정의한 비대칭의 핵심(런타임은
커널에 의존할 수 있으나 역방향은 불가)이다. **규칙 (e) 확장**: `tos/` 밖의
어떤 파이썬 코드도 `tos_runtime`을 import할 수 없다 — R-역방향과 동일한 논거,
대상만 `tos_runtime`으로 확장.

**신규 규칙 (h)**(v1.2 정정): 런타임 범위의 어떤 파일도 `shared.*` 를
import할 수 없다 — 커널이 허용하는 여섯 커먼즈 패키지(`shared.models` 등)
포함, 예외 없음. D1.1: "런타임은 새 커먼즈 의존을 열지 않는다"가 문언
그대로 기계 강제된다. `.importlinter`의 `tos-runtime-must-not-import-shared`
계약(source `tos_runtime` → forbidden `shared`)이 이 규칙의 전이 방어
대응짝이다 — 직접 import는 AST 게이트가, 전이(간접) import는 이 계약이 잡는다.

### 3.3 기계적 강제 — CI hard gate

convention은 금지다(재사용 분석 S4: convention 순수성은 이미 실패한 전례).
**import-linter만으로는 §3.1 default-deny를 표현할 수 없으므로**(계약 타입이
전부 denylist 계열), 강제는 3층으로 구성한다:

1. **① 커스텀 AST 게이트 (1차, default-deny의 실제 구현)** —
   `tools/tos_firewall_check.py`: `tos/` 전체(src+tests)의 모든 `.py`를 AST
   파싱하여 (a) 최상위 import가 §3.2 허용목록에 없으면 실패, (b) §3.2 금지
   stdlib 직접 import 검출, (c) `os.environ`/`os.getenv` 사용 검출(C2), (d)
   `importlib.import_module`/`__import__`/`exec`/`eval` 검출(동적 import 우회
   차단), (e) repo 전체 스캔으로 tos/ 밖 파일의 `import tos` 검출(R-역방향),
   (f) 심볼릭 링크의 부분트리가 어느 방향으로든 tos/ 경계와 교차하면 위반
   (fail-closed — 끊어진 링크 포함, `tos/` 자신도 심볼릭 링크일 수 없다,
   §6.1 2026-09-04 상세), **(g) 커널 범위 파일의 `tos_runtime` import 검출**
   (설계 #40 D1.3, 2026-09-08 운영자 비준 — §3.2-R 신설 런타임 범위 R1 과 짝을 이룸;
   (e) 는 `tos/` 밖 파일의 `import tos_runtime` 도 함께 잡도록 확장됨),
   **(h) 런타임 범위 파일의 `shared.*` import 검출**(설계 #40 D1.1, v1.2
   정정, 2026-09-08 운영자 비준 — 커널이 허용하는 여섯 커먼즈 패키지도 예외 없이 런타임
   범위에서는 금지). 이 전부가 **한 번의 스캔 호출**로 수행된다 —
   `tos/runtime/` 은 같은 파일이 런타임 범위 허용목록으로 판정될 뿐, 별도
   검사기 실행이 추가되지 않는다.
2. **② import-linter (2차, 내부 금지 패키지의 전이 방어)** — repo 루트
   `.importlinter`에 forbidden contract: source `tos`, `tos_runtime` →
   forbidden `shared.execution`, `shared.kis`,
   `shared.storage`, `shared.config.secrets`, `services`, `cli`
   (설계 #40 D1.3 item 4, 2026-09-08 운영자 비준 — `tos_runtime` 을 `root_packages`와
   이 계약의 `source_modules`에 추가해 런타임에도 같은 전이 방어를 적용).
   **간접(전이) 검출 활성 상태로 운영한다**
   (`allow_indirect_imports` 사용 금지) — 허용 커먼즈가 금지 패키지를 끌어오면
   여기서 실패한다. 별도 계약 `tos-kernel-must-not-import-runtime`(forbidden,
   source `tos` → forbidden `tos_runtime`, 설계 #40 D1.3 item 3-4)이 규칙
   (g)의 전이 방어 대응짝을 담당하고, 또 별도 계약
   `tos-runtime-must-not-import-shared`(forbidden, source `tos_runtime` →
   forbidden `shared`, 설계 #40 D1.1 v1.2 정정)가 규칙 (h)의 전이 방어
   대응짝을 담당한다.
3. **③ CI 잡 `tos-firewall`**: 모든 PR에서 실행(경로 게이팅 없이 — 저비용이고
   우회 여지를 없앤다). ①+② + `pytest tos/tests`(hermetic) + `pytest
   tos/runtime/tests`(hermetic, 설계 #40 D1.4 — 별도 스텝, 2026-09-08 운영자 비준).
   **required check**로 지정 — 실패 시 머지 불가.
4. **우회 기록**: 게이트를 우회(계약·게이트 스크립트 수정 포함)하는 모든 변경은
   §6.1 개정 로그에 사유와 함께 기록한다. 반복 우회는 (C) 추출 트리거다(§6.2).

### 3.4 선행 커먼즈 승격 작업 — `shared/determinism` 추출

v1 허용목록의 backtest 모듈 2건은 실증 리뷰에서 철회됐다:
`shared/backtest/__init__.py`가 MLflow/Optuna를 eager import하고(서브모듈
import로도 부모 `__init__` 실행), `market_context_replay.py:34`가
`shared.execution.contract_spec`을 직접 import한다. 따라서:

- **작업**: `LookaheadGuard`(현 71 LOC)와 결정론 리플레이 프리미티브를
  **import 부작용 없고 §2.3 의존이 없는** 신규 커먼즈 `shared/determinism/`으로
  추출한다. replay가 물고 있는 `ContractSpec`은 순수 데이터 스펙이므로
  `shared/instruments`로의 이동을 함께 검토한다(재사용 분석 F6
  REUSE-**AFTER-REFACTOR** 판정의 이행).
- **성격**: §1.1 승격 규칙의 첫 적용 사례이자 dual-use 리팩토링(운영 백테스트도
  동일 프리미티브를 소비 가능).
- **순서**: 설계 문서 #3(EV-L1 하네스)이 이 모듈에 의존하므로 #3 착수 전 완료.

---

## 4. SAFE-045 논증 (C2) — 계층 방어

SAFE-045(RFC-001 §, "live 주문을 전송할 수 있는 인터페이스"의 비-live 환경 보유
금지; 런타임 플래그로 live capability 획득 금지). 현행 시스템은 플래그로 이를
위반한다(재사용 분석 S1). `tos/`는 다음 **계층 방어**로 만족한다 — v1의 "어떤
코드 경로도 없다"는 단일 논증은 과장이라 철회(§6.1)하고, 방어를 명시적으로
분해한다:

1. **자격증명·라우트 부재 (1차 방어)**: tos closure 어디에도 브로커 자격증명,
   토큰, 엔드포인트/라우트 설정, 주문 구성 코드가 없다. `shared.config.secrets`
   제외(§3.2), tos 테스트 `.env` 비주입(§2.4). live-order *인터페이스*는
   자격증명+라우트+주문구성 3요소 없이는 성립하지 않는다.
2. **이그레스 코드 금지 (2차)**: 내부 금지 패키지(execution/kis)는 직접·전이
   모두 차단(§3.3-②), stdlib egress 프리미티브는 직접 import 금지(§3.3-①b).
3. **플래그 금지 (3차)**: `os.environ`/`os.getenv` 사용 금지(§3.3-①c) — 설정은
   버전드 아티팩트로만 진입(config version이 모델 순수함수 서명의 일부).
   capability를 켤 플래그 읽기 자체가 lint 위반이다.
4. **동적 우회 금지 (4차)**: 동적 import/`exec` 금지(§3.3-①d)로 정적 분석
   사각지대를 봉쇄.
5. **역방향 보호 (5차)**: tos/ 밖 코드의 tos import 전면 금지(R-역방향)로, tos를
   경유한 새 live 경로 생성이 불가능.

**잔여 리스크 (정직 기록)**: 허용 커먼즈의 전이 closure에 stdlib 네트워크
프리미티브가 로드될 수 있다(예: `shared.resilience` → `http.client` — 리뷰 실측.
그 패키지는 2026-12-17 삭제돼 허용목록에서 빠졌으므로 이 경로는 남아 있지 않다(§6.1);
`shared.config` → `socket`/`subprocess`도 실측됐으나 그 때문에 §6.1대로 허용목록에서
제외됐다). 이는 자격증명·라우트·주문
구성 코드가 부재한 상태에서 live-order 인터페이스를 구성하지 않으므로 SAFE-045
위반이 아니라고 판단하되, **커먼즈 closure 검토를 설계 문서 #3의 점검 항목**으로
넘기고, §5.2 커먼즈 추출 시 최소화한다.

**미래의 live 경로**: TOS의 live 전송은 오직 ADR-002-013 Egress Gateway 구현 +
ADR-002-007/025 게이트를 통해서만, 별도 비준으로 추가된다. 그 전까지 tos는
정의상 non-transmitting이다.

---

## 5. 아티팩트 분리·재현성 기록 계약 (C3)

### 5.1 Phase 1 계약

- `tos/`는 **자체 `pyproject.toml`을 가진 독립 배포 단위**다(배포명 `tos`,
  src-layout, `requires-python ">=3.11"`). 개발 중 monorepo venv에 editable
  설치는 허용한다. 서드파티 의존은 버전 고정(pin)한다(§3.2).
- **evidence를 산출하는 모든 실행**(property-test run 포함)은 run manifest에
  다음을 기록한다 — VER-002-001 **§2.3(재현성)·§3(run baseline: "baseline 없는
  run은 무효")·§9.1(append-only run 기록, seed 포함)·§9.2(보존 아티팩트 전수
  digest)** 의 EV-L1 부분집합:
  1. git commit digest + `tos` 패키지 버전
  2. 인터프리터 버전 + 고정된 의존성 버전 세트(numpy/pandas/pydantic/hypothesis 등)
  3. 실행 환경 식별자(OS/아키텍처)
  4. 하네스(테스트 코드) 버전 — Phase 1은 git digest로 갈음
  5. **property-test seed**(hypothesis seed/derandomize 정책) — append-only 기록
  6. 소비한 설정 아티팩트 digest
  7. 보존하는 산출 아티팩트 전체의 sha256
  (EV-L2 진입 시 §9.1의 fault schedule 기록이 추가된다.)
- 커먼즈 pinning은 Phase 1에서는 **git commit-digest 방식**으로 충분하다
  (tos와 커먼즈가 같은 커밋에 있으므로). 단 위 manifest 항목 2·5가 있어야
  "같은 커밋"이 재현성으로 성립한다.

### 5.2 2단계 전환 (EV-L2 진입 전후)

- hermetic closure가 필요해지는 시점에 §3.2 커먼즈 허용목록을 **별도 빌드
  가능한 commons 배포 단위로 추출**한다(§1.2). 이때부터 tos 빌드는
  content-addressed 자체 아티팩트 + 버전 고정된 commons에만 의존한다.
- ADR-002-029(release admission)의 본격 이행은 그 이후 단계의 설계 문서가
  정의한다. 본 계약은 그 이행이 가능하도록 **배포 단위 분리와 digest 기록을
  지금부터** 강제하는 것까지만 담당한다.

---

## 6. 개정 절차와 트리거

### 6.1 firewall/경계 개정 절차

- §3.2 허용목록 변경, §2 경계 이동, 서드파티 추가는 **본 문서를 수정하는 PR**로만
  가능하며, 아래 개정 로그에 (날짜, 항목, 사유) 1줄을 남긴다.
- 개정 로그:
  - 2026-07-20: v1 최초 작성 (재사용 분석 판정 반영).
  - 2026-07-20: v2 — 독립 비평 리뷰 REJECT 반영. (C-1/C-2) backtest 모듈 2건을
    허용목록에서 철회하고 `shared/determinism` 추출을 선행 작업으로 신설(§3.4);
    (M-1) default-deny를 커스텀 AST 게이트로 실제 구현(§3.3-①); (M-2) 역방향
    금지를 "tos/ 밖 전부"로 확장(R-역방향); (M-3) C2 lint 도구/CI 배선 확정 +
    stdlib egress 직접 import 금지 + §4를 계층 방어로 재프레이밍; (M-4) run
    manifest를 VER §2.3/§3/§9.1/§9.2에 정렬(seed·환경·의존성 버전 추가, 인용
    정정); (M-5) 동적 import 금지(§3.3-①d); (m-1/m-2) 의존성·Python 버전 고정;
    (m-3) firewall 범위를 tos/tests까지 확장; `shared.config.secrets` 허용목록
    제외.
  - 2026-07-20: **v2 운영자 비준.** §6.3 선행 작업 2건(`shared/determinism` 추출,
    firewall 게이트 구축) 착수.
  - 2026-07-20: **선행 작업 2건 완료.** ① `shared/determinism` 신설(§3.4 이행 —
    `LookaheadGuard`·결정론 리플레이 프리미티브 이동, `ContractSpec`은 순수 데이터
    스펙으로 확인되어 `shared/instruments`로 이동, 구경로는 re-export shim; closure
    검증 테스트로 §2.3·MLflow/Optuna 무유입 확인). ② 3층 게이트 구축(§3.3 —
    `tools/tos_firewall_check.py` AST default-deny(a~e), `.importlinter` 전이 검출
    forbidden contract, CI 잡 `tos-firewall`) + 최소 `tos/` 스켈레톤(§2.4,
    pyproject 독립 배포 단위·hermetic tests). 이로써 §3.2 `shared.determinism`
    허용목록 효력 발생. 잔여 수동 조치: GitHub branch-protection에서 `tos-firewall`
    required check 지정 — **단 워크플로우가 `main`에 착지한 뒤에** 등록한다(A안,
    2026-07-20 결정). 워크플로우가 `main`에 없는 상태에서 먼저 required로 지정하면
    해당 잡을 갖지 않은 PR이 "Expected — waiting for status"로 머지 무기한 차단됨.
    현행 `main` 보호의 required check는 `test` 1건.
  - 2026-07-20: `shared.config`를 §3.2 허용목록에서 제거 — `__init__`이
    `shared.config.secrets`(`os.environ`)를 무조건 전이 import하여 AST 게이트(직접
    import만 검사)·import-linter(secrets 미열거) 둘 다 미검출하던 구멍을 닫음.
    병행: `.importlinter` forbidden에 `shared.config.secrets` 추가(layer② 전이
    차단), AST `SHARED_ALLOWED`에서 `shared.config` 제거(layer① 직접 차단). 코드
    리뷰 발견(설계 #2 Phase-1 구현 리뷰). 정책 로딩은 설계 #2 §0.3대로 pyyaml
    단일 수단.
  - 2026-09-04: `tools/tos_firewall_check.py`의 순방향 스캔(§3.3-①)이 개발자가
    `cd tos && uv sync`를 실행하면 생성되는 gitignored 최상위 `tos/.venv/`까지
    걸어 들어가 site-packages를 대량 오탐 위반으로 보고하던 결함을 수정 —
    최상위 `tos/.venv/` 트리만 제외한다(`.venv`는 유효한 Python 식별자가 아니므로
    패키지 경로 구성요소가 될 수 없어 최상위 한정 배제는 우회 위험이 없다).
    디렉터리 이름 기준 임의 깊이 배제(역방향 스캔의 `_REVERSE_SCAN_PRUNE`을
    그대로 모사)는 Codex 리뷰에서 기각됨 — `node_modules`·`__pycache__`는 유효한
    식별자라 그 이름의 실제 패키지(`tos/src/tos/node_modules/`)가 있으면 A-D
    규칙에서 조용히 누락되어 방화벽 자체를 우회하는 구멍이 되기 때문.
  - 2026-09-04: 순방향 스캔의 기존 `__pycache__` 디렉터리 스킵도 같은 사유로
    제거 — `__pycache__` 역시 유효한 Python 식별자라 그 이름의 실제 패키지가
    있으면 A-D 규칙에서 우회당한다(Codex 재리뷰). 실제 컴파일 캐시는 `.pyc`만
    담으며 `*.py` glob에 애초에 걸리지 않으므로 별도 배제가 불필요하다.
  - 2026-09-04: 역방향 스캔(`_walk_repo_py`, rule e)의 이름 기준 임의 깊이
    배제(`_REVERSE_SCAN_PRUNE = {"tos", ".git", ".venv", "node_modules",
    "__pycache__", ".omc", ".history"}`)도 같은 우회 부류로 판명되어 제거 —
    `tos`·`node_modules`·`__pycache__`는 유효한 식별자라 `services/tos/x.py`나
    `shared/node_modules/x.py`의 `import tos`가 rule e에서 조용히 누락되면서도
    실제로는 import 가능했다(Codex 재리뷰). 1차 대체안인 `isidentifier()` 술어
    (유효한 Python 식별자가 아닌 디렉터리만 임의 깊이로 배제)도 Codex 재재심에서
    기각됨 — §3.2 R-역방향은 tos/ 밖 **모든** `.py`를 스캔하라고 요구하는데,
    `docs/reviews/phase0-completion-contract/probe.py` 같은 비식별자 디렉터리
    아래 스크립트도 경로로 실행되므로 디렉터리 이름이 하이픈·점을 포함한다는
    사실 자체는 import 불가능성을 의미하지 않는다. 최종 설계: 명시적 루트
    집합만 저장소 루트 기준 경로 동일성으로 배제(임의 깊이·이름 매칭 전부
    금지) — VCS/생성물/gitignore 루트(`.git`·`.venv`·`.omc`·`.history`) +
    저장소 최상위 `tos/`(순방향 스캔 영역, 이름이 아니라 경로 동일성) +
    실측 후 추가된 두 벌크 루트: `open-trading-api/`(gitignored·미추적·KIS
    샘플코드 클론·`.py` 12,247개·`import tos` 0건 — 실측 wall time ~7.7s의
    지배적 비용) · `strategy-builder-ui/node_modules`(gitignored npm 벤더
    트리·서브디렉터리 2995개 — 단 `.py` 0개가 아니라 실측 1개[벤더 패키지의
    부속 Python 브리지 스크립트, `import tos` 없음]이므로 "Python 없음"이
    아니라 명시적 스코프 트레이드오프). 프루닝 직후 1차 실측 ~1.3s(당시
    기준 — 이후 라운드에서 규칙 S·git 프로브 등이 추가됨에 따라 갱신 필요;
    2026-09-04 최신 실측은 ~1.3s user / ~1.6s wall, 3회 반복 측정).
    **재재재심(Codex re-review #7)에서 프루닝 자체의 잔여 결함 적발**: `git
    add -f`는 gitignore된 프루닝 루트 아래 파일도 강제 추적할 수 있고, CI는
    그 파일을 실체화하지만 파일시스템 워크는 디렉터리를 아예 내려가지 않으므로
    rule e가 못 본다(`open-trading-api/x.py`를 `git add -f`한 뒤 `import tos`를
    넣는 시나리오로 실증). 수정: `_walk_repo_py`가 프루닝된 파일시스템 워크에
    **`git ls-files`로 얻은, `tos` 이외 프루닝 루트 아래 git 추적 `.py` 전체의
    합집합**을 반환하도록 변경(`tos`는 여전히 질의 자체에서 제외 — 순방향 스캔
    소관). git 저장소가 아니면(테스트 fixture의 `tmp_path`) 합집합 조회를 조용히
    생략하고, 저장소인데 `git ls-files`가 실패하면 조용히 넘어가지 않고
    `RuntimeError`로 하드 실패한다(fail-closed). **집행 불변식**: rule e = 프루닝된
    파일시스템 워크 ∪ `tos`를 제외한 모든 프루닝 루트 아래 git 추적 `.py` 전체 —
    따라서 프루닝이 숨길 수 있는 것은 **미추적** 파일뿐이며, 미추적 파일은 애초에
    CI에 도달할 수 없다. 위 "오늘 시점 추적 파일 0건" 실측은 배경 맥락일 뿐, 불변식
    자체가 방어 근거다. **재재재재심(Codex re-review #8)**: 경계 판정은 어디까지나
    **어휘적(lexical) 경로**로만 이루어지며 심볼릭 링크 해소(`.resolve()`) 결과로는
    결코 판정하지 않는다 — 그래야 심볼릭 링크가 어느 방향으로도 tos/ 경계를
    "옮길" 수 없다(tos/ 밖 심볼릭 링크가 tos/ 안을 가리켜도 rule e 판정은 그
    링크 자신의 경로 기준이며, 위반 보고 경로도 링크의 타깃이 아니라 링크 자신을
    가리킨다). **재재재재재심(Codex re-review #9)**: 디렉터리 심볼릭 링크는
    `os.walk(followlinks=False)`가 애초에 내려가지 않고 `git ls-files`도 그
    링크가 가리키는 내용물까지 나열하지 않으므로, 순회로는 경계 양쪽 어느
    스캔도 그 너머를 볼 수 없다 — 이를 순회로 해결하려 하지 않고, **신규 규칙
    S(TOS-FW-S)**로 "경계를 넘는 심볼릭 링크(파일이든 디렉터리든, 워크로
    발견되든 git 추적으로 발견되든)" 자체를 금지한다: 판정은 "어느 쪽인가"가
    아니라 **부분트리 교집합**이다(Claude 측 리뷰, 2026-09-04 — 최초 구현은
    tos/ 밖 링크가 tos/ 의 **조상**을 가리키는 경우[`shared/up -> 저장소
    루트`]를 놓쳤다: 저장소 루트도 "밖"이라 같은 쪽으로 오판했지만, 그
    조상의 부분트리는 tos/ 를 포함하므로 `shared.up.tos.src.tos` 로 커널에
    도달 가능하다). 최종 판정: tos/ 밖 링크는 타깃이 tos_dir 자신·그 자손·
    또는 **조상**(부분트리가 tos_dir 에 닿는 경우) 중 하나면 위반이고,
    tos/ 안 링크는 타깃의 부분트리가 tos_dir 부분트리에 완전히 포함되지
    않으면(조상 포함) 위반이다. 타깃을 판별할 수 없는 (끊어진) 링크도
    위반으로 취급한다(fail-closed). **같은 리뷰가 두 번째 구멍도 적발**:
    `tos` 자기 자신이 심볼릭 링크인 경우 — 역방향 규칙 S 루프도 정방향
    미러도 구조적으로 `tos_dir` 자기 자신은 검사하지 못했고(전자는 그것을
    "tos/ 안"으로 건너뛰고 후자는 애초에 tos_dir 를 walk 의 뿌리로 삼으므로),
    구 `run_checks` 는 정방향 스캔 전체(a-d 규칙 + 정방향 S 미러)를
    `tos_dir.is_dir()` 에 게이팅해 끊어진 `tos` 링크 하나로 그 전부가 조용히
    사라지고 PASS 를 냈다. 수정: `tos/` 는 절대 심볼릭 링크가 될 수 없으며,
    `run_checks` 최초에 무조건 확인한다 — 파일시스템(`os.path.islink`)과 git
    색인(추적된 `120000` 모드) 양쪽을 fail-closed 로 검사하고, 심볼릭 링크나
    부재/비-디렉터리 상태는 항상 가시적인 실패로 보고하며 침묵하는 PASS를
    내지 않는다.
  - 2026-09-04: `tos/pyproject.toml`의 `numpy` 핀을 `2.4.0`에서 `2.4.1`로 변경 —
    PyPI가 `2.4.0`을 "Backward compatibility bug" 사유로 yank하여 신규
    설치/lock이 더 이상 그 버전을 받을 수 없게 됨. 모노레포 루트 `.venv`
    actual도 동일 버전으로 lockstep 갱신(§3.2 미러링 요건), `tos/uv.lock`
    재생성.
  - 2026-09-08: **운영자 비준 · 효력 발생** — D1 — `tos/runtime/` 런타임
    범위 신설·allowlist R1·규칙 (g)·(e) 확장 (설계 #40 D1.3). 스캔 범위를
    커널(`tos/` minus `tos/runtime/`, 기존 허용목록 불변)과 런타임
    (`tos/runtime/**`, 신설 §3.2-R)으로 이원화; 규칙 (g) 신설(커널 범위의
    `tos_runtime` import 금지); 규칙 (e) 확장(`tos/` 밖 파일의 `tos_runtime`
    import 도 금지); `.importlinter`에 `tos_runtime` root package·
    `tos-operational-firewall` 계약 `source_modules` 추가 + 별도 계약
    `tos-kernel-must-not-import-runtime` 신설; CI `tos-firewall` 잡에
    `pytest tos/runtime/tests` 스텝 추가(기존 firewall 검사기 호출은 불변 —
    한 번의 스캔이 양쪽 범위를 이미 커버); `config/tos_size_budget.yaml`
    scope에 `tos/runtime/src` 추가; `tos/runtime/` 스켈레톤 신설(별도 배포
    단위 `tos-runtime`, I/O 코드 0 — 상위 계획 §4.2 "경계 ADR 승인 전 tos/
    커널 안에 네트워크 코드를 넣지 않는다"를 같은 정신으로 이 신규 패키지에도
    적용, D2/D3 구현은 후속 별도 비준). **같은 날 v1.2 정정(운영자 결정,
    같은 PR)**: 최초 R1 정의가 커널 허용목록 전체(커먼즈 6종 포함)를 그대로
    합집합해 D1.1 표("`tos_runtime → shared.*` ✘")와 모순됐다 — 운영자가
    D1.1 손을 들어 **R1에서 `shared.*` 전체를 제외**하도록 정정. 신규 규칙
    (h) 추가(런타임 범위의 `shared.*` import 전면 금지, 커널 허용 여섯
    패키지도 예외 없음); `.importlinter`에 계약
    `tos-runtime-must-not-import-shared`(forbidden, source `tos_runtime` →
    forbidden `shared`) 신설로 규칙 (h)의 전이 방어 대응짝 확보.
  - 2026-12-17: `shared.resilience`를 §3.2 허용목록(AST `SHARED_ALLOWED`)과
    §2.2 커먼즈 목록에서 제거 — 패키지(`retry`·`circuit_breaker`·`metrics`,
    598줄)를 import하는 곳이 자기 시험뿐이어서 시험 1,018줄과 함께 삭제했다
    (운영자 결정 2026-12-16, `docs/plans/2026-12-16-process-improvement-plan.md`
    §3 A2 — "호출자가 없는 범용 코드는 대체하지 않고 지운다"). 커널은 2026-09-04
    이래 커먼즈를 하나도 import하지 않으므로 거동 변화 없음. 허용 커먼즈는 여섯에서
    다섯(`shared.models`·`shared.indicators`·`shared.utils`·`shared.exceptions`·
    `shared.determinism`)으로 줄고, §4 잔여 리스크의 실측 2건 중 하나
    (`shared.resilience` → `http.client`)가 함께 사라진다. `.importlinter`는
    열거식 금지 목록이라 변경 없음(삭제된 모듈을 금지 목록에 넣으면 해석 불가).
  - 2026-12-17: `shared.utils`를 §3.2 허용목록(AST `SHARED_ALLOWED`)과 §2.2
    커먼즈 목록에서 제거 — 패키지(`calc`·`coercion`·`math`, 474줄)를 import하는
    곳이 자기 시험뿐이어서 시험 650줄과 함께 삭제했다(운영자 결정 2026-12-16,
    `docs/plans/2026-12-16-process-improvement-plan.md` §3 A2 — "호출자가 없는
    범용 코드는 대체하지 않고 지운다"). 같은 커밋에서 호출자 없는
    `shared/strategy`(779줄)도 지웠으나 그 패키지는 허용목록에 든 적이 없다.
    커널은 2026-09-04 이래 커먼즈를 하나도 import하지 않으므로 거동 변화 없음.
    허용 커먼즈는 다섯에서 넷(`shared.models`·`shared.indicators`·
    `shared.exceptions`·`shared.determinism`)으로 줄었다. `.importlinter`는 같은
    이유로 변경 없음.
  - 2026-12-25: `shared.llm`을 §2.3 운영 전용 목록과 §3.3-② `.importlinter`
    forbidden contract에서 **제거** — 패키지(`market_context.py`·
    `data_classes.py`, 759줄)를 import하는 곳이 하나도 없어 삭제했다(운영자 결정
    2026-12-16, `docs/plans/2026-12-16-process-improvement-plan.md` §3 A2 —
    "호출자가 없는 범용 코드는 대체하지 않고 지운다"). 계약 줄이 가리킬 대상이
    없어졌고, 열거식 금지 목록에 없는 모듈을 두면 **해석 불가**다: import-linter
    2.18 은 `Module 'shared.llm' does not exist.` 로 종료 코드 1 을 낸다(2.15 는
    받아들였다 — 2026-12-25 `tos-firewall-gates` 가 그 차이로 red 였다). 2026-12-17
    두 항목이 기록한 "삭제된 모듈을 금지 목록에 넣으면 해석 불가"와 같은 사유이고,
    이번에는 이미 목록에 있던 이름이 삭제된 경우다. 커널은 2026-09-04 이래 커먼즈를
    하나도 import하지 않으므로 거동 변화 없음. **남는 방어 둘**: ① AST 게이트
    (§3.3-①)의 default-deny — `shared.llm`을 되살려 `tos/`에서 직접 import하면
    허용목록에 없으므로 그대로 거부된다. ② 폐포 시험
    (`tests/unit/determinism/test_import_closure.py` · `tos/tests/_closure_policy.py`)
    의 `shared.llm` 항목 — 문자열 비교라 없는 모듈에도 해석 가능하므로 **남겨
    두었다**. `shared/llm`을 다시 만드는 PR 은 이 줄을 §2.3 · §3.3-② ·
    `.importlinter` 에 되살린다.
  - 2026-12-25 (2): `shared.streaming`과 `shared.backtest`를 §2.3 운영 전용
    목록과 §3.3-② `.importlinter` forbidden contract에서 **제거** — 두 패키지
    (`shared/streaming` 371줄 · `shared/backtest` 338줄)를 운영 코드에서
    import하는 곳이 하나도 없어 삭제했다(운영자 결정 2026-12-25, #1431 ⑩).
    바로 위 `shared.llm` 항목과 같은 사유다: 열거식 금지 목록에 없는 모듈을 두면
    import-linter 2.18 이 `Module '…' does not exist.` 로 종료 코드 1 을 낸다.
    커널은 2026-09-04 이래 커먼즈를 하나도 import하지 않으므로 거동 변화 없음.
    §2.2 의 `shared/determinism` 줄에서 "추출 완료 전까지 `shared/backtest`
    import 금지"도 같은 이유로 사실대로 고쳤다(추출은 완료됐고 출처는 삭제됐다).
    **남는 방어 둘**: ① AST 게이트(§3.3-①)의 default-deny — 두 패키지를
    되살려 `tos/`에서 직접 import하면 허용목록에 없으므로 그대로 거부된다.
    ② 폐포 시험(`tests/unit/determinism/test_import_closure.py` ·
    `tos/tests/_closure_policy.py` · `tos/tests/_closure_table.py`)의
    `shared.streaming` · `shared.backtest` 항목 — 문자열 비교라 없는 모듈에도
    해석 가능하므로 **남겨 두었다**. 두 패키지를 다시 만드는 PR 은 이 줄을
    §2.3 · §3.3-② · `.importlinter` 에 되살린다.

### 6.2 repo 분리(전략 C) 재검토 트리거 — 아래 중 하나라도 발생 시

1. live gate(ADR acceptance) 근접 — 분리된 identity/credential·evidence-backed
   isolation을 monorepo 빌드가 깨끗이 산출하지 못할 때.
2. CI firewall 게이트의 반복적 우회/약화 시도.
3. 커먼즈 추출(§5.2) 후에도 tos 빌드가 kis_unified_sts 배포물에 사실상
   의존하게 될 때(provenance 오염).

### 6.3 후속 작업·설계 문서 (본 계약 위에서)

| # | 항목 | 의존 |
|---|---|---|
| 선행 | `shared/determinism` 커먼즈 추출 (§3.4, dual-use) + `tools/tos_firewall_check.py`·`.importlinter`·CI 잡 구축 (§3.3) | 본 계약 비준 |
| #2 | Decision Context Capsule + Snapshot 계약 (ADR-002-018) | 본 계약 §2.4 |
| #3 | EV-L1 순수 모델 계층 + property-test 하네스 (RFC-004..007, ADR-DEV-010) — 커먼즈 closure 검토 포함(§4 잔여 리스크) | #2, 선행 작업 |
| #4 | Evidence Store 계약 + append-only ledger (ADR-002-016) | 본 계약 §5 |
| 병렬 | DSL 설계 (RFC-008, ADR-DEV-001) — EV-L1 크리티컬 패스 아님 | #2 |

---

## 7. 비준 체크리스트 (운영자 확인 사항)

- [ ] §1 관계 모델(격리 동거 → 콘텐츠 이주 → 역전)에 동의
- [ ] §2 경계 배치(안/커먼즈/운영 전용 3분류, backtest는 §3.4 추출 전 금지)에 동의
- [ ] §3.1 import 정의(직접=default-deny 허용목록, 내부 금지 패키지=전이 포함 금지)에 동의
- [ ] §3.2 허용목록 v2(stdlib egress 금지 목록, secrets 제외, 서드파티 pin) + §3.3 3층 강제(AST 게이트·import-linter 전이 검출·required CI check)에 동의
- [ ] §3.4 `shared/determinism` 추출을 선행 작업으로 승인
- [ ] §4 SAFE-045 계층 방어 논증과 잔여 리스크 기록에 동의
- [ ] §5 C3(독립 배포 단위, requires-python 3.11+, run manifest 7항목, commons 추출은 2단계)에 동의
- [ ] §6.2 (C) 추출 트리거에 동의

비준 시 효력: IMPLEMENTATION-PLAN-002 §2 경계의 프로젝트 측 확정 + Phase 1
(EV-L1, 비전송) 코드/테스트 작성 착수 승인. bounds 승인·독립 리뷰어 지정은 별도
게이트로 남는다(§0).
