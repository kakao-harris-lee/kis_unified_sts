"use client";

import { Fragment } from 'react';
import { AlertTriangle } from 'lucide-react';
import {
  isTodaysDocument,
  unclosedItems,
  type SessionPhase,
  type TosSymbolsDocument,
  type UnclosedItem,
} from '@/lib/dashboard/tosSymbols';
import { quantityLabel } from '@/lib/dashboard/tosMoney';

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

/**
 * «안 닫힌 것» — the band that exists only while the day left something open.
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
 * Each item is an ordinary anchor to that symbol's SymbolsPanel row — a real
 * link, so it works from the keyboard and announces as a link, and the row id
 * it points at comes from the same `symbolRowId` the panel renders with.
 *
 * A band drawn from a stale document still shows — an old «unclosed» is still
 * unclosed — but it says which moment it describes: the document's date is
 * judged against the viewer's KST today (the panel's own staleness rule), and
 * a stale band carries «n분 전 기준» from the response's age.
 *
 * Read-only, like everything on this page: the links move the viewport and
 * nothing else.
 */
export default function UnclosedStrip({
  document,
  ageSeconds,
}: {
  document: TosSymbolsDocument | null;
  ageSeconds: number | null;
}) {
  const items = unclosedItems(document);
  if (items.length === 0) return null;
  // The symbols panel's own staleness judgement: the document's date against
  // the viewer's KST today. `null` (the document names no date) is not today.
  const stale = isTodaysDocument(document) !== true;
  const staleText = stale
    ? ageSeconds != null
      ? `${Math.floor(ageSeconds / 60)}분 전 기준`
      : '기준 시각 알 수 없음'
    : null;

  return (
    <div className="min-w-0 rounded-xl border border-amber-300 bg-amber-50 px-4 py-3 text-amber-900 dark:border-amber-800 dark:bg-amber-950 dark:text-amber-100">
      <p className="flex flex-wrap items-center gap-x-1.5 gap-y-1 text-sm">
        <AlertTriangle aria-hidden="true" className="h-4 w-4 shrink-0" />
        <span className="font-semibold">안 닫힌 것 {items.length}건</span>
        {staleText && <span>· {staleText}</span>}
        <span aria-hidden="true">—</span>
        {items.map((item, index) => (
          <Fragment key={`${item.kind}-${item.rowId}-${index}`}>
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
    </div>
  );
}
