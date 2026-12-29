import { apiClient } from './client';
import { glossaryLabel } from './tosGlossary';
import { sessionDayLabel } from './tosBars';
import { krwLabel, pnlFigure } from './tosMoney';

// Wire contract: services/dashboard/routes/tos_days.py, the `tos-days/1`
// document of docs/plans/2026-11-29-kimi-ux-briefs.md K1 (exported on the host
// by `sts tos day --json` / `sts tos export-days` into
// `<projection>/days/window.json`).
//
// Every leaf is optional and nullable because the exporter's own sources report
// "no source == null" and this reader must not turn absence into a fact. The
// document deliberately carries NO filesystem path: this body reaches a browser
// that holds the dashboard API key in its bundle.
//
// Four rules hold across every figure here, and they live in this module so
// the panel cannot drift from them:
//
// * **Absent is never 0.** A day the tenant did not run sends null counts, and
//   a zero would claim «it traded and came out even» where the truth is «there
//   was no session».
// * **`clean` is the single definition of «깨끗한 날».** The exporter decides it
//   per day (contract note ⑫) and this module never re-derives it from a
//   holding of zero: a day whose evening broker read came back `not_flat` is
//   dirty even with an empty ledger, and that was exactly the case the first
//   cut of this reader rendered with no warning at all.
// * **The page never sums.** Clean days by DATE, per-transport totals and the
//   per-tenant day counts all arrive in the document (`strategy_summary`,
//   `totals.days`); a document without them shows that it has none rather than
//   a recount from the rows.
// * **Two transports are two totals, never one.** A KIS mock fill and a
//   synthetic fill are different kinds of money; the exporter groups by
//   `transport` and canary and signal-only tenants are never in a total.

/** The document schema string this reader understands (the route checks it too). */
export const SUPPORTED_DAYS_SCHEMA = 'tos-days/1';

/** `boot` on a day whose session has not finished — never judged either way. */
export const BOOT_RUNNING = 'running';

/** The `end_check.outcome` values the contract names (note ⑰). */
export const END_CHECK_FLAT = 'flat';
export const END_CHECK_NOT_FLAT = 'not_flat';

/** `generation_state` — which leaf an out-of-band item belongs to. */
export const GENERATION_ARCHIVED = 'archived';

export interface TosDaysUnresolved {
  side?: string | null;
  qty?: number | null;
  limit_price?: number | null;
  /** Free text the runtime wrote — why the attempt never resolved. */
  reason?: string | null;
}

export interface TosDaysPositionAbsent {
  /** The kernel's cause code (e.g. QUANTITY_UNSETTLED). */
  reason?: string | null;
  bars?: number | null;
}

/**
 * That evening's broker read of the mock account (contract note ⑰).
 *
 * A DIFFERENT source from `holding_at_close`, which is TOS's own FIFO ledger.
 * `holding_qty` and `open_order_count` are null for **unknown**, never for
 * zero, and a record this page cannot read is never shown as flat.
 */
export interface TosDaysEndCheck {
  /** `flat` / `not_flat` / `unknown`. */
  outcome?: string | null;
  holding_qty?: number | null;
  open_order_count?: number | null;
  /** Why the read never ran: `interrupted` / `tool_absent` / `unreadable_record`. */
  reason?: string | null;
}

export interface TosDaysHalt {
  reason?: string | null;
  step?: string | null;
  time_kst?: string | null;
}

/**
 * Proposals decided and orders sealed that day (contract note ②).
 *
 * Two numbers, never one: proposals with zero sends is «주문에 이르지 못함»,
 * not «거래 없음», and the futures trees are that every single day.
 */
export interface TosDaysDecisions {
  proposals?: number | null;
  sends?: number | null;
  halt?: TosDaysHalt | null;
}

export interface TosDaysCostContract {
  contract?: string | null;
  commission_rate?: string | null;
  sell_tax_rate?: string | null;
  slippage?: string | null;
  sell_tax_applicable?: boolean | null;
  sources?: Record<string, string> | null;
  unset?: string[] | null;
}

export interface TosDaysCostAssumptions {
  contracts?: TosDaysCostContract[] | null;
  after_costs_excludes?: string[] | null;
}

export interface TosDaysGenerationRisk {
  days_counted?: number | null;
  mdd_krw?: number | null;
  worst_day_krw?: number | null;
  max_loss_streak_days?: number | null;
  basis_note?: string | null;
}

export interface TosDaysExitEvaluability {
  bars?: number | null;
  possible?: number | null;
  impossible?: number | null;
  impossible_by_reason?: Record<string, number> | null;
  unrecorded?: number | null;
}

export interface TosDaysRiskStageProof {
  bars?: number | null;
  by_proof_status?: Record<string, number> | null;
  without_close_effect?: number | null;
}

export interface TosDaysPricePath {
  side?: string | null;
  decision_bar_id?: string | null;
  decision_bar_precision?: string | null;
  decision_price_krw?: number | null;
  sent_price_krw?: number | null;
  fill_price_krw?: number | null;
  decision_to_send_krw?: number | null;
  decision_to_send_bp?: number | null;
  send_to_fill_krw?: number | null;
  send_to_fill_bp?: number | null;
}

export interface TosDaysFillStates {
  full?: number | null;
  partial?: number | null;
  unfilled?: number | null;
  unknown?: number | null;
  never_sent?: number | null;
  attempts_unreadable?: number | null;
  same_side_retries_estimated?: number | null;
}

/**
 * One entry reservation released because the broker's balance read flat — NOT
 * because a fill proved the quantity (decision record DR-0006 §4-2).
 *
 * The ledger's transition cause is the same value a fill-proven release
 * carries (`FINAL_QUANTITY_PROOF`), because the kernel admits no other cause
 * into `RELEASED`. The fact that this one was a recognized non-trade change
 * lives only in the `BROKER_FLAT_RELEASE` evidence row the exporter counted
 * here, so this list is the only thing on the page that can tell the two
 * apart.
 *
 * The row has no quantity and no time of day. `balance_reads_gap_ms` is the
 * interval between the releasing poll's two balance reads, from a
 * process-local monotonic clock; `null` means one read was unreadable, not
 * that the gap was zero.
 */
export interface TosDaysBrokerFlatRelease {
  reservation_id?: string | null;
  command_id?: string | null;
  trading_date?: string | null;
  rcl_writer_epoch?: number | null;
  rcl_last_seq?: number | null;
  balance_reads_gap_ms?: number | null;
}

/**
 * One release the runtime attempted and the ledger REFUSED — not a release.
 *
 * The evidence row is written BEFORE the ledger transition, so a refused
 * attempt released nothing. The exporter pairs the two row kinds by
 * `(trading day, command_id)` and reports an attempt that ended that day
 * refused here with the refusal's own `detail` — so a reservation refused on D
 * and released on D+1 stands on both days. What became of it afterwards is not
 * here: the exporter never opens the ledger. Such a day is not clean, and the
 * exporter's `clean` already says so. It is kept out of
 * `broker_flat_releases` so that list's length stays the release count and the
 * page never has to re-count.
 */
export interface TosDaysBrokerFlatReleaseRefusal {
  reservation_id?: string | null;
  command_id?: string | null;
  trading_date?: string | null;
  detail?: string | null;
}

export interface TosDaysStopFiring {
  rule_id?: string | null;
  leaf_generation?: string | null;
  decision_bar_id?: string | null;
  decision_bar_precision?: string | null;
  send_started_time?: string | null;
  send_started_time_precision?: string | null;
  fill_observed_bar_id?: string | null;
  fill_observed_bar_precision?: string | null;
  verdict?: string | null;
}

export interface TosDaysStopExecution {
  rule_ids_declared?: boolean | null;
  stop_rule_in_tree?: boolean | null;
  decision_bars_covered?: boolean | null;
  verdict?: string | null;
  firings?: TosDaysStopFiring[] | null;
}

export interface TosDaysDay {
  date?: string | null;
  /** `ok` / `refused` / `not_run` / `running` — which shape the day is. */
  boot?: string | null;
  /** The exporter's own sentence for a refusal, shown verbatim. */
  boot_reason?: string | null;
  entries?: number | null;
  exits?: number | null;
  round_trips?: number | null;
  wins?: number | null;
  pnl_krw?: number | null;
  /** True when at least one leg fell back to the sealed order price. */
  pnl_has_limit_price_fallback?: boolean | null;
  exits_by_rule?: Record<string, number> | null;
  /** TOS's own FIFO ledger at the close — not a broker balance. */
  holding_at_close?: number | null;
  end_check?: TosDaysEndCheck | null;
  unresolved?: TosDaysUnresolved[] | null;
  /**
   * Reservations released on a flat broker balance (DR-0006). `[]` is «read,
   * and there were none»; `null` is a document written before the key.
   */
  broker_flat_releases?: TosDaysBrokerFlatRelease[] | null;
  broker_flat_release_refusals?: TosDaysBrokerFlatReleaseRefusal[] | null;
  position_absent?: TosDaysPositionAbsent[] | null;
  decisions?: TosDaysDecisions | null;
  /** The generation the day's counts were read from (contract note ⑪). */
  leaf_generation?: string | null;
  leaf_generation_note?: string | null;
  /**
   * The judgement, decided once by the exporter: `true` / `false` / `null` for
   * a day that cannot be judged yet. The page USES this and never recomputes
   * it — see this module's header.
   */
  clean?: boolean | null;
  commission_krw?: number | null;
  tax_krw?: number | null;
  pnl_after_costs_krw?: number | null;
  unresolved_waited_ms_max_lower_bound?: number | null;
  exit_evaluability?: TosDaysExitEvaluability | null;
  risk_stage_proof?: TosDaysRiskStageProof | null;
  price_paths?: TosDaysPricePath[] | null;
  fill_states?: TosDaysFillStates | null;
  stop_execution?: TosDaysStopExecution | null;
}

/** Clean / judged / not-over-yet days, as the exporter's single counter produced them. */
export interface TosDaysCounts {
  clean?: number | null;
  total?: number | null;
  pending?: number | null;
}

export interface TosDaysTransportSummary {
  transport?: string | null;
  source?: string | null;
  tenants?: number | null;
  round_trips?: number | null;
  wins?: number | null;
  pnl_krw?: number | null;
  commission_krw?: number | null;
  tax_krw?: number | null;
  pnl_after_costs_krw?: number | null;
  /** This group's cost contracts, so an empty cost cell can say WHY it is empty. */
  cost_contracts?: (string | null)[] | null;
  days?: TosDaysCounts | null;
}

/** The strategy tenants' totals, one line per transport, in the exporter's order. */
export interface TosDaysStrategySummary {
  days?: TosDaysCounts | null;
  transports?: TosDaysTransportSummary[] | null;
}

export interface TosDaysTotals {
  /** The window's entries, as the exporter summed them; absent in older documents. */
  entries?: number | null;
  exits?: number | null;
  /**
   * The LAST day row's closing holding — `null` is «모름», and a window with no
   * trading day did not close flat. Never a sum: a holding carries, it does not add.
   */
  holding_at_close?: number | null;
  /** Unresolved attempts over the window's days, counted per day by the exporter. */
  unresolved_count?: number | null;
  round_trips?: number | null;
  wins?: number | null;
  pnl_krw?: number | null;
  /** This tenant's own days with `clean === true`, as the exporter counted them. */
  days_clean?: number | null;
  days_total?: number | null;
  /** This one tenant's days counted by date, whatever its role; absent in older documents. */
  days?: TosDaysCounts | null;
  commission_krw?: number | null;
  tax_krw?: number | null;
  pnl_after_costs_krw?: number | null;
}

/** One leaf generation the exporter found (contract note ⑯). */
export interface TosDaysGeneration {
  tag?: string | null;
  from?: string | null;
  to?: string | null;
  days_in_window?: number | null;
  fills?: number | null;
  open_quantity_end?: number | null;
  /** False when the generation sits outside the window — fills only. */
  decisions_read?: boolean | null;
  risk?: TosDaysGenerationRisk | null;
}

/**
 * An unresolved order that can stand on no date row (contract note ⑬).
 *
 * `taints` is what the item does to THIS window's judgement, which is not the
 * same as being on the list: an archived generation's order is history, and an
 * order opened after `window.to` does not dirty the days before it.
 */
export interface TosDaysOutsideUnresolved extends TosDaysUnresolved {
  date?: string | null;
  /** Which of the four shapes it is — «구간 이전부터 열려 있다» and friends. */
  why?: string | null;
  leaf_generation?: string | null;
  /** `live` / `archived`. */
  generation_state?: string | null;
  taints?: boolean | null;
}

/** A fill the PnL could not account for (contract note ⑮). */
export interface TosDaysStrayFill {
  date?: string | null;
  side?: string | null;
  qty?: number | null;
  reason?: string | null;
  leaf_generation?: string | null;
  generation_state?: string | null;
  taints?: boolean | null;
}

export interface TosDaysTenant {
  tenant?: string | null;
  symbol?: string | null;
  label?: string | null;
  /** `strategy` / `canary` / `signal_only`. */
  role?: string | null;
  /** `KIS_MOCK` / `SYNTHETIC` — the line PnL may never cross. */
  transport?: string | null;
  /**
   * One sentence when some generation's fills could not be read at all
   * (contract note ⑩). Every `pnl_krw` is then null and no day is clean, so a
   * page that drops this key renders «셀 수 없는 구간» as «성과 0 · 무사고».
   */
  error?: string | null;
  generations?: TosDaysGeneration[] | null;
  unresolved_outside_days?: TosDaysOutsideUnresolved[] | null;
  unattributed_fills?: TosDaysStrayFill[] | null;
  unmatched_sell_fills?: TosDaysStrayFill[] | null;
  days?: TosDaysDay[] | null;
  totals?: TosDaysTotals | null;
  source?: string | null;
  cost_contract?: string | null;
}

export interface TosDaysWindow {
  from?: string | null;
  to?: string | null;
}

export interface TosDaysRevision {
  sha?: string | null;
  pinned?: boolean | null;
  /** Booted sessions whose revision could not be read (contract note ⑭). */
  unreadable_sessions?: number | null;
}

export interface TosDaysDocument {
  schema: string;
  generated_at?: string | null;
  window?: TosDaysWindow | null;
  revision?: TosDaysRevision | null;
  /** The caveat every PnL on the page carries («수수료·세금·슬리피지 전»). */
  pnl_basis_note?: string | null;
  tenants?: TosDaysTenant[] | null;
  cost_assumptions?: TosDaysCostAssumptions | null;
  /** Absent in documents exported before the summary existed. */
  strategy_summary?: TosDaysStrategySummary | null;
}

export interface TosDaysResponse {
  available: boolean;
  reason: string | null;
  age_seconds: number | null;
  /**
   * True when the READER had to strip a path or an account-shaped value on the
   * way out — the exporter regressed. The body is safe either way, so the page
   * notes that a sentence was altered rather than refusing to render.
   */
  redacted?: boolean;
  document: TosDaysDocument | null;
}

export type DaysState =
  | 'loading' | 'error' | 'missing' | 'unreadable' | 'invalid' | 'unsupported' | 'unknown' | 'ready';

/**
 * The one acceptance predicate for a days document.
 *
 * The banner and the journal must never disagree about what counts as a usable
 * document — two copies of the same condition means changing one silently
 * blanks or silently renders the other.
 */
export function isAcceptedDaysDocument(
  document: TosDaysDocument | null | undefined,
): document is TosDaysDocument {
  if (!document) return false;
  if (document.schema !== SUPPORTED_DAYS_SCHEMA) return false;
  return Array.isArray(document.tenants);
}

/**
 * Map one response onto a banner state.
 *
 * Prefix matching, because the shared fixture
 * (tests/fixtures/tos/days-reasons.json) declares these as prefixes and the
 * Python side only guarantees each reason *starts with* one. A prefix added
 * there without a branch here fails the UI job rather than landing as
 * 'unknown'.
 */
export function daysState(
  response: TosDaysResponse | undefined,
  connectionFailed: boolean,
): DaysState {
  if (connectionFailed) return 'error';
  if (!response) return 'loading';
  if (!response.available) {
    if (response.reason?.startsWith('days document absent')) return 'missing';
    // Not a data-format problem: the file could not be opened at all
    // (permissions, uid mismatch, a directory in its place). Sending the
    // operator to look at the exporter's output would be the wrong instruction.
    if (response.reason?.startsWith('cannot read days document')) return 'unreadable';
    if (response.reason?.startsWith('unsupported schema')) return 'unsupported';
    if (response.reason?.startsWith('invalid json') || response.reason?.startsWith('schema mismatch')) return 'invalid';
    return 'unknown';
  }
  return isAcceptedDaysDocument(response.document) ? 'ready' : 'invalid';
}

// ---------------------------------------------------------------------------
// Vocabulary — the raw codes of the contract, worded once.
// ---------------------------------------------------------------------------

const ROLE_LABELS: Record<string, string> = {
  strategy: '전략',
  canary: '카나리아',
  signal_only: '신호만',
};

/** The tenant's role in plain Korean; an unknown role prints its raw code. */
export function roleLabel(role: string | null | undefined): string {
  if (role == null) return '알 수 없음';
  return ROLE_LABELS[role] ?? role;
}

const TRANSPORT_LABELS: Record<string, string> = {
  KIS_MOCK: 'KIS 모의',
  SYNTHETIC: '합성',
};

/**
 * The transport in plain Korean. The word matters: it is the line two PnL
 * figures may never cross, so the page says «KIS 모의» rather than «모의» —
 * a synthetic fill is a different kind of money from a mock-account fill.
 */
export function transportLabel(transport: string | null | undefined): string {
  if (transport == null) return '알 수 없음';
  return TRANSPORT_LABELS[transport] ?? transport;
}

/**
 * The boot state in plain Korean; an unknown code prints itself.
 *
 * `running` is «진행 중», not the raw word and not «안 돈 날»: the session has
 * not finished, so the day is neither clean nor dirty and nothing about it is
 * a finding yet (contract note ⑫).
 */
export function bootLabel(boot: string | null | undefined): string {
  if (boot == null) return '알 수 없음';
  if (boot === 'ok') return '정상';
  if (boot === 'refused') return '부팅 거부';
  if (boot === 'not_run') return '안 돈 날';
  if (boot === BOOT_RUNNING) return '진행 중';
  return boot;
}

/** A day whose session has not finished — judged neither way, counted nowhere. */
export function isRunningDay(day: TosDaysDay): boolean {
  return day.boot === BOOT_RUNNING;
}

/**
 * A day that MEASURED something, whichever way it came out.
 *
 * `ok` and `running` both did; `not_run` and a refused boot did not, which is
 * why their missing counts read «—» rather than «알 수 없음».
 */
export function isMeasuredDay(day: TosDaysDay): boolean {
  return day.boot === 'ok' || day.boot === BOOT_RUNNING;
}

const COST_KEYS = ['commission_krw', 'tax_krw', 'pnl_after_costs_krw'] as const;

export function hasCostFigures(tenant: TosDaysTenant): boolean {
  const present = (row: TosDaysDay | TosDaysTotals | null | undefined) =>
    row != null && COST_KEYS.some((key) => row[key] !== undefined);
  return (tenant.days ?? []).some(present) || present(tenant.totals);
}

/** Which cost cell a figure sits in — each one needs its own rates. */
export type CostCell = 'commission' | 'tax' | 'after_costs';

/**
 * Why a cost cell is empty. Three different facts, three different words.
 *
 * `unset` is «율이 설정에 없다» — the ONLY case the exporter calls 미설정
 * (`day_report.py::COST_UNSET`, and `COST_CONTRACT_UNRESOLVED` for a tenant
 * whose contract could not be chosen at all). `not_applicable` is the futures
 * contract's sell tax: there is no value to set. Everything else is a day the
 * figure could not be counted on — `boot == not_run`, a record nobody could
 * read, a tenant that cannot trade (`can_trade = tenant.market == KIND_STOCK`,
 * `day_report.py::_cost_cells(countable=False)`) — and the exporter's own text
 * prints those as «—» (`day_report.py::_money`).
 */
export type CostAbsence = 'unset' | 'not_applicable' | 'uncountable';

const COST_ABSENCE_LABELS: Record<CostAbsence, string> = {
  unset: '미설정',
  not_applicable: '해당 없음',
  uncountable: '—',
};

/** The rates a cell needs. Slippage is in none: no cost cell subtracts it. */
const COST_CELL_RATES: Record<CostCell, readonly string[]> = {
  commission: ['commission_rate'],
  tax: ['sell_tax_rate'],
  after_costs: ['commission_rate', 'sell_tax_rate'],
};

export function costAbsenceLabel(absence: CostAbsence): string {
  return COST_ABSENCE_LABELS[absence];
}

function contractAbsence(
  cell: CostCell,
  contract: string | null | undefined,
  assumptions: TosDaysCostAssumptions | null | undefined,
): CostAbsence {
  // A tenant whose contract could not be chosen has «미설정» in all three
  // cells, and the reason is on the tenant rather than in the header block
  // (`day_report.py::COST_CONTRACT_UNRESOLVED`).
  if (contract == null) return 'unset';
  const head = (assumptions?.contracts ?? []).find((entry) => entry.contract === contract);
  if (head == null) return 'uncountable';
  // The futures head carries `sell_tax_applicable: false` and DROPS
  // `sell_tax_rate` from `unset` (`day_report.py::_cost_block`), so the tax
  // cell has to read the flag — the unset list alone would call it countable.
  if (cell === 'tax' && head.sell_tax_applicable === false) return 'not_applicable';
  const unset = head.unset ?? [];
  return COST_CELL_RATES[cell].some((rate) => unset.includes(rate)) ? 'unset' : 'uncountable';
}

/**
 * Why one cost cell is empty, over the tenants whose figures it adds.
 *
 * One tenant for a date row and for a tenant's own totals; a whole transport
 * group for the window totals, where the exporter nulls the sum as soon as one
 * addend is missing. A mixed group therefore states no cause at all — «—» —
 * rather than claiming the whole line's rate is unset because one tenant's is.
 */
export function costAbsence(
  cell: CostCell,
  contracts: readonly (string | null | undefined)[],
  assumptions: TosDaysCostAssumptions | null | undefined,
): CostAbsence {
  const kinds = new Set(contracts.map((contract) => contractAbsence(cell, contract, assumptions)));
  return kinds.size === 1 ? ([...kinds][0] as CostAbsence) : 'uncountable';
}

/** The three cells' causes at once — what a table row needs to draw itself. */
export function costAbsences(
  contracts: readonly (string | null | undefined)[],
  assumptions: TosDaysCostAssumptions | null | undefined,
): Record<CostCell, CostAbsence> {
  return {
    commission: costAbsence('commission', contracts, assumptions),
    tax: costAbsence('tax', contracts, assumptions),
    after_costs: costAbsence('after_costs', contracts, assumptions),
  };
}

/**
 * A magnitude, unsigned — a commission, a tax, an MDD.
 *
 * `krwLabel` prints a sign, which turns a 3,500원 commission into «+3,500원»
 * and reads as a gain. These three figures are sizes the exporter already
 * made non-negative (`costs.py` multiplies a traded amount by a rate;
 * `risk_stats.drawdown_stats` keeps `mdd` at `max(mdd, peak - cumulative)`),
 * so a `+` carries no information. A negative one would break that contract,
 * so this prints the digits as they are rather than taking an absolute value
 * — hiding the minus is how a broken figure stops looking broken.
 */
export function magnitudeLabel(value: number): string {
  return `${value.toLocaleString('ko-KR', { maximumFractionDigits: 2 })}원`;
}

/** A cost cell: the figure as a magnitude, or the word for why it is empty. */
export function costAmountLabel(
  value: number | null | undefined,
  absence: CostAbsence,
): string {
  return value == null ? costAbsenceLabel(absence) : magnitudeLabel(value);
}

/** A risk MAGNITUDE (MDD) the document may not carry — «모름», never 0. */
export function riskMoneyLabel(value: number | null | undefined): string {
  return value == null ? '모름' : magnitudeLabel(value);
}

/**
 * A risk PnL (the worst day) — signed, because its direction is the fact.
 *
 * `worst_day` is `min(values)` over the daily after-cost PnL
 * (`risk_stats.drawdown_stats`), so it is a loss on any window that had one
 * and a gain on a window that had none. Printing it unsigned would read a
 * -12,000원 day and a +12,000원 day as the same number.
 */
export function riskPnlLabel(value: number | null | undefined): string {
  return value == null ? '모름' : krwLabel(value);
}

export function riskCountLabel(value: number | null | undefined, unit: string): string {
  return value == null ? '모름' : `${value.toLocaleString('ko-KR')}${unit}`;
}

export function afterCostsExcludesNote(
  assumptions: TosDaysCostAssumptions | null | undefined,
): string | null {
  const excluded = assumptions?.after_costs_excludes;
  return excluded != null && excluded.length > 0
    ? `비용 후 손익에 빠진 것: ${excluded.join(' · ')}`
    : null;
}

const STOP_VERDICT_LABELS: Record<string, string> = {
  UNOBSERVED: '발화 없음',
  OBSERVED: '체결 확인',
  UNFILLED: '미체결',
  QUERY_FAILED: '조회 실패',
  NOT_SENT: '미전송',
  PARTIAL: '부분 체결',
};

export function stopVerdictLabel(verdict: string | null | undefined): string {
  if (verdict == null) return '판정 없음';
  return STOP_VERDICT_LABELS[verdict] ?? verdict;
}

/**
 * Why the day's stop verdict is null — in the exporter's own order.
 *
 * `day_report.py::_stop_verdict` decides null in this sequence: the rule ids
 * were never declared, the declared rule is not in this tree (or the tree
 * could not be read), **the session did not run**, the day's decision bars
 * are not all covered, the firings span more than one leaf generation, the
 * firings cannot be folded into one day, and the last firing's own verdict is
 * null. The day's `boot` is the third of those, so it has to be read BEFORE
 * `decision_bars_covered`: a `not_run` day carries
 * `decision_bars_covered: true` (nothing was uncovered — nothing ran), and
 * reading the keys in the wrong order printed «합칠 수 없는 발화» on a day
 * with no session at all.
 *
 * `running` joins `not_run` there — a session still going has not reached its
 * day's verdict yet. `refused` does NOT: a boot can be refused after bars have
 * run, so that one reads last and only for a day with no firing.
 */
export function stopVerdictReason(
  stop: TosDaysStopExecution,
  boot: string | null | undefined,
): string | null {
  if (stop.verdict != null) return null;
  if (stop.rule_ids_declared === false) return '손절 규칙 목록 미선언';
  // false and null are different facts (`day_report.py` §_stop_execution): the
  // canary and the futures trees HAVE no stop rule, while null means the tree's
  // rules or their declaration could not be read.
  if (stop.stop_rule_in_tree === false) return '이 트리에 손절 규칙 없음';
  if (stop.stop_rule_in_tree !== true) return '트리의 손절 규칙 선언을 읽지 못함';
  if (boot === 'not_run') return '세션이 돌지 않음';
  if (boot === BOOT_RUNNING) return '세션 진행 중(잠정)';
  // Three shapes share this branch rather than one: the bars document does not
  // hold all of the day's decision bars, that day's record could not be read
  // at all, and a stop bar the bars document names is missing from the day's
  // index because the tree's rules moved (`day_report.py::_stop_execution`
  // clears `covered` in all three). The wording covers rules as well as bars.
  if (stop.decision_bars_covered === false) return '결정 봉 · 규칙을 다 가리지 못함';
  const firings = stop.firings ?? [];
  if (new Set(firings.map((firing) => firing.leaf_generation)).size > 1) return '여러 세대의 발화';
  if (firings.length === 1 && firings[0].verdict == null) return '발화 판정 불가';
  // A refused boot is not a reason on its own: the runner can refuse AFTER
  // bars have already run (an intraday death, a bad rc), and the exporter
  // judges such a day like any other. So it reads last, and only for a day
  // that recorded no firing — ahead of the two checks above it hid
  // «결정 봉 · 규칙을 다 가리지 못함» and «여러 세대의 발화» behind itself.
  if (boot === 'refused' && firings.length === 0) return '부팅 거부 — 봉이 돌지 않음';
  return '합칠 수 없는 발화';
}

export function isWarningStopVerdict(verdict: string | null | undefined): boolean {
  return verdict === 'UNFILLED' || verdict === 'QUERY_FAILED' || verdict === 'NOT_SENT' || verdict === 'PARTIAL';
}

// `never_sent` is the CLI journal's «브로커 미접수», and the two surfaces must
// not name the same count differently. The page said «미전송», which is a
// DIFFERENT fact and false for most of what the key counts: the exporter folds
// TWO shapes into it (`day_report.py::_never_received` →
// `perf._resolved_as_never_sent`) — a send the broker has no record of
// (`UNCERTAIN_SEND_RECONCILED.outcome == never_accepted`, where an order DID
// leave) and a reservation discarded before any send
// (`RESERVATION_DISCARDED_UNSENT.reason`). «미접수» is true of both and claims
// nothing about whether a send happened; «미전송» denies the send that the
// first shape actually made. (`NOT_SENT` below is a different key — a stop
// that fired whose order never went out — and keeps its own word.)
const FILL_STATE_FIELDS = [
  ['full', '전량'],
  ['partial', '부분'],
  ['unfilled', '미체결'],
  ['unknown', '모름'],
  ['never_sent', '브로커 미접수'],
  ['attempts_unreadable', '읽지 못함'],
  ['same_side_retries_estimated', '같은 방향 재시도(추정)'],
] as const;

export interface FillStateItem {
  key: keyof TosDaysFillStates;
  label: string;
  value: number | null;
}

export function fillStateItems(states: TosDaysFillStates): FillStateItem[] {
  return FILL_STATE_FIELDS.map(([key, label]) => ({ key, label, value: states[key] ?? null }));
}

export function allFillStatesZero(states: TosDaysFillStates): boolean {
  return FILL_STATE_FIELDS.every(([key]) => states[key] === 0);
}

// The exporter's own values (`day_report.py::PRECISION_BAR` /
// `PRECISION_SECOND`): decisions and fill observations are minute bars, only
// the send is a second. An invented `BAR`/`SECOND` pair translated nothing the
// document actually carries, so every precision on screen printed raw.
const PRECISION_LABELS: Record<string, string> = {
  bar_1m: '봉(1분)',
  second: '초',
};

export function precisionLabel(precision: string | null | undefined): string {
  if (precision == null) return '모름';
  return PRECISION_LABELS[precision] ?? precision;
}

export function priceLabel(value: number | null | undefined): string {
  return value == null ? '—' : `${value.toLocaleString('ko-KR', { maximumFractionDigits: 2 })}원`;
}

export function priceDifferenceLabel(value: number | null | undefined, unit: '원' | 'bp'): string {
  const figure = pnlFigure(value);
  return figure ? `${figure.signed}${unit}` : '—';
}

// The exit rules are matched on their ID SUFFIX, not on a full id: the stop
// and the target carry a different rule NUMBER in every tenant tree
// (`R5-EXIT-STOP-LOSS` on 000660, `R4-EXIT-STOP-LOSS` on 005380), and a map
// keyed on one tree's numbers printed the raw id everywhere else.
const EXIT_RULE_SUFFIXES: readonly [string, string][] = [
  ['-EXIT-STOP-LOSS', '손절'],
  ['-EXIT-TAKE-PROFIT', '목표'],
];

/** The label «규칙 미상» exits ride under — closed, but by a rule nobody wrote down. */
export const UNKNOWN_EXIT_RULE_LABEL = '규칙 미상';

/**
 * One exit rule id as a word.
 *
 * The two the brief names resolve by suffix; everything else goes through the
 * page's one glossary, which falls back to the raw id rather than hiding it.
 */
export function exitRuleLabel(ruleId: string): string {
  for (const [suffix, label] of EXIT_RULE_SUFFIXES) {
    if (ruleId.endsWith(suffix)) return label;
  }
  return glossaryLabel(ruleId);
}

/**
 * The day's exits split by the rule that closed them — 손절 and 목표 first,
 * always separable, because «closed at the stop» and «closed at the target»
 * are the two facts the operator reads the column for. Zero counts are
 * omitted: a row of four zeros would bury the one rule that fired.
 *
 * Exits the breakdown cannot account for become «규칙 미상 n» rather than
 * vanishing: the rule id is not in durable evidence (contract note ④), so the
 * sum of this map is BELOW `exits` on every day whose bars document was never
 * exported, and silently dropping the difference would say the stop closed
 * nothing on a day it closed everything.
 */
export function exitBreakdown(day: TosDaysDay): { label: string; count: number }[] {
  const counted = Object.entries(day.exits_by_rule ?? {}).filter(([, count]) => count > 0);
  const rank = (ruleId: string) => {
    const index = EXIT_RULE_SUFFIXES.findIndex(([suffix]) => ruleId.endsWith(suffix));
    return index === -1 ? EXIT_RULE_SUFFIXES.length : index;
  };
  const parts = counted
    .map(([ruleId, count], order) => ({ ruleId, count, order }))
    .sort((a, b) => rank(a.ruleId) - rank(b.ruleId) || a.order - b.order)
    .map(({ ruleId, count }) => ({ label: exitRuleLabel(ruleId), count }));
  const attributed = counted.reduce((sum, [, count]) => sum + count, 0);
  const unattributed = day.exits == null ? 0 : day.exits - attributed;
  if (unattributed > 0) parts.push({ label: UNKNOWN_EXIT_RULE_LABEL, count: unattributed });
  return parts;
}

const SIDE_LABELS: Record<string, string> = { BUY: '매수', SELL: '매도' };

/** `BUY` → 매수; an unknown side prints its raw code. */
export function sideLabel(side: string | null | undefined): string {
  if (side == null) return '방향 모름';
  return SIDE_LABELS[side] ?? side;
}

/** One unresolved attempt as a sentence: «매수 1주 · 지정가 100,000원 — 접수 불명». */
export function unresolvedLabel(attempt: TosDaysUnresolved): string {
  const side = sideLabel(attempt.side);
  const quantity = attempt.qty == null ? '수량 모름' : `${attempt.qty.toLocaleString('ko-KR')}주`;
  const price =
    attempt.limit_price == null
      ? '지정가 모름'
      : `지정가 ${attempt.limit_price.toLocaleString('ko-KR')}원`;
  const head = attempt.qty == null ? `${side} · ${quantity}` : `${side} ${quantity}`;
  const parts = [head, price];
  return attempt.reason ? `${parts.join(' · ')} — ${attempt.reason}` : parts.join(' · ');
}

/**
 * One position-absent run as a sentence. The cause code resolves through the
 * glossary, so the day K2's translations land this sentence turns Korean
 * without a touch here; until then the raw code prints, which is still the
 * truth.
 */
export function positionAbsentLabel(entry: TosDaysPositionAbsent): string {
  const bars = entry.bars == null ? '봉 수 모름' : `${entry.bars.toLocaleString('ko-KR')}봉`;
  return `포지션 값을 읽지 못함 — ${glossaryLabel(entry.reason)} · ${bars}`;
}

/**
 * Whether the evening's broker read and TOS's own ledger disagree about how
 * much stock is still held.
 *
 * `tools/tos_cp3/day_report.py::_end_check_disagrees`, restated: `flat` splits
 * from positive evidence, while `not_flat` splits from an unknown broker
 * quantity or one different from the evidence. An open order with zero shares
 * on both sides still agrees.
 */
export function endCheckDisagrees(day: TosDaysDay): boolean {
  const check = day.end_check;
  if (!check) return false;
  const holding = day.holding_at_close;
  if (check.outcome === END_CHECK_FLAT) return holding != null && holding > 0;
  if (check.outcome === END_CHECK_NOT_FLAT) {
    return check.holding_qty == null || check.holding_qty !== holding;
  }
  return false;
}

const END_CHECK_WORDS: Record<string, string> = {
  [END_CHECK_FLAT]: '평탄',
  [END_CHECK_NOT_FLAT]: '평탄하지 않음',
  unknown: '확인하지 못함(모름)',
};

/** One end-check record as a phrase; a missing number is «모름», never 0. */
export function endCheckPhrase(check: TosDaysEndCheck): string {
  const body = check.outcome == null ? '결과 모름' : (END_CHECK_WORDS[check.outcome] ?? check.outcome);
  const held = check.holding_qty == null ? '보유 모름' : `보유 ${check.holding_qty.toLocaleString('ko-KR')}주`;
  const orders =
    check.open_order_count == null
      ? '미체결 모름'
      : `미체결 ${check.open_order_count.toLocaleString('ko-KR')}건`;
  const tail = check.reason ? ` · 사유 ${glossaryLabel(check.reason)}` : '';
  return `${body} · ${held} · ${orders}${tail}`;
}

/** The sentence a split between the two records is written as. */
export const END_CHECK_DISAGREEMENT = '증거와 브로커 조회가 어긋납니다';

/**
 * The day's end-check line, or null when the evening was quiet.
 *
 * A quiet evening draws NOTHING: `flat` that agrees with the ledger is the
 * ordinary case and a line on every row would teach the operator to skip the
 * column. Everything else gets one line, and a split shows both numbers side
 * by side because the split itself is the finding (contract note ⑰).
 */
export function endCheckNote(day: TosDaysDay): string | null {
  const check = day.end_check;
  if (!check) return null;
  const split = endCheckDisagrees(day);
  if (!split && check.outcome === END_CHECK_FLAT) return null;
  const head = split ? `${END_CHECK_DISAGREEMENT} — ` : '';
  const evidence =
    day.holding_at_close == null
      ? '증거의 마감 보유 알 수 없음'
      : `증거의 마감 보유 ${day.holding_at_close.toLocaleString('ko-KR')}주`;
  return `종료 점검 — ${head}브로커 조회 ${endCheckPhrase(check)} · ${evidence}`;
}

/**
 * «결정 12 · 전송 0 — …» — the line a day with proposals and no order needs.
 *
 * Proposals with zero sends is not «거래 없음»: the strategy decided and the
 * kernel stopped it, which is what the futures trees do every day. Without
 * this line their `entries: 0` reads as «기회가 없었다».
 */
export function decisionsNote(day: TosDaysDay): string | null {
  const decisions = day.decisions;
  if (!decisions) return null;
  const { proposals, sends, halt } = decisions;
  if (proposals == null || sends == null) return null;
  if (proposals === 0 || sends > 0) return null;
  const head = `결정 ${proposals.toLocaleString('ko-KR')} · 전송 ${sends.toLocaleString('ko-KR')}`;
  const where = halt?.step ?? halt?.reason ?? null;
  const gate =
    halt?.step != null
      ? ` · ${glossaryLabel(halt.step)}(${halt.step}) ${halt.reason == null ? '단계에서 멈춤' : glossaryLabel(halt.reason)}`
      : where == null
        ? ''
        : ` · ${glossaryLabel(where)}(${where})`;
  const at = halt?.time_kst ? ` · ${halt.time_kst}` : '';
  return `${head} — 주문에 이르지 못했습니다${gate}${at}`;
}

/** A day that needs the operator's eye. The exporter's judgement, not ours. */
export function isWarningDay(day: TosDaysDay): boolean {
  return day.clean === false;
}

/**
 * The sentences a day unfolds beneath its row — everything the numbers do not
 * show. The row's colour says «look here»; these say what there is to look at,
 * so the hue never carries the fact alone.
 *
 * A running day's holding is NOT one of them: a position inside a session that
 * has not ended is the strategy working, and «세션이 끝났는데 … 익일 보유» on
 * today's row at 11:00 is simply false.
 */
export function dayNotes(day: TosDaysDay): string[] {
  const sentences: string[] = [];
  const running = isRunningDay(day);
  if (day.boot === 'refused') {
    sentences.push(`부팅 거부 — ${day.boot_reason ?? '사유가 기록되지 않았습니다'}`);
  } else if (day.boot === 'not_run') {
    sentences.push('세션이 돌지 않았습니다 — 거래 0 인 날과 다릅니다.');
  } else if (running) {
    const why = day.boot_reason ? ` — ${day.boot_reason}` : '';
    sentences.push(`진행 중${why} · 이 날은 아직 판정하지 않습니다.`);
  } else if (day.boot_reason) {
    sentences.push(day.boot_reason);
  }
  if (day.leaf_generation_note) sentences.push(day.leaf_generation_note);
  const decisions = decisionsNote(day);
  if (decisions) sentences.push(decisions);
  if (!running && (day.holding_at_close ?? 0) > 0) {
    sentences.push(
      `세션이 끝났는데 ${(day.holding_at_close ?? 0).toLocaleString('ko-KR')}주가 남아 있습니다 — 익일 보유입니다.`,
    );
  }
  for (const attempt of day.unresolved ?? []) {
    sentences.push(`미해결 주문 — ${unresolvedLabel(attempt)}`);
  }
  for (const entry of day.position_absent ?? []) {
    sentences.push(positionAbsentLabel(entry));
  }
  const endCheck = endCheckNote(day);
  if (endCheck) sentences.push(endCheck);
  return sentences;
}

// ---------------------------------------------------------------------------
// Tenant-level warnings — the items that stand beside no date row.
// ---------------------------------------------------------------------------

/**
 * The caption on the items that change nothing in this window.
 *
 * It rides beside the «이력» badge the panel draws, so the two together read
 * as the exporter's own line: «이력 · 이 구간의 깨끗한 날 수에 영향이 없다».
 */
export const HISTORY_NOTE = '이 구간의 깨끗한 날 수에 영향이 없습니다';

function dateWord(date: string | null | undefined): string {
  return date == null ? '날짜 모름' : sessionDayLabel(date);
}

function generationWord(item: { leaf_generation?: string | null; generation_state?: string | null }): string {
  const tag = item.leaf_generation ?? '세대 모름';
  return item.generation_state === GENERATION_ARCHIVED ? `${tag} · 보관된 세대` : tag;
}

function outsideSentence(item: TosDaysOutsideUnresolved): string {
  const why = item.why ? ` · ${item.why}` : '';
  return `미해결 주문 — ${dateWord(item.date)} ${unresolvedLabel(item)}${why} · 잎 ${generationWord(item)}`;
}

function straySentence(item: TosDaysStrayFill, kind: string): string {
  const quantity = item.qty == null ? '수량 모름' : `${item.qty.toLocaleString('ko-KR')}주`;
  const reason = item.reason ? ` — ${item.reason}` : '';
  return `${kind} — ${dateWord(item.date)} ${sideLabel(item.side)} ${quantity}${reason} · 잎 ${generationWord(item)}`;
}

export interface TenantAlerts {
  /** Sentences for the things that DO change this window's clean-day count. */
  warnings: string[];
  /** The same kinds of item where `taints` is false — on the list, not in the count. */
  history: string[];
  /** The generations, listed only when there is more than one. */
  generations: string[];
}

/**
 * The warning lines above a tenant's block.
 *
 * Three sources the first cut of this panel dropped entirely: the tenant's own
 * `error` (note ⑩), the unresolved orders that stand on no date row (note ⑬),
 * and the fills the PnL could not account for (note ⑮). With them gone a
 * window whose orders nobody could place rendered «미해결 없음» on every row.
 *
 * The split on `taints` is the 2nd revision's whole point: being on the list
 * and changing the count are different facts, and warning on both alike pins
 * the 005930 canary's clean days at zero for ever.
 */
export function tenantAlerts(tenant: TosDaysTenant): TenantAlerts {
  const warnings: string[] = [];
  const history: string[] = [];
  if (tenant.error) {
    warnings.push(`기록을 읽지 못해 이 tenant 의 수를 셀 수 없습니다 — ${tenant.error}`);
  }
  for (const item of tenant.unresolved_outside_days ?? []) {
    (item.taints === true ? warnings : history).push(outsideSentence(item));
  }
  for (const item of tenant.unattributed_fills ?? []) {
    (item.taints === true ? warnings : history).push(straySentence(item, '집계 밖 체결'));
  }
  for (const item of tenant.unmatched_sell_fills ?? []) {
    (item.taints === true ? warnings : history).push(straySentence(item, '짝 없는 매도 체결'));
  }
  const found = tenant.generations ?? [];
  const generations =
    found.length > 1
      ? found.map((generation) => {
          const span = `${dateWord(generation.from)} ~ ${dateWord(generation.to)}`;
          const days = generation.days_in_window == null ? '알 수 없음' : `${generation.days_in_window}일`;
          const fills = generation.fills == null ? '알 수 없음' : `${generation.fills}건`;
          const read = generation.decisions_read === false ? ' · 결정은 읽지 않았습니다' : '';
          return `잎 ${generation.tag ?? '세대 모름'} · ${span} · 이 구간 ${days} · 체결 ${fills}${read}`;
        })
      : [];
  return { warnings, history, generations };
}

/** The tenants a total covers — the ones that actually order. */
export function strategyTenants(document: TosDaysDocument | null | undefined): TosDaysTenant[] {
  return (document?.tenants ?? []).filter((tenant) => tenant.role === 'strategy');
}

/** The folded-away tenants: canary and signal-only, never in a total. */
export function foldedTenants(document: TosDaysDocument | null | undefined): TosDaysTenant[] {
  return (document?.tenants ?? []).filter((tenant) => tenant.role !== 'strategy');
}

/** `깨끗한 날 3 / 4 (진행 중 1일 제외)`; null when the document did not carry the count. */
export function cleanDaysLabel(count: TosDaysCounts | null | undefined): string | null {
  if (count?.clean == null || count.total == null || count.pending == null) return null;
  const tail = count.pending > 0 ? ` (진행 중 ${count.pending}일 제외)` : '';
  return `깨끗한 날 ${count.clean} / ${count.total}${tail}`;
}

/** `0123abcd4567` → `0123abcd`; a missing sha stays missing. */
export function shortSha(sha: string | null | undefined): string | null {
  return sha ? sha.slice(0, 8) : null;
}

/** `2026-12-03 ~ 2026-12-09` → `12-03 ~ 12-09`. */
export function windowLabel(window: TosDaysWindow | null | undefined): string {
  if (!window?.from && !window?.to) return '기간 알 수 없음';
  return `${sessionDayLabel(window?.from ?? null)} ~ ${sessionDayLabel(window?.to ?? null)}`;
}

export const tosDaysApi = {
  getDays: async () => {
    const { data } = await apiClient.get<TosDaysResponse>('/api/tos/days');
    return data;
  },
};
