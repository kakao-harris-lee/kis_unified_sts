"use client";

import {
  HISTORY_NOTE,
  bootLabel,
  cleanDays,
  cleanDaysLabel,
  dayNotes,
  exitBreakdown,
  foldedTenants,
  isMeasuredDay,
  isRunningDay,
  isWarningDay,
  journalTotals,
  roleLabel,
  shortSha,
  strategyTenants,
  tenantAlerts,
  transportLabel,
  windowLabel,
  type DaysState,
  type TosDaysDay,
  type TosDaysDocument,
  type TosDaysTenant,
} from '@/lib/dashboard/tosDays';
import {
  LEGACY_STOCK_INSTRUMENT,
  sessionDayLabel,
  type TosSessionEntry,
} from '@/lib/dashboard/tosBars';
import { PNL_CLASSES, PNL_WORDS, UNKNOWN, pnlFigure } from '@/lib/dashboard/tosMoney';
import { AsOf, AttentionMark, Badge, ageLabel } from './marks';
import { RESPONSIVE_CELL_CLASS } from './responsive';
import Term from './Term';
import type { DaysRead, SessionsRead } from './queries';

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
  missing: '호스트가 장 마감 뒤 `sts tos export-days` 로 만들면 이 화면에 나타납니다.',
  unreadable: '납품된 파일의 경로와 접근 권한을 확인해 주세요. 파일 내용의 문제가 아닙니다.',
  invalid: '납품 도구와 조회 서비스의 형식을 확인해 주세요.',
  unsupported: '납품 도구와 조회 서비스의 버전을 확인해 주세요.',
  unknown: '값이 없으면 알 수 없음으로 표시합니다.',
  ready: '',
};

/**
 * A count cell. `null` on a day the tenant measured something — a finished or
 * a running session — is «알 수 없음»; on a day it did not run or was refused
 * it is «—», because there was no session to count. On a signal-only tenant
 * the trading columns are «해당 없음» — the tenant cannot order, which is a
 * fact, not missing knowledge.
 */
function countCell(
  value: number | null | undefined,
  day: TosDaysDay,
  { notApplicable = false }: { notApplicable?: boolean } = {},
): string {
  if (value != null) return value.toLocaleString('ko-KR');
  if (notApplicable) return '해당 없음';
  return isMeasuredDay(day) ? UNKNOWN : '—';
}

/** One realized figure — sign, hue and word, with the fallback basis named. */
function DayMoney({ day, signalOnly }: { day: TosDaysDay; signalOnly: boolean }) {
  if (day.pnl_krw == null) {
    return (
      <span className="text-slate-500 dark:text-slate-400">
        {signalOnly ? '해당 없음' : isMeasuredDay(day) ? UNKNOWN : '—'}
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
  // A session that has not finished is «진행 중» and nothing more: it is
  // neither a clean day nor a dirty one, and the raw word `running` on the row
  // read as a status code rather than as «아직 모른다».
  if (isRunningDay(day)) return <Badge tone="neutral">{bootLabel(day.boot)}</Badge>;
  return (
    <span className={day.boot === 'ok' ? '' : 'text-slate-500 dark:text-slate-400'}>
      {bootLabel(day.boot)}
    </span>
  );
}

/** The 미해결 cell — «없음» only when the document actually says zero. */
function UnresolvedCell({ day }: { day: TosDaysDay }) {
  if (day.unresolved == null) {
    return (
      <span className="text-slate-500 dark:text-slate-400">
        {isMeasuredDay(day) ? UNKNOWN : '—'}
      </span>
    );
  }
  if (day.unresolved.length === 0) {
    return <span className="text-slate-500 dark:text-slate-400">없음</span>;
  }
  return (
    <span className="font-medium text-amber-700 dark:text-amber-300">
      {day.unresolved.length}건
    </span>
  );
}

interface DaySessionTarget {
  session: string;
  count: number;
  position: number;
}

function sameTenantSession(tenant: TosDaysTenant, entry: TosSessionEntry): boolean {
  if ((tenant.role === 'strategy' || tenant.role === 'canary') && entry.kind === 'stock' && tenant.symbol) {
    return (entry.instrument ?? LEGACY_STOCK_INSTRUMENT) === tenant.symbol;
  }
  if (tenant.role === 'signal_only' && entry.kind === 'futures') {
    const direction = tenant.tenant?.endsWith('-long')
      ? 'LONG'
      : tenant.tenant?.endsWith('-short')
        ? 'SHORT'
        : null;
    return direction != null && entry.direction === direction;
  }
  return false;
}

function daySessionTarget(
  tenant: TosDaysTenant,
  day: TosDaysDay,
  sessions: SessionsRead | undefined,
): DaySessionTarget | null {
  if (!day.date || !sessions || sessions.failed) return null;
  const matches = sessions.sessions.filter(
    (entry) => entry.date === day.date && sameTenantSession(tenant, entry),
  );
  if (matches.length === 1) return { session: matches[0].session, count: 1, position: 1 };
  if (matches.length < 2 || matches.some((entry) => entry.run == null)) return null;
  const ordered = [...matches].sort((left, right) => (left.run ?? 0) - (right.run ?? 0));
  if (ordered[ordered.length - 1].run === ordered[ordered.length - 2].run) return null;
  const selected = ordered[ordered.length - 1];
  return { session: selected.session, count: matches.length, position: matches.length };
}

function DayRow({
  day,
  signalOnly,
  target,
  onSelect,
}: {
  day: TosDaysDay;
  signalOnly: boolean;
  target: DaySessionTarget | null;
  onSelect?: (session: string) => void;
}) {
  const warning = isWarningDay(day);
  const running = isRunningDay(day);
  const breakdown = exitBreakdown(day);
  const notes = dayNotes(day);
  return (
    <>
      <tr
        role="row"
        className={`block rounded-lg border border-slate-200 px-3 py-1 align-top lg:table-row lg:rounded-none lg:border-0 lg:border-t lg:px-0 lg:py-0 dark:border-slate-800 ${
          warning ? 'bg-amber-50 dark:bg-amber-950' : ''
        }`}
      >
        <th role="rowheader" scope="row" className="block py-2 pr-3 text-left font-medium lg:table-cell">
          {sessionDayLabel(day.date ?? null)}
          {target && onSelect && (
            <span className="block lg:ml-2 lg:inline">
              <a
                href="#tos-bars-evidence"
                onClick={() => {
                  onSelect(target.session);
                  window.setTimeout(() => {
                    document.getElementById('tos-bars-evidence')?.focus({ preventScroll: true });
                  }, 0);
                }}
                className="inline-flex min-h-11 items-center rounded-sm text-xs font-normal text-slate-600 underline decoration-dotted underline-offset-2 outline-none focus-visible:ring-2 focus-visible:ring-slate-500 sm:min-h-0 dark:text-slate-300"
              >
                이 날의 봉 근거 보기
              </a>
              {target.count > 1 && (
                <span className="ml-1 text-xs font-normal text-slate-500 dark:text-slate-400">
                  {target.count}개 중 {target.position}번째
                </span>
              )}
            </span>
          )}
        </th>
        <td role="cell" data-label="부팅" className={RESPONSIVE_CELL_CLASS}>
          <BootCell day={day} />
        </td>
        <td role="cell" data-label="진입" className={`${RESPONSIVE_CELL_CLASS} tabular-nums lg:text-right`}>
          {countCell(day.entries, day)}
        </td>
        <td role="cell" data-label="청산" className={`${RESPONSIVE_CELL_CLASS} lg:text-right`}>
          <div className="min-w-0">
            <span className="tabular-nums">{countCell(day.exits, day)}</span>
            {breakdown.length > 0 && (
              <span className="block text-xs text-slate-500 dark:text-slate-400">
                {breakdown.map((part) => `${part.label} ${part.count}`).join(' · ')}
              </span>
            )}
          </div>
        </td>
        <td role="cell" data-label="왕복(승)" className={`${RESPONSIVE_CELL_CLASS} tabular-nums lg:text-right`}>
          <div className="min-w-0">
            {countCell(day.round_trips, day, { notApplicable: signalOnly })}
            {day.round_trips != null && (
              <span className="block text-xs text-slate-500 dark:text-slate-400">
                승 {day.wins == null ? UNKNOWN : day.wins}
              </span>
            )}
          </div>
        </td>
        <td role="cell" data-label="손익" className={`${RESPONSIVE_CELL_CLASS} lg:text-right`}>
          <DayMoney day={day} signalOnly={signalOnly} />
        </td>
        <td
          role="cell"
          data-label="보유"
          className={`${RESPONSIVE_CELL_CLASS} tabular-nums lg:text-right ${
            // A holding inside a session that has not ended is the strategy
            // working, so it is not marked — only one left behind is.
            !running && (day.holding_at_close ?? 0) > 0
              ? 'font-medium text-amber-700 dark:text-amber-300'
              : ''
          }`}
        >
          {countCell(day.holding_at_close, day, { notApplicable: signalOnly })}
        </td>
        <td role="cell" data-label="미해결" className={`${RESPONSIVE_CELL_CLASS} lg:pr-0 lg:text-right`}>
          <UnresolvedCell day={day} />
        </td>
      </tr>
      {notes.length > 0 && (
        <tr
          role="row"
          className={`block rounded-b-lg px-3 lg:table-row lg:px-0 ${
            warning ? 'bg-amber-50 dark:bg-amber-950' : ''
          }`}
        >
          <td role="cell" colSpan={8} className="block break-words pb-2 pr-3 lg:table-cell">
            <ul
              className={`ml-4 list-disc space-y-0.5 text-xs ${
                warning
                  ? 'text-amber-900 dark:text-amber-100'
                  : 'text-slate-600 dark:text-slate-300'
              }`}
            >
              {notes.map((sentence, index) => (
                <li key={`${index}-${sentence}`}>{sentence}</li>
              ))}
            </ul>
          </td>
        </tr>
      )}
    </>
  );
}

/**
 * The lines above a tenant's table — what stands beside no date row.
 *
 * Three sources, and the split between the first two is the point: an `error`
 * or an item whose `taints` is true changes this window's clean-day count and
 * is warned about; an item whose `taints` is false is on the list and changes
 * nothing, so it is filed as «이력». Warning on both alike is what pinned the
 * canary's clean days at zero.
 */
function TenantAlerts({ tenant }: { tenant: TosDaysTenant }) {
  const { warnings, history, generations } = tenantAlerts(tenant);
  if (warnings.length === 0 && history.length === 0 && generations.length === 0) return null;
  return (
    <div className="min-w-0 space-y-2">
      {warnings.length > 0 && (
        <div
          role="alert"
          className="min-w-0 space-y-1 rounded-lg border border-amber-300 bg-amber-50 p-3 text-sm text-amber-900 dark:border-amber-800 dark:bg-amber-950 dark:text-amber-100"
        >
          <p className="font-semibold">이 구간의 깨끗한 날 수를 바꾸는 것 {warnings.length}건</p>
          <ul className="ml-4 list-disc space-y-0.5 break-words text-xs">
            {warnings.map((sentence, index) => (
              <li key={`${index}-${sentence}`}>{sentence}</li>
            ))}
          </ul>
        </div>
      )}
      {history.length > 0 && (
        <details className="min-w-0 rounded-lg border border-slate-200 p-3 text-sm dark:border-slate-800">
          <summary className="flex min-h-11 cursor-pointer flex-wrap items-center gap-2 sm:min-h-0">
            <Badge tone="neutral">이력 {history.length}건</Badge>
            <span className="text-xs text-slate-500 dark:text-slate-400">{HISTORY_NOTE}</span>
          </summary>
          <ul className="ml-4 mt-2 list-disc space-y-0.5 break-words text-xs text-slate-600 dark:text-slate-300">
            {history.map((sentence, index) => (
              <li key={`${index}-${sentence}`}>{sentence}</li>
            ))}
          </ul>
        </details>
      )}
      {generations.length > 0 && (
        <div className="min-w-0 rounded-lg border border-slate-200 p-3 text-sm dark:border-slate-800">
          <p className="font-medium">잎 세대 {generations.length}개 — 구간 중 규칙이 바뀌었습니다</p>
          <ul className="ml-4 mt-1 list-disc space-y-0.5 break-words text-xs text-slate-600 dark:text-slate-300">
            {generations.map((sentence, index) => (
              <li key={`${index}-${sentence}`}>{sentence}</li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}

/** One tenant's day table, with its own totals as the footer row. */
function DayTable({
  tenant,
  sessions,
  onSelect,
}: {
  tenant: TosDaysTenant;
  sessions?: SessionsRead;
  onSelect?: (session: string) => void;
}) {
  const signalOnly = tenant.role === 'signal_only';
  const totals = tenant.totals;
  return (
    <div className="min-w-0 lg:overflow-x-auto">
      {/* Every role is written out: the cells become `display:block` at phone
          width, which drops the implicit table semantics in some browsers. */}
      <table role="table" className="block w-full min-w-0 text-left text-sm lg:table">
        <caption className="sr-only">
          {tenant.label ?? tenant.tenant ?? 'tenant'} 의 날짜별 부팅 · 진입 · 청산 · 왕복(승) ·
          손익 · 보유 · 미해결
        </caption>
        <thead role="rowgroup" className="hidden text-xs uppercase text-slate-500 lg:table-header-group dark:text-slate-400">
          <tr role="row">
            <th role="columnheader" scope="col" className="py-2 pr-3">날짜</th>
            <th role="columnheader" scope="col" className="py-2 pr-3">부팅</th>
            <th role="columnheader" scope="col" className="py-2 pr-3">진입</th>
            <th role="columnheader" scope="col" className="py-2 pr-3">청산</th>
            <th role="columnheader" scope="col" className="py-2 pr-3">왕복(승)</th>
            <th role="columnheader" scope="col" className="py-2 pr-3">손익</th>
            <th role="columnheader" scope="col" className="py-2 pr-3">보유</th>
            <th role="columnheader" scope="col" className="py-2">미해결</th>
          </tr>
        </thead>
        <tbody role="rowgroup" className="block space-y-3 lg:table-row-group lg:space-y-0">
          {(tenant.days ?? []).map((day, index) => (
            <DayRow
              key={`${index}-${day.date ?? 'unknown'}`}
              day={day}
              signalOnly={signalOnly}
              target={daySessionTarget(tenant, day, sessions)}
              onSelect={onSelect}
            />
          ))}
          {totals && (
            <tr role="row" className="block rounded-lg border-2 border-slate-300 px-3 py-1 font-medium lg:table-row lg:rounded-none lg:border-0 lg:border-t-2 lg:px-0 lg:py-0 dark:border-slate-600">
              <th role="rowheader" scope="row" className="block py-2 pr-3 text-left lg:table-cell">합계</th>
              <td role="cell" data-label="부팅" className={`${RESPONSIVE_CELL_CLASS} text-slate-500 dark:text-slate-400`}>—</td>
              <td role="cell" data-label="진입" className={`${RESPONSIVE_CELL_CLASS} text-slate-500 dark:text-slate-400`}>—</td>
              <td role="cell" data-label="청산" className={`${RESPONSIVE_CELL_CLASS} text-slate-500 dark:text-slate-400`}>—</td>
              <td role="cell" data-label="왕복(승)" className={`${RESPONSIVE_CELL_CLASS} tabular-nums lg:text-right`}>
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
              <td role="cell" data-label="손익" className={`${RESPONSIVE_CELL_CLASS} lg:text-right`}>
                {totals.pnl_krw == null ? (
                  <span className="font-normal text-slate-500 dark:text-slate-400">
                    {signalOnly ? '해당 없음' : UNKNOWN}
                  </span>
                ) : (
                  <TenantMoney value={totals.pnl_krw} />
                )}
              </td>
              <td
                role="cell"
                data-label="깨끗한 날"
                colSpan={2}
                className={`${RESPONSIVE_CELL_CLASS} text-xs font-normal text-slate-500 lg:text-right dark:text-slate-400`}
              >
                {cleanDaysLabel(cleanDays([tenant]))}
              </td>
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
 * The canary and the signal-only tenants are not in these lines at all. The
 * clean-day figure is counted by DATE over that transport's tenants, so two
 * tenants running five days is five days and not ten.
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
              {cleanDaysLabel(line.days)}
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
        않습니다. 깨끗한 날은 날짜로 셉니다 — tenant 마다의 수를 더하지 않습니다.
      </p>
    </div>
  );
}

/** The role and transport chips a tenant's block and its disclosure share. */
function TenantBadges({ tenant }: { tenant: TosDaysTenant }) {
  return (
    <>
      <Badge tone="neutral">{roleLabel(tenant.role)}</Badge>
      <Badge tone="neutral">{transportLabel(tenant.transport)}</Badge>
    </>
  );
}

/** The tenant's own name, with its symbol beside it when the document has one. */
function tenantName(tenant: TosDaysTenant): string {
  return tenant.label ?? tenant.tenant ?? '이름 없는 tenant';
}

/**
 * «며칠 동안 무엇을 사고팔았고 얼마였고 무엇이 안 닫혔나» — the trading journal.
 *
 * One block per strategy tenant, one row per trading day, from a document the
 * host exports after the close (`sts tos export-days` → `days/window.json`)
 * and the Control Plane reads purely as a file — this panel never reaches the
 * kernel, the session stores, or a broker, and nothing here can issue a
 * command.
 *
 * Four rules hold across the section: a day the tenant did not run shows «—»,
 * never zeros; the judgement is the document's own `clean`, so an amber row
 * AND its sentences come from one decision rather than from this bundle
 * guessing at a holding of zero; a day still running is «진행 중» and counted
 * nowhere; and the totals are per transport, strategy tenants only — the
 * canary and the signal-only tenants sit folded below, outside every sum.
 */
export default function DaysJournal({
  read,
  sessions,
  onSelect,
}: {
  read: DaysRead;
  sessions?: SessionsRead;
  onSelect?: (session: string) => void;
}) {
  const { state, document, response, authError } = read;
  const warning = state !== 'ready' && state !== 'loading';
  const strategy = strategyTenants(document);
  const folded = foldedTenants(document);
  const clean = cleanDays(strategy);
  const sha = shortSha(document?.revision?.sha);
  const unreadableSessions = document?.revision?.unreadable_sessions ?? 0;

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
            {/* A session nobody could read is not a session that agreed, so the
                strip says how many rather than letting `pinned` carry it
                alone (contract note ⑭). */}
            {unreadableSessions > 0 && (
              <AttentionMark>
                리비전을 읽지 못한 세션 {unreadableSessions}개 — 고정 여부를 확정할 수 없습니다
              </AttentionMark>
            )}
            <span className="tabular-nums">{windowLabel(document.window)}</span>
            <span className="tabular-nums">{cleanDaysLabel(clean)}</span>
            <span className="text-xs text-slate-500 dark:text-slate-400">
              (전략 tenant 의 날짜 기준)
            </span>
          </div>
          {document.pnl_basis_note && (
            <p className="text-xs text-slate-500 dark:text-slate-400">
              모든 손익은 {document.pnl_basis_note}입니다.
            </p>
          )}

          {strategy.map((tenant, index) => (
            <div
              key={`${index}-${tenant.tenant ?? tenant.symbol ?? 'tenant'}`}
              className="min-w-0 space-y-2"
            >
              <div className="flex flex-wrap items-center gap-2">
                <TenantBadges tenant={tenant} />
                <h3 className="font-semibold">
                  {tenantName(tenant)}
                  {tenant.symbol ? (
                    <span className="ml-1 text-sm font-normal text-slate-500 dark:text-slate-400">
                      {tenant.symbol}
                    </span>
                  ) : null}
                </h3>
              </div>
              <TenantAlerts tenant={tenant} />
              <DayTable tenant={tenant} sessions={sessions} onSelect={onSelect} />
            </div>
          ))}

          <TotalsBlock document={document} />

          {folded.map((tenant, index) => (
            <details
              key={`${index}-${tenant.tenant ?? tenant.symbol ?? 'tenant'}`}
              className="min-w-0 rounded-lg border border-slate-200 p-3 dark:border-slate-800"
            >
              <summary className="flex min-h-11 cursor-pointer flex-wrap items-center gap-2 text-sm sm:min-h-0">
                <TenantBadges tenant={tenant} />
                <span className="font-medium">
                  {tenantName(tenant)}
                  {tenant.symbol ? (
                    <span className="ml-1 text-slate-500 dark:text-slate-400">{tenant.symbol}</span>
                  ) : null}
                </span>
                {/* A tenant whose own block carries a warning must say so while
                    folded — a disclosure nobody opens hides exactly the line
                    that says the numbers inside cannot be counted. */}
                {tenantAlerts(tenant).warnings.length > 0 && (
                  <AttentionMark>확인 필요</AttentionMark>
                )}
                <span className="text-xs text-slate-500 dark:text-slate-400">
                  접혀 있습니다 · 합계에서 뺐습니다
                </span>
              </summary>
              <div className="mt-3 space-y-2">
                <TenantAlerts tenant={tenant} />
                <DayTable tenant={tenant} sessions={sessions} onSelect={onSelect} />
              </div>
            </details>
          ))}
        </>
      )}

      <AsOf>
        카나리아 · 신호만 tenant 는 접혀 있고 합계에서 뺐습니다. 서로 다른 전송 경로(KIS 모의 ·
        합성)의 손익은 더하지 않습니다. 손익은 수수료·세금·슬리피지 전이고, 미해결 주문은 어떤
        손익에도 들어 있지 않습니다. 부팅이 거부된 날의 사유는 납품 도구가 쓴 문장 그대로이고,
        아직 끝나지 않은 날은 «진행 중» 으로 두어 깨끗/더럽 어느 쪽으로도 세지 않습니다.
      </AsOf>
    </section>
  );
}
