import { apiClient } from './client';

// Wire contract: services/dashboard/routes/tos_symbols.py. Usage plan
// docs/plans/2026-11-19-tos-usage-plan.md §5 «종목별 운영 화면».
//
// Every leaf is optional and nullable because the exporter's own sources report
// "no source == null" and this reader must not turn absence into a fact. The
// document deliberately carries NO filesystem path: the exporter emits none and
// reduces even a leaf-read failure to an exception type name, because this body
// reaches a browser that holds the dashboard API key in its bundle.
//
// Nothing here is a broker read. `holding` is what TOS's own evidence still has
// open (FIFO lots, `holding_basis`), which is why the panel labels it «TOS 기준»
// rather than «잔고».

/** The document version this reader understands (export_symbols.SYMBOLS_SCHEMA_VERSION). */
export const SUPPORTED_SYMBOLS_SCHEMA_VERSION = 1;

/** The only holding basis this page knows how to label. */
export const TOS_LEDGER_HOLDING_BASIS = 'TOS_LEDGER_FIFO_OPEN_LOTS';

/** The only fill-time basis this page knows how to label. */
export const ORDER_BAR_TIME_BASIS = 'ORDER_BAR';

export interface TosSymbolFill {
  quantity?: string | null;
  order_price_krw?: string | null;
  execution_price_krw?: string | null;
  price_basis?: string | null;
  broker_execution_id?: string | null;
  /**
   * KST `HH:MM` of the bar whose decision produced the order — NOT a broker fill
   * clock, which the evidence does not carry. `time_basis` names that, and is
   * null exactly when this is.
   */
  time_kst?: string | null;
  time_basis?: string | null;
}

export interface TosSymbolSide {
  fills?: number | null;
  quantity?: string | null;
  last?: TosSymbolFill | null;
}

export interface TosSymbolHolding {
  quantity?: string | null;
  lots?: number | null;
  basis?: string | null;
}

export interface TosSymbolHaltReason {
  reason?: string | null;
  step?: string | null;
  time_kst?: string | null;
}

export interface TosSymbolHalt {
  error?: string | null;
  last_flow?: TosSymbolHaltReason | null;
  last_withheld?: TosSymbolHaltReason | null;
  flow_counts?: Record<string, number> | null;
}

export interface TosSymbolSession {
  name?: string | null;
  /** `null` means no session ran today — not "unknown status of a session". */
  status?: string | null;
  boot_at?: string | null;
  end_at?: string | null;
  run_rc?: number | null;
}

/** `RENDER.yaml::market` — the two tenant kinds that exist. */
export const TENANT_KIND_STOCK = 'stock';
export const TENANT_KIND_FUTURES = 'futures';

/** Realized PnL over one period. FIFO, fees/taxes NOT deducted. */
export interface TosSymbolPnlPeriod {
  pnl_krw?: string | null;
  /**
   * Which price the figure is built on. `EXECUTION` is the broker's average
   * execution price; anything else means at least one leg fell back to the
   * limit price the order sealed, and the page must say so.
   */
  pnl_basis?: string | null;
  closed_round_trips?: number | null;
  wins?: number | null;
  buy_fills?: number | null;
  sell_fills?: number | null;
  quantity_bought?: string | null;
  quantity_sold?: string | null;
  /** Cumulative only — what the FIFO still holds open. */
  open_quantity?: string | null;
  open_lots?: number | null;
}

/** One order attempt the FIFO could not account for («집계 밖» in `sts tos perf`). */
export interface TosSymbolUnresolvedAttempt {
  status?: string | null;
  /** The CLI's own word for the status — «미해결» / «비체결 종료». */
  status_label?: string | null;
  side?: string | null;
  quantity?: string | null;
  order_price_krw?: string | null;
  broker_execution_id?: string | null;
  trading_date?: string | null;
  /** Why it is outside the PnL, in the sentence `sts tos perf` prints. */
  reason?: string | null;
  /** What was actually observed at the broker, in the same sentence. */
  observation?: string | null;
}

export interface TosSymbolUnresolved {
  count?: number | null;
  attempts?: TosSymbolUnresolvedAttempt[] | null;
}

/** A tenant's realized PnL. Null on a decision-only tenant — never zero. */
export interface TosSymbolPnl {
  today?: TosSymbolPnlPeriod | null;
  cumulative?: TosSymbolPnlPeriod | null;
  unresolved?: TosSymbolUnresolved | null;
}

export interface TosSymbolRow {
  symbol?: string | null;
  tree_id?: string | null;
  /** `stock` or `futures`, from the tenant tree's own render manifest. */
  kind?: string | null;
  /** `LONG`/`SHORT`. Fixed per tenant in config — a label, not an outcome. */
  direction?: string | null;
  /**
   * True on the futures tenants: entries stop at an independent approval step
   * (operator decision 2026-11-05), so `buy`/`sell`/`holding` are null and
   * `pnl` is absent. Rendering those as zeros would claim the tenant traded
   * nothing today instead of that it cannot trade at all.
   */
  decision_only?: boolean | null;
  session?: TosSymbolSession | null;
  buy?: TosSymbolSide | null;
  sell?: TosSymbolSide | null;
  holding?: TosSymbolHolding | null;
  pnl?: TosSymbolPnl | null;
  halt?: TosSymbolHalt | null;
  ticks?: number | null;
  error?: string | null;
}

export interface TosSymbolsDocument {
  schema_version: number;
  /** The KST day these rows describe. Compared against the viewer's own today. */
  date?: string | null;
  generated_kst?: string | null;
  holding_basis?: string | null;
  symbols?: TosSymbolRow[] | null;
}

export interface TosSymbolsResponse {
  available: boolean;
  reason: string | null;
  age_seconds: number | null;
  /**
   * True when the READER had to strip a path or an account-shaped value on the
   * way out — the exporter regressed. The body is safe either way, so the page
   * notes that a sentence was altered rather than refusing to render.
   */
  redacted?: boolean;
  document: TosSymbolsDocument | null;
}

export type SymbolsState =
  | 'loading' | 'error' | 'missing' | 'unreadable' | 'invalid' | 'unsupported' | 'unknown' | 'ready';

/**
 * The one acceptance predicate for a symbols document.
 *
 * The banner and the table must never disagree about what counts as a usable
 * document — two copies of the same condition means raising the supported
 * version in one place silently blanks or silently renders the other.
 */
export function isAcceptedSymbolsDocument(
  document: TosSymbolsDocument | null | undefined,
): document is TosSymbolsDocument {
  if (!document) return false;
  if (document.schema_version !== SUPPORTED_SYMBOLS_SCHEMA_VERSION) return false;
  return Array.isArray(document.symbols);
}

/**
 * Map one response onto a banner state.
 *
 * Prefix matching, because the shared fixture
 * (tests/fixtures/tos/symbols-reasons.json) declares these as prefixes and the
 * Python side only guarantees each reason *starts with* one. A prefix added
 * there without a branch here fails the UI job rather than landing as 'unknown'.
 */
export function symbolsState(
  response: TosSymbolsResponse | undefined,
  connectionFailed: boolean,
): SymbolsState {
  if (connectionFailed) return 'error';
  if (!response) return 'loading';
  if (!response.available) {
    if (response.reason?.startsWith('symbols document absent')) return 'missing';
    // Not a data-format problem: the file could not be opened at all
    // (permissions, uid mismatch, a directory in its place). Sending the
    // operator to look at the exporter's output would be the wrong instruction.
    if (response.reason?.startsWith('cannot read symbols document')) return 'unreadable';
    if (response.reason?.startsWith('unsupported schema_version')) return 'unsupported';
    if (response.reason?.startsWith('invalid json') || response.reason?.startsWith('schema mismatch')) return 'invalid';
    return 'unknown';
  }
  return isAcceptedSymbolsDocument(response.document) ? 'ready' : 'invalid';
}

/**
 * Today in KST, as `YYYY-MM-DD`.
 *
 * The viewer's own clock and timezone are irrelevant: trading days here are KST
 * (CLAUDE.md, "Timezone"), so a laptop in another zone must not make yesterday's
 * export look current, nor today's look stale.
 */
export function kstToday(now: Date = new Date()): string {
  // en-CA renders ISO-ordered `YYYY-MM-DD`, which is what the document carries.
  return new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Seoul' }).format(now);
}

/**
 * Whether the document describes the current KST trading day.
 *
 * `null` when the document names no date — unknown stays unknown rather than
 * defaulting to "yes, this is today", which is the reading that would let a
 * stopped exporter pass for live trading.
 */
export function isTodaysDocument(
  document: TosSymbolsDocument | null | undefined,
  now: Date = new Date(),
): boolean | null {
  if (!document?.date) return null;
  return document.date === kstToday(now);
}

/** A row's session state as the page words it — `null` status means none ran. */
export type SessionPhase = 'running' | 'settled' | 'none' | 'unknown';

export function sessionPhase(session: TosSymbolSession | null | undefined): SessionPhase {
  const status = session?.status;
  if (status == null) return 'none';
  if (status === 'RUNNING' || status === 'PRE-BOOT') return 'running';
  // ENDED is the only clean settle; FAILED / ABORT / LOST / NOT-BOOTED all mean
  // the session stopped in a way the operator should look at, so they are not
  // folded into "ended" — the page shows the raw status beside the phase.
  if (status === 'ENDED') return 'settled';
  return 'unknown';
}

/**
 * Whether this row's tenant can trade at all.
 *
 * Read from the row's own `decision_only` flag first and from `kind` only as a
 * fallback, because the flag is what the exporter asserts and the kind is a
 * label: a stock tenant that is someday made decision-only must stop showing
 * fill and PnL cells on the strength of the flag alone.
 */
export function isDecisionOnlyRow(row: TosSymbolRow): boolean {
  return row.decision_only === true || (row.decision_only == null && row.kind === TENANT_KIND_FUTURES);
}

/**
 * The rows whose figures may be added up — the ones that actually order.
 *
 * A decision-only row has no realized PnL to sum (its `pnl` is null, not zero)
 * and its hypothetical figure must never enter a total, so the totals row is
 * built from this list rather than from every row in the document.
 */
export function tradingRows(document: TosSymbolsDocument | null | undefined): TosSymbolRow[] {
  return (document?.symbols ?? []).filter((row) => !isDecisionOnlyRow(row));
}

/**
 * The anchor id a SymbolsPanel row carries, so another section can link to it.
 *
 * One function with two callers — the panel that renders the row and the
 * warning band that links to it. Two copies of the format would drift, and a
 * link that lands nowhere is worse than no link.
 *
 * The TREE id comes first and the symbol is only the fallback: a symbol is not
 * unique across tenants (the order-path canary and a strategy tenant have both
 * traded 005930), and two rows sharing one `id` make the document invalid and
 * send every band link to whichever row the browser finds first.
 */
export function symbolRowId(row: TosSymbolRow): string | null {
  const key = row.tree_id ?? row.symbol;
  return key ? `tos-symbol-${key}` : null;
}

/** One thing the day left open: a holding nothing is closing, or an order the FIFO could not account for. */
export type UnclosedItem =
  | {
      kind: 'holding';
      symbol: string;
      rowId: string;
      /** The exporter's decimal string, still unformatted. */
      quantity: string;
      /** Never 'running': a holding inside a live session is the strategy working. */
      phase: Exclude<SessionPhase, 'running'>;
    }
  | {
      kind: 'unresolved';
      symbol: string;
      rowId: string;
      side: string | null;
      quantity: string | null;
      /** The CLI's own word for the status, when the document carries one. */
      statusLabel: string | null;
    };

/**
 * The day's unclosed items, per symbol, in document order.
 *
 * A holding counts only once no session is running it. While a session runs,
 * holding is the strategy doing its job and the band stays silent; once the
 * session settles — or stops badly, or never booted today — the same quantity
 * is a position nothing is closing. Unresolved order attempts count one item
 * per attempt, matching the panel's own list, so the count the band shows and
 * the rows it lands on never disagree.
 *
 * Decision-only tenants never appear: their holding and PnL leaves are null,
 * and null is skipped here, never read as zero.
 *
 * `RUNNING` is believed only on TODAY's document (KST). A document from an
 * earlier day — or one naming no day at all — says what was running when it
 * was written, and a stopped exporter would otherwise keep yesterday's
 * `RUNNING` row silencing the band for ever. Such a row is treated as
 * `unknown`: «세션 확인 필요», which is what is actually known.
 */
export function unclosedItems(
  document: TosSymbolsDocument | null | undefined,
  now: Date = new Date(),
): UnclosedItem[] {
  const items: UnclosedItem[] = [];
  const current = isTodaysDocument(document, now) === true;
  for (const row of document?.symbols ?? []) {
    const rowId = symbolRowId(row);
    const symbol = row.symbol ?? row.tree_id;
    if (!rowId || !symbol) continue;
    const observed = sessionPhase(row.session);
    const phase = !current && observed === 'running' ? 'unknown' : observed;
    if (phase !== 'running' && row.holding?.quantity != null && Number(row.holding.quantity) > 0) {
      items.push({ kind: 'holding', symbol, rowId, quantity: row.holding.quantity, phase });
    }
    for (const attempt of row.pnl?.unresolved?.attempts ?? []) {
      items.push({
        kind: 'unresolved',
        symbol,
        rowId,
        side: attempt.side ?? null,
        quantity: attempt.quantity ?? null,
        statusLabel: attempt.status_label ?? attempt.status ?? null,
      });
    }
  }
  return items;
}

export const tosSymbolsApi = {
  getSymbolsToday: async () => {
    const { data } = await apiClient.get<TosSymbolsResponse>('/api/tos/symbols/today');
    return data;
  },
};
