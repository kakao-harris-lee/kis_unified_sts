import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import DaysJournal from './DaysJournal';
import { useDaysDocument } from './queries';
import { tosDaysApi, type TosDaysResponse } from '@/lib/dashboard/tosDays';
import { daysDocument } from '@/test/tosDaysFixture';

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
    // 3 clean days on the KIS mock strategy + 5 on the synthetic one, and no
    // canary or signal-only day in the count.
    expect(within(section).getByText('깨끗한 날 8 / 10')).toBeInTheDocument();
  });

  it('warns when the window was not pinned to one revision', async () => {
    mocked.mockResolvedValue(
      response({ document: daysDocument({ revision: { sha: '0123abcd4567', pinned: false } }) }),
    );
    renderPanel();
    expect(await screen.findByText(/고정 안 됨/)).toBeInTheDocument();
    expect(screen.queryByText('고정 리비전 0123abcd')).not.toBeInTheDocument();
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

  it('marks the unresolved day amber and unfolds every reason beneath it', async () => {
    renderPanel();
    const row = dayRow(await tableFor(/SK하이닉스/), '12-08');
    expect(row.className).toContain('bg-amber-50');
    const cells = within(row).getAllByRole('cell');
    expect(cells[5]).toHaveTextContent('1'); // 보유
    expect(cells[6]).toHaveTextContent('1건'); // 미해결
    // The sentences ride in the row right below, so the hue carries nothing alone.
    const section = screen.getByRole('region', { name: '거래 일지' });
    expect(
      within(section).getByText(/세션이 끝났는데 1주가 남아 있습니다/),
    ).toBeInTheDocument();
    expect(
      within(section).getByText(/미해결 주문 — 매수 1주 · 지정가 100,000원 — 접수 불명/),
    ).toBeInTheDocument();
    expect(
      within(section).getByText(/포지션 값을 읽지 못함 — 수량 미확정 · 2봉/),
    ).toBeInTheDocument();
  });

  it('shows the refused boot’s own sentence, with dashes — never zeros — for counts', async () => {
    renderPanel();
    const row = within(dayRow(await tableFor(/SK하이닉스/), '12-09'));
    expect(row.getByText('부팅 거부')).toBeInTheDocument();
    expect(row.getByText('필드 digest 불일치 — 고정 리비전과 다름')).toBeInTheDocument();
    expect(row.getAllByText('—').length).toBeGreaterThanOrEqual(4);
    expect(row.queryByText('0')).not.toBeInTheDocument();
  });

  it('tells «안 돈 날» apart from a day that ran and traded nothing', async () => {
    renderPanel();
    const table = await tableFor(/코스피200 미니 SHORT/);
    expect(within(dayRow(table, '12-04')).getByText('안 돈 날')).toBeInTheDocument();
    const ran = within(dayRow(table, '12-07'));
    expect(ran.getByText('정상')).toBeInTheDocument();
    expect(ran.getAllByText('0').length).toBeGreaterThanOrEqual(2); // 진입 0 · 청산 0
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
    expect(footer.getByText('깨끗한 날 3 / 5')).toBeInTheDocument();
    expect(footer.getByText('-500원')).toBeInTheDocument();
    expect(footer.getByText('승 1')).toBeInTheDocument();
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
