"use client";

import {
  BAR_FLAGS,
  hasFlag,
  type TosBarsBar,
  type TosBarsExplainRule,
  type TosBarsSummaryRule,
} from '@/lib/dashboard/tosBars';
import { glossaryLabel } from '@/lib/dashboard/tosGlossary';

interface BarsRuleBandsProps {
  explanations?: TosBarsExplainRule[] | null;
  bars: TosBarsBar[];
  rules: TosBarsSummaryRule[];
}

const WIDTH = 1000;
const ROW_HEIGHT = 18;
const GAP = 4;

/**
 * One strip per rule showing where its guard held, plus one per flag.
 *
 * A bar the engine never judged is NOT drawn as "did not fire": it gets its own
 * amber cell, because "the guard was false" and "nothing was evaluated" are
 * different facts and the summary's denominators already exclude the second.
 * Only the cells that carry something are emitted, so the background shows
 * through for the ordinary "did not fire" case.
 */
export default function BarsRuleBands({ bars, rules, explanations }: BarsRuleBandsProps) {
  const count = bars.length;
  const cell = count ? WIDTH / count : WIDTH;
  const ruleRows = rules.map((rule) => ({
    kind: 'rule' as const,
    rule,
    fields: rule.rule_id ? explanations?.find((item) => item.rule_id === rule.rule_id)?.position_fields : null,
  }));
  const rows = [...ruleRows,
    ...BAR_FLAGS.map((flag) => ({ kind: 'flag' as const, flag }))];
  const height = rows.length * (ROW_HEIGHT + GAP);

  return (
    <div className="min-w-0 space-y-2">
      <div className="flex min-w-0 gap-3">
        <ul
          aria-label="띠 이름"
          className="w-52 shrink-0 space-y-0 text-xs text-slate-600 dark:text-slate-300"
        >
          {rows.map((row, index) => (
            <li
              key={index}
              style={{ height: `${ROW_HEIGHT + GAP}px` }}
              className="flex items-center truncate"
            >
              {row.kind === 'rule'
                ? `${glossaryLabel(row.rule.rule_id)} · ${row.rule.rule_id ?? '알 수 없음'}`
                : `${row.flag} · ${glossaryLabel(row.flag)}`}
            </li>
          ))}
        </ul>
        <svg
          viewBox={`0 0 ${WIDTH} ${height}`}
          className="min-w-0 flex-1"
          style={{ height: `${height}px` }}
          preserveAspectRatio="none"
          role="group"
          aria-label="규칙별 통과 띠"
        >
          {rows.map((row, rowIndex) => {
            const y = rowIndex * (ROW_HEIGHT + GAP);
            return (
              <g key={rowIndex}>
                <rect
                  x={0}
                  y={y}
                  width={WIDTH}
                  height={ROW_HEIGHT}
                  className="fill-slate-100 dark:fill-slate-800"
                />
                {bars.map((bar, barIndex) => {
                  const result = row.kind === 'rule' && row.fields?.length
                    ? bar.rules?.find((rule) => rule.rule_id === row.rule.rule_id)
                    : bar.rules?.[rowIndex];
                  const marked =
                    row.kind === 'rule'
                      ? result?.fired === true
                      : hasFlag(bar, row.flag);
                  const unevaluated =
                    row.kind === 'rule' && !(bar.rules && bar.rules.length);
                  const missingPosition = row.kind === 'rule' && !!row.fields?.length &&
                    bar.position?.state === 'absent' && result?.fired === false;
                  if (!marked && !unevaluated && !missingPosition) return null;
                  return (
                    <rect
                      key={barIndex}
                      x={barIndex * cell}
                      y={y}
                      width={Math.max(cell, 1)}
                      height={ROW_HEIGHT}
                      className={
                        marked
                          ? 'fill-emerald-500'
                          : missingPosition ? 'fill-slate-500' : 'fill-amber-300 dark:fill-amber-500'
                      }
                    >
                      {missingPosition && <title>{bar.time_kst} · 포지션 값 없음으로 미충족</title>}
                    </rect>
                  );
                })}
              </g>
            );
          })}
        </svg>
      </div>
      {ruleRows.filter((row) => row.fields?.length).map(({ rule, fields }) => (
        <p key={rule.rule_id} className="text-xs text-slate-600 dark:text-slate-300">
          {rule.rule_id} · 포지션 값을 읽는 규칙 ({fields?.join(', ')}) · 진회색 = 포지션 값 없음으로 미충족
        </p>
      ))}
      <p className="text-xs text-slate-500 dark:text-slate-400">
        초록 = 그 봉에서 발화/해당 · 노랑 = 평가하지 않음 · 회색 = 발화하지 않음
      </p>
    </div>
  );
}
