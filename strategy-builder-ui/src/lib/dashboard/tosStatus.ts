import { apiClient } from './client';
import config from '@/config/tos-control-plane.json';

// Wire contract: services/dashboard/routes/tos_status.py. Legibility plan
// docs/plans/2026-11-25-tos-operator-page-legibility-plan.md §4 ① «상태 띠».
//
// Every leaf is optional and nullable because the board's own sources report
// "no source == null" and this reader must not turn absence into a fact. The
// document deliberately carries NO filesystem path, release digest or repo
// commit: the exporter strips them, because /tos is open to the internet behind
// Cloudflare Access and has no auth of its own.
//
// Nothing here is judged on this side. The levels, the issue sentences and the
// counts are the ones `sts tos status` already produced on the host — deriving
// any of them again in the browser would let the page and the CLI disagree
// about the same day.

/** The document version this reader understands (export_status.STATUS_SCHEMA_VERSION). */
export const SUPPORTED_STATUS_SCHEMA_VERSION = 1;

export interface TosStatusIssue {
  /** The board's own level word; `document.levels` names both of them. */
  level?: string | null;
  /** Which session (or `paper`, or `streak/<label>`) raised it. */
  where?: string | null;
  text?: string | null;
}

/** An issue raised by one tenant session — no `where`, the row is the where. */
export interface TosStatusTenantIssue {
  level?: string | null;
  text?: string | null;
}

export interface TosStatusExitEvaluability {
  bars?: number | null;
  possible?: number | null;
  impossible?: number | null;
  impossible_by_reason?: Record<string, number> | null;
  unrecorded?: number | null;
}

export interface TosStatusRiskStageProof {
  bars?: number | null;
  by_proof_status?: Record<string, number> | null;
  without_close_effect?: number | null;
}

/**
 * Entry reservations the broker-flat poll released on the board's session day,
 * and the attempts the ledger refused (DR-0006).
 *
 * The ledger writes the same transition cause for a fill-proven release, so the
 * only thing that tells these apart is this count — the page must say so rather
 * than let it read as proof of a fill.
 *
 * `refused` is "so far", not an outcome: the evidence row for a release is
 * written BEFORE the ledger transition, so a refused attempt released nothing
 * and a later poll on the same day can retry and succeed. What became of the
 * reservation afterwards is not in this document — the board never opens the
 * ledger.
 *
 * Read the count from `refused`, never by summing `refused_by_reason`: two
 * refusal sentences that differ only in a redacted path merge into one key.
 */
export interface TosStatusBrokerFlatRelease {
  released?: number | null;
  refused?: number | null;
  refused_by_reason?: Record<string, number> | null;
}

export interface TosStatusTenant {
  name?: string | null;
  label?: string | null;
  tree_id?: string | null;
  market?: string | null;
  direction?: string | null;
  instrument?: string | null;
  status?: string | null;
  /**
   * Only meaningful for today: the exporter does not read /proc for a past
   * date, and both flags are then false rather than "unknown".
   */
  run_alive?: boolean | null;
  producer_alive?: boolean | null;
  boot_at?: string | null;
  end_at?: string | null;
  run_rc?: number | null;
  producer_rc?: number | null;
  ticks?: number | null;
  issues?: TosStatusTenantIssue[] | null;
  exit_evaluability?: TosStatusExitEvaluability | null;
  risk_stage_proof?: TosStatusRiskStageProof | null;
  /** `null` on a day with neither a release nor a refusal — not a zero. */
  broker_flat_release?: TosStatusBrokerFlatRelease | null;
}

/**
 * One reason an account verdict carries (design §4.2 · §4.3).
 *
 * `measured` and `limit` are a KRW amount as a decimal STRING, or a plain count
 * as a number — exactly as the host wrote them, so no round trip through a
 * float can move the last won. `detail` is the host's own sentence (a leaf, a
 * trading date, an exception); the page prints it rather than writing a second
 * explanation that would drift from it.
 */
export interface TosStatusAccountRiskReason {
  code?: string | null;
  measured?: string | number | null;
  limit?: string | number | null;
  detail?: string | null;
}

/**
 * The display figures of one account verdict.
 *
 * Every amount is the maximum over the CLOSED-BAR PATH since the start day (or
 * the last MDD release), never a reading of «now»: a drawdown that touched the
 * limit at 10:00 and recovered by 10:05 keeps the account denied, which is why
 * the figure is defined that way (design §4.2).
 */
export interface TosStatusAccountRiskNumbers {
  daily_loss_path_max_krw?: string | null;
  drawdown_path_max_krw?: string | null;
  peak_krw?: string | null;
  consecutive_losses?: number | null;
  /** `null` is «열린 lot 이 없다», which is not a zero. */
  oldest_open_lot_holding_days?: number | null;
  mdd_release_count?: number | null;
  /** Non-null means a late fill moved a past figure; the record still rules. */
  peak_reseed_drift_krw?: string | null;
  acknowledged_past_days?: string[] | null;
}

/** A stretch with a position but no bars — shown, but it does not deny. */
export interface TosStatusAccountRiskGap {
  trading_date?: string | null;
  detail?: string | null;
}

/** One operator-record line that could not be read. `line` 0 is the file. */
export interface TosStatusAccountRiskFault {
  line?: number | null;
  detail?: string | null;
}

/**
 * The operator records the verdict read, and the lines it could not.
 *
 * The records file's own path is NOT here: the route drops it, because the
 * exporter has already replaced it with a placeholder and «<경로>» on screen
 * tells the operator nothing.
 */
export interface TosStatusAccountRiskRecords {
  count?: number | null;
  faults?: TosStatusAccountRiskFault[] | null;
}

/**
 * One account's verdict — the host's `tos-account-risk-verdict/1` document,
 * key for key with `sts tos account-risk verdict --json` (brief §5).
 *
 * Stage 1 is DISPLAY ONLY: nothing here is applied to a session, and
 * `exit_allowed` is true in every state — this design adds no refusal to
 * closing a position (design §4.1).
 *
 * `evaluated_day`/`evaluated_at` are the verdict's own moment — «now» when the
 * board was built, NOT the board's `date`. A board rendered for a past day
 * still carries today's verdict, and these two fields are what say so.
 */
export interface TosStatusAccountRiskVerdict {
  schema?: string | null;
  account_alias?: string | null;
  /** `OPEN_ALLOWED` · `NEW_RISK_DENIED` · `UNKNOWN` · `NOT_CONFIGURED`. */
  state?: string | null;
  evaluated_day?: string | null;
  evaluated_at?: string | null;
  day_closed?: boolean | null;
  /** `REALIZED` (broker fills) or `HYPOTHETICAL`; the two are never added. */
  pnl_basis?: string | null;
  exit_allowed?: boolean | null;
  limit_reasons?: TosStatusAccountRiskReason[] | null;
  incompleteness_reasons?: TosStatusAccountRiskReason[] | null;
  numbers?: TosStatusAccountRiskNumbers | null;
  measurement_gaps?: TosStatusAccountRiskGap[] | null;
  records?: TosStatusAccountRiskRecords | null;
}

/**
 * The board's account-risk block: one verdict per configured account.
 *
 * `error` is set when the config itself could not be read, and then `accounts`
 * is EMPTY while every account is unknown — the aliases live in that same file,
 * so a reader that could not open it cannot name them. «계좌 없음» would read
 * as «한도가 없다 = 허용» (design §4.1).
 *
 * `unconfigured_tenants` ran on the board's day and no configured account
 * claims them — «계좌 위험 미설정». Deleting an account entry is a deliberate
 * switch-off, and this is where it becomes visible rather than silent.
 */
export interface TosStatusAccountRisk {
  error?: string | null;
  accounts?: TosStatusAccountRiskVerdict[] | null;
  unconfigured_tenants?: string[] | null;
}

/** The four states, in the operator's words (design §4.1). */
export const ACCOUNT_RISK_STATE_LABELS: Record<string, string> = {
  OPEN_ALLOWED: '신규 진입 허용',
  NEW_RISK_DENIED: '신규 진입 거부',
  UNKNOWN: '판정 불가',
  NOT_CONFIGURED: '계좌 위험 미설정',
};

/**
 * The state as a badge word, falling back to the raw code.
 *
 * A state this page has never seen keeps its code rather than being drawn as
 * one of the four — guessing would be a claim about an account's risk.
 */
export function accountRiskStateLabel(state: string | null | undefined): string {
  if (!state) return '알 수 없음';
  return ACCOUNT_RISK_STATE_LABELS[state] ?? state;
}

export interface TosStatusStreak {
  label?: string | null;
  days?: number | null;
  target_days?: number | null;
  window_days?: number | null;
  met?: boolean | null;
  start?: string | null;
  window_start?: string | null;
  /** Why today cannot be judged yet (a running session) — not a failure. */
  pending?: string | null;
  broke_on?: string | null;
  broke_reason?: string | null;
  calendar_version?: string | null;
  /** Set when the count could not be taken at all: show "unknown", not zero. */
  error?: string | null;
}

export interface TosStatusPaperReport {
  verdict?: string | null;
  exit_code?: number | null;
  stop_reason?: string | null;
  started_kst?: string | null;
  ended_kst?: string | null;
  events_consumed?: number | null;
  stale_withheld?: number | null;
  stale_ratio?: number | null;
}

export interface TosStatusPaper {
  session?: string | null;
  /** False for a past date: the two *_alive flags then say nothing. */
  live_check?: boolean | null;
  runtime_alive?: boolean | null;
  driver_alive?: boolean | null;
  /**
   * The boot proof's verdict alone — the line itself carries a commit revision
   * and is not exported. `null` is "no boot-proof line", which is not the same
   * as `false` ("there was one and it was not OK").
   */
  boot_ok?: boolean | null;
  report?: TosStatusPaperReport | null;
  issues?: TosStatusTenantIssue[] | null;
}

/** The two level words the board uses, so the page needs no literal of its own. */
export interface TosStatusLevels {
  blocked?: string | null;
  check?: string | null;
}

export interface TosStatusDocument {
  schema_version: number;
  /** The KST day this board judges. Compared against the viewer's own today. */
  date?: string | null;
  generated_kst?: string | null;
  tenants?: TosStatusTenant[] | null;
  clean_streak?: TosStatusStreak[] | null;
  paper?: TosStatusPaper | null;
  /**
   * Absent (`null`/`undefined`) when the export did not measure account risk at
   * all — an older document. That is NOT «계좌 위험 미설정», which is an account
   * list that claims no tenant; `AccountRiskPanel` words the two apart.
   */
  account_risk?: TosStatusAccountRisk | null;
  issues?: TosStatusIssue[] | null;
  /** Counted by the exporter from the same list the page renders. */
  blocked?: number | null;
  checks?: number | null;
  levels?: TosStatusLevels | null;
}

export interface TosStatusResponse {
  available: boolean;
  reason: string | null;
  age_seconds: number | null;
  /**
   * True when the READER had to strip a path or an account-shaped value on the
   * way out — which means the exporter regressed. The body is safe either way,
   * so this is not an error state; the page says a sentence was altered rather
   * than presenting a scrubbed broken export as normal.
   */
  redacted?: boolean;
  document: TosStatusDocument | null;
}

export type StatusState =
  | 'loading' | 'error' | 'missing' | 'unreadable' | 'invalid' | 'unsupported' | 'unknown' | 'ready';

/**
 * The one acceptance predicate for a status document.
 *
 * The strip and the issue list must never disagree about what counts as a
 * usable document — two copies of the same condition means raising the
 * supported version in one place silently blanks or silently renders the other.
 */
export function isAcceptedStatusDocument(
  document: TosStatusDocument | null | undefined,
): document is TosStatusDocument {
  if (!document) return false;
  if (document.schema_version !== SUPPORTED_STATUS_SCHEMA_VERSION) return false;
  return Array.isArray(document.tenants);
}

/**
 * Map one response onto a banner state.
 *
 * Prefix matching, because the shared fixture
 * (tests/fixtures/tos/status-reasons.json) declares these as prefixes and the
 * Python side only guarantees each reason *starts with* one. A prefix added
 * there without a branch here fails the UI job rather than landing as 'unknown'.
 */
export function statusState(
  response: TosStatusResponse | undefined,
  connectionFailed: boolean,
): StatusState {
  if (connectionFailed) return 'error';
  if (!response) return 'loading';
  if (!response.available) {
    if (response.reason?.startsWith('status document absent')) return 'missing';
    // Not a data-format problem: the file could not be opened at all
    // (permissions, uid mismatch, a directory in its place). Sending the
    // operator to look at the exporter's output would be the wrong instruction.
    if (response.reason?.startsWith('cannot read status document')) return 'unreadable';
    if (response.reason?.startsWith('unsupported schema_version')) return 'unsupported';
    if (response.reason?.startsWith('invalid json') || response.reason?.startsWith('schema mismatch')) return 'invalid';
    return 'unknown';
  }
  return isAcceptedStatusDocument(response.document) ? 'ready' : 'invalid';
}

/** How the strip should read overall. Never derived from a level literal here. */
export type BoardVerdict = 'blocked' | 'check' | 'clear' | 'stopped' | 'stale' | 'unknown';

/**
 * The KST wall clock, as the export window is written.
 *
 * `weekday` is 0=Sunday … 6=Saturday, matching `Date.getDay()` so the config's
 * `weekdays: [1,2,3,4,5]` reads the way an operator would write it. Both parts
 * come from one `Intl` pass in Asia/Seoul, because the viewer's own timezone
 * must not decide whether the exporter was supposed to be running.
 */
export function kstClock(now: Date = new Date()): { hour: number; weekday: number } {
  const parts = new Intl.DateTimeFormat('en-US', {
    timeZone: 'Asia/Seoul',
    hour12: false,
    hour: '2-digit',
    weekday: 'short',
  }).formatToParts(now);
  const hourPart = parts.find((part) => part.type === 'hour')?.value ?? '0';
  const weekdayPart = parts.find((part) => part.type === 'weekday')?.value ?? '';
  const names = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
  // `hour12: false` renders midnight as 24 in some ICU builds.
  const hour = Number(hourPart) % 24;
  return { hour: Number.isFinite(hour) ? hour : 0, weekday: Math.max(0, names.indexOf(weekdayPart)) };
}

/**
 * Whether the exporter is supposed to be rewriting the board right now.
 *
 * The window is config (`tos-control-plane.json::statusExportWindowKst`), not a
 * literal here, because it mirrors the export cron on the host — a schedule
 * change must not need a UI release to stop the page lying in one direction or
 * the other.
 */
export function insideExportWindow(now: Date = new Date()): boolean {
  const { hour, weekday } = kstClock(now);
  // Mirrors the host's export cron, which JSON cannot carry a comment about:
  // `*/5 9-15 * * 1-5 … # tos-export-status-intraday`.
  const window = config.statusExportWindowKst;
  if (!window.weekdays.includes(weekday)) return false;
  return hour >= window.fromHour && hour < window.untilHour;
}

/**
 * Today in KST, as `YYYY-MM-DD`.
 *
 * The viewer's own clock and timezone are irrelevant: trading days here are KST
 * (CLAUDE.md, "Timezone"), so a laptop in another zone must not make yesterday's
 * board look current.
 */
export function kstToday(now: Date = new Date()): string {
  return new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Seoul' }).format(now);
}

/**
 * The board's verdict: the counts the exporter took, and whether it is still
 * taking them.
 *
 * Two freshness rules, in this order, because each catches a different way the
 * page could pass a dead exporter off as a healthy day.
 *
 * * **`stale` beats every other answer.** A board from another day says nothing
 *   about now: on the morning after a clean close the document still reads
 *   "0 blocks", and rendering that as "clear" is precisely how a stopped
 *   exporter passes for a healthy day.
 * * **`stopped` catches the same failure WITHIN a day.** The export cron runs
 *   every five minutes through the session, so a board whose date is today but
 *   whose age is three intervals old was written before the cron died — and it
 *   still reads «0 blocks» at 15:00 because nothing has updated it since 10:00.
 *   The date rule cannot see that; only the age can. It applies **only inside
 *   the export window**, so the board sitting untouched overnight — which is
 *   correct and expected — is not flagged until the next session.
 *
 * `stopped` wins over `clear` and over the counts, because the counts it would
 * report are not about now. It does not hide them: the caller still has
 * `document.blocked`/`checks` and labels them «마지막 기록 기준».
 *
 * `unknown` when the document names no date or no counts — absence stays
 * absence rather than defaulting to good news.
 *
 * @param ageSeconds the response's `age_seconds`. `undefined` means the caller
 *   did not measure it (the pre-P2 call shape) and the age rule is skipped;
 *   `null` means the reader could not tell, which inside the window is itself
 *   a reason not to say «이상 없음».
 */
export function boardVerdict(
  document: TosStatusDocument | null | undefined,
  now: Date = new Date(),
  ageSeconds?: number | null,
): BoardVerdict {
  if (!document?.date) return 'unknown';
  if (document.date !== kstToday(now)) return 'stale';
  // An age the reader could not measure is `unknown` at EVERY hour, not just
  // inside the window: «we do not know when this was written» is never the
  // same answer as «이상 없음», and the overnight carve-out below is about an
  // age that IS known and expected to be old.
  if (ageSeconds === null) return 'unknown';
  if (ageSeconds !== undefined && insideExportWindow(now) && ageSeconds > config.statusStaleAfterSeconds) {
    return 'stopped';
  }
  const blocked = document.blocked;
  const checks = document.checks;
  if (typeof blocked !== 'number' || typeof checks !== 'number') return 'unknown';
  if (blocked > 0) return 'blocked';
  if (checks > 0) return 'check';
  return 'clear';
}

/**
 * The four documents whose as-of the gate compares, and the KST trading day
 * each one names (gate doc §5 「값의 일치」 ②).
 *
 * `null`/absent is a document that names no day at all. That is not a
 * disagreement — it is an absence the readers' own states already report — so
 * it takes no part in the comparison below.
 */
export interface BoardAsOfDays {
  /** `document.date` of the status board. */
  status?: string | null;
  /** `document.date` of the per-symbol rows. */
  symbols?: string | null;
  /** `document.window.to` — the newest day the journal covers. */
  days?: string | null;
  /** The trading day of the session the lower sections describe. */
  session?: string | null;
}

export interface AsOfDay {
  key: keyof BoardAsOfDays;
  day: string;
}

/** The order the gate names them in; also the order the strip prints them. */
const AS_OF_DOCUMENTS = ['status', 'symbols', 'days', 'session'] as const;

/**
 * Every document's own day, when they do NOT all name the same trading day —
 * and an empty list when they agree.
 *
 * **The unit is the KST trading day, and it is not a new threshold.** It is the
 * one freshness unit all four documents already carry, and the one this module
 * already compares: `boardVerdict` judges the board by `date` against
 * `kstToday`, `isTodaysDocument` does the same for the symbols rows, and
 * `unclosedItems` downgrades a «running» phase on a document from another day.
 * Asking «same trading day?» therefore adds no number to the page — asking
 * «within how many seconds?» would.
 *
 * Why the whole list rather than the odd one out: there is no document here
 * that is authoritative about «now» for the others. The board AND the symbols
 * rows both refresh on the same intraday cron — every five minutes, 09-15 KST,
 * Mon-Fri (`tos-export-status-intraday`, `tos-export-symbols-intraday`); the
 * journal is the one written at session end, so from the open until the first
 * session closes it legitimately names yesterday. Which document is «wrong» therefore
 * depends on the hour. Printing each one beside its own day lets the operator
 * see which section is describing which day, which is the fact the gate asks
 * for.
 */
export function asOfDayMismatch(days: BoardAsOfDays): AsOfDay[] {
  const named = AS_OF_DOCUMENTS.map((key) => ({ key, day: days[key] })).filter(
    (entry): entry is AsOfDay => typeof entry.day === 'string' && entry.day !== '',
  );
  return new Set(named.map((entry) => entry.day)).size > 1 ? named : [];
}

/**
 * What the STRIP may claim, which is not always what the board alone says.
 *
 * `mixed` is the one addition: the board counted nothing, but the sections
 * below it are not all describing the same trading day, so the page must not
 * raise that combination to «현재 정상» (gate doc §5).
 */
export type StripVerdict = BoardVerdict | 'mixed';

/**
 * The board's verdict, downgraded to `mixed` when the documents on screen do
 * not share a trading day.
 *
 * Only `clear` is downgraded, and only the VERDICT is: the strip writes the
 * day fact beside every verdict (see `StatusStrip`'s board fact), because the
 * gate asks both to record the fact and to withhold «정상», and a board that
 * counted something is the ordinary case. Every other verdict is already a
 * stronger statement than «the documents are from different days» — a blocked
 * board, a board from another day, a dead export cron — so replacing one of
 * those with a day notice would hide the thing the operator came for.
 */
export function stripVerdict(
  verdict: BoardVerdict,
  mismatch: readonly AsOfDay[],
): StripVerdict {
  return verdict === 'clear' && mismatch.length > 0 ? 'mixed' : verdict;
}

/**
 * The issues, blocks first — the board's own level words, not a literal here.
 *
 * The order is the one an operator reads in: what is stopped comes before what
 * wants a look. Inside a level the exporter's order is preserved, because it is
 * already the order `sts tos status` prints (tenant by tenant, then paper), and
 * re-sorting would make the page and the CLI disagree about the same day.
 *
 * A level the document did not name sorts last rather than being dropped: an
 * unrecognised level is still an issue somebody raised.
 */
export function orderedIssues(
  document: TosStatusDocument | null | undefined,
): TosStatusIssue[] {
  const issues = document?.issues ?? [];
  const blocked = document?.levels?.blocked ?? null;
  const check = document?.levels?.check ?? null;
  const rank = (issue: TosStatusIssue): number => {
    if (blocked != null && issue.level === blocked) return 0;
    if (check != null && issue.level === check) return 1;
    return 2;
  };
  return [...issues].sort((left, right) => rank(left) - rank(right));
}

/** Whether the resident paper cell was running when the board was taken. */
export type PaperLiveness = 'alive' | 'partial' | 'stopped' | 'not-checked' | 'unknown';

/**
 * The resident paper cell's liveness, from the board alone.
 *
 * `not-checked` is its own answer and not a synonym for «stopped»: the
 * exporter reads /proc only for today, so on a past date both flags are false
 * and say nothing at all. Rendering that as «꺼짐» would report an outage for
 * every board older than this morning.
 */
export function paperLiveness(paper: TosStatusPaper | null | undefined): PaperLiveness {
  if (!paper) return 'unknown';
  if (paper.live_check !== true) return 'not-checked';
  const runtime = paper.runtime_alive;
  const driver = paper.driver_alive;
  if (runtime == null || driver == null) return 'unknown';
  if (runtime && driver) return 'alive';
  if (runtime || driver) return 'partial';
  return 'stopped';
}

export const tosStatusApi = {
  getStatus: async () => {
    const { data } = await apiClient.get<TosStatusResponse>('/api/tos/status');
    return data;
  },
};

/** The board counts halted bars by proof status, not by consecutive failures. */
export function proofStatusPhrase(code: string): string {
  const labels: Record<string, string> = {
    PROOF_ACCEPTED: '보유 증명 확인',
    PROOF_UNAVAILABLE: '보유 증명을 받지 못함',
    PROOF_INVALID: '보유 증명이 유효하지 않음',
    PROOF_SCOPE_OR_SIDE_INVALID: '증명의 범위 또는 보유 방향 불일치',
    PROVIDER_NOT_CONFIGURED: '보유 증명 조회 미설정',
    PROVIDER_ERROR: '보유 증명 조회 오류',
    DIRECTION_ERROR: '보유 방향 조회 오류',
    ENTRY_BOUND_UNPROVEN: '진입 기록으로 남은 수량을 증명하지 못함',
    DIRECTION_UNAVAILABLE: '보유 방향 확인 불가',
    // The bound is `tightest_cap(held_quantity, bound.remaining)`
    // (`tos_runtime/riskstate/service.py::_broker_close_effect`), so naming the
    // broker holding alone sent an operator to check the wrong number.
    QUANTITY_EXCEEDS_HELD: '청산 수량이 보유 · 남은 진입 중 작은 한도를 초과',
    QUANTITY_EXCEEDS_ENTRY: '청산 수량이 남은 진입 수량을 초과',
    QUANTITY_UNKNOWN: '청산 수량 확인 불가',
    '증거에 없음': '해당 봉의 위험 단계 기록을 찾지 못함',
  };
  return Object.hasOwn(labels, code) ? `${code} (${labels[code]})` : code;
}
