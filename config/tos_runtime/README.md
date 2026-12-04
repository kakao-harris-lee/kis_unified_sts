# config/tos_runtime/

Approved TOS runtime deployment values (not examples). Each file here is a
real value an operator has signed off on for a named environment
(`paper/`, later `live/`), distinct from the unapproved templates under
`tos/runtime/config/*.example.yaml`.

> **2026-11-13 — plan S2-a deleted five of the files documented below**
> (`docs/plans/2026-11-13-tos-code-halving-plan.md`): `safety_envelope.yaml`,
> `safety_profile.yaml`, `safety_activation.yaml`, `safety_deviations.yaml` and
> `safety_incidents.yaml`. The safety-mesh services that read them are gone — their
> judgement inputs were static YAML constants in every shipped tree and none ever
> denied a send. `monitor_coverage.yaml` is still here but slimmed to the two bounds
> the slim monitor actually reads (`coverage_generation` + `bounds.{max_evidence_tip_
> stall_ms,max_inbox_unconsumed}`); its `manifest`/`items` blocks and
> `healthy_time_states` went too. The ARE ceiling that used to live on
> `safety_envelope.yaml::envelope.governed_dimensions[].envelope_max` moved, same
> values, into `aggregate_risk_policy.yaml::_runtime.envelope_max`.
> **Every sentence below that names one of the five deleted files is history, not
> current procedure.**

**Trees here are not one-per-environment-label.** `paper/` is the resident
deployment (the daily session, `docs/runbooks/tos-paper-boot.md` §7); a
**tenant** tree is a separate deployment with its own off-repo render and its
own data dir that boots under the SAME `paper` environment label, because the
label is a scope token the policies cross-check against each other, not a
deployment identity (CP-3 kickoff
`docs/plans/2026-10-07-tos-cp3-first-tenant-kickoff.md` §5 1). The first one is
`cp3-setup-d-long/` (CP-3 first tenant, Setup D VWAP reversion, LONG —
operator decisions 3·4 of that kickoff's §4, approved 2026-10-07). Read
**`cp3-setup-d-long/README.md`** before touching it: of its **31** files, **23**
are byte copies of `paper/`'s approved values, **5** differ and **3** are
tenant-only; `paper/`'s `strategies/bootproof_band.strategy.yaml` is absent
there. (Measured by git blob OID against `origin/main:config/tos_runtime/paper`,
not by comparing working trees — both sides of that claim have to be about
committed content.) Nothing in it has booted yet.
`cp3-setup-d-stock-005930/` is the **stock** tenant (rescope M2, operator decision
2026-10-22: 005930 · Setup D LONG as-is · 1 share · 09:00-15:30): a derivation of
`cp3-setup-d-long/`, still `SYNTHETIC_FUTURES_ORDER`, with no band source. Read its
`README.md`; `tos/runtime/tests/compose/test_tenant_tree_stock.py` pins every
difference from the LONG tree by file and key path.

`cp3-setup-d-stock-000660/` and `cp3-setup-d-stock-005380/` are **two more stock
tenants**, one per symbol (operator directive 2026-11-19: 「유동성이 큰 대형주들로
최종 모의투자에서 매수/매도가 잘 동작하게 완료해」 — one open position per symbol, so
three concurrent slots come from three symbols; 1 share stays). They started as
derivations of the 005930 tree in which only the symbol moved; since 2026-11-22 each
also carries its **own strategy role** (`docs/plans/2026-11-19-tos-usage-plan.md` §4.1,
operator decision 2026-11-19 §8-②):

| tenant | role | what differs from 005930 beyond the symbol |
| --- | --- | --- |
| `cp3-setup-d-stock-005930` | canary — proves the order path is alive daily | — (R4 M2 probe stays ON) |
| `cp3-setup-d-stock-000660` | experiment A — Setup D LONG, with a declared stop-loss and take-profit | `strategy_bindings.yaml::m2_probe_entry_enabled: false` (the R4 rule stays in the strategy file and simply cannot fire); **plus P4 S4**: `marketfeed.yaml::position_context` on, two FLAT rules reading `capsule.position.unrealized_bp` (`R5-EXIT-STOP-LOSS` · `R6-EXIT-TAKE-PROFIT`), a `capsule.position.side EQ "FLAT"` guard on both entry rules, the `stop_loss_bp` / `take_profit_bp` bindings, and `engine.yaml`'s step-count comment (31 -> 51) |
| `cp3-setup-d-stock-005380` | experiment B — RSI / Williams %R reversion, with the same two declared exits | its own strategy file (`strategies/rsi_wr_reversion_long.strategy.yaml`, no `setup_d_long.strategy.yaml`), its own `fields.yaml` (13 published fields, not 15), the matching `critical_input_policy.yaml` field list, and three `RENDER.yaml` slot file names; **plus** `marketfeed.yaml::position_context` on, `R4-EXIT-STOP-LOSS` · `R5-EXIT-TAKE-PROFIT`, the `side EQ "FLAT"` entry guard, `stop_loss_bp` / `take_profit_bp` as its ONLY bindings (the momentum thresholds stay in `fields.yaml`), and `engine.yaml`'s step-count comment (31 -> 35) |

The two experiment trees are the only ones that turn `position_context` on — the canary and
the two futures trees stay off, which is what keeps THEIR payload, environment and signature
byte-identical (plan §2 D5). The opt-in set is written down in
`tos/runtime/tests/compose/test_marketfeed_position_context_config.py`.

So the three stock tenants now measure **three different decision digests** in
`decision_generations.yaml` — equal digests would mean a role had silently drifted back.
The KRX 호가가격단위 ladder is chosen by price, not by symbol, so
`venue_constraint_policy.yaml`'s table is byte-identical in all three.
`tos/runtime/tests/compose/test_tenant_tree_stock_siblings.py` pins the step from the
005930 tree to a sibling and boots each sibling. The three tenants share the KIS
모의투자 stock account and its app key but never a custody root — read the siblings'
`README.md` for what that sharing does and does not cost.

### 주식 트리는 종목 목록에서 렌더된다 — 종목 추가 = 목록 한 줄

세 주식 트리는 손으로 베낀 사본이 **아니다**: 전부 `config/tos_stock_tenants/TENANTS.yaml`
의 종목 목록에서 렌더된 결과이고, 기본 트리는 카나리아 `cp3-setup-d-stock-005930` **자체**다
(네 번째 사본은 없다 — 계획 `docs/plans/2026-11-27-tos-p4-position-fields-plan.md` §4 S6).

```bash
python scripts/tos/render_stock_tenant_trees.py           # 커밋본 == 렌더 결과인가 (게이트)
python scripts/tos/render_stock_tenant_trees.py --write    # 목록·레이어를 고친 뒤 다시 쓴다
```

- **종목 치환.** 종목·종목명·전략 파일 리터럴은 목록의 `base.occurrences` 가 적은 파일에서
  적힌 횟수만큼 바뀐다. 기본 트리의 **다른** 파일에 그 리터럴이 하나라도 생기면 렌더가
  거부한다 — 짧은 표가 주장이 아니라 실측인 이유다.
- **역할 차이는 레이어로 선언한다.** `config/tos_stock_tenants/layers/<레이어>/` 의 파일은
  같은 이름의 기본 파일을 통째로 덮고, `LAYER.yaml::patches` 는 앵커된 한 줄을 바꾼다(앵커는
  정확히 1회 맞아야 한다 — 엔진은 `scripts/tos/render_paper_config.py::apply_rules` 하나다).
  레이어 안에서 `{{SYMBOL}}`·`{{SYMBOL_NAME}}` 은 그 tenant 의 값이고, 그냥 적힌 `005930` 은
  카나리아를 가리키는 말이므로 그대로 남는다.
- **종목 하나에만 참인 것은 per-tenant 레이어로 선언한다.** 목록 줄의 선택 키
  `layers: ["tenant-<종목>"]` 가 역할 레이어 **뒤에** 덮는다. 역할 레이어는 그 역할을 받는
  모든 종목에 참이어야 하므로, 한 tenant 의 결정 계약 세대 이력처럼 종목 하나에만 해당하는
  문장은 거기 둔다.

| 레이어 | 통째로 덮는 파일 (이유) | 패치 (앵커 한 줄) |
| --- | --- | --- |
| `derived` | — | `venue_constraint_policy.yaml` 다섯 자리 — 머리말의 유래 3 줄 · 승인 줄 · 발효일 |
| `experiment-a` | `README.md`(역할 산문) · `strategy_bindings.yaml` · `strategies/setup_d_long.strategy.yaml`(R5·R6 와 FLAT 가드) | `engine.yaml` 스텝 수 주석 · `marketfeed.yaml::position_context` 블록 |
| `experiment-b` | `README.md` · `fields.yaml`(다른 지표 집합) · `critical_input_policy.yaml`(그 집합의 신선도 선언) · `strategy_bindings.yaml` · `strategies/rsi_wr_reversion_long.strategy.yaml`(R4·R5 와 FLAT 가드) | `engine.yaml` 스텝 수 주석 · `marketfeed.yaml::position_context` 블록 |
| `tenant-000660` (per-tenant) | — | `README.md` · `strategy_bindings.yaml` 의 generation 이력 문장 — 000660 에만 참이다 |

- **게이트:** `tests/tools/test_tos_stock_tenant_render.py` (필수 체크 `tos-firewall`, 경로
  게이팅 없음). 생성물을 손으로 고친 PR 과 목록·레이어만 고치고 다시 렌더하지 않은 PR 이
  **양쪽 다** red 다. `README.md` 만 고친 PR 도 걸린다 — 레거시 `test` 워크플로는 `**.md` 를
  무시하므로 이 배터리가 그 구멍을 메운다.
- **트리 하나로 끝이 아니다.** 종목 하나에는 러너 목록
  (`tools/tos_cp3/runners/cp3_tenant_daily.sh::STOCK_SYMBOLS`) · 시세 생산자 설정
  (`config/tos_probes/cp3-live-producer-stock-<종목>.yaml`) · 계약 스펙
  (`config/execution.yaml::stock_contract_spec` 의 `krx_stock_<종목>` 블록 — 생산자가
  `symbol_prefix` 로 찾는다) · 결정 세대 (`decision_generations.yaml`) · cron 설치가 함께
  필요하다. 한 줄이 된 것은 **트리**다. 러너 목록과 이 목록이 같은 집합인지는 위 테스트가
  보고, 생산자 설정과 계약 스펙은
  `tos/runtime/tests/compose/test_tenant_tree_stock_siblings.py` 의
  `test_a_sibling_tree_names_its_own_symbol_everywhere_it_matters` ·
  `test_a_sibling_has_a_contract_spec_the_producer_can_resolve` 가 요구한다.
- ⚠ **생성물은 손으로 고치지 않는다** — 바이트 동일 게이트가 red 다. 역할 레이어의 산문이
  새 종목에 맞지 않으면 그 문장을 역할 레이어에서 일반형으로 바꾸고, 종목별 문장은
  **per-tenant 레이어**(`layers: ["tenant-<종목>"]`)의 앵커 패치로 되돌린다 —
  `layers/tenant-000660/LAYER.yaml` 이 그 예다.

`decision_generations.yaml` sits beside the trees rather than inside one. It is not an
approved value file: it pins each persistent-leaf tenant's **parsed** decision contract
(rules, decision bindings, and `engine.yaml`'s two bounds) to a committed generation token,
so changing any of those goes red in CI until the PR bumps the token — the act that says the
durable data leaf must be re-genesis'd before the change deploys (`docs/runbooks/
tos-paper-boot.md` §7.2-f). It exists because PR #1056 changed the stock tree's rules under a
continuing leaf and the 2026-11-12 session was refused at boot with `EngineReplayDiverged`,
1075 of 1075 events, leaving that leaf permanently un-bootable. Guard:
`tos/runtime/tests/compose/test_tenant_decision_generation.py`.

Adding a tenant tree changes NO digest the resident session re-derives —
`release.yaml::expected_code_digest` folds `*.py` bytes under the two installed
package roots only, and each policy's `canonical_digest` is computed from its
own typed content.

Every file here carries a header comment naming its approval provenance
(which plan/decision approved the value, and the date) — never add a value
here without that citation; an un-cited value belongs in an `.example.yaml`
until it is actually approved.

**The `file:line` citations in those headers are a measurement, not a
guarantee.** Every one in the 18 files adopted 2026-09-23 was re-measured
against main `4d6bffc9` at adoption time (the 2026-09-17 inventory's own
numbers had already drifted by 2-18 lines for six loaders). They drift again
whenever the runtime source moves; read the function name next to the number,
and re-measure rather than trusting a stale line.

**Adopted here as of W-A / A-2 (2026-09-23) — 24 files.** The original 6
(`calendar.yaml`, `risk.yaml`, `aggregate_risk_policy.yaml`,
`action_flow_policy.yaml`, `venue_constraint_policy.yaml`,
`order_construction_policy.yaml`) plus the 18 the value proposal
(`docs/plans/2026-09-18-tos-config-value-proposal.md`, approved by the
operator 2026-09-18 and confirmed as-proposed 2026-09-23) supplied values for:

| adopted | files |
| --- | --- |
| 2026-09-12 | `calendar.yaml` |
| 2026-09-16 | `risk.yaml` · `aggregate_risk_policy.yaml` · `action_flow_policy.yaml` · `venue_constraint_policy.yaml` · `order_construction_policy.yaml` |
| 2026-09-23 (W-A / A-2) | `time.yaml` · `authority.yaml` · `release.yaml` · `currentness.yaml` · `currentness_dimensions.yaml` · `risk_attestations.yaml` · `egress_coordinates.yaml` · `broker_scopes.yaml` · `engine.yaml` · `engine_driver.yaml` · `coordinator_preconditions.yaml` · `finality.yaml` · `safety_envelope.yaml` · `safety_profile.yaml` · `safety_activation.yaml` · `safety_deviations.yaml` · `safety_incidents.yaml` · `monitor_coverage.yaml` |

**Adopted is not the same as loadable.** Every one of the 18 carries the
proposal §0 sentence in its own header — *this is a first-boot profile, not
an operational safety posture* — and **two** of them still keep a named-TBD
leaf the proposal's §6 "확인 불가 · 미확정" list refused to invent:

| file | leaf(s) still named-TBD | why |
| --- | --- | --- |
| `finality.yaml` | `value_date` · `source_revision` · `proof_recipe_id` | §6 1·2항 — no recommended value exists (the two that have a prior recommendation are grade **M**, "개발 측 값 제안 없음"; the third, `value_date`, has a grade-B recommendation whose basis is the KRX **stock** settlement date, which does not fit this deployment's `SYNTHETIC_FUTURES_ORDER` scope) |
| `safety_activation.yaml` | `members` | §3 [D] — derived from `print-policy-digests`, which refuses on the 2026-09-16 policies' operator-fill `scope.accounts` |

> **2026-09-23 update (W-A / A-5).** `finality.yaml`'s row shrank to
> `source_revision` alone (the other two were filled — see the boot-proof
> fixture paragraph below). `safety_activation.yaml::members` stays `null`
> here for a second, stronger reason than the one above: the deployment
> coordinates go INTO each `canonical_digest`, so the derived value is
> host-specific and cannot be committed at all. The render script derives it
> into the off-repo copy.

Two more that the first cut of this list counted as named-TBD were **filled
on 2026-09-23** under the operator's "추천 값이 있으면 활용" answer, from the
earlier value table `docs/plans/2026-09-12-tos-operator-value-proposals.md`:
`currentness.yaml::required_dimensions` (§2, the 21-member mandated floor)
and `monitor_coverage.yaml::bounds` (§4, 60000 / `[TRUSTED]` / 100, grade C).

Those two now load cleanly. The two files in the table above
(`finality.yaml`, `safety_activation.yaml`) still refuse, by design;
`tos/runtime/tests/compose/test_deploy_approved_values.py` pins each refusal
**by key name**, so filling one later is a deliberate act — and
`tos/runtime/tests/compose/_loader_probe.py` (runnable directly) prints the
whole PASS/REFUSE partition. Nothing pins the partition's SHAPE any more: the
test that recorded its "N PASS / M REFUSE" count retired with the approved-value
register (operator decision 2026-12-03), so the probe is a reading tool, not a
gate.

**Boot-proof fixtures adopted 2026-09-23 (W-A / A-5, operator choice (가)** —
`docs/plans/2026-09-23-tos-paper-coordinates-and-first-boot-design.md` §3**).**
The four names this paragraph used to list as "still NOT adopted" now exist
here — `construction.yaml`, `strategies/bootproof_band.strategy.yaml`,
`marketfeed.yaml`, `critical_input_policy.yaml` — but they are **not approved
values**. Each carries, instead of the proposal §0 sentence, the fixture
sentence 「부팅 증명 픽스처 — 거래 전략 아님 · 대칭은 전략 제안 경로 착지 후 ·
운영자 선택 (가) 2026-09-23」. The value proposal tabulates no row for any of
them; they exist only to prove `run` boots and consumes a tick under the
`SYNTHETIC_FUTURES_ORDER` scope (no broker reach, zero real orders), and the
committed direction is LONG **only** because the current design can express
one direction per composition — `scope.action_classes` still authorizes both,
and the SHORT arm is produced by `scripts/tos/render_paper_config.py
--direction SHORT`, never by a second committed copy.

**Deployment coordinates are still never committed here.** The account and
the front-month contract code stay named-TBD in every file that carries them,
and `scripts/tos/render_paper_config.py` byte-copies this directory into an
**off-repo** directory and fills only those slots (design §2; runbook
`docs/runbooks/tos-paper-boot.md`). Every coordinate slot uses the SAME
named-TBD token `"TBD"`, and every one of them is refused by its own loader —
`tos/runtime/tests/compose/test_deploy_approved_values.py::test_unrendered_fixtures_refuse_through_their_own_loaders_naming_the_key`
drives the three loaders and each names its own key. What keeps an individual
slot a placeholder is the render guard, not a pinned value: a slot whose
`"TBD"` line is gone no longer matches its `RENDER.yaml` anchor, which
`tests/unit/scripts/test_render_paper_config.py` (and, for the tenant trees,
`test_render_tenant_trees.py`) refuses. Measured 2026-12-03 by filling each
slot with a plausible real value.

> **Correction (2026-09-24, review-797 HIGH-1).** The first cut of this
> paragraph claimed "the placeholder FORM differs per loader:
> `compose/_marketfeed_wiring.py`'s `_require_str` refuses `null` but **not**
> the string `"TBD"` (measured)". **That was false** — it was read off a
> message string, never measured by loading a file. `_require_str`
> (`_marketfeed_wiring.py:194-204`) calls `reject_named_tbd` at `:200-202`, and
> `_require_instruments` does the same per entry at `:228-232`; re-measured,
> all three marketfeed coordinate slots refuse `null`, `""` **and** `"TBD"`.
> That mechanical block landed in `d2a36d22` ("close the named-TBD bypass class
> mechanically, not by list", W-A A-0 round 2), an ancestor of `main`. Anyone
> who read the old sentence would have concluded that a named-TBD bypass was
> still open in that loader, or that leaving one open elsewhere was acceptable.
> `marketfeed.yaml`'s slots are now `"TBD"` like every other fixture file.

Also filled 2026-09-23: `finality.yaml::value_date` (`T+1`, operator decision 3
— 선물 일일정산, **not** the 2026-09-12 `T+2` whose basis is the KRX *stock*
settlement date) and `finality.yaml::proof_recipe_id` (an opaque boot-proof
token that asserts the ABSENCE of an approved recipe — ADR-002-030 §29 Q3 is
still an open question naming none), plus
`order_construction_policy.yaml`'s `admitted_quantity_bases` (`["RISK"]`, the
deployed strategy file's own basis — the condition sizing proposal §4 ② was
waiting for) and its `DIRECTION` axis (`LONG`). `finality.yaml::source_revision`
stays `null`: it is the deploy SHA, which a commit cannot contain, so the
render writes it.

**The risk unit may be read from a field instead of authored (P4 S5,
`docs/plans/2026-11-27-tos-p4-position-fields-plan.md` §2 D6).** A tree's
`order_construction_policy.yaml::_runtime.construction.sizing` declares
**exactly one** of `per_unit_risk` (a fixed integer, what every shipped tree
uses today — `1`, with `risk_budget: 1`, so the quantity is one share) and
`per_unit_risk_field_key` (the name of one admitted Critical Input field). Both
in one block is refused at load, and so is a blank or still-`TBD` key; the key
being absent is the fixed form and changes nothing. When the key is set, the
kernel reads that field off the **same** `ContextValueView` the decision was
made on — the identical discipline `construction.yaml::price_field_key` uses for
the limit price: exactly one admitted value, exactly an `int`, strictly
positive, or the derivation is DENIED with its own reason
(`egressgw/construction.py::resolve_field_per_unit_risk`). Quantity stays
`risk_budget / per_unit_risk` floored to the authored lot, and a result outside
the envelope or the venue bound is still **denied, never clamped** — so a lower
bound on the risk unit (`max(k * ATR, floor)`) belongs in the tenant's
`fields.yaml`, which `tos-field-catalog/1` already expresses with `ratio_z` /
`abs` / `const` plus the `publish` scale (no catalog op was added; the worked
expression is in `tests/unit/indicators/fields/test_catalog_ops.py`). A FLAT
close is unaffected: it is sized from the proven held position, so a missing
risk-unit field can never refuse an exit. No shipped tree sets the key.

**Operator decisions of 2026-09-23 closed two of the three blockers** the
first cut recorded. The boot label is **`paper`** (the value the venue/OCP
policies already declare; `critical_input_policy.yaml::environment` now matches
it), and the Hard Safety Envelope governs
`INSTRUMENT::LONG_SHORT_DELTA_DIRECTIONAL` with **`envelope_max = 1` contract**
— the bound `aggregate_risk_policy.yaml:74` had been asking for all along, equal
to that policy's own approved effective limit. `safety_envelope.yaml` and
`safety_profile.yaml` carry it as an **approved safety value**, not a fixture
(the profile must declare it too: `spg/predicates.py:278-283` refuses a profile
that omits an envelope-declared dimension, and `:274-277` refuses an empty
envelope outright — so the previous "both empty" state could not pass either).

**What still blocks a `run` boot (measured 2026-09-24, named in
`docs/runbooks/tos-paper-boot-history.md` §5):** a canonical digest is **not
reproducible across processes** whenever a covered field is a set —
`covered_content()`'s `model_dump(mode="json", …)` emits set-iteration order and
the canonicalizer treats a sequence as order-significant. Measured over the
kernel: **120** models declare `_COVERED_FIELDS`, **19** carry a set in covered
content, **6 of those already sort** via a `covered_content()` override (the
`cur`/`wdr`/`sir`/`rlp` families — `tos/src/tos/cur/records.py:44-49` states the
reason verbatim), and **13 do not**. `VenueConstraintPolicy` is the only one of
the 13 this deployment digests today, which is why it is the one that breaks the
"run `print-policy-digests`, copy the digests into
`safety_activation.yaml::members`" procedure visibly. ⚠ `CurrentnessPolicy
.required_dimensions` (adopted here since PR #794) *looks* affected by type but
is in the sorting six — measured stable; a static type scan over-reports, the
override is what decides.

This directory is consumed today by the compose e2e test suite
(`tos/runtime/tests/compose/test_deploy_config.py`,
`test_deploy_policies.py`, `test_deploy_risk_policies.py`,
`test_deploy_approved_values.py`) **and, as of the TOS
`run` 구동 아크 wave (main `ae3c967c`), by the CLI's `run` entrypoint itself.**
`run` now actually composes and drives: `cli.py`'s `main()` dispatches to
`_run_dispatch.dispatch_run` (`compose/cli.py:801-802`), which loads
`construction.yaml` from `--config-dir` fail-closed, calls
`compose_paper_runtime` with it, refuses with a non-zero exit when
`composed.marketfeed is None` (no tick source wired), and otherwise drives
`composed.marketfeed.run_forever` until `SIGINT`/`SIGTERM` stops it
(`compose/_run_dispatch.py`). **That is the code path, not a deployment** —
composing still needs every approved value this directory exists to hold.

**W1 lane D inventory (2026-09-17,
`docs/plans/2026-09-17-tos-deployment-instance-inventory.md`, measured
against main `ae3c967c`)** measured the full gap between "6 files approved
here" and "`run` actually boots a deployment". **Its counts are fixed at that
measurement point and are NOT rewritten by the 2026-09-23 adoption above** —
read "6 approved / 24 example-only / 19 boot-blocking" as the 2026-09-17
state, then apply the adoption table at the top of this file:
`compose_paper_runtime` reads
exactly 30 fixed config-dir file names (plus the `strategies/` directory),
of which these 6 are approved and 24 exist only as
`tos/runtime/config/*.example.yaml`. Of those 24 unapproved names, 19
actually block boot (the loader is called unconditionally and raises on a
missing file) and 5 are genuine opt-in features that boot cleanly without
them at the `compose_paper_runtime` level (`strategy_bindings.yaml`,
`marketfeed.yaml` + `critical_input_policy.yaml` together, `nontrade.yaml`,
`kis_mock_transport.yaml` — the last only matters for `--transport
kis-mock`, not the default synthetic transport). One of those five,
`nontrade.yaml`, no longer exists at all: S2-c deleted the nontrade kernel
and runtime packages on 2026-11-13
(`docs/plans/2026-11-13-tos-code-halving-plan.md`), so
`compose_paper_runtime` now reads 29 fixed names, not 30. The 2026-09-17
counts above are left as measured, per this section's own rule. Two of
those five —
`marketfeed.yaml` + `critical_input_policy.yaml` — are opt-in at the
`compose_paper_runtime` level but de facto required to run `run` at all,
since `dispatch_run` itself refuses when they leave `composed.marketfeed`
`None`. A 31st name, `construction.yaml`, sits outside
`compose_paper_runtime`'s own 30 (that function takes `construction` as a
caller-supplied argument, never loading a file for it itself) but is
required by the `run` CLI specifically, and — like the other 24 — exists
only as an all-`null` example, with no approved instance in this directory
yet. The inventory's per-file table names, for every file, its loader
(function + file:line), whether it blocks boot or is optional at which
layer (with the file:line proving it), and what KIND of decision its value
needs (measured value / operator policy judgment / derived digest /
external approval document) — never inventing the value itself. Two more
names (`backtest_calibration.yaml`, `evidence_retention.yaml`) ship an
example file but have zero call sites anywhere under `compose/*.py` — they
are orphaned relative to boot, not blocking and not optional-features
either. Read that document before authoring any new `.yaml` here — it is
the current, measured map of what still blocks a real boot, and it records
which main commit it was measured against (`ae3c967c`) so a reader knows
what it does and does not cover: `kis_witness.yaml` (W3, PR #726) landed on
main after that measurement point and is not covered, and `kis_quote.yaml`
(W2, PR #727) is still unmerged and is not covered either — neither gets a
row until the whole table is re-measured against a new commit.

Two more governed files belong here once the operator adopts their values
(TOS venue constraint service plan, `docs/plans/2026-09-15-tos-venue-constraint-service-plan.md`
§6 ②, and spec decision `tos-spec/src/decision-records/DR-0002-*.md` §2.1):
`venue_constraint_policy.yaml` and `order_construction_policy.yaml`. Each is an
INSTANCE of the corresponding tos-spec template
(`tos-spec/src/part-1-foundation/verification/VENUE-CONSTRAINT-POLICY-template.yaml`,
`ORDER-CONSTRUCTION-POLICY-template.yaml`) — every template key present,
`status: ISSUED`, kernel-typed content under `_model_view`, runtime-only facts
under `_runtime` — and is active only when `safety_activation.yaml`'s `members:`
list names its exact `policy_id`/`policy_generation`/`canonical_digest`
(`tos-runtime print-policy-digests --config-dir <dir>` prints those digests;
the operator copies them by hand, the same way `release.yaml` digests are
filled). A numeric shape bound with no source stays `null` — never an
invented value — and the runtime then sends nothing: a null `max_quantity`
already denies at step 2 (incomplete venue quantity constraint) and a null
price band makes the kernel's order-shape admissibility `UNKNOWN`. The adopted
`paper/` instances (2026-09-16, plan §6 ②) ship exactly so, with
`scope.accounts`/`scope.instruments` left `TBD` for the operator to fill
(the loader refuses `TBD`); `tos/runtime/tests/compose/test_deploy_policies.py`
pins both the refusal and the fail-closed boot.

The risk state service wave (`docs/plans/2026-09-16-tos-risk-state-service-plan.md`,
DR-0003) adds three more governed files the compose root loads the same way:
`aggregate_risk_policy.yaml` and `action_flow_policy.yaml` (INSTANCES of
`AGGREGATE-RISK-POLICY-template.yaml` / `ACTION-FLOW-POLICY-template.yaml`,
activated through `safety_activation.yaml` `members:` of kinds
`AGGREGATE_RISK_POLICY` / `ACTION_FLOW_POLICY`; `print-policy-digests` prints
all four policy digests) and `risk.yaml` (the Adverse Scenario Set and the
action amplification envelope). All three were adopted by the operator on
2026-09-16 (plan §6 ②) and live under `paper/` with `account_scope` /
`instrument_scope` left `TBD` for the operator to fill (both loaders refuse
`TBD`); `tos/runtime/tests/compose/test_deploy_risk_policies.py` pins the
values and the fail-closed boot. A paper boot without the two policy files is
refused unless the caller injects its own providers (a test seam only). The
Hard Safety Envelope this deployment boots with must govern the policy's
dimension (`INSTRUMENT::LONG_SHORT_DELTA_DIRECTIONAL`, `envelope_max ≥ 1`) —
no paper `safety_envelope.yaml` is committed yet. Step 7 (action flow) can
GRANT since the action-flow observation wave
(`docs/plans/2026-09-16-tos-action-flow-observation-plan.md`): both
amplification axes are observed from durable evidence (kernel `DUPLICATE`
result dispositions; recovery-marker episodes, with the under-count limit
disclosed as `replays_definition`).
