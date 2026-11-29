import { describe, expect, it } from 'vitest';
import {
  barGate,
  barVerdict,
  bestEntryProgress,
  conditionRow,
  conditionRows,
  entryBlockers,
  entryProgress,
  entryWindowOpen,
  fieldScale,
  formatFieldValue,
  gateTally,
  isProbeRule,
  latestCountedBar,
  latestInWindowProgress,
  noEntryReason,
  parseCompare,
  probePredicate,
  probeTally,
  ruleRoles,
  ruleSentence,
  verdictTimeline,
} from './tosDecision';
import type { TosBarsBar } from './tosBars';
import {
  NO_APPROVAL_DETAIL,
  ZERO_POSITION_DETAIL,
  futuresBarsDocument,
  quietBar,
  quietThenTradeDocument,
  rsiStockBarsDocument,
  stockBarsDocument,
} from '@/test/tosBarsFixture';

const futures = futuresBarsDocument();
const stock = stockBarsDocument();
const bars = futures.bars as TosBarsBar[];
const [withheld, quiet, reverted, unjoined, entry, eod] = bars;

describe('units', () => {
  it('reads the scale factor out of the published name', () => {
    expect(fieldScale('close_x100')).toBe(100);
    expect(fieldScale('z_x1000')).toBe(1000);
    expect(fieldScale('entry_window')).toBe(1);
  });

  it('divides a scaled integer back into the number an operator reads', () => {
    // The document carries 73564 because the tenant published close ×100.
    expect(formatFieldValue('close_x100', '73564')).toBe('735.64');
    expect(formatFieldValue('close_x100', '17560000')).toBe('175,600');
    expect(formatFieldValue('z_x1000', '-2377')).toBe('-2.38');
    expect(formatFieldValue('z_x1000', '-1800')).toBe('-1.8');
  });

  it('says 예/아니오 for a boolean and nothing at all for an absent value', () => {
    expect(formatFieldValue('hi_vol', 'true')).toBe('예');
    expect(formatFieldValue('hi_vol', 'false')).toBe('아니오');
    expect(formatFieldValue('hi_vol', null)).toBeNull();
  });
});

describe('one comparison as a sentence', () => {
  it('parses the DSL shape and refuses anything else', () => {
    expect(parseCompare('z_x1000 LE config.z_entry_max_x1000')).toEqual({
      left: 'z_x1000',
      op: 'LE',
      right: 'config.z_entry_max_x1000',
    });
    expect(parseCompare('z_x1000 BETWEEN 1 AND 2')).toBeNull();
    expect(parseCompare(null)).toBeNull();
  });

  it('names the threshold from the DOCUMENT, not from a constant in this bundle', () => {
    const row = conditionRow(
      {
        index: 5,
        expression: 'z_x1000 LE config.z_entry_max_x1000',
        left_value: '-2377',
        right_value: '-1800',
        passed: true,
      },
      0,
    );
    expect(row.name).toBe('VWAP 이탈 z');
    expect(row.actual).toBe('-2.38');
    expect(row.threshold).toBe('≤ -1.8');
    expect(row.short).toBe('VWAP 이탈 z ≤ -1.8');
    expect(row.distance).toBeNull();
  });

  it('says how far a failing numeric condition was from passing', () => {
    const row = conditionRow(
      {
        index: 5,
        expression: 'z_x1000 LE config.z_entry_max_x1000',
        left_value: '-451',
        right_value: '-1800',
        passed: false,
      },
      0,
    );
    // -0.451 has to reach -1.8: 1.349 further down, in the field's own units.
    expect(row.distance).toEqual({ amount: '1.35', direction: 'down' });
  });

  it('turns a boolean gate into 예 rather than a number', () => {
    const row = conditionRow(
      { index: 2, expression: 'hi_vol EQ true', left_value: 'false', right_value: 'true', passed: false },
      0,
    );
    expect(row.name).toBe('변동성 충분');
    expect(row.actual).toBe('아니오');
    expect(row.threshold).toBe('예');
    expect(row.distance).toBeNull();
  });

  it('names a config binding on the right-hand side instead of printing true', () => {
    const row = conditionRow(
      {
        index: 2,
        expression: 'entry_window EQ config.m2_probe_entry_enabled',
        left_value: 'true',
        right_value: 'true',
        passed: true,
      },
      0,
    );
    expect(row.threshold).toBe('프로브 진입 스위치(예)');
  });

  it('shows an unparseable expression rather than guessing at it', () => {
    const row = conditionRow(
      { index: 1, expression: 'something entirely new', left_value: 'x', right_value: 'y', passed: false },
      0,
    );
    expect(row.name).toBe('something entirely new');
    expect(row.threshold).toBeNull();
  });
});

describe('which rule is which', () => {
  it('separates the strategy entry from the order-path probe', () => {
    expect(isProbeRule('R4-M2-PROBE-ENTRY-LONG')).toBe(true);
    expect(isProbeRule('R1-ENTRY-LONG')).toBe(false);
    const roles = ruleRoles(stock.bars?.[1].rules);
    expect(roles.entry?.rule_id).toBe('R1-ENTRY-LONG');
    expect(roles.probe?.rule_id).toBe('R4-M2-PROBE-ENTRY-LONG');
    expect(roles.exits.map((rule) => rule.rule_id)).toEqual([
      'R2-EXIT-VWAP-REVERTED',
      'R3-EXIT-EOD',
    ]);
  });

  it('counts how close a bar was to entering, and names what was missing', () => {
    expect(entryProgress(entry)).toEqual({
      passed: 5,
      total: 5,
      failing: [],
      ruleId: 'R1-ENTRY-LONG',
    });
    const quietProgress = entryProgress(quiet);
    expect(quietProgress?.passed).toBe(0);
    expect(quietProgress?.failing).toEqual([
      '진입 시간대',
      '변동성 충분',
      '극단 이탈 뒤 멈춤',
      '반전 확인',
      'VWAP 이탈 z',
    ]);
  });

  it('reports no score at all for a bar the engine never judged', () => {
    // 0/5 would claim the conditions were checked and came out false.
    expect(entryProgress(withheld)).toBeNull();
  });

  it('reads the comparisons in the document order', () => {
    expect(conditionRows(ruleRoles(entry.rules).entry).map((row) => row.index)).toEqual([1, 2, 3, 4, 5]);
  });
});

describe('gates, as distinct from conditions', () => {
  it('does not call a quiet bar blocked', () => {
    // NO_ACTION_OUTCOME is the record that there was nothing to send.
    expect(barGate(quiet)).toBeNull();
  });

  it('reports the stage that refused a decided bar, with its own sentence', () => {
    expect(barGate(entry)).toEqual({
      reason: 'STAGE_UNKNOWN',
      step: 'INDEPENDENT_APPROVAL',
      label: '독립 승인 — 단계 결과 모름',
      detail: NO_APPROVAL_DETAIL,
    });
    expect(barGate(reverted)?.detail).toBe(ZERO_POSITION_DETAIL);
  });

  it('reports a withheld bar through its own reason, with no stage', () => {
    expect(barGate(withheld)).toMatchObject({ reason: 'TIME_NOT_ADMITTED', step: null });
  });

  it('tallies the session gates, commonest first', () => {
    expect(gateTally(futures.summary)).toEqual([
      { code: 'STAGE_DENIED@CANDIDATE_COMMAND_CONSTRUCTION', label: '주문서 작성 — 단계에서 거절', count: 2 },
      { code: 'STAGE_UNKNOWN@INDEPENDENT_APPROVAL', label: '독립 승인 — 단계 결과 모름', count: 1 },
    ]);
  });
});

describe('the verdict for one bar', () => {
  it('distinguishes «no signal» from «signal, then blocked»', () => {
    const quietVerdict = barVerdict(quiet);
    expect(quietVerdict.kind).toBe('none');
    expect(quietVerdict.blocked).toBe(false);
    expect(quietVerdict.gate).toBeNull();

    const entryVerdict = barVerdict(entry);
    expect(entryVerdict.kind).toBe('entry');
    expect(entryVerdict.blocked).toBe(true);
    expect(entryVerdict.gate?.reason).toBe('STAGE_UNKNOWN');
  });

  it('calls the probe a probe, not an entry signal', () => {
    const verdict = barVerdict(stock.bars?.[1] as TosBarsBar);
    expect(verdict.kind).toBe('probe');
    expect(verdict.headline).toBe('시험 진입');
    expect(verdict.blocked).toBe(false);
  });

  it('never reports an unevaluated bar as «no signal»', () => {
    expect(barVerdict(withheld).kind).toBe('withheld');
    expect(barVerdict(withheld).failing).toEqual([]);
    expect(barVerdict(unjoined).kind).toBe('unjoined');
  });

  it('names the exit rule that fired', () => {
    expect(barVerdict(eod)).toMatchObject({ kind: 'exit', ruleId: 'R3-EXIT-EOD', blocked: true });
  });
});

describe('the timeline', () => {
  it('emits one row per change, and nothing for a repeat', () => {
    const timeline = verdictTimeline(bars);
    expect(timeline.map((row) => row.timeKst)).toEqual([
      '08:45',
      '08:46',
      '08:48',
      '09:00',
      '09:14',
      '15:45',
    ]);
    expect(timeline.every((row) => row.run === 1)).toBe(true);
  });

  it('collapses a run of identical verdicts into one row that counts them', () => {
    const repeated = [quiet, { ...quiet, time_kst: '08:47' }, { ...quiet, time_kst: '08:49' }, entry];
    const timeline = verdictTimeline(repeated);
    expect(timeline).toHaveLength(2);
    expect(timeline[0]).toMatchObject({ timeKst: '08:46', run: 3 });
    expect(timeline[1]).toMatchObject({ timeKst: '09:14', run: 1 });
  });

  it('does NOT collapse two «신호 없음» bars that failed different conditions', () => {
    // The 005380 run 09:03–09:21: the entry window opens mid-run, so from
    // 09:15 only the two indicator gates still fail. Collapsing them printed
    // the 09:03 wording — «미충족: 진입 시간대, …» — over bars whose window was
    // open, which is a false statement about a real session.
    const shut = quietBar('09:03');
    const open = quietBar('09:15', { entry_window: true });
    const timeline = verdictTimeline([shut, open]);
    expect(timeline).toHaveLength(2);
    expect(timeline[0].verdict.failing).toContain('진입 시간대');
    expect(timeline[1].verdict.failing).not.toContain('진입 시간대');
  });

  it('still collapses two bars that failed the SAME conditions', () => {
    const timeline = verdictTimeline([quietBar('09:03'), quietBar('09:04')]);
    expect(timeline).toHaveLength(1);
    expect(timeline[0].run).toBe(2);
  });

  it('separates a gated decision from the same decision ungated', () => {
    // The probe fires twice on 005930: once through, once into the approval
    // gate. Collapsing them would hide the only interesting difference.
    const timeline = verdictTimeline(stock.bars as TosBarsBar[]);
    expect(timeline.map((row) => row.verdict.blocked)).toEqual([false, false, true, true]);
  });
});

describe('the day in aggregate', () => {
  it('ranks the entry conditions by how often they were false', () => {
    const blockers = entryBlockers(futures.summary);
    expect(blockers[0].name).toBe('진입 시간대');
    expect(blockers[0].failedPct).toBe(75);
    // hi_vol held on two of four judged bars, so it is the least of the five.
    expect(blockers[blockers.length - 1]).toMatchObject({ name: '변동성 충분', failedPct: 50 });
  });

  it('ranks the STRATEGY entry rule, never the probe', () => {
    // R4's id also contains ENTRY. Ranking its comparisons would answer «무엇이
    // 시험 주문을 막았나» under a heading that promises «무엇이 진입을 막았나».
    expect(entryBlockers(stock.summary).map((blocker) => blocker.expression)).toEqual([
      'stall_ok EQ true',
      'reversal_ok EQ true',
      'entry_window EQ true',
      'hi_vol EQ true',
      'z_x1000 LE config.z_entry_max_x1000',
    ]);
  });

  it('finds the last bar the engine actually judged', () => {
    expect(latestCountedBar(bars)?.time_kst).toBe('15:45');
    expect(latestCountedBar([withheld])).toBeNull();
    expect(latestCountedBar([])).toBeNull();
  });
});

describe('«오늘 왜 진입이 없었나» (noEntryReason)', () => {
  it('names the narrowest condition on a day the conditions never stood', () => {
    // The stock fixture: stall_ok and reversal_ok failed on every judged bar,
    // and the only ACTION bars are the probe's — which are not entries.
    const reason = noEntryReason(stock);
    expect(reason).toEqual({
      blockedBars: 0,
      conditionCount: 5,
      narrowest: {
        name: '극단 이탈 뒤 멈춤',
        termKey: 'stall_ok',
        short: '극단 이탈 뒤 멈춤',
        trueBars: 0,
        bars: 3,
      },
    });
  });

  it('picks exactly the condition BlockingConditions ranks first', () => {
    // The card and ④ must never name different bottlenecks: the narrowest is
    // entryBlockers' own first row, on every fixture whose day had no entry.
    for (const document of [futures, stock]) {
      const expected = entryBlockers(document.summary)[0];
      expect(noEntryReason(document)?.narrowest).toMatchObject({
        name: expected.name,
        termKey: expected.termKey,
        trueBars: (expected.bars ?? 0) - (expected.failedBars ?? 0),
        bars: expected.bars,
      });
    }
    // ...and on the futures fixture that first row is 진입 시간대, as the
    // BlockingConditions test above asserts.
    expect(noEntryReason(futures)?.narrowest?.name).toBe('진입 시간대');
  });

  it('counts the bars whose conditions all held but a gate stopped', () => {
    // 09:14 met everything and INDEPENDENT_APPROVAL never answered: one entry
    // decision, zero entries, one blocked bar.
    const reason = noEntryReason(futures);
    expect(reason?.blockedBars).toBe(1);
    // A boolean gate has no threshold to show — the name alone is the phrase.
    expect(reason?.narrowest?.short).toBe('진입 시간대');
  });

  it('says nothing on a day that entered', () => {
    // The RSI tenant's 09:21 entry stood ungated; the quiet-then-trade day has
    // its 11:18. «진입 0» would be a lie on either.
    expect(noEntryReason(rsiStockBarsDocument())).toBeNull();
    expect(noEntryReason(quietThenTradeDocument())).toBeNull();
  });

  it('says nothing when there is nothing to explain with', () => {
    expect(noEntryReason(null)).toBeNull();
    // No entry rule in the summary and no gated entry among the bars.
    const noRules = { ...stock, summary: { ...stock.summary, rules: [] } };
    expect(noEntryReason(noRules)).toBeNull();
    // A zero denominator is «아무 봉도 판단하지 못했다», not «조건이 좁았다».
    const unjudged = {
      ...stock,
      summary: {
        ...stock.summary,
        rules: [
          {
            label: 'R1',
            rule_id: 'R1-ENTRY-LONG',
            compares: [
              { index: 1, expression: 'entry_window EQ true', failed_bars: 0, bars: 0, failed_pct: null },
            ],
          },
        ],
      },
    };
    expect(noEntryReason(unjudged)).toBeNull();
  });

  it('keeps the blocked count when the summary is gone', () => {
    // The bars still say one decided entry was stopped; only the condition
    // tally is unsayable.
    const reason = noEntryReason({ ...futures, summary: null });
    expect(reason).toEqual({ blockedBars: 1, conditionCount: 0, narrowest: null });
  });

  it('resolves a numeric threshold from the document’s own bindings', () => {
    const document = stockBarsDocument();
    const entryRule = document.summary?.rules?.find((rule) => rule.rule_id === 'R1-ENTRY-LONG');
    for (const compare of entryRule?.compares ?? []) {
      // Make the z comparison the day's bottleneck: false on every judged bar.
      compare.failed_bars = compare.expression?.startsWith('z_x1000') ? 3 : 0;
      compare.failed_pct = compare.expression?.startsWith('z_x1000') ? 100 : 0;
    }
    const reason = noEntryReason(document);
    expect(reason?.narrowest).toMatchObject({
      name: 'VWAP 이탈 z',
      termKey: 'z',
      short: 'VWAP 이탈 z ≤ -1.8',
      trueBars: 0,
      bars: 3,
    });
    // Without the binding the number is unknowable — the name stays, no digit
    // is invented.
    document.bindings = { values: {} };
    expect(noEntryReason(document)?.narrowest?.short).toBe('VWAP 이탈 z');
  });

  it('honours the document’s probe flags over the id marker', () => {
    // A tenant whose probe is named without the PROBE marker: the document
    // says probe, so its ACTION bars are not entries here either.
    const document = stockBarsDocument();
    document.bars = (document.bars ?? []).map((bar) =>
      bar.decision_rule_id === 'R4-M2-PROBE-ENTRY-LONG'
        ? { ...bar, decision_rule_id: 'R4-ORDER-PATH-CHECK' }
        : bar,
    );
    document.explain = {
      ...document.explain,
      rules: [...(document.explain?.rules ?? []), { rule_id: 'R4-ORDER-PATH-CHECK', probe: true }],
    };
    // Two probe decisions, one gated — still no ENTRY, so still a reason.
    const reason = noEntryReason(document);
    expect(reason?.blockedBars).toBe(0);
    expect(reason?.narrowest?.name).toBe('극단 이탈 뒤 멈춤');
  });
});

describe('how close the day came', () => {
  it('answers with the best in-window bar, not the EOD one', () => {
    // 15:45 is an EOD bar whose entry window is shut; 09:14 is the one that
    // met everything. Reporting the last bar makes every card read 1/5 every
    // evening and answers nothing.
    expect(bestEntryProgress(bars)).toMatchObject({
      timeKst: '09:14',
      progress: { passed: 5, total: 5 },
    });
    expect(latestInWindowProgress(bars)?.timeKst).toBe('09:14');
  });

  it('reads the entry window off the bar, and admits when there is none', () => {
    expect(entryWindowOpen(entry)).toBe(true);
    expect(entryWindowOpen(quiet)).toBe(false);
    expect(entryWindowOpen({ env_values: {}, fields: {} })).toBeNull();
  });

  it('treats a tenant that publishes no window as all-eligible', () => {
    // Unknown must not silently mean 「해당 봉 없음」 for a tenant whose window
    // this page cannot see — the bar still carries a judged entry rule.
    const windowless = { ...quiet, env_values: {}, fields: {} };
    expect(entryWindowOpen(windowless)).toBeNull();
    expect(bestEntryProgress([windowless])).toMatchObject({ timeKst: '08:46' });
  });

  it('excludes a judged bar whose window was shut', () => {
    expect(bestEntryProgress([quiet])).toBeNull();
    expect(latestInWindowProgress([quiet])).toBeNull();
  });
});

describe('the probe, counted honestly', () => {
  it('separates probe firings from orders that actually left', () => {
    // 005930 on 2026-11-25: the probe fired on every in-window bar and one
    // order was sent. 「325회」 alone reads as 325 trades.
    const tally = probeTally(stock.bars as TosBarsBar[]);
    expect(tally.fired).toBe(2);
    expect(tally.passed).toBe(1);
    expect(tally.gates).toEqual([
      { code: 'STAGE_UNKNOWN@INDEPENDENT_APPROVAL', label: '독립 승인 — 단계 결과 모름', count: 1 },
    ]);
  });

  it('reports nothing for a tenant that runs no probe', () => {
    expect(probeTally(bars)).toEqual({ fired: 0, passed: 0, gates: [], ruleIds: [] });
  });

  it('names the rule ids it actually counted, so no caller hardcodes one', () => {
    // The probe rule id is tenant content; a caption built from a literal
    // would put 005930's id on another tenant's card.
    expect(probeTally(stock.bars!).ruleIds).toEqual(['R4-M2-PROBE-ENTRY-LONG']);
  });
});

describe('a tenant whose rule set is not Setup D', () => {
  const rsi = rsiStockBarsDocument();

  it('picks the RSI·%R rule as the entry rule', () => {
    const roles = ruleRoles(rsi.bars?.[0].rules);
    expect(roles.entry?.rule_id).toBe('R1-ENTRY-LONG-RSI-WR');
    expect(roles.probe).toBeNull();
    expect(roles.exits.map((rule) => rule.rule_id)).toEqual([
      'R2-EXIT-RSI-RECOVERED',
      'R3-EXIT-EOD',
    ]);
  });

  it("scores it n/3, with that tenant's own condition names", () => {
    expect(entryProgress(rsi.bars?.[1])).toEqual({
      passed: 1,
      total: 3,
      failing: ['RSI 과매도', '윌리엄스 %R 과매도'],
      ruleId: 'R1-ENTRY-LONG-RSI-WR',
    });
  });

  it('ranks ITS blockers, not Setup D field names', () => {
    expect(entryBlockers(rsi.summary).map((blocker) => blocker.name)).toEqual([
      'RSI 과매도',
      '윌리엄스 %R 과매도',
      '진입 시간대',
    ]);
  });
});

describe('values this page refuses to guess at', () => {
  it('says 알 수 없음 for an absent left value, and offers no distance', () => {
    const row = conditionRow(
      {
        index: 5,
        expression: 'z_x1000 LE config.z_entry_max_x1000',
        left_value: null,
        right_value: '-1800',
        passed: null,
      },
      0,
    );
    expect(row.actual).toBe('알 수 없음');
    expect(row.passed).toBeNull();
    expect(row.distance).toBeNull();
  });

  it('points a SHORT threshold the other way', () => {
    // R1-ENTRY-SHORT compares with GE: the value has to rise to pass.
    const row = conditionRow(
      {
        index: 5,
        expression: 'z_x1000 GE config.z_entry_min_x1000',
        left_value: '-451',
        right_value: '1800',
        passed: false,
      },
      0,
    );
    expect(row.threshold).toBe('≥ 1.8');
    expect(row.distance).toEqual({ amount: '2.25', direction: 'up' });
  });

  it('offers no direction for an equality that merely has to differ', () => {
    const row = conditionRow(
      { index: 1, expression: 'volume EQ 500', left_value: '480', right_value: '500', passed: false },
      0,
    );
    expect(row.distance).toBeNull();
  });
});

describe('프로브 판정', () => {
  const probeId = 'R4-M2-PROBE-ENTRY-LONG';

  it('believes the document over the rule id’s spelling', () => {
    // The marker heuristic reads «PROBE» out of an id. The operator map is the
    // only thing that actually knows, so when the document explains a rule the
    // document decides — in both directions.
    const flagged = probePredicate({
      schema_version: 1,
      explain: { rules: [{ rule_id: 'R9-QUIET-ENTRY', probe: true }] },
    });
    expect(flagged('R9-QUIET-ENTRY')).toBe(true);

    const cleared = probePredicate({
      schema_version: 1,
      explain: { rules: [{ rule_id: probeId, probe: false }] },
    });
    expect(cleared(probeId)).toBe(false);
  });

  it('keeps the id heuristic for a rule the explanation does not mention', () => {
    const partial = probePredicate({
      schema_version: 1,
      explain: { rules: [{ rule_id: 'R1-ENTRY-LONG', probe: false }] },
    });
    expect(partial(probeId)).toBe(true);
    expect(partial('R1-ENTRY-LONG')).toBe(false);
  });

  it('falls back entirely on a document with no explanation', () => {
    // Every bars document written before 2026-11-25 carries none.
    expect(probePredicate(null)(probeId)).toBe(true);
    expect(probePredicate({ schema_version: 1 })('R1-ENTRY-LONG')).toBe(false);
    expect(probePredicate({ schema_version: 1, explain: { rules: [] } })(probeId)).toBe(true);
  });

  it('answers false for no rule at all', () => {
    expect(probePredicate(null)(null)).toBe(false);
  });

  it('reaches the readers that classify a bar', () => {
    const bar = stockBarsDocument().bars!.find((row) => row.decision_rule_id === probeId)!;
    expect(barVerdict(bar).kind).toBe('probe');
    // The document says this one is NOT a probe: the verdict follows it.
    const cleared = probePredicate({
      schema_version: 1,
      explain: { rules: [{ rule_id: probeId, probe: false, decision_kind: 'ACTION' }] },
    });
    expect(barVerdict(bar, cleared).kind).toBe('entry');
  });
});

describe('규칙의 뜻', () => {
  it('prefers the sentence the strategy author wrote', () => {
    const document = futuresBarsDocument();
    const sentence = ruleSentence(document, 'R1-ENTRY-LONG');
    expect(sentence?.source).toBe('document');
    expect(sentence?.text).toContain('entry window open');
  });

  it('falls back to the glossary when the export carried no explanation', () => {
    const sentence = ruleSentence({ schema_version: 1 }, 'R1-ENTRY-LONG');
    expect(sentence?.source).toBe('glossary');
    expect(sentence?.text).toContain('매수를 제안합니다');
  });

  it('offers nothing for a rule neither side knows', () => {
    expect(ruleSentence({ schema_version: 1 }, 'R9-NOT-A-RULE')).toBeNull();
    expect(ruleSentence(null, null)).toBeNull();
  });
});
