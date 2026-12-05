import { cleanup, render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import AccountRiskPanel from './AccountRiskPanel';
import type {
  TosStatusAccountRisk,
  TosStatusAccountRiskVerdict,
  TosStatusDocument,
} from '@/lib/dashboard/tosStatus';
import type { StatusRead } from './queries';

// The fixtures below are the API's shape, verbatim — the route mirrors the
// host's `tos-account-risk-verdict/1` document key for key, and the Python side
// pins the chain in
// `tests/tools/test_cp3_account_risk_surfaces.py::test_the_same_world_gives_the_cli_the_export_and_the_route_one_document`.
// They are typed as the route's own types, so a key the host renames fails to
// compile here rather than rendering «알 수 없음» in production.

const DENIED: TosStatusAccountRiskVerdict = {
  schema: 'tos-account-risk-verdict/1',
  account_alias: 'futures-synthetic',
  state: 'NEW_RISK_DENIED',
  evaluated_day: '2026-12-09',
  evaluated_at: '14:00',
  day_closed: false,
  pnl_basis: 'HYPOTHETICAL',
  exit_allowed: true,
  limit_reasons: [
    { code: 'DAILY_LOSS_LIMIT_REACHED', measured: '2100000', limit: '2000000', detail: '' },
  ],
  incompleteness_reasons: [],
  numbers: {
    daily_loss_path_max_krw: '2100000',
    drawdown_path_max_krw: '2100000',
    peak_krw: '0',
    consecutive_losses: 1,
    oldest_open_lot_holding_days: null,
    mdd_release_count: 0,
    peak_reseed_drift_krw: null,
    acknowledged_past_days: [],
  },
  measurement_gaps: [],
  records: { count: 1, faults: [] },
};

const ALLOWED: TosStatusAccountRiskVerdict = {
  schema: 'tos-account-risk-verdict/1',
  account_alias: 'stock-mock',
  state: 'OPEN_ALLOWED',
  evaluated_day: '2026-12-09',
  evaluated_at: '14:00',
  day_closed: false,
  pnl_basis: 'REALIZED',
  exit_allowed: true,
  limit_reasons: [],
  incompleteness_reasons: [],
  numbers: {
    daily_loss_path_max_krw: '0',
    drawdown_path_max_krw: '0',
    peak_krw: '0',
    consecutive_losses: 0,
    oldest_open_lot_holding_days: null,
    mdd_release_count: 0,
    peak_reseed_drift_krw: null,
    acknowledged_past_days: [],
  },
  measurement_gaps: [],
  records: { count: 0, faults: [] },
};

const UNKNOWN: TosStatusAccountRiskVerdict = {
  ...ALLOWED,
  state: 'UNKNOWN',
  incompleteness_reasons: [
    { code: 'BARS_ROOT_UNREADABLE', measured: null, limit: null, detail: '봉 문서 뿌리가 없다 — <경로>' },
    { code: 'LEAF_UNREADABLE', measured: null, limit: null, detail: 'OperationalError: <경로>' },
  ],
  measurement_gaps: [{ trading_date: '2026-12-08', detail: '포지션을 든 채 봉이 없다' }],
  records: {
    count: 2,
    faults: [{ line: 3, detail: '빈 줄이다' }],
  },
};

/**
 * The panel reads only the status document, exactly as the page passes it.
 *
 * It cleans up first so one test can render two blocks and compare them.
 */
function panel(block: TosStatusAccountRisk | null | undefined, board = true) {
  cleanup();
  const document: TosStatusDocument | null = board
    ? {
        schema_version: 1,
        date: '2026-12-09',
        generated_kst: '2026-12-09T14:00:03+09:00',
        tenants: [],
        account_risk: block ?? null,
      }
    : null;
  const read = { state: board ? 'ready' : 'missing', document, response: undefined } as StatusRead;
  render(<AccountRiskPanel status={read} />);
  return screen.queryByRole('region', { name: '계좌 위험' });
}

/** One account's card, the way the tenant cards' own test picks one. */
function card(label: string): HTMLElement {
  return screen.getByText(label).closest('li') as HTMLElement;
}

describe('계좌 위험 패널', () => {
  it('shows one card per account with the host’s own numbers', () => {
    panel({ error: null, accounts: [ALLOWED, DENIED], unconfigured_tenants: [] });

    const allowed = card('stock-mock');
    expect(allowed).toHaveTextContent('신규 진입 허용');
    expect(allowed).toHaveTextContent('판정 2026-12-09 14:00 KST');

    // The figures are the document's, grouped and unsigned: «일 손실 2,100,000원»
    // is a loss magnitude, and drawing it through the PnL sign convention would
    // paint it red and call it 이익.
    const denied = card('futures-synthetic');
    expect(denied).toHaveTextContent('신규 진입 거부');
    expect(denied).toHaveTextContent('일 손실(경로 최대)2,100,000원');
    expect(denied).toHaveTextContent('낙폭(경로 최대)2,100,000원');
    expect(denied).toHaveTextContent('연속 손실1건');
    // It WAS measured and there is no open lot: «없음», not «0 거래일» and not
    // «알 수 없음» — that word belongs to the row that measured nothing.
    expect(denied).toHaveTextContent('가장 오래된 lot 보유없음');
    // The reason, in plain Korean, with what was measured against what.
    expect(denied).toHaveTextContent('일 손실 한도 도달 측정 2100000 · 한도 2000000');
  });

  it('says on every card that closing is never blocked and that stage 1 applies nothing', () => {
    const region = panel({ error: null, accounts: [DENIED], unconfigured_tenants: [] });
    expect(region).toHaveTextContent(
      '청산은 어느 상태에서도 막지 않습니다 · 1단계는 표시 전용이라 세션에 적용되지 않습니다',
    );
  });

  it('flags a document that denies the design’s own invariant', () => {
    panel({
      error: null,
      accounts: [{ ...DENIED, exit_allowed: false }],
      unconfigured_tenants: [],
    });
    const denied = card('futures-synthetic');
    expect(denied).toHaveTextContent('문서가 exit_allowed=false 를 싣고 있습니다');
    expect(denied).not.toHaveTextContent('청산은 어느 상태에서도 막지 않습니다');
  });

  it('labels a HYPOTHETICAL account 가상 and its records 대조 없음', () => {
    const region = panel({ error: null, accounts: [DENIED], unconfigured_tenants: [] });
    expect(region).toHaveTextContent('가상(선물)');
    expect(region).toHaveTextContent('대조 없음');
    // A REALIZED account is reconciled against the broker's own flat check.
    const other = panel({ error: null, accounts: [ALLOWED], unconfigured_tenants: [] });
    expect(other).not.toHaveTextContent('가상(선물)');
    expect(other).not.toHaveTextContent('대조 없음');
  });

  it('keeps 대조 없음 off a futures account that has no records yet', () => {
    const region = panel({
      error: null,
      accounts: [{ ...DENIED, records: { count: 0, faults: [] } }],
      unconfigured_tenants: [],
    });
    expect(region).toHaveTextContent('가상(선물)');
    expect(region).not.toHaveTextContent('대조 없음');
  });

  it('shows every incompleteness reason with the host’s sentence, plus gaps and faults', () => {
    const region = panel({ error: null, accounts: [UNKNOWN], unconfigured_tenants: [] });
    expect(region).toHaveTextContent('판정 불가');
    expect(region).toHaveTextContent('BARS_ROOT_UNREADABLE');
    expect(region).toHaveTextContent('봉 문서 뿌리가 없다');
    expect(region).toHaveTextContent('LEAF_UNREADABLE');
    expect(region).toHaveTextContent('측정 공백 1건 · 운영자 기록 2줄 · 읽지 못한 줄 1줄');
    expect(region).toHaveTextContent('기록 줄을 읽지 못함');
    expect(region).toHaveTextContent('3행 · 빈 줄이다');
  });

  it('shows a row that measured nothing as 알 수 없음, never as a zero', () => {
    // The host writes `null` into every figure when collecting the account's
    // facts threw (`COLLECT_FAILED`). A zero here would read as «재 보니 0» —
    // which on this panel reads as «한도 안».
    panel({
      error: null,
      accounts: [
        {
          ...ALLOWED,
          state: 'UNKNOWN',
          incompleteness_reasons: [
            { code: 'COLLECT_FAILED', measured: null, limit: null, detail: 'OSError: …' },
          ],
          numbers: {
            daily_loss_path_max_krw: null,
            drawdown_path_max_krw: null,
            peak_krw: null,
            consecutive_losses: null,
            oldest_open_lot_holding_days: null,
            mdd_release_count: null,
            peak_reseed_drift_krw: null,
            acknowledged_past_days: null,
          },
          measurement_gaps: null,
          records: { count: null, faults: null },
        },
      ],
      unconfigured_tenants: [],
    });

    const failed = card('stock-mock');
    expect(failed).toHaveTextContent('고점(누적 실현)알 수 없음');
    expect(failed).toHaveTextContent('연속 손실알 수 없음');
    expect(failed).toHaveTextContent('가장 오래된 lot 보유알 수 없음');
    expect(failed).toHaveTextContent('MDD 해제알 수 없음');
    expect(failed).toHaveTextContent(
      '측정 공백 알 수 없음 · 운영자 기록 알 수 없음 · 읽지 못한 줄 알 수 없음',
    );
    expect(failed).not.toHaveTextContent('0회');
    expect(failed).not.toHaveTextContent('0줄');
    expect(failed).not.toHaveTextContent('없음원');
  });

  it('names the tenants no configured account claims — «계좌 위험 미설정»', () => {
    panel({
      error: null,
      accounts: [ALLOWED],
      unconfigured_tenants: ['cp3-setup-d-long', 'cp3-setup-d-short'],
    });
    const none = card('계좌 위험 미설정');
    expect(none).toHaveTextContent('cp3-setup-d-long · cp3-setup-d-short');
    expect(none).toHaveTextContent('어느 계좌 한도에도 들어가지 않습니다');
    expect(card('stock-mock')).not.toHaveTextContent('계좌 위험 미설정');
  });

  it('reports an unreadable config as every account unknown, never as «계좌 없음»', () => {
    const region = panel({
      error: '/x/tos_account_risk.yaml: schema 가 틀렸다',
      accounts: [],
      unconfigured_tenants: [],
    });
    expect(region).toHaveTextContent('모든 계좌 판정 불가');
    expect(region).toHaveTextContent('schema 가 틀렸다');
    // No card at all: the aliases live in the file that could not be read.
    expect(region?.querySelectorAll('li')).toHaveLength(0);
  });

  it('tells an export that never carried the block apart from «미설정»', () => {
    const region = panel(null);
    expect(region).toHaveTextContent('이 내보내기에 계좌 위험이 없습니다');
    expect(region).toHaveTextContent('한도 안이라는 뜻이 아닙니다');
    expect(region).not.toHaveTextContent('계좌 위험 미설정');
  });

  it('renders nothing while the board itself could not be read', () => {
    // The status strip above already says why; a second sentence here would
    // double every failure on screen.
    expect(panel(null, false)).toBeNull();
  });
});
