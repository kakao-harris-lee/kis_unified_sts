import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import DaysJournal from './DaysJournal';
import { useDaysDocument } from './queries';
import { tosDaysApi, type TosDaysResponse } from '@/lib/dashboard/tosDays';
import {
  cleanDay,
  costAssumptions,
  daysDocument,
  notRunDay,
  oneTenantDocument,
  runningDay,
  strategyTenant,
  transportSummary,
} from '@/test/tosDaysFixture';

vi.mock('@/lib/dashboard/tosDays', async () => {
  const actual = await vi.importActual<typeof import('@/lib/dashboard/tosDays')>(
    '@/lib/dashboard/tosDays',
  );
  return { ...actual, tosDaysApi: { getDays: vi.fn() } };
});

function response(overrides: Partial<TosDaysResponse> = {}): TosDaysResponse {
  return { available: true, reason: null, age_seconds: 42, document: daysDocument(), ...overrides };
}

/**
 * The panel is presentational — the page owns the query so every section reads
 * the same document. This harness calls the real hook, so the suite still
 * exercises the acceptance and banner paths end to end.
 */
function Harness() {
  return <DaysJournal read={useDaysDocument()} />;
}

function renderPanel() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <Harness />
    </QueryClientProvider>,
  );
}

const mocked = vi.mocked(tosDaysApi.getDays);

beforeEach(() => {
  mocked.mockReset();
});

/** One tenant's day table, found by the tenant's accessible caption. */
async function tableFor(name: RegExp): Promise<HTMLElement> {
  // findBy, not getBy: the document arrives over the (mocked) query, so the
  // first look at a table must wait for the read to land.
  return screen.findByRole('table', { name });
}

/** One day row inside a tenant's table, by its MM-DD row header. */
function dayRow(table: HTMLElement, day: string): HTMLElement {
  return within(table).getByRole('rowheader', { name: day }).closest('tr') as HTMLElement;
}

/** The sentences a day unfolds, from the note row right beneath its own. */
function notesUnder(table: HTMLElement, day: string): HTMLElement {
  return dayRow(table, day).nextElementSibling as HTMLElement;
}

function costCell(row: HTMLElement, label: '수수료' | '세금' | '비용 후'): HTMLElement {
  const cell = row.querySelector(`td[data-label="${label}"]`);
  expect(cell).not.toBeNull();
  return cell as HTMLElement;
}

/**
 * The header strip — the line with the revision, the window and the count.
 *
 * Scoped, because the transport totals print the same clean-day phrase: the
 * two are the same figure for a one-transport window, and an unscoped query
 * would match both and pass for the wrong reason.
 */
async function headerStrip(): Promise<HTMLElement> {
  return (await screen.findByText('12-03 ~ 12-09')).closest('div') as HTMLElement;
}

/** A folded tenant's disclosure, found by the label in its summary. */
async function foldedBlock(name: RegExp): Promise<HTMLDetailsElement> {
  // The selector keeps the match on the summary's own label span — without it
  // every ancestor whose text contains the label would match too. findBy, not
  // getBy: the document arrives over the (mocked) query.
  return (await screen.findByText(name, { selector: 'span' })).closest(
    'details',
  ) as HTMLDetailsElement;
}

describe('DaysJournal — the K1 acceptance fixture', () => {
  beforeEach(() => {
    mocked.mockResolvedValue(response());
  });

  it('answers the header line: revision, window and clean days', async () => {
    renderPanel();
    const section = screen.getByRole('region', { name: '거래 일지' });
    expect(await within(section).findByText('고정 리비전 0123abcd')).toBeInTheDocument();
    expect(within(section).getByText('12-03 ~ 12-09')).toBeInTheDocument();
    expect(within(await headerStrip()).getByText('깨끗한 날 3 / 5')).toBeInTheDocument();
  });

  it('warns when the window was not pinned to one revision', async () => {
    mocked.mockResolvedValue(
      response({ document: daysDocument({ revision: { sha: '0123abcd4567', pinned: false } }) }),
    );
    renderPanel();
    expect(await screen.findByText(/고정 안 됨/)).toBeInTheDocument();
    expect(screen.queryByText('고정 리비전 0123abcd')).not.toBeInTheDocument();
  });

  it('says how many sessions’ revisions could not be read at all', async () => {
    // `pinned` alone would read «고정됨» while a session nobody could read
    // sits in the window (contract note ⑭).
    mocked.mockResolvedValue(
      response({
        document: daysDocument({
          revision: { sha: '0123abcd4567', pinned: false, unreadable_sessions: 2 },
        }),
      }),
    );
    renderPanel();
    expect(
      await screen.findByText(/리비전을 읽지 못한 세션 2개 — 고정 여부를 확정할 수 없습니다/),
    ).toBeInTheDocument();
  });

  it('renders the strategy tenants with their role and transport badges', async () => {
    renderPanel();
    const kis = await tableFor(/SK하이닉스/);
    const synthetic = await tableFor(/삼성전자/);
    expect(within(kis).getAllByRole('rowheader')).toHaveLength(6); // 5 days + 합계
    expect(within(synthetic).getAllByRole('rowheader')).toHaveLength(6);
    // The canary and the two signal-only tenants are folded into disclosures.
    for (const name of [/주문 경로 카나리아/, /코스피200 미니 LONG/, /코스피200 미니 SHORT/]) {
      expect((await foldedBlock(name)).open).toBe(false);
    }
  });

  it('shows one day’s boot, entries, exits, round trips, PnL, holding and unresolved', async () => {
    renderPanel();
    const row = dayRow(await tableFor(/SK하이닉스/), '12-03');
    // Cells in column order: 부팅 · 진입 · 청산 · 왕복(승) · 손익 · 보유 · 미해결.
    const cells = within(row).getAllByRole('cell');
    expect(cells[0]).toHaveTextContent('정상');
    expect(cells[1]).toHaveTextContent('1');
    expect(cells[2]).toHaveTextContent('1');
    expect(cells[2]).toHaveTextContent('목표 1');
    expect(cells[3]).toHaveTextContent('1');
    expect(cells[3]).toHaveTextContent('승 1');
    expect(cells[4]).toHaveTextContent('+1,500원');
    expect(cells[4]).toHaveTextContent('이익');
    expect(cells[5]).toHaveTextContent('0');
    expect(cells[6]).toHaveTextContent('없음');
  });

  it('keeps the stop-loss count and the take-profit count apart', async () => {
    renderPanel();
    const table = await tableFor(/SK하이닉스/);
    expect(within(dayRow(table, '12-03')).getByText('목표 1')).toBeInTheDocument();
    expect(within(dayRow(table, '12-03')).queryByText(/손절/)).not.toBeInTheDocument();
    expect(within(dayRow(table, '12-04')).getByText('손절 1')).toBeInTheDocument();
    expect(within(dayRow(table, '12-04')).getByText('-2,000원')).toBeInTheDocument();
    expect(within(dayRow(table, '12-04')).getByText('손실')).toBeInTheDocument();
  });

  it('calls an exit whose rule nobody recorded «규칙 미상», not «손절 0»', async () => {
    renderPanel();
    // 삼성전자's 12-08 closed one position on a day with no exported bars
    // document, so `exits_by_rule` is empty and the difference shows.
    const row = dayRow(await tableFor(/삼성전자/), '12-08');
    expect(within(row).getByText('규칙 미상 1')).toBeInTheDocument();
  });

  it('marks the unresolved day amber and unfolds every reason beneath it', async () => {
    renderPanel();
    const table = await tableFor(/SK하이닉스/);
    const row = dayRow(table, '12-08');
    expect(row.className).toContain('bg-amber-50');
    const cells = within(row).getAllByRole('cell');
    expect(cells[5]).toHaveTextContent('1'); // 보유
    expect(cells[6]).toHaveTextContent('1건'); // 미해결
    // The sentences ride in the row right below, so the hue carries nothing alone.
    const notes = within(notesUnder(table, '12-08'));
    expect(notes.getByText(/세션이 끝났는데 1주가 남아 있습니다/)).toBeInTheDocument();
    expect(
      notes.getByText(/미해결 주문 — 매수 1주 · 지정가 100,000원 — 접수 불명/),
    ).toBeInTheDocument();
    expect(notes.getByText(/포지션 값을 읽지 못함 — 수량 미확정 · 2봉/)).toBeInTheDocument();
    // …and the evening's broker read, which is a different source from the
    // ledger's own closing holding.
    expect(
      notes.getByText(/종료 점검 — 브로커 조회 평탄하지 않음 · 보유 1주 · 미체결 1건/),
    ).toBeInTheDocument();
  });

  it('shows both numbers when the broker read and the evidence disagree', async () => {
    // The failing input: `end_check.outcome: not_flat` with one share at the
    // broker and zero in the evidence, on a day the exporter marked dirty.
    // Dropping `end_check` rendered it as «보유 0 · 미해결 없음 · 경고색 없음».
    const split = cleanDay('2026-12-03', {
      holding_at_close: 0,
      end_check: { outcome: 'not_flat', holding_qty: 1, open_order_count: 0, reason: null },
      clean: false,
    });
    mocked.mockResolvedValue(
      response({ document: oneTenantDocument(strategyTenant({ days: [split] })) }),
    );
    renderPanel();
    const table = await tableFor(/SK하이닉스/);
    expect(dayRow(table, '12-03').className).toContain('bg-amber-50');
    expect(
      within(notesUnder(table, '12-03')).getByText(
        /증거와 브로커 조회가 어긋납니다 — 브로커 조회 평탄하지 않음 · 보유 1주 · 미체결 0건 · 증거의 마감 보유 0주/,
      ),
    ).toBeInTheDocument();
  });

  it('draws nothing at all for the end check on a quiet, flat evening', async () => {
    renderPanel();
    const table = await tableFor(/SK하이닉스/);
    // 12-07 ran, closed flat and the broker agreed — no line, because a line
    // on every ordinary row teaches the operator to skip the column.
    expect(dayRow(table, '12-07').nextElementSibling).not.toHaveTextContent('종료 점검');
  });

  it('shows the refused boot’s own sentence, with the exporter’s own zeros', async () => {
    renderPanel();
    const table = await tableFor(/SK하이닉스/);
    const row = within(dayRow(table, '12-09'));
    expect(row.getByText('부팅 거부')).toBeInTheDocument();
    expect(row.getByText('필드 digest 불일치 — 고정 리비전과 다름')).toBeInTheDocument();
    // The runner recorded «잎을 열지 않았다», and that record is what the 0 is
    // built on (contract note ①) — the day is a finding through `clean`, not
    // through a row of dashes.
    expect(dayRow(table, '12-09').className).toContain('bg-amber-50');
    expect(within(notesUnder(table, '12-09')).getByText(/부팅 거부 — 필드 digest 불일치/)).toBeInTheDocument();
  });

  it('tells «안 돈 날» apart from a day that ran and traded nothing', async () => {
    renderPanel();
    const table = await tableFor(/코스피200 미니 SHORT/);
    expect(within(dayRow(table, '12-04')).getByText('안 돈 날')).toBeInTheDocument();
    expect(
      within(notesUnder(table, '12-04')).getByText(/세션이 돌지 않았습니다/),
    ).toBeInTheDocument();
    const ran = within(dayRow(table, '12-07'));
    expect(ran.getByText('정상')).toBeInTheDocument();
    expect(ran.getAllByText('0').length).toBeGreaterThanOrEqual(2); // 진입 0 · 청산 0
  });

  it('says a day with proposals and no order never reached one', async () => {
    renderPanel();
    // The signal-only trees decide and are stopped before the order stage —
    // their `entries: 0` is «주문에 이르지 못함», not «기회가 없었다».
    const table = await tableFor(/코스피200 미니 LONG/);
    expect(
      within(notesUnder(table, '12-03')).getByText(
        /결정 12 · 전송 0 — 주문에 이르지 못했습니다 · 독립 승인\(INDEPENDENT_APPROVAL\) 단계에서 거절 · 13:02/,
      ),
    ).toBeInTheDocument();
  });

  it('sums the strategy tenants per transport, and never across transports', async () => {
    renderPanel();
    const block = (await screen.findByText('전략 합계')).closest('div') as HTMLElement;
    const lines = within(block).getAllByRole('listitem');
    expect(lines).toHaveLength(2);
    expect(lines[0]).toHaveTextContent('KIS 모의');
    expect(lines[0]).toHaveTextContent('-500원');
    expect(lines[0]).toHaveTextContent('깨끗한 날 3 / 5');
    expect(lines[1]).toHaveTextContent('합성');
    expect(lines[1]).toHaveTextContent('+4,800원');
    expect(lines[1]).toHaveTextContent('깨끗한 날 5 / 5');
    // The canary's +100 is nowhere in the totals.
    expect(block).not.toHaveTextContent('+100원');
    // …and every totals line carries the basis note.
    for (const line of lines) {
      expect(line).toHaveTextContent('수수료·세금·슬리피지 전');
    }
  });

  it('keeps each tenant’s own totals as its table’s footer row', async () => {
    renderPanel();
    const footer = within(dayRow(await tableFor(/SK하이닉스/), '합계'));
    const clean = footer.getByText('깨끗한 날 3 / 5');
    expect(clean).toBeInTheDocument();
    expect(clean.closest('td')).toHaveAttribute('data-label', '깨끗한 날');
    expect(footer.getByText('-500원')).toBeInTheDocument();
    expect(footer.getByText('승 1')).toBeInTheDocument();
  });

  it('reads the window’s entries, exits, holding and unresolved off the document', async () => {
    // The four cells read «—» while they lived only in the CLI (#1358). The
    // clean-day count moved under 부팅, where the CLI's own totals row puts it.
    renderPanel();
    const cells = within(dayRow(await tableFor(/SK하이닉스/), '합계')).getAllByRole('cell');
    expect(cells[0]).toHaveTextContent('깨끗한 날 3 / 5');
    expect(cells[1]).toHaveTextContent('3'); // 진입
    expect(cells[2]).toHaveTextContent('2'); // 청산
    expect(cells[cells.length - 2]).toHaveTextContent('0'); // 보유 — 마지막 날은 평탄
    expect(cells[cells.length - 1]).toHaveTextContent('1'); // 미해결
    for (const [index, label] of [[1, '진입'], [2, '청산']] as const) {
      expect(cells[index]).toHaveAttribute('data-label', label);
    }
    expect(cells[cells.length - 2]).toHaveAttribute('data-label', '보유');
    expect(cells[cells.length - 1]).toHaveAttribute('data-label', '미해결');
  });

  it('prints the document’s window cells rather than counting the rows again', async () => {
    // Recounting here would print 3 · 2 · 0 · 1 — the CLI and the page must
    // read one number, so the footer follows the document even when it differs.
    const document = daysDocument();
    document.tenants![0].totals = {
      ...document.tenants![0].totals,
      entries: 9,
      exits: 8,
      holding_at_close: 7,
      unresolved_count: 6,
    };
    mocked.mockResolvedValue(response({ document }));
    renderPanel();
    const cells = within(dayRow(await tableFor(/SK하이닉스/), '합계')).getAllByRole('cell');
    expect(cells[1]).toHaveTextContent('9');
    expect(cells[2]).toHaveTextContent('8');
    expect(cells[cells.length - 2]).toHaveTextContent('7');
    expect(cells[cells.length - 1]).toHaveTextContent('6');
  });

  it('shows «—» for a window cell the document does not carry, and computes nothing', async () => {
    const document = daysDocument();
    for (const key of ['entries', 'exits', 'holding_at_close', 'unresolved_count'] as const) {
      delete document.tenants![0].totals![key];
    }
    mocked.mockResolvedValue(response({ document }));
    renderPanel();
    const cells = within(dayRow(await tableFor(/SK하이닉스/), '합계')).getAllByRole('cell');
    for (const index of [1, 2, cells.length - 2, cells.length - 1]) {
      expect(cells[index]).toHaveTextContent('—');
    }
  });

  it('leaves a window the exporter could not count whole as «—», never as zero', async () => {
    // The SHORT tenant's 12-04 never ran, so the exporter's own entries and
    // exits for the window are null — a 0 there would claim «기회가 없었다».
    renderPanel();
    const block = await foldedBlock(/코스피200 미니 SHORT/);
    const cells = within(dayRow(block, '합계')).getAllByRole('cell');
    expect(cells[1]).toHaveTextContent('—'); // 진입
    expect(cells[2]).toHaveTextContent('—'); // 청산
    expect(cells[cells.length - 2]).toHaveTextContent('—'); // 보유
    expect(cells[cells.length - 1]).toHaveTextContent('0'); // 미해결 — 날마다 읽었다
  });

  it('marks a PnL that fell back to the limit price, and never calls it a fill price', async () => {
    renderPanel();
    const row = within(dayRow(await tableFor(/삼성전자/), '12-09'));
    expect(row.getByText('일부 지정가 기준')).toBeInTheDocument();
    expect(within(dayRow(await tableFor(/삼성전자/), '12-03')).queryByText('일부 지정가 기준')).not.toBeInTheDocument();
  });

  it('words a signal-only tenant’s trading columns as 해당 없음, not zero and not unknown', async () => {
    renderPanel();
    const block = await foldedBlock(/코스피200 미니 LONG/);
    const row = within(dayRow(block, '12-03'));
    expect(row.getAllByText('해당 없음').length).toBeGreaterThanOrEqual(3); // 왕복 · 손익 · 보유
    expect(row.queryByText('알 수 없음')).not.toBeInTheDocument();
    expect(within(dayRow(block, '합계')).getByText('깨끗한 날 5 / 5')).toBeInTheDocument();
    expect(within(block).queryByText(/깨끗한 날 0 \/ 0/)).not.toBeInTheDocument();
  });

  it('files the canary’s archived unresolved orders as history, not as a warning', async () => {
    renderPanel();
    // The 2nd revision's real case: two orders from an archived leaf, on the
    // list and changing no day's judgement. Warning on them is what pinned
    // this tenant's clean days at zero.
    const block = await foldedBlock(/주문 경로 카나리아/);
    expect(within(block).getByText('이력 2건')).toBeInTheDocument();
    expect(
      within(block).getByText('이 구간의 깨끗한 날 수에 영향이 없습니다'),
    ).toBeInTheDocument();
    expect(within(block).queryByRole('alert')).not.toBeInTheDocument();
    expect(within(block).getByText(/깨끗한 날 5 \/ 5/)).toBeInTheDocument();
  });

  it('carries the PnL basis note next to every figure block', async () => {
    renderPanel();
    const section = screen.getByRole('region', { name: '거래 일지' });
    expect(
      await within(section).findByText(/모든 손익은 수수료·세금·슬리피지 전입니다/),
    ).toBeInTheDocument();
    expect(within(section).getAllByText(/수수료·세금·슬리피지 전/).length).toBeGreaterThanOrEqual(3);
  });

  it('folds day rows into cards at 360px without widening the document', async () => {
    renderPanel();
    const table = await tableFor(/SK하이닉스/);
    expect(table).toHaveClass('block', 'w-full', 'min-w-0', 'lg:table');
    expect(table.parentElement).toHaveClass('min-w-0', 'lg:overflow-x-auto');
    expect(table.parentElement).not.toHaveClass('overflow-x-auto');
    const row = dayRow(table, '12-08');
    expect(row).toHaveClass('block', 'lg:table-row');
    expect(within(row).getByText('1건').closest('td')).toHaveAttribute('data-label', '미해결');
    expect(within(row).getByText('1건').closest('td')).toHaveClass('text-right');
    const folded = await foldedBlock(/코스피200 미니 LONG/);
    expect(folded.querySelector('summary')).toHaveClass('min-h-11');
  });

  it('writes every table role out, because the cells become blocks at phone width', async () => {
    renderPanel();
    // `display: block` drops the implicit table semantics in some browsers, so
    // the roles the suite queries by are the ones the markup declares.
    const table = await tableFor(/SK하이닉스/);
    expect(table).toHaveAttribute('role', 'table');
    expect(within(table).getAllByRole('columnheader')).toHaveLength(8);
    const row = dayRow(table, '12-03');
    expect(row).toHaveAttribute('role', 'row');
    expect(within(row).getByRole('rowheader')).toHaveAttribute('role', 'rowheader');
    for (const cell of within(row).getAllByRole('cell')) {
      expect(cell).toHaveAttribute('role', 'cell');
    }
  });
});

describe('DaysJournal — the summary the document carries', () => {
  // The sentence promised «다음 내보내기부터 표시됩니다» until #1358: the
  // exporter writes `strategy_summary: null` deliberately when it cannot judge
  // the roles, and the next export says the same thing.
  const NO_SUMMARY = '이 문서에는 전략 tenant 합계가 없습니다';

  it('shows the header, transport and tenant-footer counts exactly as the document wrote them', async () => {
    mocked.mockResolvedValue(response());
    renderPanel();
    expect(within(await headerStrip()).getByText('깨끗한 날 3 / 5')).toBeInTheDocument();
    const block = (await screen.findByText('전략 합계')).closest('div') as HTMLElement;
    const lines = within(block).getAllByRole('listitem');
    expect(lines[0]).toHaveTextContent('깨끗한 날 3 / 5');
    expect(lines[1]).toHaveTextContent('깨끗한 날 5 / 5');
    const footer = within(dayRow(await tableFor(/SK하이닉스/), '합계'));
    expect(footer.getByText('깨끗한 날 3 / 5')).toBeInTheDocument();
  });

  it('shows a summary that disagrees with the tenant rows as given, because the page recounts nothing', async () => {
    const document = daysDocument({
      strategy_summary: {
        days: { clean: 1, total: 2, pending: 7 },
        transports: [
          transportSummary({
            transport: 'KIS_MOCK',
            tenants: 9,
            round_trips: 42,
            wins: 40,
            pnl_krw: 123456,
            days: { clean: 1, total: 2, pending: 7 },
          }),
        ],
      },
    });
    document.tenants![0].totals = {
      ...document.tenants![0].totals,
      days: { clean: 0, total: 6, pending: 0 },
    };
    mocked.mockResolvedValue(response({ document }));
    renderPanel();
    expect(
      within(await headerStrip()).getByText('깨끗한 날 1 / 2 (진행 중 7일 제외)'),
    ).toBeInTheDocument();
    const block = (await screen.findByText('전략 합계')).closest('div') as HTMLElement;
    const lines = within(block).getAllByRole('listitem');
    expect(lines).toHaveLength(1);
    expect(lines[0]).toHaveTextContent('전략 tenant 9개');
    expect(lines[0]).toHaveTextContent('왕복 42 · 승 40');
    expect(lines[0]).toHaveTextContent('+123,456원');
    expect(lines[0]).toHaveTextContent('깨끗한 날 1 / 2 (진행 중 7일 제외)');
    const footer = within(dayRow(await tableFor(/SK하이닉스/), '합계'));
    expect(footer.getByText('깨끗한 날 0 / 6')).toBeInTheDocument();
    expect(footer.queryByText('깨끗한 날 3 / 5')).not.toBeInTheDocument();
  });

  it('says the document has no totals, and invents no count, when the summary is absent', async () => {
    const document = daysDocument({ strategy_summary: null });
    for (const tenant of document.tenants!) delete tenant.totals!.days;
    mocked.mockResolvedValue(response({ document }));
    renderPanel();
    const strip = await headerStrip();
    expect(within(strip).getByText(NO_SUMMARY)).toBeInTheDocument();
    // …and it no longer promises that the next export will carry one.
    expect(screen.queryByText(/다음 내보내기/)).not.toBeInTheDocument();
    const block = (await screen.findByText('전략 합계')).closest('div') as HTMLElement;
    expect(within(block).getByText(NO_SUMMARY)).toBeInTheDocument();
    expect(within(block).queryAllByRole('listitem')).toHaveLength(0);
    const region = screen.getByRole('region', { name: '거래 일지' });
    expect(within(region).queryByText(/깨끗한 날 \d/)).not.toBeInTheDocument();
    const kis = await tableFor(/SK하이닉스/);
    expect(within(dayRow(kis, '합계')).queryByText(/깨끗한 날/)).not.toBeInTheDocument();
    expect(within(kis).getAllByRole('rowheader')).toHaveLength(6);
  });

  it('keeps the transport lines in the document order, not re-sorted', async () => {
    const document = daysDocument({
      strategy_summary: {
        days: { clean: 3, total: 5, pending: 0 },
        transports: [
          transportSummary({ transport: 'SYNTHETIC', source: 'synthetic' }),
          transportSummary({ transport: 'KIS_MOCK' }),
        ],
      },
    });
    mocked.mockResolvedValue(response({ document }));
    renderPanel();
    const block = (await screen.findByText('전략 합계')).closest('div') as HTMLElement;
    const lines = within(block).getAllByRole('listitem');
    expect(lines[0]).toHaveTextContent('합성');
    expect(lines[1]).toHaveTextContent('KIS 모의');
  });

  it('keeps the empty-cell reason when a summary cost cell is null', async () => {
    mocked.mockResolvedValue(
      response({
        document: oneTenantDocument(
          strategyTenant({
            cost_contract: 'KOSPI200_MINI',
            days: [cleanDay('2026-12-03', { commission_krw: 100, tax_krw: null, pnl_after_costs_krw: null })],
            totals: { commission_krw: 100, tax_krw: null, pnl_after_costs_krw: null },
          }),
          {
            cost_assumptions: costAssumptions(),
            strategy_summary: {
              days: { clean: 1, total: 1, pending: 0 },
              transports: [
                transportSummary({
                  commission_krw: 100,
                  cost_contracts: ['KOSPI200_MINI'],
                  days: { clean: 1, total: 1, pending: 0 },
                }),
              ],
            },
          },
        ),
      }),
    );
    renderPanel();
    const block = (await screen.findByText('전략 합계')).closest('div') as HTMLElement;
    const line = within(block).getByRole('listitem');
    expect(line).toHaveTextContent('수수료 100원');
    expect(line).toHaveTextContent('세금 미설정');
    expect(line).toHaveTextContent('비용 후 미설정');
  });
});

describe('DaysJournal — a day that is not over', () => {
  it('draws «진행 중», counts it nowhere, and calls no holding an overnight one', async () => {
    // The failing input: today's row with `boot: "running"` ·
    // `holding_at_close: 1` · `clean: null`. It rendered the raw word
    // «running», a «—» PnL, and «세션이 끝났는데 1주가 남아 있습니다».
    mocked.mockResolvedValue(
      response({
        document: oneTenantDocument(
          strategyTenant({
            days: [
              cleanDay('2026-12-03'),
              cleanDay('2026-12-04'),
              cleanDay('2026-12-07'),
              cleanDay('2026-12-08'),
              runningDay('2026-12-09'),
            ],
            totals: {
              round_trips: 0,
              wins: 0,
              pnl_krw: null,
              days_clean: 4,
              days_total: 5,
              days: { clean: 4, total: 4, pending: 1 },
            },
          }),
          {
            strategy_summary: {
              days: { clean: 4, total: 4, pending: 1 },
              transports: [
                transportSummary({
                  round_trips: 0,
                  wins: 0,
                  pnl_krw: null,
                  days: { clean: 4, total: 4, pending: 1 },
                }),
              ],
            },
          },
        ),
      }),
    );
    renderPanel();
    const table = await tableFor(/SK하이닉스/);
    const row = dayRow(table, '12-09');
    expect(within(row).getByText('진행 중')).toBeInTheDocument();
    expect(within(row).queryByText('running')).not.toBeInTheDocument();
    // Not a warning row, and the holding is not flagged.
    expect(row.className).not.toContain('bg-amber-50');
    const cells = within(row).getAllByRole('cell');
    expect(cells[5]).toHaveTextContent('1');
    expect(cells[5].className).not.toContain('text-amber-700');
    // A running day measured something, so its missing PnL is «알 수 없음» —
    // «—» would claim no session had run.
    expect(cells[4]).toHaveTextContent('알 수 없음');
    const notes = within(notesUnder(table, '12-09'));
    expect(notes.getByText(/진행 중 · 이 날은 아직 판정하지 않습니다/)).toBeInTheDocument();
    expect(notes.queryByText(/남아 있습니다/)).not.toBeInTheDocument();
    // The raw `days_clean` / `days_total` still say 4 / 5, which counted the
    // running day as a failure; the page reads the summary's denominator.
    const label = '깨끗한 날 4 / 4 (진행 중 1일 제외)';
    expect(within(await headerStrip()).getByText(label)).toBeInTheDocument();
    expect(within(dayRow(table, '합계')).getByText(label)).toBeInTheDocument();
  });
});

describe('DaysJournal — what stands beside no date row', () => {
  it('warns that a tenant whose fills could not be read is not «성과 0 · 무사고»', async () => {
    mocked.mockResolvedValue(
      response({
        document: oneTenantDocument(
          strategyTenant({
            error: '잎 디렉터리를 읽지 못했다 (PermissionError)',
            days: [cleanDay('2026-12-03', { pnl_krw: null, clean: false })],
            totals: { round_trips: 0, wins: 0, pnl_krw: null, days_clean: 0, days_total: 1 },
          }),
        ),
      }),
    );
    renderPanel();
    expect(await screen.findByText('이 구간의 깨끗한 날 수를 바꾸는 것 1건')).toBeInTheDocument();
    expect(
      screen.getByText(/수를 셀 수 없습니다 — 잎 디렉터리를 읽지 못했다 \(PermissionError\)/),
    ).toBeInTheDocument();
    // The PnL stays «알 수 없음» — a 0 here would read as «traded and broke even».
    const row = dayRow(await tableFor(/SK하이닉스/), '12-03');
    expect(within(row).getAllByRole('cell')[4]).toHaveTextContent('알 수 없음');
  });

  it('warns about the unresolved orders and stray fills that DO dirty the window', async () => {
    // The failing input: `unresolved_outside_days` with a `taints: true` item
    // was dropped entirely, so the whole window read «미해결 없음».
    mocked.mockResolvedValue(
      response({
        document: oneTenantDocument(
          strategyTenant({
            unresolved_outside_days: [
              {
                date: '2026-12-02',
                side: 'BUY',
                qty: 1,
                limit_price: 100000,
                reason: '미접수(마지막 결과 UNKNOWN → 재조회로 확인)',
                why: '구간 이전부터 열려 있다',
                leaf_generation: 'live',
                generation_state: 'live',
                taints: true,
              },
            ],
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
            days: [cleanDay('2026-12-03', { clean: false })],
            totals: { round_trips: 0, wins: 0, pnl_krw: 0, days_clean: 0, days_total: 1 },
          }),
        ),
      }),
    );
    renderPanel();
    expect(await screen.findByText('이 구간의 깨끗한 날 수를 바꾸는 것 2건')).toBeInTheDocument();
    expect(screen.getByText(/미해결 주문 — 12-02 매수 1주 · 지정가 100,000원/)).toBeInTheDocument();
    expect(screen.getByText(/집계 밖 체결 — 날짜 모름 매수 1주/)).toBeInTheDocument();
    expect(screen.queryByText(/이력 \d+건/)).not.toBeInTheDocument();
  });

  it('lists the leaf generations when the rules changed inside the window', async () => {
    mocked.mockResolvedValue(
      response({
        document: oneTenantDocument(
          strategyTenant({
            generations: [
              { tag: 'r1', from: '2026-12-03', to: '2026-12-04', days_in_window: 2, fills: 2, decisions_read: true },
              { tag: 'live', from: '2026-12-07', to: '2026-12-09', days_in_window: 3, fills: 1, decisions_read: true },
            ],
            days: [cleanDay('2026-12-03')],
          }),
        ),
      }),
    );
    renderPanel();
    expect(await screen.findByText(/잎 세대 2개 — 구간 중 규칙이 바뀌었습니다/)).toBeInTheDocument();
    expect(screen.getByText(/잎 r1 · 12-03 ~ 12-04 · 이 구간 2일 · 체결 2건/)).toBeInTheDocument();
  });

  it('says «알 수 없음», not «없음», when a day that ran carries no unresolved list', async () => {
    mocked.mockResolvedValue(
      response({
        document: oneTenantDocument(
          strategyTenant({ days: [cleanDay('2026-12-03', { unresolved: null })] }),
        ),
      }),
    );
    renderPanel();
    const row = dayRow(await tableFor(/SK하이닉스/), '12-03');
    const cells = within(row).getAllByRole('cell');
    expect(cells[6]).toHaveTextContent('알 수 없음');
    expect(cells[6]).not.toHaveTextContent('없음 ');
  });
});

describe('DaysJournal — costs, risk and execution evidence', () => {
  it('draws unset tax and after-cost PnL as 미설정, never as zero', async () => {
    mocked.mockResolvedValue(
      response({
        document: oneTenantDocument(
          strategyTenant({
            cost_contract: 'KOSPI200_MINI',
            days: [cleanDay('2026-12-03', { commission_krw: 100, tax_krw: null, pnl_after_costs_krw: null })],
            totals: { commission_krw: 100, tax_krw: null, pnl_after_costs_krw: null },
          }),
          {
            cost_assumptions: costAssumptions(),
            strategy_summary: {
              days: { clean: 1, total: 1, pending: 0 },
              transports: [
                transportSummary({
                  commission_krw: 100,
                  cost_contracts: ['KOSPI200_MINI'],
                  days: { clean: 1, total: 1, pending: 0 },
                }),
              ],
            },
          },
        ),
      }),
    );
    renderPanel();
    expect(await screen.findByText('비용 가정')).toBeInTheDocument();
    expect(screen.getByText(/수수료율 0.001 · 매도 세율 미설정 · 슬리피지 0.002/)).toBeInTheDocument();
    expect(screen.getByText('미설정: 매도 세율')).toBeInTheDocument();
    const table = await tableFor(/SK하이닉스/);
    const tax = costCell(dayRow(table, '12-03'), '세금');
    const after = costCell(dayRow(table, '12-03'), '비용 후');
    expect(tax).toHaveTextContent('미설정');
    expect(tax).not.toHaveTextContent('0원');
    expect(after).toHaveTextContent('미설정');
    expect(after).not.toHaveTextContent('0원');
    expect(costCell(dayRow(table, '합계'), '세금')).toHaveTextContent('미설정');
    const exclusion = '비용 후 손익에 빠진 것: 미해결 주문 · 보유 수량 평가 손익';
    const afterCostFigures = screen.getByRole('region', { name: '거래 일지' }).querySelectorAll('[data-after-costs="true"]');
    expect(afterCostFigures).toHaveLength(3); // 날짜 · tenant 합계 · 전송별 전략 합계
    for (const figure of afterCostFigures) expect(figure).toHaveTextContent(exclusion);
    expect(screen.getByText('비용 가정').closest('div')).toHaveTextContent(exclusion);
  });

  it('draws configured tax and after-cost figures as numbers', async () => {
    mocked.mockResolvedValue(
      response({
        document: oneTenantDocument(
          strategyTenant({
            cost_contract: 'STOCK',
            days: [cleanDay('2026-12-03', { commission_krw: 100, tax_krw: 20, pnl_after_costs_krw: 1380 })],
            totals: { commission_krw: 100, tax_krw: 20, pnl_after_costs_krw: 1380 },
          }),
          {
            cost_assumptions: costAssumptions({
              contracts: [{ contract: 'STOCK', commission_rate: '0.001', sell_tax_rate: '0.01', slippage: '0', sell_tax_applicable: true, unset: [] }],
              after_costs_excludes: [],
            }),
          },
        ),
      }),
    );
    renderPanel();
    const table = await tableFor(/SK하이닉스/);
    // A commission and a tax are SIZES: «+20원» read as a gain of 20원.
    expect(costCell(dayRow(table, '12-03'), '수수료')).toHaveTextContent('100원');
    expect(costCell(dayRow(table, '12-03'), '수수료')).not.toHaveTextContent('+100원');
    expect(costCell(dayRow(table, '12-03'), '세금')).toHaveTextContent('20원');
    expect(costCell(dayRow(table, '12-03'), '세금')).not.toHaveTextContent('+20원');
    // The after-cost figure is a PnL and keeps its sign.
    expect(costCell(dayRow(table, '12-03'), '비용 후')).toHaveTextContent('+1,380원');
    expect(screen.getByText(/매도 세율 0.01/)).toBeInTheDocument();
  });

  it('never calls a futures tenant’s uncountable costs 미설정 — the tax is 해당 없음', async () => {
    // The exact failing input: a futures contract whose rates ARE set
    // (`sell_tax_applicable: false`, empty `unset`), on a tenant whose cost
    // cells are null because `can_trade` is false — not because of config.
    mocked.mockResolvedValue(
      response({
        document: oneTenantDocument(
          strategyTenant({
            cost_contract: 'KOSPI200_MINI_FUT',
            days: [cleanDay('2026-12-03', { commission_krw: null, tax_krw: null, pnl_after_costs_krw: null })],
            totals: { commission_krw: null, tax_krw: null, pnl_after_costs_krw: null },
          }),
          {
            cost_assumptions: costAssumptions({
              contracts: [{
                contract: 'KOSPI200_MINI_FUT',
                commission_rate: '0.00003',
                sell_tax_rate: null,
                slippage: null,
                sell_tax_applicable: false,
                sources: {},
                unset: [],
              }],
            }),
          },
        ),
      }),
    );
    renderPanel();
    const table = await tableFor(/SK하이닉스/);
    for (const row of ['12-03', '합계'] as const) {
      expect(costCell(dayRow(table, row), '수수료')).toHaveTextContent('—');
      expect(costCell(dayRow(table, row), '세금')).toHaveTextContent('해당 없음');
      expect(costCell(dayRow(table, row), '비용 후')).toHaveTextContent('—');
      for (const label of ['수수료', '세금', '비용 후'] as const) {
        expect(costCell(dayRow(table, row), label)).not.toHaveTextContent('미설정');
      }
    }
    // The header block says «해당 없음» once, not twice.
    const block = screen.getByText('비용 가정').closest('div') as HTMLElement;
    expect(block).toHaveTextContent('매도 세율 해당 없음');
    expect(block).not.toHaveTextContent('매도세 적용 안 함');
  });

  it('draws a not_run day’s empty cost cells as — , not as 미설정', async () => {
    // Every rate is set; the day simply had no session, so nothing was counted
    // (`day_report.py::_cost_cells(countable=False)`).
    mocked.mockResolvedValue(
      response({
        document: oneTenantDocument(
          strategyTenant({
            cost_contract: 'STOCK',
            days: [
              cleanDay('2026-12-03', { commission_krw: 100, tax_krw: 20, pnl_after_costs_krw: 1380 }),
              {
                ...notRunDay('2026-12-04'),
                commission_krw: null,
                tax_krw: null,
                pnl_after_costs_krw: null,
              },
            ],
            totals: { commission_krw: 100, tax_krw: 20, pnl_after_costs_krw: 1380 },
          }),
          {
            cost_assumptions: costAssumptions({
              contracts: [{ contract: 'STOCK', commission_rate: '0.001', sell_tax_rate: '0.01', slippage: '0', sell_tax_applicable: true, unset: [] }],
            }),
          },
        ),
      }),
    );
    renderPanel();
    const table = await tableFor(/SK하이닉스/);
    for (const label of ['수수료', '세금', '비용 후'] as const) {
      expect(costCell(dayRow(table, '12-04'), label)).toHaveTextContent('—');
      expect(costCell(dayRow(table, '12-04'), label)).not.toHaveTextContent('미설정');
    }
  });

  it('keeps a no-trade day’s measured after-cost zero as 0원, not 미설정', async () => {
    mocked.mockResolvedValue(
      response({
        document: oneTenantDocument(
          strategyTenant({
            days: [cleanDay('2026-12-03', { commission_krw: 0, tax_krw: 0, pnl_after_costs_krw: 0 })],
            totals: { round_trips: 0, wins: 0, pnl_krw: 0, commission_krw: 0, tax_krw: 0, pnl_after_costs_krw: 0 },
          }),
          { cost_assumptions: costAssumptions({ after_costs_excludes: [] }) },
        ),
      }),
    );
    renderPanel();
    const table = await tableFor(/SK하이닉스/);
    for (const label of ['수수료', '세금', '비용 후'] as const) {
      expect(costCell(dayRow(table, '12-03'), label)).toHaveTextContent('0원');
      expect(costCell(dayRow(table, '12-03'), label)).not.toHaveTextContent('미설정');
      expect(costCell(dayRow(table, '합계'), label)).toHaveTextContent('0원');
    }
  });

  it('shows unknown generation risk as 모름 with its basis note', async () => {
    mocked.mockResolvedValue(
      response({
        document: oneTenantDocument(
          strategyTenant({
            generations: [{
              tag: 'live',
              risk: {
                days_counted: null,
                mdd_krw: null,
                worst_day_krw: null,
                max_loss_streak_days: null,
                basis_note: '손익을 모르는 날이 있어 위험 통계를 계산하지 않았습니다',
              },
            }],
          }),
          { cost_assumptions: costAssumptions() },
        ),
      }),
    );
    renderPanel();
    const block = (await screen.findByText('세대별 위험 — 비용 후 일별 손익 기준')).closest('div') as HTMLElement;
    expect(within(block).getByText('MDD')).toBeInTheDocument();
    expect(block.textContent?.match(/모름/g)).toHaveLength(4);
    expect(within(block).getByText('손익을 모르는 날이 있어 위험 통계를 계산하지 않았습니다')).toBeInTheDocument();
    expect(block).toHaveTextContent('비용 후 손익에 빠진 것: 미해결 주문 · 보유 수량 평가 손익');
  });

  it('renders fill counts, a visible partial stop, firing precision, price gaps and raw proof', async () => {
    mocked.mockResolvedValue(
      response({
        document: oneTenantDocument(
          strategyTenant({
            days: [cleanDay('2026-12-03', {
              fill_states: { full: 1, partial: 1, unfilled: 0, unknown: 0, never_sent: 1, attempts_unreadable: 1, same_side_retries_estimated: 2 },
              stop_execution: {
                rule_ids_declared: true,
                stop_rule_in_tree: true,
                decision_bars_covered: true,
                verdict: 'PARTIAL',
                firings: [{
                  rule_id: 'R5-EXIT-STOP-LOSS',
                  leaf_generation: 'live',
                  decision_bar_id: '2026-12-03T10:00:00+09:00',
                  decision_bar_precision: 'bar_1m',
                  send_started_time: '2026-12-03T10:00:01+09:00',
                  send_started_time_precision: 'second',
                  fill_observed_bar_id: null,
                  fill_observed_bar_precision: null,
                  verdict: 'PARTIAL',
                }],
              },
              price_paths: [{
                side: 'BUY',
                decision_bar_id: '2026-12-03T10:00:00+09:00',
                decision_bar_precision: 'bar_1m',
                decision_price_krw: 100000,
                sent_price_krw: 100100,
                fill_price_krw: null,
                decision_to_send_krw: 100,
                decision_to_send_bp: 10,
                send_to_fill_krw: null,
                send_to_fill_bp: null,
              }],
              unresolved_waited_ms_max_lower_bound: 1200,
              exit_evaluability: { bars: 10, possible: 8, impossible: 1, unrecorded: 1, impossible_by_reason: { NO_POSITION: 1 } },
              risk_stage_proof: { bars: 2, without_close_effect: 1, by_proof_status: { PRESENT: 1 } },
            })],
          }),
        ),
      }),
    );
    renderPanel();
    const table = await tableFor(/SK하이닉스/);
    const details = within(notesUnder(table, '12-03'));
    expect(details.getByText('같은 방향 재시도(추정)').closest('li')).toHaveTextContent('2건');
    // The CLI journal's word for the same count. «미전송» was false for the
    // shape of it where an order DID leave and the broker has no record.
    expect(details.getByText('브로커 미접수').closest('li')).toHaveTextContent('1건');
    expect(details.getAllByText('부분 체결').length).toBeGreaterThanOrEqual(2);
    expect(details.getAllByText('부분 체결')[0].className).toContain('bg-amber-50');
    const firing = details.getByText('손절 발화 상세 1건').closest('details') as HTMLDetailsElement;
    expect(firing.open).toBe(false);
    // The exporter's own precision values — `bar_1m` and `second`.
    expect(within(firing).getByText('2026-12-03T10:00:00+09:00 · 봉(1분)')).toBeInTheDocument();
    expect(within(firing).getByText('2026-12-03T10:00:01+09:00 · 초')).toBeInTheDocument();
    expect(details.getByText('미해결 최대 대기(하한)').closest('p')).toHaveTextContent('1,200ms');
    expect(details.getByRole('table', { name: /불리한 쪽이 양수/ })).toHaveTextContent('100,000원');
    expect(details.getByRole('table', { name: /불리한 쪽이 양수/ })).toHaveTextContent('+100원 · +10bp');
    expect(details.getByRole('table', { name: /불리한 쪽이 양수/ })).toHaveTextContent('—');
    expect(details.getByText('impossible_by_reason').parentElement).toHaveTextContent('{"NO_POSITION":1}');
    expect(details.getByText('by_proof_status').parentElement).toHaveTextContent('{"PRESENT":1}');
  });

  it('shows a broker-flat release as a counted item that is not a fill proof', async () => {
    // The ledger writes the SAME transition cause for a fill-proven release
    // (DR-0006 §4-2), so this count is the only thing that tells them apart.
    mocked.mockResolvedValue(
      response({
        document: oneTenantDocument(
          strategyTenant({
            days: [
              cleanDay('2026-12-03', {
                broker_flat_releases: [{
                  // The exporter masks the account the runtime puts inside the
                  // identifier (`resv-{account}-{instrument}-{permit}`).
                  reservation_id: 'resv-<계좌>-005930-p1',
                  command_id: 'broker-flat-release-resv-<계좌>-005930-p1',
                  trading_date: '20261203',
                  rcl_writer_epoch: 7,
                  rcl_last_seq: 42,
                  balance_reads_gap_ms: 600,
                }],
              }),
              cleanDay('2026-12-04', { broker_flat_releases: [] }),
            ],
          }),
        ),
      }),
    );
    renderPanel();
    const table = await tableFor(/SK하이닉스/);
    const details = within(notesUnder(table, '12-03'));
    // Exact text, so the Term's own span matches and the <summary> that
    // wraps it (same words plus the count) does not.
    const block = details.getByText('잔고 평탄으로 예약 해제').closest('details') as HTMLDetailsElement;
    expect(block).toHaveTextContent('1건');
    expect(block).toHaveTextContent('체결 증명이 아니다');
    expect(block).toHaveTextContent('예약 resv-<계좌>-005930-p1 · 명령 broker-flat-release-resv-<계좌>-005930-p1');
    expect(block).toHaveTextContent('원장 epoch 7 seq 42');
    expect(block).toHaveTextContent('잔고 두 읽기 간격 600ms');
    // A day the exporter read and found none on prints nothing at all.
    expect(within(notesUnder(table, '12-04')).queryByText('잔고 평탄으로 예약 해제')).toBeNull();
  });

  it('shows a refused release as an attempt that ended refused, never in the release count', async () => {
    // The evidence row is written BEFORE the ledger transition, so a refused
    // attempt is not a release. The page renders the exporter's two keys and
    // counts neither itself. It does not claim the reservation is still held:
    // the exporter never reads the ledger, so a later fill proof may have
    // released it. The day is not clean, and that is what the block says.
    mocked.mockResolvedValue(
      response({
        document: oneTenantDocument(
          strategyTenant({
            days: [
              cleanDay('2026-12-03', {
                clean: false,
                broker_flat_releases: [],
                broker_flat_release_refusals: [{
                  reservation_id: 'resv-<계좌>-005930-p1',
                  command_id: 'broker-flat-release-resv-<계좌>-005930-p1',
                  trading_date: '20261203',
                  detail: 'RCL append failed: OSError: disk I/O error',
                }],
              }),
            ],
            totals: { round_trips: 0, wins: 0, pnl_krw: 0, days_clean: 0, days_total: 1 },
          }),
        ),
      }),
    );
    renderPanel();
    const table = await tableFor(/SK하이닉스/);
    const details = within(notesUnder(table, '12-03'));
    const block = details.getByText('잔고 평탄 해제를 원장이 거부').closest('details') as HTMLDetailsElement;
    expect(block).toHaveTextContent('1건');
    expect(block).toHaveTextContent('그 날의 마지막 시도가 거부로 끝났다');
    expect(block).toHaveTextContent('깨끗한 날이 아니다');
    // A claim that could be false: the tool never reads the ledger afterwards.
    expect(block).not.toHaveTextContent('예약이 남아 있다');
    expect(block).toHaveTextContent('사유 RCL append failed: OSError: disk I/O error');
    // The release block is a different fact and does not appear.
    expect(details.queryByText('잔고 평탄으로 예약 해제')).toBeNull();
    // The exporter's own verdict colours the row — the page never recomputes it.
    expect(dayRow(table, '12-03').className).toContain('bg-amber-50');
  });

  it('keeps a refusal on one day and a release on the next on their own rows', async () => {
    // The exporter decides per (trading day, command): a reservation refused on
    // D and released on D+1 stands on both days, so D is not swallowed by the
    // later release and keeps its own dirty verdict.
    mocked.mockResolvedValue(
      response({
        document: oneTenantDocument(
          strategyTenant({
            days: [
              cleanDay('2026-12-03', {
                clean: false,
                broker_flat_releases: [],
                broker_flat_release_refusals: [{
                  reservation_id: 'resv-<계좌>-005930-p1',
                  command_id: 'broker-flat-release-resv-<계좌>-005930-p1',
                  trading_date: '20261203',
                  detail: 'RCL append failed: OSError: disk I/O error',
                }],
              }),
              cleanDay('2026-12-04', {
                broker_flat_releases: [{
                  reservation_id: 'resv-<계좌>-005930-p1',
                  command_id: 'broker-flat-release-resv-<계좌>-005930-p1',
                  trading_date: '20261204',
                  rcl_writer_epoch: 7,
                  rcl_last_seq: 43,
                  balance_reads_gap_ms: 600,
                }],
                broker_flat_release_refusals: [],
              }),
            ],
            totals: { round_trips: 0, wins: 0, pnl_krw: 0, days_clean: 1, days_total: 2 },
          }),
        ),
      }),
    );
    renderPanel();
    const table = await tableFor(/SK하이닉스/);
    const refused = within(notesUnder(table, '12-03'));
    expect(refused.getByText('잔고 평탄 해제를 원장이 거부')).toBeInTheDocument();
    expect(refused.queryByText('잔고 평탄으로 예약 해제')).toBeNull();
    const released = within(notesUnder(table, '12-04'));
    expect(released.getByText('잔고 평탄으로 예약 해제')).toBeInTheDocument();
    expect(released.queryByText('잔고 평탄 해제를 원장이 거부')).toBeNull();
    expect(dayRow(table, '12-03').className).toContain('bg-amber-50');
    expect(dayRow(table, '12-04').className).not.toContain('bg-amber-50');
  });

  it('opens no execution-details row for a day whose only new keys are empty lists', async () => {
    // Every day of a new document carries `[]` for both keys. An empty list
    // renders nothing, so it must not be what makes the row appear.
    mocked.mockResolvedValue(
      response({
        document: oneTenantDocument(
          strategyTenant({
            days: [{
              ...cleanDay('2026-12-03'),
              fill_states: null,
              stop_execution: null,
              price_paths: null,
              unresolved_waited_ms_max_lower_bound: null,
              exit_evaluability: null,
              risk_stage_proof: null,
              broker_flat_releases: [],
              broker_flat_release_refusals: [],
            }],
          }),
        ),
      }),
    );
    renderPanel();
    const table = await tableFor(/SK하이닉스/);
    // The note/details row is the one whose single cell spans the table. With
    // nothing to say, that row must not exist at all.
    const next = dayRow(table, '12-03').nextElementSibling;
    expect(next?.querySelector('td[colspan]') ?? null).toBeNull();
  });

  it('folds an all-zero fill-state day into one closed line', async () => {
    mocked.mockResolvedValue(
      response({
        document: oneTenantDocument(
          strategyTenant({
            days: [cleanDay('2026-12-03', {
              fill_states: { full: 0, partial: 0, unfilled: 0, unknown: 0, never_sent: 0, attempts_unreadable: 0, same_side_retries_estimated: 0 },
            })],
          }),
        ),
      }),
    );
    renderPanel();
    const table = await tableFor(/SK하이닉스/);
    const summary = within(notesUnder(table, '12-03')).getByText('체결 상태 — 모두 0건');
    expect((summary.closest('details') as HTMLDetailsElement).open).toBe(false);
  });

  it('omits the wait line when no attempt left a wait row, and keeps a recorded 0ms', async () => {
    // `max(waited) if waited else None` — null is «대기 행을 남긴 시도가 없다»,
    // not «모름», and «미해결 최대 대기(하한) 모름» read as a lost measurement.
    mocked.mockResolvedValue(
      response({
        document: oneTenantDocument(
          strategyTenant({
            days: [
              cleanDay('2026-12-03', {
                unresolved_waited_ms_max_lower_bound: null,
                fill_states: { full: 1 },
              }),
              cleanDay('2026-12-04', { unresolved_waited_ms_max_lower_bound: 0 }),
            ],
          }),
        ),
      }),
    );
    renderPanel();
    const table = await tableFor(/SK하이닉스/);
    expect(
      within(notesUnder(table, '12-03')).queryByText('미해결 최대 대기(하한)'),
    ).not.toBeInTheDocument();
    expect(
      within(notesUnder(table, '12-04')).getByText('미해결 최대 대기(하한)').closest('p'),
    ).toHaveTextContent('0ms');
  });

  it('says a stop verdict is missing because the session never ran, not because firings clashed', async () => {
    // The exact failing input: a `not_run` day whose stop keys all read «fine».
    mocked.mockResolvedValue(
      response({
        document: oneTenantDocument(
          strategyTenant({
            days: [{
              ...notRunDay('2026-12-04'),
              stop_execution: {
                rule_ids_declared: true,
                stop_rule_in_tree: true,
                decision_bars_covered: true,
                verdict: null,
                firings: [],
              },
            }],
          }),
        ),
      }),
    );
    renderPanel();
    const details = within(notesUnder(await tableFor(/SK하이닉스/), '12-04'));
    expect(details.getByText('세션이 돌지 않음')).toBeInTheDocument();
    expect(details.queryByText('합칠 수 없는 발화')).not.toBeInTheDocument();
  });

  it('prints an MDD unsigned and the worst day signed', async () => {
    mocked.mockResolvedValue(
      response({
        document: oneTenantDocument(
          strategyTenant({
            generations: [{
              tag: 'live',
              risk: {
                days_counted: 5,
                mdd_krw: 12000,
                worst_day_krw: -9000,
                max_loss_streak_days: 2,
                basis_note: null,
              },
            }],
          }),
        ),
      }),
    );
    renderPanel();
    const block = (await screen.findByText('세대별 위험 — 비용 후 일별 손익 기준')).closest('div') as HTMLElement;
    expect(block).toHaveTextContent('12,000원');
    expect(block).not.toHaveTextContent('+12,000원');
    expect(block).toHaveTextContent('-9,000원');
  });
});

describe('DaysJournal — when the document was generated', () => {
  /**
   * The banner line under the state sentence: 납품 시각 · 내보낸 지.
   *
   * It waits for the fixture's own stamp: the loading banner carries the same
   * label with no values, so an unscoped findBy passes before the read lands.
   */
  async function stampLine(): Promise<HTMLElement> {
    return (await screen.findByText(/납품 시각 2026/)).closest('p') as HTMLElement;
  }

  it('shows the generation time and how long ago the exporter wrote it', async () => {
    mocked.mockResolvedValue(response({ age_seconds: 42 }));
    renderPanel();
    const line = await stampLine();
    expect(line).toHaveTextContent('납품 시각 2026-12-09T16:05:00+09:00');
    expect(line).toHaveTextContent('42초 전 내보냄');
  });

  it('says the generation time is unknown instead of «방금 내보냄» when the age is null', async () => {
    // The age now comes from the document's own `generated_at`, so a null age
    // is «we cannot tell», and the file's modification time may not stand in
    // for it: a restored backup read «0초 전 내보냄» beside a six-day-old
    // stamp (#1358).
    mocked.mockResolvedValue(response({ age_seconds: null }));
    renderPanel();
    const line = await stampLine();
    expect(line).toHaveTextContent('생성 시각 미상');
    expect(line).not.toHaveTextContent('전 내보냄');
  });

  it('says nothing about an age when there is no document at all', async () => {
    mocked.mockResolvedValue(
      response({ available: false, reason: 'days document absent', document: null, age_seconds: null }),
    );
    renderPanel();
    expect(await screen.findByText('납품 시각 알 수 없음')).toBeInTheDocument();
    expect(screen.queryByText(/생성 시각 미상/)).not.toBeInTheDocument();
  });
});

describe('DaysJournal — unavailable shapes', () => {
  it('says the journal does not exist yet before the first export', async () => {
    mocked.mockResolvedValue(
      response({ available: false, reason: 'days document absent', document: null }),
    );
    renderPanel();
    expect(
      await screen.findByText('아직 거래 일지가 없습니다 — 장 마감 뒤 만들어집니다'),
    ).toBeInTheDocument();
  });

  it('reports an unreadable file as a permission problem, not bad data', async () => {
    mocked.mockResolvedValue(
      response({ available: false, reason: 'cannot read days document: PermissionError', document: null }),
    );
    renderPanel();
    expect(await screen.findByText('거래 일지 파일을 열지 못했습니다')).toBeInTheDocument();
  });

  it('reports broken JSON and a foreign schema without leaking the reason', async () => {
    mocked.mockResolvedValue(
      response({ available: false, reason: 'invalid json: JSONDecodeError', document: null }),
    );
    const { unmount } = renderPanel();
    expect(await screen.findByText('거래 일지 형식 오류')).toBeInTheDocument();
    unmount();
    mocked.mockResolvedValue(
      response({ available: false, reason: 'unsupported schema (expected tos-days/1, got str)', document: null }),
    );
    renderPanel();
    expect(await screen.findByText('지원하지 않는 거래 일지 버전')).toBeInTheDocument();
  });

  it('treats an available-but-unusable document as invalid, not as an empty journal', async () => {
    mocked.mockResolvedValue(response({ document: null }));
    renderPanel();
    expect(await screen.findByText('거래 일지 형식 오류')).toBeInTheDocument();
    expect(screen.queryByRole('table')).not.toBeInTheDocument();
  });
});
