import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import TenantCards from './TenantCards';
import type { SessionsRead, SymbolsRead } from './queries';
import { tosBarsApi, type TosBarsDocument, type TosSessionEntry } from '@/lib/dashboard/tosBars';
import { tosStatusApi, type TosStatusTenant } from '@/lib/dashboard/tosStatus';
import type { TosSymbolsDocument } from '@/lib/dashboard/tosSymbols';
import {
  futuresBarsDocument,
  HELD_POSITION,
  positionStockBarsDocument,
  quietBar,
  quietThenTradeDocument,
  stockBarsDocument,
  symbolsDocument,
} from '@/test/tosBarsFixture';

vi.mock('@/lib/dashboard/tosBars', async () => {
  const actual = await vi.importActual<typeof import('@/lib/dashboard/tosBars')>(
    '@/lib/dashboard/tosBars',
  );
  return { ...actual, tosBarsApi: { getBars: vi.fn(), listSessions: vi.fn() } };
});

function entry(overrides: Partial<TosSessionEntry> & { session: string }): TosSessionEntry {
  return {
    date: '2026-11-25',
    kind: 'other',
    direction: null,
    instrument: null,
    run: null,
    age_seconds: 600,
    ...overrides,
  };
}

function sessions(overrides: Partial<SessionsRead> = {}): SessionsRead {
  return {
    response: undefined,
    sessions: [
      entry({ session: 'long-20261125', kind: 'futures', direction: 'LONG' }),
      entry({ session: 'stock-r1-20261125', kind: 'stock', run: 1 }),
      // An older day, which must NOT get a card.
      entry({ session: 'stock-r1-20261110', date: '2026-11-10', kind: 'stock', run: 1 }),
    ],
    truncated: false,
    failed: false,
    ...overrides,
  };
}

function symbols(document: TosSymbolsDocument | null = symbolsDocument()): SymbolsRead {
  return {
    state: document ? 'ready' : 'missing',
    document,
    response: { available: true, reason: null, age_seconds: 30, document },
    authError: false,
    dataUpdatedAt: Date.now(),
  };
}

let client: QueryClient;

function mount(
  overrides: Partial<SessionsRead> = {},
  symbolsRead: SymbolsRead = symbols(),
  selected = 'long-20261125',
) {
  const onSelect = vi.fn();
  client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } });
  render(
    <QueryClientProvider client={client}>
      <TenantCards
        sessions={sessions(overrides)}
        symbols={symbolsRead}
        selected={selected}
        onSelect={onSelect}
      />
    </QueryClientProvider>,
  );
  return onSelect;
}

/** The card whose text names `label`. */
function card(label: string): HTMLElement {
  return screen.getByText(label).closest('li') as HTMLElement;
}

function statusBoard(tenants: TosStatusTenant[], date = '2026-11-25') {
  vi.spyOn(tosStatusApi, 'getStatus').mockResolvedValue({
    available: true, age_seconds: 10, reason: null, document: { schema_version: 1, date, tenants },
  });
}

beforeEach(() => {
  statusBoard([]);
  vi.mocked(tosBarsApi.getBars).mockImplementation(async (session: string) => {
    const document = session.startsWith('long') ? futuresBarsDocument() : stockBarsDocument();
    return { available: true, reason: null, age_seconds: 10, session, document };
  });
});

afterEach(() => client?.clear());

describe('tenant 카드', () => {
  it('shows one card per session of the NEWEST exported day, and no older one', async () => {
    mount();
    await screen.findByText('선물 LONG');
    expect(screen.getByText('주식 005930')).toBeInTheDocument();
    expect(screen.getAllByRole('radio')).toHaveLength(2);
  });

  it('answers «얼마나 가까웠나» with the best in-window bar, not the EOD one', async () => {
    mount();
    await screen.findByText('선물 LONG');
    const futures = within(card('선물 LONG'));
    // 09:14 met everything; 15:45 is an EOD bar whose window is shut. Reading
    // the last bar would make every card say 1/5 every evening.
    expect(await futures.findByText('가장 근접')).toBeInTheDocument();
    expect(futures.getByText('5/5 충족')).toBeInTheDocument();
    expect(futures.getByText('09:14 봉')).toBeInTheDocument();
    expect(futures.queryByText(/15:45/)).not.toBeInTheDocument();
  });

  it('names the conditions missing at the closest bar', async () => {
    // A day whose window opened but whose other four conditions never stood.
    const quiet = futuresBarsDocument();
    quiet.bars = [quietBar('09:30', { entry_window: true }), quietBar('10:00', { entry_window: true })];
    vi.mocked(tosBarsApi.getBars).mockImplementation(async (session: string) => ({
      available: true,
      reason: null,
      age_seconds: 10,
      session,
      document: quiet,
    }));
    mount();
    await screen.findByText('선물 LONG');
    expect(
      await within(card('선물 LONG')).findByText(/가장 근접했을 때 못 채운 조건: 변동성 충분/),
    ).toBeInTheDocument();
  });

  it('marks a futures tenant as decision-only and shows it no fills at all', async () => {
    mount();
    await screen.findByText('선물 LONG');
    const futures = within(card('선물 LONG'));
    expect(futures.getByText('판단 전용')).toBeInTheDocument();
    expect(futures.getByText(/주문을 내지 않는 tenant/)).toBeInTheDocument();
    expect(futures.queryByText('매수')).not.toBeInTheDocument();
  });

  it('shows a stock tenant its fills and the holding TOS still has open', async () => {
    mount();
    const stock = within(card('주식 005930'));
    expect(await stock.findByText('모의 계좌')).toBeInTheDocument();
    expect(stock.getByText('매수').closest('div')).toHaveTextContent('1건');
    expect(stock.getByText('보유').closest('div')).toHaveTextContent('0주');
  });

  it('keeps card metrics within a 360px container', async () => {
    mount();
    const stock = within(card('주식 005930'));
    await stock.findByText('모의 계좌');
    expect(stock.getByText('매수').closest('dl')).toHaveClass(
      'grid-cols-2',
      'sm:grid-cols-4',
    );
    expect(screen.getByRole('radiogroup')).toHaveClass('grid', 'min-w-0');
  });

  it('badges the probe as a probe, with how often it fired', async () => {
    mount();
    // The strategy YAML says R4 is NOT a Setup D signal; a card that showed it
    // as an entry would overstate what the day's strategy did.
    await screen.findByText('주식 005930');
    const badge = await within(card('주식 005930')).findByTitle('R4-M2-PROBE-ENTRY-LONG');
    // Firings and orders are different numbers and both are shown: the stock
    // fixture fires twice and exactly one gets past the gates.
    expect(badge).toHaveTextContent('시험 진입(프로브) 발화 2봉 · 게이트 통과 1');
    expect(within(card('선물 LONG')).queryByTitle('R4-M2-PROBE-ENTRY-LONG')).not.toBeInTheDocument();
  });

  /** The document's row for one tenant, by the session the card names. */
  function rowFor(document: TosSymbolsDocument, session: string) {
    return document.symbols!.find((row) => row.session?.name === session)!;
  }

  it('separates 진행 중 from 대기·차단 and from 종료·시작 안 함', async () => {
    const running = symbolsDocument();
    rowFor(running, 'stock-r1-20261125').session!.status = 'RUNNING';
    mount({}, symbols(running));
    expect(await within(card('주식 005930')).findByText('진행 중 · RUNNING')).toBeInTheDocument();

    const failed = symbolsDocument();
    rowFor(failed, 'stock-r1-20261125').session!.status = 'FAILED';
    client.clear();
    mount({}, symbols(failed));
    expect(screen.getAllByText('대기 · 차단 · FAILED').length).toBeGreaterThan(0);
  });

  it('gives a futures tenant its real session status, now that the document has one', async () => {
    // Until P2 the per-symbol export carried the stock tenants only and every
    // futures card read 「상태 기록 없음」. It now carries the futures rows, so
    // the card states what actually happened — and its boot and end times.
    mount();
    await screen.findByText('선물 LONG');
    expect(within(card('선물 LONG')).getByText('종료')).toBeInTheDocument();
    expect(within(card('선물 LONG')).getByText(/부팅 08:46 · 종료 15:50/)).toBeInTheDocument();
  });

  it('says 상태 기록 없음 for a tenant this document does not cover', async () => {
    // A session the export has no row for at all. 「종료」 would be a claim
    // about a session the page cannot see.
    const partial = symbolsDocument();
    partial.symbols = partial.symbols!.filter((row) => row.session?.name !== 'long-20261125');
    mount({}, symbols(partial));
    await screen.findByText('선물 LONG');
    expect(within(card('선물 LONG')).getByText('상태 기록 없음')).toBeInTheDocument();
  });

  it('shows a stock tenant today’s realized PnL and the running total', async () => {
    mount();
    const stock = within(card('주식 005930'));
    expect(await stock.findByText('-4,050원')).toBeInTheDocument();
    // The hue is never alone: the sign is printed and the word follows.
    expect(stock.getAllByText('손실').length).toBeGreaterThan(0);
    expect(stock.getByText('-3,150원')).toBeInTheDocument();
    // The counts sit beside a tooltip term, so the words are split across
    // elements — assert on the card's text rather than on one node.
    expect(card('주식 005930')).toHaveTextContent('왕복 4회 · 승 2');
  });

  it('badges the orders the PnL could not account for', async () => {
    mount();
    await screen.findByText('주식 005930');
    expect(card('주식 005930')).toHaveTextContent('미해결 주문 1건');
  });

  it('says 손익 기록 없음 rather than 0원 when the row carries no PnL', async () => {
    const blank = symbolsDocument();
    rowFor(blank, 'stock-r1-20261125').pnl = null;
    mount({}, symbols(blank));
    await screen.findByText('주식 005930');
    expect(within(card('주식 005930')).getByText(/기록 없음/)).toBeInTheDocument();
    expect(within(card('주식 005930')).queryByText('0원')).not.toBeInTheDocument();
  });

  it('shows a futures tenant its hypothetical figure, labelled and outlined', async () => {
    mount();
    await screen.findByText('선물 LONG');
    const futures = within(card('선물 LONG'));
    expect(await futures.findByText(/가상 손익\(체결 가정\)/)).toBeInTheDocument();
    expect(futures.getByText('+2.94 pt')).toBeInTheDocument();
    expect(futures.getByText('+147,000원')).toBeInTheDocument();
    expect(futures.getByText(/가상 손익은 실현 손익과\s*합산하지 않습니다/)).toBeInTheDocument();
  });

  /** Serve one bars document for every session in this test. */
  function serveBars(mutate: (document: TosBarsDocument) => void) {
    vi.mocked(tosBarsApi.getBars).mockImplementation(async (session: string) => {
      const document = futuresBarsDocument();
      mutate(document);
      return { available: true, reason: null, age_seconds: 1, session, document };
    });
  }

  it('says 진입 없음 — never 0원 — when nothing was decided at all', async () => {
    serveBars((document) => {
      document.hypothetical_pnl = {
        ...document.hypothetical_pnl,
        trades: [],
        totals: { trades: 0, wins: 0, points: null, hypothetical_pnl_krw: null, forced_closes: 0 },
        skipped_decisions: [],
        unpriced_decisions: [],
      };
    });
    mount();
    await screen.findByText('선물 LONG');
    const futures = within(card('선물 LONG'));
    expect(await futures.findByText('진입 없음')).toBeInTheDocument();
    expect(futures.queryByText('0원')).not.toBeInTheDocument();
  });

  it('does not call a session with excluded decisions «진입 없음»', async () => {
    // It DID decide; the decisions were left out of the total. Saying it
    // decided nothing hides exactly what the operator came to see.
    serveBars((document) => {
      document.hypothetical_pnl = {
        ...document.hypothetical_pnl,
        trades: [],
        totals: { trades: 0, wins: 0, points: null, hypothetical_pnl_krw: null, forced_closes: 0 },
      };
    });
    mount();
    await screen.findByText('선물 LONG');
    const futures = within(card('선물 LONG'));
    expect(await futures.findByText('셀 수 있는 거래 없음 (뺀 판단 1건)')).toBeInTheDocument();
    expect(futures.queryByText('진입 없음')).not.toBeInTheDocument();
  });

  it('shows why the figure is missing rather than an empty card', async () => {
    serveBars((document) => {
      document.hypothetical_pnl = null;
      document.hypothetical_pnl_error = 'contract multiplier unknown for A05612';
    });
    mount();
    await screen.findByText('선물 LONG');
    const futures = within(card('선물 LONG'));
    expect(await futures.findByText(/계산하지 못함/)).toBeInTheDocument();
    expect(futures.getByText('contract multiplier unknown for A05612')).toBeInTheDocument();
  });

  it('reads «판단 전용» off the row’s own flag, not off the session name', async () => {
    // The shared predicate ④ uses. A stock-named session the exporter marks
    // decision-only must lose its fill cells here too.
    const flagged = symbolsDocument();
    const stockRow = flagged.symbols!.find((row) => row.session?.name === 'stock-r1-20261125')!;
    stockRow.decision_only = true;
    mount({}, symbols(flagged));
    await screen.findByText('주식 005930');
    expect(within(card('주식 005930')).queryByText('매수')).not.toBeInTheDocument();
  });

  it('reports the selection without acting on anything', async () => {
    const onSelect = mount();
    await screen.findByText('주식 005930');
    const radios = screen.getAllByRole('radio');
    await userEvent.click(radios[1]);
    expect(onSelect).toHaveBeenCalledWith('stock-r1-20261125');
    // Radios, not buttons: picking a tenant changes what is shown and nothing else.
    expect(screen.queryAllByRole('button')).toEqual([]);
  });

  it('carries an as-of line on every card', async () => {
    mount();
    await screen.findByText('선물 LONG');
    expect(within(card('선물 LONG')).getByText(/2026-11-25 · 10분 전 내보냄/)).toBeInTheDocument();
  });

  it('says so when the listing could not be had, instead of an empty grid', () => {
    mount({ sessions: [], failed: true });
    expect(screen.getByText(/세션 목록을 가져오지 못했습니다/)).toBeInTheDocument();
  });

  it('answers «오늘 왜 거래가 없었나» on a card whose day had no entry', async () => {
    // The default mock serves the stock fixture (conditions never stood) and
    // the futures fixture (conditions held once, then a gate stopped it).
    mount();
    await screen.findByText('선물 LONG');
    await waitFor(() =>
      expect(card('주식 005930')).toHaveTextContent(
        '오늘 진입 0 — 진입 조건 5개 중 극단 이탈 뒤 멈춤이 3봉 중 0봉만 참이었습니다(가장 좁은 조건)',
      ),
    );
    await waitFor(() =>
      expect(card('선물 LONG')).toHaveTextContent(
        '조건은 1봉에서 맞았으나 주문 단계에서 막혔습니다 — 사건 기록을 보세요',
      ),
    );
  });

  it('says 지금까지 on a card whose session is still running', async () => {
    const running = symbolsDocument();
    rowFor(running, 'stock-r1-20261125').session!.status = 'RUNNING';
    mount({}, symbols(running));
    await screen.findByText('주식 005930');
    await waitFor(() => expect(card('주식 005930')).toHaveTextContent('오늘 지금까지 진입 0 —'));
    // The ended futures card states the day without it.
    await waitFor(() => expect(card('선물 LONG')).toHaveTextContent('오늘 진입 0 —'));
    expect(card('선물 LONG')).not.toHaveTextContent('지금까지');
  });

  it('carries no such sentence on a day that entered', async () => {
    vi.mocked(tosBarsApi.getBars).mockImplementation(async (session: string) => ({
      available: true,
      reason: null,
      age_seconds: 10,
      session,
      document: quietThenTradeDocument(),
    }));
    mount();
    await screen.findByText('선물 LONG');
    expect(screen.queryByText(/오늘 진입 0/)).not.toBeInTheDocument();
  });

  it('distinguishes «nothing exported yet» from «listing failed»', () => {
    mount({ sessions: [], failed: false });
    expect(screen.getByText('내보낸 세션이 아직 없습니다.')).toBeInTheDocument();
  });
});


describe('지금 포지션', () => {
  /** Serve the position-feature document for the stock session, with mutations. */
  function servePositionDocument(mutate?: (document: TosBarsDocument) => void) {
    vi.mocked(tosBarsApi.getBars).mockImplementation(async (session: string) => {
      const document = session.startsWith('long')
        ? futuresBarsDocument()
        : positionStockBarsDocument();
      if (!session.startsWith('long') && mutate) mutate(document);
      return { available: true, reason: null, age_seconds: 10, session, document };
    });
  }

  it('shows the held position: quantity, entry price with its basis, bp, bars held', async () => {
    servePositionDocument();
    mount();
    const stock = within(card('주식 005930'));
    const section = (await stock.findByText('지금 포지션')).closest('div') as HTMLElement;
    expect(section).toHaveTextContent('LONG 1주');
    expect(section).toHaveTextContent('진입 100,000원 (주문가 기준)');
    expect(section).toHaveTextContent('지금 -42bp');
    expect(section).toHaveTextContent('7봉째');
    expect(section).toHaveTextContent('09:38 봉 기준');
    expect(section).not.toHaveTextContent('포지션 값이 없습니다');
  });

  it('marks an older held value with its bar time and the count of later valueless bars', async () => {
    servePositionDocument((document) => {
      document.bars = [
        {
          ...document.bars![2],
          time_kst: '10:00',
          position: { ...HELD_POSITION, unrealized_bp: 35 },
        },
        { ...document.bars![2], time_kst: '10:01' },
        { ...document.bars![2], time_kst: '15:30' },
      ];
      delete document.bars[1].position;
      delete document.bars[2].position;
    });
    mount();
    const stock = within(card('주식 005930'));
    const section = (await stock.findByText('지금 포지션')).closest('div') as HTMLElement;
    expect(section).toHaveTextContent('10:00 봉 기준');
    expect(section).toHaveTextContent('+35bp');
    const warning = within(section).getByText('이후 2봉은 포지션 값이 없습니다');
    expect(warning).toHaveClass('text-amber-700');
  });

  it('calls a single journal-unjoined tail bar «결합 전», not a warning', async () => {
    // The intraday export writes the newest bar with `journal_unjoined` while
    // the journal and the evidence are read a moment apart, and such a bar
    // carries no position key. The amber «이후 1봉은 포지션 값이 없습니다» was
    // true of that document and still read to an operator as something to act
    // on — it disappears at the next five-minute export (#1232).
    servePositionDocument((document) => {
      document.bars = [
        { ...document.bars![2], time_kst: '10:00' },
        { ...document.bars![2], time_kst: '10:01', evaluation: 'journal_unjoined' },
      ];
      delete document.bars[1].position;
    });
    mount();
    const stock = within(card('주식 005930'));
    const section = (await stock.findByText('지금 포지션')).closest('div') as HTMLElement;
    expect(section).toHaveTextContent('10:00 봉 기준');
    const note = within(section).getByText('마지막 봉은 아직 기록 결합 전');
    expect(note).not.toHaveClass('text-amber-700');
    expect(section).not.toHaveTextContent('포지션 값이 없습니다');
  });

  it('keeps the warning when an unjoined tail bar is not the only one missing a value', async () => {
    // Two valueless bars is a gap, whatever the last one's evaluation says.
    servePositionDocument((document) => {
      document.bars = [
        { ...document.bars![2], time_kst: '10:00' },
        { ...document.bars![2], time_kst: '10:01' },
        { ...document.bars![2], time_kst: '10:02', evaluation: 'journal_unjoined' },
      ];
      delete document.bars[1].position;
      delete document.bars[2].position;
    });
    mount();
    const stock = within(card('주식 005930'));
    const section = (await stock.findByText('지금 포지션')).closest('div') as HTMLElement;
    expect(within(section).getByText('이후 2봉은 포지션 값이 없습니다')).toHaveClass('text-amber-700');
    expect(section).not.toHaveTextContent('마지막 봉은 아직 기록 결합 전');
  });

  it('keeps the warning when the single trailing bar was evaluated normally', async () => {
    servePositionDocument((document) => {
      document.bars = [
        { ...document.bars![2], time_kst: '10:00' },
        { ...document.bars![2], time_kst: '10:01', evaluation: 'engine_view' },
      ];
      delete document.bars[1].position;
    });
    mount();
    const stock = within(card('주식 005930'));
    const section = (await stock.findByText('지금 포지션')).closest('div') as HTMLElement;
    expect(within(section).getByText('이후 1봉은 포지션 값이 없습니다')).toHaveClass('text-amber-700');
  });

  it('words a bar with no time as «봉 시각 알 수 없음», not «시각 알 수 없음 봉 기준»', async () => {
    servePositionDocument((document) => {
      document.bars![2].time_kst = null;
    });
    mount();
    const stock = within(card('주식 005930'));
    const section = (await stock.findByText('지금 포지션')).closest('div') as HTMLElement;
    expect(section).toHaveTextContent('봉 시각 알 수 없음');
    expect(section).not.toHaveTextContent('시각 알 수 없음 봉 기준');
  });

  it('names the execution-price basis when the entry price is an execution', async () => {
    servePositionDocument((document) => {
      document.bars![2].position = { ...HELD_POSITION, entry_price_basis: 'EXECUTION' };
    });
    mount();
    const stock = within(card('주식 005930'));
    expect(await stock.findByText(/체결가 기준/)).toBeInTheDocument();
  });

  it('draws the stop→target bar with the marker where the position is now', async () => {
    servePositionDocument((document) => {
      // 0bp on a −100…+150 bar sits at exactly 40% — no float dust in the style.
      document.bars![2].position = { ...HELD_POSITION, unrealized_bp: 0 };
    });
    mount();
    const stock = within(card('주식 005930'));
    const bar = await stock.findByTitle('손절 -100bp ~ 목표 +150bp');
    expect(bar.querySelector('span')).toHaveStyle({ left: '40%' });
    expect(bar).toHaveTextContent('손절 -100bp');
    expect(bar).toHaveTextContent('목표 +150bp');
  });

  it('says 보유 없음 on a flat position, and draws no bar', async () => {
    servePositionDocument((document) => {
      document.bars![2].position = { state: 'flat' };
    });
    mount();
    const stock = within(card('주식 005930'));
    expect(await stock.findByText('보유 없음')).toBeInTheDocument();
    // Which bar the «보유 없음» is as of, on this state too: an operator
    // reading «보유 없음» has to know it is the 09:38 bar's word and not now's.
    expect(stock.getByText('지금 포지션').closest('div')).toHaveTextContent('09:38 봉 기준');
    expect(stock.queryByTitle(/손절 -100bp/)).not.toBeInTheDocument();
  });

  it('warns when the value is unreadable, and that stops cannot fire meanwhile', async () => {
    servePositionDocument((document) => {
      document.bars![2].position = { state: 'absent', reason: 'QUANTITY_UNSETTLED' };
    });
    mount();
    const stock = within(card('주식 005930'));
    expect(await stock.findByText('포지션 값을 읽지 못함')).toBeInTheDocument();
    expect(
      stock.getByText(/결과가 확정되지 않은 주문이 있어 보유 수량을 확정하지 못했습니다/),
    ).toBeInTheDocument();
    expect(stock.getByText(/이 동안 손절 · 목표 규칙은 발화하지 않습니다/)).toBeInTheDocument();
    expect(stock.getByText(/09:38 봉 기준/)).toBeInTheDocument();
  });

  it('shows a reason code it has never seen as itself, not as «알 수 없음»', async () => {
    servePositionDocument((document) => {
      document.bars![2].position = { state: 'absent', reason: 'SOME_FUTURE_REASON' };
    });
    mount();
    const stock = within(card('주식 005930'));
    expect(await stock.findByText(/SOME_FUTURE_REASON/)).toBeInTheDocument();
  });

  it('renders no position section at all when no bar carries one', async () => {
    // The default mock serves documents with no position key anywhere — a
    // tenant with the feature off, or an export that predates it. «보유 없음»
    // would be a fact those documents do not state.
    mount();
    const stock = within(card('주식 005930'));
    await stock.findByText('모의 계좌');
    expect(stock.queryByText('지금 포지션')).not.toBeInTheDocument();
    expect(within(card('선물 LONG')).queryByText('지금 포지션')).not.toBeInTheDocument();
  });

  it('does not call a missing current value a reversed stop/target range', async () => {
    servePositionDocument((document) => {
      document.bars![2].position = { ...HELD_POSITION, unrealized_bp: null };
    });
    mount();
    const stock = within(card('주식 005930'));
    expect(await stock.findByText(/지금 값이 없어 손절 · 목표 사이 위치를/)).toBeInTheDocument();
    expect(stock.queryByText(/범위가 뒤집혀/)).not.toBeInTheDocument();
  });

  it('says the strategy declared no stop instead of drawing the bar', async () => {
    servePositionDocument((document) => {
      document.bindings = { values: {} };
    });
    mount();
    const stock = within(card('주식 005930'));
    expect(await stock.findByText('이 전략은 손절을 선언하지 않았습니다')).toBeInTheDocument();
    expect(stock.queryByTitle(/손절 -100bp/)).not.toBeInTheDocument();
    // The held line itself still shows.
    expect(stock.getByText(/7봉째/)).toBeInTheDocument();
  });

  it('reads the stop/target out of bindings.values when the head keys are absent', async () => {
    // The declaring tenant binds them like any other value, so a document from
    // an exporter that predates the head keys still draws the bar.
    servePositionDocument((document) => {
      const values = document.bindings?.values ?? {};
      document.bindings = { values };
    });
    mount();
    const stock = within(card('주식 005930'));
    expect(await stock.findByTitle('손절 -100bp ~ 목표 +150bp')).toBeInTheDocument();
  });
});

describe('청산 평가와 보유 증명', () => {
  it('matches the session and reports cumulative barred counts and proof codes', async () => {
    statusBoard([
      { name: 'long-20261125', exit_evaluability: { possible: 10, impossible: 0 } },
      {
        name: 'stock-r1-20261125',
        exit_evaluability: { possible: 10, impossible: 2, impossible_by_reason: { QUANTITY_UNSETTLED: 2 } },
        risk_stage_proof: {
          bars: 2, by_proof_status: { PROOF_UNAVAILABLE: 1, NEW_PROOF_REASON: 1 }, without_close_effect: 0,
        },
      },
    ]);
    mount();
    const stock = card('주식 005930');
    await within(stock).findByText(/손절 · 목표 규칙 평가 불가/);
    expect(stock).toHaveTextContent('이 세션에서 2봉 · 수량 미확정 2봉');
    expect(stock).toHaveTextContent('PROOF_UNAVAILABLE (보유 증명을 받지 못함) 1봉');
    expect(stock).toHaveTextContent('NEW_PROOF_REASON 1봉');
    expect(stock).toHaveTextContent('청산 이외의 정지 0봉');
    expect(card('선물 LONG')).not.toHaveTextContent('규칙 평가 불가');
  });

  it.each([{}, { exit_evaluability: null, risk_stage_proof: null }])(
    'leaves the card without a verdict for an older or null board row',
    async (row) => {
      statusBoard([{ name: 'stock-r1-20261125', ...row }]);
      mount();
      await waitFor(() => expect(client.isFetching()).toBe(0));
      expect(card('주식 005930')).not.toHaveTextContent(/규칙 평가 불가|보유 증명/);
    },
  );

  it('carries nothing from a board that describes a different day', async () => {
    // The board is one day's cumulative counts. Dated 11-24 against an 11-25
    // session, its numbers would describe a day the card is not showing.
    statusBoard(
      [
        {
          name: 'stock-r1-20261125',
          exit_evaluability: { possible: 10, impossible: 2, impossible_by_reason: { QUANTITY_UNSETTLED: 2 } },
          risk_stage_proof: {
            bars: 2, by_proof_status: { PROOF_UNAVAILABLE: 1 }, without_close_effect: 0,
          },
        },
      ],
      '2026-11-24',
    );
    mount();
    await waitFor(() => expect(client.isFetching()).toBe(0));
    const stock = card('주식 005930');
    expect(stock).not.toHaveTextContent(/규칙 평가 불가|보유 증명/);
    expect(stock).not.toHaveTextContent('이 세션에서 2봉');
  });
});

describe('잔고 평탄 예약 해제', () => {
  it('counts the session day so far and says it is not a fill proof', async () => {
    statusBoard([
      {
        name: 'stock-r1-20261125',
        broker_flat_release: { released: 1, refused: 0, refused_by_reason: {} },
      },
    ]);
    mount();
    const stock = card('주식 005930');
    await within(stock).findByText('잔고 평탄으로 예약 해제');
    expect(stock).toHaveTextContent('이 세션 날짜에 지금까지 1건 · 체결 증명이 아니다');
    expect(stock).not.toHaveTextContent('원장이 받지 않았다');
    expect(card('선물 LONG')).not.toHaveTextContent('잔고 평탄');
  });

  it('reports refused attempts with the ledger reason behind them', async () => {
    statusBoard([
      {
        name: 'stock-r1-20261125',
        broker_flat_release: {
          released: 0,
          refused: 2,
          refused_by_reason: { 'disk I/O error': 1, '사유 모름': 1 },
        },
      },
    ]);
    mount();
    const stock = card('주식 005930');
    await within(stock).findByText('원장이 받지 않았다');
    expect(stock).toHaveTextContent('이 세션 날짜에 지금까지 2건');
    expect(stock).toHaveTextContent('disk I/O error · 사유 모름');
  });

  it.each([{}, { broker_flat_release: null }])(
    'leaves the card silent for a day with neither a release nor a refusal',
    async (row) => {
      statusBoard([{ name: 'stock-r1-20261125', ...row }]);
      mount();
      await waitFor(() => expect(client.isFetching()).toBe(0));
      expect(card('주식 005930')).not.toHaveTextContent(/잔고 평탄/);
    },
  );
});
