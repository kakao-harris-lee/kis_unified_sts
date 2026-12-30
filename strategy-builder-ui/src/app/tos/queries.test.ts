import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, renderHook, waitFor } from '@testing-library/react';
import { createElement, type ReactNode } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { barsQueryOptions, isLiveSession, SESSIONS_KEY, useSessionsList } from './queries';
import { tosBarsApi, type TosSessionEntry, type TosSessionsResponse } from '@/lib/dashboard/tosBars';
import type { TosSymbolRow } from '@/lib/dashboard/tosSymbols';
import config from '@/config/tos-control-plane.json';

function entry(overrides: Partial<TosSessionEntry> = {}): TosSessionEntry {
  return {
    session: 'stock-r1-20261125',
    date: '2026-11-25',
    kind: 'stock',
    direction: null,
    instrument: null,
    run: 1,
    age_seconds: 60,
    ...overrides,
  };
}

function row(status: string | null): TosSymbolRow {
  return {
    symbol: '005930',
    session: { name: 'stock-r1-20261125', status, boot_at: '09:01:09', end_at: null, run_rc: null },
  };
}

let client: QueryClient;

beforeEach(() => {
  client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } });
  vi.useFakeTimers({ shouldAdvanceTime: true });
  vi.setSystemTime(new Date('2026-11-25T02:00:00Z')); // 11:00 KST
});
afterEach(() => {
  client.clear();
  vi.restoreAllMocks();
  vi.useRealTimers();
});

function listing(): TosSessionsResponse {
  return { available: true, reason: null, truncated: false, sessions: [entry()] };
}

function renderSessionsList() {
  return renderHook(() => useSessionsList(), {
    wrapper: ({ children }: { children: ReactNode }) =>
      createElement(QueryClientProvider, { client }, children),
  });
}

describe('세션 목록 조회', () => {
  it('keeps a never-successful read failed while the next interval refetch is pending', async () => {
    let rejectFirst!: (reason: Error) => void;
    const listSessions = vi.spyOn(tosBarsApi, 'listSessions').mockImplementationOnce(
      () =>
        new Promise<TosSessionsResponse>((_resolve, reject) => {
          rejectFirst = reject;
        }),
    );
    const { result } = renderSessionsList();
    expect(client.getQueryState(SESSIONS_KEY)?.status).toBe('pending');
    expect(result.current.failed).toBe(false);
    expect(result.current.response).toBeUndefined();

    await act(async () => {
      rejectFirst(new Error('offline'));
    });
    await waitFor(() => expect(result.current.failed).toBe(true));
    expect(client.getQueryState(SESSIONS_KEY)?.status).toBe('error');

    let resolveSecond!: (response: TosSessionsResponse) => void;
    listSessions.mockImplementationOnce(
      () =>
        new Promise<TosSessionsResponse>((resolve) => {
          resolveSecond = resolve;
        }),
    );
    await act(async () => {
      await vi.advanceTimersByTimeAsync(config.pollIntervalMs);
    });

    expect(listSessions).toHaveBeenCalledTimes(2);
    expect(client.getQueryState(SESSIONS_KEY)).toMatchObject({
      status: 'pending',
      error: null,
      errorUpdateCount: 1,
    });
    expect(result.current.failed).toBe(true);

    const response = listing();
    await act(async () => {
      resolveSecond(response);
    });
    await waitFor(() => expect(result.current.response).toEqual(response));
    expect(client.getQueryState(SESSIONS_KEY)?.status).toBe('success');
    expect(result.current.failed).toBe(false);
  });

  it.each([
    {
      outcome: 'a failed request',
      firstResponse: () => Promise.reject(new Error('offline')),
    },
    {
      outcome: 'an unavailable listing',
      firstResponse: () =>
        Promise.resolve<TosSessionsResponse>({
          available: false,
          reason: 'directory_missing',
          truncated: false,
          sessions: [],
        }),
    },
  ])('recovers on the next configured interval after $outcome', async ({ firstResponse }) => {
    const listSessions = vi.spyOn(tosBarsApi, 'listSessions').mockImplementationOnce(firstResponse);
    const { result } = renderSessionsList();
    await waitFor(() => expect(result.current.failed).toBe(true));

    let resolveSecond!: (response: TosSessionsResponse) => void;
    listSessions.mockImplementationOnce(
      () =>
        new Promise<TosSessionsResponse>((resolve) => {
          resolveSecond = resolve;
        }),
    );
    await act(async () => {
      await vi.advanceTimersByTimeAsync(config.pollIntervalMs);
    });

    expect(listSessions).toHaveBeenCalledTimes(2);

    const response = listing();
    await act(async () => {
      resolveSecond(response);
    });
    await waitFor(() => expect(result.current.response).toEqual(response));
    expect(result.current.failed).toBe(false);
    expect(result.current.sessions).toEqual(response.sessions);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(config.pollIntervalMs * 2);
    });
    expect(listSessions).toHaveBeenCalledTimes(2);
  });

  it('does not refetch a successful listing when the interval elapses', async () => {
    const listSessions = vi.spyOn(tosBarsApi, 'listSessions').mockResolvedValue(listing());
    const { result } = renderSessionsList();
    await waitFor(() => expect(result.current.response?.available).toBe(true));
    expect(listSessions).toHaveBeenCalledTimes(1);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(config.pollIntervalMs * 2);
    });
    expect(listSessions).toHaveBeenCalledTimes(1);
  });
});

describe('장중 갱신 대상인가', () => {
  it('polls today’s session while nothing says it has settled', () => {
    expect(isLiveSession(entry(), row('RUNNING'))).toBe(true);
    // No row yet: «the per-symbol export has not seen it» is not «it is over».
    expect(isLiveSession(entry(), null)).toBe(true);
  });

  it('stops the moment the row reports the session ended', () => {
    expect(isLiveSession(entry(), row('ENDED'))).toBe(false);
  });

  it('never polls another day’s session, however its row reads', () => {
    // Yesterday's document is final; polling it would re-read a megabyte a
    // minute for a file that cannot change.
    expect(isLiveSession(entry({ date: '2026-11-24' }), row('RUNNING'))).toBe(false);
    expect(isLiveSession(entry({ date: null }), row('RUNNING'))).toBe(false);
    expect(isLiveSession(null, row('RUNNING'))).toBe(false);
  });

  it('judges the day in KST, not in the viewer’s timezone', () => {
    // 2026-11-25 23:30 UTC is already the 26th in Seoul.
    const lateUtc = new Date('2026-11-25T23:30:00Z');
    expect(isLiveSession(entry(), row('RUNNING'), lateUtc)).toBe(false);
  });

  it('polls only when the caller says to, and at the configured interval', () => {
    expect(barsQueryOptions('stock-r1-20261125').refetchInterval).toBe(false);
    expect(barsQueryOptions('stock-r1-20261125', config.barsRefetchMs).refetchInterval).toBe(
      config.barsRefetchMs,
    );
  });
});
