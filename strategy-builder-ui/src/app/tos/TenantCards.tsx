"use client";

import { useQueries } from '@tanstack/react-query';
import {
  barPositionState,
  declaredStopTake,
  excludedDecisionCount,
  groupSessionsByDate,
  hasHypotheticalPnl,
  hypotheticalError,
  isAcceptedBarsDocument,
  latestBarPosition,
  positionMarkerPercent,
  positionPriceScale,
  sessionKindLabel,
  type TosBarsDocument,
  type TosSessionEntry,
} from '@/lib/dashboard/tosBars';
import {
  bestEntryProgress,
  entryProgress,
  latestCountedBar,
  latestInWindowProgress,
  noEntryReason,
  probePredicate,
  probeTally,
  type ProgressAt,
} from '@/lib/dashboard/tosDecision';
import { glossaryLabel, positionAbsentSentence } from '@/lib/dashboard/tosGlossary';
import {
  PNL_CLASSES,
  PNL_WORDS,
  countLabel,
  pnlFigure,
  pointsLabel,
} from '@/lib/dashboard/tosMoney';
import {
  isDecisionOnlyRow,
  sessionPhase,
  type TosSymbolPnl,
  type TosSymbolRow,
} from '@/lib/dashboard/tosSymbols';
import { proofStatusPhrase, type TosStatusTenant } from '@/lib/dashboard/tosStatus';
import { emptyTradesPhrase } from './HypotheticalTrades';
import { AsOf, AttentionMark, Badge, ageLabel, type Tone } from './marks';
import NoEntryNote from './NoEntryNote';
import Term from './Term';
import config from '@/config/tos-control-plane.json';
import {
  barsQueryOptions,
  useStatusDocument,
  isLiveSession,
  type SessionsRead,
  type SymbolsRead,
} from './queries';

interface TenantCardsProps {
  sessions: SessionsRead;
  symbols: SymbolsRead;
  /** The session the sections below are showing. */
  selected: string;
  onSelect: (session: string) => void;
}

/** The three run states an operator distinguishes, per requirement 6. */
type RunState = 'running' | 'attention' | 'done' | 'unknown';

const RUN_TONES: Record<RunState, Tone> = {
  running: 'good',
  attention: 'warn',
  done: 'neutral',
  unknown: 'neutral',
};

/**
 * A tenant's run state from its symbols row.
 *
 * `null` row means the per-symbol document carries nothing about that tenant —
 * a session the export has not seen at all. That is 「기록 없음」, never 「종료」:
 * the second would be a claim about a session this page cannot see. Since the
 * export learned the futures rows (P2), a decision-only tenant has a real
 * status here too, so this no longer stands in for «선물».
 */
function runStateOf(row: TosSymbolRow | null): {
  state: RunState;
  label: string;
  detail: string | null;
} {
  if (!row) return { state: 'unknown', label: '상태 기록 없음', detail: null };
  if (row.error != null) {
    return { state: 'attention', label: '대기 · 차단', detail: '기록을 읽지 못했습니다' };
  }
  const phase = sessionPhase(row.session);
  if (phase === 'running') {
    return { state: 'running', label: '진행 중', detail: row.session?.status ?? null };
  }
  // 「종료」 and 「시작 안 함」 are one state for the operator — nothing is
  // running and nothing needs looking at — but the card still says which.
  if (phase === 'settled') return { state: 'done', label: '종료', detail: null };
  if (phase === 'none') return { state: 'done', label: '시작 안 함', detail: null };
  return { state: 'attention', label: '대기 · 차단', detail: row.session?.status ?? null };
}

/** `08:46` → `08:46`; a bare `HH:MM:SS` keeps its seconds off the card. */
function clock(value: string | null | undefined): string | null {
  if (!value) return null;
  return value.length >= 5 ? value.slice(0, 5) : value;
}

/**
 * One realized figure, with its sign, its word and its hue — in that order.
 *
 * The hue is `--color-profit` (red) or `--color-loss` (blue), the Korean
 * convention, and it is never alone: the sign is printed and the word follows,
 * so the number reads the same in greyscale.
 */
function Money({ krw, className }: { krw: string | null | undefined; className?: string }) {
  const figure = pnlFigure(krw);
  if (!figure) return <span className="text-slate-500 dark:text-slate-400">알 수 없음</span>;
  return (
    <span className={`${PNL_CLASSES[figure.direction]} ${className ?? ''}`}>
      <span className="font-semibold tabular-nums">{figure.signed}원</span>{' '}
      <span className="text-xs">{PNL_WORDS[figure.direction]}</span>
    </span>
  );
}

/**
 * A stock tenant's realized PnL — today, then the running total.
 *
 * `pnl` absent is «손익 기록 없음», never a zero: the document sends null when
 * the leaf could not be read, and a zero there would claim the tenant traded
 * and broke even. A basis other than the broker's execution price is named,
 * because a figure built on a sealed limit price is a different claim.
 */
function RealizedPnl({ pnl }: { pnl: TosSymbolPnl | null | undefined }) {
  if (!pnl) {
    return (
      <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
        <Term name="realized_pnl">실현 손익</Term> 기록 없음
      </p>
    );
  }
  const today = pnl.today;
  const cumulative = pnl.cumulative;
  const basis = today?.pnl_basis;
  // One line, because this sits above the fold: the day's figure beside the
  // fills it came from, and the running total in the small line under it.
  return (
    <p className="mt-1 flex flex-wrap items-baseline gap-x-2 text-xs">
      <span className="text-slate-500 dark:text-slate-400">누적</span>
      <Money krw={cumulative?.pnl_krw} />
      <span className="text-slate-500 dark:text-slate-400">
        <Term name="round_trip">왕복</Term> {countLabel(cumulative?.closed_round_trips)} · 승{' '}
        {countLabel(cumulative?.wins, '')}
      </span>
      {basis != null && basis !== 'EXECUTION' && (
        <span className="text-slate-500 dark:text-slate-400">
          <Term name={basis} />
        </span>
      )}
    </p>
  );
}

/** Today's realized figure, as the fourth cell of the card's fills row. */
function TodayPnl({ pnl }: { pnl: TosSymbolPnl | null | undefined }) {
  return (
    <div>
      <dt className="text-slate-500 dark:text-slate-400">
        오늘 <Term name="realized_pnl">손익</Term>
      </dt>
      <dd>
        <Money krw={pnl?.today?.pnl_krw} />
      </dd>
    </div>
  );
}

/**
 * What a decision-only tenant's judgements WOULD have earned, had they filled.
 *
 * Outlined and dashed, with its own label and the assumptions on the chip, so
 * it cannot be mistaken for the realized figure above: the three assumptions
 * (a guaranteed fill, no fees, no slippage) all push the number the same
 * flattering way. A session that decided nothing says «진입 없음» — never
 * «0원», which would read as «traded and broke even».
 */
function HypotheticalPnl({ document }: { document: TosBarsDocument | null }) {
  if (!hasHypotheticalPnl(document)) {
    // Same rule as the ③ block: a reason beats an empty space, which an
    // operator reads as «this tenant decided nothing».
    const error = hypotheticalError(document);
    if (!error) return null;
    return (
      <p className="mt-3 text-xs">
        <AttentionMark>
          <Term name="hypothetical_pnl">가상 손익</Term> 계산하지 못함
        </AttentionMark>
        <span className="mt-1 block text-slate-600 dark:text-slate-300">{error}</span>
      </p>
    );
  }
  const block = document?.hypothetical_pnl;
  const totals = block?.totals;
  const assumptions = (block?.assumptions ?? []).map((code) => glossaryLabel(code)).join(' · ');
  const excluded = excludedDecisionCount(block);
  const open = block?.open_position ?? null;
  const empty = totals == null || totals.trades === 0 || totals.hypothetical_pnl_krw == null;
  return (
    <div className="mt-3">
      {/* Dashed outline, its own label and the assumptions on hover: never the
          same visual language as the realized figure on a stock card. */}
      <p
        className="inline-flex flex-wrap items-baseline gap-x-2 rounded-lg border border-dashed border-slate-400 px-2 py-1 text-sm dark:border-slate-500"
        title={assumptions ? `체결 가정: ${assumptions}` : undefined}
      >
        <span className="text-xs text-slate-500 dark:text-slate-400">
          <Term name="hypothetical_pnl">가상 손익(체결 가정)</Term>
        </span>
        {empty ? (
          <span className="font-medium">{emptyTradesPhrase(excluded, open != null)}</span>
        ) : (
          <>
            <span className="tabular-nums font-medium">{pointsLabel(totals?.points)}</span>
            <Money krw={totals?.hypothetical_pnl_krw} />
            <span className="text-xs text-slate-500 dark:text-slate-400">
              <Term name="round_trip">왕복</Term> {countLabel(totals?.trades)} · 승{' '}
              {countLabel(totals?.wins, '')}
            </span>
          </>
        )}
      </p>
      {/* Still holding: a mark against the last bar, never a result — and
          never inside the total, which counts finished round trips only. */}
      {open && (
        <p className="mt-1 flex flex-wrap items-baseline gap-x-2 text-xs">
          <span className="text-slate-500 dark:text-slate-400">
            <Term name="open_position">보유 중 · 평가</Term> (확정 아님)
          </span>
          <span className="tabular-nums font-medium">{pointsLabel(open.points)}</span>
          <Money krw={open.unrealized_pnl_krw} />
        </p>
      )}
    </div>
  );
}

/** «n/m 충족 · HH:MM», or null when the tenant has no judged in-window bar. */
function ProgressLine({ at, label }: { at: ProgressAt | null; label: string }) {
  if (!at) return null;
  return (
    <p className="mt-1 text-sm">
      <span className="text-slate-500 dark:text-slate-400">{label} </span>
      <span className="font-medium">
        {at.progress.passed}/{at.progress.total} 충족
      </span>
      <span className="ml-2 text-xs text-slate-500 dark:text-slate-400">
        {at.timeKst ? `${at.timeKst} 봉` : '시각 알 수 없음'}
      </span>
    </p>
  );
}

/**
 * «지금 포지션» — the latest bar's proven position, with its stop→target bar.
 *
 * Renders NOTHING when no bar carries a position key: a tenant whose
 * `position_context` is off, and every document written before the exporter
 * carried positions, must not gain a section claiming «보유 없음» — that is a
 * fact those documents do not state. The same goes for a `state` this reader
 * does not interpret (see `barPositionState`).
 */
function PositionSection({ document }: { document: TosBarsDocument | null }) {
  const found = latestBarPosition(document);
  if (!found) return null;
  const state = barPositionState(found.position);
  if (state === null) return null;
  const bars = document?.bars ?? [];
  const foundIndex = bars.findIndex((bar) => bar === found.bar);
  const trailing = foundIndex < 0 ? [] : bars.slice(foundIndex + 1);
  const missingAfter = trailing.length;
  const basisLine = found.bar.time_kst ? `${found.bar.time_kst} 봉 기준` : '봉 시각 알 수 없음';
  // The intraday export reads the journal and the evidence a moment apart, so
  // the newest bar can arrive `journal_unjoined` and carry no position key. The
  // warning is true of that document and false to an operator: it is the join
  // lagging by one bar, and the next five-minute export clears it. Only ONE
  // such bar, and only that evaluation — two valueless bars is a real gap.
  const unjoinedTail = missingAfter === 1 && trailing[0].evaluation === 'journal_unjoined';
  const trailingWarning = missingAfter > 0 && (
    unjoinedTail ? (
      <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
        마지막 봉은 아직 기록 결합 전
      </p>
    ) : (
      <p className="mt-1 text-xs font-medium text-amber-700 dark:text-amber-300">
        이후 {missingAfter}봉은 포지션 값이 없습니다
      </p>
    )
  );

  if (state === 'flat') {
    return (
      <div className="mt-3">
        <p className="text-sm">
          <span className="text-slate-500 dark:text-slate-400">지금 포지션 </span>
          <span className="text-slate-500 dark:text-slate-400">{basisLine} · </span>
          보유 없음
        </p>
        {trailingWarning}
      </div>
    );
  }

  if (state === 'absent') {
    return (
      <div className="mt-3">
        <AttentionMark>포지션 값을 읽지 못함</AttentionMark>
        <p className="mt-1 text-xs text-slate-600 dark:text-slate-300">
          {basisLine} · {positionAbsentSentence(found.position.reason)} 이 동안 손절 ·
          목표 규칙은 발화하지 않습니다.
        </p>
        {trailingWarning}
      </div>
    );
  }

  const position = found.position;
  const scale = positionPriceScale(document);
  const entryWon =
    position.entry_price != null && scale != null ? position.entry_price / scale : null;
  const unit = document?.market === 'futures' ? '계약' : '주';
  const bp = pnlFigure(position.unrealized_bp);
  const { stopLossBp, takeProfitBp } = declaredStopTake(document);
  const marker = positionMarkerPercent(position.unrealized_bp, stopLossBp, takeProfitBp);

  return (
    <div className="mt-3">
      <p className="text-sm">
        <span className="text-slate-500 dark:text-slate-400">지금 포지션 </span>
        <span className="text-slate-500 dark:text-slate-400">{basisLine} · </span>
        <span className="font-medium">
          {position.side ?? '방향 알 수 없음'}{' '}
          {position.held_qty == null ? '수량 알 수 없음' : `${position.held_qty}${unit}`}
        </span>
        <span className="text-slate-500 dark:text-slate-400"> · 진입 </span>
        {entryWon == null ? (
          '알 수 없음'
        ) : (
          <>
            {entryWon.toLocaleString('ko-KR')}원
            {position.entry_price_basis ? ` (${glossaryLabel(position.entry_price_basis)})` : ''}
          </>
        )}
        <span className="text-slate-500 dark:text-slate-400"> · 지금 </span>
        {bp == null ? (
          '알 수 없음'
        ) : (
          <span className={PNL_CLASSES[bp.direction]}>{bp.signed}bp</span>
        )}
        <span className="text-slate-500 dark:text-slate-400"> · </span>
        {position.bars_held == null ? '보유 봉 수 알 수 없음' : `${position.bars_held}봉째`}
      </p>
      {trailingWarning}
      {stopLossBp == null ? (
        <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
          이 전략은 손절을 선언하지 않았습니다
        </p>
      ) : takeProfitBp == null ? (
        <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
          이 전략은 목표 수익을 선언하지 않았습니다
        </p>
      ) : stopLossBp >= takeProfitBp ? (
        <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
          손절 · 목표 범위가 뒤집혀 있어 막대를 그리지 못합니다
        </p>
      ) : marker == null ? (
        <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
          지금 값이 없어 손절 · 목표 사이 위치를 그리지 못합니다
        </p>
      ) : (
        // Left end the stop, right end the target, the marker where the
        // position is now — clamped to the ends (positionMarkerPercent). The
        // hues are the page's price hues (loss blue, profit red) and carry
        // nothing alone: both ends print their bp and the line above prints
        // the current one.
        <div
          className="mt-2"
          title={`손절 ${stopLossBp}bp ~ 목표 ${takeProfitBp > 0 ? `+${takeProfitBp}` : takeProfitBp}bp`}
        >
          <div
            className="relative h-2 rounded-full"
            style={{
              background:
                'linear-gradient(to right, color-mix(in srgb, var(--color-loss) 35%, transparent), color-mix(in srgb, var(--color-profit) 35%, transparent))',
            }}
          >
            <span
              className="absolute top-1/2 h-3 w-1 -translate-x-1/2 -translate-y-1/2 rounded-full bg-slate-900 dark:bg-slate-100"
              style={{ left: `${marker}%` }}
            />
          </div>
          <div className="mt-1 flex items-baseline justify-between text-xs text-slate-500 dark:text-slate-400">
            <span>손절 {stopLossBp}bp</span>
            <span>목표 {takeProfitBp > 0 ? `+${takeProfitBp}` : takeProfitBp}bp</span>
          </div>
        </div>
      )}
    </div>
  );
}

function ExitStatus({ tenant }: { tenant?: TosStatusTenant }) {
  const evaluation = tenant?.exit_evaluability;
  const proof = tenant?.risk_stage_proof;
  const reasons = Object.entries(evaluation?.impossible_by_reason ?? {});
  return (
    <>
      {evaluation && (evaluation.impossible == null ? (
        <p className="mt-1 text-xs">청산 평가 불가 봉 수 모름</p>
      ) : evaluation.impossible > 0 && (
        <p className="mt-1 text-xs">
          <AttentionMark>포지션 값 없음 · 손절 · 목표 규칙 평가 불가</AttentionMark>{' '}
          이 세션에서 {evaluation.impossible}봉 · {reasons.length ? reasons.map(([code, n]) =>
            `${glossaryLabel(code)} ${n}봉`).join(' · ') : '사유 모름'}
        </p>
      ))}
      {evaluation && evaluation.unrecorded != null && evaluation.unrecorded > 0 && (
        <p className="mt-1 text-xs">청산 평가 가능 여부를 모르는 봉 {evaluation.unrecorded}개</p>
      )}
      {proof && (
        <p className="mt-1 text-xs">
          위험 단계 판정 없음 (STAGE_UNKNOWN) {countLabel(proof.bars, '봉')} · 보유 증명{' '}
          {proof.by_proof_status == null ? '판정 모름' :
            Object.entries(proof.by_proof_status).map(([code, n]) =>
              `${proofStatusPhrase(code)} ${n}봉`).join(' · ') || '판정 없음'}
          {' · 청산 이외의 정지 '}{countLabel(proof.without_close_effect, '봉')}
        </p>
      )}
    </>
  );
}

/**
 * Reservations the broker-flat poll released on this session day (DR-0006).
 *
 * The count is the only thing that tells these apart from a fill-proven
 * release: the ledger writes the same transition cause for both. So the line
 * says it, rather than letting a reader take it for proof of a fill.
 *
 * A refusal is «so far», not an outcome — the evidence row is written before
 * the ledger transition, so a refused attempt released nothing and the entry
 * limit may still be held, while a later poll on the same day can retry and
 * succeed. The count comes from `refused`, never from summing the reason map
 * (two sentences differing only in a redacted path merge into one key).
 */
function FlatReleaseStatus({ tenant }: { tenant?: TosStatusTenant }) {
  const block = tenant?.broker_flat_release;
  if (!block) return null;
  const reasons = Object.keys(block.refused_by_reason ?? {});
  return (
    <>
      <p className="mt-1 text-xs">
        <Term name="broker_flat_release">잔고 평탄으로 예약 해제</Term>{' '}
        이 세션 날짜에 지금까지 {countLabel(block.released, '건')} · 체결 증명이 아니다
      </p>
      {block.refused != null && block.refused > 0 && (
        <p className="mt-1 text-xs">
          <AttentionMark>원장이 받지 않았다</AttentionMark>{' '}
          <Term name="broker_flat_release_refused">잔고 평탄 해제를 원장이 거부</Term>{' '}
          이 세션 날짜에 지금까지 {countLabel(block.refused, '건')} · 사유{' '}
          {reasons.length ? reasons.join(' · ') : '모름'}
        </p>
      )}
    </>
  );
}

interface CardProps {
  tenant?: TosStatusTenant;
  entry: TosSessionEntry;
  row: TosSymbolRow | null;
  document: TosBarsDocument | null;
  loading: boolean;
  selected: boolean;
  onSelect: (session: string) => void;
}

/**
 * One tenant, answering «진입에 얼마나 가까웠나» before any chart is read.
 *
 * Two numbers, both over the bars the engine actually JUDGED and whose entry
 * window was open: the closest the day ever came, with the time it came
 * closest, and where the last in-window bar stood. Reporting the last bar of
 * the file instead would mean every card reads the same 1/5 every evening —
 * after 15:15 the session ends on EOD bars whose entry window is shut, and the
 * card would answer a question nobody asked.
 */
function TenantCard({ tenant, entry, row, document, loading, selected, onSelect }: CardProps) {
  // The same predicate ④ uses, flag first — one answer to «can this tenant
  // trade at all», so a card and its row can never disagree. The session's
  // kind is the fallback only while the per-symbol document has no row for it
  // (a session exported before the tenant appeared in that document).
  const futures = row != null ? isDecisionOnlyRow(row) : (document?.decision_only ?? entry.kind === 'futures');
  const bars = document?.bars ?? null;
  // The document's own probe flags when it carries them — see probePredicate.
  const isProbe = probePredicate(document);
  const best = bestEntryProgress(bars, isProbe);
  const latest = latestInWindowProgress(bars, isProbe);
  // Nothing inside the window was ever judged (a session that never opened, or
  // a tenant that publishes no window): fall back to the last judged bar, and
  // say that is what it is.
  const fallback = best ? null : entryProgress(latestCountedBar(bars), isProbe);
  const run = runStateOf(row);
  const probes = probeTally(bars, isProbe);
  const unresolved = row?.pnl?.unresolved?.count ?? 0;
  // «오늘 왜 거래가 없었나» — null on a day that entered, so the sentence
  // below simply never renders then. The same running test the run badge
  // uses, so «지금까지» and 「진행 중」 can never disagree on one card.
  const noEntry = noEntryReason(document, isProbe);
  const running = sessionPhase(row?.session) === 'running';

  return (
    <li className="min-w-0">
      <label
        className={`block min-w-0 cursor-pointer rounded-xl border p-4 transition ${
          selected
            ? 'border-slate-900 bg-slate-50 dark:border-slate-200 dark:bg-slate-800'
            : 'border-slate-200 bg-white hover:border-slate-400 dark:border-slate-800 dark:bg-slate-900 dark:hover:border-slate-600'
        }`}
      >
        <input
          type="radio"
          name="tos-tenant"
          value={entry.session}
          checked={selected}
          onChange={() => onSelect(entry.session)}
          className="sr-only"
        />
        <div className="flex flex-wrap items-center gap-2">
          <span className="min-w-0 break-words font-semibold">{sessionKindLabel(entry)}</span>
          {futures ? (
            <Badge tone="neutral">
              <Term name="decision_only" />
            </Badge>
          ) : (
            <Badge tone="neutral">
              <Term name="mock_account" />
            </Badge>
          )}
          {/* Both numbers, always: the probe fired 325 times on 005930 and one
              order left. 「325회」 alone reads as 325 trades. */}
          {/* The rule id that actually fired, from the tally — not a literal:
              which rule is the probe is the document's assertion, and a tenant
              whose probe is named differently must not wear 005930's id. */}
          {probes.fired > 0 && (
            <Badge tone="warn" title={probes.ruleIds.join(' · ')}>
              <Term name={probes.ruleIds[0]} /> 발화 {probes.fired}봉 · 게이트 통과 {probes.passed}
            </Badge>
          )}
          {/* Orders the FIFO could not account for. They are NOT in the PnL
              below, so the count has to be on the card beside it. */}
          {unresolved > 0 && (
            <Badge tone="warn">
              <Term name="unresolved_order">미해결 주문</Term> {unresolved}건
            </Badge>
          )}
        </div>

        <p className="mt-2 text-sm">
          <Badge tone={RUN_TONES[run.state]}>
            {run.label}
            {run.detail ? ` · ${run.detail}` : ''}
          </Badge>
          {(row?.session?.boot_at || row?.session?.end_at) && (
            <span className="ml-2 text-xs text-slate-500 dark:text-slate-400">
              {row.session.boot_at ? `부팅 ${clock(row.session.boot_at)}` : '부팅 기록 없음'}
              {row.session.end_at ? ` · 종료 ${clock(row.session.end_at)}` : ''}
            </span>
          )}
        </p>

        <div className="mt-3">
          {loading ? (
            <p className="text-sm text-slate-500 dark:text-slate-400">진입 조건 불러오는 중</p>
          ) : best ? (
            <>
              <ProgressLine at={best} label="가장 근접" />
              {/* Only when it differs: on a day whose closest bar IS the last
                  one, a second identical line is noise. */}
              {latest && latest.timeKst !== best.timeKst && (
                <ProgressLine at={latest} label="마지막 진입 시간대" />
              )}
            </>
          ) : fallback ? (
            <p className="text-sm">
              <span className="text-slate-500 dark:text-slate-400">진입 시간대 봉 없음 · 마지막 판단 </span>
              <span className="font-medium">
                {fallback.passed}/{fallback.total} 충족
              </span>
            </p>
          ) : (
            <p className="text-sm text-slate-500 dark:text-slate-400">진입 조건 알 수 없음</p>
          )}
        </div>
        {best && best.progress.failing.length > 0 && (
          <p className="mt-1 text-xs text-slate-600 dark:text-slate-300">
            가장 근접했을 때 못 채운 조건: {best.progress.failing.join(' · ')}
          </p>
        )}
        <PositionSection document={document} />
        <ExitStatus tenant={tenant} />
        <FlatReleaseStatus tenant={tenant} />

        <NoEntryNote
          reason={noEntry}
          running={running}
          className="mt-2 text-sm text-slate-600 dark:text-slate-300"
        />

        {futures ? (
          <>
            {/* The chip appears only when the export carried the block; the
                sentence always does, because «판단 전용» is true of this tenant
                whether or not the figure could be computed. */}
            <HypotheticalPnl document={document} />
            <p className="mt-2 text-xs text-slate-500 dark:text-slate-400">
              주문을 내지 않는 tenant 입니다 — 체결도 보유도 없고, 가상 손익은 실현 손익과
              합산하지 않습니다.
            </p>
          </>
        ) : (
          <>
            {/* Today's realized figure sits in the fills row rather than under
                it: this card is above the fold, and the day's PnL belongs
                beside the orders that produced it. */}
            <dl className="mt-3 grid grid-cols-2 gap-3 text-xs sm:grid-cols-4 sm:gap-2">
              <div>
                <dt className="text-slate-500 dark:text-slate-400">매수</dt>
                <dd>{row?.buy?.fills == null ? '알 수 없음' : `${row.buy.fills}건`}</dd>
              </div>
              <div>
                <dt className="text-slate-500 dark:text-slate-400">매도</dt>
                <dd>{row?.sell?.fills == null ? '알 수 없음' : `${row.sell.fills}건`}</dd>
              </div>
              <div>
                <dt className="text-slate-500 dark:text-slate-400">
                  <Term name="TOS_LEDGER_FIFO_OPEN_LOTS">보유</Term>
                </dt>
                <dd>{row?.holding?.quantity == null ? '알 수 없음' : `${row.holding.quantity}주`}</dd>
              </div>
              <TodayPnl pnl={row?.pnl} />
            </dl>
            <RealizedPnl pnl={row?.pnl} />
          </>
        )}

        <AsOf>
          {entry.date ?? '날짜 없음'} · {ageLabel(entry.age_seconds)}
        </AsOf>
      </label>
    </li>
  );
}

/**
 * «tenant 별로 지금 어디까지 왔나» — one card per session of the newest exported
 * trading day.
 *
 * COST, stated rather than hidden: the entry progress can only come from the
 * tenant's own bars document, so this component reads one document per card.
 * They are the same cache entries the panels below use (`barsQueryOptions`),
 * so the selected tenant's document is fetched once for the whole page, and
 * only the newest day's sessions are read — never the whole listing. A
 * per-session summary on the API would remove the rest of the cost, and that is
 * phase 2's job, not a reason to show a number this page cannot support.
 */
export default function TenantCards({ sessions, symbols, selected, onSelect }: TenantCardsProps) {
  const status = useStatusDocument();
  const groups = groupSessionsByDate(sessions.sessions);
  // The route orders newest day first and grouping preserves that order.
  const today = groups[0]?.sessions ?? [];

  const rows = symbols.document?.symbols ?? [];
  const rowFor = (session: string): TosSymbolRow | null =>
    rows.find((row) => row.session?.name === session) ?? null;

  // A card whose session is still running follows the same intraday cadence as
  // the panel below it — the host rewrites every live session's document, not
  // just the selected one, and a card frozen at its boot reading would
  // disagree with ③ about the same tenant.
  const documents = useQueries({
    queries: today.map((entry) =>
      barsQueryOptions(
        entry.session,
        isLiveSession(entry, rowFor(entry.session)) ? config.barsRefetchMs : undefined,
      ),
    ),
  });

  return (
    <section
      aria-label="tenant 현황"
      className="min-w-0 space-y-3"
    >
      <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
        <h2 className="font-semibold">tenant 별 현황</h2>
        <p className="text-sm text-slate-500 dark:text-slate-400">
          종목·방향마다 진입 조건을 몇 개나 채웠는지 봅니다. 카드를 고르면 아래 세 칸이 그 세션을 설명합니다.
        </p>
      </div>

      {today.length === 0 ? (
        <p className="rounded-xl border border-slate-200 bg-white p-4 text-sm text-slate-500 dark:border-slate-800 dark:bg-slate-900 dark:text-slate-400">
          {sessions.failed
            ? '세션 목록을 가져오지 못했습니다. 아래에서 세션 이름으로 조회해 주세요.'
            : '내보낸 세션이 아직 없습니다.'}
        </p>
      ) : (
        <ul
          role="radiogroup"
          aria-label="tenant 선택"
          className="grid min-w-0 gap-3 sm:grid-cols-2 xl:grid-cols-3"
        >
          {today.map((entry, index) => {
            const query = documents[index];
            const response = query?.data;
            const document =
              response?.available && isAcceptedBarsDocument(response.document) ? response.document : null;
            return (
              <TenantCard
                key={entry.session}
                tenant={entry.date != null && status.document?.date === entry.date
                  ? status.document.tenants?.find((tenant) => tenant.name === entry.session)
                  : undefined}
                entry={entry}
                row={rowFor(entry.session)}
                document={document}
                loading={query?.isPending === true}
                selected={entry.session === selected}
                onSelect={onSelect}
              />
            );
          })}
        </ul>
      )}
    </section>
  );
}
