import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import UnclosedStrip from './UnclosedStrip';
import type { DaysRead, SymbolsRead } from './queries';
import type { TosDaysDay, TosDaysDocument } from '@/lib/dashboard/tosDays';
import type {
  SymbolsState,
  TosSymbolRow,
  TosSymbolsDocument,
} from '@/lib/dashboard/tosSymbols';
import { cleanDay, oneTenantDocument, strategyTenant } from '@/test/tosDaysFixture';

const TODAY = '2026-11-25';

/** A settled row with nothing open — the ordinary evening. */
function settledFlat(symbol: string): TosSymbolRow {
  return {
    symbol,
    tree_id: `cp3-setup-d-stock-${symbol}`,
    session: { name: `stock-${symbol}-r1-20261125`, status: 'ENDED', boot_at: '09:01:09', end_at: '15:40:01', run_rc: 0 },
    buy: { fills: 1, quantity: '1', last: null },
    sell: { fills: 1, quantity: '1', last: null },
    holding: { quantity: '0', lots: 0, basis: 'TOS_LEDGER_FIFO_OPEN_LOTS' },
    pnl: {
      today: { pnl_krw: '0', pnl_basis: 'EXECUTION', closed_round_trips: 1, wins: 0 },
      unresolved: { count: 0, attempts: [] },
    },
    ticks: 380,
    error: null,
  };
}

/** A row still holding `quantity` shares, in whatever session state is passed. */
function holdingRow(
  symbol: string,
  quantity: string,
  session: TosSymbolRow['session'],
): TosSymbolRow {
  return {
    ...settledFlat(symbol),
    session,
    buy: { fills: 1, quantity, last: null },
    sell: { fills: 0, quantity: '0', last: null },
    holding: { quantity, lots: 1, basis: 'TOS_LEDGER_FIFO_OPEN_LOTS' },
  };
}

/** A row whose FIFO could not account for one buy attempt. */
function unresolvedRow(symbol: string): TosSymbolRow {
  return {
    ...settledFlat(symbol),
    pnl: {
      today: { pnl_krw: '-1000', pnl_basis: 'EXECUTION', closed_round_trips: 1, wins: 0 },
      unresolved: {
        count: 1,
        attempts: [
          {
            status: 'NO_FILL',
            status_label: '비체결 종료',
            side: 'BUY',
            quantity: '1',
            order_price_krw: '100000',
            broker_execution_id: null,
            trading_date: '20261123',
            reason: '미접수(마지막 결과 UNKNOWN → 재조회로 확인)',
            observation: '전송되지 않음(체결 없음)',
          },
        ],
      },
    },
  };
}

function documentOf(symbols: TosSymbolRow[], date = TODAY): TosSymbolsDocument {
  return {
    schema_version: 1,
    date,
    generated_kst: `${date}T15:41:02+09:00`,
    holding_basis: 'TOS_LEDGER_FIFO_OPEN_LOTS',
    symbols,
  };
}

/**
 * The band reads the whole symbols read, not just the document: «no document»
 * and «no unclosed item» are different facts and the band says which.
 */
function readOf(
  document: TosSymbolsDocument | null,
  {
    ageSeconds = 30,
    state,
    dataUpdatedAt = Date.now(),
  }: { ageSeconds?: number | null; state?: SymbolsState; dataUpdatedAt?: number } = {},
): SymbolsRead {
  return {
    state: state ?? (document ? 'ready' : 'missing'),
    document,
    response: {
      available: document != null,
      reason: null,
      age_seconds: ageSeconds,
      document,
    },
    authError: false,
    dataUpdatedAt,
  };
}

function daysReadOf(document: TosDaysDocument | null): DaysRead {
  return {
    state: document ? 'ready' : 'missing',
    document,
    response: {
      available: document != null,
      reason: null,
      age_seconds: 40,
      document,
    },
    authError: false,
  };
}

function stopDocument(days: TosDaysDay[], tenant = 'cp3-stop-test'): TosDaysDocument {
  return oneTenantDocument(strategyTenant({ tenant, days }));
}

/** 15:00 KST on the fixtures' day. Named, so a test can measure FROM it. */
const NOW = new Date('2026-11-25T06:00:00Z');

beforeEach(() => {
  // The staleness judgement compares the document's date against today in
  // KST — pin the clock so the suite reads the same at any hour.
  vi.useFakeTimers({ shouldAdvanceTime: true });
  vi.setSystemTime(NOW);
});

afterEach(() => {
  vi.useRealTimers();
  window.location.hash = '';
});

describe('UnclosedStrip', () => {
  it('renders nothing when the day closed everything it opened', () => {
    // No «이상 없음» band: an ordinary evening shows no band at all.
    const { container } = render(
      <UnclosedStrip read={readOf(documentOf([settledFlat('005930'), settledFlat('000660')]))} />,
    );
    expect(container).toBeEmptyDOMElement();
  });

  it.each([
    ['UNFILLED', '미체결'],
    ['QUERY_FAILED', '조회 실패'],
    ['NOT_SENT', '미전송'],
    ['PARTIAL', '부분 체결'],
  ])('warns when the latest day’s stop verdict is %s', (verdict, label) => {
    const days = daysReadOf(stopDocument([
      cleanDay('2026-12-09', {
        stop_execution: {
          verdict,
          firings: [{ rule_id: 'R5-EXIT-STOP-LOSS' }],
        },
      }),
    ]));
    render(
      <UnclosedStrip read={readOf(documentOf([settledFlat('005930')]))} days={days} />,
    );
    expect(screen.getByText('손절 집행 경고')).toBeInTheDocument();
    expect(
      screen.getByText(
        `cp3-stop-test · 2026-12-09 · ${label} · 발화 규칙 R5-EXIT-STOP-LOSS`,
      ),
    ).toBeInTheDocument();
  });

  it('shows only the stop warning while symbols are on their first load', () => {
    const days = daysReadOf(stopDocument([
      cleanDay('2026-12-09', {
        stop_execution: {
          verdict: 'UNFILLED',
          firings: [{ rule_id: 'R5-EXIT-STOP-LOSS' }],
        },
      }),
    ]));
    render(
      <UnclosedStrip
        read={readOf(null, { ageSeconds: null, state: 'loading' })}
        days={days}
      />,
    );
    expect(screen.getByText('손절 집행 경고')).toBeInTheDocument();
    expect(screen.queryByText('안 닫힌 것 확인 불가')).not.toBeInTheDocument();
    expect(screen.getByText('손절 집행 경고').parentElement).not.toHaveClass('mt-2');
  });

  it.each(['error', 'missing'] as const)(
    'shows the stop warning and the symbols read warning together for %s',
    (state) => {
      const days = daysReadOf(stopDocument([
        cleanDay('2026-12-09', {
          stop_execution: {
            verdict: 'QUERY_FAILED',
            firings: [{ rule_id: 'R5-EXIT-STOP-LOSS' }],
          },
        }),
      ]));
      render(
        <UnclosedStrip read={readOf(null, { ageSeconds: null, state })} days={days} />,
      );
      expect(screen.getByText('안 닫힌 것 확인 불가')).toBeInTheDocument();
      expect(screen.getByText('손절 집행 경고')).toBeInTheDocument();
      expect(screen.getByText('손절 집행 경고').parentElement).toHaveClass('mt-2');
    },
  );

  it('adds a stop warning only for the tenant whose latest finished day has one', () => {
    const document = stopDocument([
      cleanDay('2026-12-09', {
        stop_execution: {
          verdict: 'NOT_SENT',
          firings: [{ rule_id: 'R5-EXIT-STOP-LOSS' }],
        },
      }),
    ], 'cp3-stop-warning');
    document.tenants = [
      ...(document.tenants ?? []),
      strategyTenant({ tenant: 'cp3-stop-quiet', days: [cleanDay('2026-12-09')] }),
    ];
    render(
      <UnclosedStrip
        read={readOf(documentOf([settledFlat('005930')]))}
        days={daysReadOf(document)}
      />,
    );
    expect(screen.getAllByText('손절 집행 경고')).toHaveLength(1);
    expect(
      screen.getByText('cp3-stop-warning · 2026-12-09 · 미전송 · 발화 규칙 R5-EXIT-STOP-LOSS'),
    ).toBeInTheDocument();
    expect(screen.queryByText(/cp3-stop-quiet/)).not.toBeInTheDocument();
  });

  it('words an empty firings list as rule unknown', () => {
    const days = daysReadOf(stopDocument([
      cleanDay('2026-12-09', {
        stop_execution: { verdict: 'PARTIAL', firings: [] },
      }),
    ]));
    render(
      <UnclosedStrip read={readOf(documentOf([settledFlat('005930')]))} days={days} />,
    );
    expect(
      screen.getByText('cp3-stop-test · 2026-12-09 · 부분 체결 · 발화 규칙 모름'),
    ).toBeInTheDocument();
  });

  it('keeps another tenant’s warning when only one tenant has a later calendar row', () => {
    const document = stopDocument([
      cleanDay('2026-12-09', {
        stop_execution: {
          verdict: 'UNFILLED',
          firings: [{ rule_id: 'R5-EXIT-STOP-LOSS' }],
        },
      }),
    ], 'cp3-stop-warning');
    document.tenants = [
      ...(document.tenants ?? []),
      strategyTenant({ tenant: 'cp3-later-only', days: [cleanDay('2026-12-12')] }),
    ];
    render(
      <UnclosedStrip
        read={readOf(documentOf([settledFlat('005930')]))}
        days={daysReadOf(document)}
      />,
    );
    expect(
      screen.getByText('cp3-stop-warning · 2026-12-09 · 미체결 · 발화 규칙 R5-EXIT-STOP-LOSS'),
    ).toBeInTheDocument();
  });

  it('keeps the previous finished day’s warning when the tenant’s latest row is running', () => {
    const days = daysReadOf(stopDocument([
      cleanDay('2026-12-08', {
        stop_execution: {
          verdict: 'UNFILLED',
          firings: [{ rule_id: 'R5-EXIT-STOP-LOSS' }],
        },
      }),
      cleanDay('2026-12-09', { boot: 'running', clean: null }),
    ]));
    render(
      <UnclosedStrip read={readOf(documentOf([settledFlat('005930')]))} days={days} />,
    );
    expect(
      screen.getByText('cp3-stop-test · 2026-12-08 · 미체결 · 발화 규칙 R5-EXIT-STOP-LOSS'),
    ).toBeInTheDocument();
    expect(screen.queryByText(/2026-12-09/)).not.toBeInTheDocument();
  });

  it.each(['OBSERVED', 'UNOBSERVED', null, 'SOMETHING_NEW', 'missing'] as const)(
    'adds no stop warning for %s',
    (verdict) => {
      const day = verdict === 'missing'
        ? cleanDay('2026-12-09')
        : cleanDay('2026-12-09', {
            stop_execution: { verdict, firings: [{ rule_id: 'R5-EXIT-STOP-LOSS' }] },
          });
      const { container } = render(
        <UnclosedStrip
          read={readOf(documentOf([settledFlat('005930')]))}
          days={daysReadOf(stopDocument([day]))}
        />,
      );
      expect(container).toBeEmptyDOMElement();
    },
  );

  it('does not carry a stop warning forward from an older trading day', () => {
    const days = daysReadOf(stopDocument([
      cleanDay('2026-12-08', {
        stop_execution: {
          verdict: 'UNFILLED',
          firings: [{ rule_id: 'R5-EXIT-STOP-LOSS' }],
        },
      }),
      cleanDay('2026-12-09'),
    ]));
    const { container } = render(
      <UnclosedStrip read={readOf(documentOf([settledFlat('005930')]))} days={days} />,
    );
    expect(container).toBeEmptyDOMElement();
  });

  it('keeps an ordinary quiet day quiet when the days read has no document', () => {
    const { container } = render(
      <UnclosedStrip
        read={readOf(documentOf([settledFlat('005930')]))}
        days={daysReadOf(null)}
      />,
    );
    expect(container).toBeEmptyDOMElement();
  });

  it('renders nothing on the first load, before anything has come back', () => {
    const { container } = render(
      <UnclosedStrip read={readOf(null, { ageSeconds: null, state: 'loading' })} />,
    );
    expect(container).toBeEmptyDOMElement();
  });

  it('says so when it cannot tell whether anything is open', () => {
    // The failing input: the symbols read came back `available: false` (or
    // errored). An empty band then looks exactly like a clean close, which is
    // the one way this band could mislead.
    for (const state of ['missing', 'unreadable', 'invalid', 'unsupported', 'error', 'unknown'] as const) {
      const { unmount } = render(
        <UnclosedStrip read={readOf(null, { ageSeconds: null, state })} />,
      );
      expect(screen.getByText('안 닫힌 것 확인 불가')).toBeInTheDocument();
      expect(screen.getByText(/안 닫힌 것이 없다는 뜻이 아닙니다/)).toBeInTheDocument();
      unmount();
    }
  });

  it('warns about a holding the ended session left behind', () => {
    const row = holdingRow('005380', '1', {
      name: 'stock-005380-r1-20261125',
      status: 'ENDED',
      boot_at: '09:02:18',
      end_at: '15:40:01',
      run_rc: 0,
    });
    render(<UnclosedStrip read={readOf(documentOf([row]))} />);
    expect(screen.getByText('안 닫힌 것 1건')).toBeInTheDocument();
    const link = screen.getByRole('link', { name: '005380 보유 1주(세션 종료 뒤)' });
    expect(link).toHaveAttribute('href', '#tos-symbol-cp3-setup-d-stock-005380');
  });

  it('stays silent about a holding while its session is still running', () => {
    // 장중 보유는 정상이다 — the strategy is doing its job, not leaving
    // something behind.
    const row = holdingRow('005380', '1', {
      name: 'stock-005380-r1-20261125',
      status: 'RUNNING',
      boot_at: '09:02:18',
      end_at: null,
      run_rc: null,
    });
    const { container } = render(<UnclosedStrip read={readOf(documentOf([row]))} />);
    expect(container).toBeEmptyDOMElement();
  });

  it('does not believe a RUNNING row on a document that is not today’s', () => {
    // The failing input: yesterday's document, still saying RUNNING because
    // the exporter stopped. Trusting it silences the band for ever.
    const row = holdingRow('005380', '1', {
      name: 'stock-005380-r1-20261124',
      status: 'RUNNING',
      boot_at: '09:02:18',
      end_at: null,
      run_rc: null,
    });
    render(<UnclosedStrip read={readOf(documentOf([row], '2026-11-24'), { ageSeconds: 25 * 60 })} />);
    expect(screen.getByText('안 닫힌 것 1건')).toBeInTheDocument();
    expect(
      screen.getByRole('link', { name: '005380 보유 1주(세션 확인 필요)' }),
    ).toBeInTheDocument();
    expect(screen.getByText(/25분 전 기준/)).toBeInTheDocument();
  });

  it('does not believe a RUNNING row on a document that names no day at all', () => {
    const row = holdingRow('005380', '1', {
      name: 'stock-005380-r1',
      status: 'RUNNING',
      boot_at: '09:02:18',
      end_at: null,
      run_rc: null,
    });
    render(<UnclosedStrip read={readOf({ ...documentOf([row]), date: null })} />);
    expect(
      screen.getByRole('link', { name: '005380 보유 1주(세션 확인 필요)' }),
    ).toBeInTheDocument();
  });

  it('warns about a holding whose session never ran today or stopped badly', () => {
    const neverRan = holdingRow('000660', '2', {
      name: null,
      status: null,
      boot_at: null,
      end_at: null,
      run_rc: null,
    });
    const failed = holdingRow('005930', '1', {
      name: 'stock-r1-20261125',
      status: 'FAILED',
      boot_at: '09:01:09',
      end_at: null,
      run_rc: 1,
    });
    render(<UnclosedStrip read={readOf(documentOf([neverRan, failed]))} />);
    expect(screen.getByText('안 닫힌 것 2건')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: '000660 보유 2주(오늘 세션 없음)' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: '005930 보유 1주(세션 확인 필요)' })).toBeInTheDocument();
  });

  it('lists each unresolved order attempt as its own item', () => {
    render(<UnclosedStrip read={readOf(documentOf([unresolvedRow('005930')]))} />);
    expect(screen.getByText('안 닫힌 것 1건')).toBeInTheDocument();
    const link = screen.getByRole('link', { name: '005930 매수 1주 비체결 종료' });
    expect(link).toHaveAttribute('href', '#tos-symbol-cp3-setup-d-stock-005930');
  });

  it('counts a leftover holding and an unresolved order together', () => {
    const row = holdingRow('000660', '1', {
      name: 'stock-000660-r1-20261125',
      status: 'ENDED',
      boot_at: '09:02:18',
      end_at: '15:40:01',
      run_rc: 0,
    });
    render(<UnclosedStrip read={readOf(documentOf([row, unresolvedRow('005930')]))} />);
    expect(screen.getByText('안 닫힌 것 2건')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: '000660 보유 1주(세션 종료 뒤)' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: '005930 매수 1주 비체결 종료' })).toBeInTheDocument();
  });

  it('gives two rows on the same symbol two distinct links', () => {
    // The canary and a strategy tenant have both traded 005930: anchoring on
    // the symbol gave them one id, and every link landed on the first row.
    const strategy = holdingRow('005930', '1', {
      name: 'stock-005930-r1-20261125',
      status: 'ENDED',
      boot_at: '09:01:09',
      end_at: '15:40:01',
      run_rc: 0,
    });
    const canary: TosSymbolRow = {
      ...holdingRow('005930', '2', {
        name: 'canary-20261125',
        status: 'ENDED',
        boot_at: '09:01:09',
        end_at: '15:40:01',
        run_rc: 0,
      }),
      tree_id: 'cp3-order-path-canary',
    };
    render(<UnclosedStrip read={readOf(documentOf([strategy, canary]))} />);
    const links = screen.getAllByRole('link');
    expect(links.map((link) => link.getAttribute('href'))).toEqual([
      '#tos-symbol-cp3-setup-d-stock-005930',
      '#tos-symbol-cp3-order-path-canary',
    ]);
  });

  it('never counts a decision-only tenant — its leaves are null, not zero', () => {
    const decisionOnly: TosSymbolRow = {
      symbol: 'A05612',
      tree_id: 'cp3-setup-d-long',
      kind: 'futures',
      direction: 'LONG',
      decision_only: true,
      session: { name: 'long-20261125', status: 'ENDED', boot_at: '08:46:08', end_at: '15:50:01', run_rc: 0 },
      buy: { fills: null, quantity: null, last: null },
      sell: { fills: null, quantity: null, last: null },
      holding: { quantity: null, lots: null, basis: 'TOS_LEDGER_FIFO_OPEN_LOTS' },
      pnl: null,
      ticks: 409,
      error: null,
    };
    const { container } = render(<UnclosedStrip read={readOf(documentOf([decisionOnly]))} />);
    expect(container).toBeEmptyDOMElement();
  });

  it('says «n분 전 기준» when the document is not today’s', () => {
    // A stopped exporter leaves yesterday's band on screen; an old «unclosed»
    // is still unclosed, so the band stays — but it says which moment it
    // describes.
    render(
      <UnclosedStrip
        read={readOf(documentOf([unresolvedRow('005930')], '2026-11-24'), { ageSeconds: 25 * 60 })}
      />,
    );
    expect(screen.getByText('안 닫힌 것 1건')).toBeInTheDocument();
    expect(screen.getByText(/25분 전 기준/)).toBeInTheDocument();
  });

  it.each([
    { minutes: 90, label: '1시간 30분 전 기준' },
    { minutes: 2880, label: '2일 전 기준' },
  ])('words an old document as $label, not $minutes분 전', ({ minutes, label }) => {
    render(
      <UnclosedStrip
        read={readOf(documentOf([unresolvedRow('005930')], '2026-11-23'), {
          ageSeconds: minutes * 60,
        })}
      />,
    );
    expect(screen.getByText(`· ${label}`)).toBeInTheDocument();
    expect(screen.queryByText(new RegExp(`${minutes}분 전`))).not.toBeInTheDocument();
  });

  it('keeps the old document visible and names the failed refresh above it', () => {
    // React Query keeps the last good `data` when a refetch rejects. The read
    // therefore carries state=error AND the old document together; hiding the
    // band or trusting it without this line would both lose part of the truth.
    render(
      <UnclosedStrip
        read={readOf(documentOf([unresolvedRow('005930')], '2026-11-24'), {
          ageSeconds: 25 * 60,
          state: 'error',
        })}
      />,
    );
    expect(screen.getByRole('alert')).toHaveTextContent(
      '최신 조회 실패 — 아래는 25분 전 문서',
    );
    expect(screen.getByText('안 닫힌 것 1건')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: '005930 매수 1주 비체결 종료' })).toBeInTheDocument();
  });

  it('ages the retained document while refreshes keep failing', () => {
    // Both ends of the elapsed span are the SAME pinned instant: the band adds
    // `now - dataUpdatedAt` to the exported age, and reading the real clock at
    // each end let it drift between them — `shouldAdvanceTime` moves the fake
    // clock by the real time the render takes. 25분 + 2시간 = 2시간 25분 only
    // holds while that span is exactly two hours.
    vi.useFakeTimers({ shouldAdvanceTime: false });
    vi.setSystemTime(NOW);
    render(
      <UnclosedStrip
        read={readOf(documentOf([unresolvedRow('005930')], '2026-11-24'), {
          ageSeconds: 1500,
          state: 'error',
          dataUpdatedAt: NOW.getTime() - 2 * 60 * 60 * 1000,
        })}
      />,
    );
    expect(screen.getByRole('alert')).toHaveTextContent(
      '최신 조회 실패 — 아래는 2시간 25분 전 문서',
    );
    expect(screen.queryByText(/아래는 25분 전 문서/)).not.toBeInTheDocument();
  });

  it('says the last clean document had nothing open instead of leaving a blank list', () => {
    render(
      <UnclosedStrip
        read={readOf(documentOf([settledFlat('005930')]), {
          ageSeconds: 25 * 60,
          state: 'error',
        })}
      />,
    );
    expect(
      screen.getByText('마지막 문서(25분 전)에는 안 닫힌 것이 없었습니다'),
    ).toBeInTheDocument();
  });

  it('words a document less than a minute old as 1분 이내', () => {
    render(
      <UnclosedStrip
        read={readOf(documentOf([unresolvedRow('005930')]), {
          ageSeconds: 10,
          state: 'error',
        })}
      />,
    );
    expect(screen.getByRole('alert')).toHaveTextContent('아래는 1분 이내 문서');
  });

  it('says the basis time is unknown when a stale document carries no age', () => {
    render(
      <UnclosedStrip
        read={readOf(documentOf([unresolvedRow('005930')], '2026-11-24'), { ageSeconds: null })}
      />,
    );
    expect(screen.getByText(/기준 시각 알 수 없음/)).toBeInTheDocument();
  });

  it('carries no staleness note while the document is today’s', () => {
    render(<UnclosedStrip read={readOf(documentOf([unresolvedRow('005930')]))} />);
    expect(screen.queryByText(/전 기준/)).not.toBeInTheDocument();
  });

  it('moves the viewport to the symbol’s row when an item is followed', async () => {
    render(<UnclosedStrip read={readOf(documentOf([unresolvedRow('005930')]))} />);
    const link = screen.getByRole('link', { name: '005930 매수 1주 비체결 종료' });
    await userEvent.click(link);
    // The link is an ordinary same-page anchor, so the browser's own
    // navigation is the scroll mechanism — jsdom performs the hash change.
    expect(window.location.hash).toBe('#tos-symbol-cp3-setup-d-stock-005930');
  });
});
