# CLAUDE.md — KIS Unified STS

Current operational rules for coding agents. Keep this file focused on active
constraints; use the linked docs for status, procedures, and design rationale.

## Non-Negotiable Rules

- Configuration-driven: thresholds, symbols, risk values, ports, schedules, and
  feature gates belong in YAML/env/config, not hardcoded branches.
- Reuse shared behavior in `shared/`, subject to the TOS import boundary below.
- Redis is not in use (removed 2026-12-26, operator decision). If it is
  reintroduced, use DB 1 and the TTL rule: operational default 24h, accumulation
  snapshots 48h, exceptions justified beside the YAML value, and freshness checks
  reading that same config value rather than a separate hardcoded bound.
- Trading/session logic and cron are KST-native. Convert timestamps to KST
  before market-hours comparisons.
- Never commit credentials, `.kis_token_*`, or filled `.env` files. Use env vars
  and `${VAR}` references in YAML.
- Stock swing exits are signal-driven; no blanket EOD liquidation. Three-stage
  exits remain stock-only unless a design explicitly generalizes them.
- Preserve futures LONG/SHORT symmetry; direction follows `signal_direction`.
- **Never fund the real futures account or emit real futures orders.** This
  permanently blocks P-R5 stage 2 and every other real-futures order path.
  A zero-deposit preflight ABORT is terminal, not pending funding. Do not propose,
  script, or require margin deposits. Real-account GET-only reads are allowed;
  measurements needing real fills use the mock-derived bound.
- Do not reintroduce legacy trading runtimes, the strategy registry, ML/RL/TFT
  paths (`sts rl`, `sts tft`, `shared/ml/{rl,tft}`, RLMPPO), or their profiles.
  Futures strategy work uses LLM market context plus explicit indicator or
  strategy-native rules, subject to the current development gates.

## Architecture And Scope

Official names and contracts: [system context](docs/architecture/tos-system-context.md)
and [public interfaces](docs/architecture/tos-public-interfaces.md).

| Path | Responsibility |
| --- | --- |
| `tos/` | TOS Kernel; separate distribution and hermetic tests |
| `tos/runtime/` (`tos_runtime`) | Application Runtime + Infrastructure Adapters; separate distribution |
| `tools/tos_*`, `tools/tos_cp3/` | TOS tooling and CP-3 field production |
| `services/dashboard/` | Read-only Control Plane API (BFF): `/api/tos/*`, `/health`, OpenAPI docs |
| `strategy-builder-ui/` | Product / Operator UI: `/tos`, `/` redirect, `/api` proxy |
| `config/tos_runtime/` | Tenant Content: DSL, profiles, governed config; no execution authority |
| `shared/` | Producer support, KIS auth, indicators, config, storage, risk, LLM analysis |
| `tools/broker_probes/` | KIS capability probes; futures orders interlocked by `config/futures_live.yaml` |
| `cli/main.py`, `scripts/` | `sts tos` CLI, tenant rendering, paper/tenant render scripts |

- **TOS work starts with [tos/CLAUDE.md](tos/CLAUDE.md).** Keep searches and
  edits within its working set unless the task explicitly expands scope.
- The kernel may import only four shared commons: `shared.models`, `.indicators`,
  `.exceptions`, `.determinism`. Runtime imports of
  `shared.*` are forbidden. Outside `tos/`, import neither `tos` nor `tos_runtime`;
  product integration uses serialized process boundaries. The runtime may import
  the kernel; the reverse is forbidden. AST and import-linter gates enforce the
  [boundary contract](docs/plans/2026-07-20-tos-boundary-and-import-firewall-design.md).
- Do not relocate `tos/` as a side effect; repo separation is deferred to the
  live gate. Package dependencies and detailed boundary rules live in
  `tos/CLAUDE.md`.
- CP-3 sessions are paper/synthetic except KIS **MOCK** stock tenants. Every
  CP-3 producer — live and replay — evaluates the tenant's declarative
  `fields.yaml`, which is the only source of a field's value. The legacy Setup D
  witness, its strategy YAML and the offline dataset producer retired in Y2 of
  the [YAML-native plan](docs/plans/2026-12-12-tos-yaml-native-futures-strategy-plan.md);
  there is no witness to preserve and no strategy file on the producer import
  path. `tools/tos_cp3/fields_equivalence.py` now checks a recorded session's
  published journal against re-running that tenant's declaration.
- Every futures order probe must call
  `tools/broker_probes/common.py::assert_no_live_futures_config`, refusing when
  `config/futures_live.yaml::enabled` is true. That interlock does not replace
  the permanent real-futures order prohibition above.
- Runtime stores belong to `tos_runtime`; historical bars use Parquet/DuckDB via
  `shared/storage/market_data_store.py`. ClickHouse is not an active dependency;
  do not add direct usage. Replay is not a separate backtest engine: it evaluates
  the tenant `fields.yaml` on the same path as live. A new backtest path must use
  `LookaheadGuard` and keep indicator inputs bounded by the current context
  timestamp.

## Web Entry

- Caddy is the only host-published web entry: `DASHBOARD_HOST_PORT` defaults to
  5081 and maps to internal `:5080`. `dashboard:8001` and
  `strategy-builder-ui:3100` stay private. See [port policy](docs/ports.md).
- New API routes belong in `services/dashboard/`. Do not restore `services/api`
  or host `:8000`; host 3000 belongs to another project.

## Current Development Gates

- Operate tenant sessions on a pinned revision for a 5-trading-day window;
  promote at window boundaries. During a window, do not change the pin, tenant
  trees, leaves, session wrappers, or cron. Incident handling and any operator
  override follow the [gate rules](docs/plans/2026-12-01-tos-risk-first-gates.md).
- Follow measurement → exit safety → account risk → independent-sample research.
  New strategies, trend filters, risk-based sizing, SYNTHETIC futures sending,
  LLM order tooling, and kernel rewrites stay frozen until the applicable gates
  open. See the [risk-first plan](docs/plans/2026-11-30-tos-risk-first-realignment-plan.md).
- Claude Code coordinates the current R2 work. External implementation tasks
  must be assigned in the [R2 board](docs/plans/2026-12-01-tos-r2-parallel-board.md)
  and its linked briefs; kernel/runtime trees, session scripts, shipped tenant
  trees, and credentials are excluded. External agents do not merge.
- R2 implementation may proceed after the operating revision is pinned, in
  isolated worktrees targeting `r2/integration`. Promotion to `main` waits for
  Gate 1. Follow the board's file ownership, review, and stop conditions; do not
  loosen tests to make a task pass.
- R2 workers run targeted tests. Heavy suites/compose/golden replay run one at a
  time under the coordinator on the integration branch. No shared-venv installs
  or `git stash` in those lanes.

## Anti-Slop And Reuse

- Reuse before writing: search existing repo modules, the standard library, and
  declared dependencies first. For non-trivial generic capabilities, compare
  actively maintained open-source/GitHub libraries through their official docs;
  check license, maintenance, security, and runtime compatibility. Do not copy
  library source into the tree or build a bespoke replacement when one fits.
- KIS API facts (endpoints, TR ids, parameters, response fields, page sizes, mock
  support) come from the official examples first: query `kis-code-assistant-mcp`
  before designing, probing, or diagnosing, and put that instruction in subagent
  briefs. Measure only what the examples do not state or what 모의 answers
  differently, and record the difference beside the measurement.
- **Reuse order (operator directive 2026-12-16).** Before adding a module, helper
  family, tool, or check, answer in order and put the three answers in the PR body
  under «재사용 확인»: (1) what the official KIS examples state or show
  (`kis-code-assistant-mcp`; cite the example) — they are the contract and
  call-shape source, never a dependency: do not build on `kis_auth.py`, run
  `chk_*` scripts, or install the Trading MCP; (2) which already-declared
  dependency, then which maintained library, does the job (licence, last release,
  runtime fit, from its official docs); (3) what remains that neither provides.
  Custom code is written only for (3). Code without a production caller is
  deleted, not replaced by a library. Basis: the 2026-12-16 audit in the
  [process plan](docs/plans/2026-12-16-process-improvement-plan.md) — 61% of all
  added lines no longer exist, and 44 hand-written `_require_*` validators sat
  beside a pinned `pydantic`.
- Prefer a proven library over custom infrastructure, but do not add a dependency
  for a trivial standard-library composition. Declare direct dependencies and pin
  or lock them according to the owning package's conventions. TOS additions still
  require the design-doc approval and allowlist update in `tos/CLAUDE.md`.
- For features: write a plan naming reuse candidates, rejected alternatives, and
  the minimal new surface. Routine fixes, config edits, and docs go straight to work.
- Delete comments that merely narrate the next statement, commented-out code, and
  changelog-style commentary. Keep non-obvious business or safety rationale; use
  the existing `# SAFETY:` convention where `tools/strip_prose.py` applies.
- Inline unnecessary single-call wrappers. Keep a helper when it names a domain
  policy, isolates an external boundary, or provides a real test seam. Remove dead
  imports, variables, unreachable branches, and guards made redundant by types or
  caller contracts. At the broker boundary keep `rt_cd`/HTTP-status checks, the
  mock-only and real-futures interlocks, credential handling, fail-closed send
  decisions, and guards with a recorded incident or a measured 모의 deviation; do
  not add or keep response-shape validation for what the official KIS examples
  already guarantee (operator directive 2026-12-10).
- New validation is declared, not hand-written. A new config/YAML loader is a
  `pydantic` model on the conventions of `venue/_policy_primitives.py`
  (`extra='forbid'`); do not add `_require_*` shape checks. A record built only
  inside the kernel carries its invariants in types (`Literal`, enums,
  constrained fields); a `model_validator` belongs on records read back from a
  store or an external boundary. Existing kernel code stays frozen — this
  applies to new code.
- A new test case that differs from an existing test only by input is added with
  `pytest.mark.parametrize`; a helper two test modules need goes in the nearest
  `conftest.py`, not a second copy.
- Tests: one per behaviour at a boundary and one per fail-closed outcome. No
  configuration sweeps, wording or log-text asserts, source-text scans, or tests
  of test doubles; delete a test with the code it covers.
- Keep cleanup behavior-preserving and scoped. Do not rewrite public contracts or
  working domain logic merely to make it stylistically cleaner; run the owning
  package's existing tests and checks after editing.

## Development Discipline

- The session model authors goals, plans, specs, and roadmaps directly; no planner
  pipeline. The operator reviews plans. Codex plan critique is explicit opt-in.
- Preserve essential guard rationale as one `# SAFETY:` line beside the guard,
  naming the wrong outcome it prevents. `tools/strip_prose.py` preserves those
  comments but strips other prose in TOS/tool/test trees; shared/scripts/services/
  CLI paths are excluded. Use the same one-line form in tenant YAML.
- Stock tenant trees are generated from `config/tos_stock_tenants/TENANTS.yaml`;
  use `scripts/tos/render_stock_tenant_trees.py --write`, not manual edits.
- Replay positions are simulated, not live parity: unresolved sends and unfilled
  LIMIT orders have no live position namespace, so position guards are false.
  Keep that distinction visible in reports. `ingest-bars` is dry-run without
  `--write`; day replacement must preserve every existing minute and its values
  ([runbook §7.11](docs/runbooks/tos-paper-boot.md)).
- Public repo: use synthetic committed test fixtures; real market data stays in
  gitignored `data/` on the host.
- Run locally only the suites a change touches. The full compose and golden
  suites run in CI on every PR head, integration-branch PRs included; a local
  full run is for diagnosing a red CI job, one at a time (2026-12-16: local full
  runs duplicating green CI timed out a reviewer's run twice).
- A fix PR to `main` names its issue with `Closes #N`. After a promotion or pin
  move, close the open issues whose fix is on `main` (2026-12-16: nine fixed
  issues were still open).

## Review And Agent Use

Claude platform work uses `.claude/skills/trading-harness/skill.md`; TOS work
starts with `tos/CLAUDE.md`. Claude agent definitions and model pins live in
`.claude/agents/` and govern without call-time overrides: orchestration/review
and architecture/security audits use Opus, implementation/test/debug/frontend
and other audits use Sonnet, runner/forwarder chores use Haiku. An Opus coding
exception needs a stated reason.

- **R1 — risk grade:** state the grade and reason in the PR body. A = broker/live
  order sending, money movement, credentials/auth, risk limits, data purge, DB
  migrations; one independent Claude-side review. B = other code and documents
  recording facts an operator decision relies on; one Claude-side review.
  C = other docs, measurement/evidence records, PRs that only add tests or fix a
  flaky test without removing or weakening an assertion or changing a committed
  expected answer (golden decisions, snapshots), and mechanical follow-ups to an
  already-reviewed head (merging `main`, digest re-derivation, attribution fix)
  whose remaining content the coordinator shows byte-identical with
  `git patch-id --verbatim` (the default patch-id ignores whitespace, so a Python
  re-indent would pass); author verifies cited values, then may merge when CI is
  green. Keep review separate from authoring. The next PR of a series goes to
  the reviewer who read the previous one.
- Codex **code review** is an additional lane for A only, with operator-approved
  scope and cost. Run scoped Codex reviews explicitly through `codex-gate`;
  plan/non-code critique is also opt-in. Review only the requested diff/plan;
  a full-corpus review needs an operator decision.
  Keep the Codex plugin enabled and its automatic stop-time review disabled.
  Implementation completion, tests, or commits do not trigger Codex review.
  A Codex verdict is not a standing gate: each run, including a re-review, needs
  the operator's request for that run, and agents do not propose one.
- **R2 — one round:** fix blocking findings, turn the rest into issues, merge.
  A second round only confirms the fix of a blocking finding; never a third.
  Do not brief a reviewer to hunt for what a later review might find.
- **R3 — blocking:** only HIGH or worse naming a concrete input and wrong result
  blocks. Wording, citation line numbers, and phrasing never block.
- **R4 — plans:** at most 300 lines; split larger scopes. Operator approval,
  not a review lane. Write a plan document only when an operator decision or a
  multi-PR sequence needs one place; progress and measurements live in PR bodies
  and issues, not in new documents.
- **R5 — new controls:** a checker/control/register needs a real incident it
  would have prevented, recorded beside it; hypothetical paths are insufficient.
- **R6 — no recursive judging machinery:** completion is a few measurable
  sentences, not controls about controls.
- **R7 — measurement records:** one table of command, numbers, log path;
  log line citations are optional.
- No review verdict overrides the Non-Negotiable Rules. Reject conflicting
  findings and record why.

## Commands And Checks

Run checks appropriate to the changed scope; TOS package tests and setup are in
[tos/CLAUDE.md](tos/CLAUDE.md). Keep required CI job names `tos-gate`,
`tos-firewall`, and `ruff`; removing/renaming them leaves PRs waiting for checks.

```bash
pip install -e ".[dev]"
pytest tests/ -q
ruff check .
black --check .
mypy shared/ --ignore-missing-imports --no-error-summary
python tools/tos_firewall_check.py
python tools/tos_redigest.py --check
python tools/tos_size_budget.py --check
mypy tools/tos_*.py tools/tos_cp3 --ignore-missing-imports --explicit-package-bases
lint-imports
```

`lint-imports` requires editable root, kernel, and runtime installs as in
`.github/workflows/tos-firewall.yml`. `tos-gate` runs `tos_redigest.py --check`;
it and `tos-firewall` run on every PR, including docs-only PRs.

- Local stack: `docker compose up -d`.
- Operator CLI: `sts tos --help` (status, inspect, replay, ingest-bars, perf,
  exports). Use the runbooks for operational writes.
- Frontend: from `strategy-builder-ui/`, run `npm run dev`, `npm test`,
  `npm run build`, `npm run lint` as needed.

## Documentation

- [Project snapshot](docs/PROJECT_STATUS.md)
- [Documentation index](docs/INDEX.md) — includes access to pre-squash history
- [Plan index](docs/plans/INDEX.md)
- [Runbooks](README.md#runbooks)
- Supplemental deploy-host memory, if present:
  `/home/deploy/.claude/projects/-home-deploy-project-kis-unified-sts/memory/MEMORY.md`

Keep current rules here, status in the snapshot, procedures in runbooks, and
finished-work history out of agent instructions.
