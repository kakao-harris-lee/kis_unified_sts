"use client";

import {
  bootLabel,
  cleanDays,
  dayWarnings,
  exitBreakdown,
  foldedTenants,
  isWarningDay,
  journalTotals,
  roleLabel,
  shortSha,
  strategyTenants,
  transportLabel,
  windowLabel,
  type DaysState,
  type TosDaysDay,
  type TosDaysDocument,
  type TosDaysTenant,
} from '@/lib/dashboard/tosDays';
import { sessionDayLabel } from '@/lib/dashboard/tosBars';
import { PNL_CLASSES, PNL_WORDS, UNKNOWN, pnlFigure } from '@/lib/dashboard/tosMoney';
import { AsOf, AttentionMark, Badge, ageLabel } from './marks';
import { RESPONSIVE_CELL_CLASS } from './responsive';
import Term from './Term';
import type { DaysRead } from './queries';

const labels: Record<DaysState, string> = {
  loading: '거래 일지를 불러오는 중',
  error: '거래 일지 조회 연결 오류',
  missing: '아직 거래 일지가 없습니다 — 장 마감 뒤 만들어집니다',
  unreadable: '거래 일지 파일을 열지 못했습니다',
  invalid: '거래 일지 형식 오류',
  unsupported: '지원하지 않는 거래 일지 버전',
  unknown: '거래 일지 확인 불가',
  ready: '거래 일지를 조회했습니다',
};

const hints: Record<DaysState, string> = {
  loading: '',
  error: '연결을 확인한 후 다시 조회해 주세요. 남아 있는 값은 마지막 조회 기록입니다.',
  missing: '호스트가 장 마감 뒤 `sts tos day --json` 으로 만들면 이 화면에 나타납니다.',
  unreadable: '납품된 파일의 경로와 접근 권한을 확인해 주세요. 파일 내용의 문제가 아닙니다.',
  invalid: '납품 도구와 조회 서비스의 형식을 확인해 주세요.',
  unsupported: '납품 도구와 조회 서비스의 버전을 확인해 주세요.',
  unknown: '값이 없으면 알 수 없음으로 표시합니다.',
  ready: '',
};

/**
 * A count cell. `null` on a day the tenant ran is «알 수 없음»; on a day it
 * did not run it is «—», because there was no session to count. On a
 * signal-only tenant the trading columns are «해당 없음» — the tenant cannot
 * order, which is a fact, not missing knowledge.
 */
function countCell(
  value: number | null | undefined,
  day: TosDaysDay,
  { notApplicable = false }: { notApplicable?: boolean } = {},
): string {
  if (value != null) return value.toLocaleString('ko-KR');
  if (notApplicable) return '해당 없음';
  return day.boot === 'ok' ? UNKNOWN : '—';
}

/** One realized figure — sign, hue and word, with the fallback basis named. */
function DayMoney({ day, signalOnly }: { day: TosDaysDay; signalOnly: boolean }) {
  if (day.pnl_krw == null) {
    return (
      <span className="text-slate-500 dark:text-slate-400">
        {signalOnly ? '해당 없음' : day.boot === 'ok' ? UNKNOWN : '—'}
      </span>
    );
  }
  const figure = pnlFigure(day.pnl_krw);
  if (!figure) return <span className="text-slate-500 dark:text-slate-400">{UNKNOWN}</span>;
  return (
    <div className="space-y-0.5">
      <span className={PNL_CLASSES[figure.direction]}>
        <span className="font-semibold tabular-nums">{figure.signed}원</span>{' '}
        <span className="text-xs">{PNL_WORDS[figure.direction]}</span>
      </span>
      {day.pnl_has_limit_price_fallback === true && (
        <div className="text-xs text-slate-500 dark:text-slate-400">
          <Term name="ORDER_PRICE">일부 지정가 기준</Term>
        </div>
      )}
    </div>
  );
}

function BootCell({ day }: { day: TosDaysDay }) {
  if (day.boot === 'refused') {
    return (
      <div className="space-y-0.5">
        <Badge tone="warn">{bootLabel(day.boot)}</Badge>
        {/* The exporter's own sentence, verbatim — a paraphrase would be this
            bundle's claim about why the boot refused, not the runtime's. */}
        {day.boot_reason ? (
          <div className="text-xs text-amber-700 dark:text-amber-300">{day.boot_reason}</div>
        ) : null}
      </div>
    );
  }
  return (
    <span className={day.boot === 'ok' ? '' : 'text-slate-500 dark:text-slate-400'}>
      {bootLabel(day.boot)}
    </span>
  );
}

function DayRow({ day, signalOnly }: { day: TosDaysDay; signalOnly: boolean }) {
  const warning = isWarningDay(day);
  const breakdown = exitBreakdown(day);
  const warnings = dayWarnings(day);
  return (
    <>
      <tr
        className={`block rounded-lg border border-slate-200 px-3 py-1 align-top lg:table-row lg:rounded-none lg:border-0 lg:border-t lg:px-0 lg:py-0 dark:border-slate-800 ${
          warning ? 'bg-amber-50 dark:bg-amber-950' : ''
        }`}
      >
        <th scope="row" className="block py-2 pr-3 text-left font-medium lg:table-cell">
          {sessionDayLabel(day.date ?? null)}
        </th>
        <td data-label="부팅" className={RESPONSIVE_CELL_CLASS}>
          <BootCell day={day} />
        </td>
        <td data-label="진입" className={`${RESPONSIVE_CELL_CLASS} tabular-nums lg:text-right`}>
          {countCell(day.entries, day)}
        </td>
        <td data-label="청산" className={`${RESPONSIVE_CELL_CLASS} lg:text-right`}>
          <div className="min-w-0">
            <span className="tabular-nums">{countCell(day.exits, day)}</span>
            {breakdown.length > 0 && (
              <span className="block text-xs text-slate-500 dark:text-slate-400">
                {breakdown.map((part) => `${part.label} ${part.count}`).join(' · ')}
              </span>
            )}
          </div>
        </td>
        <td data-label="왕복(승)" className={`${RESPONSIVE_CELL_CLASS} tabular-nums lg:text-right`}>
          <div className="min-w-0">
            {countCell(day.round_trips, day, { notApplicable: signalOnly })}
            {day.round_trips != null && (
              <span className="block text-xs text-slate-500 dark:text-slate-400">
                승 {day.wins == null ? UNKNOWN : day.wins}
              </span>
            )}
          </div>
        </td>
        <td data-label="손익" className={`${RESPONSIVE_CELL_CLASS} lg:text-right`}>
          <DayMoney day={day} signalOnly={signalOnly} />
        </td>
        <td
          data-label="보유"
          className={`${RESPONSIVE_CELL_CLASS} tabular-nums lg:text-right ${
            (day.holding_at_close ?? 0) > 0 ? 'font-medium text-amber-700 dark:text-amber-300' : ''
          }`}
        >
          {countCell(day.holding_at_close, day, { notApplicable: signalOnly })}
        </td>
        <td data-label="미해결" className={`${RESPONSIVE_CELL_CLASS} lg:pr-0 lg:text-right`}>
          {(day.unresolved ?? []).length === 0 ? (
            <span className="text-slate-500 dark:text-slate-400">
              {day.unresolved == null && day.boot !== 'ok' ? '—' : '없음'}
            </span>
          ) : (
            <span className="font-medium text-amber-700 dark:text-amber-300">
              {(day.unresolved ?? []).length}건
            </span>
          )}
        </td>
      </tr>
      {warning && (
        <tr className="block rounded-b-lg bg-amber-50 px-3 lg:table-row lg:px-0 dark:bg-amber-950">
          <td colSpan={8} className="block break-words pb-2 pr-3 lg:table-cell">
            <ul className="ml-4 list-disc space-y-0.5 text-xs text-amber-900 dark:text-amber-100">
              {warnings.map((sentence) => (
                <li key={sentence}>{sentence}</li>
              ))}
            </ul>
          </td>
        </tr>
      )}
    </>
  );
}

/** One tenant's day table, with its own totals as the footer row. */
function DayTable({ tenant }: { tenant: TosDaysTenant }) {
  const signalOnly = tenant.role === 'signal_only';
  const totals = tenant.totals;
  return (
    <div className="min-w-0 lg:overflow-x-auto">
      <table className="block w-full min-w-0 text-left text-sm lg:table">
        <caption className="sr-only">
          {tenant.label ?? tenant.tenant ?? 'tenant'} 의 날짜별 부팅 · 진입 · 청산 · 왕복(승) ·
          손익 · 보유 · 미해결
        </caption>
        <thead className="hidden text-xs uppercase text-slate-500 lg:table-header-group dark:text-slate-400">
          <tr>
            <th scope="col" className="py-2 pr-3">날짜</th>
            <th scope="col" className="py-2 pr-3">부팅</th>
            <th scope="col" className="py-2 pr-3">진입</th>
            <th scope="col" className="py-2 pr-3">청산</th>
            <th scope="col" className="py-2 pr-3">왕복(승)</th>
            <th scope="col" className="py-2 pr-3">손익</th>
            <th scope="col" className="py-2 pr-3">보유</th>
            <th scope="col" className="py-2">미해결</th>
          </tr>
        </thead>
        <tbody className="block space-y-3 lg:table-row-group lg:space-y-0">
          {(tenant.days ?? []).map((day) => (
            <DayRow key={day.date ?? 'unknown'} day={day} signalOnly={signalOnly} />
          ))}
          {totals && (
            <tr className="block rounded-lg border-2 border-slate-300 px-3 py-1 font-medium lg:table-row lg:rounded-none lg:border-0 lg:border-t-2 lg:px-0 lg:py-0 dark:border-slate-600">
              <th scope="row" className="block py-2 pr-3 text-left lg:table-cell">합계</th>
              <td data-label="깨끗한 날" className={`${RESPONSIVE_CELL_CLASS} text-xs font-normal text-slate-500 dark:text-slate-400`}>
                깨끗한 날 {totals.days_clean ?? UNKNOWN} / {totals.days_total ?? UNKNOWN}
              </td>
              <td data-label="진입" className={`${RESPONSIVE_CELL_CLASS} text-slate-500 dark:text-slate-400`}>—</td>
              <td data-label="청산" className={`${RESPONSIVE_CELL_CLASS} text-slate-500 dark:text-slate-400`}>—</td>
              <td data-label="왕복(승)" className={`${RESPONSIVE_CELL_CLASS} tabular-nums lg:text-right`}>
                <div>
                  {totals.round_trips == null ? (
                    <span className="text-slate-500 dark:text-slate-400">
                      {signalOnly ? '해당 없음' : UNKNOWN}
                    </span>
                  ) : (
                    <>
                      {totals.round_trips.toLocaleString('ko-KR')}
                      <span className="block text-xs font-normal text-slate-500 dark:text-slate-400">
                        승 {totals.wins == null ? UNKNOWN : totals.wins}
                      </span>
                    </>
                  )}
                </div>
              </td>
              <td data-label="손익" className={`${RESPONSIVE_CELL_CLASS} lg:text-right`}>
                {totals.pnl_krw == null ? (
                  <span className="font-normal text-slate-500 dark:text-slate-400">
                    {signalOnly ? '해당 없음' : UNKNOWN}
                  </span>
                ) : (
                  <TenantMoney value={totals.pnl_krw} />
                )}
              </td>
              <td data-label="보유" className={`${RESPONSIVE_CELL_CLASS} text-slate-500 dark:text-slate-400`}>—</td>
              <td className="hidden lg:table-cell" />
            </tr>
          )}
        </tbody>
      </table>
      {(tenant.days ?? []).length === 0 && (
        <p className="py-3 text-sm text-slate-500 dark:text-slate-400">이 기간의 기록이 없습니다.</p>
      )}
    </div>
  );
}

/** A realized figure with its sign, hue and word — never colour alone. */
function TenantMoney({ value }: { value: number | null | undefined }) {
  const figure = pnlFigure(value);
  if (!figure) return <span className="text-slate-500 dark:text-slate-400">{UNKNOWN}</span>;
  return (
    <span className={PNL_CLASSES[figure.direction]}>
      <span className="font-semibold tabular-nums">{figure.signed}원</span>{' '}
      <span className="text-xs">{PNL_WORDS[figure.direction]}</span>
    </span>
  );
}

/**
 * The window's totals — one line per transport, strategy tenants only.
 *
 * Grouped, never merged: a KIS mock fill and a synthetic fill are different
 * kinds of money, and one figure spanning both would claim they are the same.
 * The canary and the signal-only tenants are not in these lines at all.
 */
function TotalsBlock({ document }: { document: TosDaysDocument }) {
  const totals = journalTotals(strategyTenants(document));
  if (totals.length === 0) return null;
  return (
    <div className="space-y-1 rounded-lg border border-slate-200 p-3 dark:border-slate-800">
      <h3 className="text-sm font-semibold">전략 합계</h3>
      <ul className="space-y-1 text-sm">
        {totals.map((line) => (
          <li key={line.transport ?? 'unknown'} className="flex flex-wrap items-baseline gap-x-2">
            <Badge tone="neutral">{transportLabel(line.transport)}</Badge>
            <span className="text-xs text-slate-500 dark:text-slate-400">
              전략 tenant {line.tenants}개
            </span>
            <span className="tabular-nums">
              왕복 {line.round_trips == null ? UNKNOWN : line.round_trips.toLocaleString('ko-KR')} ·
              승 {line.wins == null ? UNKNOWN : line.wins.toLocaleString('ko-KR')}
            </span>
            <TenantMoney value={line.pnl_krw} />
            <span className="text-xs text-slate-500 dark:text-slate-400">
              깨끗한 날 {line.days_clean == null ? UNKNOWN : line.days_clean} /{' '}
              {line.days_total == null ? UNKNOWN : line.days_total}
            </span>
            {document.pnl_basis_note && (
              <span className="text-xs text-slate-500 dark:text-slate-400">
                · {document.pnl_basis_note}
              </span>
            )}
          </li>
        ))}
      </ul>
      <p className="text-xs text-slate-500 dark:text-slate-400">
        카나리아 · 신호만 tenant 는 합계에 넣지 않고, 서로 다른 전송 경로의 손익도 더하지
        않습니다.
      </p>
    </div>
  );
}

/**
 * «며칠 동안 무엇을 사고팔았고 얼마였고 무엇이 안 닫혔나» — the trading journal.
 *
 * One block per strategy tenant, one row per trading day, from a document the
 * host exports after the close (`sts tos day --json`) and the Control Plane
 * reads purely as a file — this panel never reaches the kernel, the session
 * stores, or a broker, and nothing here can issue a command.
 *
 * Three rules hold across the section: a day the tenant did not run shows
 * «—», never zeros; a warning day (something still held, or an unresolved
 * order) is amber AND unfolds its reasons as sentences, so the hue carries
 * nothing alone; and the totals are per transport, strategy tenants only —
 * the canary and the signal-only tenants sit folded below, outside every sum.
 */
export default function DaysJournal({ read }: { read: DaysRead }) {
  const { state, document, response, authError } = read;
  const warning = state !== 'ready' && state !== 'loading';
  const strategy = strategyTenants(document);
  const folded = foldedTenants(document);
  const clean = cleanDays(strategy);
  const sha = shortSha(document?.revision?.sha);

  return (
    <section
      aria-label="거래 일지"
      className="min-w-0 space-y-4 rounded-xl border border-slate-200 bg-white p-4 sm:p-5 dark:border-slate-800 dark:bg-slate-900"
    >
      <div className="min-w-0">
        <h2 className="font-semibold">거래 일지</h2>
        <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
          며칠 동안 무엇을 사고팔았고 얼마였고 무엇이 안 닫혔나 — tenant 별 · 날짜별로 봅니다.
        </p>
      </div>

      <div
        role={warning ? 'alert' : 'status'}
        className={`rounded-lg border p-3 text-sm ${
          warning
            ? 'border-amber-300 bg-amber-50 text-amber-900 dark:border-amber-800 dark:bg-amber-950 dark:text-amber-100'
            : 'border-slate-200 bg-slate-50 dark:border-slate-800 dark:bg-slate-950'
        }`}
      >
        <p className="font-semibold">{authError ? '조회 인증을 확인해 주세요' : labels[state]}</p>
        {(authError || hints[state]) && (
          <p className="mt-1">
            {authError ? 'API 키 또는 접근 권한을 확인한 후 다시 조회해 주세요.' : hints[state]}
          </p>
        )}
        <p className="mt-2 text-xs">
          {document?.generated_at ? `납품 시각 ${document.generated_at}` : '납품 시각 알 수 없음'}
          {response?.age_seconds != null ? ` · ${ageLabel(response.age_seconds)}` : ''}
        </p>
      </div>

      {document && (
        <>
          <div className="flex flex-wrap items-center gap-x-3 gap-y-2 text-sm">
            {document.revision == null ? (
              <Badge tone="neutral">리비전 알 수 없음</Badge>
            ) : document.revision.pinned === true ? (
              <Badge tone="neutral">고정 리비전 {sha ?? '알 수 없음'}</Badge>
            ) : (
              <AttentionMark>
                고정 안 됨{sha ? ` · ${sha}` : ''} — 이 기간의 기록이 한 코드에서 나온 것이 아닙니다
              </AttentionMark>
            )}
            <span className="tabular-nums">{windowLabel(document.window)}</span>
            <span className="tabular-nums">
              깨끗한 날 {clean.clean == null ? UNKNOWN : clean.clean} /{' '}
              {clean.total == null ? UNKNOWN : clean.total}
            </span>
            <span className="text-xs text-slate-500 dark:text-slate-400">(전략 tenant 기준)</span>
          </div>
          {document.pnl_basis_note && (
            <p className="text-xs text-slate-500 dark:text-slate-400">
              모든 손익은 {document.pnl_basis_note}입니다.
            </p>
          )}

          {strategy.map((tenant) => (
            <div key={tenant.tenant ?? tenant.symbol} className="min-w-0 space-y-2">
              <div className="flex flex-wrap items-center gap-2">
                <Badge tone="neutral">{roleLabel(tenant.role)}</Badge>
                <Badge tone="neutral">{transportLabel(tenant.transport)}</Badge>
                <h3 className="font-semibold">
                  {tenant.label ?? tenant.tenant ?? '이름 없는 tenant'}
                  {tenant.symbol ? (
                    <span className="ml-1 text-sm font-normal text-slate-500 dark:text-slate-400">
                      {tenant.symbol}
                    </span>
                  ) : null}
                </h3>
              </div>
              <DayTable tenant={tenant} />
            </div>
          ))}

          <TotalsBlock document={document} />

          {folded.map((tenant) => (
            <details
              key={tenant.tenant ?? tenant.symbol}
              className="min-w-0 rounded-lg border border-slate-200 p-3 dark:border-slate-800"
            >
              <summary className="flex min-h-11 cursor-pointer flex-wrap items-center gap-2 text-sm sm:min-h-0">
                <Badge tone="neutral">{roleLabel(tenant.role)}</Badge>
                <Badge tone="neutral">{transportLabel(tenant.transport)}</Badge>
                <span className="font-medium">
                  {tenant.label ?? tenant.tenant ?? '이름 없는 tenant'}
                  {tenant.symbol ? (
                    <span className="ml-1 text-slate-500 dark:text-slate-400">{tenant.symbol}</span>
                  ) : null}
                </span>
                <span className="text-xs text-slate-500 dark:text-slate-400">
                  접혀 있습니다 · 합계에서 뺐습니다
                </span>
              </summary>
              <div className="mt-3">
                <DayTable tenant={tenant} />
              </div>
            </details>
          ))}
        </>
      )}

      <AsOf>
        카나리아 · 신호만 tenant 는 접혀 있고 합계에서 뺐습니다. 서로 다른 전송 경로(KIS 모의 ·
        합성)의 손익은 더하지 않습니다. 손익은 수수료·세금·슬리피지 전이고, 미해결 주문은 어떤
        손익에도 들어 있지 않습니다. 부팅이 거부된 날의 사유는 납품 도구가 쓴 문장 그대로입니다.
      </AsOf>
    </section>
  );
}
