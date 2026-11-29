import type {
  TosDaysDay,
  TosDaysDocument,
  TosDaysTenant,
} from '@/lib/dashboard/tosDays';

// The K1 trading journal, five trading days of it.
//
// Every value is INVENTED — this is a public repository, so no real fill,
// price or PnL may appear (limit prices are round numbers near 100,000). The
// SHAPE is the `tos-days/1` contract of docs/plans/2026-11-29-kimi-ux-briefs.md
// K1, and it is the same shape tests/unit/dashboard/test_tos_days.py serves:
// two strategy tenants on DIFFERENT transports (so a test can prove their PnL
// is never summed), one canary and two signal-only tenants (folded away,
// never summed), one day with an unresolved attempt (12-08) and one day with
// a refused boot (12-09). The short tenant adds a `not_run` day, because
// «안 돈 날» and «거래 0 인 날» are different screens.
//
// The totals are computed for THESE days rather than copied, so a test that
// asserts a sum is asserting something the fixture can be checked against by
// hand.

const DATES = ['2026-12-03', '2026-12-04', '2026-12-07', '2026-12-08', '2026-12-09'] as const;

const NO_EXITS: Record<string, number> = {
  'R5-EXIT-STOP-LOSS': 0,
  'R6-EXIT-TAKE-PROFIT': 0,
  'R2-EXIT-VWAP-REVERT': 0,
  'R3-EXIT-EOD': 0,
};

/** A day the tenant ran: counts present, flat at the close, nothing open. */
function cleanDay(date: string, overrides: Partial<TosDaysDay> = {}): TosDaysDay {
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
    exits_by_rule: { ...NO_EXITS },
    holding_at_close: 0,
    unresolved: [],
    position_absent: [],
    ...overrides,
  };
}

/** A day the tenant never ran: every count null — never zero — and no reason. */
function notRunDay(date: string): TosDaysDay {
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
    unresolved: [],
    position_absent: [],
  };
}

/** A signal-only tenant's day: signals counted, nothing ordered, no PnL. */
function signalDay(date: string, entries: number, exits: number): TosDaysDay {
  return {
    date,
    boot: 'ok',
    boot_reason: null,
    entries,
    exits,
    round_trips: null,
    wins: null,
    pnl_krw: null,
    pnl_has_limit_price_fallback: null,
    exits_by_rule: null,
    holding_at_close: null,
    unresolved: [],
    position_absent: [],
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
    days: [
      cleanDay('2026-12-03', {
        entries: 1,
        exits: 1,
        round_trips: 1,
        wins: 1,
        pnl_krw: 1500,
        exits_by_rule: { ...NO_EXITS, 'R6-EXIT-TAKE-PROFIT': 1 },
      }),
      cleanDay('2026-12-04', {
        entries: 1,
        exits: 1,
        round_trips: 1,
        wins: 0,
        pnl_krw: -2000,
        exits_by_rule: { ...NO_EXITS, 'R5-EXIT-STOP-LOSS': 1 },
      }),
      cleanDay('2026-12-07'),
      cleanDay('2026-12-08', {
        entries: 1,
        holding_at_close: 1,
        unresolved: [
          { side: 'BUY', qty: 1, limit_price: 100000, reason: '접수 불명 — 브로커 응답 없음' },
        ],
        position_absent: [{ reason: 'QUANTITY_UNSETTLED', bars: 2 }],
      }),
      {
        date: '2026-12-09',
        boot: 'refused',
        boot_reason: '필드 digest 불일치 — 고정 리비전과 다름',
        entries: null,
        exits: null,
        round_trips: null,
        wins: null,
        pnl_krw: null,
        pnl_has_limit_price_fallback: null,
        exits_by_rule: null,
        holding_at_close: null,
        unresolved: [],
        position_absent: [],
      },
    ],
    totals: { round_trips: 2, wins: 1, pnl_krw: -500, days_clean: 3, days_total: 5 },
  };
}

/** 전략 ② — 합성. 12-09 의 손익은 한 다리가 지정가로 떨어졌다. */
function syntheticStrategy(): TosDaysTenant {
  return {
    tenant: 'cp3-setup-d-stock-005930',
    symbol: '005930',
    label: '삼성전자',
    role: 'strategy',
    transport: 'SYNTHETIC',
    days: [
      cleanDay('2026-12-03', {
        entries: 2,
        exits: 2,
        round_trips: 2,
        wins: 1,
        pnl_krw: 3200,
        exits_by_rule: { ...NO_EXITS, 'R6-EXIT-TAKE-PROFIT': 1, 'R2-EXIT-VWAP-REVERT': 1 },
      }),
      cleanDay('2026-12-04'),
      cleanDay('2026-12-07', {
        entries: 1,
        exits: 1,
        round_trips: 1,
        wins: 1,
        pnl_krw: 800,
        exits_by_rule: { ...NO_EXITS, 'R6-EXIT-TAKE-PROFIT': 1 },
      }),
      cleanDay('2026-12-08', {
        entries: 1,
        exits: 1,
        round_trips: 1,
        wins: 1,
        pnl_krw: 1500,
        exits_by_rule: { ...NO_EXITS, 'R6-EXIT-TAKE-PROFIT': 1 },
      }),
      cleanDay('2026-12-09', {
        entries: 1,
        exits: 1,
        round_trips: 1,
        wins: 0,
        pnl_krw: -700,
        pnl_has_limit_price_fallback: true,
        exits_by_rule: { ...NO_EXITS, 'R5-EXIT-STOP-LOSS': 1 },
      }),
    ],
    totals: { round_trips: 5, wins: 3, pnl_krw: 4800, days_clean: 5, days_total: 5 },
  };
}

/** 카나리아 — 주문 경로 점검용. 접혀 있고 합계에서 빠진다. */
function canary(): TosDaysTenant {
  return {
    tenant: 'cp3-order-path-canary',
    symbol: '005930',
    label: '주문 경로 카나리아',
    role: 'canary',
    transport: 'KIS_MOCK',
    days: [
      cleanDay('2026-12-03', {
        entries: 1,
        exits: 1,
        round_trips: 1,
        wins: 1,
        pnl_krw: 100,
        exits_by_rule: { ...NO_EXITS, 'R3-EXIT-EOD': 1 },
      }),
      ...DATES.slice(1).map((date) => cleanDay(date)),
    ],
    totals: { round_trips: 1, wins: 1, pnl_krw: 100, days_clean: 5, days_total: 5 },
  };
}

/** 신호만 ① — LONG. 판단만 기록하므로 왕복·손익은 null 이다. */
function signalOnlyLong(): TosDaysTenant {
  return {
    tenant: 'cp3-setup-d-long',
    symbol: 'A05612',
    label: '코스피200 미니 LONG',
    role: 'signal_only',
    transport: 'SYNTHETIC',
    days: [
      signalDay('2026-12-03', 1, 1),
      signalDay('2026-12-04', 0, 0),
      signalDay('2026-12-07', 2, 1),
      signalDay('2026-12-08', 0, 0),
      signalDay('2026-12-09', 1, 1),
    ],
    totals: { round_trips: null, wins: null, pnl_krw: null, days_clean: 5, days_total: 5 },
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
    days: [
      signalDay('2026-12-03', 1, 0),
      notRunDay('2026-12-04'),
      signalDay('2026-12-07', 0, 0),
      signalDay('2026-12-08', 0, 0),
      signalDay('2026-12-09', 0, 0),
    ],
    totals: { round_trips: null, wins: null, pnl_krw: null, days_clean: 4, days_total: 5 },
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
    revision: { sha: '0123abcd4567', pinned: true },
    pnl_basis_note: '수수료·세금·슬리피지 전',
    tenants: [
      kisMockStrategy(),
      syntheticStrategy(),
      canary(),
      signalOnlyLong(),
      signalOnlyShort(),
    ],
    ...overrides,
  };
}
