#!/bin/bash
# CP-3 tenant — one unattended trading-day session per call, one direction each.
#
#   cp3_tenant_daily.sh <TENANT>                      # the cron call (runs the session)
#   cp3_tenant_daily.sh <TENANT> --preflight [DATE]   # read-only check for DATE (KST, default today)
#   cp3_tenant_daily.sh <TENANT> --catch-up HH:MM     # @reboot: run the day's session if the HH:MM line was missed
#   cp3_tenant_daily.sh <TENANT> --session-end-check RUN [DATE]
#                                                     # wait out that session, then run step 6c on it (#1214)
#   cp3_tenant_daily.sh --session-ref                 # read-only: the one revision today's sessions boot from
#
# <TENANT> is LONG | SHORT | STOCK | STOCK:<6-digit symbol>.
#
# Rescope plan docs/plans/2026-10-22-tos-rescope-plan.md M1 (operator 2026-10-22:
# 「tenant 세션 cron 상시화 진행해」「SHORT도 같은 방식으로 상시화해」) and M2
# (operator 2026-11-05: 「주식 트리 매일 cron 등록 진행해」 — the 11-03 delegated
# one-off sequence, every trading day).
# Runbook: docs/runbooks/tos-paper-boot.md §7.2-e (cron) · §7.2-e-1 (운영 구간 고정) · §7.2-f (the stock tenant).
#
# LONG and SHORT are the two synthetic FUTURES tenants: they send nothing. The STOCK
# tenants are kis-mock (1 share, Setup D LONG) and they DO send — to the KIS 모의투자
# order endpoint, with the mock account's keys from custody. Everything a stock
# tenant needs beyond the futures path is marked «STOCK» below.
#
# ONE STOCK TENANT PER SYMBOL (operator directive 2026-11-19: 「유동성이 큰 대형주들로
# 최종 모의투자에서 매수/매도가 잘 동작하게 완료해」 — one open position per symbol, so
# three concurrent slots come from three symbols). `STOCK_SYMBOLS` below is the set, and
# every coordinate a stock tenant owns alone is derived from the symbol: its config tree,
# producer config, durable-set parent, custody root (the standing approval binds to ONE
# tenant's rendered config, so this may never be shared), operation transport config,
# session directory, worktree, lock and cron log. What the three DO share is the KIS
# 모의투자 stock account and its app key — see «SHARED ACCOUNT» below.
#
#   STOCK            = the first stock tenant (005930), the spelling the 2026-11-05 cron
#                      line and runbook §7.2-f's start blocks use. `STOCK:005930` is the
#                      same tenant: same lock, same session directory, same custody — two
#                      spellings can never become two sessions.
#   STOCK:<symbol>   = any tenant in `STOCK_SYMBOLS`.
#
# SHARED ACCOUNT — what three concurrent stock tenants share, and why it is safe:
#   * the account and its order history. The witness reads 주식일별주문체결조회 with
#     `PDNO = <this tenant's symbol>` and filters 잔고 rows by the same symbol
#     (`tos_runtime/recon/witness_kis.py`), and every `WitnessScope` built on the release,
#     recovery and fill-observer paths carries exactly this tenant's one instrument. So
#     another tenant's orders never enter this tenant's read and can never be classified
#     ORPHAN_BROKER_ORDER. **That holds only while no two tenants share a symbol**, which
#     is what `STOCK_SYMBOLS` being a set of distinct symbols buys.
#   * the app key's request budget. `KisAppKeyPacer` is per PROCESS, so three tenants' rates
#     ADD at the broker. Each tree's `fill_observer.yaml` carries observer poll intervals
#     already divided by the tenant count — see the «TENANT COUNT» note in that file.
#   * the REAL quote key's token. The three ③ producers share one `token_cache_dir` on
#     purpose so they reuse one cached token instead of each issuing one (KIS issues at most
#     one token per minute per app key).
#   * cash and 미수금. One share of each symbol is far inside the mock account's orderable
#     cash; a shortfall is a broker rejection, which is fail-closed.
#
# This is the tracked source of ~/.config/kis-probes/run-cp3-tenant-daily.sh.
# tools/tos_cp3/runners/install_tenant_cron.sh copies it there FROM origin/main
# (never from a working tree) and writes the cron block that calls the copy.
# Before 2026-10-23 the host copy was hand-made and untracked; the probe runners
# already paid for that once (tools/broker_probes/runners/README.md).
#
# What one call does (run mode):
#   1. flock on $LOCK_DIR/cp3-<dir>-tenant-daily.wrapper.lock, non-blocking. Busy means
#      the previous call is still running — that is a failure, and it alerts.
#   2. one session per day: an existing session dir is a refusal (alerts).
#   3. the durable-set parent must already exist (alerts) — its first genesis is
#      the operator's call (runbook §7.2-d), never this script's.
#   4. remove this direction's earlier worktrees (registered ones, never --force),
#      fetch, add a fresh DETACHED worktree of the day's revision — `origin/main`,
#      or the pinned sha when the 운영 구간 고정 file is there (§7.2-e-1, below).
#   5. is the market open today — weekend, CP3_DAILY_EXTRA_CLOSED and the tenant
#      calendar's `holidays` IN THAT TREE answer first, and otherwise the KIS
#      국내휴장일조회(개장일여부) GET answers, cached once a day for every tenant
#      (#1143, tools/tos_cp3/ops/market_open.py). An unlisted weekday KIS cannot be
#      reached about is a trading day. Closed means SKIP: worktree removed, exit 0,
#      no alert — except that a closure the BROKER named and no calendar lists also
#      sends ONE informational telegram a day for the whole host (step 7).
#   5b. STOCK only, after the holiday check and before the runner — two steps
#      that decide whether the session can send at all:
#        * the operation transport config
#          ($STATE/cp3-setup-d-stock-ops/kis_mock_transport.yaml) is written once
#          at setup and never updated, so a new required key on main is a boot
#          refusal and 0 sends (10-30 r1, runbook §7.2-f). Its top-level keys are
#          compared with setup_stock_mock_once.sh's at the session revision.
#        * the standing approval artifact's path is FIXED, so yesterday's file has
#          to leave it before the runtime boots — otherwise today's write is
#          refused and, worse, boot binds the stale digest (review-1031 HIGH-1).
#          A file carrying another day's date is MOVED to approvals-archive/.
#      Either one differing from what the day needs is a refusal that alerts; both
#      run after the holiday check so a weekday holiday still skips silently.
#   5c. the pre-boot clock check (#1341), for EVERY tenant kind, after the session
#      directory exists and before the runner starts. One SNTP read of the
#      configured servers (tools/tos_cp3/ops/clock_check.py), the median offset of
#      those that answer, into $SESSION/clock_check.json and ONE log line. A host
#      clock running ahead makes the producer drop bars as «late completed» — on
#      2026-12-08 the host was 9.1 s ahead and 005380 lost 46% of the day's bars.
#      ⛔ It can never refuse, delay or fail a boot: every failure it can have is
#      `unmeasured` at most and still WRITES that record, its rc is read ONLY to
#      decide the one telegram a `skewed` outcome sends, and it is bounded by its
#      own ceiling (15 s) with the `timeout` around it as a backstop (20 s).
#   6. run_tenant_session.sh from that tree, every TENANT_* value set here. STOCK
#      takes that set from the tracked env example in that tree (one definition,
#      the file §7.2-f's start block sources) and this wrapper only names the
#      host's paths through TOS_*.
#   6b. STOCK only: wait (bounded) for the runner's `render ok` line, then write
#      today's standing approval (#955) — without it the flow stops at step 4 and
#      the session sends nothing. The bound grows by this day's open delay, because
#      the render follows the open (#924, §7.2-g). A session that ended before the
#      render gets no approval; a slot that already carried today's date is left
#      alone; a failed write alerts but never stops the session.
#   6c. STOCK only, after the runner returned AND after the end-of-session
#      exports: the session-end flat check (trial plan A4, runbook §7.2-f-2).
#      GET only — this tenant's symbol's holding and today's still-working
#      orders on the 모의 account — run from the session worktree at the session
#      revision. `flat` is ONE log line and no telegram; a holding, a working
#      order, or a read that did not succeed alerts, and the check NEVER reports
#      flat when it did not succeed. It writes $SESSION/session_end_check.json
#      and cannot change this call's exit code. A STOCK session that ended
#      WITHOUT it ever running (a host reboot, a killed wrapper) is reported by
#      the two paths below — gate d and the start of the run path — as one
#      telegram and an `unknown`/`interrupted` record in THAT session directory.
#      Neither of those asks the broker, and neither restarts anything; that
#      telegram carries the session's LAST KNOWN holding off the evidence on disk
#      (the day report), and says so when it could not be read (#1359).
#   7. one telegram line at the end: rc 0/143 is a normal end, anything else is a
#      failure line. A normal end whose step-6c check was NOT flat carries that
#      verdict in place of «정상» — the exit code does not change, but the day's
#      last line must not read as overriding the alert 12 seconds before it
#      (#1359). Pre-runner refusals (1-3, 5b, fetch, worktree) are failure lines.
#      A step-5 SKIP sends nothing, with ONE exception: a closure the BROKER named
#      on a day no calendar lists sends one INFORMATIONAL line (not a failure), at
#      most once a day for the whole host — the message that gets the date into the
#      calendars. The dedupe marker lives beside the day's cached answer.
#
# What `--catch-up HH:MM` adds (#1038 — the 2026-11-06 reboot): the host came back
# at 09:00:53 and this cron (Ubuntu 3.0pl1) does NOT replay a missed line, so the
# 08:38 · 08:40 · 08:53 lines never fired and that day's sessions only happened
# because a session was resumed by hand at 09:09-09:13. The installer's `@reboot`
# lines call this mode with the direction's OWN regular minute, and it enters the
# run path above only when all four of these hold — otherwise it logs ONE line and
# exits 0, with no alert:
#   a. today is a trading day — not a second calendar decision: the day goes through
#      step 5 above and takes its existing silent SKIP when the market is closed;
#   b. now (KST) >= HH:MM — a boot earlier than the regular minute leaves the day to
#      the regular line, which is still going to fire;
#   c. now < this day's stop_at — the same derivation the run path uses, so a dated
#      override (#924) moves this bound with the close;
#   d. today's session dir does not exist — a session cut by a mid-day reboot is NOT
#      restarted here. A second session on one day stays the operator's RUN=2
#      decision (runbook §7.2-f). It IS reported, though, when that session never
#      got its step-6c check and nothing is still running for it (§7.2-f-2).
# A lock held by that direction's REGULAR run is the same kind of no-op (one more
# line, exit 0): the day is already being started by the line that owns the lock, so
# the `lock busy` failure a regular call reports would be a false alarm here.
# When it does proceed it sends one telegram line saying the start is a reboot
# catch-up, and then runs exactly as the cron line would: same lock, same steps.
#
# What `--session-end-check RUN [DATE]` is for (#1214): a 장중 재시작
# (tools/tos_cp3/ops/restart_stock_tenant.sh) starts its session in the BACKGROUND
# and returns, so none of this script's tail ever ran for an r2… session — nobody
# asked whether that symbol was flat that evening and `sts tos day` left the day at
# `end_check: null`. That script now leaves a detached waiter behind which calls
# this mode: it waits for THAT session's runner to exit (bounded, by polling the
# same `runner.pid` + /proc identity the interrupted report uses) and then runs
# step 6c's own block on it — same code, same record, same alerts. It takes no
# flock (it waits out a whole session), fetches nothing, makes no worktree, and
# always exits 0. An existing `session_end_check.json` means it does nothing.
#
# Telegram reuses the resident wrapper's channel (briefing bot) and the same rule:
# read only the two TELEGRAM_BRIEFING_* lines from $MAIN/.env, never source it.
# Bodies carry rc, direction, date and paths only — no runner output, because
# render.log and session.log hold account fingerprints (runbook §7.2 좌표 규율).
#
# Environment knobs (defaults are the designated host paths, runbook §7.2-b):
#   CP3_DAILY_MAIN          /home/deploy/project/kis_unified_sts
#   CP3_DAILY_SESSION_REF   $HOME/.config/kis-probes/tos-session-ref — the 운영 구간
#                           고정 file (§7.2-e-1). ABSENT is the default state and means
#                           origin/main, exactly as before it existed.
#   CP3_DAILY_STATE         $HOME/.local/state/tos
#   CP3_DAILY_LOCK_DIR      /tmp
#   CP3_DAILY_STOP_AT       (unset) — HH:MM to force a stop time. Unset, the stop is
#                           DERIVED: this day's session close from the tree's calendar
#                           (tools/tos_cp3/session_day.py, the producer config's
#                           calendar/session — a dated session_overrides entry wins,
#                           #924) plus CP3_DAILY_STOP_AFTER_CLOSE_MIN. A regular day
#                           gives 15:45 + 5 = 15:50 for futures and 15:30 + 10 =
#                           15:40 for STOCK, the values the two paths started with.
#   CP3_DAILY_STOP_AFTER_CLOSE_MIN  5 (LONG/SHORT) · 10 (STOCK)
#   CP3_DAILY_EXTRA_CLOSED  ""  space-separated extra closed dates (empty by
#                           default — KRX closures belong in the tenant calendar)
#   CP3_DAILY_MARKET_OPEN_CACHE  $CP3_DAILY_STATE/market-open — where the day's KIS
#                           개장일여부 answer and this gate's own token cache live.
#                           Shared by every tenant on the host: one KIS call a day.
#   CP3_DAILY_ACCOUNT_FP_FILE  $HOME/.config/kis-probes/cp3-stock-account-fp —
#                           ONE host file holding the 모의 stock account's
#                           account_fingerprint (12 hex, `#` comment lines
#                           allowed), for the step-6c check. It is not a secret
#                           (the account number's sha256, first 12). The step-6c
#                           check reads $CP3_EXPECT_ACCOUNT_FP first — the name
#                           §7.2-f and tools/tos_cp3/ops/restart_stock_tenant.sh
#                           already use — and this file otherwise. NEITHER means
#                           the check is UNKNOWN and alerts: it never derives or
#                           guesses which account it may read.
#   CP3_DAILY_FLAT_CHECK_TOKEN_CACHE  $CP3_DAILY_STATE/flat-check-token — the ONE
#                           directory the step-6c checks keep the 모의 app key's
#                           KIS token in, shared by every stock tenant on this
#                           host because the token is the APP KEY's, not a
#                           tenant's (#1125). Created 0700 by this script; the
#                           token file underneath is 0600 (shared/kis/auth.py).
#                           NEVER a session directory, never the repo, never a log
#                           line — it holds a credential. It is NOT the runtime's
#                           own cache ($ST/kis-mock-token/stock-mock.json): a probe
#                           that invalidated that one would yank the token out from
#                           under a running session.
#   CP3_DAILY_END_CHECK_WAIT_CEILING_S  43200 (12 h) — `--session-end-check`'s
#                           bound on waiting for that session's runner to exit,
#                           and CP3_DAILY_END_CHECK_WAIT_POLL_S (60) the interval.
#   CP3_DAILY_HOLDING_READ_CEILING_S  30 — the bound on the interrupted report's
#                           own read of the day report (#1359), the one that puts
#                           that session's LAST KNOWN holding in the telegram.
#                           Disk only, no broker. A read that does not finish
#                           inside it is said out loud («보유를 읽지 못했다»).
#                           30 s and not more: the run path's own sweep reads
#                           BEFORE this tenant's boot, and the three stock lines
#                           are 2 minutes apart with a token minute each — a
#                           longer worst case pushes one tenant's boot into the
#                           next one's token minute. The real report takes 10-12 s
#                           for a one-day window, so this is ~3× its measured cost.
#   CP3_DAILY_CLOCK_CHECK_SERVERS  "time.google.com time.cloudflare.com
#                           pool.ntp.org" — the SNTP servers step 5c asks
#                           (space-separated, each `host` or `host:port`). Three
#                           independent sources, so one unreachable still leaves a
#                           median.
#   CP3_DAILY_CLOCK_CHECK_TIMEOUT_S  2 — per server.
#   CP3_DAILY_CLOCK_CHECK_CEILING_S  15 — the module's own bound on the whole
#                           check, inside which it always writes its record. The
#                           `timeout` around it is this + 5 s, a backstop only.
#   CP3_DAILY_CLOCK_CHECK_WARN_MS  1000 — |offset| past this is `skewed` and
#                           sends one telegram. See the SAFETY line at step 5c.
#   CP3_DAILY_NOTIFY        1   — 0 logs the body instead of sending it
#   ⛔ CP3_DAILY_TODAY      test-only date override (YYYY-MM-DD). Never in a cron
#                           line: the runner itself still runs on the real clock.
#   ⛔ CP3_DAILY_NOW        test-only clock override (HH:MM), read by `--catch-up`
#                           only. Never in a cron line, same reason.
#   ⛔ CP3_DAILY_APPROVAL_WAIT_TRIES / _SLEEP_S  120 / 10 — test-only: the STOCK
#                           `render ok` wait (20 minutes, PLUS this day's open
#                           delay — #924). Never in a cron line.
#   ⛔ CP3_DAILY_FLAT_CHECK_TRIES / _SLEEP_S / _CEILING_S  3 / $BOOT_OFFSET_S / 600
#                           — test-only: the step-6c check's attempts (a retry is
#                           for rc 1, a broker read hiccup, and nothing else), the
#                           pause between them, and the whole check's wall-clock
#                           cap — the STAGGER below included, so three retries
#                           cannot hold this wrapper's flock all evening. The
#                           pause is the stock boot stagger's own constant (70 s =
#                           KIS's token minute plus room), because a failed read
#                           may BE that minute; the cap leaves the attempts more
#                           than the whole check used to get. Never in a cron line.
#   ⛔ CP3_DAILY_FLAT_CHECK_STAGGER_S  this tenant's boot stagger ($BOOT_DELAY_S =
#                           STOCK_SYMBOLS position × $CP3_DAILY_BOOT_OFFSET_S) —
#                           test-only: the pause before the FIRST attempt, so the
#                           three tenants that stop at the same minute do not all
#                           ask for the app key's token at once. Never in a cron
#                           line: the derivation is the point.
set -u
umask 077

# positive_int VALUE DEFAULT — VALUE as a base-10 positive integer, else DEFAULT.
# For the knobs whose value this script does ARITHMETIC on (not just hands to a
# command as a string). Defined HERE, before the first of them: the stock tenant's
# boot stagger is multiplied out inside the `case` below (#1353).
#
# SAFETY: `10#` 이 핵심이다 — 선행 0 이 붙은 값(`08` · `09` · `018`)은 bash 산술에서 8진수로 읽혀 «value too great for base» 가 되고, 그 오류는 비대화형 셸을 그 자리에서 **중단시킨다**. 부팅 전 단계의 산술에서 그것은 그 아침 다섯 세션이 아예 뜨지 않는 것이다 (#1352 리뷰 2라운드)
# `0` 과 `00` 도 여기서 걸러진다: `timeout 0s` 는 상한을 아예 없애고, 대기 상한 0 은 기다림을
# 건너뛴다 — 둘 다 「손잡이를 잘못 적었다」가 조용히 다른 동작이 되는 자리다.
positive_int() {
  case $1 in '' | *[!0-9]*)
    printf '%s\n' "$2"
    return 0
    ;;
  esac
  local value=$((10#$1))
  if [ "$value" -gt 0 ]; then printf '%s\n' "$value"; else printf '%s\n' "$2"; fi
}

# The stock tenants, one per symbol (header «ONE STOCK TENANT PER SYMBOL»). This line is the
# set: `tos/runtime/tests/compose/test_tenant_decision_generation.py` reads it together with
# the `TREE=` assignments below, so a symbol added here without a
# `config/tos_runtime/decision_generations.yaml` entry (and the data-leaf re-genesis that
# entry forces an author to say out loud) goes red in CI.
STOCK_SYMBOLS="005930 000660 005380"
# The one stock tenant whose HOST coordinates predate the multi-symbol runner: its leaf was
# born 2026-11-06 and its lock, cron log, session directories (`stock-r1-YYYYMMDD`, the name
# the status board's history carries), custody root and operation directory all have no
# symbol in them. Renaming them would orphan a live deployment's state, so they are kept and
# every OTHER symbol carries itself in those names.
STOCK_LEGACY_SYMBOL=005930
# What `TENANT_INSTRUMENT=` must say in the tracked env example: the symbol reaches a session
# ONLY as this reference, so one template can serve every tenant. `--preflight` compares the
# committed line against this literal (including the `:?` guard).
STOCK_ENV_INSTRUMENT_REF='${TOS_STOCK_SYMBOL:?TOS_STOCK_SYMBOL unset}'

MAIN=${CP3_DAILY_MAIN:-/home/deploy/project/kis_unified_sts}
# 운영 구간 고정 (런북 §7.2-e-1). ONE host-side file holding ONE 40-hex commit sha (uppercase
# hex is accepted and read as lowercase; an annotated tag's object sha resolves to its commit).
# While it is there, that sha — not origin/main — is the code and config every session on this
# host boots from, so an 운영 구간 can run several consecutive trading days on one revision while
# development keeps merging. Absent (the default) is the behaviour that predates it.
SESSION_REF_FILE=${CP3_DAILY_SESSION_REF:-$HOME/.config/kis-probes/tos-session-ref}

# resolve_session_ref — the day's revision, once, into globals. rc 0 with $SESSION_REF set;
# rc 1 with $SESSION_REF_ERROR saying why (the caller logs and alerts, this prints nothing).
#
#   SESSION_REF        the git revision every site reads: `origin/main` or the pinned sha
#   SESSION_REF_LABEL  prose for log lines: `origin/main` or `pinned revision`
#   SESSION_REF_PINNED the sha when pinned, empty otherwise
#   SESSION_REF_AHEAD  commits origin/main is ahead of the pin (pinned only)
#
# SAFETY: every site that resolves a revision reads $SESSION_REF — the worktree, the calendar,
# the producer config, the 정본 transport comparison, the env example, the preflight ref. One
# site left on origin/main while the worktree is pinned runs the day on neither revision: a
# session whose code is the pin and whose calendar or 정본 is tomorrow's.
#
# Three sha refusals, and NO silent fallback to origin/main in any of them: the file is there but
# is not one 40-hex sha · that sha is not an object here (after the fetch) · that sha is not an
# ancestor of origin/main. The last one is what keeps an unreviewed commit off the host.
#
# ABSENT means ONE thing: nothing is at that path and it is not a symlink either. Anything else
# that is there — a directory, a dangling symlink, a file this user cannot read — is a pin the
# host cannot honour, and is refused by name.
# SAFETY: 경로에 무엇이 있든(끊어진 심볼릭 링크 포함) origin/main 으로 되돌아가지 않는다 — 깨진 고정을 「고정 없음」으로 읽으면 운영자가 고정한 줄 아는 날에 세션이 origin/main 에서 뜬다
resolve_session_ref() {
  SESSION_REF=origin/main
  SESSION_REF_LABEL=origin/main
  SESSION_REF_PINNED=
  SESSION_REF_AHEAD=
  SESSION_REF_ERROR=
  local pin commit
  if [ ! -e "$SESSION_REF_FILE" ] && [ ! -L "$SESSION_REF_FILE" ]; then
    return 0
  fi
  if [ -L "$SESSION_REF_FILE" ] && [ ! -e "$SESSION_REF_FILE" ]; then
    SESSION_REF_ERROR="운영 구간 고정 경로가 끊어진 심볼릭 링크다: $SESSION_REF_FILE (고치거나 지운다 — origin/main 으로 조용히 되돌아가지 않는다)"
    return 1
  fi
  if [ -d "$SESSION_REF_FILE" ]; then
    SESSION_REF_ERROR="운영 구간 고정 경로가 디렉터리다: $SESSION_REF_FILE (40자 hex 커밋 sha 한 줄이 든 보통 파일이어야 한다 — origin/main 으로 조용히 되돌아가지 않는다)"
    return 1
  fi
  if [ ! -f "$SESSION_REF_FILE" ]; then
    SESSION_REF_ERROR="운영 구간 고정 경로가 보통 파일이 아니다: $SESSION_REF_FILE (40자 hex 커밋 sha 한 줄이 든 보통 파일이어야 한다 — origin/main 으로 조용히 되돌아가지 않는다)"
    return 1
  fi
  if [ ! -r "$SESSION_REF_FILE" ]; then
    SESSION_REF_ERROR="운영 구간 고정 파일을 읽을 수 없다: $SESSION_REF_FILE (권한을 고치거나 지운다 — origin/main 으로 조용히 되돌아가지 않는다)"
    return 1
  fi
  # `#` comments and blank lines are where the operator writes WHY this 구간 is pinned.
  # What is left has to be one sha — two lines leave a newline in `$pin`, which is not hex.
  # Uppercase hex is the same sha: `git log` and `gh` both print one, so it is lowercased
  # here rather than refused for a letter case the operator only copied.
  pin=$(sed -e 's/#.*//' -e 's/[[:space:]]//g' "$SESSION_REF_FILE" 2>/dev/null |
    tr 'A-F' 'a-f' | grep -v '^$') || pin=
  case "$pin" in
  "" | *[!0-9a-f]*)
    SESSION_REF_ERROR="운영 구간 고정 파일이 40자 hex 커밋 sha 하나가 아니다: $SESSION_REF_FILE (고치거나 지운다 — origin/main 으로 조용히 되돌아가지 않는다)"
    return 1
    ;;
  esac
  [ "${#pin}" = 40 ] || {
    SESSION_REF_ERROR="운영 구간 고정 sha 가 40자가 아니다 (${#pin}자): $SESSION_REF_FILE — 전체 sha 만 받는다"
    return 1
  }
  # `^{commit}` both decides and normalises: a tree or blob sha cannot be peeled and is
  # refused here, and an annotated tag's own object sha — also 40 hex — becomes the commit
  # it points at, so the log lines, the preflight and the worktree all say that commit.
  commit=$(git -C "$MAIN" rev-parse --verify --quiet "$pin^{commit}" 2>/dev/null) || {
    SESSION_REF_ERROR="운영 구간 고정 sha ${pin:0:12} 가 $MAIN 의 커밋이 아니다 ($SESSION_REF_FILE)"
    return 1
  }
  [ -z "$commit" ] || pin=$commit
  git -C "$MAIN" rev-parse --verify --quiet origin/main >/dev/null 2>&1 || {
    SESSION_REF_ERROR="origin/main 이 $MAIN 에 없다 — 고정 sha ${pin:0:12} 가 머지된 것인지 확인할 수 없다 (git fetch origin)"
    return 1
  }
  git -C "$MAIN" merge-base --is-ancestor "$pin" origin/main >/dev/null 2>&1 || {
    SESSION_REF_ERROR="운영 구간 고정 sha ${pin:0:12} 가 origin/main 의 조상이 아니다 ($SESSION_REF_FILE) — 고정은 머지된 커밋만 받는다"
    return 1
  }
  SESSION_REF=$pin
  SESSION_REF_LABEL="pinned revision"
  SESSION_REF_PINNED=$pin
  SESSION_REF_AHEAD=$(git -C "$MAIN" rev-list --count "$pin..origin/main" 2>/dev/null) ||
    SESSION_REF_AHEAD='?'
  return 0
}

# `--session-ref` — the resolved revision on stdout, nothing else, nothing written. The one
# reader is tools/tos_cp3/ops/{restart_stock_tenant,session_pin}.sh: they ask this script
# instead of parsing the pin file a second time, so there is one resolver on the host.
if [ "${1:-}" = "--session-ref" ]; then
  [ -z "${2:-}" ] || { echo "usage: $0 --session-ref" >&2; exit 2; }
  resolve_session_ref || { printf '%s\n' "$SESSION_REF_ERROR"; exit 1; }
  printf '%s\n' "$SESSION_REF"
  exit 0
fi

USAGE="usage: $0 LONG|SHORT|STOCK|STOCK:<symbol> [--preflight [YYYY-MM-DD] | --catch-up HH:MM]
       $0 LONG|SHORT|STOCK|STOCK:<symbol> --session-end-check RUN [YYYY-MM-DD]
       $0 --session-ref
       stock symbols: $STOCK_SYMBOLS (STOCK = $STOCK_LEGACY_SYMBOL)"

DIR=${1:-}
SYMBOL=
case "$DIR" in
LONG) lc=long ;;
SHORT) lc=short ;;
STOCK)
  # The bare alias, and ONLY the bare word: a `STOCK:` whose symbol is missing is a typo
  # in a cron line, and quietly reading it as the legacy tenant would start that tenant's
  # session from a line nobody meant to aim at it.
  SYMBOL=$STOCK_LEGACY_SYMBOL
  lc=stock
  ;;
STOCK:*)
  SYMBOL=${DIR#STOCK:}
  case " $STOCK_SYMBOLS " in
  *" $SYMBOL "*) ;;
  *) echo "unknown stock symbol '$SYMBOL' — this runner's stock tenants are: $STOCK_SYMBOLS" >&2
     echo "$USAGE" >&2; exit 2 ;;
  esac
  # `$lc` names the lock, the cron log and the session directory (above).
  if [ "$SYMBOL" = "$STOCK_LEGACY_SYMBOL" ]; then lc=stock; else lc=stock-$SYMBOL; fi
  ;;
*) echo "$USAGE" >&2; exit 2 ;;
esac
MODE=run
CATCH_UP_AT=
END_CHECK_RUN=
case "${2:-}" in
"") ;;
--preflight) MODE=preflight ;;
--session-end-check)
  # The step-6c check for a session THIS call did not start (#1214). The run
  # number is how the session is named, so it is required and strict: a number
  # this script cannot read exactly would name another session's directory.
  MODE=endcheck
  END_CHECK_RUN=${3:-}
  case "$END_CHECK_RUN" in
  '' | *[!0-9]* | 0) echo "bad --session-end-check run number '${3:-}' (want a positive integer)" >&2; exit 2 ;;
  esac
  # The date is explicit because the waiter that calls this mode starts in the
  # morning and returns after the close: «today» at the END of a session is not
  # reliably the session's own trading date.
  [ -z "${5:-}" ] ||
    { echo "unexpected argument '$5' after --session-end-check $END_CHECK_RUN" >&2
      echo "$USAGE" >&2
      exit 2; }
  ;;
--catch-up)
  MODE=catchup
  CATCH_UP_AT=${3:-}
  # Strict: the cron line carries this time, and a time this script cannot read
  # exactly is a time it must not compare against.
  case "$CATCH_UP_AT" in
  [01][0-9]:[0-5][0-9] | 2[0-3]:[0-5][0-9]) ;;
  *) echo "bad --catch-up time '$CATCH_UP_AT' (want HH:MM, 00:00-23:59)" >&2; exit 2 ;;
  esac
  # Nothing follows the time (review-1039 LOW-2): this mode is called from a cron
  # line, and a 4th word there is a typo whose silent half-meaning would be a
  # session nobody asked for.
  [ -z "${4:-}" ] ||
    { echo "unexpected argument '$4' after --catch-up $CATCH_UP_AT" >&2
      echo "$USAGE" >&2
      exit 2; }
  ;;
*) echo "$USAGE" >&2; exit 2 ;;
esac

STATE=${CP3_DAILY_STATE:-$HOME/.local/state/tos}
LOCK_DIR=${CP3_DAILY_LOCK_DIR:-/tmp}
STOP_AT=${CP3_DAILY_STOP_AT:-}
EXTRA_CLOSED=${CP3_DAILY_EXTRA_CLOSED-}
PY=$MAIN/.venv/bin/python

# Per-tenant coordinates. The two futures tenants differ only in `$lc`; a STOCK tenant is a
# different tree, producer config, custody root and durable set (§7.2-b/§7.2-f) and carries
# two settings a futures session refuses. Every stock coordinate is derived from `$SYMBOL`
# except the legacy tenant's host paths (`$STOCK_LEGACY_SUFFIX`, see $STOCK_LEGACY_SYMBOL).
case "$DIR" in
LONG | SHORT)
  MARKET=futures
  TREE=cp3-setup-d-$lc
  PRODUCER_REL=config/tos_probes/cp3-live-producer.yaml
  DATA_PARENT=$STATE/cp3-setup-d-$lc-data
  CUSTODY_ROOT=$STATE/paper-custody
  DEFAULT_AFTER_CLOSE_MIN=5
  ;;
STOCK | STOCK:*)
  MARKET=stock
  TREE=cp3-setup-d-stock-$SYMBOL
  PRODUCER_REL=config/tos_probes/cp3-live-producer-stock-$SYMBOL.yaml
  DATA_PARENT=$STATE/cp3-setup-d-stock-$SYMBOL-data
  # ⚠ Custody is NEVER shared between stock tenants. The standing approval artifact's path
  # is fixed relative to the custody root and the document binds to ONE tenant's RENDERED
  # config, so a shared root would make each tenant's write collide with — and its boot bind
  # — another tenant's approval. The legacy tenant's root has no symbol in it (above).
  if [ "$SYMBOL" = "$STOCK_LEGACY_SYMBOL" ]; then
    STOCK_HOST_SUFFIX=
  else
    STOCK_HOST_SUFFIX=-$SYMBOL
  fi
  CUSTODY_ROOT=$STATE/cp3-setup-d-stock${STOCK_HOST_SUFFIX}-custody
  TRANSPORT_CONFIG=$STATE/cp3-setup-d-stock${STOCK_HOST_SUFFIX}-ops/kis_mock_transport.yaml
  SETUP_REL=tools/tos_cp3/runners/setup_stock_mock_once.sh
  STOCK_ENV_REL=tools/tos_cp3/runners/stock-mock-session.env.example
  # Seconds this tenant waits between its render and its boot (run_tenant_session.sh step
  # 10c). Derived from the tenant's POSITION in STOCK_SYMBOLS, so the first listed symbol
  # boots at once and adding a fourth needs no new constant:
  #
  #   why at all — every stock producer's first row arrives at the OPEN, so sessions started
  #   at 08:53 / 08:55 / 08:57 all render and boot within seconds of 09:01. They share ONE
  #   모의투자 app key and each runtime issues its own token at first use; KIS issues at most
  #   one token per minute per app key, so without a stagger the second and third boots get
  #   a TokenResponseError and then wait out `token_reissue_min_interval_s` (60 s) before
  #   they may try again — a minute of that tenant's session spent refusing to send.
  #   The cron minutes cannot fix it (they are before the open); only the boot can.
  #
  #   why 70 — one minute of KIS's own window plus 10 s for the boot itself to reach its
  #   first token use. Raise it if the token issue is ever measured slower than that.
  BOOT_OFFSET_S=${CP3_DAILY_BOOT_OFFSET_S:-70}
  # The stagger is MULTIPLIED OUT below, so a `08` here would abort the wrapper before any
  # tenant boots, and a 0 would put the three boots back on one token minute (#1353).
  BOOT_OFFSET_S=$(positive_int "$BOOT_OFFSET_S" 70)
  STOCK_INDEX=0
  for _s in $STOCK_SYMBOLS; do
    [ "$_s" = "$SYMBOL" ] && break
    STOCK_INDEX=$((STOCK_INDEX + 1))
  done
  BOOT_DELAY_S=$((STOCK_INDEX * BOOT_OFFSET_S))
  # 15:30 close + 10 = 15:40, the stop the 11-03 operator-approved sequence used
  # (TOS_STOCK_STOP_AT=15:40, runbook §7.2-f start block). Wider than the futures
  # 5 because 15:20-15:30 is the closing auction: the day's last minute bars and
  # the post-close evidence counts land after the close itself.
  DEFAULT_AFTER_CLOSE_MIN=10
  # Cron is always run 1. A second session on the same day stays the operator's
  # own RUN=2 start block (§7.2-f); this wrapper refuses one (session dir check).
  # `--session-end-check` is the one caller that names another run: it checks a
  # session somebody else started, so the number comes from its argument (#1214).
  RUN=${END_CHECK_RUN:-1}
  APPROVAL_FILE=$CUSTODY_ROOT/approvals/standing-session.yaml
  APPROVAL_ARCHIVE=$CUSTODY_ROOT/approvals-archive
  APPROVAL_TODAY_PRESENT=0
  ;;
esac
CAL_REL=config/tos_runtime/$TREE/calendar.yaml
STOP_AFTER_CLOSE_MIN=${CP3_DAILY_STOP_AFTER_CLOSE_MIN:-$DEFAULT_AFTER_CLOSE_MIN}

TODAY=${CP3_DAILY_TODAY:-$(TZ=Asia/Seoul date +%F)}
if [ "$MODE" = preflight ] && [ -n "${3:-}" ]; then TODAY=$3; fi
if [ "$MODE" = endcheck ] && [ -n "${4:-}" ]; then TODAY=$4; fi
case "$TODAY" in
[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]) ;;
*) echo "bad date '$TODAY' (want YYYY-MM-DD)" >&2; exit 2 ;;
esac
# Only `--catch-up` reads a clock — every other mode is decided by the date alone.
NOW=
if [ "$MODE" = catchup ]; then
  NOW=${CP3_DAILY_NOW:-$(TZ=Asia/Seoul date +%H:%M)}
  case "$NOW" in
  [01][0-9]:[0-5][0-9] | 2[0-3]:[0-5][0-9]) ;;
  *) echo "bad time '$NOW' (want HH:MM, 00:00-23:59)" >&2; exit 2 ;;
  esac
fi
STAMP=${TODAY//-/}
if [ "$MARKET" = stock ]; then
  # `<lc>-r<RUN>-<날짜>` — the name the status board parses (_SESSION_DIR_RE) and the
  # runbook's own start/stop blocks use. Cron is r1; a manual restart is r2. `$lc` is
  # `stock` for the legacy tenant and `stock-<symbol>` for every other, so the old
  # directories keep their names and the old glob below cannot reach a new tenant's
  # worktree (`wt-cp3-stock-r…` needs a literal `-r` where `stock-000660-r1` has a digit).
  SESSION=$STATE/cp3-sessions/$lc-r$RUN-$STAMP
  WT=$STATE/measure/wt-cp3-$lc-r$RUN-$STAMP
  WT_OLD_GLOB="wt-cp3-$lc-r*-2*"
else
  SESSION=$STATE/cp3-sessions/$lc-$STAMP
  WT=$STATE/measure/wt-cp3-$lc-$STAMP
  WT_OLD_GLOB="wt-cp3-$lc-2*"
fi

log() { printf '%s [%s] %s\n' "$(TZ=Asia/Seoul date '+%F %T')" "$DIR" "$*"; }

# hhmm_min HH:MM — minutes since midnight, for the `--catch-up` comparisons.
# `10#` because `$((08))` is an invalid octal literal, and 08:38 is a real cron time.
hhmm_min() { echo $((10#${1%%:*} * 60 + 10#${1##*:})); }

notify() {
  local tok chat
  if [ "${CP3_DAILY_NOTIFY:-1}" = "0" ]; then
    log "notify SUPPRESSED by CP3_DAILY_NOTIFY=0 — body follows"
    log "notify-body: $1"
    return 0
  fi
  tok=$(grep -E '^(export )?TELEGRAM_BRIEFING_BOT_TOKEN=' "$MAIN/.env" 2>/dev/null | tail -1 | sed -E 's/^(export )?[A-Z_]+=//; s/^"//; s/"$//')
  chat=$(grep -E '^(export )?TELEGRAM_BRIEFING_CHAT_ID=' "$MAIN/.env" 2>/dev/null | tail -1 | sed -E 's/^(export )?[A-Z_]+=//; s/^"//; s/"$//')
  if [ -z "$tok" ] || [ -z "$chat" ]; then
    log "telegram notify FAILED: $([ -z "$tok" ] && echo TELEGRAM_BRIEFING_BOT_TOKEN)$([ -z "$tok" ] && [ -z "$chat" ] && echo ' and ')$([ -z "$chat" ] && echo TELEGRAM_BRIEFING_CHAT_ID) missing in $MAIN/.env — nothing was sent"
    log "notify-body: $1"
    return 0
  fi
  # Body before sending, so the log says WHAT was delivered (resident wrapper, review H1).
  log "notify-body(sending): $1"
  if curl --fail -sS -m 20 -X POST "https://api.telegram.org/bot${tok}/sendMessage" \
    --data-urlencode "chat_id=${chat}" --data-urlencode "text=$1" >/dev/null 2>&1; then
    log "telegram notified"
  else
    log "telegram notify FAILED"
  fi
}

# fail RC MESSAGE — log, alert, exit RC.
fail() {
  log "FAIL rc=$1 — $2"
  notify "CP-3 tenant $DIR 일일 세션 실패 ($TODAY) rc=$1
$2
cron 로그 $STATE/cp3-$lc-tenant-daily.cron.log"
  exit "$1"
}

# market_open TREE_ROOT CALENDAR_FILE [extra args] — exit 0 open, 10 closed by the
# calendar (weekend · extra · a listed holiday), 11 closed by the BROKER
# (opnd_yn=N on a day no calendar lists); ONE reason line on stdout. Every other
# code — a traceback (exit 1: bad date, missing yaml), an unreadable calendar (2) —
# is an error, never a skip: only 10 and 11 may become a silent SKIP, and 11 also
# gets one informational telegram a day (notify_unlisted_closure below).
#
# The decision is tools/tos_cp3/ops/market_open.py, run from TREE_ROOT exactly as
# `session_day` below (`-P`, PYTHONPATH=TREE_ROOT, no bytecode). What it decides,
# in order: weekend · $CP3_DAILY_EXTRA_CLOSED · the tree calendar's `holidays` ·
# the KIS 국내휴장일조회(개장일여부) answer for the day · and, when KIS cannot be
# read, «an unlisted weekday is a trading day».
#
# ⚠ #1143 — there is no «this calendar lists no holiday in YEAR» refusal any more.
# The calendars carry 2026 only, so that refusal would have stopped every tenant
# on 2027-01-01 (operator 2026-11-20: 「캘린더 관리가 리스크가 안 되어도 돼」).
# The day's broker answer is cached under $MARKET_OPEN_CACHE and the five tenants'
# cron lines share it under one flock — one KIS call per host per day, which is
# what KIS asks for.
MARKET_CLOSED=10
MARKET_CLOSED_UNLISTED=11
MARKET_OPEN_CACHE=${CP3_DAILY_MARKET_OPEN_CACHE:-$STATE/market-open}
market_open() {
  local root=$1 cal=$2
  shift 2
  PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=$root "$PY" -P -m tools.tos_cp3.ops.market_open \
    --date "$TODAY" --calendar "$cal" --cache-dir "$MARKET_OPEN_CACHE" \
    --extra-closed "$EXTRA_CLOSED" --repo-root "$root" "$@"
}

# notify_unlisted_closure — ONE informational telegram a day for the whole host,
# for the one closure nobody has a record of: KRX did not open on a weekday that
# no tenant calendar lists. Every tenant still SKIPs silently (rc 0, no failure);
# this is the message that makes somebody add the date to the calendars.
#
# The dedupe is the marker's CREATE, not a check-then-write: `set -o noclobber`
# makes `>` an O_EXCL open, so exactly one of the five cron calls wins it even
# when two land in the same second, and the losers say so and stay quiet. It sits
# beside the day's answer, so clearing the answer clears the message too.
#
# Body discipline (§7.2 좌표 규율): date, paths and this fixed text only — never
# the gate's output, which can carry a broker response body with it.
notify_unlisted_closure() {
  local marker=$MARKET_OPEN_CACHE/$STAMP.notified
  mkdir -p "$MARKET_OPEN_CACHE" 2>/dev/null
  if ! (set -o noclobber; : >"$marker") 2>/dev/null; then
    log "unlisted-closure 안내는 오늘 이미 보냈다 ($marker) — 다시 보내지 않는다"
    return 0
  fi
  notify "CP-3 tenant 세션 없음 ($TODAY) — KIS 휴장 응답, 달력에 없음
평일이고 어느 tenant 달력에도 없는 날인데 KIS 국내휴장일조회가 개장일여부 N 으로 답했다. 다섯 tenant 모두 조용한 SKIP 이고 실패가 아니다.
할 일: 이 날짜를 각 tenant 달력의 holidays 에 넣는다 (config/tos_runtime/*/calendar.yaml).
그래도 오늘 세션을 돌려야 하면: $MARKET_OPEN_CACHE/$STAMP.json 의 opnd_yn 을 Y 로 고친 뒤 그 tenant 의 --catch-up 을 정규 분으로 다시 돌린다.
KIS 에 다시 묻고 싶으면 그 파일을 지우고 다시 돌린다 (답이 같으면 또 SKIP 이다).
cron 로그 $STATE/cp3-$lc-tenant-daily.cron.log"
}

# session_day CMD TREE_ROOT PRODUCER_CONFIG [CALENDAR] — one value on stdout from
# tools/tos_cp3/session_day.py (stdlib + yaml), imported from TREE_ROOT. `-P` keeps
# the cwd off sys.path so only TREE_ROOT can answer the import.
session_day() {
  PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=$2 "$PY" -P -m tools.tos_cp3.session_day "$1" \
    --producer-config "$3" --repo-root "$2" --date "$TODAY" \
    --after-close-min "$STOP_AFTER_CLOSE_MIN" ${4:+--calendar "$4"}
}

# STOCK — stock_transport_keydiff: compare the operation transport config's
# top-level keys with the canonical set in $SESSION_REF's setup_stock_mock_once.sh
# (its `mode: live` … `allow_plaintext…` heredoc). Exactly the §7.2-f eve-of-session
# check, and the 11-03 wrapper's first step.
#
# Why keys and not the whole file: the values are deployment facts (account product
# code, host) that the setup script fills in per host, while a MISSING key is the
# failure that actually happened — #979 added `app_key_request_wait_budget_ms` on
# 10-28 and the 10-26 operation file did not have it, so the 10-30 r1 session
# refused at boot with 0 sends. The file is written once and never updated.
#
# stdout: the diff (live vs canonical) or the reason. Exit 0 equal · 1 differ ·
# 2 either side unreadable. Secret-free: key NAMES only, never values.
stock_transport_keydiff() {
  local setup canon live
  setup=$(git -C "$MAIN" show "$SESSION_REF:$SETUP_REL" 2>/dev/null) || {
    echo "cannot read $SETUP_REL at $SESSION_REF_LABEL in $MAIN"
    return 2
  }
  canon=$(printf '%s\n' "$setup" |
    sed -n '/^mode: live/,/^allow_plaintext/p' | grep -oE '^[a-z_A-Z]+:' | sort)
  [ -n "$canon" ] || {
    echo "$SESSION_REF:$SETUP_REL has no 'mode: live' … 'allow_plaintext' block to compare against"
    return 2
  }
  [ -f "$TRANSPORT_CONFIG" ] || {
    echo "transport config missing: $TRANSPORT_CONFIG (1회 준비 — 런북 §7.2-f)"
    return 2
  }
  live=$(grep -oE '^[a-z_A-Z]+:' "$TRANSPORT_CONFIG" | sort)
  [ "$live" = "$canon" ] && return 0
  diff <(printf '%s\n' "$live") <(printf '%s\n' "$canon")
  return 1
}

# STOCK — approval_slot FILE: whose trading date the standing approval artifact
# carries. stdout `absent` · `today` · `stale <YYYYMMDD>`, exit 0; exit 2 with the
# reason when a file IS there but cannot be read as one (review-1031 HIGH-1: the
# one thing not to do here is guess).
approval_slot() {
  "$PY" - "$1" "$STAMP" <<'PY'
import sys
import yaml
path, stamp = sys.argv[1], sys.argv[2]
try:
    with open(path, encoding="utf-8") as fh:
        doc = yaml.safe_load(fh)
except FileNotFoundError:
    print("absent")
    sys.exit(0)
except Exception as exc:  # noqa: BLE001 — an unreadable artifact is a refusal
    print(f"unreadable: {path}: {exc}")
    sys.exit(2)
if not isinstance(doc, dict):
    print(f"not a YAML mapping: {path}")
    sys.exit(2)
raw = doc.get("trading_date")
# `trading_date: '20261103'` as the writer emits it. An unquoted 20261103 loads as
# an int and str() gives the same 8 digits; a `2026-11-03` date does NOT, and that
# is refused rather than normalised — a file this script cannot read exactly is a
# file it must not move.
text = "" if raw is None else str(raw).strip()
if len(text) != 8 or not text.isdigit():
    print(f"trading_date is {raw!r}, not YYYYMMDD: {path}")
    sys.exit(2)
print("today" if text == stamp else f"stale {text}")
PY
}

# STOCK — write_standing_approval: today's session-scoped standing approval (#955,
# runbook §7.2-f). Without it a signal stops at step 4 and the session sends
# nothing, so this is part of the unattended run, not an extra.
#
# Written only after the runner's `render ok`: the approval binds to the RENDERED
# config, and a session that ended before the render has none. The `-c` form is
# deliberate — `python -m tos_runtime.compose.cli` has no __main__, so it would do
# nothing and exit 0, logging a silent success (§7.2-f ⚠).
#
# A failed write alerts and returns 0: the session is already up and its own end
# line still has to carry the run rc.
# A file already carrying TODAY's date is not rewritten (the writer would refuse
# it anyway, and re-deriving it is the operator's `--replace` call). Set by the
# pre-runner slot step below.
#
# ⏳ The wait bound counts from the cron minute, and `render ok` lands after the
# runner's own first-row wait, which ends at the OPEN (on 11-05 the stock session
# started waiting at 08:53:06 and rendered at 09:01:25). On a dated-override day
# (#924) the open moves later, so the render moves with it — a 10:00 open puts it
# past 10:01, hours beyond the fixed 1200 s, and the wait would expire with no
# approval written: the whole day would send 0 (review-1021 r1 HIGH). The runner
# already grows its first-row bound by exactly this delay (run_tenant_session.sh
# step 5c), so the wrapper grows its wait by the same number of seconds, read from
# the same place (`session_day open-delay`) — never typed here.
# A failed read falls back to 0 with a log line rather than aborting: the runner
# reads the same calendar itself in step 5c and refuses the session if it cannot.
APPROVAL_WAIT_TRIES=${CP3_DAILY_APPROVAL_WAIT_TRIES:-120}
APPROVAL_WAIT_SLEEP_S=${CP3_DAILY_APPROVAL_WAIT_SLEEP_S:-10}
# Both are MULTIPLIED and DIVIDED below, so a `08` would abort the wrapper between the boot
# and the approval — the session runs and sends 0 all day, and no telegram says so (#1353).
APPROVAL_WAIT_TRIES=$(positive_int "$APPROVAL_WAIT_TRIES" 120)
APPROVAL_WAIT_SLEEP_S=$(positive_int "$APPROVAL_WAIT_SLEEP_S" 10)
write_standing_approval() {
  local sl=$SESSION/session.log i=0 arc delay extra=0 tries=$APPROVAL_WAIT_TRIES
  if [ "$APPROVAL_TODAY_PRESENT" = 1 ]; then
    log "오늘($STAMP) 날짜 상시 승인이 이미 있다 — 쓰지 않는다 (재작성은 운영자의 --replace · 런북 §7.2-f)"
    return 0
  fi
  delay=$(session_day open-delay "$WT" "$WT/$PRODUCER_REL" 2>&1)
  case "$delay" in
  '' | *[!0-9]*)
    log "오늘 개장 지연을 읽지 못했다 — 상시 승인 대기는 기본 $((tries * APPROVAL_WAIT_SLEEP_S))s 그대로: $delay"
    ;;
  *)
    extra=$((delay / APPROVAL_WAIT_SLEEP_S))
    if [ "$extra" -gt 0 ]; then
      tries=$((tries + extra))
      log "개장이 정규보다 ${delay}s 늦다 (#924) — 상시 승인 대기를 $((tries * APPROVAL_WAIT_SLEEP_S))s 로 늘린다"
    fi
    ;;
  esac
  while [ "$i" -lt "$tries" ]; do
    grep -q 'render ok' "$sl" 2>/dev/null && break
    kill -0 "$runner_pid" 2>/dev/null || break
    sleep "$APPROVAL_WAIT_SLEEP_S"
    i=$((i + 1))
  done
  if ! grep -q 'render ok' "$sl" 2>/dev/null; then
    if kill -0 "$runner_pid" 2>/dev/null; then
      log "no 'render ok' within $((tries * APPROVAL_WAIT_SLEEP_S))s — 상시 승인을 쓰지 않았다 (세션은 그대로 둔다)"
      notify "CP-3 tenant $DIR 상시 승인 못 씀 ($TODAY) — render ok 가 오지 않았다. 승인 없이는 송신 0
세션 $SESSION (session.log)"
    else
      log "세션이 render ok 전에 끝났다 — 상시 승인을 쓰지 않았다"
    fi
    return 0
  fi
  # PYTHONDONTWRITEBYTECODE, like the wrapper's other in-tree calls: a
  # `__pycache__` the wrapper itself left behind would make the next day's
  # `git worktree remove` refuse this tree as untracked-dirty.
  (
    cd "$WT" &&
      PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=tos/runtime/src:tos/src "$PY" -c \
        'import sys;from tos_runtime.compose.cli import main;sys.exit(main(sys.argv[1:]))' \
        write-standing-approval --config-dir "$SESSION/render" \
        --custody-root "$CUSTODY_ROOT" --environment-label paper --trading-date "$TODAY"
  ) >"$SESSION/approval.out" 2>&1
  arc=$?
  log "write-standing-approval rc=$arc ($SESSION/approval.out)"
  [ "$arc" = 0 ] && return 0
  notify "CP-3 tenant $DIR 상시 승인 쓰기 실패 ($TODAY) rc=$arc — 승인 없이는 송신 0
세션 $SESSION (approval.out)"
  return 0
}

# --------------------------------------- the session-end check's record ------
#
# Two callers write this one document — the step-6c check at the end of a session
# and the «nobody checked that session» report below — so its shape has ONE
# author.
#
# write_session_end_check SESSION_DIR TRADING_DATE OUTCOME RC HELD_QTY OPEN_COUNT
# [REASON] — one small document in a SESSION directory, so `sts tos day` can read
# that evening's verdict later. Atomic (rename within the directory) and 0600.
# RC and the two counts are JSON values, so `null` is what «no number» is spelled
# as; REASON is empty for an ordinary check and a bare word (`interrupted` ·
# `tool_absent`) when the check did not run at all.
#
# NOT into the leaf: the evidence store belongs to the runtime, and a wrapper
# writing rows into it would be a second author of that tenant's evidence chain.
# The trial plan's «증거 행 하나» (A4) is THIS record (§7.2-f-2).
# A failure to write it is one log line — it cannot fail the session either.
write_session_end_check() {
  local sdir=$1 day=$2 reason=${7:-} reason_json=null
  local tmp=$sdir/.session_end_check.json.tmp dest=$sdir/session_end_check.json
  if [ -n "$reason" ]; then reason_json="\"$reason\""; fi
  {
    printf '{"schema": "tos-cp3-session-end-check/1"'
    printf ', "tenant": "%s", "symbol": "%s"' "$DIR" "$SYMBOL"
    printf ', "trading_date": "%s"' "$day"
    printf ', "checked_at": "%s"' "$(TZ=Asia/Seoul date '+%FT%T+09:00')"
    printf ', "outcome": "%s", "rc": %s' "$3" "${4:-null}"
    printf ', "holding_qty": %s' "${5:-null}"
    printf ', "open_order_count": %s' "${6:-null}"
    printf ', "reason": %s}\n' "$reason_json"
  } >"$tmp" 2>/dev/null || {
    log "SESSION-END 기록 실패 — $tmp 를 쓸 수 없다 (판정은 위 로그 줄이 정본)"
    return 0
  }
  chmod 600 "$tmp" 2>/dev/null
  mv -f "$tmp" "$dest" 2>/dev/null ||
    log "SESSION-END 기록 실패 — $dest 로 옮기지 못했다 (판정은 위 로그 줄이 정본)"
  return 0
}

# runner_alive SESSION_DIR — is the runner that session recorded still running?
# The STOCK branch writes `runner.pid` in the same breath as it starts the runner,
# so a session directory with no readable pid has nothing running for it either.
#
# `kill -0` alone does not answer it: pids are reused, so the number a cut session
# left behind can belong to something else by the next morning. The identity is
# confirmed from /proc the same way tools/tos_cp3/ops/restart_stock_tenant.sh
# confirms it before sending a TERM — an unreadable or different cmdline is «not
# the runner», which here means the session is reported, not skipped.
#
# SAFETY: 재사용된 pid 를 이 세션의 러너로 읽지 않는다 — 끊긴 세션이 「아직 돈다」로 보이면 그 저녁은 보유가 남았는지 아무도 묻지 않은 채 조용히 지나간다
runner_alive() {
  local pid cmdline
  pid=$(head -1 "$1/runner.pid" 2>/dev/null | tr -d '[:space:]')
  case $pid in '' | *[!0-9]*) return 1 ;; esac
  kill -0 "$pid" 2>/dev/null || return 1
  cmdline=$(tr '\0' ' ' <"/proc/$pid/cmdline" 2>/dev/null) || cmdline=
  case $cmdline in *run_tenant_session.sh*) return 0 ;; esac
  return 1
}

# last_known_holding SESSION_DIR TRADING_DATE — that session's LAST KNOWN holding,
# into $LAST_HOLDING_LINE, one line for the interrupted report below.
#
# From the EVIDENCE already on disk, never the broker: this runs the morning after
# (or at `@reboot`), where a balance read would be about another trading day's
# book. The reader is the day report (`day_report.py --json`), the same tool the
# session's own tail runs — its `holding_at_close` is the 증거의 마감 보유, so the
# quantity in the telegram is the one `sts tos day` shows for that day. Run from
# THAT session's own worktree, like step 6c, and bounded: the second caller below
# is in front of the morning's boot.
#
# The number is NOT written into session_end_check.json. That record's
# `holding_qty` is the BROKER's answer, and the day report refuses a day whose
# evidence and broker reading disagree (day_report._end_check_disagrees).
# SAFETY: 증거의 보유를 종료 점검 기록의 `holding_qty` 로 적지 않는다 — 그러면 하루 보고서가 증거를 증거와 대조하는 셈이어서, 브로커와 갈린 날이 조용히 「일치」로 지나간다
#
# WHAT THE SELECTOR BELOW DEMANDS BEFORE IT BELIEVES A NUMBER. `holding_at_close`
# is 0 in three different situations, and only one of them is «비었다» (measured
# against the real day report on synthetic state, #1366 리뷰 HIGH):
#   ① 증거를 읽었고 보유가 0      → tenant `error` null · 그 날에 선 세대 있음
#   ② 잎의 evidence 를 못 열었다  → tenant `error` 있음 · `generations` 빈 목록
#   ③ 잎이 아예 없다(빈 state)    → tenant `error` null · `generations` 빈 목록
# ②③ 에서 `_holding` 은 읽은 세대만 더하므로 0 을 답한다. 그래서 수는 그 날에 **선**
# 세대(`from` ≤ 그 거래일)가 문서에 있을 때만 수로 받는다. 세대가 서 있는데 그 날의
# 기록만 없는 날(이월)은 받는다 — 이월이 바로 「마지막으로 아는 보유」다.
# SAFETY: 세지 못한 0 을 아는 수로 적지 않는다 — 「보유 0주」 는 비었다는 보고이고, 그것이 이 알림이 막으려던 침묵과 같아진다 (#1366 리뷰 HIGH)
#
# AND WHEN IT ADDS «이전 잎 미청산». `_holding` 은 그 날 기록을 가진 세대를 **모두** 더하므로
# (`_attributed`), 그 날에 기록이 있는 세대의 미청산은 이미 `holding_at_close` 안에 있다.
# 모르는 수는 잎을 바꾼 날 **그 날 앞에서 끝난** 이전 세대의 것 하나뿐이다. 실측(실제
# `day_report.build_document`, 합성 state, 세대 교체 시나리오):
#   잎 교체일    generations=[{to 2026-12-04, open_quantity_end 1}, {live from 2026-12-07}]
#                 · 2026-12-07 행 `holding_at_close` 0   → 그 1 은 어디에도 없다. 말한다.
#   같은 날 재시작 generations=[{from·to 2026-12-03, 1}, {live from·to 2026-12-03, 1}]
#                 · 2026-12-03 행 `holding_at_close` 2   → 그 1 은 이미 2 안에 있다. 말하지 않는다.
# SAFETY: 그 날 기록이 있는 세대의 미청산을 다시 더하지 않는다 — 장중 재시작한 날의 알림이 원장 합의 두 배를 보유로 적고, 운영자가 있지도 않은 수량을 찾으러 간다 (#1402 리뷰 HIGH)
# 바로 앞 세대 하나만 본다: 미청산을 남기고 보관된 옛 세대가 있으면 그 뒤로 끊긴 날마다 같은
# 줄이 다시 붙어, 정작 그 날 생긴 미청산이 그 소음에 묻힌다 (#1402 리뷰 MEDIUM).
#
# The report's own rc is NOT the gate: rc 1 is «셀 수 없는 것이 하나 있다», and it
# is raised by another tenant's day or by an end-check disagreement just as often
# as by this one — the document is whole either way, so the tenant's own cells
# decide.
HOLDING_READ_CEILING_S=${CP3_DAILY_HOLDING_READ_CEILING_S:-30}
# `timeout 0s` disables the ceiling, and a `08` would be an octal abort here.
HOLDING_READ_CEILING_S=$(positive_int "$HOLDING_READ_CEILING_S" 30)

last_known_holding() {
  local sdir=$1 day=$2 tree out err answer rest qty open_n carried read_rc
  # SAFETY: 읽지 못한 보유를 줄에서 빼지 않는다 — 끊긴 세션의 알림은 운영자가 손으로 정리할 유일한 계기이고, 침묵은 「보유 없음」으로 읽힌다 (2026-12-04 · #1359)
  LAST_HOLDING_LINE='보유를 읽지 못했다 — 계좌를 직접 확인'
  tree=$STATE/measure/wt-cp3-${sdir##*/}
  if [ ! -f "$tree/tools/tos_cp3/day_report.py" ]; then
    log "SESSION-END INTERRUPTED 보유를 읽지 못했다 — $tree/tools/tos_cp3/day_report.py 가 없다"
    return 0
  fi
  out=$sdir/last-holding.out
  err=$sdir/last-holding.err
  log "SESSION-END INTERRUPTED 보유 읽기 — 하루 보고서 $day (디스크만 · 상한 ${HOLDING_READ_CEILING_S}s · 코드 $tree)"
  timeout --kill-after=5s "${HOLDING_READ_CEILING_S}s" \
    "$PY" "$tree/tools/tos_cp3/day_report.py" --json \
    --from "$day" --to "$day" --state-dir "$STATE" >"$out" 2>"$err"
  read_rc=$?
  answer=$("$PY" -P -c 'import json, sys
with open(sys.argv[1], encoding="utf-8") as fh:
    document = json.load(fh)
day = sys.argv[3]
found = [t for t in document["tenants"] if t["tenant"] == sys.argv[2]]
tenant = found[0] if len(found) == 1 else None
rows = [] if tenant is None else [d for d in tenant["days"] if d["date"] == day]
stood = [] if tenant is None else [
    g for g in tenant["generations"] if g.get("from") and g["from"] <= day
]
carried = 0
if len(stood) > 1 and stood[-1].get("from") == day:
    previous = stood[-2]
    if previous.get("to") and previous["to"] < day:
        carried = max(int(previous["open_quantity_end"]), 0)
if tenant is None:
    print("no|문서에 이 tenant 의 항목이 하나로 있지 않다")
elif tenant.get("error"):
    print("no|%s" % tenant["error"])
elif not stood:
    print("no|그 거래일에 선 잎 세대가 문서에 없다 — 증거를 읽지 못했다")
elif len(rows) != 1:
    print("no|그 거래일의 행이 문서에 하나로 있지 않다")
else:
    print("held|%s|%s|%s" % (
        rows[0]["holding_at_close"], len(rows[0]["unresolved"]), carried
    ))' \
    "$out" "$TREE" "$day" 2>>"$err")
  case $answer in
  held\|*\|*\|*)
    rest=${answer#held|}
    qty=${rest%%|*}
    rest=${rest#*|}
    open_n=${rest%%|*}
    carried=${rest#*|}
    ;;
  *)
    log "SESSION-END INTERRUPTED 보유를 읽지 못했다 — ${answer#no|} (하루 보고서 rc=$read_rc · $out · $err)"
    return 0
    ;;
  esac
  case $qty$open_n$carried in '' | *[!0-9]*)
    log "SESSION-END INTERRUPTED 보유를 읽지 못했다 — 수량·미해결·이전 잎 미청산이 수가 아니다 (하루 보고서 rc=$read_rc · $out · $err)"
    return 0
    ;;
  esac
  log "SESSION-END INTERRUPTED 보유 ${qty}주 · 미해결 ${open_n}건 · 이전 잎 미청산 ${carried}주 — 증거의 마감 보유 ($day · $out)"
  LAST_HOLDING_LINE="마지막으로 아는 보유 ${qty}주"
  # 보유는 아무도 관측하지 못한 체결을 빼고 센다 — 미해결 시도가 있으면 그 수도 말한다.
  [ "$open_n" -gt 0 ] && LAST_HOLDING_LINE="$LAST_HOLDING_LINE · 미해결 ${open_n}건"
  # SAFETY: 잎을 바꾼 날, 그 날 앞에서 끝난 이전 잎의 미청산은 그 날 행에도 새 잎 장부에도 없다 — 말하지 않으면 끊긴 세션의 「보유 0주」 가 그 수량을 비었다고 보고한다 (#1368)
  [ "$carried" -gt 0 ] && LAST_HOLDING_LINE="$LAST_HOLDING_LINE · 이전 잎 미청산 ${carried}주"
  LAST_HOLDING_LINE="$LAST_HOLDING_LINE (세션이 끊기기 전 기록 · 브로커 조회가 아니다)"
  return 0
}

# report_interrupted_session SESSION_DIR TRADING_DATE — a STOCK session that ended
# without the step-6c check ever running: a host reboot or a killed wrapper takes
# the whole tail of this script with it. One telegram, one `unknown` record, and
# the record's presence is what makes it once-only.
#
# It asks NO broker: this path runs the morning after (or at `@reboot`), when the
# answer would be about a different trading day's book. «모름» is the answer, and
# the operator's hand check (§7.2-f-2) is the next step. The telegram still carries
# the LAST KNOWN holding off the evidence on disk (`last_known_holding` above), and
# says so when it could not be read — the operator is not told to go and look
# without being told what that session was last seen holding (#1359).
#
# It reports only a session whose own directory carries `.end_check_expected` —
# the marker the run path below writes for a STOCK session it will itself check.
#
# SAFETY: 끊긴 세션을 조용히 넘기지 않는다 — 운영자는 침묵을 「평탄」으로 읽고, 종료 점검이 아예 돌지 않은 저녁은 보유가 남았는지 아무도 묻지 않은 저녁이다
report_interrupted_session() {
  local sdir=$1 day=$2
  # SAFETY: 지문 없는 세션은 보고하지 않는다 — 이 기능 전의 세션에는 종료 점검을 돌릴 래퍼가 없었고, 거기에 `unknown` 기록을 쓰면 이미 지난 그 날이 `sts tos day` 에서 깨끗한 날에서 빠진다 (#1214 부터 restart_stock_tenant.sh 가 띄운 세션은 지문을 쓰고 대기자를 남기므로 보고 대상이다)
  [ -e "$sdir/.end_check_expected" ] || return 0
  [ -e "$sdir/session_end_check.json" ] && return 0
  log "SESSION-END INTERRUPTED $SYMBOL $day — 세션이 종료 점검 없이 끝났다 ($sdir)"
  write_session_end_check "$sdir" "$day" unknown null null null interrupted
  last_known_holding "$sdir" "$day"
  notify "CP-3 tenant $DIR 세션이 끊겼다 — 종료 점검이 돌지 않았다 ($day)
$SYMBOL 이 평탄한지 알 수 없다 — 그 세션은 종료 점검 전에 끝났다(호스트 재부팅 · 래퍼 강제종료). 평탄으로 보지 않는다.
$SYMBOL $LAST_HOLDING_LINE
할 일: 다음 장중에 $SYMBOL 의 보유·미체결을 손으로 확인한다 — 런북 §7.2-f-2
세션 $sdir"
  return 0
}

# previous_stock_session — this tenant's most recent session directory that is NOT
# today's, into $PREV_SESSION (its trading date into $PREV_SESSION_DAY). rc 1 when
# there is none.
#
# Ordered by trading DATE and then run number, never by directory NAME: a plain
# name sort puts `…-r2-<어제>` after `…-r1-<오늘>`, so the newest session would be
# the one it skips. The run number is compared as a NUMBER for the same reason one
# step down: as text `r10` stands before `r9`, so the newest run of a day that was
# restarted ten times would be the one it skips. The glob is the session twin of
# $WT_OLD_GLOB — it needs a literal `-r` where another tenant's name has a digit,
# so `stock-r*` cannot reach `stock-000660-r1-…`.
previous_stock_session() {
  PREV_SESSION=
  PREV_SESSION_DAY=
  local dir name stamp run best_stamp= best_run=
  for dir in "$STATE"/cp3-sessions/"$lc"-r*-2*; do
    [ -d "$dir" ] || continue
    [ "$dir" = "$SESSION" ] && continue
    name=${dir##*/}
    stamp=${name##*-}
    case $stamp in [0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]) ;; *) continue ;; esac
    run=${name%-*}
    run=${run##*-r}
    case $run in '' | *[!0-9]*) continue ;; esac
    run=$((10#$run))
    if [ -z "$best_stamp" ] || [ "$stamp" -gt "$best_stamp" ] ||
      { [ "$stamp" -eq "$best_stamp" ] && [ "$run" -gt "$best_run" ]; }; then
      best_stamp=$stamp
      best_run=$run
      PREV_SESSION=$dir
      PREV_SESSION_DAY=${stamp:0:4}-${stamp:4:2}-${stamp:6:2}
    fi
  done
  [ -n "$PREV_SESSION" ]
}

# --- the session-end flat check (trial plan A4 · runbook §7.2-f-2) ----------
#
# Why: a stock tenant's exit that was never filled — or an order that ended in a
# state nobody read — carries that position into the next trading day in silence.
# The new leaf then reads `side FLAT` while the account holds shares, so the
# remaining position's stop can never fire (§7.2-f-1 ①). Until this, the only
# detection was the operator's own `mock_flat_check` at restart time, i.e.
# nothing at all on a day nobody restarted anything.
#
# Same discipline as the exports above: GET only, nothing is SENT (no order, no
# cancel), `timeout`-wrapped, and its verdict is logged and never allowed to
# change `$rc` — a not-flat evening is an alert, not a failed session.
#
# WHICH TREE: $WT, the session worktree at the session revision, with
# PYTHONPATH=$WT and `-P`, exactly how the market-open gate above is run. Not
# $MAIN's working tree (whatever branch that is on) and not the host copy of this
# script.
# SAFETY: 점검은 세션이 돈 그 리비전의 코드로 돌린다 — 「그 주문이 아직 책에 남아 있다」의 판정(#948)이 세션이 쓴 것과 갈라지면 그 저녁의 평탄 판정은 어느 리비전의 것도 아니다
#
# The account is the one the session traded on, and is never derived here: the
# fingerprint comes from $CP3_EXPECT_ACCOUNT_FP or the host file, the credentials
# from the same $MAIN/.env.mock the session got, and the pace window from the
# same $TRANSPORT_CONFIG — so this read takes its slots from the queue the other
# tenants' sessions are still pacing through (#1161).
#
# THE TOKEN IS THE APP KEY'S, NOT THE TENANT'S (#1125, the same reading the stock
# boot stagger above is built on). The three stock tenants stop at the same minute,
# so without a shared cache each evening's check issues its own token for the one
# 모의 app key — and KIS issues at most one per minute per app key, which made two
# of three fail. Three things, together: ONE host cache directory the checks share
# (the first issues, the others read it), the tenant's OWN boot stagger before the
# first attempt, and a retry pause that is longer than KIS's window.
# SAFETY: 세 tenant 가 각자 토큰을 발급하면 KIS 분당 1회 제한에 서로 부딪혀 둘이 실패하고, 매 저녁 「모름」 알림 두 통이 와서 진짜 미평탄 저녁이 그 소음에 묻힌다
FLAT_CHECK_TRIES=${CP3_DAILY_FLAT_CHECK_TRIES:-3}
FLAT_CHECK_SLEEP_S=${CP3_DAILY_FLAT_CHECK_SLEEP_S:-${BOOT_OFFSET_S:-70}}
FLAT_CHECK_CEILING_S=${CP3_DAILY_FLAT_CHECK_CEILING_S:-600}
FLAT_CHECK_STAGGER_S=${CP3_DAILY_FLAT_CHECK_STAGGER_S:-${BOOT_DELAY_S:-0}}
# `timeout 0s` disables the ceiling, so 0 and non-numbers fall back to the default.
case $FLAT_CHECK_TRIES in '' | *[!0-9]* | 0) FLAT_CHECK_TRIES=3 ;; esac
case $FLAT_CHECK_SLEEP_S in '' | *[!0-9]*) FLAT_CHECK_SLEEP_S=70 ;; esac
# The CEILING is the one of the four this script SUBTRACTS from, so a `08` here would abort
# the wrapper mid-check: no record, no telegram, no day export for that evening (#1353).
FLAT_CHECK_CEILING_S=$(positive_int "$FLAT_CHECK_CEILING_S" 600)
case $FLAT_CHECK_STAGGER_S in '' | *[!0-9]*) FLAT_CHECK_STAGGER_S=0 ;; esac
ACCOUNT_FP_FILE=${CP3_DAILY_ACCOUNT_FP_FILE:-$HOME/.config/kis-probes/cp3-stock-account-fp}
FLAT_CHECK_TOKEN_CACHE=${CP3_DAILY_FLAT_CHECK_TOKEN_CACHE:-$STATE/flat-check-token}

# resolve_account_fp — the ONE account this check may read, into $ACCOUNT_FP.
# rc 0 with the 12 hex; rc 1 with $ACCOUNT_FP_ERROR saying why (the caller logs
# and alerts). $ACCOUNT_FP_SOURCE names where it came from, never its value.
#
# SAFETY: 지문을 .env.mock 의 계좌번호에서 계산하지 않는다 — 그러면 도구의 계좌 대조가 같은 파일과 자기를 비교하는 셈이어서, 배선이 다른 계좌를 가리킨 날에도 통과한다
resolve_account_fp() {
  ACCOUNT_FP=
  ACCOUNT_FP_SOURCE=
  ACCOUNT_FP_ERROR=
  local raw
  if [ -n "${CP3_EXPECT_ACCOUNT_FP:-}" ]; then
    raw=$CP3_EXPECT_ACCOUNT_FP
    ACCOUNT_FP_SOURCE='$CP3_EXPECT_ACCOUNT_FP'
  elif [ -f "$ACCOUNT_FP_FILE" ] && [ -r "$ACCOUNT_FP_FILE" ]; then
    # `#` lines are where the operator writes which account this is.
    raw=$(sed -e 's/#.*//' "$ACCOUNT_FP_FILE" 2>/dev/null) || raw=
    ACCOUNT_FP_SOURCE=$ACCOUNT_FP_FILE
  else
    ACCOUNT_FP_ERROR="계좌 지문이 없다 — \$CP3_EXPECT_ACCOUNT_FP 도 비어 있고 $ACCOUNT_FP_FILE 도 읽을 수 없다 (만드는 법은 런북 §7.2-f-2)"
    return 1
  fi
  # Two lines leave 24 characters here, which the length check below refuses —
  # the same reading the 운영 구간 고정 file gets.
  raw=$(printf '%s' "$raw" | tr -d '[:space:]' | tr 'A-F' 'a-f')
  case "$raw" in
  '' | *[!0-9a-f]*)
    ACCOUNT_FP_ERROR="계좌 지문이 hex 가 아니다 (출처 $ACCOUNT_FP_SOURCE · 값은 찍지 않는다)"
    return 1
    ;;
  esac
  [ "${#raw}" = 12 ] || {
    ACCOUNT_FP_ERROR="계좌 지문이 12자가 아니다 (${#raw}자 · 출처 $ACCOUNT_FP_SOURCE)"
    return 1
  }
  ACCOUNT_FP=$raw
  return 0
}

# session_end_check — step 6c, and the whole body of the `--session-end-check`
# mode (#1214). TWO callers: the run path below, right after the end-of-session
# exports, and the waiter tools/tos_cp3/ops/restart_stock_tenant.sh leaves behind
# for the session it starts in the background. ONE author, so a hand restart's
# evening is judged, recorded and alerted exactly like a cron one.
# Reads $SESSION · $WT · $TODAY and this tenant's coordinates, writes only into
# that session directory, and cannot change any caller's exit code.
session_end_check() {
  # $END_CHECK_SUMMARY — this evening's verdict for the LAST telegram of the day
  # (step 7), empty when there is nothing that line has to carry: a flat evening,
  # and a futures tenant that has no broker to ask.
  # SAFETY: 이 요약은 여기서 비워 시작한다 — 초기화하지 않으면 cron 환경이 실어 보낸 값 하나로 평탄한 저녁의 마지막 알림이 「평탄하지 않다」로 나간다
  END_CHECK_SUMMARY=
  if [ "$MARKET" != stock ]; then
    # Synthetic futures: the venue is the runtime's own ledger, so there is no
    # broker to ask what is left. Nothing else happens here.
    log "SESSION-END SKIPPED — $DIR 은 synthetic 선물 tenant 다: 잔고를 물어볼 브로커가 없다"
  elif [ ! -f "$WT/tools/tos_cp3/ops/mock_flat_check.py" ]; then
    log "SESSION-END SKIPPED — $WT/tools/tos_cp3/ops/mock_flat_check.py 가 이 $SESSION_REF_LABEL 리비전에 없다 (세션 결과에는 영향 없다)"
    # SAFETY: 점검 도구가 없는 저녁을 로그 한 줄로만 남기지 않는다 — 침묵은 「평탄」으로 읽히고, 그러면 그날 보유가 남았는지 아무도 묻지 않은 것이 된다
    write_session_end_check "$SESSION" "$TODAY" unknown null null null tool_absent
    END_CHECK_SUMMARY='돌리지 못했다 (모름)'
    notify "CP-3 tenant $DIR 세션 종료 점검 — 돌리지 못했다 (모름) ($TODAY)
$SYMBOL 이 평탄한지 알 수 없다 — 이 $SESSION_REF_LABEL 리비전에 점검 도구가 없다. 평탄으로 보지 않는다.
할 일: 다음 장중에 $SYMBOL 의 보유·미체결을 손으로 확인한다 — 런북 §7.2-f-2
세션 $SESSION"
  elif ! resolve_account_fp; then
    log "SESSION-END UNKNOWN $SYMBOL rc=2 — $ACCOUNT_FP_ERROR"
    write_session_end_check "$SESSION" "$TODAY" unknown 2
    END_CHECK_SUMMARY='잔고를 확인하지 못했다 (모름) rc=2'
    notify "CP-3 tenant $DIR 세션 종료 점검 — 잔고를 확인하지 못했다 (모름) ($TODAY) rc=2
$SYMBOL 이 평탄한지 알 수 없다 — 어느 계좌를 읽어도 되는지 알 수 없어 조회하지 않았다. 평탄으로 보지 않는다.
할 일: 계좌 지문을 넣고(런북 §7.2-f-2) 다음 장중에 $SYMBOL 의 보유·미체결을 손으로 확인한다.
세션 $SESSION"
  else
    flat_out=$SESSION/flat-check.out
    flat_rc=0
    flat_try=0
    flat_started=$SECONDS
    # ONE directory for the host's stock tenants, created here so no tenant has to
    # find it: `shared/kis/auth.py` writes `<dir>/stock/.kis_token_mock` at 0600
    # under an exclusive-create open, and reads it back only when its `app_key`
    # matches. 0700 and outside both the session directory and the repo — the token
    # is a credential: it is never logged and never exported.
    # Not the RUNTIME's cache (`$ST/kis-mock-token/stock-mock.json`, #1125): that one
    # is a different format under its own flock, and `mock_flat_check --help` says
    # why a probe never touches it — invalidating it yanks the token out from under a
    # running session.
    flat_token_cache=$FLAT_CHECK_TOKEN_CACHE
    if ! mkdir -m 700 -p "$flat_token_cache" 2>/dev/null; then
      log "SESSION-END 공용 토큰 캐시를 만들지 못했다 ($flat_token_cache) — 이번 점검은 세션 트리의 프로브 전용 캐시를 쓴다 (토큰 한 장을 더 발급한다)"
      flat_token_cache=
    fi
    if [ "$FLAT_CHECK_STAGGER_S" -gt 0 ]; then
      log "SESSION-END 시차 ${FLAT_CHECK_STAGGER_S}s — $SYMBOL 은 STOCK_SYMBOLS 의 ${STOCK_INDEX}번째다 (앞 tenant 가 발급한 토큰을 읽는다)"
      sleep "$FLAT_CHECK_STAGGER_S"
    fi
    while :; do
      flat_try=$((flat_try + 1))
      # The CEILING is for the whole check, not per attempt: each one gets what is
      # left of it, so three retries cannot hold this wrapper's flock for 3×240s.
      flat_budget=$((FLAT_CHECK_CEILING_S - (SECONDS - flat_started)))
      if [ "$flat_budget" -le 0 ]; then
        flat_rc=124
        log "SESSION-END 점검 예산 ${FLAT_CHECK_CEILING_S}s 를 다 썼다 (시도 $flat_try 전) — 모름으로 끝낸다"
        break
      fi
      log "SESSION-END CHECK $SYMBOL 시도 $flat_try/$FLAT_CHECK_TRIES (GET 전용 · 남은 예산 ${flat_budget}s · 코드 $WT · 지문 출처 $ACCOUNT_FP_SOURCE)"
      timeout --kill-after=5s "${flat_budget}s" \
        env PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$WT" \
        "$PY" -P -m tools.tos_cp3.ops.mock_flat_check "$SYMBOL" \
        --expect-account-fingerprint "$ACCOUNT_FP" \
        --env-file "$MAIN/.env.mock" \
        --transport-yaml "$TRANSPORT_CONFIG" \
        ${flat_token_cache:+--token-cache-dir "$flat_token_cache"} >>"$flat_out" 2>&1
      flat_rc=$?
      # Only rc 1 is retried: it is «the broker answered, but not with a reading
      # this tool may act on» (token, transport, an unreadable page). rc 2 is a
      # precondition and rc 0/3 are answers — repeating either spends the shared
      # app key's slots for nothing.
      [ "$flat_rc" = 1 ] || break
      [ "$flat_try" -lt "$FLAT_CHECK_TRIES" ] || break
      log "SESSION-END 잔고를 읽지 못했다 (rc=1) — ${FLAT_CHECK_SLEEP_S}s 뒤 다시"
      sleep "$FLAT_CHECK_SLEEP_S"
    done

    # The two numbers an alert has to carry, in the tool's own words. Scoped to the
    # LAST matching line, because retries append to the same file.
    # `holdings {'000660': 1}` is the whole account's non-zero rows, so only THIS
    # tenant's symbol is read out of it — the account's other symbols are another
    # tenant's business and never reach the channel.
    #
    # Three readings, not two: the row is a count, the row is THERE but not a count
    # this reads (a negative, a thousands separator, a shape the tool changed), or
    # the symbol has no row at all — which is the only one that means zero.
    # SAFETY: 수량을 읽지 못한 줄을 0 으로 떨어뜨리지 않는다 — 「보유 0주」 는 비었다는 보고이고, 남은 주식을 그렇게 적으면 이 점검이 막으려던 침묵과 같아진다
    flat_held=
    flat_open=
    flat_held_text=
    if grep -q '^holdings ' "$flat_out" 2>/dev/null; then
      flat_line=$(grep '^holdings ' "$flat_out" | tail -1)
      flat_held=$(printf '%s' "$flat_line" |
        sed -n "s/.*'$SYMBOL': \([0-9][0-9]*\).*/\1/p")
      if [ -n "$flat_held" ]; then
        flat_held_text="보유 ${flat_held}주"
      else
        case $flat_line in
        *"'$SYMBOL':"*) flat_held_text="보유 수량을 읽지 못했다" ;;
        *)
          flat_held=0
          flat_held_text="보유 0주"
          ;;
        esac
      fi
    fi
    if grep -q "^$SYMBOL open orders " "$flat_out" 2>/dev/null; then
      flat_open=$(grep "^$SYMBOL open orders " "$flat_out" | tail -1 |
        grep -o "'odno':" | wc -l | tr -d ' ')
    elif grep -q "^$SYMBOL flat " "$flat_out" 2>/dev/null; then
      flat_open=0
    fi

    case $flat_rc in
    0)
      # Quiet when fine: one log line, no telegram.
      log "SESSION-END flat $SYMBOL"
      write_session_end_check "$SESSION" "$TODAY" flat 0 "${flat_held:-null}" "${flat_open:-null}"
      ;;
    3)
      flat_left=$flat_held_text
      [ -n "$flat_open" ] && flat_left="${flat_left:+$flat_left · }미체결 주문 ${flat_open}건"
      flat_left=${flat_left:-남은 것이 보유인지 미체결 주문인지까지는 읽지 못했다}
      log "SESSION-END NOT-FLAT $SYMBOL — $flat_left"
      write_session_end_check "$SESSION" "$TODAY" not_flat 3 "${flat_held:-null}" "${flat_open:-null}"
      END_CHECK_SUMMARY="평탄하지 않다 ($flat_left)"
      notify "CP-3 tenant $DIR 세션 종료 점검 — 평탄하지 않다 ($TODAY)
$SYMBOL $flat_left
포지션이 다음 거래일로 넘어간다. 다음 장중에 정리 — 런북 §7.2-f-1
세션 $SESSION (session_end_check.json · flat-check.out)"
      ;;
    *)
      # SAFETY: 조회가 성공하지 않은 날을 평탄이라고 보고하지 않는다 — 「모름」을 「비었다」로 읽으면 익일 보유가 조용히 넘어가고, 이 점검이 있는 이유가 없어진다
      log "SESSION-END UNKNOWN $SYMBOL rc=$flat_rc"
      write_session_end_check "$SESSION" "$TODAY" unknown "$flat_rc" "${flat_held:-null}" "${flat_open:-null}"
      END_CHECK_SUMMARY="잔고를 확인하지 못했다 (모름) rc=$flat_rc"
      notify "CP-3 tenant $DIR 세션 종료 점검 — 잔고를 확인하지 못했다 (모름) ($TODAY) rc=$flat_rc
$SYMBOL 이 평탄한지 알 수 없다 — 평탄으로 보지 않는다.
할 일: 다음 장중에 $SYMBOL 의 보유·미체결을 손으로 확인한다 — 런북 §7.2-f-2
세션 $SESSION (flat-check.out)"
      ;;
    esac
  fi
}

# ---------------------------------------------------------------- preflight --
# Read-only: no lock, no fetch, no worktree, no telegram, writes nothing outside
# a mktemp file. Reads the calendar from the LOCAL session revision (fetch first)
# and the contract month from $MAIN's working tree.
if [ "$MODE" = preflight ]; then
  resolve_session_ref || { log "PREFLIGHT $SESSION_REF_ERROR"; exit 2; }
  ref=$(git -C "$MAIN" rev-parse --short=12 "$SESSION_REF" 2>/dev/null) || {
    log "PREFLIGHT $SESSION_REF_LABEL not found in $MAIN"; exit 2; }
  cal=$(mktemp) || exit 2
  pcfg=$(mktemp) || exit 2
  # The readers come from the session revision too, like the files they read — never
  # from $MAIN's working tree, whatever branch that is on (#963 review LOW-2).
  rdr=$(mktemp -d) || exit 2
  trap 'rm -f "$cal" "$pcfg"; rm -rf "$rdr"' EXIT
  git -C "$MAIN" show "$SESSION_REF:$CAL_REL" >"$cal" 2>/dev/null || {
    log "PREFLIGHT $CAL_REL missing at $SESSION_REF_LABEL $ref"; exit 2; }
  git -C "$MAIN" show "$SESSION_REF:$PRODUCER_REL" >"$pcfg" 2>/dev/null || {
    log "PREFLIGHT $PRODUCER_REL missing at $SESSION_REF_LABEL $ref"; exit 2; }
  mkdir -p "$rdr/tools/tos_cp3/ops"
  # The `__init__.py` files make `$rdr/tools/tos_cp3` a REGULAR package, which is
  # what actually gives these extracted copies the last word: `$MAIN` is on the
  # interpreter's path too (editable install), and without them PEP 420 hands
  # `tools.tos_cp3` to $MAIN's package — the working tree this mode must not read
  # (#963 review LOW-2). Empty: the tracked ones are docstring-only.
  : >"$rdr/tools/tos_cp3/__init__.py"
  : >"$rdr/tools/tos_cp3/ops/__init__.py"
  for _rel in tools/tos_cp3/session_day.py tools/tos_cp3/ops/market_open.py; do
    git -C "$MAIN" show "$SESSION_REF:$_rel" >"$rdr/$_rel" 2>/dev/null || {
      log "PREFLIGHT $_rel missing at $SESSION_REF_LABEL $ref"; exit 2; }
  done
  # `--cache-only`: this mode writes nothing outside its mktemp files and issues no
  # token, so it reports the day's CACHED broker answer (the morning cron's) and
  # otherwise the calendar's. It never spends a second KIS call of the day.
  mreason=$(market_open "$rdr" "$cal" --cache-only 2>&1)
  mrc=$?
  case $mrc in
  0) open=OPEN ;;
  # Both closed codes, and NEITHER notifies here: this mode is read-only, so it
  # must not spend the day's one unlisted-closure message either.
  "$MARKET_CLOSED" | "$MARKET_CLOSED_UNLISTED") open=CLOSED ;;
  *) log "PREFLIGHT calendar check failed (rc=$mrc): $mreason"; exit 2 ;;
  esac
  if [ "$open" = OPEN ]; then
    win=$(session_day show "$rdr" "$pcfg" "$cal" 2>&1) || {
      log "PREFLIGHT session window unreadable: $win"; exit 2; }
    stop=${STOP_AT:-$(session_day stop-at "$rdr" "$pcfg" "$cal" 2>&1)} || {
      log "PREFLIGHT stop time unreadable: $stop"; exit 2; }
    log "PREFLIGHT session $win · stop_at=$stop$([ -n "$STOP_AT" ] && echo ' (CP3_DAILY_STOP_AT)')"
  fi
  if [ "$MARKET" = stock ]; then
    # A stock symbol does not roll: it comes from this call's own argument, and the runner
    # checks it against the tree's `RENDER.yaml` instrument.pattern before the producer
    # starts. The env example must therefore REFER to it rather than name one — a hand-edit
    # that hardcoded a symbol there would send every tenant's session at that one symbol's
    # tree, which the pattern check would refuse mid-session rather than here. Read from the
    # session revision, like the files above, so this never reports $MAIN's working tree.
    inst=$SYMBOL
    env_inst=$(git -C "$MAIN" show "$SESSION_REF:$STOCK_ENV_REL" 2>/dev/null |
      sed -n 's/^TENANT_INSTRUMENT=//p' | tail -1)
    [ -n "$env_inst" ] || {
      log "PREFLIGHT TENANT_INSTRUMENT not found in $SESSION_REF:$STOCK_ENV_REL"; exit 2; }
    # The `:?` guard is part of the value: without it a session whose TOS_STOCK_SYMBOL was
    # never exported would quietly render `cp3-setup-d-stock-` and fail later and vaguer.
    [ "$env_inst" = "$STOCK_ENV_INSTRUMENT_REF" ] || {
      log "PREFLIGHT $SESSION_REF:$STOCK_ENV_REL sets TENANT_INSTRUMENT=$env_inst, not $STOCK_ENV_INSTRUMENT_REF — a run would send every stock tenant at one symbol; refusing"
      exit 2; }
    kd=$(stock_transport_keydiff)
    case $? in
    0) log "PREFLIGHT transport config keys = 정본 ($TRANSPORT_CONFIG)" ;;
    1)
      log "PREFLIGHT transport config keys DIFFER from $SESSION_REF:$SETUP_REL — a run would refuse (송신 0):"
      printf '%s\n' "$kd"
      ;;
    *) log "PREFLIGHT transport config not comparable — a run would refuse: $kd" ;;
    esac
    # Read-only: says what the run WOULD do with the approval slot, moves nothing.
    slot=$(approval_slot "$APPROVAL_FILE")
    case $? in
    0) case "$slot" in
      absent) log "PREFLIGHT standing approval slot free — the run writes today's after 'render ok'" ;;
      today) log "PREFLIGHT standing approval slot already carries $STAMP — the run would keep it and write nothing" ;;
      *) log "PREFLIGHT standing approval slot carries ${slot#stale } — the run would archive it to $APPROVAL_ARCHIVE/standing-session.${slot#stale }.yaml" ;;
      esac ;;
    *) log "PREFLIGHT standing approval slot not readable — a run would refuse: $slot" ;;
    esac
  else
    inst=$(PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=$MAIN "$PY" -c 'import datetime, sys
from shared.instruments.futures import get_front_month_code
print(get_front_month_code(product="mini", target_date=datetime.date.fromisoformat(sys.argv[1])))' "$TODAY" 2>&1) || {
      log "PREFLIGHT front-month lookup failed: $inst"; exit 2; }
  fi
  leaf=$DATA_PARENT/$inst
  # Which revision, said out loud: the pinned form names the file, so a surprising
  # preflight answer points at the one thing to look at. Unpinned keeps the old line.
  if [ -n "$SESSION_REF_PINNED" ]; then
    log "PREFLIGHT date=$TODAY market=$open ($mreason) revision $ref (PINNED by $SESSION_REF_FILE) instrument=$inst"
    log "PREFLIGHT origin/main is $SESSION_REF_AHEAD commit(s) ahead of the pin"
  else
    log "PREFLIGHT date=$TODAY market=$open ($mreason) origin/main=$ref instrument=$inst"
  fi
  log "PREFLIGHT data parent $DATA_PARENT $([ -d "$DATA_PARENT" ] && echo present || echo MISSING)"
  log "PREFLIGHT leaf $leaf $([ -d "$leaf" ] && echo 'present (continues)' || echo 'absent (first session genesis)')"
  log "PREFLIGHT session dir $SESSION $([ -e "$SESSION" ] && echo 'EXISTS (run would refuse)' || echo free)"
  log "PREFLIGHT worktree $WT $([ -e "$WT" ] && echo 'EXISTS (run would refuse)' || echo free)"
  exit 0
fi

# ------------------------------------------- --session-end-check (#1214) -----
# The step-6c check for a session THIS call did not start. The one caller is the
# waiter tools/tos_cp3/ops/restart_stock_tenant.sh leaves behind: that script
# starts its session in the BACKGROUND and returns, so the wrapper's own tail —
# exports, step-6c check, day report — never runs for a 장중 재시작 (r2…), and
# `sts tos day` left those evenings at `end_check: null`. Now the same block
# judges them, from the same session worktree, with the same record and alerts.
#
# It takes NO flock: it waits out a whole session and the lock belongs to the
# morning's regular run. Nothing it does needs exclusion — the broker read is
# GET only and the record it writes is that session's own.
# Its exit code is always 0: there is no caller left to report it to.
#
# ⚠ No fetch and no worktree: it reads the tree the restart script already made.
# A tree that is gone by then is the check's own `tool_absent` 모름, loud.
if [ "$MODE" = endcheck ]; then
  # 12 hours covers any session this mode can be asked to wait out (a restart at
  # the open stops at 15:40), and bounds a runner that never dies.
  END_CHECK_WAIT_CEILING_S=${CP3_DAILY_END_CHECK_WAIT_CEILING_S:-43200}
  END_CHECK_WAIT_POLL_S=${CP3_DAILY_END_CHECK_WAIT_POLL_S:-60}
  # The poll is ADDED UP below, so a `08` here would abort this waiter mid-wait and
  # that session's evening would go unchecked (#1352 리뷰 2라운드).
  END_CHECK_WAIT_CEILING_S=$(positive_int "$END_CHECK_WAIT_CEILING_S" 43200)
  END_CHECK_WAIT_POLL_S=$(positive_int "$END_CHECK_WAIT_POLL_S" 60)
  resolve_session_ref ||
    log "END-CHECK 운영 구간 고정을 읽지 못했다 (로그 문구만 영향받는다): $SESSION_REF_ERROR"
  [ -d "$SESSION" ] || {
    log "END-CHECK SKIP — 그 세션 디렉터리가 없다 ($SESSION) — r$RUN · $TODAY"
    exit 0
  }
  # The record's presence is the idempotence, the same reading the interrupted
  # report uses: a second waiter on one session must not ask the broker twice.
  [ -e "$SESSION/session_end_check.json" ] && {
    log "END-CHECK SKIP — 그 세션은 이미 점검 기록이 있다 ($SESSION/session_end_check.json)"
    exit 0
  }
  log "END-CHECK 대기 — $SESSION 의 러너가 끝나면 종료 점검을 돌린다 (상한 ${END_CHECK_WAIT_CEILING_S}s · ${END_CHECK_WAIT_POLL_S}s 간격)"
  end_check_waited=0
  while runner_alive "$SESSION"; do
    if [ "$end_check_waited" -ge "$END_CHECK_WAIT_CEILING_S" ]; then
      # SAFETY: 기다림에 상한을 둔다 — 멎은 러너 옆에서 영원히 도는 대기자는 그 세션의 저녁을 영원히 점검하지 않으면서 프로세스만 남긴다
      log "END-CHECK 포기 — 러너가 상한 ${END_CHECK_WAIT_CEILING_S}s 뒤에도 살아 있다 ($SESSION) — 점검하지 않았다"
      exit 0
    fi
    sleep "$END_CHECK_WAIT_POLL_S"
    end_check_waited=$((end_check_waited + END_CHECK_WAIT_POLL_S))
  done
  log "END-CHECK 러너가 끝났다 (${end_check_waited}s 기다렸다) — 종료 점검을 돌린다: $SESSION"
  session_end_check
  exit 0
fi

# ---------------------------------------------------------------------- run --
# The host cron (Ubuntu 3.0pl1) ignores CRON_TZ: the schedule is KST only because
# the host zone is. If that ever changes, the 08:38/08:40/08:53 lines fire at the
# wrong hour.
[ "$(date +%z)" = "+0900" ] || fail 2 "host zone is $(date +%z), not +0900 — cron times are not KST (CRON_TZ is ignored by this cron)"

# `--catch-up` gates b and d (#1038). Both before the lock and the fetch: a reboot
# catch-up that has nothing to do must cost nothing and must not alert. d first asks
# the cheapest question there is — a path — and asking it here is also what keeps a
# RUNNING session from being reported as `lock busy`: the live session holds the
# lock AND owns a session dir. The run path's own `$SESSION already exists` refusal
# below stays as the backstop for the race between these two lines.
mkdir -p "$LOCK_DIR" 2>/dev/null
# `.wrapper.lock`, not the `.lock` the 2026-10-22 hand-installed lines take with an
# OUTER flock: an outer and an inner flock on one path would refuse every call.
# Named BEFORE the catch-up gates, because gate d asks whether the lock is held
# (below) and only takes it further down.
LOCK=$LOCK_DIR/cp3-$lc-tenant-daily.wrapper.lock

if [ "$MODE" = catchup ]; then
  if [ "$(hhmm_min "$NOW")" -lt "$(hhmm_min "$CATCH_UP_AT")" ]; then
    log "CATCH-UP SKIP — 지금 $NOW 은 정규 cron 시각 $CATCH_UP_AT 전이다; 그 줄이 발화한다"
    exit 0
  fi
  if [ -e "$SESSION" ]; then
    log "CATCH-UP SKIP — 오늘 세션 디렉터리가 이미 있다 ($SESSION); 끊긴 세션을 자동 재기동하지 않는다 (RUN=2 는 운영자 결정 · 런북 §7.2-f)"
    # Not restarted (the line above) — but if that session was cut before the
    # step-6c check, the fact itself is said out loud. This is the reboot the
    # gate was built for (#1038): the host came back, the session's runner is
    # gone, and nothing else will ever ask whether that symbol is flat.
    #
    # The lock is what separates «cut» from «being started right now»: a regular
    # run holds it for the whole session, and it has already created $SESSION a
    # few milliseconds before it records `runner.pid`.
    if [ "$MARKET" = stock ] && ! runner_alive "$SESSION" &&
      flock -n "$LOCK" true 2>/dev/null; then
      report_interrupted_session "$SESSION" "$TODAY"
    fi
    exit 0
  fi
fi

exec 9>"$LOCK" || fail 2 "cannot open lock $LOCK"
flock -n 9 || {
  # In catch-up mode a held lock is the regular run, not a failure (review-1039
  # LOW-1). The windows are real: LONG's `@reboot sleep 90` lands inside the 08:38
  # call when the host boots around 08:36:30-08:37, STOCK's `sleep 390` inside the
  # 08:53 one when it boots around 08:46:30-08:47 — and that call has not created
  # its session dir yet, so gate d above cannot see it. The day is already being
  # started by the line that owns the lock; alerting would be a false alarm.
  if [ "$MODE" = catchup ]; then
    log "CATCH-UP SKIP — lock held by the regular run ($LOCK); 정규 줄의 호출이 오늘 세션을 이미 시작하고 있다"
    exit 0
  fi
  fail 75 "lock busy ($LOCK) — 앞선 $DIR 호출이 아직 돈다. 오늘 세션은 시작하지 않았다"
}

[ -e "$SESSION" ] && fail 2 "$SESSION already exists — refusing (one session per day)"
[ -d "$DATA_PARENT" ] || fail 2 "data parent missing: $DATA_PARENT (create it 0700 first — runbook §7.2-b)"

# The other half of the «nobody checked that session» report. `--catch-up` only
# ever looks at TODAY's directory, so a session cut on a day whose host never came
# back before midnight — or one whose @reboot line did not fire — would be swept
# away by the worktree pruning below and never mentioned. Here, under the lock and
# before anything else moves, the day's first regular call says it once. Asks no
# broker (that book is a different trading day's) and the record makes it
# once-only.
if [ "$MARKET" = stock ] && previous_stock_session && ! runner_alive "$PREV_SESSION"; then
  report_interrupted_session "$PREV_SESSION" "$PREV_SESSION_DAY"
fi

# Earlier days' worktrees of this direction (registered ones only, never --force).
git -C "$MAIN" worktree prune
for old in "$STATE"/measure/$WT_OLD_GLOB; do
  [ -d "$old" ] || continue
  [ "$old" = "$WT" ] && continue
  if git -C "$MAIN" worktree remove "$old" 2>/dev/null; then
    log "removed old worktree $old"
  else
    log "WARN could not remove $old (dirty or unregistered) — left in place"
  fi
done

git -C "$MAIN" fetch -q origin || fail 1 "git fetch failed in $MAIN"
# After the fetch, because two of the three refusals ask git about the sha, and before the
# worktree, because a pin this host cannot honour must not become a session on some other
# revision. A refusal here alerts and starts nothing.
resolve_session_ref || fail 2 "$SESSION_REF_ERROR"
[ -z "$SESSION_REF_PINNED" ] ||
  log "운영 구간 고정: ${SESSION_REF_PINNED:0:12} ($SESSION_REF_FILE · origin/main 이 $SESSION_REF_AHEAD 커밋 앞)"
[ -e "$WT" ] && fail 2 "$WT already exists — refusing"
mkdir -p "$STATE/measure"
git -C "$MAIN" worktree add -q --detach "$WT" "$SESSION_REF" || fail 1 "worktree add failed: $WT"
log "worktree $WT @ $(git -C "$WT" rev-parse --short=12 HEAD) (detached $SESSION_REF_LABEL)"

mreason=$(market_open "$WT" "$WT/$CAL_REL" --producer-config "$WT/$PRODUCER_REL" 2>&1)
mrc=$?
case $mrc in
0) log "market open on $TODAY — $mreason" ;;
"$MARKET_CLOSED" | "$MARKET_CLOSED_UNLISTED")
  # `source=` is the EXIT CODE's own answer, not a guess from the reason text:
  # calendar = weekend · extra · a listed holiday; broker = opnd_yn=N on a day no
  # calendar lists. Only the second gets the telegram.
  if [ "$mrc" = "$MARKET_CLOSED_UNLISTED" ]; then msrc=broker; else msrc=calendar; fi
  log "market closed on $TODAY (source=$msrc · $mreason) — SKIP"
  [ "$msrc" = broker ] && notify_unlisted_closure
  git -C "$MAIN" worktree remove "$WT" && log "removed $WT"
  exit 0
  ;;
*)
  # The gate's own output goes to the CRON LOG only, never into the telegram body
  # (§7.2 좌표 규율): an unexpected fault here can carry a broker error body with
  # it, and a channel message is not where that belongs.
  log "market-open check output (rc=$mrc): $mreason"
  git -C "$MAIN" worktree remove "$WT" 2>/dev/null
  fail 2 "holiday check failed (rc=$mrc) on $WT/$CAL_REL for $TODAY — not skipped, not run (사유는 cron 로그)"
  ;;
esac

# The stop time, and — in catch-up mode — the last of the four gates (#1038 c).
# It sits here, between the holiday check and the STOCK pre-runner steps, because a
# catch-up that is already past the stop has to decide BEFORE those steps move this
# host's standing-approval file or alert about its transport keys: a reboot
# catch-up that is not going to run a session changes nothing and says nothing.
if [ -z "$STOP_AT" ]; then
  STOP_AT=$(session_day stop-at "$WT" "$WT/$PRODUCER_REL" 2>&1) || {
    git -C "$MAIN" worktree remove "$WT" 2>/dev/null
    fail 2 "stop time not derivable from $WT/$PRODUCER_REL's calendar for $TODAY: $STOP_AT"
  }
  log "stop_at $STOP_AT ($(session_day show "$WT" "$WT/$PRODUCER_REL" 2>&1) + ${STOP_AFTER_CLOSE_MIN}m)"
else
  log "stop_at $STOP_AT (CP3_DAILY_STOP_AT)"
fi

if [ "$MODE" = catchup ]; then
  if [ "$(hhmm_min "$NOW")" -ge "$(hhmm_min "$STOP_AT")" ]; then
    log "CATCH-UP SKIP — 지금 $NOW 은 오늘 정지 시각 $STOP_AT 이후다; 남은 세션 시간이 없다"
    git -C "$MAIN" worktree remove "$WT" && log "removed $WT"
    exit 0
  fi
  # Gates a-d all hold: this is a start the day would not otherwise have had.
  notify "CP-3 tenant $DIR 재부팅 catch-up 기동 ($TODAY) — 정규 cron $CATCH_UP_AT 줄이 재부팅으로 미발화했다
지금 $NOW · 정지 $STOP_AT · 세션 $SESSION"
fi

# ------------------------------------------------- STOCK pre-runner steps ----
#
# AFTER the holiday check (review-1031 LOW-1): a weekday holiday has to SKIP
# silently, and it would not if a stale operation file refused the day first.
# BEFORE the runner, because both of these decide whether the session can send.
#
# fail_wt — the two refusals above spell these two steps out inline; from here on
# a refusal has the same shape often enough to name it.
fail_wt() {
  git -C "$MAIN" worktree remove "$WT" 2>/dev/null
  fail "$1" "$2"
}

if [ "$MARKET" = stock ]; then
  # 1) the operation transport config's keys (header step 4b).
  kd=$(stock_transport_keydiff)
  case $? in
  0) log "transport config keys = 정본 ($TRANSPORT_CONFIG)" ;;
  1) fail_wt 2 "운영 전송 설정 키가 정본($SESSION_REF:$SETUP_REL)과 다르다 — 이대로 부팅하면 거부되고 송신 0 이다. 그 키를 정본과 같은 값으로 손으로 넣을 것 (런북 §7.2-f):
$kd" ;;
  *) fail_wt 2 "전송 설정 키 대조 실패 — $kd" ;;
  esac

  # 2) one approval slot, and it must be today's (review-1031 HIGH-1).
  #
  # The artifact path is FIXED — $CUSTODY_ROOT/approvals/standing-session.yaml
  # (tos_runtime STANDING_APPROVAL_RELPATH). Two facts about it meant the second
  # cron day onwards would send nothing:
  #   * the writer REFUSES an existing file unless --replace
  #     (authority/standing_cli.py write_standing_document), so yesterday's file
  #     makes today's write exit 1 and every signal stops at step 4;
  #   * --replace alone does not fix it: the runtime's bind_at_boot() binds
  #     whatever is in that path WHEN IT BOOTS, and any other digest afterwards is
  #     refused as `digest_changed_since_bound` for the life of that process
  #     (authority/standing.py). So the stale file has to be gone before boot.
  # Hence: moved out here, before the runner starts. Moved and not deleted — it is
  # the record of that day's authority — and moved OUTSIDE approvals/, because
  # per-proposal approval files live in that directory.
  slot=$(approval_slot "$APPROVAL_FILE")
  case $? in
  0) ;;
  *) fail_wt 2 "상시 승인 파일을 읽을 수 없다 — $slot
손으로 보고 치우거나 고칠 것(런북 §7.2-f). 추측해서 옮기지 않았다 — 송신 0" ;;
  esac
  case "$slot" in
  absent)
    log "standing approval slot free ($APPROVAL_FILE)"
    ;;
  today)
    APPROVAL_TODAY_PRESENT=1
    log "standing approval slot already carries today ($STAMP) — 보존하고 쓰지 않는다"
    ;;
  "stale "*)
    was=${slot#stale }
    mkdir -m 700 -p "$APPROVAL_ARCHIVE" || fail_wt 2 "cannot create $APPROVAL_ARCHIVE"
    dest=$APPROVAL_ARCHIVE/standing-session.$was.yaml
    n=1
    while [ -e "$dest" ]; do
      # Never overwrite an archived file: one more day's authority record.
      dest=$APPROVAL_ARCHIVE/standing-session.$was.$n.yaml
      n=$((n + 1))
      [ "$n" -gt 99 ] && fail_wt 2 "cannot find a free archive name for $APPROVAL_FILE ($was) under $APPROVAL_ARCHIVE"
    done
    mv -n "$APPROVAL_FILE" "$dest" || fail_wt 2 "cannot archive $APPROVAL_FILE -> $dest"
    # `mv -n` does nothing and still exits 0 when the target appeared in between.
    [ -e "$APPROVAL_FILE" ] && fail_wt 2 "$APPROVAL_FILE is still there after mv -n to $dest — refusing (a stale approval at boot binds its digest for the whole session)"
    log "archived the $was standing approval -> $dest"
    ;;
  *) fail_wt 2 "approval_slot said '$slot', which this script does not understand" ;;
  esac
fi

mkdir -p "$SESSION"
if [ "$MARKET" = stock ]; then
  # «이 세션은 종료 점검(6c)을 돌릴 래퍼가 시작했다» — the one thing the interrupted
  # report reads before it says a word (§7.2-f-2). Written here, in the same breath
  # as the directory, so a session cut one line later still carries it — and BEFORE
  # the clock check below, which may spend its whole ceiling.
  : >"$SESSION/.end_check_expected"
fi

# ------------------------------------- the pre-boot clock check (5c · #1341) --
#
# Why: the producer waits for a bar's successor and DROPS one that completes past
# `missing_no_successor_timeout_s` (10 s), so a host clock running ahead turns
# straight into bars the tenant never receives. On 2026-12-08 the host was 9.1 s
# ahead (the Windows time service was stopped; WSL follows that clock) and 005380
# lost 46% of the day's bars — 12-07 was 14%. The session path measured its own
# clock nowhere, so the only trace was a 지연 p50 growing about 2 s a day.
#
# ⛔ **It cannot change this session's verdict, delay it past its ceiling, or
# refuse it.** Every way it can go wrong — no server answers, a malformed reply,
# a timeout, a resolver that never returns, an exception of its own, a revision
# without the module — is a log line and at most one telegram. Its rc is read
# ONLY to decide that telegram.
#
# The MODULE's `--ceiling-s` is the bound and it always writes its record inside
# it; the `timeout` below is only the backstop. Worst case added to a boot, with
# the defaults: a normal morning is well under 1 s; three servers that never answer
# (a stalled resolver included) cost 3 × (2 s + the module's join grace) = 6.8 s
# measured; a ceiling that actually binds costs 15 s; the backstop ends it at 20 s
# and SIGKILL at 25 s, which is the absolute worst a boot can pay here.
#
# It runs for EVERY tenant kind, futures included: the clock is the host's, not a
# tenant's, and all five producers lost bars to the same skew. `--tenant` is
# spelled `$DIR`, the same spelling session_end_check.json carries, so the two
# records of one session name it the same way.
CLOCK_CHECK_SERVERS=${CP3_DAILY_CLOCK_CHECK_SERVERS:-"time.google.com time.cloudflare.com pool.ntp.org"}
CLOCK_CHECK_TIMEOUT_S=${CP3_DAILY_CLOCK_CHECK_TIMEOUT_S:-2}
CLOCK_CHECK_CEILING_S=${CP3_DAILY_CLOCK_CHECK_CEILING_S:-15}
# SAFETY: 1000ms — 2026-12-08 조치 뒤 이 호스트는 수십 ms 안에 있고 Windows 시간 서비스가 약 4.6시간마다 다시 맞춘다(하루 약 2s 흐름이면 동기화 사이 0.4s 안쪽), 반면 사고는 9100ms 였다: 더 좁히면 정상 동기화의 흔들림이 매일 아침 알림이 되어 진짜 어긋난 아침이 그 소음에 묻힌다
CLOCK_CHECK_WARN_MS=${CP3_DAILY_CLOCK_CHECK_WARN_MS:-1000}
# `timeout 0s` disables the ceiling, so 0, a leading zero and non-numbers all fall
# back to the default — and the CEILING is normalised BEFORE the backstop arithmetic
# below, which is the line a `08` used to abort this script on (#1352 리뷰 2라운드).
# The other two are only ever handed to the module as strings, normalised here for
# one reading of these knobs rather than two.
CLOCK_CHECK_TIMEOUT_S=$(positive_int "$CLOCK_CHECK_TIMEOUT_S" 2)
CLOCK_CHECK_CEILING_S=$(positive_int "$CLOCK_CHECK_CEILING_S" 15)
CLOCK_CHECK_WARN_MS=$(positive_int "$CLOCK_CHECK_WARN_MS" 1000)
# The module's `EXIT_SKEWED`. Every other code — 0 ok, 11 unmeasured, 124 the
# backstop, anything else a crash — is a log line and nothing more.
CLOCK_SKEWED=10
# The outer `timeout` is the BACKSTOP, not the bound. The module returns inside its
# own --ceiling-s whatever the network does — each server's work runs in a thread it
# abandons, because `settimeout` does not reach `getaddrinfo` — and it writes its
# record before returning. So this only catches a module that cannot run at all, and
# the margin is slack for interpreter startup and that write, not a policy: fixed,
# not a knob.
# SAFETY: 상한보다 넉넉해야 한다 — 같은 값이면 모듈이 「측정 못 했다」를 적기 직전에 이 timeout 이 죽여서 상태판에 기록이 아예 없는 아침이 된다 (#1352 리뷰 MEDIUM)
CLOCK_CHECK_BACKSTOP_S=$((CLOCK_CHECK_CEILING_S + 5))
if [ ! -f "$WT/tools/tos_cp3/ops/clock_check.py" ]; then
  log "CLOCK SKIPPED — $WT/tools/tos_cp3/ops/clock_check.py 가 이 $SESSION_REF_LABEL 리비전에 없다 (세션에는 영향 없다)"
else
  clock_out=$(timeout --kill-after=5s "${CLOCK_CHECK_BACKSTOP_S}s" \
    env PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$WT" \
    "$PY" -P -m tools.tos_cp3.ops.clock_check \
    --session-dir "$SESSION" --tenant "$DIR" --trading-date "$TODAY" \
    --servers "$CLOCK_CHECK_SERVERS" \
    --timeout-s "$CLOCK_CHECK_TIMEOUT_S" \
    --ceiling-s "$CLOCK_CHECK_CEILING_S" \
    --warn-abs-offset-ms "$CLOCK_CHECK_WARN_MS" 2>&1)
  clock_rc=$?
  log "CLOCK rc=$clock_rc ${clock_out:-출력 없음 — 백스톱 ${CLOCK_CHECK_BACKSTOP_S}s 에 끊겼다 (기록도 없다 — 모듈이 자기 상한 ${CLOCK_CHECK_CEILING_S}s 안에 돌지도 못했다는 뜻이다)}"
  if [ "$clock_rc" = "$CLOCK_SKEWED" ]; then
    notify "CP-3 tenant $DIR 호스트 시계가 어긋났다 ($TODAY)
$clock_out
시계가 앞서면 생산자가 다음 봉을 기다리다 한도를 넘겨 그 봉을 버린다 — 2026-12-08 에 호스트가 9.1s 앞서 005380 은 하루 봉의 46% 를 받지 못했다 (#1341).
할 일: Windows 시간 서비스(w32time)가 돌고 있는지 본다 — #1341 의 조치. 세션은 그대로 뜬다.
세션 $SESSION (clock_check.json)"
  fi
fi

if [ "$MARKET" = stock ]; then
  # The stock session's TENANT_* set is the tracked env example IN THAT TREE — the
  # same file §7.2-f's start block sources, so there is one definition of it and
  # this wrapper only supplies the TOS_* values that name the host's paths.
  # Backgrounded (the futures path runs in the foreground) because the approval
  # has to be written while the session is already up; the end line still carries
  # the run rc, because `wait` below is what produces it.
  (
    cd "$WT" || exit 70
    export TOS_REPO=$WT TOS_PYTHON=$PY \
      TOS_STOCK_SYMBOL=$SYMBOL \
      TOS_STOCK_BOOT_DELAY_S=$BOOT_DELAY_S \
      TOS_STOCK_SESSION_ROOT=$SESSION \
      TOS_STOCK_DATA_PARENT=$DATA_PARENT \
      TOS_STOCK_ENV_MOCK=$MAIN/.env.mock \
      TOS_STOCK_CUSTODY_ROOT=$CUSTODY_ROOT \
      TOS_STOCK_KIS_MOCK_TRANSPORT_CONFIG=$TRANSPORT_CONFIG \
      TOS_STOCK_STOP_AT=$STOP_AT
    set -a
    # shellcheck source=/dev/null
    . "./$STOCK_ENV_REL" || exit 70
    set +a
    exec bash tools/tos_cp3/runners/run_tenant_session.sh
  ) >"$SESSION/runner.out" 2>&1 &
  runner_pid=$!
  echo "$runner_pid" >"$SESSION/runner.pid"
  log "runner pid=$runner_pid session=$SESSION boot_delay=${BOOT_DELAY_S}s (STOCK_SYMBOLS position $STOCK_INDEX) — waiting for 'render ok' to write today's standing approval"
  write_standing_approval
  wait "$runner_pid"
  rc=$?
else
  TENANT_LOG=$SESSION/session.log \
  TENANT_PYTHON=$PY \
  TENANT_TREE=$TREE \
  TENANT_DIRECTION=$DIR \
  TENANT_RENDER_OUT=$SESSION/config \
  TENANT_DATA_PARENT=$DATA_PARENT \
  TENANT_JOURNAL=$SESSION/journal.jsonl \
  TENANT_STOP_AT=$STOP_AT \
  TENANT_ENV_FILE=$MAIN/.env.mock \
  TENANT_CUSTODY_ROOT=$CUSTODY_ROOT \
  TENANT_ENVIRONMENT_LABEL=paper \
  TENANT_PRODUCER_CONFIG=$WT/$PRODUCER_REL \
  TENANT_PRODUCER_SESSION_DIR=$SESSION/producer \
    "$WT/tools/tos_cp3/runners/run_tenant_session.sh" >"$SESSION/runner.out" 2>&1
  rc=$?
fi
log "runner rc=$rc session=$SESSION"

# --- the bar-document export (roadmap §P1 ②) -------------------------------
#
# HERE, and not inside run_tenant_session.sh, for one reason: the session AND
# its B3 reconciliation (that script's step 14) must both be finished, and
# "the runner returned" is exactly that point. Before the exit-code `case`
# below, because that case `exit`s on the normal codes.
#
# ⛔ **It cannot change this session's verdict.** Same discipline as B3: the rc
# is logged and discarded. The session's exit code is about the runtime and the
# producer, and a read-only export that could not run says nothing about
# either. Nothing between here and the `case` may fail the script, so every
# expansion is `${VAR:-}` (this script runs under `set -u`) and the only
# command is wrapped in `timeout`.
#
# It READS the session directory and the tenant durable set — both 0700, both
# owned by the user this cron runs as — and WRITES only into
# $TOS_OPERATOR_PROJECTION_DIR (the directory the dashboard already has
# bind-mounted read-only) plus its own log beside the session's others.
#
# ⚠ "outside the session and data trees", NOT "outside $STATE": on this host
# TOS_OPERATOR_PROJECTION_DIR is $STATE/paper-projection, i.e. UNDER the state
# root. What the hook never touches is any session directory's contents beyond
# its own log, and any tenant durable set.
#
# ⚠ Unset variable = derive it from $MAIN/.env.paper, which is the file docker
# compose reads for that same mount (scripts/deploy_paper.sh enforces
# `--env-file .env.paper`), so the cron and the container cannot name different
# directories. Read key by key, never sourced — the rule `notify` follows for
# $MAIN/.env. #1154: the tenant cron carried no such variable, so every session
# logged SKIPPED. Nothing to derive is still a SKIP, logged: a guessed
# destination would write a document the container does not mount, which from
# the page is indistinguishable from no document.
BARS_CEILING_S=${CP3_BARS_CEILING_S:-120}
# `timeout 0s` disables the ceiling, so 0 and non-numbers fall back to 120.
case $BARS_CEILING_S in ''|*[!0-9]*|0) BARS_CEILING_S=120 ;; esac
# SAFETY: 이 플래그는 여기서 0 으로 시작한다 — 초기화하지 않으면 cron 환경이 실어 보낸 PROJECTION_OK=1 하나로 내보내지 않은 목적지에 하루 보고서를 쓰려 든다
PROJECTION_OK=0
if [ -z "${TOS_OPERATOR_PROJECTION_DIR:-}" ]; then
  # SAFETY: normalise before the absolute-path guard below — a CRLF line ending, an
  # inline comment, surrounding quotes or trailing blanks all keep a leading `/`, so
  # the guard would pass them and the exporter's mkdir(parents=True) would silently
  # build `…/paper-projection<CR>`, a directory the dashboard does not mount.
  TOS_OPERATOR_PROJECTION_DIR=$(grep -E '^[[:space:]]*(export )?TOS_OPERATOR_PROJECTION_DIR=' "$MAIN/.env.paper" 2>/dev/null | tail -1 | tr -d '\r' |
    sed -E 's/^[[:space:]]*(export )?[A-Z_]+=//; s/[[:space:]]+#.*$//; s/^[[:space:]]+//; s/[[:space:]]+$//; s/^"(.*)"$/\1/; s/^'"'"'(.*)'"'"'$/\1/')
  case $TOS_OPERATOR_PROJECTION_DIR in
  '') ;;
  # SAFETY: whatever survives normalisation and still holds whitespace, a quote or
  # `#` is a mis-typed env line, not a path — refuse it rather than mkdir it.
  *[[:space:]\"\'\#]*)
    log "=== projection dir in $MAIN/.env.paper is not usable: «$TOS_OPERATOR_PROJECTION_DIR» holds whitespace, a quote or '#'"
    TOS_OPERATOR_PROJECTION_DIR=
    ;;
  *) log "=== projection dir read from $MAIN/.env.paper: $TOS_OPERATOR_PROJECTION_DIR" ;;
  esac
fi
if [ -z "${TOS_OPERATOR_PROJECTION_DIR:-}" ]; then
  log "=== BARS EXPORT SKIPPED — TOS_OPERATOR_PROJECTION_DIR is unset and $MAIN/.env.paper does not set it, so there is no directory the dashboard reads; set either to enable the /tos bar panel (this does NOT affect the session)"
elif [ "${TOS_OPERATOR_PROJECTION_DIR#/}" = "$TOS_OPERATOR_PROJECTION_DIR" ]; then
  log "=== BARS EXPORT SKIPPED — TOS_OPERATOR_PROJECTION_DIR=$TOS_OPERATOR_PROJECTION_DIR is not absolute; a relative path resolves against cron's cwd, not the dashboard mount (this does NOT affect the session)"
elif [ ! -f "$WT/tools/tos_cp3/export_bars.py" ]; then
  # `-f` alone: the file is run as `"$PY" <script>`, so its execute bit is
  # irrelevant and the earlier `! -x && ! -f` pair could only ever agree with
  # `! -f`.
  log "=== BARS EXPORT SKIPPED — $WT/tools/tos_cp3/export_bars.py is absent at this $SESSION_REF_LABEL revision (this does NOT affect the session)"
else
  # ⚠ The `--kill-after` SIGKILL can land between the exporter's `mkstemp` and
  # its `os.replace`, leaving one `.<name>.<rand>.tmp` in the bars directory.
  # DOCUMENTED, not swept (decision, review of #1060): the route lists only
  # `*.json` and such a file's suffix is `.tmp`, so it is invisible to the page
  # and to `latest`, and `os.replace` means no half-written document is ever
  # served. One dotfile per kill in a 0700 directory does not earn a sweeper
  # (CLAUDE.md R5 — a new guard needs a real incident beside it). Both halves
  # are pinned on the Python side: `_write_atomically`'s docstring records the
  # decision and `test_latest_ignores_a_leftover_temp_file` proves the listing
  # cannot mistake one for a document.
  # The destination is set, absolute, and this revision carries the exporters —
  # the one flag the day-report hook below reads, so that guard has ONE author.
  PROJECTION_OK=1
  log "=== BARS EXPORT session=$SESSION -> ${TOS_OPERATOR_PROJECTION_DIR}/bars ceiling ${BARS_CEILING_S}s"
  timeout --kill-after=5s "${BARS_CEILING_S}s" \
    "$PY" "$WT/tools/tos_cp3/export_bars.py" "$SESSION" \
    --out-dir "$TOS_OPERATOR_PROJECTION_DIR" \
    --state-dir "$STATE" >>"$SESSION/bars-export.out" 2>&1
  bars_rc=$?
  log "=== END BARS EXPORT rc=$bars_rc (record: $SESSION/bars-export.out · this rc does NOT change the session's)"

  # --- the per-symbol document (usage plan §5 「종목별 운영 화면」) ----------
  #
  # Inside this `else` on purpose: it inherits every guard the bars export
  # already made (the destination variable is set, absolute, and the worktree
  # carries the tool), and it is held to the same discipline — read-only,
  # `timeout`-wrapped, its rc logged and discarded.
  #
  # It is NOT about this session alone: the document carries one row per stock
  # tenant, so whichever tenant's cron finishes last writes the most complete
  # one. Rebuilding the whole document each time is what makes that safe —
  # there is no partial update to merge, and `os.replace` means the page never
  # reads a half-written file. The cost is reading three leaves instead of one.
  #
  # ⚠ This is a per-SESSION-END refresh, so between the morning boot and the
  # first tenant's close the page serves the previous day's document and says
  # so (the document carries `date`, and the panel compares it against today in
  # KST). An intraday refresh is a cron line of its own — `sts tos
  # export-symbols` is safe to run at any time — and is an operator decision,
  # not something this wrapper should decide by running more often.
  if [ ! -f "$WT/tools/tos_cp3/export_symbols.py" ]; then
    log "=== SYMBOLS EXPORT SKIPPED — $WT/tools/tos_cp3/export_symbols.py is absent at this $SESSION_REF_LABEL revision (this does NOT affect the session)"
  else
    log "=== SYMBOLS EXPORT -> ${TOS_OPERATOR_PROJECTION_DIR}/symbols ceiling ${BARS_CEILING_S}s"
    timeout --kill-after=5s "${BARS_CEILING_S}s" \
      "$PY" "$WT/tools/tos_cp3/export_symbols.py" \
      --out-dir "$TOS_OPERATOR_PROJECTION_DIR" \
      --state-dir "$STATE" >>"$SESSION/symbols-export.out" 2>&1
    symbols_rc=$?
    log "=== END SYMBOLS EXPORT rc=$symbols_rc (record: $SESSION/symbols-export.out · this rc does NOT change the session's)"
  fi

  # --- the one-page status board (legibility plan §4 ① 「상태 띠」) ------------
  #
  # Same `else`, same discipline as the symbols export above: every guard the
  # bars export made already holds, it is read-only, `timeout`-wrapped, and its
  # rc is logged and discarded.
  #
  # Like the symbols document it is NOT about this session alone — the board
  # judges the whole day across all five tenants, so whichever tenant's cron
  # finishes last writes the most complete one, and rebuilding it whole each
  # time is what makes that safe.
  #
  # ⚠ `export_status.py` exits 0 even when the board has blocks: that verdict is
  # the document's own `blocked` count, not this exporter's rc. The rc here is
  # therefore about WRITING the document, which is the only thing that should
  # ever show up in this log line.
  #
  # ⚠ Per-SESSION-END, like the symbols export. The intraday refresh the page
  # needs is a cron line of its own — `sts tos export-status` is safe to run at
  # any time — and is an operator decision, not something this wrapper decides
  # by running more often.
  if [ ! -f "$WT/tools/tos_cp3/export_status.py" ]; then
    log "=== STATUS EXPORT SKIPPED — $WT/tools/tos_cp3/export_status.py is absent at this $SESSION_REF_LABEL revision (this does NOT affect the session)"
  else
    log "=== STATUS EXPORT -> ${TOS_OPERATOR_PROJECTION_DIR}/status ceiling ${BARS_CEILING_S}s"
    timeout --kill-after=5s "${BARS_CEILING_S}s" \
      "$PY" "$WT/tools/tos_cp3/export_status.py" \
      --out-dir "$TOS_OPERATOR_PROJECTION_DIR" \
      --state-dir "$STATE" >>"$SESSION/status-export.out" 2>&1
    status_rc=$?
    log "=== END STATUS EXPORT rc=$status_rc (record: $SESSION/status-export.out · this rc does NOT change the session's)"
  fi
fi

session_end_check

# --- the day report document (trial plan A3 · #1210) -----------------------
#
# `sts tos export-days` as the cron can run it: the module's own `--export`
# (tools/tos_cp3/day_report.py), not the `sts` entry point — that one resolves
# through $MAIN's editable install, i.e. whatever is in its working tree, and
# every hook here reads the SESSION revision instead.
#
# It keeps the «skip when the tool is absent at this revision» shape the three
# exports above use, so a session pinned (§7.2-e-1) to a revision from before
# #1210 says so by name instead of failing.
#
# AFTER the session-end check above, so the day's document can carry its verdict
# ($SESSION/session_end_check.json) for the day it reports.
# Same discipline as every other hook here: read-only, `timeout`-wrapped, rc
# logged and discarded.
#
# --bars-dir is passed rather than left to its $TOS_OPERATOR_PROJECTION_DIR
# default: that variable is a shell variable here when it was derived from
# $MAIN/.env.paper above, so the default would resolve to nothing on exactly the
# hosts whose cron line does not carry it (#1154).
if [ "$PROJECTION_OK" = 1 ]; then
  if [ ! -f "$WT/tools/tos_cp3/day_report.py" ]; then
    log "=== DAYS EXPORT SKIPPED — $WT/tools/tos_cp3/day_report.py is absent at this $SESSION_REF_LABEL revision (#1210 is not in it · this does NOT affect the session)"
  else
    log "=== DAYS EXPORT -> ${TOS_OPERATOR_PROJECTION_DIR}/days ceiling ${BARS_CEILING_S}s"
    timeout --kill-after=5s "${BARS_CEILING_S}s" \
      "$PY" "$WT/tools/tos_cp3/day_report.py" --export \
      --out-dir "$TOS_OPERATOR_PROJECTION_DIR" \
      --bars-dir "$TOS_OPERATOR_PROJECTION_DIR" \
      --state-dir "$STATE" >>"$SESSION/days-export.out" 2>&1
    days_rc=$?
    log "=== END DAYS EXPORT rc=$days_rc (record: $SESSION/days-export.out · this rc does NOT change the session's)"
  fi
fi

# Exit codes: runbook §7.2-d 「종료 코드」.
case $rc in
0 | 143)
  # The step-6c verdict rides on THIS line when it is not flat. The exit code is
  # untouched — a not-flat evening is still a normal end — but «정상» is not what
  # that evening was.
  # SAFETY: 종료 점검이 「평탄하지 않다」·「모름」인 저녁에 «정상» 이라고 적지 않는다 — 12초 전에 나간 미평탄 알림을 이 줄이 덮어 읽히고(2026-12-07 000660), 그러면 익일로 넘어간 보유를 아무도 정리하지 않는다
  if [ -n "${END_CHECK_SUMMARY:-}" ]; then
    end_verdict="종료 점검: $END_CHECK_SUMMARY"
  else
    end_verdict=정상
  fi
  notify "CP-3 tenant $DIR 일일 세션 종료 ($TODAY) rc=$rc — $end_verdict
세션 $SESSION"
  exit "$rc"
  ;;
3) why="ABORT — 가드·렌더·라벨 등 (runner.out 의 ABORT 줄)" ;;
4) why="가드 모듈 세대 불일치" ;;
5) why="런타임은 끝났는데 생산자가 세션 중에 멈췄다 — 깨끗한 세션이 아니다" ;;
# Only the STOCK branch produces this: its subshell could not cd into the
# worktree or could not read the env example, so the runner never started.
70) why="세션을 시작하지 못했다 — 워크트리 진입 또는 env 예시 읽기 실패 (runner.out)" ;;
129 | 130) why="신호를 받고 끝났다" ;;
*) why="예상하지 못한 종료" ;;
esac
fail "$rc" "runner rc=$rc: $why
세션 $SESSION (runner.out · session.log)"
