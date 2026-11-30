import { render, screen, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import BarsSummaryTable from './BarsSummaryTable';
import DecisionEvidence from './DecisionEvidence';
import HypotheticalTrades from './HypotheticalTrades';
import { futuresBarsDocument } from '@/test/tosBarsFixture';

function expectResponsiveTable(table: HTMLElement) {
  expect(table).toHaveAttribute('role', 'table');
  expect(table).toHaveClass('block', 'w-full', 'min-w-0', 'lg:table');
  expect(table.className).not.toContain('min-w-[');
  expect(table.parentElement).toHaveClass('min-w-0', 'lg:overflow-x-auto');
  expect(table.parentElement).not.toHaveClass('overflow-x-auto');

  const head = table.querySelector('thead');
  expect(head).toHaveAttribute('role', 'rowgroup');
  expect(head).toHaveClass('hidden', 'lg:table-header-group');
  for (const header of within(head as HTMLElement).getAllByRole('columnheader')) {
    expect(header).toHaveAttribute('role', 'columnheader');
  }

  const body = table.querySelector('tbody') as HTMLElement;
  expect(body).toHaveAttribute('role', 'rowgroup');
  expect(body).toHaveClass('block', 'lg:table-row-group');
  const row = within(body).getAllByRole('row')[0];
  expect(row).toHaveAttribute('role', 'row');
  expect(row).toHaveClass('block', 'lg:table-row');
  for (const cell of row.querySelectorAll('th, td')) {
    expect(cell).toHaveAttribute('data-label');
    expect(cell.getAttribute('role')).toMatch(/^(rowheader|cell)$/);
    expect(cell).toHaveClass('text-right');
  }
}

describe('K7 — 좁은 폭의 행 카드', () => {
  it('folds the bars summary without losing table roles', () => {
    const document = futuresBarsDocument();
    render(<BarsSummaryTable summary={document.summary!} />);
    expectResponsiveTable(screen.getByRole('table', { name: '규칙별·비교식별 거짓 비율' }));
  });

  it('folds hypothetical trades and keeps the signed, worded PnL', () => {
    render(<HypotheticalTrades document={futuresBarsDocument()} />);
    const table = screen.getByRole('table', {
      name: '판단 봉 종가로 가정한 진입 · 청산과 그 손익',
    });
    expectResponsiveTable(table);
    expect(within(table).getByText('+147,000원')).toBeInTheDocument();
    expect(within(table).getByText('이익')).toBeInTheDocument();
  });

  it('prints a dash instead of a blank distance for a condition already met', () => {
    const document = futuresBarsDocument();
    render(
      <DecisionEvidence
        bar={document.bars![4]}
        summary={document.summary}
        document={document}
      />,
    );
    const row = screen.getByText('hi_vol EQ true').closest('tr') as HTMLElement;
    expect(row.querySelector('[data-label="충족까지"]')).toHaveTextContent('—');
  });

  it('folds the selected bar’s decision evidence without losing table roles', () => {
    const document = futuresBarsDocument();
    render(
      <DecisionEvidence
        bar={document.bars![1]}
        summary={document.summary}
        document={document}
      />,
    );
    expectResponsiveTable(
      screen.getByRole('table', { name: '고른 봉의 진입 조건별 실제 값과 기준' }),
    );
  });
});
