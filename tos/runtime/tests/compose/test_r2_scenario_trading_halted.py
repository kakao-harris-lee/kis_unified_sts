"""거래 정지(주식) 중의 진입과 청산 — R2.2 시나리오 5 의 동작을 관측한 대로 고정한다."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from tos.engine.vocabulary import CommitmentStep, HaltReason
from tos.rcl import CapacityState

from ..transport.kis_mock._fake_kis_server import FakeKisServer
from . import _fixtures as fx
from . import test_mock_fault_scenarios as faults
from ._kis_faults import Call
from .test_kis_mock_fill_finality_e2e import _close, _rows
from .test_r2_exit_blocked_while_unresolved import _exit_event

pytestmark = pytest.mark.usefixtures("_hermetic_network_guard", "_hermetic_write_guard")

_HALTED_ITEM = "VENUE_SESSION_ACCOUNT_AND_BROKER_CONSTRAINT_GENERATION"

_HALTED_REASON = "temp_stop_yn=Y"


def _halted_facts(tenant: faults._Tenant) -> list[dict[str, Any]]:
    """그 종목이 거래 불가로 관측된 행들 — 정지 사유가 운영자 증거에 남는 자리."""
    return [
        row
        for row in _rows(tenant.runtime, "BROKER_FACTS_OBSERVED")
        if row.get("tradable") is False
    ]


def _refusal_items(tenant: faults._Tenant) -> list[str]:
    return [row["item"] for row in _rows(tenant.runtime, "SEND_REFUSED")]


def _assert_entry_denied_over_the_held_position(
    tenant: faults._Tenant, result: Any, *, posts_before: int
) -> None:
    """보유 중인 진입은 원장 검증에서 멎는다 — 소진된 예약 하나 위에 OPEN 을 더하지 않는다."""
    assert result.flow is not None, faults._diagnose(tenant)
    assert result.flow.handed_off is not True, faults._diagnose(tenant)
    assert result.flow.halt_step is CommitmentStep.LEDGER_VERIFICATION, (
        result.flow.halt_step,
        result.flow.halt_reason,
        result.flow.detail,
    )
    # SAFETY: 이 거부의 사유는 STAGE_DENIED 다 — 미해결 전송의 AT_MOST_ONE_EXPOSURE_HELD 와 다른 코드이므로, 둘을 한 사유로 읽으면 「보유 중」 과 「미해결」 을 운영자가 구분할 수 없다
    assert result.flow.halt_reason is HaltReason.STAGE_DENIED, (
        result.flow.halt_reason,
        result.flow.detail,
    )
    assert "no pyramiding" in (result.flow.detail or ""), result.flow.detail
    assert f"={CapacityState.POSITION_CONSUMED.value}" in (
        result.flow.detail or ""
    ), result.flow.detail
    assert tenant.order_posts() == posts_before, faults._diagnose(tenant)
    halt = _rows(tenant.runtime, "FLOW_HALTED")[-1]
    assert halt["step"] == CommitmentStep.LEDGER_VERIFICATION.value, halt
    assert halt["halt_reason"] == HaltReason.STAGE_DENIED.value, halt


def _exit_while_halted(tenant: faults._Tenant, *, seq: int, held: Decimal) -> Any:
    """청산 규칙이 참인 봉 하나를 정지 중에 끝까지 몬다 — 보유 증명까지 받고 전송 경계로 간다."""
    event = _exit_event(seq)
    tenant.propose(event)
    tenant.broker_holds(held)
    tenant.settle()
    return tenant.transmit(event)


def test_a_halted_symbol_refuses_both_the_exit_and_the_entry_with_zero_posts(
    config_dir_with_risk_state: Path,
    data_dir: Path,
    custody_root: Path,
    monkeypatch: pytest.MonkeyPatch,
    server: FakeKisServer,
) -> None:
    """지금의 동작을 고정한다 — 바꾸려면 등급 A: 정지 중에는 보유 증명이 서도 청산이 전송되지 않는다."""
    tenant = faults._boot_tenant(
        config_dir_with_risk_state, data_dir, custody_root, server, monkeypatch
    )
    try:
        opened = tenant.open_fills(seq=1)
        posts = tenant.order_posts()
        assert (
            CapacityState.POSITION_CONSUMED
            in faults._reservation_states(tenant).values()
        ), faults._diagnose(tenant)
        assert _halted_facts(tenant) == [], "the symbol was already halted at the open"

        # SAFETY: 보유 중 정지는 「청산할 수 없는데 포지션이 남는」 상태다 — 전송 경계가 거부하는 것이 손실을 키울 수 있는 자리이므로 전송 건수로 못박는다
        tenant.broker.temporarily_halted(halted=True)
        tenant.next_bar()
        halted_exit = _exit_while_halted(tenant, seq=2, held=opened)
        faults._assert_refused_before_transport(tenant, halted_exit, posts_before=posts)
        assert _refusal_items(tenant)[-1] == _HALTED_ITEM
        halted = _halted_facts(tenant)
        assert halted, faults._diagnose(tenant)
        assert halted[-1]["reason"] == _HALTED_REASON, halted[-1]
        assert (
            CapacityState.POSITION_CONSUMED
            in faults._reservation_states(tenant).values()
        ), "the refused exit discarded the entry's own reservation"

        tenant.next_bar()
        entry_event = fx.crossing_event(seq=3)
        tenant.propose(entry_event)
        refusals_before = len(_rows(tenant.runtime, "SEND_REFUSED"))
        halted_entry = tenant.transmit(entry_event)
        _assert_entry_denied_over_the_held_position(
            tenant, halted_entry, posts_before=posts
        )
        # 정지 사유는 진입에 적히지 않는다 — 원장이 먼저 거부해 전송 경계까지 가지 않는다.
        assert len(_rows(tenant.runtime, "SEND_REFUSED")) == refusals_before
        assert tenant.broker.pending(Call.FACTS_QUOTE) == ()

        # 풀리는 조건: 정지가 풀린 다음 봉에 같은 청산 규칙이 전송된다.
        tenant.broker.temporarily_halted(halted=False)
        tenant.next_bar()
        assert tenant.close_fills(seq=4, held=opened) == opened
        assert tenant.order_posts() == posts + 1
        assert set(faults._reservation_states(tenant).values()) == {
            CapacityState.RELEASED
        }, faults._diagnose(tenant)
    finally:
        _close(tenant.runtime)
