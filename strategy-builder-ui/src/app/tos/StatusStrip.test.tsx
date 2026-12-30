import { render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import StatusStrip from './StatusStrip';
import type { DaysRead, StatusRead, SymbolsRead } from './queries';
import type { ProjectionState, TosProjection } from '@/lib/dashboard/tos';
import type { TosStatusDocument } from '@/lib/dashboard/tosStatus';
import type { TosSymbolsDocument } from '@/lib/dashboard/tosSymbols';
import type { TosDaysDocument } from '@/lib/dashboard/tosDays';
import { statusDocument, symbolsDocument } from '@/test/tosBarsFixture';
import { daysDocument } from '@/test/tosDaysFixture';
import { tosFixture } from '@/test/tosFixture';

const projection = tosFixture();

/** The day every fixture below names, so a day notice is opt-in per test. */
const TODAY = '2026-11-25';

function symbols(
  document: TosSymbolsDocument | null = symbolsDocument(),
  overrides: Partial<SymbolsRead> = {},
): SymbolsRead {
  return {
    state: document ? 'ready' : 'missing',
    document,
    response: { available: document != null, reason: null, age_seconds: 42, document },
    authError: false,
    dataUpdatedAt: Date.now(),
    ...overrides,
  };
}

function status(
  document: TosStatusDocument | null = statusDocument(),
  overrides: Partial<StatusRead> = {},
): StatusRead {
  return {
    state: document ? 'ready' : 'missing',
    document,
    response: { available: document != null, reason: null, age_seconds: 55, document },
    authError: false,
    ...overrides,
  };
}

function daysRead(
  document: TosDaysDocument | null = daysDocument({ window: { from: '2026-11-21', to: TODAY } }),
  overrides: Partial<DaysRead> = {},
): DaysRead {
  return {
    state: document ? 'ready' : 'missing',
    document,
    response: { available: document != null, reason: null, age_seconds: 120, document },
    authError: false,
    ...overrides,
  };
}

function mount(
  state: ProjectionState = 'recent',
  overrides: Partial<TosProjection> | null = {},
  reads: {
    status?: StatusRead;
    symbols?: SymbolsRead;
    days?: DaysRead;
    sessionDay?: string | null;
    sessionState?: 'loading' | 'error' | 'ready';
  } = {},
) {
  render(
    <StatusStrip
      projectionState={state}
      projection={overrides === null ? null : { ...projection, ...overrides }}
      projectionAgeSeconds={3}
      status={reads.status ?? status()}
      symbols={reads.symbols ?? symbols()}
      days={reads.days ?? daysRead()}
      sessionDay={reads.sessionDay === undefined ? TODAY : reads.sessionDay}
      sessionState={reads.sessionState ?? 'ready'}
      stateLabel="아직 상태 파일이 없습니다"
    />,
  );
}

function strip(): HTMLElement {
  return screen.getByRole('region', { name: '지금 상태' });
}

/**
 * The chip whose label is `label`, as a whole list item.
 *
 * `getAllByText` because the same words also appear in the as-of line below
 * the chips («paper 셀 상태: …»), and the chip is the one inside a list item.
 */
function chip(label: string): HTMLElement {
  const found = within(strip())
    .getAllByText(label)
    .map((node) => node.closest('li'))
    .find((item): item is HTMLLIElement => item !== null);
  if (!found) throw new Error(`chip not found: ${label}`);
  return found;
}

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  vi.setSystemTime(new Date('2026-11-25T06:00:00Z')); // 15:00 KST
});

afterEach(() => vi.useRealTimers());

describe('상태 띠', () => {
  it('reports the board’s own counts rather than recounting the issues', () => {
    mount();
    // The exporter took these from the same list it shipped; recounting here
    // is how the page and `sts tos status` would come to disagree.
    expect(chip('상태판')).toHaveTextContent('막힘 0 · 확인 2');
  });

  it('says «오늘 문서 아님» for a board from another day, before any count', () => {
    // A board from yesterday still reads «0 blocks». Showing that as «이상
    // 없음» is exactly how a stopped exporter passes for a healthy morning.
    const old = statusDocument();
    old.date = '2026-11-18';
    mount('recent', {}, { status: status(old) });
    expect(chip('상태판')).toHaveTextContent('오늘 문서 아님');
    expect(chip('상태판')).toHaveTextContent('기준일 2026-11-18');
  });

  it('says 갱신 멈춤 for a board nothing has rewritten since 10:00', () => {
    // 2026-11-25 06:00Z is 15:00 KST, inside the export window; the board is
    // today's and clean, and only its age says the cron died five hours ago.
    const clean = statusDocument();
    clean.checks = 0;
    clean.issues = [];
    mount('recent', {}, {
      status: {
        state: 'ready',
        document: clean,
        response: { available: true, reason: null, age_seconds: 18000, document: clean },
        authError: false,
      },
    });
    expect(chip('상태판')).toHaveTextContent('갱신 멈춤');
    expect(chip('상태판')).toHaveTextContent('5시간 0분 전 기록');
    expect(chip('상태판')).not.toHaveTextContent('이상 없음');
    // The counts are relabelled, not hidden.
    expect(chip('상태판')).toHaveTextContent('마지막 기록 기준 막힘 0 · 확인 0');
    expect(chip('상태판').querySelector('span')?.className).toContain('amber');
  });

  it('says 이상 없음 only when today’s board counted nothing at all', () => {
    const clean = statusDocument();
    clean.checks = 0;
    clean.issues = [];
    mount('recent', {}, { status: status(clean) });
    expect(chip('상태판')).toHaveTextContent('이상 없음');
    expect(chip('상태판').querySelector('span')?.className).toContain('emerald');
  });

  it.each([
    ['종목 기록', 'symbols'],
    ['거래 일지', 'days'],
  ] as const)('treats a failed %s read as unknown instead of a clean board', (label, key) => {
    const clean = statusDocument();
    clean.checks = 0;
    clean.issues = [];
    mount('recent', {}, {
      status: status(clean),
      symbols: key === 'symbols' ? symbols(null, { state: 'error' }) : symbols(),
      days: key === 'days' ? daysRead(null, { state: 'error' }) : daysRead(),
    });
    const board = chip('상태판');
    expect(board).toHaveTextContent('알 수 없음');
    expect(board).toHaveTextContent(`${label} 확인 불가`);
    expect(board).not.toHaveTextContent('이상 없음');
    expect(board.querySelector('span')?.className).toContain('amber');
  });

  it.each([
    ['종목 기록', 'symbols'],
    ['거래 일지', 'days'],
  ] as const)('keeps a pending %s read neutral on the first load', (label, key) => {
    const clean = statusDocument();
    clean.checks = 0;
    clean.issues = [];
    mount('recent', {}, {
      status: status(clean),
      symbols: key === 'symbols' ? symbols(null, { state: 'loading' }) : symbols(),
      days: key === 'days' ? daysRead(null, { state: 'loading' }) : daysRead(),
    });
    const board = chip('상태판');
    expect(board).toHaveTextContent('불러오는 중');
    expect(board).toHaveTextContent(`${label} 불러오는 중`);
    expect(board).not.toHaveTextContent('이상 없음');
    expect(board.querySelector('span')?.className).toContain('slate');
    expect(board.querySelector('span')?.className).not.toContain('amber');
    expect(strip().querySelector('[class*="amber"]')).toBeNull();
  });

  it('keeps a failed board refresh amber while the journal is still loading', () => {
    const clean = statusDocument();
    clean.checks = 0;
    clean.issues = [];
    mount('recent', {}, {
      status: status(clean, { state: 'error' }),
      days: daysRead(null, { state: 'loading' }),
    });
    const board = chip('상태판');
    expect(board).toHaveTextContent('조회 연결 오류');
    expect(board.querySelector('span')?.className).toContain('amber');
    expect(board.querySelector('span')?.className).not.toContain('slate');
  });

  it('keeps 이상 없음 outside the export window, where nothing should rewrite it', () => {
    vi.setSystemTime(new Date('2026-11-25T11:00:00Z')); // 20:00 KST
    const clean = statusDocument();
    clean.checks = 0;
    clean.issues = [];
    mount('recent', {}, {
      status: {
        state: 'ready',
        document: clean,
        response: { available: true, reason: null, age_seconds: 18000, document: clean },
        authError: false,
      },
    });
    expect(chip('상태판')).toHaveTextContent('이상 없음');
  });

  it('keeps «확인» neutral', () => {
    // Every ordinary session records a check-level line; amber every day is
    // amber nobody reads.
    mount();
    expect(chip('상태판').querySelector('span')?.className).toContain('slate');
  });

  it('raises «막힘» to amber, with the warning icon', () => {
    const blocked = statusDocument();
    blocked.blocked = 1;
    blocked.issues = [{ level: '막힘', where: 'stock-r1-20261125', text: '세션이 멈췄습니다' }];
    mount('recent', {}, { status: status(blocked) });
    expect(chip('상태판').querySelector('span')?.className).toContain('amber');
  });

  it('shows the clean-day streak against its target, with its meaning', () => {
    mount();
    const streak = chip('깨끗한 날 · long');
    expect(streak).toHaveTextContent('5/5일 달성');
    expect(within(streak).getByText(/깨끗한 날/)).toHaveAttribute(
      'title',
      expect.stringContaining('막힘 없이 끝난 거래일'),
    );
  });

  it('says a streak that could not be counted is unknown, never zero', () => {
    const broken = statusDocument();
    broken.clean_streak = [{ label: 'long', days: null, target_days: 5, error: '달력을 읽지 못했다' }];
    mount('recent', {}, { status: status(broken) });
    expect(chip('깨끗한 날 · long')).toHaveTextContent('알 수 없음');
    expect(chip('깨끗한 날 · long')).toHaveTextContent('달력을 읽지 못했다');
  });

  it('does not read a board that skipped the liveness check as «상주 아님»', () => {
    // `live_check: false` means /proc was never read — on any past date. Both
    // flags are then false and say nothing.
    mount();
    expect(chip('paper 셀')).toHaveTextContent('상주 확인 안 함');
    expect(chip('paper 셀')).not.toHaveTextContent('상주 아님');
  });

  it('says 상주 중 when the board actually checked and both were up', () => {
    const live = statusDocument();
    live.paper = { ...live.paper, live_check: true, runtime_alive: true, driver_alive: true };
    mount('recent', {}, { status: status(live) });
    expect(chip('paper 셀')).toHaveTextContent('상주 중');
  });

  it('raises a latched halt above a merely stale read', () => {
    mount('recent', { driver: { wired: true, halt_latched: true, halt_reason: 'DRIVER_FAULT' } });
    expect(within(strip()).getByText('실행 중단 · DRIVER_FAULT')).toBeInTheDocument();
  });

  it('counts the tenant sessions from the board, which covers all five trees', () => {
    mount();
    expect(chip('tenant 2개')).toHaveTextContent('종료 2');
    expect(chip('tenant 2개').querySelector('span')?.className).toContain('emerald');
  });

  it('does not draw a tenant that never booted as 이상 없음', () => {
    // An absence is not a clean run: the board lists the tenant and it has no
    // session at all.
    const idle = statusDocument();
    idle.tenants = idle.tenants!.map((tenant) => ({ ...tenant, status: null }));
    mount('recent', {}, { status: status(idle) });
    expect(chip('tenant 2개')).toHaveTextContent('시작 안 함 2');
    expect(chip('tenant 2개').querySelector('span')?.className).toContain('amber');
  });

  it('drops P1’s day-wide gate count, which the board now answers for', () => {
    // It read in the hundreds on every ordinary day — every tenant records
    // STAGE_DENIED on exits it has no position to close — so it cost the first
    // screen a chip row to say nothing an operator could act on. The counts
    // stay where they have context: ③ per bar, ⑤ per stretch, ④ per tenant.
    mount();
    expect(within(strip()).queryByText('게이트가 막은 판단')).not.toBeInTheDocument();
  });

  it('warns about the symbols document’s day only when it is not today’s', () => {
    const old = symbolsDocument();
    old.date = '2026-11-18';
    mount('recent', {}, { symbols: symbols(old) });
    expect(chip('종목 기록 기준일')).toHaveTextContent('2026-11-18 · 오늘 아님');
  });

  it.each([
    ['failed', 'amber'],
    ['successful', 'slate'],
  ] as const)('sets the mixed-board tone with a %s journal read', (outcome, tone) => {
    const clean = statusDocument();
    clean.checks = 0;
    clean.issues = [];
    mount('recent', {}, {
      status: status(clean),
      days:
        outcome === 'failed'
          ? daysRead(null, { state: 'error' })
          : daysRead(daysDocument({ window: { from: '2026-11-17', to: '2026-11-24' } })),
      sessionDay: outcome === 'failed' ? '2026-11-24' : TODAY,
    });
    expect(chip('상태판').querySelector('span')?.className).toContain(tone);
  });

  it('names which document is about which day when they do not share one', () => {
    // The board counted nothing, so the chip would otherwise read «이상 없음»
    // while the journal below it describes a day that ended four days ago.
    const clean = statusDocument();
    clean.checks = 0;
    clean.issues = [];
    mount('recent', {}, {
      status: status(clean),
      days: daysRead(daysDocument({ window: { from: '2026-11-17', to: '2026-11-24' } })),
    });
    expect(chip('상태판')).toHaveTextContent('문서 기준일 다름');
    expect(chip('상태판')).toHaveTextContent(`상태판 ${TODAY}`);
    expect(chip('상태판')).toHaveTextContent('거래 일지 2026-11-24');
    expect(chip('상태판')).not.toHaveTextContent('이상 없음');
  });

  // The gate asks for the day fact itself, not only for the refusal to call a
  // mixed set «정상». A board that counted something is the ORDINARY case on a
  // trading day, so if the fact rode on `clear` alone it would be absent
  // exactly when the operator is already reading the strip.
  it.each([
    ['확인', (document: TosStatusDocument) => document],
    [
      '막힘',
      (document: TosStatusDocument) => {
        document.blocked = 1;
        document.issues = [{ level: '막힘', where: 'stock-r1-20261125', text: '세션이 멈췄습니다' }];
        return document;
      },
    ],
  ])('still names the documents’ days when the board itself reports «%s»', (_level, shape) => {
    mount('recent', {}, {
      status: status(shape(statusDocument())),
      days: daysRead(daysDocument({ window: { from: '2026-11-17', to: '2026-11-24' } })),
    });
    expect(chip('상태판')).toHaveTextContent(`상태판 ${TODAY}`);
    expect(chip('상태판')).toHaveTextContent('거래 일지 2026-11-24');
  });

  it('keeps the board’s own verdict word when the days disagree', () => {
    // The day fact is added BESIDE the verdict, never in place of it: «막힘»
    // must not read as a milder thing because the journal is a day behind.
    const blocked = statusDocument();
    blocked.blocked = 1;
    blocked.issues = [{ level: '막힘', where: 'stock-r1-20261125', text: '세션이 멈췄습니다' }];
    mount('recent', {}, {
      status: status(blocked),
      days: daysRead(daysDocument({ window: { from: '2026-11-17', to: '2026-11-24' } })),
    });
    expect(chip('상태판')).toHaveTextContent('막힘 1');
    expect(chip('상태판')).not.toHaveTextContent('문서 기준일 다름');
  });

  it('keeps the strip short on a normal day by dropping that chip', () => {
    const today = symbolsDocument();
    today.date = '2026-11-25';
    mount('recent', {}, { symbols: symbols(today) });
    expect(within(strip()).queryByText('종목 기록 기준일')).not.toBeInTheDocument();
  });

  it('lists the issues under one disclosure, blocks first', () => {
    const mixed = statusDocument();
    mixed.blocked = 1;
    mixed.issues = [
      { level: '확인', where: 'long-20261125', text: '확인할 것이 있다' },
      { level: '막힘', where: 'stock-r1-20261125', text: '세션이 멈췄습니다' },
    ];
    mount('recent', {}, { status: status(mixed) });
    const details = within(strip()).getByText(/이슈 2건/).closest('details') as HTMLDetailsElement;
    expect(details.open).toBe(false);
    const items = within(details).getAllByRole('listitem');
    expect(items[0]).toHaveTextContent('세션이 멈췄습니다');
    expect(items[1]).toHaveTextContent('확인할 것이 있다');
  });

  it('groups one kind of issue into one row, naming the tenants', () => {
    // Eleven CLI rows, five of them the same fact about five tenants, is why
    // the list was unreadable.
    const many = statusDocument();
    many.checks = 3;
    many.issues = [
      { level: '확인', where: 'long-20261125', text: 'MARKETFEED_PASS_OVERRUN 1행 — 최악 pass 1232ms > 창 500ms (seq 77038)' },
      { level: '확인', where: 'short-20261125', text: 'MARKETFEED_PASS_OVERRUN 2행 — 최악 pass 765ms > 창 500ms (seq 77292)' },
      { level: '확인', where: 'stock-r1-20261125', text: 'APPROVAL_STANDING_NOT_COVERED 1행 (open_over_outstanding_reservation 1)' },
    ];
    mount('recent', {}, { status: status(many) });
    const details = within(strip()).getByText(/이슈 3건/).closest('details') as HTMLDetailsElement;
    const rows = within(details).getAllByRole('listitem');
    // Two kinds, each with its own verbatim lines underneath.
    expect(rows.filter((row) => row.className.includes('min-w-0'))).toHaveLength(2);
    expect(details).toHaveTextContent('2건 · long-20261125, short-20261125');
    expect(details).toHaveTextContent('런타임은 이 행으로 아무 것도 결정하지 않습니다');
    expect(details).toHaveTextContent('반복되면 확인');
    // The routine standing row says so, and the exporter's line survives.
    expect(details).toHaveTextContent('조치 불필요');
    expect(details).toHaveTextContent('APPROVAL_STANDING_NOT_COVERED 1행 (open_over_outstanding_reservation 1)');
  });

  it('keeps an unknown code’s own line as the headline', () => {
    const odd = statusDocument();
    odd.issues = [{ level: '확인', where: 'long-20261125', text: 'SOME_FUTURE_CODE 2행 — 무슨 일인가' }];
    odd.checks = 1;
    mount('recent', {}, { status: status(odd) });
    const details = within(strip()).getByText(/이슈 1건/).closest('details') as HTMLDetailsElement;
    expect(details).toHaveTextContent('SOME_FUTURE_CODE 2행 — 무슨 일인가');
    expect(details).not.toHaveTextContent('조치 불필요');
  });

  it('says when the reader had to mask part of a sentence', () => {
    mount('recent', {}, { status: status(statusDocument(), { response: { available: true, reason: null, age_seconds: 1, redacted: true, document: statusDocument() } }) });
    expect(within(strip()).getByText(/경로·계좌로 보이는 값이 가려진/)).toBeInTheDocument();
  });

  it('names the kind of absence when the board itself is missing', () => {
    mount('recent', {}, { status: status(null) });
    expect(chip('상태판')).toHaveTextContent('아직 상태판이 없습니다');
    expect(within(strip()).queryByText(/이슈 /)).not.toBeInTheDocument();
  });

  it('states that it only repeats what the host judged', () => {
    mount();
    expect(within(strip()).getByText(/주문을 내리거나 멈출 수 있는 화면이 아닙니다/))
      .toBeInTheDocument();
  });
});
