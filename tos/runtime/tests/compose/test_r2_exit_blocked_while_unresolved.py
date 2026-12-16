"""미해결 전송이 있는 동안의 청산 — R2 설계 §3-1 의 동작을 관측한 대로 고정한다."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
import yaml
from tos.engine.vocabulary import CommitmentStep, EgressKnowledge, HaltReason
from tos.rcl import CapacityState
from tos_runtime.posttrade.fill_observer import FILL_OBSERVER_CONFIG_NAME
from tos_runtime.posttrade.uncertain_send import (
    BOUND,
    NEVER_ACCEPTED,
    UNCERTAIN_SEND_RECONCILED_KIND,
)
from tos_runtime.posttrade.unsent_release import NEVER_ACCEPTED_CAUSE
from tos_runtime.transport.kis_mock.broker_facts import (
    BALANCE_HOLDS_UNLEDGERED_POSITION,
    BROKER_FACTS_OBSERVED_KIND,
)

from ..transport.kis_mock._fake_kis_server import FakeKisServer
from . import _fixtures as fx
from . import test_kis_mock_close_risk_e2e as riskfx
from . import test_mock_fault_scenarios as faults
from ._kis_faults import Call, FaultKind
from .test_kis_mock_fill_finality_e2e import _close, _rows

pytestmark = pytest.mark.usefixtures("_hermetic_network_guard", "_hermetic_write_guard")

_FLOW_HALTED_KIND = "FLOW_HALTED"
_DISCARD_KIND = "RESERVATION_DISCARDED_UNSENT"
_PROOF_UNAVAILABLE = "PROOF_UNAVAILABLE"

_NO_EMPTY_SETTLE_MS = 600_000


def _hold_the_empty_read_open(monkeypatch: pytest.MonkeyPatch) -> None:
    """미해결을 미해결로 유지한다 — 브로커 주문조회가 아직 그 주문을 싣지 않은 구간을 넓힌다."""
    original = faults._compress_waiting_bounds

    # SAFETY: 출하값(uncertain_send_settle_ms 30000)에서 「주문조회 비어 있음 + 잔고는 보유」 는 빈 조회 2회(약 60초) 뒤 NEVER_ACCEPTED 로 닫혀 다른 상태가 된다(그 뒤는 같은 파일의 never-accepted 테스트가 잰다) — 무기한 미해결은 UNPROVABLE_TIME · AMBIGUOUS · UNKNOWN_SIDE_CODE · 조회 실패일 때뿐이다
    def compress_then_widen(config_dir: Path) -> None:
        original(config_dir)
        path = config_dir / FILL_OBSERVER_CONFIG_NAME
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        raw["uncertain_send_settle_ms"] = _NO_EMPTY_SETTLE_MS
        path.write_text(yaml.safe_dump(raw, sort_keys=False), encoding="utf-8")

    monkeypatch.setattr(faults, "_compress_waiting_bounds", compress_then_widen)


def _close_effect(tenant: faults._Tenant) -> dict[str, Any]:
    """위험 단계가 마지막으로 기록한 청산 효과 행 — 보유 증명 상태가 적히는 자리."""
    rows = [
        row
        for row in riskfx._risk_observations(tenant.runtime)
        if "close_effect" in row
    ]
    assert rows, "the risk stage recorded no close effect\n" + faults._diagnose(tenant)
    effect = rows[-1]["close_effect"]
    assert isinstance(effect, dict), effect
    return effect


def _assert_still_unresolved(tenant: faults._Tenant) -> None:
    """그 종목의 전송 하나가 여전히 미해결(UNKNOWN)이고 아무것도 풀리지 않았음을 단언한다."""
    outstanding = tenant.runtime.core.ledger.outstanding(fx.instrument_key())
    assert outstanding is not None, faults._diagnose(tenant)
    assert (
        outstanding.capacity_state is CapacityState.QUARANTINED_UNKNOWN
    ), faults._diagnose(tenant)
    assert outstanding.knowledge is EgressKnowledge.UNKNOWN, faults._diagnose(tenant)
    assert (
        _rows(tenant.runtime, UNCERTAIN_SEND_RECONCILED_KIND) == []
    ), "the send was settled before the exit was even tried"
    assert _rows(tenant.runtime, _DISCARD_KIND) == [], faults._diagnose(tenant)


def _assert_no_new_holdings_snapshot(
    tenant: faults._Tenant, publishes_before: int
) -> None:
    """보유 증명 FETCH 자체가 돌지 않았음을 단언한다 — RCL 이 그 목적을 허락하지 않는다."""
    assert (
        len(tenant.published) == publishes_before
    ), "a holdings snapshot was published while a send was outstanding"


def _assert_exit_stopped_at_the_risk_stage(
    tenant: faults._Tenant,
    result: Any,
    *,
    posts_before: int,
    proof_status: str = _PROOF_UNAVAILABLE,
    entry_bound_refusal: str | None = None,
) -> None:
    """청산은 원장 검증 앞에서 멎는다 — 위험 단계가 UNKNOWN 이고 사유는 옆 행에만 있다."""
    assert result.flow is not None, faults._diagnose(tenant)
    assert result.flow.handed_off is not True, faults._diagnose(tenant)
    assert result.flow.halt_step is CommitmentStep.AGGREGATE_RISK_DECISION, (
        result.flow.halt_step,
        result.flow.halt_reason,
        result.flow.detail,
    )
    assert result.flow.halt_reason is HaltReason.STAGE_UNKNOWN, (
        result.flow.halt_reason,
        result.flow.detail,
    )
    effect = _close_effect(tenant)
    assert effect["proof_status"] == proof_status, effect
    if entry_bound_refusal is not None:
        assert effect["entry_bound_refusal"] == entry_bound_refusal, effect
    assert tenant.order_posts() == posts_before, (
        "an exit that halted before the send boundary reached the broker\n"
        + faults._diagnose(tenant)
    )
    halt = _rows(tenant.runtime, _FLOW_HALTED_KIND)[-1]
    assert halt["step"] == CommitmentStep.AGGREGATE_RISK_DECISION.value, halt
    assert halt["halt_reason"] == HaltReason.STAGE_UNKNOWN.value, halt


def _assert_entry_blocked_at_the_ledger(
    tenant: faults._Tenant,
    result: Any,
    *,
    posts_before: int,
    outstanding_state: str = "QUARANTINED_UNKNOWN",
) -> None:
    """진입은 원장 검증 단계에서 멎는다 — 미해결 예약이 겹치는 경제 효과를 거부한다."""
    assert result.flow is not None, faults._diagnose(tenant)
    assert result.flow.handed_off is not True, faults._diagnose(tenant)
    assert result.flow.halt_step is CommitmentStep.LEDGER_VERIFICATION, (
        result.flow.halt_step,
        result.flow.halt_reason,
        result.flow.detail,
    )
    assert result.flow.halt_reason is HaltReason.AT_MOST_ONE_EXPOSURE_HELD, (
        result.flow.halt_reason,
        result.flow.detail,
    )
    assert f"capacity_state={outstanding_state}" in (
        result.flow.detail or ""
    ), result.flow.detail
    assert tenant.order_posts() == posts_before, (
        "an entry that halted before the send boundary reached the broker\n"
        + faults._diagnose(tenant)
    )
    halt = _rows(tenant.runtime, _FLOW_HALTED_KIND)[-1]
    assert halt["step"] == CommitmentStep.LEDGER_VERIFICATION.value, halt
    assert halt["halt_reason"] == HaltReason.AT_MOST_ONE_EXPOSURE_HELD.value, halt


def _open_refusal(tenant: faults._Tenant) -> str | None:
    """Why the last 전송 전 잔고 GET refused an OPEN, as the evidence row carries it."""
    rows = _rows(tenant.runtime, BROKER_FACTS_OBSERVED_KIND)
    assert rows, faults._diagnose(tenant)
    refusal = rows[-1]["open_refusal"]
    assert refusal is None or isinstance(refusal, str), refusal
    return refusal


def _exit_event(seq: int) -> Any:
    return fx.crossing_event(seq=seq, close=fx.UPPER_BAND + 1_000)


def _exit_attempt(tenant: faults._Tenant, *, seq: int, held: Decimal) -> Any:
    """청산 규칙이 참인 봉 하나 — 브로커는 그 수량을 들고 있고 관측자는 돌 기회를 받는다."""
    event = _exit_event(seq)
    tenant.propose(event)
    tenant.broker_holds(held)
    faults._poll_the_observer(tenant)
    return tenant.transmit(event)


def _entry_attempt(tenant: faults._Tenant, *, seq: int) -> Any:
    """진입 규칙이 참인 봉 하나 — 신규 위험이 거부되는지 보는 쪽."""
    event = fx.crossing_event(seq=seq)
    tenant.propose(event)
    return tenant.transmit(event)


def _close_that_times_out(
    tenant: faults._Tenant, *, seq: int, held: Decimal
) -> tuple[Decimal, str]:
    """청산 전송 하나가 브로커에 닿고 아무 답도 받지 못한다 — POST 는 기록된다."""
    event = _exit_event(seq)
    odno = tenant.next_odno()
    tenant.propose(event)
    tenant.broker_holds(held)
    tenant.settle()
    quantity = tenant.quantity()
    tenant.broker.order_ack(odno)
    tenant.broker.script(Call.ORDER, FaultKind.TIMEOUT)
    posts_before = tenant.order_posts()
    result = tenant.transmit(event)
    assert result.flow is not None and result.flow.handed_off is True, faults._diagnose(
        tenant
    )
    assert (
        tenant.order_posts() == posts_before + 1
    ), "the close POST never reached the broker"
    return quantity, odno


def test_an_exit_does_not_send_while_the_entry_send_is_unresolved(
    config_dir_with_risk_state: Path,
    data_dir: Path,
    custody_root: Path,
    monkeypatch: pytest.MonkeyPatch,
    server: FakeKisServer,
) -> None:
    """지금의 동작을 고정한다 — 바꾸려면 등급 A: 진입 전송이 미해결이면 청산은 보유 증명도 받지 못한다."""
    _hold_the_empty_read_open(monkeypatch)
    tenant = faults._boot_tenant(
        config_dir_with_risk_state, data_dir, custody_root, server, monkeypatch
    )
    try:
        quantity, odno = faults._open_that_times_out(tenant, seq=1)
        posts = tenant.order_posts()
        # SAFETY: 잔고는 그 체결을 보여주고 주문조회는 아직 그 주문을 싣지 않은 구간 — 실제 노출이 있는데 원장은 UNKNOWN 이고, 이 조합이 급락 때 손실을 키운다
        tenant.broker_holds(quantity)
        faults._assert_quarantined_unknown(tenant, transport_kind="TIMEOUT")
        publishes = len(tenant.published)

        tenant.next_bar()
        blocked_exit = _exit_attempt(tenant, seq=2, held=quantity)
        _assert_no_new_holdings_snapshot(tenant, publishes)
        _assert_exit_stopped_at_the_risk_stage(tenant, blocked_exit, posts_before=posts)
        _assert_still_unresolved(tenant)

        blocked_entry = _entry_attempt(tenant, seq=3)
        _assert_entry_blocked_at_the_ledger(tenant, blocked_entry, posts_before=posts)

        # 풀리는 조건: 브로커 자신의 이력이 그 주문을 싣는 순간 미해결이 확정된다.
        tenant.broker_filled(odno, quantity)
        tenant.broker_holds(quantity)
        faults._reconciled(tenant, BOUND)
        (verdict,) = _rows(tenant.runtime, UNCERTAIN_SEND_RECONCILED_KIND)
        assert verdict["broker_execution_id"] == odno, verdict
        faults._poll_until(
            tenant,
            lambda: CapacityState.POSITION_CONSUMED
            in faults._reservation_states(tenant).values(),
            "the adopted entry fill never reached POSITION_CONSUMED",
        )
        assert tenant.order_posts() == posts, "reconciliation sent an order"

        tenant.next_bar()
        assert tenant.close_fills(seq=4, held=quantity) == quantity
        assert tenant.order_posts() == posts + 1
    finally:
        _close(tenant.runtime)


def test_an_exit_does_not_send_while_an_earlier_exit_send_is_unresolved(
    config_dir_with_risk_state: Path,
    data_dir: Path,
    custody_root: Path,
    monkeypatch: pytest.MonkeyPatch,
    server: FakeKisServer,
) -> None:
    """지금의 동작을 고정한다 — 바꾸려면 등급 A: 앞선 청산이 미해결이면 두 번째 청산도 나가지 않는다."""
    _hold_the_empty_read_open(monkeypatch)
    tenant = faults._boot_tenant(
        config_dir_with_risk_state, data_dir, custody_root, server, monkeypatch
    )
    try:
        opened = tenant.open_fills(seq=1)

        tenant.next_bar()
        quantity, close_odno = _close_that_times_out(tenant, seq=2, held=opened)
        assert quantity == opened, (quantity, opened)
        posts = tenant.order_posts()
        _assert_still_unresolved(tenant)
        publishes = len(tenant.published)

        tenant.next_bar()
        blocked_exit = _exit_attempt(tenant, seq=3, held=opened)
        _assert_no_new_holdings_snapshot(tenant, publishes)
        _assert_exit_stopped_at_the_risk_stage(tenant, blocked_exit, posts_before=posts)
        _assert_still_unresolved(tenant)

        blocked_entry = _entry_attempt(tenant, seq=4)
        _assert_entry_blocked_at_the_ledger(tenant, blocked_entry, posts_before=posts)

        # 풀리는 조건: 브로커 이력이 그 청산을 싣고 보유가 0 이 되면 미해결이 확정된다.
        tenant.broker_filled(close_odno, quantity)
        tenant.broker_holds(opened - quantity)
        faults._reconciled(tenant, BOUND)
        (verdict,) = _rows(tenant.runtime, UNCERTAIN_SEND_RECONCILED_KIND)
        assert verdict["broker_execution_id"] == close_odno, verdict
        faults._poll_until(
            tenant,
            lambda: set(faults._reservation_states(tenant).values())
            == {CapacityState.RELEASED},
            "the adopted close fill never released the scope",
        )
        assert tenant.order_posts() == posts, "reconciliation sent an order"

        tenant.next_bar()
        assert tenant.open_fills(seq=5) == opened
        assert tenant.order_posts() == posts + 1
    finally:
        _close(tenant.runtime)


def test_a_send_closed_as_never_accepted_leaves_the_exit_without_a_proof(
    config_dir_with_risk_state: Path,
    data_dir: Path,
    custody_root: Path,
    monkeypatch: pytest.MonkeyPatch,
    server: FakeKisServer,
) -> None:
    """출하 settle 창이 지나면 미해결은 «받지 않았다» 로 닫힌다 — 청산은 멎고, 추가 진입은 D3 가 막는다."""
    # SAFETY: 이 테스트만 settle 창을 넓히지 않는다 — 틀의 압축된 출하 창(100ms)이 2026-11-20 실측 형태의 뒷부분(체결됐는데 «받지 않았다» 로 닫힘)을 실제로 밟게 하는 입력이다
    tenant = faults._boot_tenant(
        config_dir_with_risk_state, data_dir, custody_root, server, monkeypatch
    )
    try:
        quantity, _odno = faults._open_that_times_out(tenant, seq=1)
        posts = tenant.order_posts()
        # 브로커는 그 주문을 체결해 들고 있지만, 주문조회는 그 주문을 끝까지 싣지 않는다.
        tenant.broker_holds(quantity)

        tenant.next_bar()
        faults._reconciled(tenant, NEVER_ACCEPTED)
        assert (
            tenant.runtime.core.ledger.outstanding(fx.instrument_key()) is not None
        ), "the release is the engine's own after-turn pass, not the observer's"

        # 청산: 소비할 POSITION_CONSUMED 예약이 없으므로 보유 증명이 다시 발행되지 않는다.
        tenant.next_bar()
        publishes = len(tenant.published)
        blocked_exit = _exit_attempt(tenant, seq=2, held=quantity)
        _assert_no_new_holdings_snapshot(tenant, publishes)
        _assert_exit_stopped_at_the_risk_stage(tenant, blocked_exit, posts_before=posts)

        # 그 엔진 턴이 «받지 않았다» 로 닫힌 전송의 자본을 돌려준다.
        faults._poll_until(
            tenant,
            lambda: _rows(tenant.runtime, _DISCARD_KIND) != [],
            "the never-accepted send never gave its capacity back",
        )
        discards = _rows(tenant.runtime, _DISCARD_KIND)
        assert [row["reason"] for row in discards] == [NEVER_ACCEPTED_CAUSE], discards
        assert tenant.runtime.core.ledger.outstanding(fx.instrument_key()) is None
        assert [
            state
            for state in faults._reservation_states(tenant).values()
            if state is not CapacityState.RELEASED
        ] == [], faults._diagnose(tenant)
        assert tenant.order_posts() == posts, "the release sent an order"

        # SAFETY: 원장에는 막을 예약이 없고 청산도 증명을 받지 못하는 구간이다 — 진입까지 나가면 팔 수 없는 노출이 쌓이므로 전송 전 잔고 GET 이 그 보유를 읽고 거부한다 (D3, #1243)
        tenant.broker.order_ack(tenant.next_odno())
        refused_entry = _entry_attempt(tenant, seq=3)
        faults._assert_refused_before_transport(
            tenant, refused_entry, posts_before=posts
        )
        assert _open_refusal(tenant) == BALANCE_HOLDS_UNLEDGERED_POSITION

        # SAFETY: 거부는 래치가 아니다 — 세션의 신규 위험을 잠그면 정당한 체결 뒤 잔고 반영이 몇 초 늦는 것만으로 하루치 진입이 멎는다
        tenant.next_bar()
        tenant.broker_holds(Decimal(0))
        assert tenant.open_fills(seq=4) > 0
        assert tenant.order_posts() == posts + 1
    finally:
        _close(tenant.runtime)
