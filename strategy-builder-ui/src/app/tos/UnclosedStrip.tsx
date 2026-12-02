"use client";

import { Fragment, useEffect, useState } from 'react';
import { AlertTriangle, CircleHelp } from 'lucide-react';
import config from '@/config/tos-control-plane.json';
import {
  isTodaysDocument,
  unclosedItems,
  type SessionPhase,
  type UnclosedItem,
} from '@/lib/dashboard/tosSymbols';
import { quantityLabel } from '@/lib/dashboard/tosMoney';
import {
  isWarningStopVerdict,
  stopVerdictLabel,
  type TosDaysDay,
  type TosDaysDocument,
} from '@/lib/dashboard/tosDays';
import { ageLabel } from './marks';
import type { DaysRead, SymbolsRead } from './queries';

/**
 * Why a held quantity is unclosed, per session phase — the parenthetical in
 * each holding item. `running` is absent on purpose: a holding inside a live
 * session is normal and never reaches this band.
 */
const HOLDING_PHASE_NOTES: Record<Exclude<SessionPhase, 'running'>, string> = {
  settled: '세션 종료 뒤',
  none: '오늘 세션 없음',
  unknown: '세션 확인 필요',
};

function sideWord(side: string | null): string {
  if (side === 'BUY') return '매수';
  if (side === 'SELL') return '매도';
  return side ?? '방향 모름';
}

/** One item as a sentence fragment, worded the way the panel's own cells are. */
function itemText(item: UnclosedItem): string {
  if (item.kind === 'holding') {
    return `보유 ${quantityLabel(item.quantity, '주')}(${HOLDING_PHASE_NOTES[item.phase]})`;
  }
  return `${sideWord(item.side)} ${quantityLabel(item.quantity, '주')} ${item.statusLabel ?? '상태 모름'}`;
}

/** The hue and frame both shapes of the band share. */
const BAND_CLASS =
  'min-w-0 rounded-xl border border-amber-300 bg-amber-50 px-4 py-3 text-amber-900 dark:border-amber-800 dark:bg-amber-950 dark:text-amber-100';

interface StopWarning {
  key: string;
  tenant: string;
  date: string;
  verdict: string;
  ruleIds: string;
}

function latestStopWarnings(document: TosDaysDocument | null | undefined): StopWarning[] {
  return (document?.tenants ?? []).flatMap((tenant, index) => {
    const latest = (tenant.days ?? []).reduce<TosDaysDay | null>((current, day) => {
      if (day.date == null || (day.boot !== 'ok' && day.boot !== 'refused')) return current;
      return current?.date == null || day.date > current.date ? day : current;
    }, null);
    const stop = latest?.stop_execution;
    if (!latest || latest.date == null || !stop || !isWarningStopVerdict(stop.verdict)) return [];
    const ruleIds = [
      ...new Set(
        (stop.firings ?? [])
          .map((firing) => firing.rule_id)
          .filter((ruleId): ruleId is string => ruleId != null),
      ),
    ];
    return [{
      key: `${index}-${tenant.tenant ?? 'unknown'}`,
      tenant: tenant.tenant ?? 'tenant 모름',
      date: latest.date,
      verdict: stopVerdictLabel(stop.verdict),
      ruleIds: ruleIds.length > 0 ? ruleIds.join(' · ') : '모름',
    }];
  });
}

function StopWarningLines({
  warnings,
  separated = false,
}: {
  warnings: StopWarning[];
  separated?: boolean;
}) {
  return warnings.map((warning, index) => (
    <p
      key={warning.key}
      className={`${separated || index > 0 ? 'mt-2 ' : ''}flex flex-wrap items-center gap-x-1.5 gap-y-1 text-sm`}
    >
      <AlertTriangle aria-hidden="true" className="h-4 w-4 shrink-0" />
      <span className="font-semibold">손절 집행 경고</span>
      <span aria-hidden="true">—</span>
      <span>{`${warning.tenant} · ${warning.date} · ${warning.verdict} · 발화 규칙 ${warning.ruleIds}`}</span>
    </p>
  ));
}

/**
 * «안 닫힌 것» — the band that exists only while the day left something open,
 * or while the page cannot tell whether it did.
 *
 * It sits directly under the status strip and renders NOTHING when every
 * position is closed and every order is accounted for: there is no «이상 없음»
 * band, because a page that says "fine" on every ordinary day teaches the
 * operator to stop reading it. The two things it counts come from the symbols
 * document already on the page — no new read model:
 *
 * * a holding whose session is no longer running (a live session holding is
 *   the strategy working, not a warning), and
 * * every unresolved order attempt, one item each.
 *
 * **A document it could not read is NOT an empty day.** Silence from a failed
 * read looks exactly like silence from a clean close, which is the one way
 * this band could mislead, so a read that landed with no usable document says
 * so in a line of its own. Only the first load is quiet: there is nothing yet
 * to be wrong about.
 *
 * The journal read adds one line per tenant when its latest finished day's stop
 * execution verdict is explicitly unsuccessful. Only `ok` and `refused` rows
 * count as finished: a later `running` or `not_run` row does not hide the last
 * completed session's finding. Other verdicts, missing finished days, and an
 * unread journal add nothing; «판정 없음» is not itself a warning.
 *
 * Each item is an ordinary anchor to that symbol's SymbolsPanel row — a real
 * link, so it works from the keyboard and announces as a link, and the row id
 * it points at comes from the same `symbolRowId` the panel renders with.
 *
 * A band drawn from a stale document still shows — an old «unclosed» is still
 * unclosed — but it says which moment it describes: the document's date is
 * judged against the viewer's KST today (the panel's own staleness rule), and
 * a stale band carries the response's age plus the elapsed time since that
 * response arrived, through the shared `ageLabel`. That same judgement is why a
 * stale `RUNNING` row counts as «세션 확인 필요» rather
 * than being trusted to still be running (see `unclosedItems`).
 *
 * Read-only, like everything on this page: the links move the viewport and
 * nothing else.
 */
export default function UnclosedStrip({ read, days }: { read: SymbolsRead; days?: DaysRead }) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), config.clockTickMs);
    return () => window.clearInterval(timer);
  }, []);
  const { state, document, response, dataUpdatedAt } = read;
  const stopWarnings = latestStopWarnings(days?.document);
  if (!document) {
    // Nothing has come back yet: an «확인 불가» line on first paint would flash
    // a warning on every page load.
    if (state === 'loading' && stopWarnings.length === 0) return null;
    return (
      <div className={BAND_CLASS}>
        {state !== 'loading' && (
          <p className="flex flex-wrap items-center gap-x-1.5 gap-y-1 text-sm">
            <CircleHelp aria-hidden="true" className="h-4 w-4 shrink-0" />
            <span className="font-semibold">안 닫힌 것 확인 불가</span>
            <span aria-hidden="true">—</span>
            <span>
              거래 현황을 읽지 못했습니다. 아래 「거래 현황」 구역의 사유를 보세요 — 안 닫힌
              것이 없다는 뜻이 아닙니다.
            </span>
          </p>
        )}
        <StopWarningLines warnings={stopWarnings} separated={state !== 'loading'} />
      </div>
    );
  }

  const items = unclosedItems(document);
  if (items.length === 0 && stopWarnings.length === 0 && state !== 'error') return null;
  // The symbols panel's own staleness judgement: the document's date against
  // the viewer's KST today. `null` (the document names no date) is not today.
  const exportedAgeSeconds = response?.age_seconds ?? null;
  const ageSeconds =
    exportedAgeSeconds != null
      ? exportedAgeSeconds + Math.max(0, (now - dataUpdatedAt) / 1000)
      : null;
  const ageText =
    ageSeconds != null
      ? ageSeconds < 60
        ? '1분 이내'
        : ageLabel(ageSeconds).split(' ').slice(0, -1).join(' ')
      : null;
  const stale = isTodaysDocument(document) !== true;
  const staleText = stale
    ? ageText != null
      ? `${ageText} 기준`
      : '기준 시각 알 수 없음'
    : null;

  return (
    <div className={BAND_CLASS}>
      {state === 'error' && (
        <p role="alert" className="mb-2 text-sm font-semibold">
          최신 조회 실패 — 아래는 {ageText != null ? `${ageText} 문서` : '기준 시각을 알 수 없는 문서'}
        </p>
      )}
      {items.length > 0 ? (
        <p className="flex flex-wrap items-center gap-x-1.5 gap-y-1 text-sm">
          <AlertTriangle aria-hidden="true" className="h-4 w-4 shrink-0" />
          <span className="font-semibold">안 닫힌 것 {items.length}건</span>
          {staleText && <span>· {staleText}</span>}
          <span aria-hidden="true">—</span>
          {items.map((item, index) => (
            <Fragment key={`${index}-${item.kind}-${item.rowId}`}>
              {index > 0 && <span aria-hidden="true">·</span>}
              <a
                href={`#${item.rowId}`}
                className="inline-flex min-h-11 items-center break-words rounded-sm font-medium underline decoration-dotted underline-offset-2 outline-none hover:decoration-solid focus-visible:ring-2 focus-visible:ring-amber-600 sm:min-h-0 dark:focus-visible:ring-amber-300"
              >
                {item.symbol} {itemText(item)}
              </a>
            </Fragment>
          ))}
        </p>
      ) : state === 'error' ? (
        <p className="text-sm">
          마지막 문서({ageText ?? '기준 시각 알 수 없음'})에는 안 닫힌 것이 없었습니다
        </p>
      ) : null}
      <StopWarningLines warnings={stopWarnings} separated={state === 'error' || items.length > 0} />
    </div>
  );
}
