"""Machine-readable probe register — the single source for the runbook table."""

from __future__ import annotations

from dataclasses import dataclass, field

from tools.broker_probes.common import ENV_MOCK, ENV_REAL


@dataclass(frozen=True)
class ProbeSpec:
    """Everything the runbook table and the CLI need to know about one probe."""

    probe_id: str
    title: str
    source: str
    kind: str
    environment: str
    dimension: str
    bounds_keys: tuple[str, ...]
    instance_fields: tuple[str, ...]
    statistic: str
    risk: str
    duration: str
    emits_orders: bool = False
    requires_confirm: bool = False
    supported: bool = True
    skip_reason: str = ""
    prerequisites: tuple[str, ...] = field(default_factory=tuple)
    entrypoint: str = ""

    @property
    def command(self) -> str:
        flag = " --confirm" if self.requires_confirm else ""
        return f"python -m tools.broker_probes.run {self.probe_id}{flag}"


_S = ProbeSpec

PROBES: dict[str, ProbeSpec] = {
    "P-5": _S(
        probe_id="P-5",
        title="OPEN_ORDER_QUERY — accept→visible convergence latency",
        source="draft §5:229",
        kind="ORDER",
        environment=ENV_MOCK,
        dimension="OPEN_ORDER_QUERY",
        bounds_keys=("B_broker_query_consistency",),
        instance_fields=(
            "capabilities.open_order_query.eventual_consistency_bound_ms",
            "capabilities.open_order_query.status",
        ),
        statistic="hard maximum: ceil(max(t1-t0) x (1+margin)); N>=100 recommended",
        risk="HIGH",
        duration="~20 min at N=100",
        emits_orders=True,
        requires_confirm=True,
        prerequisites=(
            "모의투자 session open",
            "--asset futures (default): futures account — inquire-ccnl is "
            "futures-only; feeds B_broker_query_consistency",
            "--asset stock --symbol <6자리>: stock account, places a resting LIMIT "
            "BUY and polls inquire-daily-ccld (VTTC0081R) — the surface the CP-3 "
            "stock tenants read. Reported separately under "
            "measurements.stock_accept_to_visible_candidate; never written into the "
            "futures dimension of the capability profile",
            "--asset stock must NOT run while the stock tenant sessions are active "
            "on the same mock account, and --symbol must be one no running tenant "
            "trades: the probe's order rows reach the tenants' uncertain-send judge",
            "--asset stock --price-offset-pct must be at least "
            "config/broker_probes/p5_stock_visibility.yaml::"
            "resting_buy.min_price_offset_pct or the probe refuses before sending; "
            "a trial whose cancel is not confirmed stops the series, so a run may "
            "report fewer samples than --samples",
        ),
        entrypoint="tools.broker_probes.probes_order:probe_p5",
    ),
    "P-R5": _S(
        probe_id="P-R5",
        title="REFUSED — real-account accept→visible latency (permanently refused, never runs)",
        source=(
            "real-environment calibration of P-5 — wave-3b D-2 NOT-IN-SCOPE "
            "(a mock p50 of 2632.9ms against a 1.0s runtime fill-check timeout "
            "cannot be resolved without a real-environment measurement)"
        ),
        kind="ORDER",
        environment=ENV_REAL,
        dimension="OPEN_ORDER_QUERY",
        bounds_keys=("B_broker_query_consistency",),
        instance_fields=(
            "capabilities.open_order_query.eventual_consistency_bound_ms",
            "capabilities.open_order_query.status",
            "capabilities.open_order_query.pagination",
            "capabilities.rate_limits.hard_limits",
        ),
        statistic=(
            "hard maximum: ceil(max(t1-t0) x (1+margin)), measured exactly as "
            "mock P-5 so the two are comparable — but on a SMALL n by design, "
            "because every sample costs real exposure. The candidate is "
            "therefore a small-sample one and the Bounds-Approver judges "
            "adequacy. The submit-class pacing result is a BRACKET, never a "
            "point estimate, and says nothing about the cancel class. REAL_PROD "
            "values do not transfer to MOCK_VTS, nor MOCK_VTS values here."
        ),
        risk="HIGH",
        duration="n/a - never runs",
        emits_orders=False,
        requires_confirm=False,
        prerequisites=(
            "PERMANENTLY REFUSED (operator decision 2026-12-04; root CLAUDE.md "
            "non-negotiable rule: never fund the real futures account or emit "
            "real futures orders; the order code was retired the same day). It "
            "raises SafetyViolation before credentials, token or any HTTP, "
            "under every flag, config and environment.",
            "use mock P-5 and its mock-derived ceiling for order-latency and "
            "page-size bounds",
        ),
        entrypoint="tools.broker_probes.probes_real_order:probe_real_order",
    ),
    "P-SC": _S(
        probe_id="P-SC",
        title=(
            "주식 취소 행 모양 + 취소 후 늦은 체결 관측 (MOCK 주식 전용 · 실주문 0)"
        ),
        source=(
            "issue #948 순서 1 (주식 MOCK 취소 → non-execution 증명 → 해제) · "
            "차단 사유 = #939 Codex r2 HIGH 1 + 브로커 프로파일 "
            "capabilities.replace_semantics._kis.replace_probe_2026_07_31"
            ".orgn_odno_wire_form.reading 「확인하지 않았다 — 추정 금지」. "
            "소비자 2건: #948 순서 2·3, #980(진입 부분체결 뒤 취소된 잔량)"
        ),
        kind="ORDER",
        environment=ENV_MOCK,
        dimension="CANCELLATION",
        bounds_keys=("B_final_quantity_proof", "B_late_fill_observation"),
        instance_fields=(
            "capabilities.replace_semantics._kis.replace_probe_2026_07_31"
            ".orgn_odno_wire_form",
            "final_quantity_proof.late_event_window_ms",
        ),
        statistic=(
            "categorical per trial, no numeric bound. cancel_shape ∈ "
            "{ORIGINAL_ROW_FLAGGED, SEPARATE_ROW_WITH_ORGN_ODNO, BOTH, "
            "NEITHER_OBSERVED, UNDETERMINED} — the last two are distinct and the "
            "difference is the point: #948 must not be built on «we did not see "
            "it» read as «it does not happen». late_fill_after_cancel_ack is an "
            "OBSERVATION of one 60 s window, never a bound candidate: zero "
            "observed late fills is NOT 0 ms, it is 미확립 (VP-002:756, same rule "
            "P-FQP carries)"
        ),
        risk="HIGH",
        duration="~5 min (주문 2 + 취소 2 + 되팔기 ≤1 + GET 폴링 60 s×2, 2 s 페이싱)",
        emits_orders=True,
        requires_confirm=True,
        prerequisites=(
            "--asset stock --symbol 005930 — 선물 거부(취소 TR·조회면 모두 국내주식)",
            "모의투자 **주식** 자격증명. KIS_STOCK_MARKET 이 mock 이 아니거나 "
            "KIS_REAL_TRADING 이 참이면 첫 소켓 전에 거부 — paper 스택은 실제로 "
            "KIS_STOCK_MARKET=real 로 돌므로(memory stock-needs-real-kis-key) "
            "paper .env 를 소싱한 실수가 실주문 자격증명으로 이어진다",
            "계좌가 비어 있어야 한다 — 대상 종목 보유 0 + 미결 주문 0 을 GET 으로 "
            "**증명**해야 시작한다. 읽기가 답하지 못하면(페이지 캡·거부·스로틀) "
            "그것도 거부다",
            "거래일 09:00-15:20 KST (config/broker_probes/stock_cancel_probe.yaml "
            "session.window · 휴장일은 config/tos_runtime/paper/calendar.yaml). "
            "15:20 이후 종가 단일가 구간은 측정 대상이 아니다",
            "모든 한도(페이싱·주문 호출 예산·수량 상한·창·관측 길이)는 "
            "config/broker_probes/stock_cancel_probe.yaml 에서 오고 코드 기본값이 "
            "**없다** — 키가 빠지면 거부",
            "분리 워크트리에서 실행 (origin/main detached) — 공유 체크아웃은 병렬 "
            "레인이 브랜치를 바꿔 repo_commit 이 비-main 으로 찍힌다(#793 HIGH)",
            "정리는 모든 종료 경로에서 돌고(finally) 자기 결과를 기록한다 — "
            "남은 주문 취소 → 체결분 시장가 되팔기 → 잔고 GET 으로 flat 확인",
        ),
        entrypoint="tools.broker_probes.probes_stock_cancel:probe_psc",
    ),
}


def get(probe_id: str) -> ProbeSpec:
    key = probe_id.strip().upper().replace("_", "-")
    for candidate, spec in PROBES.items():
        if candidate.upper() == key:
            return spec
    raise KeyError(f"unknown probe {probe_id!r}. Known: {', '.join(sorted(PROBES))}")
