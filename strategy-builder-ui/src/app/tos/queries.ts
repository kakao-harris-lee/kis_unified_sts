"use client";

import { useQuery, type UseQueryOptions, type UseQueryResult } from '@tanstack/react-query';
import { isAxiosError } from 'axios';
import config from '@/config/tos-control-plane.json';
import {
  barsState,
  isAcceptedBarsDocument,
  tosBarsApi,
  type BarsState,
  type TosBarsDocument,
  type TosBarsResponse,
  type TosSessionEntry,
  type TosSessionsResponse,
} from '@/lib/dashboard/tosBars';
import {
  isAcceptedDaysDocument,
  daysState,
  tosDaysApi,
  type DaysState,
  type TosDaysDocument,
  type TosDaysResponse,
} from '@/lib/dashboard/tosDays';
import {
  isAcceptedStatusDocument,
  statusState,
  tosStatusApi,
  type StatusState,
  type TosStatusDocument,
  type TosStatusResponse,
} from '@/lib/dashboard/tosStatus';
import {
  isAcceptedSymbolsDocument,
  kstToday,
  sessionPhase,
  symbolsState,
  tosSymbolsApi,
  type SymbolsState,
  type TosSymbolRow,
  type TosSymbolsDocument,
  type TosSymbolsResponse,
} from '@/lib/dashboard/tosSymbols';

// The six read models of /tos behind one key per model.
//
// They are separate reads with separate freshness stories — the projection is
// polled, the symbols document is written at session end, the days journal
// after the close, a bars document once per session — so each keeps its own
// banner and never inherits another's absence. What this module centralises is
// only the key and the acceptance step, because two components asking for the
// same document with different keys would fetch a megabyte twice, and two
// components disagreeing about whether a document is usable would render half
// a page over it.

export const PROJECTION_KEY = ['tos-operator-projection'] as const;
export const STATUS_KEY = ['tos-status-board'] as const;
export const SYMBOLS_KEY = ['tos-symbols-today'] as const;
export const DAYS_KEY = ['tos-days-journal'] as const;
export const SESSIONS_KEY = ['tos-sessions'] as const;

/** The key a bars document is cached under. Shared by every reader of it. */
export function barsKey(session: string) {
  return ['tos-session-bars', session] as const;
}

/**
 * The options every bars reader must pass, so the cards and the panels below
 * them share one fetch per session rather than one each.
 */
export function barsQueryOptions(
  session: string,
  refetchMs?: number,
): UseQueryOptions<TosBarsResponse> & { queryKey: readonly unknown[] } {
  return {
    queryKey: barsKey(session),
    queryFn: () => tosBarsApi.getBars(session),
    retry: false,
    // A finished session's bars document never changes again, so re-reading a
    // megabyte because a component remounted would cost the operator a
    // visible stall for nothing.
    staleTime: config.pollIntervalMs * 4,
    // A session still running is the exception: the host rewrites its document
    // on the intraday cron, so the panel polls — but only then, and only this
    // one session, because each poll is about a megabyte.
    refetchInterval: refetchMs ?? false,
  };
}

/**
 * Whether this session's document can still change.
 *
 * Two conditions, and both have to hold: the session is today's (yesterday's
 * document is final whatever its row says), and nothing says it has settled.
 * A row that reports ENDED stops the polling immediately rather than at
 * midnight; no row at all leaves today's session polling, because «the
 * per-symbol export has not seen it yet» is not «it is over».
 */
export function isLiveSession(
  entry: TosSessionEntry | null | undefined,
  row: TosSymbolRow | null | undefined,
  now: Date = new Date(),
): boolean {
  if (!entry?.date) return false;
  if (entry.date !== kstToday(now)) return false;
  return sessionPhase(row?.session) !== 'settled';
}

function queryConnectionFailed(
  query: Pick<UseQueryResult, 'dataUpdatedAt' | 'errorUpdateCount' | 'fetchStatus' | 'isError'>,
): boolean {
  // Without data, a refetch resets status/error but retains the accumulated error count.
  return (
    query.isError ||
    query.fetchStatus === 'paused' ||
    (query.dataUpdatedAt === 0 && query.errorUpdateCount > 0)
  );
}

function authFailed(error: unknown): boolean {
  const status = isAxiosError(error) ? error.response?.status : undefined;
  return status === 401 || status === 403;
}

export interface BarsRead {
  state: BarsState;
  document: TosBarsDocument | null;
  response: TosBarsResponse | undefined;
  authError: boolean;
  isFetching: boolean;
}

/** One session's per-bar document, already judged acceptable or not. */
export function useBarsDocument(session: string, refetchMs?: number): BarsRead {
  const query = useQuery(barsQueryOptions(session, refetchMs));
  const response = query.data;
  const state = barsState(response, queryConnectionFailed(query));
  return {
    state,
    // The same acceptance predicate the banner uses — see isAcceptedBarsDocument.
    document: response?.available && isAcceptedBarsDocument(response.document) ? response.document : null,
    response,
    authError: authFailed(query.error),
    isFetching: query.isFetching,
  };
}

export interface SymbolsRead {
  state: SymbolsState;
  document: TosSymbolsDocument | null;
  response: TosSymbolsResponse | undefined;
  authError: boolean;
  dataUpdatedAt: number;
}

/** Today's per-symbol operator rows. */
export function useSymbolsDocument(): SymbolsRead {
  const query = useQuery({
    queryKey: SYMBOLS_KEY,
    queryFn: tosSymbolsApi.getSymbolsToday,
    refetchInterval: config.pollIntervalMs,
    retry: false,
  });
  const response = query.data;
  return {
    state: symbolsState(response, queryConnectionFailed(query)),
    document: response?.available && isAcceptedSymbolsDocument(response.document) ? response.document : null,
    response,
    authError: authFailed(query.error),
    dataUpdatedAt: query.dataUpdatedAt,
  };
}

export interface DaysRead {
  state: DaysState;
  document: TosDaysDocument | null;
  response: TosDaysResponse | undefined;
  authError: boolean;
}

/**
 * The multi-day trading journal.
 *
 * Polled on the same interval as the symbols document: the journal is written
 * once after the close, so most polls change nothing, but the evening it
 * lands the operator should not have to reload the page to see it.
 */
export function useDaysDocument(): DaysRead {
  const query = useQuery({
    queryKey: DAYS_KEY,
    queryFn: tosDaysApi.getDays,
    refetchInterval: config.pollIntervalMs,
    retry: false,
  });
  const response = query.data;
  return {
    state: daysState(response, queryConnectionFailed(query)),
    // The same acceptance predicate the banner uses — see isAcceptedDaysDocument.
    document: response?.available && isAcceptedDaysDocument(response.document) ? response.document : null,
    response,
    authError: authFailed(query.error),
  };
}

export interface StatusRead {
  state: StatusState;
  document: TosStatusDocument | null;
  response: TosStatusResponse | undefined;
  authError: boolean;
}

/**
 * The one-page status board: what `sts tos status` judged, as a document.
 *
 * Polled on the same interval as the projection, because it is the answer to
 * «지금 괜찮은가» and it is small — the exporter writes it beside the symbols
 * document, so a board that stops being rewritten is itself the signal the
 * strip reports (its date, against the viewer's KST today).
 */
export function useStatusDocument(): StatusRead {
  const query = useQuery({
    queryKey: STATUS_KEY,
    queryFn: tosStatusApi.getStatus,
    refetchInterval: config.pollIntervalMs,
    retry: false,
  });
  const response = query.data;
  return {
    state: statusState(response, queryConnectionFailed(query)),
    // The same acceptance predicate the banner uses — see isAcceptedStatusDocument.
    document: response?.available && isAcceptedStatusDocument(response.document) ? response.document : null,
    response,
    authError: authFailed(query.error),
  };
}

export interface SessionsRead {
  response: TosSessionsResponse | undefined;
  /** `available` AND a real array — a body that lost its key must not throw. */
  sessions: TosSessionsResponse['sessions'];
  truncated: boolean;
  failed: boolean;
}

/** The exported sessions, newest first, as the route ordered them. */
export function useSessionsList(): SessionsRead {
  const query = useQuery({
    queryKey: SESSIONS_KEY,
    queryFn: tosBarsApi.listSessions,
    retry: false,
    refetchInterval: (query) =>
      query.state.status === 'error' || query.state.data?.available === false
        ? config.pollIntervalMs
        : false,
  });
  const response = query.data;
  const sessions = response?.available && Array.isArray(response.sessions) ? response.sessions : [];
  return {
    response,
    sessions,
    truncated: response?.truncated === true,
    failed: queryConnectionFailed(query) || response?.available === false,
  };
}
