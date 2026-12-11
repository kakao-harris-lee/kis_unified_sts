"use client";

import {
  HISTORY_NOTE,
  afterCostsExcludesNote,
  allFillStatesZero,
  bootLabel,
  cleanDaysLabel,
  costAbsenceLabel,
  costAbsences,
  costAmountLabel,
  dayNotes,
  exitBreakdown,
  fillStateItems,
  foldedTenants,
  hasCostFigures,
  isMeasuredDay,
  isRunningDay,
  isWarningDay,
  isWarningStopVerdict,
  precisionLabel,
  priceDifferenceLabel,
  priceLabel,
  riskCountLabel,
  riskMoneyLabel,
  riskPnlLabel,
  roleLabel,
  shortSha,
  sideLabel,
  stopVerdictLabel,
  stopVerdictReason,
  strategyTenants,
  tenantAlerts,
  transportLabel,
  windowLabel,
  type CostAbsence,
  type CostCell,
  type DaysState,
  type TosDaysBrokerFlatRelease,
  type TosDaysBrokerFlatReleaseRefusal,
  type TosDaysCostAssumptions,
  type TosDaysDay,
  type TosDaysDocument,
  type TosDaysExitEvaluability,
  type TosDaysFillStates,
  type TosDaysGenerationRisk,
  type TosDaysPricePath,
  type TosDaysRiskStageProof,
  type TosDaysStopExecution,
  type TosDaysStopFiring,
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

/** No age to show, because the document names no generation time (#1358). */
const GENERATED_AT_UNKNOWN = '생성 시각 미상';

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

/**
 * One cell of a tenant's window totals, exactly as the exporter wrote it.
 *
 * «—» means the document carries no figure — an export written before these
 * cells existed, or a window whose rows could not all be counted. The page
 * never adds the day rows up itself: the CLI, this tier and the screen must
 * read one number, and a second counter is a second answer (#1358).
 */
function totalCell(value: number | null | undefined): string {
  return value == null ? '—' : value.toLocaleString('ko-KR');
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

function AfterCostsExcludes({ assumptions }: { assumptions: TosDaysCostAssumptions | null | undefined }) {
  const note = afterCostsExcludesNote(assumptions);
  return note ? <span className="block text-xs font-normal text-slate-500 dark:text-slate-400">{note}</span> : null;
}

/**
 * One cost figure, or the word for why there is none.
 *
 * «미설정» is a claim about the CONFIG — the rate this cell needs is not set —
 * and it was wrong on every other empty cell: a futures tenant counts no costs
 * at all (`day_report.py:: _cost_cells(countable=False)`), and so does a day
 * that did not run or whose record nobody could read. Those read «—», the same
 * mark the exporter's own text uses, and the futures sell tax reads «해당 없음».
 */
function CostMoney({
  value,
  absence,
  pnl = false,
}: {
  value: number | null | undefined;
  absence: CostAbsence;
  pnl?: boolean;
}) {
  if (value == null) {
    return (
      <span className="font-normal text-slate-500 dark:text-slate-400">
        {costAbsenceLabel(absence)}
      </span>
    );
  }
  if (pnl) return <TenantMoney value={value} />;
  return <span className="tabular-nums">{costAmountLabel(value, absence)}</span>;
}

function AfterCostMoney({
  value,
  absence,
  assumptions,
}: {
  value: number | null | undefined;
  absence: CostAbsence;
  assumptions: TosDaysCostAssumptions | null | undefined;
}) {
  return (
    <span data-after-costs="true" className="block">
      <CostMoney value={value} absence={absence} pnl />
      <AfterCostsExcludes assumptions={assumptions} />
    </span>
  );
}

const COST_ASSUMPTION_LABELS: Record<string, string> = {
  commission_rate: '수수료율',
  sell_tax_rate: '매도 세율',
  slippage: '슬리피지',
};

function CostAssumptionsBlock({ assumptions }: { assumptions: TosDaysCostAssumptions }) {
  return (
    <div className="min-w-0 space-y-2 rounded-lg border border-slate-200 p-3 text-sm dark:border-slate-800">
      <h3 className="font-semibold">비용 가정</h3>
      {assumptions.contracts == null && <p className="text-xs text-slate-500 dark:text-slate-400">계약 가정 미설정</p>}
      {(assumptions.contracts ?? []).map((contract, index) => {
        const notApplicable = contract.sell_tax_applicable === false;
        // «해당 없음» already says the contract has no sell tax, so the trailing
        // clause is kept for the one shape it adds something to: a rate that is
        // set on a contract that does not apply it.
        const taxRate = contract.sell_tax_rate ?? (notApplicable ? '해당 없음' : '미설정');
        return (
          <div key={`${index}-${contract.contract ?? 'unknown'}`} className="min-w-0 break-words">
            <p className="font-medium">{contract.contract ?? '계약 미설정'}</p>
            <p className="mt-1 text-xs text-slate-600 dark:text-slate-300">
              수수료율 {contract.commission_rate ?? '미설정'} · 매도 세율 {taxRate} · 슬리피지 {contract.slippage ?? '미설정'}
              {notApplicable && contract.sell_tax_rate != null ? ' · 매도세 적용 안 함' : ''}
            </p>
            {(contract.unset?.length ?? 0) > 0 && (
              <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
                미설정: {(contract.unset ?? []).map((key) => COST_ASSUMPTION_LABELS[key] ?? key).join(' · ')}
              </p>
            )}
          </div>
        );
      })}
      <AfterCostsExcludes assumptions={assumptions} />
    </div>
  );
}

function GenerationRisks({
  tenant,
  assumptions,
}: {
  tenant: TosDaysTenant;
  assumptions: TosDaysCostAssumptions | null | undefined;
}) {
  const risks = (tenant.generations ?? []).filter((generation) => generation.risk != null);
  if (risks.length === 0) return null;
  return (
    <div className="min-w-0 space-y-2 rounded-lg border border-slate-200 p-3 text-sm dark:border-slate-800">
      <h4 className="font-medium">세대별 위험 — 비용 후 일별 손익 기준</h4>
      <AfterCostsExcludes assumptions={assumptions} />
      {risks.map((generation, index) => {
        const risk = generation.risk as TosDaysGenerationRisk;
        return (
          <div key={`${index}-${generation.tag ?? 'unknown'}`} className="min-w-0 break-words text-xs">
            <p className="font-medium">잎 {generation.tag ?? '세대 모름'} · <Term name="days_counted">대상 일수</Term> {riskCountLabel(risk.days_counted, '일')}</p>
            <p className="mt-1 text-slate-600 dark:text-slate-300">
              {/* MDD is a depth and the worst day is a PnL: the first carries
                  no sign (the exporter keeps it non-negative), the second's
                  sign is the whole fact. */}
              <Term name="MDD" /> {riskMoneyLabel(risk.mdd_krw)} · <Term name="worst_day">최악 일손익</Term> {riskPnlLabel(risk.worst_day_krw)} · <Term name="max_loss_streak">최장 연속 손실</Term> {riskCountLabel(risk.max_loss_streak_days, '일')}
            </p>
            {risk.basis_note && <p className="mt-1 text-slate-500 dark:text-slate-400">{risk.basis_note}</p>}
          </div>
        );
      })}
    </div>
  );
}

function FillStateList({ states }: { states: TosDaysFillStates }) {
  return (
    <ul className="flex flex-wrap gap-x-3 gap-y-1 text-xs text-slate-600 dark:text-slate-300">
      {fillStateItems(states).map((item) => (
        <li key={item.key}>
          {item.key === 'never_sent' ? <Term name="never_sent">{item.label}</Term> : item.key === 'partial' ? <Term name="partial_fill">부분</Term> : item.key === 'same_side_retries_estimated' ? <Term name="same_side_retries">{item.label}</Term> : item.label}{' '}
          {item.value == null ? '모름' : `${item.value.toLocaleString('ko-KR')}건`}
        </li>
      ))}
    </ul>
  );
}

function FillStatesBlock({ states }: { states: TosDaysFillStates }) {
  if (allFillStatesZero(states)) {
    return (
      <details className="rounded-lg border border-slate-200 p-2 dark:border-slate-800">
        <summary className="cursor-pointer text-xs">체결 상태 — 모두 0건</summary>
        <div className="mt-2"><FillStateList states={states} /></div>
      </details>
    );
  }
  return (
    <div className="space-y-1">
      <p className="text-xs font-medium">체결 상태</p>
      <FillStateList states={states} />
    </div>
  );
}

function FiringDetail({ firing }: { firing: TosDaysStopFiring }) {
  const warning = isWarningStopVerdict(firing.verdict);
  return (
    <li className="min-w-0 break-words rounded-lg border border-slate-200 p-2 dark:border-slate-800">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-medium">{firing.rule_id ?? '규칙 —'}</span>
        <span className="text-slate-500 dark:text-slate-400">잎 {firing.leaf_generation ?? '—'}</span>
        <Badge tone={warning ? 'warn' : 'neutral'}>{stopVerdictLabel(firing.verdict)}</Badge>
      </div>
      <dl className="mt-2 grid gap-2 text-xs sm:grid-cols-3">
        <div><dt className="text-slate-500 dark:text-slate-400">결정 봉 · 정밀도</dt><dd>{firing.decision_bar_id ?? '—'} · {precisionLabel(firing.decision_bar_precision)}</dd></div>
        <div><dt className="text-slate-500 dark:text-slate-400">전송 시각 · 정밀도</dt><dd>{firing.send_started_time ?? '—'} · {precisionLabel(firing.send_started_time_precision)}</dd></div>
        <div><dt className="text-slate-500 dark:text-slate-400">체결 관측 봉 · 정밀도</dt><dd>{firing.fill_observed_bar_id ?? '—'} · {precisionLabel(firing.fill_observed_bar_precision)}</dd></div>
      </dl>
    </li>
  );
}

function StopExecutionBlock({
  stop,
  boot,
}: {
  stop: TosDaysStopExecution;
  boot: string | null | undefined;
}) {
  const warning = isWarningStopVerdict(stop.verdict);
  const reason = stopVerdictReason(stop, boot);
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2 text-xs">
        <Term name="stop_execution" className="font-medium">손절 집행</Term>
        <Badge tone={warning ? 'warn' : 'neutral'}>{stopVerdictLabel(stop.verdict)}</Badge>
        {reason && <span className="text-slate-500 dark:text-slate-400">{reason}</span>}
      </div>
      {(stop.firings?.length ?? 0) > 0 && (
        <details className="rounded-lg border border-slate-200 p-2 dark:border-slate-800">
          <summary className="cursor-pointer text-xs">손절 발화 상세 {stop.firings?.length ?? 0}건</summary>
          <ul className="mt-2 space-y-2">
            {(stop.firings ?? []).map((firing, index) => <FiringDetail key={`${index}-${firing.rule_id ?? 'unknown'}`} firing={firing} />)}
          </ul>
        </details>
      )}
    </div>
  );
}

function PricePathsBlock({ paths }: { paths: TosDaysPricePath[] }) {
  if (paths.length === 0) return null;
  return (
    <details className="rounded-lg border border-slate-200 p-2 dark:border-slate-800">
      <summary className="cursor-pointer text-xs"><Term name="price_difference">가격 차이</Term> {paths.length}건 · 불리한 쪽이 양수</summary>
      <div className="mt-2 overflow-x-auto">
        <table className="w-full min-w-[42rem] text-left text-xs">
          <caption className="sr-only">결정가에서 전송가, 전송가에서 체결가로의 차이 — 불리한 쪽이 양수</caption>
          <thead className="text-slate-500 dark:text-slate-400">
            <tr><th className="py-1 pr-2">방향 · 결정 봉</th><th className="py-1 pr-2">결정가</th><th className="py-1 pr-2">전송가</th><th className="py-1 pr-2">체결가</th><th className="py-1 pr-2">결정→전송 (원 · bp)</th><th className="py-1">전송→체결 (원 · bp)</th></tr>
          </thead>
          <tbody>
            {paths.map((path, index) => (
              <tr key={`${index}-${path.decision_bar_id ?? 'unknown'}`} className="border-t border-slate-200 tabular-nums dark:border-slate-800">
                <th className="py-1 pr-2 font-medium">{sideLabel(path.side)} · {path.decision_bar_id ?? '—'}<span className="block font-normal text-slate-500 dark:text-slate-400">정밀도 {precisionLabel(path.decision_bar_precision)}</span></th>
                <td className="py-1 pr-2">{priceLabel(path.decision_price_krw)}</td>
                <td className="py-1 pr-2">{priceLabel(path.sent_price_krw)}</td>
                <td className="py-1 pr-2">{priceLabel(path.fill_price_krw)}</td>
                <td className="py-1 pr-2">{priceDifferenceLabel(path.decision_to_send_krw, '원')} · {priceDifferenceLabel(path.decision_to_send_bp, 'bp')}</td>
                <td className="py-1">{priceDifferenceLabel(path.send_to_fill_krw, '원')} · {priceDifferenceLabel(path.send_to_fill_bp, 'bp')}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </details>
  );
}

/**
 * The day's reservations released on a flat broker balance (DR-0006).
 *
 * The page does not recompute anything here: the exporter counted the
 * `BROKER_FLAT_RELEASE` evidence rows and this renders them. The summary says
 * what the ledger cannot, because the kernel writes the same transition cause
 * for a fill-proven release — so a reader who checks only the ledger row would
 * take this for an order-level proof of quantity.
 */
function BrokerFlatReleasesBlock({ releases }: { releases: TosDaysBrokerFlatRelease[] }) {
  if (releases.length === 0) return null;
  return (
    <details className="rounded-lg border border-amber-300 p-2 dark:border-amber-800">
      <summary className="cursor-pointer text-xs">
        <Term name="broker_flat_release">잔고 평탄으로 예약 해제</Term> {releases.length.toLocaleString('ko-KR')}건 · 체결 증명이 아니다
      </summary>
      <ul className="mt-2 space-y-1 text-xs text-slate-600 dark:text-slate-300">
        {releases.map((release, index) => (
          <li key={`${index}-${release.reservation_id ?? 'unknown'}`} className="break-all">
            예약 {release.reservation_id ?? '모름'} · 명령 {release.command_id ?? '모름'} · 원장 epoch{' '}
            {release.rcl_writer_epoch ?? '모름'} seq {release.rcl_last_seq ?? '모름'} · 잔고 두 읽기 간격{' '}
            {/* A null gap is «한 읽기를 읽지 못했다», not 0ms. */}
            {release.balance_reads_gap_ms == null ? '모름' : `${release.balance_reads_gap_ms.toLocaleString('ko-KR')}ms`}
          </li>
        ))}
      </ul>
    </details>
  );
}

/**
 * Releases the ledger REFUSED — attempts that ended that day refused.
 *
 * A separate key, not a flag on the release item, so `broker_flat_releases`
 * stays a count the page renders without filtering. The exporter decides which
 * attempts belong here; this only renders them. It does NOT say the reservation
 * is still held: the exporter never reads the ledger, so a later fill proof may
 * have released it. What it does say is that the day is not a clean one, which
 * is the exporter's own `clean` and the reason this block is the explanation.
 */
function BrokerFlatReleaseRefusalsBlock({ refusals }: { refusals: TosDaysBrokerFlatReleaseRefusal[] }) {
  if (refusals.length === 0) return null;
  return (
    <details className="rounded-lg border border-rose-300 p-2 dark:border-rose-800">
      <summary className="cursor-pointer text-xs">
        <Term name="broker_flat_release_refused">잔고 평탄 해제를 원장이 거부</Term> {refusals.length.toLocaleString('ko-KR')}건 · 그 날의 마지막 시도가 거부로 끝났다 · 깨끗한 날이 아니다
      </summary>
      <ul className="mt-2 space-y-1 text-xs text-slate-600 dark:text-slate-300">
        {refusals.map((refusal, index) => (
          <li key={`${index}-${refusal.reservation_id ?? 'unknown'}`} className="break-all">
            예약 {refusal.reservation_id ?? '모름'} · 명령 {refusal.command_id ?? '모름'} · 사유{' '}
            {refusal.detail ?? '모름'}
          </li>
        ))}
      </ul>
    </details>
  );
}

function rawValue(value: unknown): string {
  if (value === null) return 'null';
  if (typeof value === 'object') return JSON.stringify(value);
  return String(value);
}

function RawObjectDetails({
  title,
  value,
}: {
  title: string;
  value: TosDaysExitEvaluability | TosDaysRiskStageProof;
}) {
  return (
    <details className="rounded-lg border border-slate-200 p-2 dark:border-slate-800">
      <summary className="cursor-pointer text-xs">{title} 원문</summary>
      <dl className="mt-2 space-y-1 text-xs">
        {Object.entries(value).map(([key, item]) => (
          <div key={key} className="flex flex-wrap gap-2 break-all"><dt className="font-medium">{key}</dt><dd>{rawValue(item)}</dd></div>
        ))}
      </dl>
    </details>
  );
}

function hasExecutionDetails(day: TosDaysDay): boolean {
  return day.fill_states != null || day.stop_execution != null || day.price_paths != null ||
    day.unresolved_waited_ms_max_lower_bound != null || day.exit_evaluability != null || day.risk_stage_proof != null ||
    // Length, not presence: both blocks render nothing for an empty list (the
    // exporter writes `[]` on every day it read), so `!= null` would claim
    // details that are not there.
    (day.broker_flat_releases?.length ?? 0) > 0 ||
    (day.broker_flat_release_refusals?.length ?? 0) > 0;
}

function DayExecutionDetails({ day }: { day: TosDaysDay }) {
  return (
    <div className="mt-2 space-y-2 border-t border-slate-200 pt-2 dark:border-slate-700">
      {/* A null bound is «그 날 대기 행을 남긴 시도가 없다»
          (`day_report.py`: `max(waited) if waited else None`), not «모름» — so
          the line is omitted rather than claiming the wait is unknown. A 0 is a
          recorded 0ms and still prints. */}
      {day.unresolved_waited_ms_max_lower_bound != null && (
        <p className="text-xs"><Term name="lower_bound">미해결 최대 대기(하한)</Term> {day.unresolved_waited_ms_max_lower_bound.toLocaleString('ko-KR')}ms</p>
      )}
      {day.broker_flat_releases != null && <BrokerFlatReleasesBlock releases={day.broker_flat_releases} />}
      {day.broker_flat_release_refusals != null && (
        <BrokerFlatReleaseRefusalsBlock refusals={day.broker_flat_release_refusals} />
      )}
      {day.fill_states != null && <FillStatesBlock states={day.fill_states} />}
      {day.stop_execution != null && <StopExecutionBlock stop={day.stop_execution} boot={day.boot} />}
      {day.price_paths != null && <PricePathsBlock paths={day.price_paths} />}
      {day.exit_evaluability != null && <RawObjectDetails title="청산 평가 가능 여부" value={day.exit_evaluability} />}
      {day.risk_stage_proof != null && <RawObjectDetails title="위험 단계 보유 증명" value={day.risk_stage_proof} />}
    </div>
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
  assumptions,
  absences,
  showCosts,
}: {
  day: TosDaysDay;
  signalOnly: boolean;
  target: DaySessionTarget | null;
  onSelect?: (session: string) => void;
  assumptions: TosDaysCostAssumptions | null | undefined;
  absences: Record<CostCell, CostAbsence>;
  showCosts: boolean;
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
        {showCosts && (
          <>
            <td role="cell" data-label="수수료" className={`${RESPONSIVE_CELL_CLASS} lg:text-right`}><CostMoney value={day.commission_krw} absence={absences.commission} /></td>
            <td role="cell" data-label="세금" className={`${RESPONSIVE_CELL_CLASS} lg:text-right`}><CostMoney value={day.tax_krw} absence={absences.tax} /></td>
            <td role="cell" data-label="비용 후" className={`${RESPONSIVE_CELL_CLASS} lg:text-right`}><AfterCostMoney value={day.pnl_after_costs_krw} absence={absences.after_costs} assumptions={assumptions} /></td>
          </>
        )}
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
      {(notes.length > 0 || hasExecutionDetails(day)) && (
        <tr
          role="row"
          className={`block rounded-b-lg px-3 lg:table-row lg:px-0 ${
            warning ? 'bg-amber-50 dark:bg-amber-950' : ''
          }`}
        >
          <td role="cell" colSpan={showCosts ? 11 : 8} className="block break-words pb-2 pr-3 lg:table-cell">
            {notes.length > 0 && (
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
            )}
            {hasExecutionDetails(day) && <DayExecutionDetails day={day} />}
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
  assumptions,
}: {
  tenant: TosDaysTenant;
  sessions?: SessionsRead;
  onSelect?: (session: string) => void;
  assumptions: TosDaysCostAssumptions | null | undefined;
}) {
  const signalOnly = tenant.role === 'signal_only';
  const totals = tenant.totals;
  const dayCountLabel = cleanDaysLabel(totals?.days);
  const showCosts = hasCostFigures(tenant);
  const absences = costAbsences([tenant.cost_contract], assumptions);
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
            {showCosts && (
              <>
                <th role="columnheader" scope="col" className="py-2 pr-3">수수료</th>
                <th role="columnheader" scope="col" className="py-2 pr-3">세금</th>
                <th role="columnheader" scope="col" className="py-2 pr-3">비용 후</th>
              </>
            )}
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
              assumptions={assumptions}
              absences={absences}
              showCosts={showCosts}
            />
          ))}
          {totals && (
            <tr role="row" className="block rounded-lg border-2 border-slate-300 px-3 py-1 font-medium lg:table-row lg:rounded-none lg:border-0 lg:border-t-2 lg:px-0 lg:py-0 dark:border-slate-600">
              <th role="rowheader" scope="row" className="block py-2 pr-3 text-left lg:table-cell">합계</th>
              {/* The clean-day count sits where the CLI's own totals row puts
                  it, under 부팅: the 보유 and 미해결 columns carry the window's
                  figures, which the operator reads against the CLI (#1358). */}
              <td
                role="cell"
                data-label="깨끗한 날"
                className={`${RESPONSIVE_CELL_CLASS} text-xs font-normal text-slate-500 dark:text-slate-400`}
              >
                {dayCountLabel ?? '—'}
              </td>
              <td role="cell" data-label="진입" className={`${RESPONSIVE_CELL_CLASS} tabular-nums lg:text-right`}>{totalCell(totals.entries)}</td>
              <td role="cell" data-label="청산" className={`${RESPONSIVE_CELL_CLASS} tabular-nums lg:text-right`}>{totalCell(totals.exits)}</td>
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
              {showCosts && (
                <>
                  <td role="cell" data-label="수수료" className={`${RESPONSIVE_CELL_CLASS} lg:text-right`}><CostMoney value={totals.commission_krw} absence={absences.commission} /></td>
                  <td role="cell" data-label="세금" className={`${RESPONSIVE_CELL_CLASS} lg:text-right`}><CostMoney value={totals.tax_krw} absence={absences.tax} /></td>
                  <td role="cell" data-label="비용 후" className={`${RESPONSIVE_CELL_CLASS} lg:text-right`}><AfterCostMoney value={totals.pnl_after_costs_krw} absence={absences.after_costs} assumptions={assumptions} /></td>
                </>
              )}
              <td role="cell" data-label="보유" className={`${RESPONSIVE_CELL_CLASS} tabular-nums lg:text-right`}>
                {totalCell(totals.holding_at_close)}
              </td>
              <td role="cell" data-label="미해결" className={`${RESPONSIVE_CELL_CLASS} tabular-nums lg:pr-0 lg:text-right`}>
                {totalCell(totals.unresolved_count)}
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
 * What the screen says where the strategy summary would be.
 *
 * It promised «다음 내보내기부터 표시됩니다», and that was false: the exporter
 * writes `strategy_summary: null` deliberately when the role table cannot be
 * read or a stock tenant declares no role, and the next export then says the
 * same thing. The sentence states what the document holds and nothing more
 * (#1358); the reason is in `sts tos day`'s own 읽지 못한 것 list.
 */
const NO_SUMMARY = '이 문서에는 전략 tenant 합계가 없습니다';

/**
 * The window's totals — one line per transport, strategy tenants only.
 *
 * Read from the document's `strategy_summary` as written, in its order: the
 * page recounts nothing, so it cannot disagree with the CLI that prints the
 * same summary. Grouped, never merged: a KIS mock fill and a synthetic fill are
 * different kinds of money. The canary and the signal-only tenants are not in
 * these lines at all.
 */
function TotalsBlock({ document }: { document: TosDaysDocument }) {
  const lines = document.strategy_summary?.transports;
  const showCosts = strategyTenants(document).some(hasCostFigures);
  if (lines != null && lines.length === 0) return null;
  return (
    <div className="space-y-1 rounded-lg border border-slate-200 p-3 dark:border-slate-800">
      <h3 className="text-sm font-semibold">전략 합계</h3>
      {lines == null ? (
        <p className="text-sm text-slate-500 dark:text-slate-400">{NO_SUMMARY}</p>
      ) : (
        <ul className="space-y-1 text-sm">
          {lines.map((line) => {
            const absences = costAbsences(line.cost_contracts ?? [], document.cost_assumptions);
            const dayCount = cleanDaysLabel(line.days);
            return (
              <li key={line.transport ?? 'unknown'} className="flex flex-wrap items-baseline gap-x-2">
                <Badge tone="neutral">{transportLabel(line.transport)}</Badge>
                <span className="text-xs text-slate-500 dark:text-slate-400">
                  전략 tenant {line.tenants ?? UNKNOWN}개
                </span>
                <span className="tabular-nums">
                  왕복 {line.round_trips == null ? UNKNOWN : line.round_trips.toLocaleString('ko-KR')} ·
                  승 {line.wins == null ? UNKNOWN : line.wins.toLocaleString('ko-KR')}
                </span>
                <TenantMoney value={line.pnl_krw} />
                {showCosts && (
                  <>
                    <span className="text-xs">수수료 <CostMoney value={line.commission_krw} absence={absences.commission} /></span>
                    <span className="text-xs">세금 <CostMoney value={line.tax_krw} absence={absences.tax} /></span>
                    <span className="text-xs">비용 후 <AfterCostMoney value={line.pnl_after_costs_krw} absence={absences.after_costs} assumptions={document.cost_assumptions} /></span>
                  </>
                )}
                <span className="text-xs text-slate-500 dark:text-slate-400">
                  {dayCount ?? `깨끗한 날 ${UNKNOWN}`}
                </span>
                {document.pnl_basis_note && (
                  <span className="text-xs text-slate-500 dark:text-slate-400">
                    · {document.pnl_basis_note}
                  </span>
                )}
              </li>
            );
          })}
        </ul>
      )}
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
  const summaryDays = cleanDaysLabel(document?.strategy_summary?.days);
  const sha = shortSha(document?.revision?.sha);
  const unreadableSessions = document?.revision?.unreadable_sessions ?? 0;
  // The age is the document's own `generated_at`, so a document whose stamp is
  // missing or unparsable has none — and «생성 시각 미상» is what the operator
  // reads then, never «0초 전 내보냄» over a six-day-old export (#1358).
  const ageNote =
    document == null
      ? null
      : response?.age_seconds != null
        ? ageLabel(response.age_seconds)
        : GENERATED_AT_UNKNOWN;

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
          {ageNote ? ` · ${ageNote}` : ''}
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
            {summaryDays == null ? (
              <span className="text-xs text-slate-500 dark:text-slate-400">{NO_SUMMARY}</span>
            ) : (
              <>
                <span className="tabular-nums">{summaryDays}</span>
                <span className="text-xs text-slate-500 dark:text-slate-400">
                  (전략 tenant 의 날짜 기준)
                </span>
              </>
            )}
          </div>
          {document.pnl_basis_note && (
            <p className="text-xs text-slate-500 dark:text-slate-400">
              모든 손익은 {document.pnl_basis_note}입니다.
            </p>
          )}
          {document.cost_assumptions && <CostAssumptionsBlock assumptions={document.cost_assumptions} />}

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
              <GenerationRisks tenant={tenant} assumptions={document.cost_assumptions} />
              <DayTable tenant={tenant} sessions={sessions} onSelect={onSelect} assumptions={document.cost_assumptions} />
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
                <GenerationRisks tenant={tenant} assumptions={document.cost_assumptions} />
                <DayTable tenant={tenant} sessions={sessions} onSelect={onSelect} assumptions={document.cost_assumptions} />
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
