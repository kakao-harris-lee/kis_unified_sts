import { describe, expect, it } from 'vitest';
import {
  GLOSSARY,
  glossaryKey,
  issueExplanation,
  positionAbsentSentence,
  standingReason,
  glossaryLabel,
  glossaryTerm,
  haltExplanation,
  haltPairLabel,
} from './tosGlossary';
import { parseCompare } from './tosDecision';
import {
  futuresBarsDocument,
  statusDocument,
  rsiStockBarsDocument,
  stockBarsDocument,
  symbolsDocument,
} from '@/test/tosBarsFixture';

// All three tenant shapes, because they do NOT share a vocabulary: 005380
// publishes rsi/wr fields and its own rule ids, and a glossary that covered
// only Setup D would pass on four tenants and leave that one in raw English.
const documents = [futuresBarsDocument(), stockBarsDocument(), rsiStockBarsDocument()];

/** Every raw string the fixtures would put on screen as a term. */
function jargon(): string[] {
  const names = new Set<string>();
  // The P2 blocks put three more families of raw code on screen: the rule ids
  // and field names the explanation carries, the assumption codes beside the
  // hypothetical total, and the reason each skipped decision was left out.
  for (const document of documents) {
    for (const rule of document.explain?.rules ?? []) {
      if (rule.rule_id) names.add(rule.rule_id);
      if (rule.decision_kind) names.add(rule.decision_kind);
      for (const field of rule.fields ?? []) names.add(field);
    }
    if (document.explain?.default?.rule_id) names.add(document.explain.default.rule_id);
    const hypothetical = document.hypothetical_pnl;
    for (const code of hypothetical?.assumptions ?? []) names.add(code);
    for (const skipped of hypothetical?.skipped_decisions ?? []) {
      if (skipped.reason) names.add(skipped.reason);
      if (skipped.rule_id) names.add(skipped.rule_id);
      if (skipped.decision_kind) names.add(skipped.decision_kind);
    }
    for (const trade of hypothetical?.trades ?? []) {
      if (trade.entry_rule_id) names.add(trade.entry_rule_id);
      if (trade.exit_rule_id) names.add(trade.exit_rule_id);
    }
  }
  // …the status board puts its issue codes on screen,
  for (const issue of statusDocument().issues ?? []) {
    const reading = issueExplanation(issue.text);
    if (reading) names.add(reading.code);
  }
  // …and the per-symbol document prints the PnL basis and the status of every
  // order the FIFO could not account for.
  for (const row of symbolsDocument().symbols ?? []) {
    for (const period of [row.pnl?.today, row.pnl?.cumulative]) {
      if (period?.pnl_basis) names.add(period.pnl_basis);
    }
    for (const attempt of row.pnl?.unresolved?.attempts ?? []) {
      if (attempt.status) names.add(attempt.status);
    }
  }
  for (const document of documents) {
    for (const bar of document.bars ?? []) {
      if (bar.decision_rule_id) names.add(bar.decision_rule_id);
      if (bar.decision_kind) names.add(bar.decision_kind);
      if (bar.evidence?.halt_reason) names.add(bar.evidence.halt_reason);
      if (bar.evidence?.halt_step) names.add(bar.evidence.halt_step);
      if (bar.evidence?.withheld_reason) names.add(bar.evidence.withheld_reason);
      if (bar.evidence?.outcome_type) names.add(bar.evidence.outcome_type);
      for (const rule of bar.rules ?? []) {
        if (rule.rule_id) names.add(rule.rule_id);
        for (const compare of rule.compares ?? []) {
          const parsed = parseCompare(compare.expression);
          if (parsed) {
            names.add(parsed.left);
            if (parsed.right.startsWith('config.')) names.add(parsed.right);
          }
        }
      }
    }
    if (document.default?.rule_id) names.add(document.default.rule_id);
  }
  return [...names];
}

describe('the glossary', () => {
  it('explains every term the fixtures put on screen', () => {
    // This is the whole point of the page change: a rule id, a gate code or a
    // published field that reaches an operator without a plain-Korean name is
    // the defect being fixed, so a new one has to be added here to land.
    const missing = jargon().filter((name) => glossaryTerm(name) === null);
    expect(missing).toEqual([]);
  });

  it('resolves a scaled alias through its bare name', () => {
    expect(glossaryKey('close_x100')).toBe('close');
    expect(glossaryKey('z_x1000')).toBe('z');
    expect(glossaryKey('entry_window')).toBe('entry_window');
    expect(glossaryTerm('close_x100')).toBe(glossaryTerm('close'));
  });

  it('guards the harvest itself, so the check above cannot be vacuous', () => {
    // If the fixtures ever stop carrying the P2 blocks, the loop above would
    // pass by inspecting nothing.
    const names = jargon();
    expect(names).toContain('R4-M2-PROBE-ENTRY-LONG');
    expect(names).toContain('FILL_AT_DECISION_BAR_CLOSE');
    expect(names).toContain('NOT_ENGINE_COUNTED');
    expect(names).toContain('EXECUTION');
    expect(names).toContain('NO_FILL');
  });

  it('explains every word the money columns add', () => {
    // Requirement 6 of the legibility plan: a new term on screen gets a
    // sentence, or this job fails rather than the operator guessing.
    for (const key of [
      'realized_pnl',
      'hypothetical_pnl',
      'fill_assumption',
      'round_trip',
      'unresolved_order',
      'clean_streak',
      'level_blocked',
      'level_check',
      'resident_paper',
      'field_definition',
    ]) {
      expect(glossaryTerm(key), key).not.toBeNull();
    }
  });

  it('explains the cost, risk and execution terms the day journal adds', () => {
    for (const key of [
      'MDD',
      'worst_day',
      'max_loss_streak',
      'days_counted',
      'never_sent',
      'broker_flat_release',
      'broker_flat_release_refused',
      'partial_fill',
      'same_side_retries',
      'stop_execution',
      'price_difference',
      'lower_bound',
    ]) {
      expect(glossaryTerm(key), key).not.toBeNull();
    }
    expect(glossaryTerm('same_side_retries')?.label).toContain('추정');
    // The CLI journal's word for the same count. «미전송» denied the send that
    // one of the two shapes under this key actually made.
    expect(glossaryTerm('never_sent')?.label).toBe('브로커 미접수');
    expect(glossaryTerm('broker_flat_release')?.meaning).toContain('체결로 증명된 해제가 아니');
    // The two are separate facts: the release did NOT happen. What the term
    // must NOT claim is that the reservation is still held — the exporter never
    // reads the ledger afterwards, so the one thing it can state is the day's
    // verdict (issue #1317).
    expect(glossaryTerm('broker_flat_release_refused')?.meaning).toContain('거부로 끝난');
    expect(glossaryTerm('broker_flat_release_refused')?.meaning).toContain(
      '깨끗한 날로 세지 않습니다',
    );
    expect(glossaryTerm('broker_flat_release_refused')?.meaning).not.toContain('한도를 물고');
    expect(glossaryTerm('lower_bound')?.meaning).toContain('최소값');
    // «대상 일수» counts the window's dates, countable or not, and one
    // uncountable day empties all three statistics — «계산에 포함한 날» read as
    // «이 수만큼 쌓인 통계» beside an empty MDD.
    expect(glossaryTerm('days_counted')?.meaning).toContain('셀 수 없는 날도');
  });

  it('explains the proof and cost codes the kernel writes raw', () => {
    // `riskstate/service.py` ("PROOF_UNAVAILABLE"),
    // `riskstate/close_bound.py::CLOSE_BOUND_UNPROVEN` and
    // `hypothetical_pnl.py::EXCLUDE_SLIPPAGE_UNSET` — codes other /tos blocks
    // print through this one glossary.
    expect(glossaryTerm('PROOF_UNAVAILABLE')?.label).toBe('보유 증명을 받지 못함');
    expect(glossaryTerm('ENTRY_BOUND_UNPROVEN')?.label).toBe(
      '진입 기록으로 남은 수량을 증명하지 못함',
    );
    expect(glossaryTerm('SLIPPAGE_UNSET')?.label).toBe('슬리피지 미설정');
    for (const key of ['PROOF_UNAVAILABLE', 'ENTRY_BOUND_UNPROVEN', 'SLIPPAGE_UNSET']) {
      expect(glossaryTerm(key)?.meaning, key).toMatch(/다\.$|니다\.$/);
    }
  });

  it('shows a term this page has never seen as itself, rather than hiding it', () => {
    // A tenant may publish a field no release of this page knows about.
    expect(glossaryTerm('a_brand_new_field')).toBeNull();
    expect(glossaryLabel('a_brand_new_field')).toBe('a_brand_new_field');
    expect(glossaryLabel(null)).toBe('알 수 없음');
  });

  it('words a REASON@STEP pair as the stage first, then what it did', () => {
    expect(haltPairLabel('STAGE_DENIED', 'VENUE_ADMISSIBILITY_DECISION')).toBe(
      '거래소 수용 판정 — 단계에서 거절',
    );
    expect(haltPairLabel('TIME_NOT_ADMITTED', null)).toBe('시간 미인정');
  });

  describe('주문서 작성 단계의 거절', () => {
    const STEP = 'CANDIDATE_COMMAND_CONSTRUCTION';

    it('names the zero-position case only when the evidence says so', () => {
      expect(
        haltExplanation('STAGE_DENIED', STEP, "quantity_basis 'ZERO_POSITION' closes a position…"),
      ).toMatch(/닫을 보유가 없어/);
      expect(haltExplanation('STAGE_DENIED', STEP, null, 'FLAT')).toMatch(/닫을 보유가 없어/);
    });

    it('stays generic for the other denials of the same step', () => {
      // tos/src/tos/egressgw/construction.py denies here for roughly two dozen
      // reasons, most of them sizing on an ENTRY. Calling all of them
      // «닫을 보유가 없어» was wrong on most of an entry-heavy day.
      const sizing = haltExplanation('STAGE_DENIED', STEP, 'risk sizing produced zero quantity', 'ACTION');
      expect(sizing).toBe('수량·가격을 정하지 못해 주문서를 만들지 못했습니다.');
      expect(haltExplanation('STAGE_DENIED', STEP, null, 'ACTION')).toBe(sizing);
    });
  });

  it('puts TOS, not the exchange, behind the venue verdict', () => {
    // The web tier never calls KIS and neither does this stage: it is TOS's
    // own check against the venue's rules.
    expect(haltExplanation('STAGE_DENIED', 'VENUE_ADMISSIBILITY_DECISION')).toMatch(
      /TOS 가 판정했습니다/,
    );
  });

  it('explains the aggregate-risk stage that older documents carry', () => {
    expect(glossaryTerm('AGGREGATE_RISK_DECISION')).not.toBeNull();
    expect(haltExplanation('STAGE_DENIED', 'AGGREGATE_RISK_DECISION')).toMatch(/한도를 넘습니다/);
  });

  it('offers no sentence for a stop this page has never seen', () => {
    expect(haltExplanation('STAGE_DENIED', 'SOME_FUTURE_STAGE')).toBeNull();
    expect(haltExplanation(null, null)).toBeNull();
  });

  it('keeps every meaning a sentence, not a label repeated', () => {
    for (const [key, term] of Object.entries(GLOSSARY)) {
      expect(term.label, key).not.toBe('');
      expect(term.meaning.length, key).toBeGreaterThan(term.label.length);
    }
  });
});

describe('상태판 이슈 문장', () => {
  it('turns the board’s CLI row into one sentence and an action', () => {
    const overrun = issueExplanation(
      'MARKETFEED_PASS_OVERRUN 4행 — 최악 pass 7983ms > 창 500ms (tick 1ms + post-pass 7982ms, seq 11010)',
    );
    expect(overrun?.code).toBe('MARKETFEED_PASS_OVERRUN');
    expect(overrun?.sentence).toMatch(/런타임은 이 행으로 아무 것도 결정하지 않습니다/);
    expect(overrun?.action).toBe('반복되면 확인');
  });

  it('reads a standing-approval row by its REASON, not by its code', () => {
    // The routine one and the ones that stop the day share a code. Wording
    // them alike would teach the operator to ignore the wrong one.
    const routine = issueExplanation(
      'APPROVAL_STANDING_NOT_COVERED 1행 (open_over_outstanding_reservation 1)',
    );
    expect(routine?.action).toBe('조치 불필요');
    expect(routine?.sentence).toMatch(/정상 동작입니다/);

    const serious = issueExplanation('APPROVAL_STANDING_NOT_COVERED 1행 (code_digest_mismatch 1)');
    expect(serious?.action).toBe('확인 필요');
    expect(serious?.sentence).toMatch(/봐야 하는 상태입니다/);
  });

  it('explains the release.yaml line without claiming the code differed', () => {
    const reading = issueExplanation(
      'release.yaml 의 expected_code_digest 를 찾지 못해 code_digest 를 대조하지 않았다',
    );
    expect(reading?.sentence).toMatch(/대조하지 못했습니다/);
    expect(reading?.sentence).toMatch(/코드가 달랐다는 뜻은 아니고/);
  });

  it('says nothing about a code this page has never seen', () => {
    expect(issueExplanation('SOME_FUTURE_CODE 3행 — 무슨 일인가')).toBeNull();
    expect(issueExplanation('생산자 stale=3')).toBeNull();
    expect(issueExplanation(null)).toBeNull();
  });
});

describe('승인 단계의 standing 사유', () => {
  const approval = 'INDEPENDENT_APPROVAL';

  it('separates the routine reason from the ones that stop the day', () => {
    const routine = standingReason('no decision available · standing: open_over_outstanding_reservation');
    expect(routine?.routine).toBe(true);
    expect(haltExplanation('STAGE_UNKNOWN', approval, 'x · standing: open_over_outstanding_reservation'))
      .toMatch(/정상 동작입니다/);

    for (const reason of ['uses_exhausted', 'code_digest_mismatch', 'trading_date_mismatch']) {
      const reading = standingReason(`x · standing: ${reason}`);
      expect(reading?.routine, reason).toBe(false);
      expect(reading?.sentence, reason).not.toMatch(/정상/);
    }
  });

  it('carries the action suffix the kernel appends to uses_exhausted', () => {
    const reading = standingReason('x · standing: uses_exhausted:OPEN-LONG-BUY');
    expect(reading?.reason).toBe('uses_exhausted');
  });

  it('keeps today’s wording for a document written before the suffix existed', () => {
    expect(standingReason('no independent approval decision is available')).toBeNull();
    expect(haltExplanation('STAGE_UNKNOWN', approval, 'no independent approval decision is available'))
      .toMatch(/모르는 것은 허가로 치지 않으므로/);
  });
});

describe('포지션 값이 없는 사유', () => {
  // The kernel's whole PositionContextReason enum — the twelve codes a bars
  // document can carry as `position.reason`. PRESENT is the success marker,
  // never an absence reason; it is here so the enum resolves whole.
  const CODES = [
    'PRESENT',
    'PRICE_FIELD_UNUSABLE',
    'STORE_READ_FAILED',
    'QUANTITY_UNSETTLED',
    'BOUND_REFUSED',
    'HELD_QUANTITY_UNUSABLE',
    'READINGS_DISAGREE',
    'SIDE_DISAGREES_WITH_SEAL',
    'ENTRY_SEAL_NOT_SOLE',
    'ENTRY_PRICE_UNUSABLE',
    'ENTRY_EVENT_MISSING',
    'PROJECTION_REFUSED',
  ];

  it('explains every one of the twelve codes in plain Korean', () => {
    for (const code of CODES) {
      const term = glossaryTerm(code);
      expect(term, code).not.toBeNull();
      // A sentence, not the code repeated — the card prints this verbatim.
      expect(positionAbsentSentence(code), code).toBe(term?.meaning);
      expect(positionAbsentSentence(code), code).not.toBe(code);
    }
  });

  it('shows a code this page has never seen as itself, rather than hiding it', () => {
    expect(positionAbsentSentence('SOME_FUTURE_REASON')).toBe('SOME_FUTURE_REASON');
    expect(positionAbsentSentence(null)).toBe('사유가 기록되지 않았습니다');
    expect(positionAbsentSentence(undefined)).toBe('사유가 기록되지 않았습니다');
  });

  it('names the entry price bases the held line must state', () => {
    // «주문가 기준» / «체결가 기준» — the card must say which one the entry
    // price is, and a raw ORDER/EXECUTION on screen would be jargon.
    expect(glossaryLabel('ORDER')).toBe('주문가 기준');
    expect(glossaryLabel('EXECUTION')).toBe('체결가 기준');
  });
});
