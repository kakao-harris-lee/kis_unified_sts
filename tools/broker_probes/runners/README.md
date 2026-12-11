# Probe runners

Tracked runner **templates**. A template carries the guards and the call
shape; every instance value (symbol, times, window, pacing, credential file,
expected fingerprints) comes from the environment and has **no default**, so
an unset variable aborts the run instead of quietly inheriting somebody else's
trial.

They are tracked because the untracked ones cost measurements twice. The
2026-09-30 P-CA runner lived only in `~/.config/kis-probes/` and deleted
itself after its first run, so attempts 3 and 4 went out through a hand-made
copy and the review could not establish afterwards which script had actually
run (`docs/plans/2026-09-30-probe-transient-error-policy-plan.md` §2.2). The
2026-09-28 P-8 runner is simply gone, and the only surviving record of what it
decided is one line transcribed into the campaign README — a line that called
a `ConnectionError` a broker rejection and cancelled three of five trials
(§7.15). Both of those probes were retired on 2026-12-11; `run_p_sc.sh` is the
one template left.

`_common.sh` holds the guards the template uses: clean/detached/ancestor
checkout, required-env checking, the interpreter and module-provenance proof,
the `POLICY_VERSION` handshake, and the credential-file rule. It is sourced,
not executed. Nothing in it reads a `PSC_*` variable — every instance value
arrives as an argument, including the NAME of the variable a message should
cite — so a second runner could not read this one's environment, and a test
pins that property.

## The credential file

`PSC_CREDENTIAL_FILE` is read two ways:

- **Relative** (the documented case, `.env.mock`): resolved against the
  worktree. The name must be one `git check-ignore` accepts, and the runner
  refuses otherwise **before writing anything** — this repository ignores
  exact names (`.env`, `.env.mock`, `.env.real`, `.env.paper`, `.env.live`,
  `.env.production`, `.env.local`, `.env.*.local`), **not** a `.env.*` glob,
  so a name like `.env.mock.bak-20260915` would land a filled credential file
  where `git add -A` stages it. A freshly added worktree carries none of these
  files, so the runner copies it in from the **primary checkout** — located from the first entry of `git worktree list --porcelain`,
  never a hardcoded path, so it keeps working when the checkout moves. The copy
  is `install -m 600`, one log line names the source and destination **paths
  only**, and the run refuses when the file is in neither checkout, naming
  both. The copy persists; `.env.*` is gitignored, so it does not make the
  worktree dirty for the next run's clean-checkout guard.
- **Absolute** (e.g. the 2026-09-15 credential backup under `~/.config`): used
  exactly as given, never copied anywhere.

`PSC_EXPECT_ACCOUNT_FP` is what `tools/broker_probes/common.py::account_fingerprint`
prints for the account number in `PSC_CREDENTIAL_FILE`; `PSC_EXPECT_KEY_FP` is
`printf '%s' "$KIS_STOCK_APP_KEY" | sha256sum | cut -c1-12`. Both are checked
before the probe starts, because the 2026-09-23 `INVALID_CHECK_ACNO` outage was
a key paired with the wrong account, not a propagation delay.

## `run_p_sc.sh` — P-SC stock cancel row shape (#948 step 1)

Checkout, interpreter, credential and `POLICY_VERSION` guards are the shared
ones in `_common.sh`. Two things are its own.

**It runs the probe once, not a series.** P-SC's two trials are internal and
the probe sequences them: trial B spends a fill on top of trial A, and whether
to continue is a reading of trial A's own stop — not something a shell loop
should re-derive.

**It carries no limit.** Pacing, the order-call budget, the quantity cap, the
session window and the observation length all live in
`config/broker_probes/stock_cancel_probe.yaml`. `PSC_CONFIG` points at a
different FILE; there is no `PSC_PACE_S`, no `PSC_QUANTITY`, and a test pins
that there never is — a runner variable for one of those values would be a
second source for it, which is the defect this file's header is about.

```bash
# 1. a throwaway detached worktree on merged code
git -C /home/deploy/project/kis_unified_sts fetch -q origin
git -C /home/deploy/project/kis_unified_sts worktree add --detach \
    /home/deploy/.local/state/kis/wt-p-sc origin/main

# 2. the interpreter — the MAIN checkout's venv (a fresh worktree has no .venv,
#    and installing one into it is not allowed). The runner exports PYTHONPATH
#    itself and then PROVES the tools.broker_probes it loads is the worktree's.
export PSC_PYTHON=/home/deploy/project/kis_unified_sts/.venv/bin/python

# 3. the instance
export PSC_LOG=~/.config/kis-probes/p-sc-20261102.log
export PSC_CREDENTIAL_FILE=.env.mock   # relative -> this worktree, copied in if absent
                                       # absolute -> used as given, never copied
export PSC_SYMBOL=005930
export PSC_TRIAL=both                  # both | a (resting cancel) | b (partial attempt)
export PSC_EXPECT_KEY_FP=<sha256(STOCK app key)[:12]>
export PSC_EXPECT_ACCOUNT_FP=<account_fingerprint(STOCK account no)>
export PSC_TOKEN_CACHE=~/.config/kis-probes/p-sc-20261102-token-cache
export PSC_EVIDENCE_DIR=/path/to/evidence/<campaign>
export PSC_NOTE="P-SC trial 1: ..."

# optional
export PSC_CONFIG=config/broker_probes/stock_cancel_probe.yaml  # a different FILE, not a value
export PSC_ALLOW_SHARED_CHECKOUT=1     # skip the checkout guards, logged (#793)
export PSC_CRON_MARK=run-p-sc-20261102 # remove this one crontab line when done

# 4. run it from the worktree's own copy
/home/deploy/.local/state/kis/wt-p-sc/tools/broker_probes/runners/run_p_sc.sh
```

**STOCK keys, not futures.** And note that this repo's PAPER stack exports
`KIS_STOCK_MARKET=real`, because stock quotes need the real key — so sourcing
the paper `.env` here instead of `.env.mock` would hand the probe a REAL app
key while every host assertion still passed. The probe refuses that itself
before its first socket (`assert_mock_only_env`); the fingerprint check is the
second, independent answer to the same question, and the one that catches a key
paired with the wrong account (the 2026-09-23 `INVALID_CHECK_ACNO` outage).

### The three anchored lines

The probe prints exactly one of each, on every path it can leave by, and the
runner reads only those:

```
PSC_STOP=<none | dry_run | rejected | rate_limited | order_state_unknown
        | query_unanswered | cancel_not_confirmed | cancel_not_sendable
        | probe_error>
PSC_CANCEL_SHAPE=<ORIGINAL_ROW_FLAGGED | SEPARATE_ROW_WITH_ORGN_ODNO | BOTH
                | NEITHER_OBSERVED | UNDETERMINED>
PSC_FLAT_AT_END=<yes | no | unknown>
```

| token | what it means for the slot |
| --- | --- |
| `PSC_STOP=none` + a shape of `ORIGINAL_ROW_FLAGGED` / `SEPARATE_ROW_WITH_ORGN_ODNO` / `BOTH` | measured — this is the answer #948 step 2 needs |
| `PSC_STOP=none` + `NEITHER_OBSERVED` | **also measured**, and consequential: the surface answered and marked the cancel in neither place. Read the artifact before designing a non-execution proof around either |
| `PSC_STOP=none` + `UNDETERMINED` | nothing was established. **Not** "the cancel does not show up" |
| `rejected` / `rate_limited` | the broker refused a submit **or the cancel**, or our call rate did. No retry. A rejected cancel means trial A's order is still working, which is why no further order was placed |
| `cancel_not_confirmed` | the cancel was ACCEPTED and the order was never seen to stop working. The shape verdict may still be a valid measurement — that is a different question; read `measurements.trial_a.cancel_confirmed.reason` |
| `cancel_not_sendable` | the accept response carried no `KRX_FWDG_ORD_ORGNO`, so no cancel could be BUILT. An order is resting that this harness cannot cancel — settle it by hand. Itself a finding about the accept response |
| `probe_error` | a precondition or a lost GET ended the trials after an order had been accepted. The artifact **was** written, with whatever had been measured plus the error (`measurements.aborted_after_first_order`, `errors[]`) |
| `order_state_unknown` | an order POST was lost in transport. It is NOT resent (duplicate-order hazard) — read `measurements.cleanup` and check the account by hand |
| `PSC_FLAT_AT_END` ≠ `yes` | settle the account by hand BEFORE scheduling P-SC again, whatever the shape verdict was |

A non-zero exit is believed before any token: the probe can print a clean
verdict and still die writing the artifact (`run.py` rc 5), and a
`SafetyViolation` (rc 3) leaves no artifact at all.

### Reading the artifact

The full order — which measurement to read first, and which pairs of values
must not be collapsed — is **runbook §5.10 "아티팩트 읽는 법"**
(`docs/runbooks/kis-capability-probes.md`). The short version: check
`measurements.mock_only_env_gate.verdict` and `measurements.flat_start.verdict`
before trusting anything else, read `measurements.trial_a.cancel_shape.shape`
for the finding, and read `measurements.cleanup.status` for the account.

### Notes

- **Mock-only is enforced in code, not here.** Every call goes through
  `assert_mock_host()`, every `/trading/` call through
  `assert_mock_trading_tr()`, and the probe refuses a REAL-named environment
  before the first socket. A bash guard would only be a second, weaker copy.
- The account must be **flat at start** and the probe must be able to PROVE it:
  a capped balance walk, a refusal, a throttle or a full page are each
  refusals, not passes.
- The script **never deletes itself**. `PSC_CRON_MARK` removes only the one
  matching `crontab -l` line, and only after the probe has actually run.
- Exit status: 0 when the slot completed, non-zero when it stopped.
- Cron: set `CRON_TZ=Asia/Seoul`, and give the entry an absolute path plus the
  `PSC_*` exports, `PSC_PYTHON` included (a cron shell inherits almost nothing).
