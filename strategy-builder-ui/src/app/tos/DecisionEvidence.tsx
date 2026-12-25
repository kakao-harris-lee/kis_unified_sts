"use client";

import {
  explainField,
  fieldDefinitionLabel,
  ruleExplanation,
  type TosBarsBar,
  type TosBarsDocument,
  type TosBarsSummary,
} from '@/lib/dashboard/tosBars';
import {
  barVerdict,
  conditionRows,
  gateTally,
  probePredicate,
  ruleRoles,
  ruleSentence,
  type ConditionRow,
} from '@/lib/dashboard/tosDecision';
import { glossaryLabel, standingReason } from '@/lib/dashboard/tosGlossary';
import { AttentionMark, Badge, GateMark, PassMark } from './marks';
import Term from './Term';
import { RESPONSIVE_CELL_CLASS } from './responsive';

interface DecisionEvidenceProps {
  bar: TosBarsBar | null;
  summary: TosBarsSummary | null | undefined;
  /**
   * The whole document, for its `explain` block: the rule sentences and field
   * definitions its author wrote. Absent — every bars document written before
   * 2026-11-25 — and every caption falls back to the static glossary.
   */
  document?: TosBarsDocument | null;
}

/** The formula, with each term marked by its truth on this bar. */
function Formula({ name, rows }: { name: string; rows: ConditionRow[] }) {
  return (
    <p className="flex flex-wrap items-center gap-x-1 gap-y-1 text-sm">
      <span className="font-medium">{name} =</span>
      {rows.map((row, position) => (
        <span key={row.index} className="inline-flex items-center gap-1">
          {position > 0 && <span className="text-slate-500 dark:text-slate-400">그리고</span>}
          <span
            className={
              row.passed === true
                ? 'rounded border border-emerald-300 bg-emerald-50 px-1.5 py-0.5 text-emerald-900 dark:border-emerald-800 dark:bg-emerald-950 dark:text-emerald-100'
                : row.passed === false
                  ? 'rounded border border-amber-300 bg-amber-50 px-1.5 py-0.5 text-amber-900 dark:border-amber-800 dark:bg-amber-950 dark:text-amber-100'
                  : 'rounded border border-slate-300 px-1.5 py-0.5 text-slate-600 dark:border-slate-700 dark:text-slate-300'
            }
          >
            {row.passed === true ? '✓ ' : row.passed === false ? '— ' : '? '}
            {row.short}
          </span>
        </span>
      ))}
    </p>
  );
}

function ChecklistRow({ row, definition }: { row: ConditionRow; definition: string | null }) {
  return (
    <tr role="row" className="block rounded-lg border border-slate-200 px-3 py-1 align-top lg:table-row lg:rounded-none lg:border-0 lg:border-t lg:px-0 lg:py-0 dark:border-slate-800">
      <th role="rowheader" scope="row" data-label="조건" className={`${RESPONSIVE_CELL_CLASS} font-normal lg:py-2! lg:text-left`}>
        <div className="min-w-0">
        <Term name={row.termKey}>{row.name}</Term>
        <span className="block text-xs text-slate-500 dark:text-slate-400">{row.expression}</span>
        {/* What the tenant's own field catalog computes, when the export
            carried it. Verbatim: a translation here would be this bundle's
            claim about the catalog rather than the catalog's. */}
        {definition && (
          <span className="block text-xs text-slate-500 dark:text-slate-400">
            <Term name="field_definition">정의</Term> {definition}
          </span>
        )}
        </div>
      </th>
      <td role="cell" data-label="이 봉의 값" className={`${RESPONSIVE_CELL_CLASS} tabular-nums lg:py-2! lg:text-right`}>{row.actual}</td>
      <td role="cell" data-label="기준" className={`${RESPONSIVE_CELL_CLASS} tabular-nums lg:py-2! lg:text-right`}>{row.threshold ?? '예'}</td>
      <td role="cell" data-label="판정" className={`${RESPONSIVE_CELL_CLASS} lg:py-2! lg:text-left`}>
        <PassMark passed={row.passed} />
      </td>
      <td role="cell" data-label="충족까지" className={`${RESPONSIVE_CELL_CLASS} text-xs text-slate-600 lg:py-2! lg:pr-0! lg:text-left dark:text-slate-300`}>
        {row.distance
          ? `${row.distance.amount} ${row.distance.direction === 'down' ? '더 내려가야' : '더 올라가야'} 충족`
          : row.passed === false
            ? '값이 바뀌어야 충족'
            : '—'}
      </td>
    </tr>
  );
}

/**
 * «왜 진입했나 / 안 했나» for ONE bar.
 *
 * Three layers, in the order an operator asks them:
 *
 * 1. the verdict — what this bar did, said outright, including the explicit
 *    non-trade case («신호 없음 — 미충족: …»), so a quiet bar is a stated
 *    answer rather than an empty space;
 * 2. the entry formula with every term marked, so a single blocking condition
 *    is visible without reading the table;
 * 3. the table, with the value this bar had, the threshold the document
 *    carries, and — where both sides are numbers — how far it was from passing.
 *
 * Below them, and visually separate, the kernel gates. A false condition and a
 * denied stage are different failures: one means the strategy saw nothing, the
 * other means it decided and was stopped. They never share a strip.
 */
export default function DecisionEvidence({ bar, summary, document }: DecisionEvidenceProps) {
  if (!bar) {
    return <p className="text-sm text-slate-500 dark:text-slate-400">고른 봉이 없습니다.</p>;
  }

  const isProbe = probePredicate(document);
  const verdict = barVerdict(bar, isProbe);
  const roles = ruleRoles(bar.rules, isProbe);
  const entryRows = conditionRows(roles.entry);
  const firedExit = roles.exits.find((rule) => rule.fired === true) ?? null;
  const gates = gateTally(summary);
  // What the rule MEANS: the strategy author's own sentence when the export
  // carried one, this page's standing explanation otherwise.
  const meaning = ruleSentence(document, verdict.ruleId);
  const entryMeaning = ruleSentence(document, roles.entry?.rule_id);
  const probeRule = verdict.ruleId != null && isProbe(verdict.ruleId);
  const explained = ruleExplanation(document, verdict.ruleId);
  // Only when the halt was the approval stage and the detail names a reason.
  const standing = verdict.gate?.step === 'INDEPENDENT_APPROVAL' ? standingReason(verdict.gate.detail) : null;

  return (
    <div className="min-w-0 space-y-4">
      <div className="rounded-lg border border-slate-200 p-3 dark:border-slate-800">
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-sm text-slate-500 dark:text-slate-400">
            {bar.time_kst ?? '시각 알 수 없음'}
          </span>
          <span className="text-lg font-semibold">{verdict.headline}</span>
          {verdict.ruleId && (
            <Badge tone="neutral" title={verdict.ruleId}>
              <Term name={verdict.ruleId} />
            </Badge>
          )}
          {/* «Probe» is the document's assertion when it makes one
              (explain.probe), not a word read out of the rule id. */}
          {probeRule && (
            <Badge
              tone="warn"
              title={explained?.probe === true ? '문서가 프로브로 표시한 규칙' : verdict.ruleId ?? undefined}
            >
              시험 진입 — 전략 신호 아님
            </Badge>
          )}
          {verdict.gate && <GateMark label={verdict.gate.label} code={verdict.gate.reason} />}
        </div>
        {meaning && (
          <p className="mt-2 text-sm text-slate-700 dark:text-slate-200">
            {meaning.text}
            {meaning.source === 'document' && (
              <span className="ml-1 text-xs text-slate-500 dark:text-slate-400">
                — 전략 파일의 설명
              </span>
            )}
          </p>
        )}
        <p className="mt-2 text-sm">
          {verdict.kind === 'none' ? (
            verdict.failing.length ? (
              <>진입 조건 중 {verdict.failing.join(' · ')} 이(가) 서지 않아 아무 것도 하지 않았습니다.</>
            ) : (
              <>어떤 규칙도 서지 않아 아무 것도 하지 않았습니다.</>
            )
          ) : verdict.kind === 'withheld' ? (
            <>이 봉은 평가하지 않았습니다. 조건이 거짓이었던 것이 아니라, 판단 자체를 하지 않았습니다.</>
          ) : verdict.kind === 'unjoined' ? (
            <>엔진 값을 찾지 못해 생산자 기록으로만 본 봉입니다. 통계의 분모에서 빠집니다.</>
          ) : verdict.blocked ? (
            <>규칙은 섰지만 커널 게이트에서 막혀 주문이 나가지 않았습니다.</>
          ) : (
            <>규칙이 서서 주문 경로로 넘어갔습니다.</>
          )}
        </p>
        {/* When the approval stage says WHY it did not cover the proposal,
            that sentence leads; the kernel's own line stays underneath. One
            reason is an ordinary day and the others are a stop, so they are
            not worded alike. */}
        {standing && (
          <p className="mt-2 text-sm">
            {standing.routine ? (
              <Badge tone="neutral">{standing.sentence}</Badge>
            ) : (
              <AttentionMark>{standing.sentence}</AttentionMark>
            )}
          </p>
        )}
        {verdict.gate?.detail && (
          <p className="mt-2 rounded border border-slate-200 bg-slate-50 p-2 text-xs text-slate-600 dark:border-slate-700 dark:bg-slate-950 dark:text-slate-300">
            {verdict.gate.detail}
          </p>
        )}
        {firedExit && verdict.kind === 'exit' && (
          <p className="mt-2 text-xs text-slate-600 dark:text-slate-300">
            발화한 청산 규칙: <Term name={firedExit.rule_id} /> ({firedExit.rule_id})
          </p>
        )}
      </div>

      {entryRows.length > 0 ? (
        <div className="min-w-0 space-y-2">
          <Formula name={glossaryLabel(roles.entry?.rule_id)} rows={entryRows} />
          {/* The entry rule's own sentence, when it is not the one already
              printed above for the bar's decision. */}
          {entryMeaning && entryMeaning.text !== meaning?.text && (
            <p className="text-xs text-slate-600 dark:text-slate-300">{entryMeaning.text}</p>
          )}
          <div className="min-w-0 lg:overflow-x-auto">
            <table role="table" className="block w-full min-w-0 text-left text-sm lg:table">
              <caption className="sr-only">고른 봉의 진입 조건별 실제 값과 기준</caption>
              <thead role="rowgroup" className="hidden text-xs uppercase text-slate-500 lg:table-header-group dark:text-slate-400">
                <tr role="row">
                  <th role="columnheader" scope="col" className="py-2 pr-3">조건</th>
                  <th role="columnheader" scope="col" className="py-2 pr-3 text-right">이 봉의 값</th>
                  <th role="columnheader" scope="col" className="py-2 pr-3 text-right">기준</th>
                  <th role="columnheader" scope="col" className="py-2 pr-3">판정</th>
                  <th role="columnheader" scope="col" className="py-2">충족까지</th>
                </tr>
              </thead>
              <tbody role="rowgroup" className="block space-y-3 lg:table-row-group lg:space-y-0">
                {entryRows.map((row) => (
                  <ChecklistRow
                    key={row.index}
                    row={row}
                    definition={fieldDefinitionLabel(explainField(document, row.field))}
                  />
                ))}
              </tbody>
            </table>
          </div>
        </div>
      ) : (
        <p className="text-sm text-slate-500 dark:text-slate-400">
          이 봉에는 평가된 진입 규칙이 없습니다.
        </p>
      )}

      <div className="min-w-0 space-y-2 rounded-lg border border-slate-200 p-3 dark:border-slate-800">
        <h4 className="text-sm font-semibold">커널 게이트</h4>
        <p className="text-xs text-slate-500 dark:text-slate-400">
          전략 조건과는 별개입니다. 규칙이 서도 이 단계들이 막으면 주문은 나가지 않습니다.
        </p>
        <p className="text-sm">
          {verdict.gate ? (
            <GateMark label={verdict.gate.label} code={verdict.gate.reason} />
          ) : (
            <Badge tone="neutral">이 봉을 막은 게이트 없음</Badge>
          )}
        </p>
        {gates.length > 0 && (
          <>
            <p className="text-xs text-slate-500 dark:text-slate-400">이 세션 전체</p>
            <ul className="flex flex-wrap gap-2">
              {gates.map((gate) => (
                <li key={gate.code}>
                  <Badge tone="neutral" title={gate.code}>
                    {gate.label} <span className="font-medium">{gate.count}봉</span>
                  </Badge>
                </li>
              ))}
            </ul>
          </>
        )}
      </div>
    </div>
  );
}
