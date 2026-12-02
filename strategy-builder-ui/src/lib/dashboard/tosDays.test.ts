import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';
import {
  SUPPORTED_DAYS_SCHEMA,
  afterCostsExcludesNote,
  allFillStatesZero,
  bootLabel,
  cleanDays,
  cleanDaysLabel,
  costAbsence,
  costAbsences,
  costAmountLabel,
  dayNotes,
  daysState,
  decisionsNote,
  endCheckDisagrees,
  endCheckNote,
  exitBreakdown,
  exitRuleLabel,
  fillStateItems,
  foldedTenants,
  hasCostFigures,
  isAcceptedDaysDocument,
  isMeasuredDay,
  isRunningDay,
  isWarningDay,
  journalTotals,
  positionAbsentLabel,
  precisionLabel,
  priceDifferenceLabel,
  priceLabel,
  riskCountLabel,
  riskMoneyLabel,
  riskPnlLabel,
  roleLabel,
  shortSha,
  stopVerdictLabel,
  stopVerdictReason,
  strategyTenants,
  tenantAlerts,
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

/** `clean` marks over a run of dates, as one tenant's day rows. */
function daysWith(marks: (boolean | null)[], from = 3): TosDaysDay[] {
  return marks.map((clean, index) => ({
    date: `2026-12-${String(from + index).padStart(2, '0')}`,
    clean,
  }));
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

  it('words a session that has not finished as «진행 중», never as the raw code', () => {
    // The failing input: a day whose `boot` is the 2026-11-29 revision's new
    // value rendered the literal word «running» on the operator's row.
    expect(bootLabel('running')).toBe('진행 중');
    expect(isRunningDay({ boot: 'running' })).toBe(true);
    expect(isRunningDay({ boot: 'ok' })).toBe(false);
    // A running day DID measure something, so a missing count there is
    // «알 수 없음» — «—» would say no session had run.
    expect(isMeasuredDay({ boot: 'running' })).toBe(true);
    expect(isMeasuredDay({ boot: 'ok' })).toBe(true);
    expect(isMeasuredDay({ boot: 'refused' })).toBe(false);
    expect(isMeasuredDay({ boot: 'not_run' })).toBe(false);
  });
});

describe('exitBreakdown', () => {
  const day = (
    exits_by_rule: Record<string, number> | null,
    exits?: number | null,
  ): TosDaysDay => ({ exits_by_rule, exits });

  it('lists 손절 before 목표, and omits the rules that closed nothing', () => {
    expect(
      exitBreakdown(day({ 'R6-EXIT-TAKE-PROFIT': 2, 'R5-EXIT-STOP-LOSS': 1 }, 3)),
    ).toEqual([
      { label: '손절', count: 1 },
      { label: '목표', count: 2 },
    ]);
    expect(exitBreakdown(day({ 'R5-EXIT-STOP-LOSS': 0, 'R6-EXIT-TAKE-PROFIT': 2 }, 2))).toEqual([
      { label: '목표', count: 2 },
    ]);
  });

  it('names the stop and the target by ID SUFFIX, whatever the rule number is', () => {
    // The failing input: the labels were keyed on ONE tree's rule ids, so
    // 005380 (R4/R5) and 000660's VWAP exit printed raw codes on the row.
    expect(exitRuleLabel('R4-EXIT-STOP-LOSS')).toBe('손절');
    expect(exitRuleLabel('R5-EXIT-STOP-LOSS')).toBe('손절');
    expect(exitRuleLabel('R5-EXIT-TAKE-PROFIT')).toBe('목표');
    expect(exitRuleLabel('R6-EXIT-TAKE-PROFIT')).toBe('목표');
    expect(
      exitBreakdown(day({ 'R5-EXIT-TAKE-PROFIT': 1, 'R4-EXIT-STOP-LOSS': 2 }, 3)),
    ).toEqual([
      { label: '손절', count: 2 },
      { label: '목표', count: 1 },
    ]);
  });

  it('words the other exits through the page’s one glossary', () => {
    expect(exitRuleLabel('R2-EXIT-VWAP-REVERTED')).toBe('VWAP 복귀 청산');
    expect(exitRuleLabel('R2-EXIT-RSI-RECOVERED')).toBe('RSI 회복 청산');
    expect(exitRuleLabel('R3-EXIT-EOD')).toBe('장 마감 청산');
  });

  it('prints a rule id it never heard of under its raw code, not dropped', () => {
    expect(exitBreakdown(day({ 'R9-EXIT-TRAILING': 3 }, 3))).toEqual([
      { label: 'R9-EXIT-TRAILING', count: 3 },
    ]);
  });

  it('calls the exits the breakdown cannot account for «규칙 미상»', () => {
    // The failing input: the rule id is not in durable evidence, so a day with
    // no exported bars document carries `{}` — and dropping the difference
    // said the stop closed nothing on a day it closed everything.
    expect(exitBreakdown(day({}, 1))).toEqual([{ label: '규칙 미상', count: 1 }]);
    expect(exitBreakdown(day(null, 2))).toEqual([{ label: '규칙 미상', count: 2 }]);
    expect(exitBreakdown(day({ 'R5-EXIT-STOP-LOSS': 1 }, 3))).toEqual([
      { label: '손절', count: 1 },
      { label: '규칙 미상', count: 2 },
    ]);
  });

  it('is empty when the document carries neither a breakdown nor an exit count', () => {
    expect(exitBreakdown(day(null))).toEqual([]);
    expect(exitBreakdown({})).toEqual([]);
    expect(exitBreakdown(day({}, 0))).toEqual([]);
  });
});

describe('warning days', () => {
  it('reads the judgement off the document’s own `clean`, never off a holding', () => {
    // The failing input: `end_check: not_flat` with `holding_at_close: 0` and
    // `clean: false`. Inferring the warning from the holding rendered that day
    // with no colour and no sentence at all.
    expect(
      isWarningDay({
        clean: false,
        holding_at_close: 0,
        unresolved: [],
        end_check: { outcome: 'not_flat', holding_qty: 1, open_order_count: 0 },
      }),
    ).toBe(true);
    expect(isWarningDay({ clean: true, holding_at_close: 0 })).toBe(false);
    // A day nobody can judge yet is neither — it is «진행 중».
    expect(isWarningDay({ clean: null, holding_at_close: 1, boot: 'running' })).toBe(false);
  });

  it('unfolds every reason as a sentence, so the hue carries nothing alone', () => {
    const sentences = dayNotes({
      boot: 'ok',
      clean: false,
      holding_at_close: 1,
      unresolved: [{ side: 'BUY', qty: 1, limit_price: 100000, reason: '접수 불명 — 브로커 응답 없음' }],
      position_absent: [{ reason: 'QUANTITY_UNSETTLED', bars: 2 }],
    });
    expect(sentences).toHaveLength(3);
    expect(sentences[0]).toContain('1주가 남아 있습니다');
    expect(sentences[1]).toBe('미해결 주문 — 매수 1주 · 지정가 100,000원 — 접수 불명 — 브로커 응답 없음');
    expect(sentences[2]).toBe('포지션 값을 읽지 못함 — 수량 미확정 · 2봉');
  });

  it('never calls a running session’s holding an overnight position', () => {
    // The failing input: today's row, `boot: running` · `holding_at_close: 1`.
    // «세션이 끝났는데 1주가 남아 있습니다» is simply false at 11:00.
    const notes = dayNotes({ boot: 'running', clean: null, holding_at_close: 1, unresolved: [] });
    expect(notes.some((sentence) => sentence.includes('남아 있습니다'))).toBe(false);
    expect(notes[0]).toBe('진행 중 · 이 날은 아직 판정하지 않습니다.');
  });

  it('tells a refused boot, an unrun day and an ordinary one apart in its notes', () => {
    expect(dayNotes({ boot: 'refused', boot_reason: 'digest 불일치', clean: false })[0]).toBe(
      '부팅 거부 — digest 불일치',
    );
    expect(dayNotes({ boot: 'not_run', clean: false })[0]).toBe(
      '세션이 돌지 않았습니다 — 거래 0 인 날과 다릅니다.',
    );
    expect(dayNotes({ boot: 'ok', clean: true })).toEqual([]);
  });

  it('carries the leaf-generation sentence a re-created leaf leaves behind', () => {
    expect(
      dayNotes({
        boot: 'ok',
        clean: false,
        leaf_generation: null,
        leaf_generation_note: '새 잎 — 이전 세대 r1 은 여기서 끝난다',
      }),
    ).toContain('새 잎 — 이전 세대 r1 은 여기서 끝난다');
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

describe('the evening’s end check', () => {
  it('stays silent on a flat evening that agrees with the ledger', () => {
    expect(
      endCheckNote({
        holding_at_close: 0,
        end_check: { outcome: 'flat', holding_qty: 0, open_order_count: 0, reason: null },
      }),
    ).toBeNull();
    // No record at all is «기록이 없다», not a finding.
    expect(endCheckNote({ holding_at_close: 0, end_check: null })).toBeNull();
  });

  it('shows both numbers when the broker read and the evidence disagree', () => {
    // The failing input from the review: `not_flat` with 1 share at the broker
    // and 0 in the evidence rendered «보유 0 · 미해결 없음 · 경고색 없음».
    const day: TosDaysDay = {
      holding_at_close: 0,
      end_check: { outcome: 'not_flat', holding_qty: 1, open_order_count: 0, reason: null },
    };
    expect(endCheckDisagrees(day)).toBe(true);
    expect(endCheckNote(day)).toBe(
      '종료 점검 — 증거와 브로커 조회가 어긋납니다 — 브로커 조회 평탄하지 않음 · 보유 1주 · 미체결 0건 · 증거의 마감 보유 0주',
    );
  });

  it('writes one line for a not-flat evening the evidence agrees with', () => {
    const day: TosDaysDay = {
      holding_at_close: 1,
      end_check: { outcome: 'not_flat', holding_qty: 1, open_order_count: 1, reason: null },
    };
    expect(endCheckDisagrees(day)).toBe(false);
    expect(endCheckNote(day)).toBe(
      '종료 점검 — 브로커 조회 평탄하지 않음 · 보유 1주 · 미체결 1건 · 증거의 마감 보유 1주',
    );
  });

  it('calls an unreadable record unknown and never flat', () => {
    expect(
      endCheckNote({
        holding_at_close: 0,
        end_check: {
          outcome: 'unknown',
          holding_qty: null,
          open_order_count: null,
          reason: 'unreadable_record',
        },
      }),
    ).toBe(
      '종료 점검 — 브로커 조회 확인하지 못함(모름) · 보유 모름 · 미체결 모름 · 사유 unreadable_record · 증거의 마감 보유 0주',
    );
  });

  it('is no disagreement when a not-flat evening left only an open order', () => {
    // Both records say «주식은 없다»; the day is already dirty on not_flat.
    expect(
      endCheckDisagrees({
        holding_at_close: 0,
        end_check: { outcome: 'not_flat', holding_qty: 0, open_order_count: 1 },
      }),
    ).toBe(false);
  });
});

describe('decisionsNote', () => {
  it('says a day with proposals and no order did not reach one', () => {
    // The failing input: the futures trees' `entries: 0` read as «기회가
    // 없었다» with the whole `decisions` block dropped.
    expect(
      decisionsNote({
        decisions: {
          proposals: 12,
          sends: 0,
          halt: { reason: 'STAGE_DENIED', step: 'INDEPENDENT_APPROVAL', time_kst: '13:02' },
        },
      }),
    ).toBe('결정 12 · 전송 0 — 주문에 이르지 못했습니다 · 독립 승인(INDEPENDENT_APPROVAL) 단계에서 거절 · 13:02');
  });

  it('calls a halt without a reason a stop at that stage, not 알 수 없음', () => {
    expect(
      decisionsNote({
        decisions: {
          proposals: 12,
          sends: 0,
          halt: { step: 'INDEPENDENT_APPROVAL', reason: null, time_kst: '13:02' },
        },
      }),
    ).toBe(
      '결정 12 · 전송 0 — 주문에 이르지 못했습니다 · 독립 승인(INDEPENDENT_APPROVAL) 단계에서 멈춤 · 13:02',
    );
  });

  it('says nothing on a day that did send, or that decided nothing', () => {
    expect(decisionsNote({ decisions: { proposals: 2, sends: 2, halt: null } })).toBeNull();
    expect(decisionsNote({ decisions: { proposals: 0, sends: 0, halt: null } })).toBeNull();
    expect(decisionsNote({ decisions: null })).toBeNull();
    expect(decisionsNote({ decisions: { proposals: null, sends: null } })).toBeNull();
  });
});

describe('tenantAlerts', () => {
  it('warns that a tenant whose fills could not be read is not «성과 0 · 무사고»', () => {
    const alerts = tenantAlerts(tenant({ error: '잎 디렉터리를 읽지 못했다 (PermissionError)' }));
    expect(alerts.warnings).toHaveLength(1);
    expect(alerts.warnings[0]).toContain('수를 셀 수 없습니다');
    expect(alerts.warnings[0]).toContain('PermissionError');
  });

  it('warns about an unresolved order outside the day rows only when it taints', () => {
    // The failing input: the whole `unresolved_outside_days` list was dropped,
    // so a window whose orders nobody could place read «미해결 없음» on every
    // row.
    const alerts = tenantAlerts(
      tenant({
        unresolved_outside_days: [
          {
            date: '2026-12-02',
            side: 'BUY',
            qty: 1,
            limit_price: 100000,
            reason: '미접수',
            why: '구간 이전부터 열려 있다',
            leaf_generation: 'live',
            generation_state: 'live',
            taints: true,
          },
          {
            date: '2026-11-05',
            side: 'BUY',
            qty: 1,
            limit_price: 101000,
            reason: '미접수',
            why: '구간 이전부터 열려 있다',
            leaf_generation: 'r1',
            generation_state: 'archived',
            taints: false,
          },
        ],
      }),
    );
    expect(alerts.warnings).toHaveLength(1);
    expect(alerts.warnings[0]).toContain('12-02');
    expect(alerts.history).toHaveLength(1);
    expect(alerts.history[0]).toContain('보관된 세대');
  });

  it('warns about the fills the PnL could not account for, by the same rule', () => {
    const alerts = tenantAlerts(
      tenant({
        unattributed_fills: [
          {
            date: null,
            side: 'BUY',
            qty: 1,
            reason: '집계 밖 — 진입 봉인을 찾지 못했다',
            leaf_generation: 'live',
            generation_state: 'live',
            taints: true,
          },
        ],
        unmatched_sell_fills: [
          {
            date: '2026-12-04',
            side: 'SELL',
            qty: 1,
            reason: '짝지을 매수가 없다',
            leaf_generation: 'live',
            generation_state: 'live',
            taints: true,
          },
        ],
      }),
    );
    expect(alerts.warnings).toHaveLength(2);
    expect(alerts.warnings[0]).toContain('집계 밖 체결 — 날짜 모름 매수 1주');
    expect(alerts.warnings[1]).toContain('짝 없는 매도 체결 — 12-04 매도 1주');
  });

  it('lists the leaf generations only when there is more than one', () => {
    expect(tenantAlerts(tenant({ generations: [{ tag: 'live' }] })).generations).toEqual([]);
    const alerts = tenantAlerts(
      tenant({
        generations: [
          { tag: 'r1', from: '2026-11-05', to: '2026-11-13', days_in_window: 0, fills: 2, decisions_read: false },
          { tag: 'live', from: '2026-12-03', to: '2026-12-09', days_in_window: 5, fills: 4, decisions_read: true },
        ],
      }),
    );
    expect(alerts.generations).toHaveLength(2);
    expect(alerts.generations[0]).toContain('잎 r1 · 11-05 ~ 11-13 · 이 구간 0일 · 체결 2건');
    expect(alerts.generations[0]).toContain('결정은 읽지 않았습니다');
  });

  it('has nothing to say about a tenant with nothing outside its rows', () => {
    expect(tenantAlerts(tenant())).toEqual({ warnings: [], history: [], generations: [] });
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
    expect(totals[0]).toMatchObject({ tenants: 2, round_trips: 3, wins: 1, pnl_krw: -200 });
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

  it('counts a transport’s clean days by DATE, never by adding each tenant’s', () => {
    // The exact failing input: two strategy tenants over five trading days,
    // one of them dirty on two of them. Adding `days_clean` gave «8 / 10» for
    // a window with five days in it.
    const totals = journalTotals([
      strategy({
        days: daysWith([true, true, true, false, false]),
        totals: { round_trips: 2, wins: 1, pnl_krw: -500, days_clean: 3, days_total: 5 },
      }),
      strategy({
        tenant: 'cp3-setup-d-stock-005930',
        days: daysWith([true, true, true, true, true]),
        totals: { round_trips: 5, wins: 3, pnl_krw: 4800, days_clean: 5, days_total: 5 },
      }),
    ]);
    expect(totals).toHaveLength(1);
    expect(totals[0].days).toEqual({ clean: 3, total: 5, pending: 0 });
  });
});

describe('cleanDays', () => {
  it('counts the days every strategy tenant came out clean on', () => {
    expect(
      cleanDays([
        tenant({ days: daysWith([true, true, true, false, false]) }),
        tenant({ tenant: 'b', days: daysWith([true, true, true, true, true]) }),
      ]),
    ).toEqual({ clean: 3, total: 5, pending: 0 });
  });

  it('leaves a day nobody can judge yet out of the denominator', () => {
    // The failing input: today's row with `clean: null`. Counting it as a
    // failure read «깨끗한 날 3 / 5» on a window with one day still running.
    expect(
      cleanDays([
        tenant({ days: daysWith([true, true, true, false, null]) }),
        tenant({ tenant: 'b', days: daysWith([true, true, true, true, null]) }),
      ]),
    ).toEqual({ clean: 3, total: 4, pending: 1 });
  });

  it('lets a dirty row settle a day even beside an undecided one', () => {
    // The day already has a finding; «진행 중» would hide it.
    expect(
      cleanDays([
        tenant({ days: daysWith([false]) }),
        tenant({ tenant: 'b', days: daysWith([null]) }),
      ]),
    ).toEqual({ clean: 0, total: 1, pending: 0 });
  });

  it('treats a missing `clean` as undecided rather than as clean', () => {
    expect(cleanDays([tenant({ days: [{ date: '2026-12-03' }] })])).toEqual({
      clean: 0,
      total: 0,
      pending: 1,
    });
  });

  it('is 0 / 0 for a tenant with no day rows at all', () => {
    expect(cleanDays([tenant({ days: [] })])).toEqual({ clean: 0, total: 0, pending: 0 });
    expect(cleanDays([])).toEqual({ clean: 0, total: 0, pending: 0 });
  });

  it('words the count, naming the days it left out', () => {
    expect(cleanDaysLabel({ clean: 3, total: 5, pending: 0 })).toBe('깨끗한 날 3 / 5');
    expect(cleanDaysLabel({ clean: 3, total: 4, pending: 1 })).toBe(
      '깨끗한 날 3 / 4 (진행 중 1일 제외)',
    );
  });
});

describe('R2.4 cost, risk and execution readings', () => {
  it('keeps an unset cost, a measured zero and an unknown risk figure distinct', () => {
    expect(costAmountLabel(null, 'unset')).toBe('미설정');
    expect(costAmountLabel(undefined, 'unset')).toBe('미설정');
    expect(costAmountLabel(0, 'unset')).toBe('0원');
    expect(riskMoneyLabel(null)).toBe('모름');
    expect(riskMoneyLabel(0)).toBe('0원');
    expect(riskCountLabel(null, '일')).toBe('모름');
    expect(riskCountLabel(0, '일')).toBe('0일');
  });

  it('words each cause of an empty cost cell with its own word, never 미설정 for all', () => {
    expect(costAmountLabel(null, 'not_applicable')).toBe('해당 없음');
    expect(costAmountLabel(null, 'uncountable')).toBe('—');
  });

  it('prints a commission, a tax and an MDD unsigned — they are sizes, not PnL', () => {
    // The failing input: a 3,500원 commission read «+3,500원» and a 12,000원
    // MDD read «+12,000원», as if either could be a gain.
    expect(costAmountLabel(3500, 'unset')).toBe('3,500원');
    expect(riskMoneyLabel(12000)).toBe('12,000원');
    // The worst day IS a PnL (`min` over the daily after-cost series), so its
    // sign stays.
    expect(riskPnlLabel(-12000)).toBe('-12,000원');
    expect(riskPnlLabel(12000)).toBe('+12,000원');
    expect(riskPnlLabel(null)).toBe('모름');
  });

  describe('costAbsence — why a cost cell is empty', () => {
    const futures = {
      contract: 'KOSPI200_MINI',
      commission_rate: '0.00003',
      sell_tax_rate: null,
      slippage: null,
      sell_tax_applicable: false,
      sources: {},
      unset: [],
    };
    const stock = {
      contract: 'STOCK',
      commission_rate: '0.0001',
      sell_tax_rate: null,
      slippage: '0.001',
      sell_tax_applicable: true,
      sources: {},
      unset: ['sell_tax_rate'],
    };

    it('never says 미설정 for a futures tenant whose rates are all set', () => {
      // The exact failing input: the futures contract above, whose days carry
      // `{commission_krw: null, tax_krw: null, pnl_after_costs_krw: null}`
      // because `can_trade` is false — NOT because a rate is missing.
      const absences = costAbsences(['KOSPI200_MINI'], { contracts: [futures] });
      expect(absences).toEqual({
        commission: 'uncountable',
        tax: 'not_applicable',
        after_costs: 'uncountable',
      });
    });

    it('says 미설정 only for the cells whose own rate is unset', () => {
      const absences = costAbsences(['STOCK'], { contracts: [stock] });
      expect(absences).toEqual({
        commission: 'uncountable',
        tax: 'unset',
        after_costs: 'unset',
      });
    });

    it('says 미설정 in all three cells when the tenant has no contract at all', () => {
      // `day_report.py::COST_CONTRACT_UNRESOLVED` — the tenant's own line says
      // every cost cell is 미설정.
      expect(costAbsences([null], { contracts: [stock] })).toEqual({
        commission: 'unset',
        tax: 'unset',
        after_costs: 'unset',
      });
    });

    it('states no cause for a contract the header block does not carry', () => {
      expect(costAbsence('tax', ['GONE'], { contracts: [stock] })).toBe('uncountable');
      expect(costAbsence('tax', ['STOCK'], null)).toBe('uncountable');
    });

    it('states no cause for a transport line whose tenants disagree', () => {
      // One tenant's rate is unset and the other's cell is simply uncountable:
      // the sum is null either way, and «미설정» would blame the config for
      // both.
      expect(costAbsence('tax', ['STOCK', 'KOSPI200_MINI'], { contracts: [stock, futures] })).toBe(
        'uncountable',
      );
      expect(costAbsence('tax', ['STOCK', 'STOCK'], { contracts: [stock] })).toBe('unset');
      expect(costAbsence('tax', [], { contracts: [stock] })).toBe('uncountable');
    });

    it('ignores an unset slippage — no cost cell subtracts it', () => {
      expect(
        costAbsences(['LOOSE'], {
          contracts: [{ ...stock, contract: 'LOOSE', sell_tax_rate: '0.0018', unset: ['slippage'] }],
        }),
      ).toEqual({ commission: 'uncountable', tax: 'uncountable', after_costs: 'uncountable' });
    });
  });

  it('adds cost columns only for a document that carries the new keys', () => {
    expect(hasCostFigures(tenant({ days: [{}], totals: null }))).toBe(false);
    expect(hasCostFigures(tenant({ days: [{ tax_krw: null }] }))).toBe(true);
    expect(hasCostFigures(tenant({ totals: { pnl_after_costs_krw: 0 } }))).toBe(true);
  });

  it('names the exclusions whenever after-cost PnL has them', () => {
    expect(afterCostsExcludesNote({ after_costs_excludes: ['미해결 주문', '평가 손익'] })).toBe(
      '비용 후 손익에 빠진 것: 미해결 주문 · 평가 손익',
    );
    expect(afterCostsExcludesNote({ after_costs_excludes: [] })).toBeNull();
    expect(afterCostsExcludesNote(null)).toBeNull();
  });

  it('words all six stop verdicts and a null verdict', () => {
    const cases = [
      ['UNOBSERVED', '발화 없음'],
      ['OBSERVED', '체결 확인'],
      ['UNFILLED', '미체결'],
      ['QUERY_FAILED', '조회 실패'],
      ['NOT_SENT', '미전송'],
      ['PARTIAL', '부분 체결'],
      [null, '판정 없음'],
    ] as const;
    for (const [verdict, label] of cases) expect(stopVerdictLabel(verdict)).toBe(label);
  });

  it('shows an unknown stop verdict verbatim rather than swallowing it', () => {
    expect(stopVerdictLabel('NEW_VERDICT')).toBe('NEW_VERDICT');
  });

  describe('stopVerdictReason — why the day has no stop verdict', () => {
    /** A declared stop rule that IS in the tree, with the day's bars covered. */
    const covered = {
      verdict: null,
      rule_ids_declared: true,
      stop_rule_in_tree: true,
      decision_bars_covered: true,
    } as const;

    it('reads the keys in the exporter’s own order', () => {
      expect(stopVerdictReason({ verdict: null, rule_ids_declared: false }, 'ok')).toBe(
        '손절 규칙 목록 미선언',
      );
      expect(
        stopVerdictReason(
          { verdict: null, rule_ids_declared: true, stop_rule_in_tree: true, decision_bars_covered: false },
          'ok',
        ),
      ).toBe('결정 봉 · 규칙을 다 가리지 못함');
      expect(stopVerdictReason({ ...covered, firings: [] }, 'ok')).toBe('합칠 수 없는 발화');
      expect(stopVerdictReason({ verdict: 'OBSERVED', rule_ids_declared: false }, 'ok')).toBeNull();
    });

    it('splits a tree with no stop rule from a tree nobody could read', () => {
      expect(
        stopVerdictReason({ verdict: null, rule_ids_declared: true, stop_rule_in_tree: false }, 'ok'),
      ).toBe('이 트리에 손절 규칙 없음');
      expect(
        stopVerdictReason({ verdict: null, rule_ids_declared: true, stop_rule_in_tree: null }, 'ok'),
      ).toBe('트리의 손절 규칙 선언을 읽지 못함');
    });

    it('names the boot before the decision bars — a day with no session is not a firing', () => {
      // The exact failing input: a `not_run` day whose keys all say «fine»
      // (`ran = boot != BOOT_NOT_RUN` is the exporter's third null check, and
      // `decision_bars_covered` is true because nothing ran). It printed
      // «판정 없음 · 합칠 수 없는 발화».
      expect(stopVerdictReason({ ...covered, firings: [] }, 'not_run')).toBe('세션이 돌지 않음');
      expect(stopVerdictReason({ ...covered, firings: [] }, 'running')).toBe('세션 진행 중(잠정)');
    });

    it('lets a refused day’s own keys speak first — a boot can be refused after bars ran', () => {
      // Failing input 1: the runner refused the boot mid-session, and the
      // reason the verdict is null is that the day's bars are not covered.
      expect(
        stopVerdictReason(
          { verdict: null, rule_ids_declared: true, stop_rule_in_tree: true, decision_bars_covered: false, firings: [] },
          'refused',
        ),
      ).toBe('결정 봉 · 규칙을 다 가리지 못함');
      // Failing input 2: the same day's firings span two leaf generations.
      expect(
        stopVerdictReason(
          {
            ...covered,
            firings: [
              { rule_id: 'R5-EXIT-STOP-LOSS', leaf_generation: 'r1', verdict: 'UNFILLED' },
              { rule_id: 'R5-EXIT-STOP-LOSS', leaf_generation: 'live', verdict: 'OBSERVED' },
            ],
          },
          'refused',
        ),
      ).toBe('여러 세대의 발화');
      // Only a refused day that recorded no firing at all is the boot's doing.
      expect(stopVerdictReason({ ...covered, firings: [] }, 'refused')).toBe(
        '부팅 거부 — 봉이 돌지 않음',
      );
    });

    it('splits the three shapes a day’s firings cannot be folded into one verdict', () => {
      expect(
        stopVerdictReason(
          {
            ...covered,
            firings: [
              { rule_id: 'R5-EXIT-STOP-LOSS', leaf_generation: 'r1', verdict: 'UNFILLED' },
              { rule_id: 'R5-EXIT-STOP-LOSS', leaf_generation: 'live', verdict: 'OBSERVED' },
            ],
          },
          'ok',
        ),
      ).toBe('여러 세대의 발화');
      expect(
        stopVerdictReason(
          { ...covered, firings: [{ rule_id: 'R5-EXIT-STOP-LOSS', leaf_generation: 'live', verdict: null }] },
          'ok',
        ),
      ).toBe('발화 판정 불가');
      expect(
        stopVerdictReason(
          {
            ...covered,
            firings: [
              { rule_id: 'R5-EXIT-STOP-LOSS', leaf_generation: 'live', verdict: 'PARTIAL' },
              { rule_id: 'R5-EXIT-STOP-LOSS', leaf_generation: 'live', verdict: 'OBSERVED' },
            ],
          },
          'ok',
        ),
      ).toBe('합칠 수 없는 발화');
    });
  });

  it('collapses only an all-zero fill-state record and marks retries as estimated', () => {
    const zero = {
      full: 0,
      partial: 0,
      unfilled: 0,
      unknown: 0,
      never_sent: 0,
      attempts_unreadable: 0,
      same_side_retries_estimated: 0,
    };
    expect(allFillStatesZero(zero)).toBe(true);
    expect(allFillStatesZero({ ...zero, full: null })).toBe(false);
    expect(fillStateItems({ ...zero, same_side_retries_estimated: 2 }).at(-1)).toEqual({
      key: 'same_side_retries_estimated',
      label: '같은 방향 재시도(추정)',
      value: 2,
    });
    expect(fillStateItems({}).map((item) => item.value)).toEqual(Array(7).fill(null));
  });

  it('prints missing price observations as dashes and keeps adverse differences signed', () => {
    expect(priceLabel(null)).toBe('—');
    expect(priceLabel(100000)).toBe('100,000원');
    expect(priceDifferenceLabel(100, '원')).toBe('+100원');
    expect(priceDifferenceLabel(-2.5, 'bp')).toBe('-2.5bp');
    expect(priceDifferenceLabel(null, 'bp')).toBe('—');
    // The exporter's own values — `day_report.py::PRECISION_BAR` is `bar_1m`
    // and `PRECISION_SECOND` is `second`. The invented `BAR`/`SECOND` pair
    // translated nothing the document carries.
    expect(precisionLabel('bar_1m')).toBe('봉(1분)');
    expect(precisionLabel('second')).toBe('초');
    expect(precisionLabel('BAR')).toBe('BAR');
    expect(precisionLabel(null)).toBe('모름');
  });

  it('adds after-cost totals only inside one transport and propagates an unknown addend', () => {
    const lines = journalTotals([
      tenant({ totals: { pnl_krw: 1000, commission_krw: 100, tax_krw: 20, pnl_after_costs_krw: 880 } }),
      tenant({
        tenant: 'same-transport',
        totals: { pnl_krw: 2000, commission_krw: 200, tax_krw: null, pnl_after_costs_krw: null },
      }),
      tenant({
        tenant: 'other-transport',
        transport: 'SYNTHETIC',
        totals: { pnl_krw: 3000, commission_krw: 300, tax_krw: 0, pnl_after_costs_krw: 2700 },
      }),
    ]);
    expect(lines[0]).toMatchObject({ commission_krw: 300, tax_krw: null, pnl_after_costs_krw: null });
    expect(lines[1]).toMatchObject({ commission_krw: 300, tax_krw: 0, pnl_after_costs_krw: 2700 });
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
