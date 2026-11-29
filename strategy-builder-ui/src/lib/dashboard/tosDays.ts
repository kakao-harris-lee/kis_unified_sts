import { apiClient } from './client';
import { glossaryLabel } from './tosGlossary';
import { sessionDayLabel } from './tosBars';

// Wire contract: services/dashboard/routes/tos_days.py, the `tos-days/1`
// document of docs/plans/2026-11-29-kimi-ux-briefs.md K1 (exported on the host
// by `sts tos day --json`).
//
// Every leaf is optional and nullable because the exporter's own sources report
// "no source == null" and this reader must not turn absence into a fact. The
// document deliberately carries NO filesystem path: this body reaches a browser
// that holds the dashboard API key in its bundle.
//
// Three rules hold across every figure here, and they live in this module so
// the panel cannot drift from them:
//
// * **Absent is never 0.** A day the tenant did not run sends null counts, and
//   a zero would claim «it traded and came out even» where the truth is «there
//   was no session».
// * **Two transports are two totals, never one.** A KIS mock fill and a
//   synthetic fill are different kinds of money; `journalTotals` groups by
//   `transport` and no code path adds across groups.
// * **Canary and signal-only tenants are never summed.** They are folded away
//   on the page and excluded from every total — `strategyTenants` is the only
//   list a total is built from.

/** The document schema string this reader understands (the route checks it too). */
export const SUPPORTED_DAYS_SCHEMA = 'tos-days/1';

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

export interface TosDaysDay {
  date?: string | null;
  /** `ok` / `refused` / `not_run` — which shape the day is. */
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
  holding_at_close?: number | null;
  unresolved?: TosDaysUnresolved[] | null;
  position_absent?: TosDaysPositionAbsent[] | null;
}

export interface TosDaysTotals {
  round_trips?: number | null;
  wins?: number | null;
  pnl_krw?: number | null;
  /** Days that booted ok, closed flat and left nothing unresolved. */
  days_clean?: number | null;
  days_total?: number | null;
}

export interface TosDaysTenant {
  tenant?: string | null;
  symbol?: string | null;
  label?: string | null;
  /** `strategy` / `canary` / `signal_only`. */
  role?: string | null;
  /** `KIS_MOCK` / `SYNTHETIC` — the line PnL may never cross. */
  transport?: string | null;
  days?: TosDaysDay[] | null;
  totals?: TosDaysTotals | null;
}

export interface TosDaysWindow {
  from?: string | null;
  to?: string | null;
}

export interface TosDaysRevision {
  sha?: string | null;
  pinned?: boolean | null;
}

export interface TosDaysDocument {
  schema: string;
  generated_at?: string | null;
  window?: TosDaysWindow | null;
  revision?: TosDaysRevision | null;
  /** The caveat every PnL on the page carries («수수료·세금·슬리피지 전»). */
  pnl_basis_note?: string | null;
  tenants?: TosDaysTenant[] | null;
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

/** The boot state in plain Korean; an unknown code prints itself. */
export function bootLabel(boot: string | null | undefined): string {
  if (boot == null) return '알 수 없음';
  if (boot === 'ok') return '정상';
  if (boot === 'refused') return '부팅 거부';
  if (boot === 'not_run') return '안 돈 날';
  return boot;
}

// The exit-rule ids the contract names, in the order the page lists them.
// This is a LABEL map, not a filter: a rule id nobody listed still prints,
// under its raw code, rather than vanishing from the day's breakdown.
const EXIT_RULE_LABELS: [string, string][] = [
  ['R5-EXIT-STOP-LOSS', '손절'],
  ['R6-EXIT-TAKE-PROFIT', '목표'],
  ['R2-EXIT-VWAP-REVERT', '복귀'],
  ['R3-EXIT-EOD', '마감'],
];

/**
 * The day's exits split by the rule that closed them — 손절 and 목표 first,
 * always separable, because «closed at the stop» and «closed at the target»
 * are the two facts the operator reads the column for. Zero counts are
 * omitted: a row of four zeros would bury the one rule that fired.
 */
export function exitBreakdown(day: TosDaysDay): { label: string; count: number }[] {
  const byRule = day.exits_by_rule;
  if (!byRule) return [];
  const known = EXIT_RULE_LABELS.filter(([id]) => (byRule[id] ?? 0) > 0).map(([id, label]) => ({
    label,
    count: byRule[id] ?? 0,
  }));
  const knownIds = new Set(EXIT_RULE_LABELS.map(([id]) => id));
  const rest = Object.entries(byRule)
    .filter(([id, count]) => !knownIds.has(id) && count > 0)
    .map(([id, count]) => ({ label: id, count }));
  return [...known, ...rest];
}

const SIDE_LABELS: Record<string, string> = { BUY: '매수', SELL: '매도' };

/** One unresolved attempt as a sentence: «매수 1주 · 지정가 100,000원 — 접수 불명». */
export function unresolvedLabel(attempt: TosDaysUnresolved): string {
  const side = attempt.side == null ? '방향 모름' : (SIDE_LABELS[attempt.side] ?? attempt.side);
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

/** A day that needs the operator's eye: something is still open or unresolved. */
export function isWarningDay(day: TosDaysDay): boolean {
  return (day.holding_at_close ?? 0) > 0 || (day.unresolved ?? []).length > 0;
}

/**
 * The sentences a warning day unfolds beneath its row. The row's colour says
 * «look here»; these say what there is to look at, so the hue never carries
 * the fact alone.
 */
export function dayWarnings(day: TosDaysDay): string[] {
  const sentences: string[] = [];
  if ((day.holding_at_close ?? 0) > 0) {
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
  return sentences;
}

// ---------------------------------------------------------------------------
// Aggregation — the only sums the page may print.
// ---------------------------------------------------------------------------

/** The tenants whose figures may be added up — the ones that actually order. */
export function strategyTenants(document: TosDaysDocument | null | undefined): TosDaysTenant[] {
  return (document?.tenants ?? []).filter((tenant) => tenant.role === 'strategy');
}

/** The folded-away tenants: canary and signal-only, never in a total. */
export function foldedTenants(document: TosDaysDocument | null | undefined): TosDaysTenant[] {
  return (document?.tenants ?? []).filter((tenant) => tenant.role !== 'strategy');
}

/**
 * A sum over an optional field, or null when any addend is missing.
 *
 * Summing the known rows and silently treating an unreadable one as zero
 * would understate the window — the one way a total here could mislead — so
 * one null makes the whole figure «알 수 없음».
 */
function sumOrNull(values: (number | null | undefined)[]): number | null {
  return values.every((value) => value != null)
    ? (values as number[]).reduce((sum, value) => sum + value, 0)
    : null;
}

export interface TransportTotals {
  transport: string | null;
  tenants: number;
  round_trips: number | null;
  wins: number | null;
  pnl_krw: number | null;
  days_clean: number | null;
  days_total: number | null;
}

/**
 * The strategy tenants' totals, one line per transport.
 *
 * Grouped, never merged: a KIS mock fill and a synthetic fill are different
 * kinds of money, and one number spanning both would claim they are the same.
 * Group order is document order, so the page and the exporter cannot disagree
 * about which line comes first.
 */
export function journalTotals(tenants: TosDaysTenant[]): TransportTotals[] {
  const groups = new Map<string | null, TosDaysTenant[]>();
  for (const tenant of tenants) {
    const key = tenant.transport ?? null;
    groups.set(key, [...(groups.get(key) ?? []), tenant]);
  }
  return [...groups.entries()].map(([transport, group]) => ({
    transport,
    tenants: group.length,
    round_trips: sumOrNull(group.map((tenant) => tenant.totals?.round_trips)),
    wins: sumOrNull(group.map((tenant) => tenant.totals?.wins)),
    pnl_krw: sumOrNull(group.map((tenant) => tenant.totals?.pnl_krw)),
    days_clean: sumOrNull(group.map((tenant) => tenant.totals?.days_clean)),
    days_total: sumOrNull(group.map((tenant) => tenant.totals?.days_total)),
  }));
}

/** The header's «깨끗한 날 X / Y» — the strategy tenants' clean days over the window. */
export function cleanDays(tenants: TosDaysTenant[]): {
  clean: number | null;
  total: number | null;
} {
  return {
    clean: sumOrNull(tenants.map((tenant) => tenant.totals?.days_clean)),
    total: sumOrNull(tenants.map((tenant) => tenant.totals?.days_total)),
  };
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
