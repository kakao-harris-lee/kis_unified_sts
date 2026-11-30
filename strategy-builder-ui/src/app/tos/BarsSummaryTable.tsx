"use client";

import type { TosBarsSummary } from '@/lib/dashboard/tosBars';
import { glossaryLabel, haltPairLabel } from '@/lib/dashboard/tosGlossary';
import Term from './Term';
import { RESPONSIVE_CELL_CLASS } from './responsive';

interface BarsSummaryTableProps {
  summary: TosBarsSummary;
}

function count(value: number | null | undefined): string {
  return value == null ? '알 수 없음' : String(value);
}

function pct(value: number | null | undefined): string {
  return value == null ? '알 수 없음' : `${value.toFixed(1)}%`;
}

function tally(values: Record<string, number> | null | undefined): string {
  if (values == null) return '알 수 없음';
  const entries = Object.entries(values);
  return entries.length ? entries.map(([key, n]) => `${key} ${n}`).join(' · ') : '없음';
}

/**
 * The same tally, with each raw code paired with its plain-Korean name.
 *
 * The code stays because it is what `sts tos inspect` prints; the name is what
 * makes the row readable without that command at hand.
 */
function namedTally(values: Record<string, number> | null | undefined): string {
  if (values == null) return '알 수 없음';
  const entries = Object.entries(values);
  if (!entries.length) return '없음';
  return entries
    .map(([key, n]) => {
      const [reason, step] = key.split('@');
      const named = key.includes('@') ? haltPairLabel(reason, step) : glossaryLabel(key);
      return named === key ? `${key} ${n}` : `${named}(${key}) ${n}`;
    })
    .join(' · ');
}

/**
 * Which comparison blocked which rule, how often — the roadmap §P1 question.
 *
 * The denominator is the COUNTED bars, not every rendered bar: a withheld bar
 * was never judged and a journal-substituted bar was judged on stand-in inputs,
 * so neither can carry a claim about what blocked a rule. The populations line
 * states all three so the exclusions are visible rather than merely absent.
 */
export default function BarsSummaryTable({ summary }: BarsSummaryTableProps) {
  return (
    <div className="min-w-0 space-y-3">
      <p className="text-sm text-slate-600 dark:text-slate-300">
        전체 {count(summary.bars)}봉 · 분모 <Term name="counted_bars">{count(summary.counted_bars)}봉</Term>
        {'(엔진 값 기준) · '}보류 {count(summary.withheld_bars)}봉 · journal 대체{' '}
        {count(summary.substituted_bars)}봉
      </p>
      <dl className="grid gap-x-6 gap-y-1 text-sm sm:grid-cols-2">
        <div className="flex min-w-0 flex-wrap justify-between gap-2">
          <dt className="text-slate-500 dark:text-slate-400">엔진 값 ≠ journal</dt>
          <dd className="min-w-0 break-words text-right">
            {count(summary.view_diff_bars)}봉 · {tally(summary.view_diff_fields)}
          </dd>
        </div>
        <div className="flex min-w-0 flex-wrap justify-between gap-2">
          <dt className="text-slate-500 dark:text-slate-400">결정 ≠ 엔진 결과</dt>
          <dd className="min-w-0 break-words text-right">
            {count(summary.disagreement_bars)}봉 · 비교 불가 {count(summary.not_comparable_bars)}봉
          </dd>
        </div>
        <div className="flex min-w-0 flex-wrap justify-between gap-2">
          <dt className="text-slate-500 dark:text-slate-400">결정</dt>
          <dd className="min-w-0 break-words text-right">{namedTally(summary.decisions)}</dd>
        </div>
        <div className="flex min-w-0 flex-wrap justify-between gap-2">
          <dt className="text-slate-500 dark:text-slate-400">증거 결과</dt>
          <dd className="min-w-0 break-words text-right">{namedTally(summary.evidence_outcomes)}</dd>
        </div>
        <div className="flex min-w-0 flex-wrap justify-between gap-2">
          <dt className="text-slate-500 dark:text-slate-400">증거 정지</dt>
          <dd className="min-w-0 break-words text-right">{namedTally(summary.evidence_halts)}</dd>
        </div>
        <div className="flex min-w-0 flex-wrap justify-between gap-2">
          <dt className="text-slate-500 dark:text-slate-400">조인 실패</dt>
          <dd className="min-w-0 break-words text-right">{tally(summary.unjoined)}</dd>
        </div>
      </dl>
      <div className="min-w-0 lg:overflow-x-auto">
        <table role="table" className="block w-full min-w-0 text-left text-sm lg:table">
          <caption className="sr-only">규칙별·비교식별 거짓 비율</caption>
          <thead role="rowgroup" className="hidden text-xs uppercase text-slate-500 lg:table-header-group dark:text-slate-400">
            <tr role="row">
              <th role="columnheader" scope="col" className="py-2 pr-3">규칙 / 비교식</th>
              <th role="columnheader" scope="col" className="py-2 pr-3 text-right">발화 / 거짓</th>
              <th role="columnheader" scope="col" className="py-2 pr-3 text-right">분모</th>
              <th role="columnheader" scope="col" className="py-2 text-right">비율</th>
            </tr>
          </thead>
          <tbody role="rowgroup" className="block space-y-3 lg:table-row-group lg:space-y-0">
            {(summary.rules ?? []).map((rule, ruleIndex) => [
              <tr
                role="row"
                key={`rule-${ruleIndex}`}
                className="block rounded-lg border border-slate-200 px-3 py-1 font-medium lg:table-row lg:rounded-none lg:border-0 lg:border-t lg:px-0 lg:py-0 dark:border-slate-800"
              >
                <th role="rowheader" scope="row" data-label="규칙" className={`${RESPONSIVE_CELL_CLASS} font-medium lg:py-2! lg:text-left`}>
                  <div className="min-w-0">
                    <Term name={rule.rule_id} /> · {rule.rule_id ?? '알 수 없음'}
                  </div>
                </th>
                <td role="cell" data-label="발화" className={`${RESPONSIVE_CELL_CLASS} lg:py-2! lg:text-right`}>{count(rule.fired_bars)} 발화</td>
                <td role="cell" data-label="분모" className={`${RESPONSIVE_CELL_CLASS} lg:py-2! lg:text-right`}>{count(rule.bars)}</td>
                <td role="cell" data-label="비율" className={`${RESPONSIVE_CELL_CLASS} lg:py-2! lg:pr-0! lg:text-right`}>{pct(rule.fired_pct)}</td>
              </tr>,
              ...(rule.compares ?? []).map((compare, compareIndex) => (
                <tr
                  role="row"
                  key={`rule-${ruleIndex}-compare-${compareIndex}`}
                  className="block rounded-lg border border-slate-100 px-3 py-1 lg:table-row lg:rounded-none lg:border-0 lg:border-t lg:px-0 lg:py-0 dark:border-slate-800/60"
                >
                  <td role="cell" data-label="비교식" className={`${RESPONSIVE_CELL_CLASS} text-slate-600 lg:py-1.5! lg:pl-4 lg:text-left dark:text-slate-300`}>
                    <span className="min-w-0">
                      {compare.index ?? compareIndex + 1} {compare.expression ?? '알 수 없음'}
                    </span>
                  </td>
                  <td role="cell" data-label="거짓" className={`${RESPONSIVE_CELL_CLASS} lg:py-1.5! lg:text-right`}>{count(compare.failed_bars)} 거짓</td>
                  <td role="cell" data-label="분모" className={`${RESPONSIVE_CELL_CLASS} lg:py-1.5! lg:text-right`}>{count(compare.bars)}</td>
                  <td role="cell" data-label="비율" className={`${RESPONSIVE_CELL_CLASS} lg:py-1.5! lg:pr-0! lg:text-right`}>{pct(compare.failed_pct)}</td>
                </tr>
              )),
            ])}
          </tbody>
        </table>
      </div>
    </div>
  );
}
