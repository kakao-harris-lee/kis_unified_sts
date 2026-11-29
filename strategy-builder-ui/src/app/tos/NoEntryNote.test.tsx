import { render } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import NoEntryNote from './NoEntryNote';
import { noEntryReason } from '@/lib/dashboard/tosDecision';
import type { TosBarsDocument } from '@/lib/dashboard/tosBars';
import {
  futuresBarsDocument,
  quietThenTradeDocument,
  stockBarsDocument,
} from '@/test/tosBarsFixture';

/** Render the note exactly as a card or a row does: reason from the document. */
function note(document: TosBarsDocument | null, running = false, dayLabel?: string) {
  return render(
    <NoEntryNote reason={noEntryReason(document)} running={running} dayLabel={dayLabel} />,
  ).container;
}

describe('NoEntryNote — «오늘 왜 거래가 없었나»', () => {
  it('names the narrowest condition when the conditions never stood', () => {
    // The 005930 shape: stall_ok/reversal_ok false on every judged bar, and
    // the day's only ACTION bars are the probe's — which are not entries.
    const container = note(stockBarsDocument());
    expect(container).toHaveTextContent(
      '오늘 진입 0 — 진입 조건 5개 중 극단 이탈 뒤 멈춤이 3봉 중 0봉만 참이었습니다(가장 좁은 조건)',
    );
    expect(container).not.toHaveTextContent('주문 단계에서 막혔습니다');
  });

  it('adds the blocked-at-the-order-stage count when the conditions did hold', () => {
    // The futures shape: 09:14 met everything and INDEPENDENT_APPROVAL never
    // answered — «기회가 없었다»가 아니라 «막혔다»는 별개의 사실이다.
    const container = note(futuresBarsDocument());
    expect(container).toHaveTextContent(
      '오늘 진입 0 — 진입 조건 5개 중 진입 시간대가 4봉 중 1봉만 참이었습니다(가장 좁은 조건). ' +
        '조건은 1봉에서 맞았으나 주문 단계에서 막혔습니다 — 사건 기록을 보세요',
    );
  });

  it('renders nothing at all on a day that entered', () => {
    // quiet-then-trade: one ungated entry at 11:18. The sentence would be a lie.
    expect(note(quietThenTradeDocument())).toBeEmptyDOMElement();
    expect(note(null)).toBeEmptyDOMElement();
  });

  it('says 지금까지 while the session is still running', () => {
    const container = note(stockBarsDocument(), true);
    expect(container).toHaveTextContent('오늘 지금까지 진입 0 —');
    expect(container).not.toHaveTextContent('오늘 진입 0');
  });

  it('names the day it is about when the caller says it is not today', () => {
    // «오늘» is a claim about the current session, and a document from an
    // earlier day does not support it.
    const container = note(stockBarsDocument(), false, '11-18');
    expect(container).toHaveTextContent('11-18 진입 0 —');
    expect(container).not.toHaveTextContent('오늘');
  });

  it('reads a numeric threshold out of the document’s bindings, particle and all', () => {
    const document = stockBarsDocument();
    const entryRule = document.summary?.rules?.find((rule) => rule.rule_id === 'R1-ENTRY-LONG');
    for (const compare of entryRule?.compares ?? []) {
      // Make the z comparison the day's bottleneck: false on every judged bar.
      compare.failed_bars = compare.expression?.startsWith('z_x1000') ? 3 : 0;
      compare.failed_pct = compare.expression?.startsWith('z_x1000') ? 100 : 0;
    }
    const container = note(document);
    expect(container).toHaveTextContent(
      '오늘 진입 0 — 진입 조건 5개 중 VWAP 이탈 z ≤ -1.8이 3봉 중 0봉만 참이었습니다(가장 좁은 조건)',
    );
  });
});
