"use client";

import type { NoEntryReason } from '@/lib/dashboard/tosDecision';
import Term from './Term';

/**
 * 이/가 after a phrase that ends in a dynamic value, by the last syllable's
 * batchim. Digits are read in Korean — 영·일·삼·육·칠·팔 close with a batchim,
 * 이·사·오·구 do not — and anything else defaults to 이, the safer reading for
 * the Latin and numeric tails a threshold leaves.
 */
function subjectParticle(text: string): '이' | '가' {
  const last = [...text.trimEnd()].pop() ?? '';
  const code = last.charCodeAt(0);
  if (code >= 0xac00 && code <= 0xd7a3) return (code - 0xac00) % 28 === 0 ? '가' : '이';
  if (['0', '1', '3', '6', '7', '8'].includes(last)) return '이';
  if (last >= '0' && last <= '9') return '가';
  return '이';
}

/**
 * «오늘 왜 거래가 없었나» in one sentence — only on a day with no entry.
 *
 * The caller computes the reason with `noEntryReason` and renders nothing when
 * it is null, so a day that DID enter never carries the sentence. While the
 * session is still running every count is «지금까지»: the same bars may yet
 * produce an entry, and a sentence without it would read as the day's verdict.
 *
 * Two facts stay separate, exactly as the timeline keeps them: a condition
 * that was rarely true (the strategy saw no signal) and a condition that held
 * but was stopped at the order stage (the kernel refused). The second points
 * at the event log rather than explaining itself here — the gate's own
 * sentence lives there.
 *
 * «오늘» is the default and not an assumption the caller may skip: a caller
 * whose document describes an earlier day passes that day's label instead, so
 * a stopped exporter's rows cannot read as today's trading.
 */
export default function NoEntryNote({
  reason,
  running = false,
  dayLabel = '오늘',
  className,
}: {
  reason: NoEntryReason | null;
  /** The session is still running, so every count is «지금까지». */
  running?: boolean;
  /** Which day this sentence is about. «오늘» only when it really is. */
  dayLabel?: string;
  className?: string;
}) {
  if (!reason) return null;
  const { narrowest, blockedBars, conditionCount } = reason;
  return (
    <p className={className ?? 'text-sm text-slate-600 dark:text-slate-300'}>
      {dayLabel} {running ? '지금까지 ' : ''}진입 0
      {narrowest && (
        <>
          {' '}
          — 진입 조건 {conditionCount}개 중 <Term name={narrowest.termKey}>{narrowest.short}</Term>
          {subjectParticle(narrowest.short)} {narrowest.bars}봉 중 {narrowest.trueBars}봉만
          참이었습니다(가장 좁은 조건)
        </>
      )}
      {blockedBars > 0 && (
        <>
          {narrowest ? '. ' : ' — '}조건은 {blockedBars}봉에서 맞았으나 주문 단계에서 막혔습니다 —
          사건 기록을 보세요
        </>
      )}
    </p>
  );
}
