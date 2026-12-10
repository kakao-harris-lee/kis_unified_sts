import type {
  TosDaysCostAssumptions,
  TosDaysDay,
  TosDaysDocument,
  TosDaysEndCheck,
  TosDaysStrategySummary,
  TosDaysTenant,
  TosDaysTransportSummary,
} from '@/lib/dashboard/tosDays';

// The K1 trading journal, five trading days of it.
//
// Every value is INVENTED — this is a public repository, so no real fill,
// price or PnL may appear (limit prices are round numbers near 100,000). The
// SHAPE is the `tos-days/1` contract of docs/plans/2026-11-29-kimi-ux-briefs.md
// K1 — including its 2nd and 3rd revisions (`clean`, `running`, `end_check`,
// `generation_state`/`taints`) — and it is the same shape
// tests/unit/dashboard/test_tos_days.py serves: two strategy tenants on
// DIFFERENT transports (so a test can prove their PnL is never summed), one
// canary and two signal-only tenants (folded away, never summed), one day with
// an unresolved attempt (12-08) and one day with a refused boot (12-09). The
// short tenant adds a `not_run` day, because «안 돈 날» and «거래 0 인 날» are
// different screens.
//
// Two shapes here were wrong in the first cut and are pinned deliberately.
//
// * **A refused boot's counts are ZEROS, not nulls.** The exporter writes
//   `entries: 0 … pnl_krw: 0` on a day the runner recorded «잎을 열지 않았다»
//   (contract note ①), and `clean: false` is what makes the day a finding —
//   not a row of dashes.
// * **`exits_by_rule` holds only the rules that fired.** The exporter builds it
//   from a Counter, so a day with no exported bars document carries `{}` and
//   its exits land under «규칙 미상» (contract note ④). A zero-filled map was
//   never a shape the exporter can emit.
//
// The day counts and the strategy summary are what `day_report.count_days` and
// `strategy_summary` return for THESE days — 3 / 5 over the two strategy
// tenants, because 12-08 and 12-09 are dirty on 000660 and a dirty row settles
// the day.

const DATES = ['2026-12-03', '2026-12-04', '2026-12-07', '2026-12-08', '2026-12-09'] as const;

/** A quiet evening: the broker says flat and so does the ledger. */
const FLAT_CHECK: TosDaysEndCheck = {
  outcome: 'flat',
  holding_qty: 0,
  open_order_count: 0,
  reason: null,
};

/** No proposal reached an order stage, because none was made. */
const NO_DECISIONS = { proposals: 0, sends: 0, halt: null };

/** A day the tenant ran: counts present, flat at the close, nothing open. */
export function cleanDay(date: string, overrides: Partial<TosDaysDay> = {}): TosDaysDay {
  return {
    date,
    boot: 'ok',
    boot_reason: null,
    entries: 0,
    exits: 0,
    round_trips: 0,
    wins: 0,
    pnl_krw: 0,
    pnl_has_limit_price_fallback: false,
    exits_by_rule: {},
    holding_at_close: 0,
    end_check: { ...FLAT_CHECK },
    unresolved: [],
    position_absent: [],
    decisions: { ...NO_DECISIONS },
    leaf_generation: 'live',
    leaf_generation_note: null,
    clean: true,
    ...overrides,
  };
}

/** A day the tenant never ran: every count null — never zero — and no reason. */
export function notRunDay(date: string): TosDaysDay {
  return {
    date,
    boot: 'not_run',
    boot_reason: null,
    entries: null,
    exits: null,
    round_trips: null,
    wins: null,
    pnl_krw: null,
    pnl_has_limit_price_fallback: null,
    exits_by_rule: null,
    holding_at_close: null,
    end_check: null,
    unresolved: [],
    position_absent: [],
    decisions: null,
    leaf_generation: null,
    leaf_generation_note: null,
    clean: false,
  };
}

/**
 * A day the runner refused to boot.
 *
 * The counts are the exporter's: zeros, with `clean: false` carrying the
 * finding. «셀 수 없는 날» is a different shape (`pnl_krw: null`).
 */
export function refusedDay(date: string, reason: string): TosDaysDay {
  return cleanDay(date, {
    boot: 'refused',
    boot_reason: reason,
    end_check: null,
    decisions: null,
    leaf_generation: null,
    clean: false,
  });
}

/**
 * Today's row, on a session that has not finished.
 *
 * `clean: null` is «아직 판정할 수 없다» and the holding is the strategy
 * working — neither is a failure, and neither may reach the denominator.
 */
export function runningDay(date: string, overrides: Partial<TosDaysDay> = {}): TosDaysDay {
  return cleanDay(date, {
    boot: 'running',
    boot_reason: null,
    entries: 1,
    exits: 0,
    round_trips: 0,
    wins: 0,
    pnl_krw: null,
    holding_at_close: 1,
    end_check: null,
    clean: null,
    ...overrides,
  });
}

/** A signal-only tenant's day: proposals counted, nothing ordered, no PnL. */
export function signalDay(date: string, proposals: number): TosDaysDay {
  return {
    date,
    boot: 'ok',
    boot_reason: null,
    entries: 0,
    exits: 0,
    round_trips: null,
    wins: null,
    pnl_krw: null,
    pnl_has_limit_price_fallback: null,
    exits_by_rule: null,
    holding_at_close: null,
    end_check: null,
    unresolved: [],
    position_absent: [],
    decisions:
      proposals > 0
        ? {
            proposals,
            sends: 0,
            halt: { reason: 'STAGE_DENIED', step: 'INDEPENDENT_APPROVAL', time_kst: '13:02' },
          }
        : { ...NO_DECISIONS },
    leaf_generation: 'live',
    leaf_generation_note: null,
    clean: true,
  };
}

/** 전략 ① — KIS 모의. 12-08 에 미해결 1건, 12-09 에 부팅 거부. */
function kisMockStrategy(): TosDaysTenant {
  return {
    tenant: 'cp3-setup-d-stock-000660',
    symbol: '000660',
    label: 'SK하이닉스',
    role: 'strategy',
    transport: 'KIS_MOCK',
    error: null,
    generations: [
      {
        tag: 'live',
        from: '2026-12-03',
        to: '2026-12-09',
        days_in_window: 5,
        fills: 4,
        open_quantity_end: 1,
        decisions_read: true,
      },
    ],
    unresolved_outside_days: [],
    unattributed_fills: [],
    unmatched_sell_fills: [],
    days: [
      cleanDay('2026-12-03', {
        entries: 1,
        exits: 1,
        round_trips: 1,
        wins: 1,
        pnl_krw: 1500,
        exits_by_rule: { 'R6-EXIT-TAKE-PROFIT': 1 },
        decisions: { proposals: 2, sends: 2, halt: null },
      }),
      cleanDay('2026-12-04', {
        entries: 1,
        exits: 1,
        round_trips: 1,
        wins: 0,
        pnl_krw: -2000,
        exits_by_rule: { 'R5-EXIT-STOP-LOSS': 1 },
        decisions: { proposals: 2, sends: 2, halt: null },
      }),
      cleanDay('2026-12-07'),
      // The dirty day: an order out, one share still held, two bars whose
      // position value the kernel could not read — and the evening's broker
      // read agreeing that the account is not flat.
      cleanDay('2026-12-08', {
        entries: 1,
        holding_at_close: 1,
        end_check: {
          outcome: 'not_flat',
          holding_qty: 1,
          open_order_count: 1,
          reason: null,
        },
        unresolved: [
          { side: 'BUY', qty: 1, limit_price: 100000, reason: '접수 불명 — 브로커 응답 없음' },
        ],
        position_absent: [{ reason: 'QUANTITY_UNSETTLED', bars: 2 }],
        decisions: { proposals: 1, sends: 1, halt: null },
        clean: false,
      }),
      refusedDay('2026-12-09', '필드 digest 불일치 — 고정 리비전과 다름'),
    ],
    totals: {
      entries: 3,
      exits: 2,
      holding_at_close: 0,
      unresolved_count: 1,
      round_trips: 2,
      wins: 1,
      pnl_krw: -500,
      days_clean: 3,
      days_total: 5,
      days: { clean: 3, total: 5, pending: 0 },
    },
  };
}

/**
 * 전략 ② — 합성. 12-09 의 손익은 한 다리가 지정가로 떨어졌고, 12-08 은 봉 문서가
 * 없어 청산 1건의 규칙을 모른다.
 */
function syntheticStrategy(): TosDaysTenant {
  return {
    tenant: 'cp3-setup-d-stock-005930',
    symbol: '005930',
    label: '삼성전자',
    role: 'strategy',
    transport: 'SYNTHETIC',
    error: null,
    generations: [
      {
        tag: 'live',
        from: '2026-12-03',
        to: '2026-12-09',
        days_in_window: 5,
        fills: 10,
        open_quantity_end: 0,
        decisions_read: true,
      },
    ],
    unresolved_outside_days: [],
    unattributed_fills: [],
    unmatched_sell_fills: [],
    days: [
      cleanDay('2026-12-03', {
        entries: 2,
        exits: 2,
        round_trips: 2,
        wins: 1,
        pnl_krw: 3200,
        exits_by_rule: { 'R6-EXIT-TAKE-PROFIT': 1, 'R2-EXIT-VWAP-REVERTED': 1 },
        decisions: { proposals: 4, sends: 4, halt: null },
      }),
      cleanDay('2026-12-04'),
      cleanDay('2026-12-07', {
        entries: 1,
        exits: 1,
        round_trips: 1,
        wins: 1,
        pnl_krw: 800,
        exits_by_rule: { 'R6-EXIT-TAKE-PROFIT': 1 },
        decisions: { proposals: 2, sends: 2, halt: null },
      }),
      cleanDay('2026-12-08', {
        entries: 1,
        exits: 1,
        round_trips: 1,
        wins: 1,
        pnl_krw: 1500,
        // No bars document that day, so the rule that closed it is unknown —
        // «규칙 미상 1», never «손절 0 · 목표 0».
        exits_by_rule: {},
        decisions: { proposals: 2, sends: 2, halt: null },
      }),
      cleanDay('2026-12-09', {
        entries: 1,
        exits: 1,
        round_trips: 1,
        wins: 0,
        pnl_krw: -700,
        pnl_has_limit_price_fallback: true,
        exits_by_rule: { 'R5-EXIT-STOP-LOSS': 1 },
        decisions: { proposals: 2, sends: 2, halt: null },
      }),
    ],
    totals: {
      entries: 5,
      exits: 5,
      holding_at_close: 0,
      unresolved_count: 0,
      round_trips: 5,
      wins: 3,
      pnl_krw: 4800,
      days_clean: 5,
      days_total: 5,
      days: { clean: 5, total: 5, pending: 0 },
    },
  };
}

/**
 * 카나리아 — 주문 경로 점검용. 접혀 있고 합계에서 빠진다.
 *
 * It carries the 2nd revision's real case: two unresolved orders from an
 * ARCHIVED leaf, which are history. They are on the list and they change no
 * day's judgement (`taints: false`), which is why its clean days are 5 and not
 * 0 — treating them as live is what pinned 005930's count at zero for ever.
 */
function canary(): TosDaysTenant {
  return {
    tenant: 'cp3-order-path-canary',
    symbol: '005930',
    label: '주문 경로 카나리아',
    role: 'canary',
    transport: 'KIS_MOCK',
    error: null,
    generations: [
      {
        tag: 'r1',
        from: '2026-11-05',
        to: '2026-11-13',
        days_in_window: 0,
        fills: 2,
        open_quantity_end: 0,
        decisions_read: false,
      },
      {
        tag: 'live',
        from: '2026-12-03',
        to: '2026-12-09',
        days_in_window: 5,
        fills: 2,
        open_quantity_end: 0,
        decisions_read: true,
      },
    ],
    unresolved_outside_days: [
      {
        date: '2026-11-05',
        side: 'BUY',
        qty: 1,
        limit_price: 100000,
        reason: '미접수(마지막 결과 UNKNOWN → 재조회로 확인)',
        why: '구간 이전부터 열려 있다',
        leaf_generation: 'r1',
        generation_state: 'archived',
        taints: false,
      },
      {
        date: '2026-11-13',
        side: 'BUY',
        qty: 1,
        limit_price: 101000,
        reason: '미접수(마지막 결과 UNKNOWN → 재조회로 확인)',
        why: '구간 이전부터 열려 있다',
        leaf_generation: 'r1',
        generation_state: 'archived',
        taints: false,
      },
    ],
    unattributed_fills: [],
    unmatched_sell_fills: [],
    days: [
      cleanDay('2026-12-03', {
        entries: 1,
        exits: 1,
        round_trips: 1,
        wins: 1,
        pnl_krw: 100,
        exits_by_rule: { 'R3-EXIT-EOD': 1 },
        decisions: { proposals: 2, sends: 2, halt: null },
      }),
      ...DATES.slice(1).map((date) => cleanDay(date)),
    ],
    totals: {
      entries: 1,
      exits: 1,
      holding_at_close: 0,
      unresolved_count: 0,
      round_trips: 1,
      wins: 1,
      pnl_krw: 100,
      days_clean: 5,
      days_total: 5,
      days: { clean: 5, total: 5, pending: 0 },
    },
  };
}

/** 신호만 ① — LONG. 판단만 기록하므로 왕복·손익은 null 이고, 전송은 0 이다. */
function signalOnlyLong(): TosDaysTenant {
  return {
    tenant: 'cp3-setup-d-long',
    symbol: 'A05612',
    label: '코스피200 미니 LONG',
    role: 'signal_only',
    transport: 'SYNTHETIC',
    error: null,
    generations: [
      {
        tag: 'live',
        from: '2026-12-03',
        to: '2026-12-09',
        days_in_window: 5,
        fills: 0,
        open_quantity_end: 0,
        decisions_read: true,
      },
    ],
    unresolved_outside_days: [],
    unattributed_fills: [],
    unmatched_sell_fills: [],
    days: [
      signalDay('2026-12-03', 12),
      signalDay('2026-12-04', 0),
      signalDay('2026-12-07', 8),
      signalDay('2026-12-08', 0),
      signalDay('2026-12-09', 3),
    ],
    totals: {
      entries: 0,
      exits: 0,
      holding_at_close: null,
      unresolved_count: 0,
      round_trips: null,
      wins: null,
      pnl_krw: null,
      days_clean: 5,
      days_total: 5,
      days: { clean: 5, total: 5, pending: 0 },
    },
  };
}

/** 신호만 ② — SHORT. 12-04 는 안 돈 날이라 거래 0 인 날과 구분된다. */
function signalOnlyShort(): TosDaysTenant {
  return {
    tenant: 'cp3-setup-d-short',
    symbol: null,
    label: '코스피200 미니 SHORT',
    role: 'signal_only',
    transport: 'SYNTHETIC',
    error: null,
    generations: [
      {
        tag: 'live',
        from: '2026-12-03',
        to: '2026-12-09',
        days_in_window: 4,
        fills: 0,
        open_quantity_end: 0,
        decisions_read: true,
      },
    ],
    unresolved_outside_days: [],
    unattributed_fills: [],
    unmatched_sell_fills: [],
    days: [
      signalDay('2026-12-03', 1),
      notRunDay('2026-12-04'),
      signalDay('2026-12-07', 0),
      signalDay('2026-12-08', 0),
      signalDay('2026-12-09', 0),
    ],
    totals: {
      entries: null,
      exits: null,
      holding_at_close: null,
      unresolved_count: 0,
      round_trips: null,
      wins: null,
      pnl_krw: null,
      days_clean: 4,
      days_total: 5,
      days: { clean: 4, total: 5, pending: 0 },
    },
  };
}

/**
 * `day_report.strategy_summary` over the two strategy tenants above, as the
 * Python producer wrote it — the cost cells are null because these tenants
 * carry no cost figures. Never recomputed here: the page reads it as given.
 */
function defaultStrategySummary(): TosDaysStrategySummary {
  return {
    days: { clean: 3, total: 5, pending: 0 },
    transports: [
      {
        transport: 'KIS_MOCK',
        source: 'real',
        tenants: 1,
        round_trips: 2,
        wins: 1,
        pnl_krw: -500,
        commission_krw: null,
        tax_krw: null,
        pnl_after_costs_krw: null,
        cost_contracts: [null],
        days: { clean: 3, total: 5, pending: 0 },
      },
      {
        transport: 'SYNTHETIC',
        source: 'synthetic',
        tenants: 1,
        round_trips: 5,
        wins: 3,
        pnl_krw: 4800,
        commission_krw: null,
        tax_krw: null,
        pnl_after_costs_krw: null,
        cost_contracts: [null],
        days: { clean: 5, total: 5, pending: 0 },
      },
    ],
  };
}

/** One transport line of a summary; a test that swaps tenants states its own values. */
export function transportSummary(
  overrides: Partial<TosDaysTransportSummary> = {},
): TosDaysTransportSummary {
  return {
    transport: 'KIS_MOCK',
    source: 'real',
    tenants: 1,
    round_trips: 0,
    wins: 0,
    pnl_krw: 0,
    commission_krw: null,
    tax_krw: null,
    pnl_after_costs_krw: null,
    cost_contracts: [null],
    days: { clean: 0, total: 0, pending: 0 },
    ...overrides,
  };
}

/**
 * The five-tenant journal the K1 acceptance names: 전략 2 · 카나리아 1 ·
 * 신호만 2, five days each, one day with an unresolved attempt and one with a
 * refused boot.
 */
export function daysDocument(overrides: Partial<TosDaysDocument> = {}): TosDaysDocument {
  return {
    schema: 'tos-days/1',
    generated_at: '2026-12-09T16:05:00+09:00',
    window: { from: '2026-12-03', to: '2026-12-09' },
    revision: { sha: '0123abcd4567', pinned: true, unreadable_sessions: 0 },
    pnl_basis_note: '수수료·세금·슬리피지 전',
    tenants: [
      kisMockStrategy(),
      syntheticStrategy(),
      canary(),
      signalOnlyLong(),
      signalOnlyShort(),
    ],
    strategy_summary: defaultStrategySummary(),
    ...overrides,
  };
}

export function costAssumptions(
  overrides: Partial<TosDaysCostAssumptions> = {},
): TosDaysCostAssumptions {
  return {
    contracts: [
      {
        contract: 'KOSPI200_MINI',
        commission_rate: '0.001',
        sell_tax_rate: null,
        slippage: '0.002',
        sell_tax_applicable: true,
        sources: {},
        unset: ['sell_tax_rate'],
      },
    ],
    after_costs_excludes: ['미해결 주문', '보유 수량 평가 손익'],
    ...overrides,
  };
}

/** One strategy tenant, for the shapes a test wants on its own. */
export function strategyTenant(overrides: Partial<TosDaysTenant> = {}): TosDaysTenant {
  return {
    tenant: 'cp3-setup-d-stock-000660',
    symbol: '000660',
    label: 'SK하이닉스',
    role: 'strategy',
    transport: 'KIS_MOCK',
    error: null,
    generations: [],
    unresolved_outside_days: [],
    unattributed_fills: [],
    unmatched_sell_fills: [],
    days: [],
    totals: { round_trips: 0, wins: 0, pnl_krw: 0, days_clean: 0, days_total: 0 },
    ...overrides,
  };
}

/** A one-tenant document around whatever shape a test needs to render. */
export function oneTenantDocument(
  tenant: TosDaysTenant,
  overrides: Partial<TosDaysDocument> = {},
): TosDaysDocument {
  return {
    schema: 'tos-days/1',
    generated_at: '2026-12-09T16:05:00+09:00',
    window: { from: '2026-12-03', to: '2026-12-09' },
    revision: { sha: '0123abcd4567', pinned: true, unreadable_sessions: 0 },
    pnl_basis_note: '수수료·세금·슬리피지 전',
    tenants: [tenant],
    ...overrides,
  };
}
