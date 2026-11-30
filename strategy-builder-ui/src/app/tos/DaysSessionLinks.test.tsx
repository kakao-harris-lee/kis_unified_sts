import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import DaysJournal from './DaysJournal';
import type { DaysRead, SessionsRead } from './queries';
import type { TosSessionEntry } from '@/lib/dashboard/tosBars';
import type { TosDaysTenant } from '@/lib/dashboard/tosDays';
import { cleanDay, oneTenantDocument, strategyTenant } from '@/test/tosDaysFixture';

const DATE = '2026-12-03';

function entry(overrides: Partial<TosSessionEntry> & { session: string }): TosSessionEntry {
  return {
    date: DATE,
    kind: 'stock',
    direction: null,
    instrument: '000660',
    run: 1,
    age_seconds: 60,
    ...overrides,
  };
}

function sessionsOf(sessions: TosSessionEntry[], failed = false): SessionsRead {
  return {
    response: { available: !failed, reason: failed ? 'offline' : null, sessions, truncated: false },
    sessions,
    truncated: false,
    failed,
  };
}

function readOf(tenant: TosDaysTenant): DaysRead {
  const document = oneTenantDocument(tenant);
  return {
    state: 'ready',
    document,
    response: { available: true, reason: null, age_seconds: 30, document },
    authError: false,
  };
}

function mount(
  sessions: SessionsRead,
  tenant: TosDaysTenant = strategyTenant({ days: [cleanDay(DATE)] }),
) {
  const onSelect = vi.fn();
  render(<DaysJournal read={readOf(tenant)} sessions={sessions} onSelect={onSelect} />);
  return onSelect;
}

afterEach(() => {
  window.location.hash = '';
});

describe('거래 일지 — 그 날의 봉 근거', () => {
  it('selects the only matching session and links to the bars evidence', async () => {
    const onSelect = mount(sessionsOf([entry({ session: 'stock-000660-r1-20261203' })]));
    const link = screen.getByRole('link', { name: '이 날의 봉 근거 보기' });
    expect(link).toHaveAttribute('href', '#tos-bars-evidence');
    await userEvent.click(link);
    expect(onSelect).toHaveBeenCalledWith('stock-000660-r1-20261203');
  });

  it('selects the later restart and says 2개 중 2번째', async () => {
    const onSelect = mount(
      sessionsOf([
        entry({ session: 'stock-000660-r1-20261203', run: 1 }),
        entry({ session: 'stock-000660-r2-20261203', run: 2 }),
      ]),
    );
    expect(screen.getByText('2개 중 2번째')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('link', { name: '이 날의 봉 근거 보기' }));
    expect(onSelect).toHaveBeenCalledWith('stock-000660-r2-20261203');
  });

  it('links a canary day to the legacy 005930 session', async () => {
    const tenant = strategyTenant({
      tenant: 'cp3-order-path-canary',
      label: '주문 경로 카나리아',
      symbol: '005930',
      role: 'canary',
      days: [cleanDay(DATE)],
    });
    const onSelect = mount(
      sessionsOf([entry({ session: 'stock-r1-20261203', instrument: null })]),
      tenant,
    );
    await userEvent.click(screen.getByText('주문 경로 카나리아'));
    await userEvent.click(screen.getByRole('link', { name: '이 날의 봉 근거 보기' }));
    expect(onSelect).toHaveBeenCalledWith('stock-r1-20261203');
  });

  it.each([
    { symbol: '000660', session: 'stock-000660-r1-20261203' },
    { symbol: '005930', session: 'stock-r1-20261203' },
  ])('keeps legacy 005930 and per-symbol $symbol sessions apart', async ({ symbol, session }) => {
    const onSelect = mount(
      sessionsOf([
        entry({ session: 'stock-r1-20261203', instrument: null }),
        entry({ session: 'stock-000660-r1-20261203', instrument: '000660' }),
      ]),
      strategyTenant({ symbol, days: [cleanDay(DATE)] }),
    );
    await userEvent.click(screen.getByRole('link', { name: '이 날의 봉 근거 보기' }));
    expect(onSelect).toHaveBeenCalledWith(session);
  });

  it('keeps a long signal-only tenant away from the same day’s short session', async () => {
    const tenant = strategyTenant({
      tenant: 'cp3-setup-d-long',
      label: '코스피200 미니 LONG',
      role: 'signal_only',
      days: [cleanDay(DATE)],
    });
    const onSelect = mount(
      sessionsOf([
        entry({ session: 'long-20261203', kind: 'futures', direction: 'LONG', instrument: null, run: null }),
        entry({ session: 'short-20261203', kind: 'futures', direction: 'SHORT', instrument: null, run: null }),
      ]),
      tenant,
    );
    await userEvent.click(screen.getByText('코스피200 미니 LONG'));
    await userEvent.click(screen.getByRole('link', { name: '이 날의 봉 근거 보기' }));
    expect(onSelect).toHaveBeenCalledWith('long-20261203');
    expect(onSelect).not.toHaveBeenCalledWith('short-20261203');
  });

  it('draws no link when that tenant and day have no exported session', () => {
    mount(sessionsOf([]));
    expect(screen.queryByRole('link', { name: '이 날의 봉 근거 보기' })).not.toBeInTheDocument();
    expect(screen.getByRole('table')).toHaveTextContent('12-03');
  });

  it('draws no link from a retained list after the sessions query failed', () => {
    mount(sessionsOf([entry({ session: 'stock-000660-r1-20261203' })], true));
    expect(screen.queryByRole('link', { name: '이 날의 봉 근거 보기' })).not.toBeInTheDocument();
    expect(screen.getByRole('table')).toHaveTextContent('12-03');
  });
});
