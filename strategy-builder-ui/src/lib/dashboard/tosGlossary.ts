// The ONE plain-Korean glossary for /tos. Every jargon term, rule id, gate code
// and flag the page can render resolves through here, so a term explained in
// one section cannot be explained differently — or left unexplained — in
// another.
//
// SOURCE OF TRUTH, and the direction of the dependency: the *numbers* in these
// meanings restate tenant content —
// `config/tos_runtime/<tree>/fields.yaml` (field definitions and thresholds)
// and `config/tos_runtime/<tree>/strategies/*.strategy.yaml` (`rationale:`).
// They are identical across all five CP-3 tenants today, which is the only
// reason one shared sentence can carry a number at all. A tenant that repoints
// one of them makes the sentence here stale, so the number the operator ACTS on
// is never read from this file: the per-bar checklist prints the threshold the
// bars document itself carries (`compares[].right_value`), and this text stays
// the conceptual explanation beside it.
//
// Nothing here is read from an API. It is UI vocabulary, which is why it is a
// TS map rather than a field on a response: phase 2 may add an exporter-side
// description, and that will replace this map's values rather than this map's
// callers.

export interface GlossaryTerm {
  /** The plain-Korean name that REPLACES the jargon on screen. */
  label: string;
  /** One sentence: what it means, in the operator's terms. */
  meaning: string;
}

/**
 * Keys are the raw strings the documents carry — published field names, config
 * binding names, rule ids, halt reasons, halt steps, decision kinds, evidence
 * outcome types, bar flags and basis names.
 *
 * A key absent here is NOT an error: `glossaryTerm` returns null and callers
 * fall back to the raw string. A tenant may publish a field this page has never
 * seen, and showing its raw name is strictly better than hiding it.
 */
export const GLOSSARY: Record<string, GlossaryTerm> = {
  // --- published fields: prices and indicators ------------------------------
  close: { label: '종가', meaning: '그 1분봉이 닫힌 가격입니다.' },
  open: { label: '시가', meaning: '그 1분봉이 열린 가격입니다.' },
  high: { label: '고가', meaning: '그 1분봉의 최고가입니다.' },
  low: { label: '저가', meaning: '그 1분봉의 최저가입니다.' },
  volume: { label: '거래량', meaning: '그 1분봉 동안 체결된 수량입니다.' },
  vwap: {
    label: 'VWAP',
    meaning: '거래량으로 가중한 그날의 평균가입니다. 전략은 가격이 여기서 얼마나 벌어졌다가 돌아오는지를 봅니다.',
  },
  atr14: {
    label: 'ATR(14)',
    meaning: '최근 14봉의 평균 변동폭입니다. 가격 차이를 「ATR 몇 배」로 환산하는 자입니다.',
  },
  z: {
    label: 'VWAP 이탈 z',
    meaning: '(종가 − VWAP) ÷ ATR. 가격이 평균가에서 ATR 몇 배만큼 벌어졌는지로, 음수면 평균가 아래입니다.',
  },
  session_token: { label: '세션 날짜표', meaning: '그 봉이 속한 거래일을 가리키는 표식입니다.' },

  // --- published fields: boolean gates --------------------------------------
  entry_window: {
    label: '진입 시간대',
    meaning: '장 시작 15분 뒤부터 345분까지입니다. 이 창 밖에서는 새로 진입하지 않습니다.',
  },
  hi_vol: {
    label: '변동성 충분',
    meaning:
      '진입 시간대 안에서 ATR(14)이 최근 분포(780봉 90퍼센타일)의 0.9배 이상인지입니다. 시간대 밖에서는 언제나 거짓이고, 기준 분포가 아직 쌓이지 않은 장 초반에는 통과로 봅니다.',
  },
  stall_ok: {
    label: '극단 이탈 뒤 멈춤',
    meaning:
      '먼저 「변동성 충분」이 서고 평균가 이탈 z의 절댓값이 1.8 이상이어야 합니다. 그 상태에서 가격이 최근 15봉의 고·저로부터 ATR 1.5배 안에 머물러 더 밀리지 않았으면 통과입니다. 극단까지 벌어지지 않은 평범한 봉에서는 거짓입니다.',
  },
  reversal_ok: {
    label: '반전 확인',
    meaning:
      '「극단 이탈 뒤 멈춤」이 선 위에, 직전 봉 대비 방향이 돌아섰고 평균가 이탈 폭이 ATR 0.2배 이상 줄었는지입니다. 직전 종가를 아직 모르면 거짓입니다.',
  },
  vwap_reverted: {
    label: 'VWAP 복귀',
    meaning: '가격이 평균가 근처(이탈 z의 절댓값 0.2 이하)로 돌아왔는지 — 되돌림을 노린 보유를 닫는 신호입니다.',
  },
  eod: { label: '장 마감 시각', meaning: '15:15 이후인지 — 그날 안에 보유를 닫기 위한 시각 조건입니다.' },
  rsi_oversold: {
    label: 'RSI 과매도',
    meaning: 'RSI(14)가 30 이하인지 — 단기 과매도 구간입니다. 지표가 아직 충분히 쌓이지 않았으면 거짓입니다.',
  },
  wr_oversold: {
    label: '윌리엄스 %R 과매도',
    meaning:
      '윌리엄스 %R(14)이 −80 이하인지 — 최근 범위의 바닥 쪽이라는 뜻입니다. 지표가 아직 충분히 쌓이지 않았으면 거짓입니다.',
  },
  rsi_recovered: {
    label: 'RSI 회복',
    meaning:
      'RSI(14)가 50 이상으로 돌아왔는지 — 과매도 해소로 보는 청산 조건입니다. 지표가 아직 충분히 쌓이지 않았으면 거짓입니다.',
  },

  // --- config bindings (the operator-set numbers a rule compares against) ----
  'config.z_entry_max_x1000': {
    label: '진입 z 상한',
    meaning: '진입을 허용하는 평균가 이탈의 한계입니다. 이탈 z가 이 값 이하로 벌어져야 매수 진입 조건이 섭니다.',
  },
  'config.z_entry_min_x1000': {
    label: '진입 z 하한',
    meaning: '매도(SHORT) 진입을 허용하는 평균가 이탈의 한계입니다. 이탈 z가 이 값 이상이어야 조건이 섭니다.',
  },
  'config.m2_probe_entry_enabled': {
    label: '프로브 진입 스위치',
    meaning: '운영자가 켜 둔 주문 경로 점검용 스위치입니다. 전략 신호가 아니라 시험 주문을 내기 위한 값입니다.',
  },

  // --- rule ids --------------------------------------------------------------
  'R0-DEFAULT-NO-ACTION': {
    label: '해당 규칙 없음',
    meaning: '어떤 규칙도 발화하지 않아 보유를 그대로 둔 봉입니다.',
  },
  'R1-ENTRY-LONG': {
    label: '매수 진입',
    meaning: '진입 시간대·변동성·추가 하락 멈춤·반전이 모두 서고 평균가 이탈이 진입 기준까지 벌어졌을 때 매수를 제안합니다.',
  },
  'R1-ENTRY-SHORT': {
    label: '매도 진입',
    meaning: '같은 조건을 반대 방향으로 본 것으로, 평균가 위쪽으로 벌어졌을 때 매도를 제안합니다.',
  },
  'R1-ENTRY-LONG-RSI-WR': {
    label: 'RSI·%R 매수 진입',
    meaning: '진입 시간대에 RSI(14)와 윌리엄스 %R(14)이 함께 과매도일 때 매수를 제안합니다.',
  },
  'R2-EXIT-VWAP-REVERTED': {
    label: 'VWAP 복귀 청산',
    meaning: '가격이 평균가로 돌아와 되돌림 가설이 실현됐으므로 보유를 닫습니다.',
  },
  'R2-EXIT-RSI-RECOVERED': {
    label: 'RSI 회복 청산',
    meaning: 'RSI(14)가 중앙선으로 돌아와 과매도가 해소됐으므로 보유를 닫습니다.',
  },
  'R3-EXIT-EOD': { label: '장 마감 청산', meaning: '그날의 마감 시각이 되어 보유를 닫습니다.' },
  'R4-M2-PROBE-ENTRY-LONG': {
    label: '시험 진입(프로브)',
    meaning: '전략 신호가 아닙니다. 승인·예약·검증·모의 전송·결과 확정까지 주문 경로가 끝까지 도는지 확인하려고 내는 시험 주문입니다.',
  },

  // --- decision kinds ---------------------------------------------------------
  ACTION: { label: '진입 제안', meaning: '새 포지션을 여는 쪽으로 판단한 봉입니다.' },
  FLAT: { label: '청산 제안', meaning: '보유를 닫는 쪽으로 판단한 봉입니다.' },
  NO_ACTION: { label: '신호 없음', meaning: '어떤 규칙도 서지 않아 아무 것도 하지 않은 봉입니다.' },

  // --- gates: halt reasons and the stage they fired at -------------------------
  STAGE_DENIED: {
    label: '단계에서 거절',
    meaning: '판단은 섰지만 커널의 한 단계가 명시적으로 거절해 주문이 나가지 않았습니다.',
  },
  STAGE_UNKNOWN: {
    label: '단계 결과 모름',
    meaning: '판단은 섰지만 커널의 한 단계가 결과를 알려 주지 않았습니다. 모르는 것은 허가로 치지 않으므로 주문은 나가지 않습니다.',
  },
  INDEPENDENT_APPROVAL: {
    label: '독립 승인',
    meaning: '제안된 주문을 따로 승인하는 단계입니다. 승인 결과가 없으면 막습니다.',
  },
  VENUE_ADMISSIBILITY_DECISION: {
    label: '거래소 수용 판정',
    meaning:
      '거래소 규칙상 그 시각에 그 주문을 낼 수 있는지 TOS 가 스스로 보는 단계입니다. 거래소에 물어본 결과가 아니라 TOS 의 판정입니다.',
  },
  AGGREGATE_RISK_DECISION: {
    label: '총 위험 한도 판정',
    meaning:
      '진행 중인 주문과 이미 보유한 수량까지 합쳐 한도를 넘지 않는지 보는 단계입니다.',
  },
  CANDIDATE_COMMAND_CONSTRUCTION: {
    label: '주문서 작성',
    meaning:
      '수량·가격을 넣어 실제 주문서를 만드는 단계입니다. 수량을 정하지 못하는 사유가 스무 가지쯤 되며, 닫을 보유가 없는 경우는 그중 하나입니다.',
  },
  TIME_NOT_ADMITTED: {
    label: '시간 미인정',
    meaning: '그 봉의 시각을 커널이 인정하지 않아 아예 평가하지 않았습니다. 조건이 거짓이었던 것과는 다릅니다.',
  },
  DECISION_WITHHELD: { label: '판단 보류', meaning: '그 봉에서는 판단 자체를 하지 않았습니다.' },
  NO_ACTION_OUTCOME: {
    label: '신호 없음 결과',
    meaning: '막힌 것이 아니라 낼 주문이 없었다는 기록입니다. 게이트가 아닙니다.',
  },

  // --- evidence outcome types ---------------------------------------------------
  Proposal: { label: '주문 제안 생성', meaning: '규칙이 서서 주문 제안이 만들어진 봉입니다.' },
  NoActionOutcome: { label: '주문 없음', meaning: '낼 주문이 없다는 결과가 기록된 봉입니다.' },

  // --- bar flags ------------------------------------------------------------------
  V: { label: '엔진 값 ≠ 기록 값', meaning: '엔진이 실제로 본 값과 생산자가 남긴 기록이 달랐던 봉입니다.' },
  D: { label: '결정 ≠ 엔진 결과', meaning: '기록된 결정이 엔진이 낸 결과와 달랐던 봉입니다.' },
  W: { label: '보류', meaning: '평가하지 않은 봉이라 조건의 참·거짓을 말할 수 없습니다.' },
  U: { label: '기록으로 대체', meaning: '엔진 값을 얻지 못해 생산자 기록으로 대신 본 봉이며, 통계의 분모에서 빠집니다.' },

  // --- the shapes this page distinguishes ------------------------------------------
  paper_cell: {
    label: 'paper 셀',
    meaning:
      'TOS 커널이 상주해 도는 모의 운영 셀입니다. 아래 tenant 세션과는 별개의 기록이라, 이 값이 신선하다고 해서 tenant 가 정상이라는 뜻은 아닙니다.',
  },
  decision_only: {
    label: '판단 전용',
    meaning: '주문을 내지 않고 판단만 기록하는 tenant 입니다. 체결도 손익도 없습니다.',
  },
  mock_account: {
    label: '모의 계좌',
    meaning: 'KIS 모의투자 계좌입니다. 실제 자금이 오가지 않습니다.',
  },
  counted_bars: {
    label: '판단한 봉',
    meaning: '엔진이 실제로 값을 보고 규칙을 따져 본 봉의 수입니다. 보류된 봉과 기록으로 대체한 봉은 빠집니다.',
  },

  // --- money: what each figure is, and is not ---------------------------------------
  realized_pnl: {
    label: '실현 손익',
    meaning:
      '그날 실제로 사고팔아 닫힌 수량의 손익입니다. FIFO 로 짝지어 계산하며 수수료·세금·슬리피지는 빼지 않았습니다. 아직 들고 있는 수량의 평가 손익은 들어 있지 않습니다.',
  },
  hypothetical_pnl: {
    label: '가상 손익(체결 가정)',
    meaning:
      '실제 손익이 아닙니다. 주문을 내지 않는 tenant 의 판단만 모아, 그대로 체결됐다면 얼마였을지를 계산한 값입니다. 실현 손익과 더하지 않습니다.',
  },
  fill_assumption: {
    label: '체결 가정',
    meaning:
      '가상 손익이 서 있는 가정들입니다 — 판단 봉의 종가에 반드시 체결되고, 수수료와 슬리피지가 없으며, 한 번에 한 계약만 들고 있다고 봅니다. 셋 다 숫자를 좋은 쪽으로 밀어 줍니다.',
  },
  round_trip: {
    label: '왕복',
    meaning:
      '사서 다시 판 한 쌍입니다. FIFO 로 닫힌 lot 조각마다 세므로, 매수 둘을 한 번에 턴 매도는 왕복 2 입니다.',
  },
  unresolved_order: {
    label: '미해결 주문',
    meaning:
      '손익 집계에 넣지 못한 주문 시도입니다. 브로커가 받지 않았거나(비체결 종료), 결과를 끝내 확인하지 못했습니다(미해결). 체결이 아니므로 손익에 들어가지 않습니다.',
  },
  MDD: {
    label: 'MDD',
    meaning: '최대 낙폭입니다. 비용 후 일별 손익을 누적했을 때, 이전 고점에서 가장 깊게 낮아진 금액을 말합니다.',
  },
  worst_day: {
    label: '최악 일손익',
    meaning: '위험 통계의 대상 날 중 비용 후 손익이 가장 나빴던 하루의 금액입니다.',
  },
  max_loss_streak: {
    label: '최장 연속 손실',
    meaning: '비용 후 손익이 손실인 날이 가장 길게 이어진 날 수입니다.',
  },
  days_counted: {
    label: '대상 일수',
    // The exporter counts every rendered day of that generation, countable or
    // not (`day_report.py::_generation_risk`), and `risk_stats.drawdown_stats`
    // returns all three figures as null when one day's PnL is missing.
    // «계산에 포함한 날» read as «이 수만큼 쌓인 통계» beside empty statistics.
    meaning:
      '구간 안 날짜 수입니다. 셀 수 없는 날도 들어 있고, 그런 날이 하나라도 있으면 MDD·최악 일손익·최장 연속 손실 세 통계가 모두 비어 나옵니다.',
  },
  // Two shapes under one count (`perf._resolved_as_never_sent`): a send the
  // broker has no record of, and a reservation discarded before any send. The
  // label was «미전송», which denies the send the first shape actually made and
  // contradicted the CLI journal's word for the same number.
  never_sent: {
    label: '브로커 미접수',
    meaning:
      '브로커가 그 주문을 받은 기록이 없는 건입니다. 전송은 나갔는데 브로커에 그 주문이 없는 경우와 전송 자체가 없었던 경우를 함께 세며, 둘 다 미체결 전송과는 따로 셉니다.',
  },
  broker_flat_release: {
    label: '잔고 평탄으로 예약 해제',
    meaning:
      '브로커 잔고가 TOS 의 체결 없이 비어 있는 것을 두 번 확인하고 예약 한도를 되돌린 건입니다. 체결로 증명된 해제가 아니라 모의 계좌 초기화·운영자 수동 청산 같은 비거래 변화로 보고 푼 것이며, 원장에는 체결로 증명된 해제와 같은 원인이 적히므로 이 건수로만 구분됩니다.',
  },
  broker_flat_release_refused: {
    label: '잔고 평탄 해제를 원장이 거부',
    meaning:
      '같은 판단으로 해제를 시도했는데 원장이 그 전이를 받지 않아, 그 거래일의 마지막 시도가 거부로 끝난 건입니다. 증거는 원장에 쓰기 전에 적히므로 시도 기록만으로는 풀린 것과 구별되지 않아 따로 셉니다. 그 뒤 예약이 어떻게 됐는지는 이 집계가 말하지 않습니다 — 원장을 읽지 않으므로 체결 증명으로 풀렸을 수도 있습니다. 그런 날은 깨끗한 날로 세지 않습니다.',
  },

  // --- 계좌 위험 (설계 docs/plans/2026-12-05-tos-account-risk-design.md §4) ---------
  //
  // The four STATES are not here: the panel prints them through
  // `accountRiskStateLabel`, already in the operator's words. What is here is
  // what the document puts on screen RAW — the basis names and the five limit
  // codes, each of which denies new entry and therefore has to say what it
  // means and what it does NOT mean (nothing here forces a sale).
  //
  // The ~25 incompleteness codes are deliberately absent. Each one arrives with
  // the host's own `detail` sentence beside it (which leaf, which trading date,
  // which exception), and a second explanation written here would drift from the
  // measurement that produced it. `glossaryLabel` falls back to the raw code.
  account_risk: {
    label: '계좌 위험',
    meaning:
      '계좌 하나의 한도 판정입니다. 그 계좌로 주문하는 tenant 전부의 손익과 보유를 합쳐 일 손실·낙폭·연속 손실·보유 기한을 봅니다. 1단계는 화면에만 보이고 세션에는 적용되지 않으며, 어느 상태에서도 청산을 막지 않습니다.',
  },
  REALIZED: {
    label: '실현 기준 계좌',
    meaning: '브로커 체결로 실현된 손익으로 한도를 재는 계좌입니다.',
  },
  HYPOTHETICAL: {
    label: '가상 기준 계좌',
    meaning:
      '주문이 나가지 않는 tenant 의 「그대로 체결됐다면」 손익으로 한도를 재는 계좌입니다. 실현 손익과 더하지 않고, 물어볼 브로커 잔고가 없어 원장 밖 청산 기록도 대조 없이 받습니다.',
  },
  DAILY_LOSS_LIMIT_REACHED: {
    label: '일 손실 한도 도달',
    meaning:
      '그날 닫힌 봉마다 센 손실(그날 실현 + 평가 변동)의 최대값이 한도에 닿았습니다. 장중에 회복돼도 그날은 풀리지 않고, 다음 거래일에 0 에서 다시 셉니다.',
  },
  MAX_DRAWDOWN_LIMIT_REACHED: {
    label: '최대 낙폭 한도 도달',
    meaning:
      '시작일(또는 마지막 해제) 뒤 고점에서의 낙폭 최대값이 한도에 닿았습니다. 코드가 스스로 푸는 길은 없습니다 — 운영자의 MDD 해제 기록이 있을 때만 풀립니다.',
  },
  CONSECUTIVE_LOSS_LIMIT_REACHED: {
    label: '연속 손실 한도 도달',
    meaning:
      '연이어 닫힌 손실 거래의 수가 한도에 닿았습니다. 같은 봉에서 닫힌 거래의 순서를 모를 때는 닿을 수 있는 가장 큰 수로 봅니다. 그날은 뒤에 이익 거래가 닫혀도 풀리지 않습니다.',
  },
  HOLDING_LIMIT_EXCEEDED: {
    label: '보유 기한 초과',
    meaning:
      '미결 lot 의 보유 거래일(진입일을 1 로 셉니다)이 한도를 넘었습니다. 계좌 차원에서 강제로 팔지는 않습니다 — tenant 가 선언한 청산 규칙과 운영자가 닫습니다.',
  },
  LIQUIDATION_DEADLINE_EXCEEDED: {
    label: '청산 마감 초과',
    meaning:
      '매일 마감까지 평탄해야 하는 계좌에 포지션이 남아 있습니다. tenant 의 청산이 먼저 도는 시각이므로, 여기 걸리는 것은 그 청산이 실패했거나 전 거래일 진입 lot 이 남았다는 뜻입니다.',
  },

  partial_fill: {
    label: '부분 체결',
    meaning: '주문 수량의 일부만 체결된 상태로, 전량 체결과 미체결 중 어느 한쪽으로 합치지 않습니다.',
  },
  same_side_retries: {
    label: '같은 방향 재시도(추정)',
    meaning: '같은 방향의 뒤따른 주문을 재시도로 추정해 센 건수입니다. 확정된 재시도 관계가 아니라 추정치입니다.',
  },
  stop_execution: {
    label: '손절 집행',
    meaning: '손절 규칙의 발화부터 전송과 체결 관측까지 증거가 무엇을 확인했는지 보여 주는 판정입니다.',
  },
  price_difference: {
    label: '가격 차이',
    meaning: '결정가에서 전송가로, 전송가에서 체결가로 바뀐 가격 차이입니다. 불리한 쪽이 양수입니다.',
  },
  lower_bound: {
    label: '하한',
    meaning: '기록으로 확실히 말할 수 있는 최소값입니다. 실제 최대 대기 시간은 이 값보다 길 수 있습니다.',
  },
  // The kernel's own codes for «증명을 받지 못했다», which the risk-stage proof
  // block and the after-cost exclusions print raw.
  PROOF_UNAVAILABLE: {
    label: '보유 증명을 받지 못함',
    meaning:
      '그 봉의 위험 판정이 브로커 보유 증명을 받지 못했습니다. 증명이 없으면 청산 수량을 그 위에 세울 수 없어 그 단계에서 멎습니다.',
  },
  ENTRY_BOUND_UNPROVEN: {
    label: '진입 기록으로 남은 수량을 증명하지 못함',
    meaning:
      '남아 있는 진입 기록만으로는 지금 들고 있는 수량을 증명할 수 없었습니다. 청산 수량의 상한을 정하지 못하므로 판정이 멎습니다.',
  },
  SLIPPAGE_UNSET: {
    label: '슬리피지 미설정',
    meaning:
      '설정에 슬리피지가 없어 비용 후 손익에서 빼지 못했습니다. 그 수는 수수료(·세금)만 뺀 값입니다.',
  },
  EXECUTION: {
    label: '체결가 기준',
    meaning: '브로커가 찍은 평균 체결가로 계산한 손익입니다.',
  },
  ORDER_PRICE: {
    label: '지정가 기준',
    meaning:
      '체결가를 얻지 못해 보낸 주문의 지정가로 계산한 손익입니다. 실제 체결가와 다를 수 있습니다.',
  },
  MIXED: {
    label: '기준 섞임',
    meaning: '한쪽 다리는 체결가, 다른 쪽은 지정가로 계산된 손익입니다.',
  },
  UNRESOLVED: {
    label: '미해결',
    meaning: '주문을 보낸 뒤 결과를 끝내 확인하지 못했습니다. 체결로도 비체결로도 세지 않습니다.',
  },
  NO_FILL: {
    label: '비체결 종료',
    meaning: '브로커가 받지 않아 체결 없이 끝난 주문입니다.',
  },

  // --- the hypothetical total's assumptions, as the document names them --------------
  FILL_AT_DECISION_BAR_CLOSE: {
    label: '판단 봉 종가 체결',
    meaning: '판단이 선 그 1분봉의 종가에 들어가고 나왔다고 봅니다.',
  },
  FILL_ALWAYS_ASSUMED: {
    label: '체결 보장 가정',
    meaning: '주문이 언제나 체결됐다고 봅니다. 호가가 비어 못 샀을 경우를 세지 않습니다.',
  },
  NO_FEES: { label: '수수료 없음', meaning: '수수료와 세금을 빼지 않았습니다.' },
  NO_SLIPPAGE: {
    label: '슬리피지 없음',
    meaning: '주문이 원하는 가격 그대로 체결됐다고 봅니다.',
  },
  ONE_CONTRACT: { label: '1계약', meaning: '언제나 한 계약만 거래했다고 봅니다.' },
  ONE_POSITION_AT_A_TIME: {
    label: '동시 보유 1건',
    meaning: '이미 들고 있는 동안의 새 진입 판단은 세지 않습니다.',
  },

  // --- why a decision bar is outside the hypothetical total -------------------------
  NOT_ENGINE_COUNTED: {
    label: '엔진 판단이 아님',
    meaning:
      '엔진이 실제로 판단한 봉이 아니라 점검이 되짚어 본 봉입니다. 전략의 성과로 치면 하지 않은 일을 센 것이 됩니다.',
  },
  ENGINE_DISAGREES: {
    label: '엔진과 불일치',
    meaning: '기록된 결정이 엔진이 낸 결과와 달랐던 봉이라 합계에서 뺐습니다.',
  },
  PROBE_ENTRY: {
    label: '시험 진입',
    meaning: '주문 경로 점검용 진입이라 전략의 성과로 세지 않습니다.',
  },

  open_position: {
    label: '보유 중 · 평가',
    meaning:
      '아직 닫히지 않은 가상 포지션을 마지막 봉 종가로 평가한 값입니다. 확정된 손익이 아니고, 왕복·승·합계에 들어가지 않습니다. 세션이 끝나면 실제 청산 판단으로 다시 계산됩니다.',
  },
  OPEN_MARKED_TO_LAST_BAR: {
    label: '마지막 봉 기준 평가',
    meaning: '그 세션에서 가격이 있는 마지막 봉의 종가에 맞춰 평가했다는 뜻입니다.',
  },

  // --- the status board's vocabulary ------------------------------------------------
  clean_streak: {
    label: '깨끗한 날 누적',
    meaning:
      '막힘 없이 끝난 거래일이 연달아 몇 날인지입니다. paper 승격 기준(목표 일수)까지 세며, 하루라도 막히면 처음부터 다시 셉니다.',
  },
  level_blocked: {
    label: '막힘',
    meaning: '그 세션이 멈췄거나 더 진행할 수 없는 상태입니다. 먼저 볼 줄입니다.',
  },
  level_check: {
    label: '확인',
    meaning: '돌긴 했지만 사람이 한 번 봐야 하는 일이 있었다는 뜻입니다. 멈춘 것은 아닙니다.',
  },
  resident_paper: {
    label: '상주 paper',
    meaning:
      '장중 내내 떠 있는 모의 운영 셀입니다. 런타임과 드라이버 두 프로세스가 살아 있어야 「상주 중」이며, 지난 날짜의 상태판은 이를 확인하지 않습니다.',
  },
  field_definition: {
    label: '필드 정의',
    meaning:
      '그 값을 무엇으로 계산하는지를 tenant 의 필드 카탈로그(fields.yaml)에서 그대로 가져온 것입니다. 연산 이름과 입력, 설정값 순서로 적혀 있습니다.',
  },

  // --- status-board issue codes -----------------------------------------------------
  //
  // Each sentence says what the BOARD says, and no more. Where the board
  // states a consequence (`tools/tos_cp3/status_board.py`) it is repeated;
  // where it does not, the sentence stops at what is known rather than
  // inventing an effect the operator would act on.
  MARKETFEED_PASS_OVERRUN: {
    label: '시세 처리 지연',
    meaning:
      '시세 처리 한 번이 정해진 창보다 오래 걸렸습니다. 상태판이 남기는 진단 기록이고, 런타임은 이 행으로 아무 것도 결정하지 않습니다. 행이 많거나 초과 폭이 크면 들여다봅니다.',
  },
  APPROVAL_STANDING_NOT_COVERED: {
    label: '상시 승인 미적용',
    meaning:
      '상시 세션 승인이 그 제안을 덮지 못해 승인 없이 끝났습니다. 왜 덮지 못했는지는 괄호 안의 사유가 말합니다.',
  },
  APPROVAL_STANDING_REFUSED: {
    label: '상시 승인 거절',
    meaning: '상시 세션 승인이 그 제안을 명시적으로 거절했습니다. 사유는 괄호 안에 있습니다.',
  },
  'release.yaml::expected_code_digest': {
    label: '코드 대조 생략',
    meaning:
      '렌더된 트리의 release.yaml 에 expected_code_digest 가 없어, 지금 도는 코드가 그 트리에 고정된 코드와 같은지 대조하지 못했습니다. 코드가 달랐다는 뜻은 아니고, 그 확인을 하지 못했다는 뜻입니다.',
  },

  // --- standing-approval reasons ----------------------------------------------------
  //
  // From the kernel that writes them
  // (`tos/runtime/src/tos_runtime/authority/standing.py`). Only the first is
  // routine; the rest mean the approval did not apply, which is not normal and
  // must not be worded as if it were.
  open_over_outstanding_reservation: {
    label: '보유 중 신규 진입',
    meaning:
      '이미 보유(또는 예약)가 있는데 신규 진입 제안이 와서 상시 승인이 적용되지 않았습니다. 어차피 뒤 단계가 거절할 제안이라 승인 횟수를 쓰지 않은 것으로, 정상 동작입니다.',
  },
  uses_exhausted: {
    label: '승인 횟수 소진',
    meaning:
      '그 동작에 허용된 상시 승인 횟수를 모두 썼습니다. 남은 제안은 승인 없이 끝나므로 주문이 더 나가지 않습니다.',
  },
  code_digest_mismatch: {
    label: '코드 digest 불일치',
    meaning:
      '지금 도는 코드의 digest 가 상시 승인이 묶인 digest 와 다릅니다. 승인이 적용되지 않으므로 주문이 나가지 않습니다 — 봐야 하는 상태입니다.',
  },
  trading_date_mismatch: {
    label: '거래일 불일치',
    meaning:
      '상시 승인의 거래일이 지금 거래일과 다릅니다. 승인이 적용되지 않으므로 주문이 나가지 않습니다 — 봐야 하는 상태입니다.',
  },
  trading_date_mismatch_or_session_closed: {
    label: '거래일 불일치 · 세션 닫힘',
    meaning:
      '상시 승인의 거래일이 지금과 다르거나 세션이 닫혔습니다. 승인이 적용되지 않으므로 주문이 나가지 않습니다 — 봐야 하는 상태입니다.',
  },

  // --- position absence reasons (the kernel's PositionContextReason) -------------
  //
  // Why one bar carries no position value. `PRESENT` is the enum's own success
  // marker and never an absence reason — it is listed so the whole enum
  // resolves through one map.

  PRESENT: {
    label: '포지션 값 있음',
    meaning: '그 봉의 포지션 값이 정상적으로 실렸다는 표식입니다. «읽지 못함»의 사유로 오면 안 되는 코드입니다.',
  },
  PRICE_FIELD_UNUSABLE: {
    label: '가격 필드 사용 불가',
    meaning: '그 봉의 가격 필드를 쓸 수 없어 평가 손익을 계산하지 못했습니다.',
  },
  STORE_READ_FAILED: {
    label: '기록 저장소 읽기 실패',
    meaning: '포지션 기록이 있는 저장소를 읽지 못했습니다.',
  },
  QUANTITY_UNSETTLED: {
    label: '수량 미확정',
    meaning:
      '결과가 확정되지 않은 주문이 있어 보유 수량을 확정하지 못했습니다. 확정 전까지 포지션 값은 비워 둡니다.',
  },
  BOUND_REFUSED: {
    label: '진입 봉인 거절',
    meaning:
      '남은 보유를 뒷받침하는 진입 봉인을 읽지 못해 포지션을 확정하지 못했습니다. 상세 사유는 기록의 bound_refusal 에 있습니다.',
  },
  HELD_QUANTITY_UNUSABLE: {
    label: '보유 수량 사용 불가',
    meaning: '기록된 보유 수량이 양의 정수가 아니라 쓸 수 없습니다.',
  },
  READINGS_DISAGREE: {
    label: '기록끼리 불일치',
    meaning:
      '보유를 나타내는 두 기록(체결 net 과 잔여 수량)이 서로 어긋납니다. 어느 쪽이 맞는지 알 수 없어 값을 비워 둡니다.',
  },
  SIDE_DISAGREES_WITH_SEAL: {
    label: '방향 불일치',
    meaning: '기록된 보유 방향이 진입 봉인이 정한 방향과 다릅니다.',
  },
  ENTRY_SEAL_NOT_SOLE: {
    label: '진입 봉인 미확정',
    meaning: '그 진입 시도의 봉인 기록이 하나로 확정되지 않았습니다(없거나 여럿).',
  },
  ENTRY_PRICE_UNUSABLE: {
    label: '진입가 사용 불가',
    meaning: '진입가를 읽을 수 없어 평가 손익을 계산하지 못했습니다.',
  },
  ENTRY_EVENT_MISSING: {
    label: '진입 사건 없음',
    meaning: '진입 결정 봉의 사건 기록이 없어 보유 시작 시각을 알 수 없습니다.',
  },
  PROJECTION_REFUSED: {
    label: '포지션 투영 거절',
    meaning: '이 봉의 포지션 투영이 입력값 검사에서 거절됐습니다.',
  },

  // --- bases ------------------------------------------------------------------------
  TOS_LEDGER_FIFO_OPEN_LOTS: {
    label: 'TOS 기준 보유',
    meaning: '브로커 잔고 조회가 아니라 TOS 자신의 증거에서 아직 닫히지 않은 수량입니다.',
  },
  ORDER_BAR: {
    label: '주문 봉 시각',
    meaning: '브로커가 체결한 시각이 아니라 그 주문을 낸 결정 봉의 시각입니다.',
  },
  ORDER: {
    label: '주문가 기준',
    meaning: '진입가로, 실제 체결가가 아니라 주문을 낼 때의 지정가를 썼다는 뜻입니다. 실제 체결가와 다를 수 있습니다.',
  },
};

/**
 * A published field's name without its scale suffix.
 *
 * The tenant's `publish:` block renames a field with the factor it multiplied
 * by (`close` → `close_x100`, `z` → `z_x1000`), so the glossary is keyed on the
 * bare name and every scaled alias of it resolves to the same entry.
 */
export function glossaryKey(name: string): string {
  return name.replace(/_x\d+$/, '');
}

/** The term for a raw document string, or null when this page has never seen it. */
export function glossaryTerm(name: string | null | undefined): GlossaryTerm | null {
  if (!name) return null;
  return GLOSSARY[name] ?? GLOSSARY[glossaryKey(name)] ?? null;
}

/** The plain-Korean name, falling back to the raw string rather than hiding it. */
export function glossaryLabel(name: string | null | undefined): string {
  if (!name) return '알 수 없음';
  return glossaryTerm(name)?.label ?? name;
}

/** What the operator should do about one board issue. */
export type IssueAction = '조치 불필요' | '반복되면 확인' | '확인 필요';

export interface IssueExplanation {
  /** The key this reading is filed under — a board code, or a prose marker. */
  code: string;
  /** What happened, in one plain-Korean sentence. */
  sentence: string;
  action: IssueAction;
}

/** The board's own sentences start with the code they report. */
const ISSUE_CODE = /^([A-Z][A-Z0-9_]{3,})\b/;

/** The one prose issue this page recognises without a code in front of it. */
const RELEASE_DIGEST_MARKER = 'expected_code_digest';
const RELEASE_DIGEST_KEY = 'release.yaml::expected_code_digest';

/**
 * The parenthesised reason list of a standing-approval row.
 *
 * The board writes `(name n · name n · …)` — `status_board.py::_fmt_counts`
 * joins `f"{k} {v}"` with ` · ` over a dict the caller already sorted
 * ALPHABETICALLY. So the first reason is not the worst one: a row reading
 * `(open_over_outstanding_reservation 1 · uses_exhausted:OPEN-LONG 1)` is
 * routine in its first pair and a stop in its second, and reading only the
 * first would caption it «정상 동작 · 조치 불필요» while approvals are
 * exhausted.
 */
const ISSUE_PARENS = /\(([^)]*)\)/;

/** One `name n` pair; the name may carry `:` and `-` (`uses_exhausted:OPEN-LONG`). */
const REASON_PAIR = /^(\S+)\s+\d+$/;

/** Only these codes carry a reason list — other codes parenthesise other things. */
const REASON_BEARING_CODES = new Set([
  'APPROVAL_STANDING_NOT_COVERED',
  'APPROVAL_STANDING_REFUSED',
]);

/** The one reason that is expected on an ordinary day. */
const ROUTINE_REASON = 'open_over_outstanding_reservation';

/**
 * Every reason named in a standing-approval row, or null when the text does
 * not parse as a reason list.
 *
 * Null is NOT an empty list: a shape this cannot read must not be reported as
 * «no reason to worry». The caller turns it into «확인 필요».
 */
export function issueReasons(text: string | null | undefined): string[] | null {
  const inner = text == null ? null : ISSUE_PARENS.exec(text)?.[1];
  if (inner == null) return null;
  const parts = inner
    .split('·')
    .map((part) => part.trim())
    .filter(Boolean);
  if (parts.length === 0) return null;
  const names: string[] = [];
  for (const part of parts) {
    const name = REASON_PAIR.exec(part)?.[1];
    if (!name) return null;
    names.push(name);
  }
  return names;
}

const ISSUE_ACTIONS: Record<string, IssueAction> = {
  MARKETFEED_PASS_OVERRUN: '반복되면 확인',
  APPROVAL_STANDING_NOT_COVERED: '확인 필요',
  APPROVAL_STANDING_REFUSED: '확인 필요',
  [RELEASE_DIGEST_KEY]: '확인 필요',
};

/**
 * One board issue in plain Korean, or null when this page has never seen it.
 *
 * The board's rows are written for the CLI — `MARKETFEED_PASS_OVERRUN 4행 —
 * 최악 pass 7983ms > 창 500ms (…)` — and an operator cannot tell from that
 * whether anything needs doing. This turns the ones we know into a sentence
 * and an action, and returns null for the rest so the caller shows the
 * original rather than a guess.
 *
 * A standing-approval row is read one level deeper: `NOT_COVERED` with
 * `open_over_outstanding_reservation` is routine, and the same code with
 * `code_digest_mismatch` is not. Wording both the same way would teach the
 * operator to ignore the one that matters.
 */
export function issueExplanation(
  text: string | null | undefined,
): IssueExplanation | null {
  if (!text) return null;
  if (text.includes(RELEASE_DIGEST_MARKER)) {
    const term = GLOSSARY[RELEASE_DIGEST_KEY];
    return { code: RELEASE_DIGEST_KEY, sentence: term.meaning, action: ISSUE_ACTIONS[RELEASE_DIGEST_KEY] };
  }
  const code = ISSUE_CODE.exec(text)?.[1];
  if (!code) return null;
  const term = GLOSSARY[code];
  if (!term) return null;
  if (!REASON_BEARING_CODES.has(code)) {
    return { code, sentence: term.meaning, action: ISSUE_ACTIONS[code] ?? '확인 필요' };
  }
  const reasons = issueReasons(text);
  // Unparseable parentheses: say the code's own sentence and ask for a look.
  // «조치 불필요» is a claim about reasons we could not read.
  if (reasons == null) {
    return { code, sentence: term.meaning, action: '확인 필요' };
  }
  const notRoutine = reasons.filter((reason) => reasonBase(reason) !== ROUTINE_REASON);
  if (notRoutine.length === 0) {
    return {
      code,
      sentence: glossaryTerm(ROUTINE_REASON)?.meaning ?? term.meaning,
      action: '조치 불필요',
    };
  }
  // At least one reason is a real stop: name THOSE, and never the routine one,
  // which is what made the row look harmless.
  const sentences = notRoutine.map((reason) => {
    const base = reasonBase(reason);
    const known = glossaryTerm(base);
    return known ? `${known.label} — ${known.meaning}` : `${reason} — 이 페이지가 모르는 사유입니다.`;
  });
  return { code, sentence: sentences.join(' '), action: '확인 필요' };
}

/** `uses_exhausted:OPEN-LONG-BUY` → `uses_exhausted`; the action is not the reason. */
export function reasonBase(reason: string): string {
  return reason.split(':')[0];
}

/**
 * Why a bar carries no position value, in one plain sentence.
 *
 * The code itself when this page has never seen it — a reason the kernel adds
 * one day must show up verbatim, not disappear behind «알 수 없음».
 */
export function positionAbsentSentence(reason: string | null | undefined): string {
  if (!reason) return '사유가 기록되지 않았습니다';
  return glossaryTerm(reason)?.meaning ?? reason;
}

/** The suffix the kernel appends to an approval halt: `· standing: <reason>`. */
const STANDING_SUFFIX = /·\s*standing:\s*([a-z][a-z0-9_]*)/;

export interface StandingReading {
  reason: string;
  sentence: string;
  /** True only for the one reason that is expected on an ordinary day. */
  routine: boolean;
}

/**
 * Why the standing approval did not cover a proposal, when the detail says.
 *
 * The kernel is adding a `· standing: <reason>` suffix to the halt detail; a
 * document written before that lands has no suffix and this returns null, so
 * the page keeps its existing wording rather than inventing a reason.
 *
 * `open_over_outstanding_reservation` is the routine one — the proposal would
 * have been denied downstream anyway, so no use was spent. Every other reason
 * means the approval did not apply at all, and must not be worded as normal.
 */
export function standingReason(detail: string | null | undefined): StandingReading | null {
  if (!detail) return null;
  const reason = STANDING_SUFFIX.exec(detail)?.[1];
  if (!reason) return null;
  const base = reasonBase(reason);
  const term = glossaryTerm(base);
  if (!term) return null;
  return { reason: base, sentence: term.meaning, routine: base === ROUTINE_REASON };
}

/**
 * A `REASON@STEP` pair as one plain phrase — the shape the summary's
 * `evidence_halts` keys use (`STAGE_DENIED@VENUE_ADMISSIBILITY_DECISION`).
 */
export function haltPairLabel(reason: string | null, step: string | null): string {
  const left = glossaryLabel(reason);
  if (!step) return left;
  return `${glossaryLabel(step)} — ${left}`;
}

/**
 * What a stop MEANT, in one Korean sentence, per `REASON@STEP` pair.
 *
 * The evidence writes its own English sentence into `halt_detail`, and the
 * page still shows it verbatim — it is the authoritative record and a
 * translation would be this bundle's claim about it, not the kernel's. But an
 * operator reading the day should not have to parse English first, so this
 * leads and the original follows as secondary text.
 *
 * Absent for a pair this page has not seen: the caller then shows the two
 * glossary meanings it already has, rather than a sentence nobody wrote.
 */
const HALT_EXPLANATIONS: Record<string, string> = {
  'STAGE_DENIED@VENUE_ADMISSIBILITY_DECISION':
    '거래소 규칙상 그 시각에 받을 수 없는 주문이라고 TOS 가 판정했습니다.',
  'STAGE_DENIED@AGGREGATE_RISK_DECISION':
    '총 위험 한도 판정에서 거절했습니다 — 진행 중이거나 이미 보유한 수량과 합치면 한도를 넘습니다.',
  'STAGE_UNKNOWN@INDEPENDENT_APPROVAL':
    '승인 단계가 결과를 돌려주지 않았습니다. 모르는 것은 허가로 치지 않으므로 주문은 나가지 않았습니다.',
  TIME_NOT_ADMITTED: '그 봉의 시각을 커널이 인정하지 않아 아예 평가하지 않았습니다.',
};

/** The one construction denial this page can name from the code alone. */
const ZERO_POSITION_MARKER = 'ZERO_POSITION';

const ZERO_POSITION_SENTENCE =
  '닫을 보유가 없어 주문서를 만들지 못했습니다. 보유를 모르는 채로 수량을 가정해 내보내지 않습니다.';

const CONSTRUCTION_SENTENCE = '수량·가격을 정하지 못해 주문서를 만들지 못했습니다.';

/**
 * What a stop MEANT, in one Korean sentence.
 *
 * The evidence writes its own English sentence into `halt_detail`, and the page
 * still shows it verbatim — it is the authoritative record, and a translation
 * would be this bundle's claim about it rather than the kernel's. This leads
 * only so that an operator does not have to parse English first.
 *
 * `CANDIDATE_COMMAND_CONSTRUCTION` takes `detail` and `decisionKind` because
 * the step denies for roughly two dozen distinct reasons (sizing, rounding,
 * price bands, …) and only one of them is «closing with no position». Naming
 * that one for all of them was wrong on most of an entry-heavy day, so the
 * close sentence is used only when the evidence says ZERO_POSITION or the
 * decision was a close; everything else gets the generic sentence and relies on
 * the verbatim detail beneath it to say which.
 *
 * Null for a pair this page has not seen: the caller then shows the two
 * glossary meanings it already has, rather than a sentence nobody wrote.
 */
export function haltExplanation(
  reason: string | null,
  step: string | null,
  detail?: string | null,
  decisionKind?: string | null,
): string | null {
  if (!reason) return null;
  // The approval stage knows WHY it did not cover the proposal once the
  // detail carries the reason, and the difference matters: one reason is an
  // ordinary day, the others are a stop. The generic «승인 결과가 없었다»
  // sentence words all of them alike.
  if (step === 'INDEPENDENT_APPROVAL') {
    const standing = standingReason(detail);
    if (standing) return standing.sentence;
  }
  if (step === 'CANDIDATE_COMMAND_CONSTRUCTION') {
    const closing = detail?.includes(ZERO_POSITION_MARKER) === true || decisionKind === 'FLAT';
    return closing ? ZERO_POSITION_SENTENCE : CONSTRUCTION_SENTENCE;
  }
  const pair = step ? `${reason}@${step}` : reason;
  return HALT_EXPLANATIONS[pair] ?? HALT_EXPLANATIONS[reason] ?? null;
}
