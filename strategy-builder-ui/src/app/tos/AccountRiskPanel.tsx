"use client";

import type { ReactNode } from 'react';
import { glossaryLabel } from '@/lib/dashboard/tosGlossary';
import { countLabel, quantityLabel } from '@/lib/dashboard/tosMoney';
import {
  accountRiskStateLabel,
  type TosStatusAccountRiskReason,
  type TosStatusAccountRiskVerdict,
} from '@/lib/dashboard/tosStatus';
import { AsOf, AttentionMark, Badge, type Tone } from './marks';
import Term from './Term';
import type { StatusRead } from './queries';

/**
 * The state as a tone (design §4.1).
 *
 * `OPEN_ALLOWED` is the only good one. `UNKNOWN` is amber beside
 * `NEW_RISK_DENIED` on purpose: a figure the host could not measure is not a
 * quiet account, and stage 2 will refuse new risk on both.
 */
const STATE_TONES: Record<string, Tone> = {
  OPEN_ALLOWED: 'good',
  NEW_RISK_DENIED: 'warn',
  UNKNOWN: 'warn',
  NOT_CONFIGURED: 'neutral',
};

/** The basis name the exporter writes for an account whose orders never go out. */
const HYPOTHETICAL = 'HYPOTHETICAL';

/** The reason code the host writes when collecting an account's facts threw. */
const COLLECT_FAILED = 'COLLECT_FAILED';

const NOT_MEASURED = '알 수 없음';
const NONE = '없음';

/**
 * One figure, with three outcomes that are three different facts.
 *
 * * «알 수 없음» — the row was never measured (`COLLECT_FAILED`): the host
 *   writes `null` into every figure rather than a zero, and so does this.
 * * «없음» — it WAS measured and there is nothing: no open lot, or no bar to
 *   price the day with.
 * * the number — «재 보니 그만큼이다».
 *
 * A zero standing in for either of the first two reads as «한도 안», which is
 * the one thing this panel must never say on its own.
 */
function cellText(
  value: string | number | null | undefined,
  unmeasured: boolean,
  format: (value: string | number) => string,
): string {
  if (unmeasured) return NOT_MEASURED;
  return value == null ? NONE : format(value);
}

const krw = (value: string | number) => quantityLabel(String(value), '원');
const count = (unit: string) => (value: string | number) => countLabel(Number(value), unit);

/**
 * One reason: the code in plain Korean where this page knows it, then what was
 * measured against what, then the host's own sentence.
 *
 * The figures are NOT drawn with `krwLabel`/`pnlFigure`. Those carry the
 * profit/loss sign convention (red = 올랐다), and a daily-loss figure of
 * 3,000,000 is a loss magnitude, not a +3,000,000 gain — so these print as
 * unsigned grouped amounts, exactly the numbers `sts tos account-risk verdict`
 * prints.
 */
function Reason({ reason }: { reason: TosStatusAccountRiskReason }) {
  const code = reason.code ?? null;
  const measured = reason.measured == null ? null : String(reason.measured);
  const limit = reason.limit == null ? null : String(reason.limit);
  return (
    <li className="min-w-0 break-words">
      <Term name={code}>{glossaryLabel(code)}</Term>
      {/* The spaces are inside the strings, not only in the margin: a screen
          reader reads the text content, where a margin is nothing. */}
      {measured != null && (
        <span>{` 측정 ${measured}${limit != null ? ` · 한도 ${limit}` : ''}`}</span>
      )}
      {reason.detail ? (
        <span className="text-slate-500 dark:text-slate-400">{` ${reason.detail}`}</span>
      ) : null}
    </li>
  );
}

/** One figure cell; `cellText` decides which of the three words it carries. */
function Figure({ label, value }: { label: ReactNode; value: string }) {
  return (
    <div className="min-w-0">
      <dt className="text-slate-500 dark:text-slate-400">{label}</dt>
      <dd className="break-words">{value}</dd>
    </div>
  );
}

function AccountCard({ account }: { account: TosStatusAccountRiskVerdict }) {
  const numbers = account.numbers ?? {};
  const limits = account.limit_reasons ?? [];
  const flags = account.incompleteness_reasons ?? [];
  const gaps = account.measurement_gaps;
  const faults = account.records?.faults;
  const hypothetical = account.pnl_basis === HYPOTHETICAL;
  const records = account.records?.count ?? null;
  // Nothing in this row was measured: the facts could not be collected at all.
  const unmeasured = flags.some((reason) => reason.code === COLLECT_FAILED);
  return (
    <li className="min-w-0 rounded-xl border border-slate-200 bg-white p-3 text-sm dark:border-slate-800 dark:bg-slate-900">
      <div className="flex flex-wrap items-center gap-2">
        <span className="min-w-0 break-words font-semibold">
          {account.account_alias ?? '별칭 없음'}
        </span>
        <Badge tone={STATE_TONES[account.state ?? ''] ?? 'neutral'}>
          {accountRiskStateLabel(account.state)}
        </Badge>
        {hypothetical && (
          <Badge tone="neutral">
            <Term name={HYPOTHETICAL}>가상(선물)</Term>
          </Badge>
        )}
        {/* A HYPOTHETICAL account has no broker to ask, so the tool accepts its
            «원장 밖 청산» records without reconciliation (brief §4-6). That
            residual risk is a property of the basis, not of one record — the
            verdict document carries the records' count, never their bodies. */}
        {hypothetical && records != null && records > 0 && (
          <Badge tone="warn">대조 없음</Badge>
        )}
      </div>

      {/* Said on every card, in every state: this design adds no refusal to
          closing a position, and stage 1 applies nothing to a session. An
          operator reading «신규 진입 거부» must not take it for «팔 수도 없다». */}
      <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
        {account.exit_allowed === false ? (
          <AttentionMark>
            문서가 exit_allowed=false 를 싣고 있습니다 — 설계 불변식과 어긋납니다
          </AttentionMark>
        ) : (
          '청산은 어느 상태에서도 막지 않습니다 · 1단계는 표시 전용이라 세션에 적용되지 않습니다'
        )}
      </p>

      <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
        판정 {account.evaluated_day ?? '날짜 모름'} {account.evaluated_at ?? ''} KST · 기준{' '}
        {account.pnl_basis == null ? (
          '없음'
        ) : (
          <Term name={account.pnl_basis}>{glossaryLabel(account.pnl_basis)}</Term>
        )}
      </p>

      {limits.length > 0 && (
        <>
          <p className="mt-2 text-xs font-semibold">한도에 닿은 사유</p>
          <ul className="mt-0.5 space-y-0.5 text-xs">
            {limits.map((reason, index) => (
              <Reason key={`limit-${index}-${reason.code ?? ''}`} reason={reason} />
            ))}
          </ul>
        </>
      )}

      {flags.length > 0 && (
        <>
          <p className="mt-2 text-xs font-semibold">읽지 못한 값 · 불완전</p>
          <ul className="mt-0.5 space-y-0.5 text-xs">
            {flags.map((reason, index) => (
              <Reason key={`flag-${index}-${reason.code ?? ''}`} reason={reason} />
            ))}
          </ul>
        </>
      )}

      <dl className="mt-2 grid grid-cols-2 gap-2 text-xs sm:grid-cols-3">
        <Figure
          label="일 손실(경로 최대)"
          value={cellText(numbers.daily_loss_path_max_krw, unmeasured, krw)}
        />
        <Figure
          label="낙폭(경로 최대)"
          value={cellText(numbers.drawdown_path_max_krw, unmeasured, krw)}
        />
        <Figure label="고점(누적 실현)" value={cellText(numbers.peak_krw, unmeasured, krw)} />
        <Figure
          label="연속 손실"
          value={cellText(numbers.consecutive_losses, unmeasured, count('건'))}
        />
        <Figure
          label="가장 오래된 lot 보유"
          value={cellText(numbers.oldest_open_lot_holding_days, unmeasured, count('거래일'))}
        />
        <Figure
          label="MDD 해제"
          value={cellText(numbers.mdd_release_count, unmeasured, count('회'))}
        />
      </dl>

      <p className="mt-2 text-xs text-slate-500 dark:text-slate-400">
        측정 공백 {cellText(gaps?.length, unmeasured, count('건'))} · 운영자 기록{' '}
        {cellText(records, unmeasured, count('줄'))} · 읽지 못한 줄{' '}
        {cellText(faults?.length, unmeasured, count('줄'))}
      </p>
      {(gaps ?? []).length > 0 && (
        <ul className="mt-0.5 space-y-0.5 text-xs text-slate-500 dark:text-slate-400">
          {(gaps ?? []).map((gap, index) => (
            <li key={`gap-${index}`} className="min-w-0 break-words">
              {gap.trading_date ?? '날짜 모름'} {gap.detail ?? ''}
            </li>
          ))}
        </ul>
      )}
      {(faults ?? []).length > 0 && (
        <ul className="mt-0.5 space-y-0.5 text-xs">
          {(faults ?? []).map((fault, index) => (
            <li key={`fault-${index}`} className="min-w-0 break-words">
              <AttentionMark>기록 줄을 읽지 못함</AttentionMark>{' '}
              <span className="text-slate-500 dark:text-slate-400">
                {fault.line ?? 0}행 · {fault.detail ?? '사유 모름'}
              </span>
            </li>
          ))}
        </ul>
      )}
    </li>
  );
}

/**
 * «계좌 위험» — one card per configured account, above the tenant cards.
 *
 * It sits above them because the verdict is about an ACCOUNT, not a tenant:
 * three stock tenants order through one account, and the daily loss, drawdown
 * and consecutive-loss counts are summed across them (design §4.2).
 *
 * Every number is the host's. `sts tos status` built the block, the export
 * carried it and the route mirrored it key for key, so the CLI, the export, the
 * API and this panel cannot disagree about one account (brief §5). Nothing is
 * re-derived here; the only things this file decides are words and hues.
 *
 * Three absences, worded apart — collapsing any two of them would turn a fact
 * into a different fact:
 *
 * * **the export did not carry the block** (`account_risk` is null — an older
 *   document, or a board built without the paths): the panel says so, because
 *   silence here must not read as «한도가 없다»;
 * * **the config could not be read**: EVERY account is unknown, and the panel
 *   cannot name them — the aliases live in that same file (design §4.1);
 * * **no account claims a tenant that ran today** — «계좌 위험 미설정», the
 *   visible switch that deleting an account entry throws.
 *
 * Read-only, like the rest of the page.
 */
export default function AccountRiskPanel({ status }: { status: StatusRead }) {
  const board = status.document;
  // The strip above already says why the board is unreadable; a second sentence
  // here would double every failure on screen.
  if (!board) return null;
  const block = board.account_risk;
  const accounts = block?.accounts ?? [];
  const unconfigured = block?.unconfigured_tenants ?? [];

  return (
    <section
      aria-label="계좌 위험"
      className="min-w-0 rounded-xl border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900"
    >
      <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
        <h2 className="font-semibold">
          <Term name="account_risk">계좌 위험</Term>
        </h2>
        <p className="text-sm text-slate-500 dark:text-slate-400">
          계좌마다 한도에 닿았는지 봅니다. 1단계는 표시 전용 — 세션에 적용되지 않고, 청산은 어느
          상태에서도 막지 않습니다.
        </p>
      </div>

      {block == null ? (
        <p className="mt-3 text-sm text-slate-500 dark:text-slate-400">
          이 내보내기에 계좌 위험이 없습니다 — 그 칸을 쓰기 전의 문서입니다. 한도 안이라는 뜻이
          아닙니다.
        </p>
      ) : block.error ? (
        <p className="mt-3 text-sm">
          <AttentionMark>모든 계좌 판정 불가</AttentionMark>{' '}
          <span className="break-words">
            설정을 읽지 못해 모든 계좌가 판정 불가입니다 — {block.error}
          </span>
        </p>
      ) : null}

      {(accounts.length > 0 || unconfigured.length > 0) && (
        <ul className="mt-3 grid min-w-0 gap-3 sm:grid-cols-2 xl:grid-cols-3">
          {accounts.map((account, index) => (
            <AccountCard
              key={`${index}-${account.account_alias ?? 'unknown'}`}
              account={account}
            />
          ))}
          {unconfigured.length > 0 && (
            <li className="min-w-0 rounded-xl border border-slate-200 bg-white p-3 text-sm dark:border-slate-800 dark:bg-slate-900">
              <div className="flex flex-wrap items-center gap-2">
                <Badge tone="neutral">{accountRiskStateLabel('NOT_CONFIGURED')}</Badge>
              </div>
              <p className="mt-1 break-words text-xs text-slate-500 dark:text-slate-400">
                설정에 계좌 항목이 없는 tenant: {unconfigured.join(' · ')} — 의도한 끄기이고, 그
                tenant 의 손익은 어느 계좌 한도에도 들어가지 않습니다.
              </p>
            </li>
          )}
        </ul>
      )}

      {block != null && !block.error && accounts.length === 0 && unconfigured.length === 0 && (
        <p className="mt-3 text-sm text-slate-500 dark:text-slate-400">
          설정에 계좌가 없습니다.
        </p>
      )}

      <AsOf>상태판: {board.generated_kst ?? '내보낸 시각 알 수 없음'}</AsOf>
    </section>
  );
}
