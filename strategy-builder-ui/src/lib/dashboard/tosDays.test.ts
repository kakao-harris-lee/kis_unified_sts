import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';
import {
  SUPPORTED_DAYS_SCHEMA,
  bootLabel,
  cleanDays,
  dayWarnings,
  daysState,
  exitBreakdown,
  foldedTenants,
  isAcceptedDaysDocument,
  isWarningDay,
  journalTotals,
  positionAbsentLabel,
  roleLabel,
  shortSha,
  strategyTenants,
  transportLabel,
  unresolvedLabel,
  windowLabel,
  type TosDaysDay,
  type TosDaysDocument,
  type TosDaysResponse,
  type TosDaysTenant,
} from './tosDays';

// The Python side asserts this same file (tests/unit/dashboard/test_tos_days.py).
// A prefix added there without a branch in `daysState` fails HERE rather than
// landing in the panel as 'unknown'.
const fixturePath = join(
  __dirname, '..', '..', '..', '..', 'tests', 'fixtures', 'tos', 'days-reasons.json',
);
const reasons: { reasons: { prefix: string; ui_state: string }[] } = JSON.parse(
  readFileSync(fixturePath, 'utf-8'),
);

function response(overrides: Partial<TosDaysResponse> = {}): TosDaysResponse {
  return { available: false, reason: null, age_seconds: null, document: null, ...overrides };
}

function document(overrides: Partial<TosDaysDocument> = {}): TosDaysDocument {
  return { schema: SUPPORTED_DAYS_SCHEMA, tenants: [], ...overrides };
}

function tenant(overrides: Partial<TosDaysTenant> = {}): TosDaysTenant {
  return {
    tenant: 'cp3-setup-d-stock-000660',
    symbol: '000660',
    label: 'SK하이닉스',
    role: 'strategy',
    transport: 'KIS_MOCK',
    days: [],
    totals: { round_trips: 2, wins: 1, pnl_krw: -500, days_clean: 3, days_total: 5 },
    ...overrides,
  };
}

describe('days reason prefixes', () => {
  it('maps every prefix the API can emit, exactly as the shared fixture declares', () => {
    for (const { prefix, ui_state } of reasons.reasons) {
      expect(daysState(response({ reason: `${prefix}: something` }), false)).toBe(ui_state);
    }
  });

  it('guards the harvest itself so the loop above cannot be vacuous', () => {
    expect(reasons.reasons.map((entry) => entry.prefix)).toContain('days document absent');
    expect(reasons.reasons.length).toBeGreaterThanOrEqual(5);
  });

  it('falls back to unknown for a reason nobody declared', () => {
    expect(daysState(response({ reason: 'a brand new refusal' }), false)).toBe('unknown');
  });
});

describe('daysState', () => {
  it('is loading before the first response and error when the connection failed', () => {
    expect(daysState(undefined, false)).toBe('loading');
    expect(daysState(undefined, true)).toBe('error');
    // A connection failure wins over a cached body: the numbers on screen are
    // last-known, not current.
    expect(daysState(response({ available: true, document: document() }), true)).toBe('error');
  });

  it('is ready only for an accepted document', () => {
    expect(daysState(response({ available: true, document: document() }), false)).toBe('ready');
  });

  it('calls an available-but-unusable document invalid rather than ready', () => {
    // `available: true` with a document this reader cannot accept is the case
    // that would otherwise render a blank table under a green banner.
    expect(daysState(response({ available: true, document: null }), false)).toBe('invalid');
    expect(
      daysState(response({ available: true, document: { schema: 'tos-days/2', tenants: [] } }), false),
    ).toBe('invalid');
  });
});

describe('isAcceptedDaysDocument', () => {
  it('rejects a foreign schema and a document with no tenants array', () => {
    expect(isAcceptedDaysDocument(document())).toBe(true);
    expect(isAcceptedDaysDocument({ schema: 'tos-days/2', tenants: [] })).toBe(false);
    expect(isAcceptedDaysDocument({ schema: SUPPORTED_DAYS_SCHEMA })).toBe(false);
    expect(isAcceptedDaysDocument({ schema: SUPPORTED_DAYS_SCHEMA, tenants: null })).toBe(false);
    expect(isAcceptedDaysDocument(null)).toBe(false);
  });

  it('accepts an empty tenants array — zero tenants is a fact, not a fault', () => {
    expect(isAcceptedDaysDocument(document({ tenants: [] }))).toBe(true);
  });
});

describe('the vocabulary', () => {
  it('words the roles, and an unknown role prints its raw code', () => {
    expect(roleLabel('strategy')).toBe('전략');
    expect(roleLabel('canary')).toBe('카나리아');
    expect(roleLabel('signal_only')).toBe('신호만');
    expect(roleLabel('market_maker')).toBe('market_maker');
    expect(roleLabel(null)).toBe('알 수 없음');
  });

  it('words the transports, and an unknown one prints its raw code', () => {
    expect(transportLabel('KIS_MOCK')).toBe('KIS 모의');
    expect(transportLabel('SYNTHETIC')).toBe('합성');
    expect(transportLabel('KIS_LIVE')).toBe('KIS_LIVE');
    expect(transportLabel(null)).toBe('알 수 없음');
  });

  it('words the boot states, keeping «안 돈 날» apart from a zero-trade day', () => {
    expect(bootLabel('ok')).toBe('정상');
    expect(bootLabel('refused')).toBe('부팅 거부');
    expect(bootLabel('not_run')).toBe('안 돈 날');
    expect(bootLabel(null)).toBe('알 수 없음');
  });
});

describe('exitBreakdown', () => {
  const day = (exits_by_rule: Record<string, number> | null): TosDaysDay => ({ exits_by_rule });

  it('lists 손절 before 목표, and omits the rules that closed nothing', () => {
    expect(
      exitBreakdown(
        day({
          'R5-EXIT-STOP-LOSS': 1,
          'R6-EXIT-TAKE-PROFIT': 2,
          'R2-EXIT-VWAP-REVERT': 0,
          'R3-EXIT-EOD': 0,
        }),
      ),
    ).toEqual([
      { label: '손절', count: 1 },
      { label: '목표', count: 2 },
    ]);
  });

  it('prints a rule id it never heard of under its raw code, not dropped', () => {
    expect(exitBreakdown(day({ 'R9-EXIT-TRAILING': 3 }))).toEqual([
      { label: 'R9-EXIT-TRAILING', count: 3 },
    ]);
  });

  it('is empty when the document carries no breakdown', () => {
    expect(exitBreakdown(day(null))).toEqual([]);
    expect(exitBreakdown({})).toEqual([]);
  });
});

describe('warning days', () => {
  it('flags a day with a holding or an unresolved attempt, and no other', () => {
    expect(isWarningDay({ holding_at_close: 0, unresolved: [] })).toBe(false);
    expect(isWarningDay({ holding_at_close: 1, unresolved: [] })).toBe(true);
    expect(isWarningDay({ holding_at_close: 0, unresolved: [{ side: 'BUY' }] })).toBe(true);
    // A refused boot sends nulls: nothing is known to be open, so nothing is
    // flagged — the boot cell is where that day speaks.
    expect(isWarningDay({ holding_at_close: null, unresolved: null })).toBe(false);
  });

  it('unfolds every reason as a sentence, so the hue carries nothing alone', () => {
    const sentences = dayWarnings({
      holding_at_close: 1,
      unresolved: [{ side: 'BUY', qty: 1, limit_price: 100000, reason: '접수 불명 — 브로커 응답 없음' }],
      position_absent: [{ reason: 'QUANTITY_UNSETTLED', bars: 2 }],
    });
    expect(sentences).toHaveLength(3);
    expect(sentences[0]).toContain('1주가 남아 있습니다');
    expect(sentences[1]).toBe('미해결 주문 — 매수 1주 · 지정가 100,000원 — 접수 불명 — 브로커 응답 없음');
    expect(sentences[2]).toBe('포지션 값을 읽지 못함 — 수량 미확정 · 2봉');
  });

  it('words an unresolved attempt with its side, size, price and reason', () => {
    expect(unresolvedLabel({ side: 'SELL', qty: 2, limit_price: 101000, reason: null })).toBe(
      '매도 2주 · 지정가 101,000원',
    );
    expect(unresolvedLabel({})).toBe('방향 모름 · 수량 모름 · 지정가 모름');
  });

  it('keeps an unknown position-absent code raw rather than hiding it', () => {
    expect(positionAbsentLabel({ reason: 'SOME_FUTURE_CODE', bars: 1 })).toBe(
      '포지션 값을 읽지 못함 — SOME_FUTURE_CODE · 1봉',
    );
  });
});

describe('aggregation', () => {
  const strategy = (overrides: Partial<TosDaysTenant> = {}) => tenant(overrides);

  it('splits strategy tenants from the folded-away canary and signal-only ones', () => {
    const doc = document({
      tenants: [
        strategy(),
        strategy({ tenant: 'cp3-order-path-canary', role: 'canary' }),
        strategy({ tenant: 'cp3-setup-d-long', role: 'signal_only' }),
      ],
    });
    expect(strategyTenants(doc).map((t) => t.tenant)).toEqual(['cp3-setup-d-stock-000660']);
    expect(foldedTenants(doc).map((t) => t.role)).toEqual(['canary', 'signal_only']);
  });

  it('totals per transport — two transports are two lines, never one sum', () => {
    const totals = journalTotals([
      strategy({ transport: 'KIS_MOCK' }),
      strategy({
        tenant: 'cp3-setup-d-stock-005930',
        transport: 'SYNTHETIC',
        totals: { round_trips: 5, wins: 3, pnl_krw: 4800, days_clean: 5, days_total: 5 },
      }),
    ]);
    expect(totals).toHaveLength(2);
    expect(totals[0]).toMatchObject({ transport: 'KIS_MOCK', tenants: 1, pnl_krw: -500 });
    expect(totals[1]).toMatchObject({ transport: 'SYNTHETIC', tenants: 1, pnl_krw: 4800 });
  });

  it('adds tenants sharing one transport, keeping document order', () => {
    const totals = journalTotals([
      strategy({ totals: { round_trips: 1, wins: 1, pnl_krw: 100, days_clean: 4, days_total: 5 } }),
      strategy({
        tenant: 'cp3-setup-d-stock-005930',
        totals: { round_trips: 2, wins: 0, pnl_krw: -300, days_clean: 5, days_total: 5 },
      }),
    ]);
    expect(totals).toHaveLength(1);
    expect(totals[0]).toMatchObject({
      tenants: 2,
      round_trips: 3,
      wins: 1,
      pnl_krw: -200,
      days_clean: 9,
      days_total: 10,
    });
  });

  it('is null — not a silent partial sum — when one tenant’s figure is missing', () => {
    // Treating the unreadable row as zero would understate the window, the one
    // way a total here could mislead.
    const totals = journalTotals([
      strategy(),
      strategy({ tenant: 'cp3-setup-d-stock-005930', totals: { round_trips: 1, wins: 1, pnl_krw: null, days_clean: 5, days_total: 5 } }),
    ]);
    expect(totals).toHaveLength(1);
    expect(totals[0].pnl_krw).toBeNull();
    expect(totals[0].round_trips).toBe(3);
  });

  it('reads the header’s clean-day count off the strategy tenants only', () => {
    expect(
      cleanDays([
        strategy(),
        strategy({
          tenant: 'cp3-setup-d-stock-005930',
          totals: { round_trips: 5, wins: 3, pnl_krw: 4800, days_clean: 5, days_total: 5 },
        }),
      ]),
    ).toEqual({ clean: 8, total: 10 });
    expect(cleanDays([strategy({ totals: null })])).toEqual({ clean: null, total: null });
  });
});

describe('labels', () => {
  it('shortens the revision sha to the eight characters the header prints', () => {
    expect(shortSha('0123abcd4567')).toBe('0123abcd');
    expect(shortSha(null)).toBeNull();
  });

  it('words the window as MM-DD ~ MM-DD', () => {
    expect(windowLabel({ from: '2026-12-03', to: '2026-12-09' })).toBe('12-03 ~ 12-09');
    expect(windowLabel(null)).toBe('기간 알 수 없음');
  });
});
