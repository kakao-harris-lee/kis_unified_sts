import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import DaysJournal from './DaysJournal';
import type { DaysRead, SessionsRead } from './queries';
import type { TosSessionEntry } from '@/lib/dashboard/tosBars';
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

function readOf(): DaysRead {
  const document = oneTenantDocument(strategyTenant({ days: [cleanDay(DATE)] }));
  return {
    state: 'ready',
    document,
    response: { available: true, reason: null, age_seconds: 30, document },
    authError: false,
  };
}

function mount(sessions: SessionsRead) {
  const onSelect = vi.fn();
  render(<DaysJournal read={readOf()} sessions={sessions} onSelect={onSelect} />);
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
