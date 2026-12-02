"""진입 주문이 일부만 체결된 뒤의 추가 진입과 청산 — R2.2 시나리오 3 을 관측한 대로 고정한다."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest
from tos.engine.vocabulary import EgressKnowledge
from tos.rcl import CapacityState
from tos_runtime.posttrade.fill_observer import (
    FILL_OBSERVER_CANCEL_UNSUPPORTED_KIND,
)
from tos_runtime.riskstate.close_bound import CloseBoundRefusal

from ..transport.kis_mock._fake_kis_server import FakeKisServer
from . import _fixtures as fx
from . import test_mock_fault_scenarios as faults
from .test_kis_mock_fill_finality_e2e import _close, _row, _rows
from .test_r2_exit_blocked_while_unresolved import (
    _assert_entry_blocked_at_the_ledger,
    _assert_exit_stopped_at_the_risk_stage,
    _close_effect,
    _entry_attempt,
    _exit_attempt,
)
from .test_r2_scenario_restart_while_unresolved import _reboot

pytestmark = pytest.mark.usefixtures("_hermetic_network_guard", "_hermetic_write_guard")

_CONSUMED_KIND = "EGRESS_RESULT_CONSUMED"
_DISCARD_KIND = "RESERVATION_DISCARDED_UNSENT"
_PROOF_UNAVAILABLE = "PROOF_UNAVAILABLE"
_PROOF_ACCEPTED = "PROOF_ACCEPTED"

#: 브로커가 진입 주문의 일부만 체결한 수량 — 전송 수량보다 작기만 하면 된다.
_PARTIAL_FILLED = Decimal(4)

_NOT_SOLE_CONSUMED = CloseBoundRefusal.ENTRY_NOT_SOLE_CONSUMED_POSITION.value

#: 실측 모양(#1169)의 별도 취소 행이 쓰는 ODNO · 주문시각. 원주문과 겹치지 않기만 하면 된다.
_CANCEL_ODNO = "0000005201"
_CANCEL_ORD_TMD = "124900"


def _consumed_kinds(tenant: faults._Tenant) -> list[str]:
    return [row["egress_result_kind"] for row in _rows(tenant.runtime, _CONSUMED_KIND)]


def _report_order(
    tenant: faults._Tenant,
    *,
    odno: str,
    quantity: Decimal,
    filled: Decimal,
    ord_tmd: str | None,
    held: Decimal,
) -> None:
    """브로커 주문조회가 그 주문을 체결 ``filled`` · 잔량 나머지로 싣는다(취소 없음)."""
    tenant.rows[:] = [row for row in tenant.rows if row["odno"] != odno]
    tenant.rows.append(
        _row(
            odno=odno,
            date=tenant.date,
            ord_qty=quantity,
            filled=filled,
            remaining=quantity - filled,
            ord_tmd=ord_tmd,
        )
    )
    tenant.broker_holds(held)


def _cancel_on_the_same_row(
    tenant: faults._Tenant,
    *,
    odno: str,
    quantity: Decimal,
    filled: Decimal,
    ord_tmd: str | None,
    held: Decimal,
) -> None:
    """실측이 아닌 모양: 원주문 행 자신에 ``cncl_yn=Y`` 와 취소확인수량이 붙는다."""
    tenant.rows[:] = [row for row in tenant.rows if row["odno"] != odno]
    tenant.rows.append(
        _row(
            odno=odno,
            date=tenant.date,
            ord_qty=quantity,
            filled=filled,
            remaining=quantity - filled,
            cancelled="Y",
            cancel_confirmed=quantity - filled,
            ord_tmd=ord_tmd,
        )
    )
    tenant.broker_holds(held)


def _cancel_as_a_separate_row(
    tenant: faults._Tenant,
    *,
    odno: str,
    quantity: Decimal,
    filled: Decimal,
    ord_tmd: str | None,
    held: Decimal,
) -> None:
    """실측 모양(#1169, ``tests/recon/_measured_cancel.py``): 원주문 행은 ``cncl_yn=N`` 으로 남고 취소는 별도 행이다.

    실측된 것은 **미체결** 주문의 취소다(원주문 ``rmn_qty=0`` · 취소확인수량이 전량).
    부분 체결된 주문의 원주문 행 잔량이 어떻게 보이는지는 실측된 바 없으므로, 여기서는
    수량이 서로 맞는 모양(체결 + 잔량 = 주문)을 그대로 두고 취소 행의 유무만 실측을 따른다.
    """
    tenant.rows[:] = [row for row in tenant.rows if row["odno"] != odno]
    tenant.rows.append(
        _row(
            odno=odno,
            date=tenant.date,
            ord_qty=quantity,
            filled=filled,
            remaining=quantity - filled,
            cancelled="N",
            cancel_confirmed=quantity - filled,
            ord_tmd=ord_tmd,
        )
    )
    tenant.rows.append(
        _row(
            odno=_CANCEL_ODNO,
            date=tenant.date,
            ord_qty=quantity - filled,
            filled=Decimal(0),
            remaining=Decimal(0),
            cancelled="Y",
            cancel_confirmed=Decimal(0),
            orgn_odno=odno,
            ord_tmd=_CANCEL_ORD_TMD,
        )
    )
    tenant.broker_holds(held)


def _entry_that_partially_fills(
    tenant: faults._Tenant, *, seq: int, filled: Decimal
) -> tuple[Decimal, str, str | None]:
    """진입 하나가 전송 · 접수되고 브로커가 ``filled`` 만 체결한 채로 잔량을 들고 있다."""
    event = fx.crossing_event(seq=seq)
    odno = tenant.next_odno()
    ord_tmd = tenant.own_ord_tmd
    tenant.broker_holds(Decimal(0))
    tenant.propose(event)
    quantity = tenant.quantity()
    assert filled < quantity, (filled, quantity)
    tenant.broker.order_ack(odno)
    posts_before = tenant.order_posts()
    result = tenant.transmit(event)
    assert result.flow is not None and result.flow.handed_off is True, faults._diagnose(
        tenant
    )
    assert (
        tenant.order_posts() == posts_before + 1
    ), "the entry POST never reached the broker"
    _report_order(
        tenant,
        odno=odno,
        quantity=quantity,
        filled=filled,
        ord_tmd=ord_tmd,
        held=filled,
    )
    faults._poll_until(
        tenant,
        lambda: "PARTIAL_FILL" in _consumed_kinds(tenant),
        "the partial fill was never observed",
    )
    return quantity, odno, ord_tmd


def _assert_partially_consumed(
    tenant: faults._Tenant, *, filled: Decimal, remaining: Decimal
) -> None:
    """부분 체결이 원장과 RCL 에 남기는 상태 — 체결분과 잔량이 둘 다 적힌다."""
    held = tenant.runtime.core.ledger.outstanding(fx.instrument_key())
    assert held is not None, faults._diagnose(tenant)
    assert held.capacity_state is CapacityState.PARTIALLY_CONSUMED, held
    assert held.knowledge is EgressKnowledge.PARTIALLY_FILLED, held
    assert held.filled_quantity == filled, held
    assert held.remaining_quantity == remaining, held
    assert set(faults._reservation_states(tenant).values()) == {
        CapacityState.COMMITTED_UNBOUND
    }, faults._diagnose(tenant)
    assert _rows(tenant.runtime, _DISCARD_KIND) == [], faults._diagnose(tenant)


def _assert_the_exit_has_no_bound_to_size_from(
    tenant: faults._Tenant, result: object, *, posts_before: int
) -> None:
    """청산이 멎은 자리와 사유 — 수량을 정할 한도가 없다는 것이 그 봉의 사유다."""
    _assert_exit_stopped_at_the_risk_stage(
        tenant,
        result,
        posts_before=posts_before,
        entry_bound_refusal=_NOT_SOLE_CONSUMED,
    )
    effect = _close_effect(tenant)
    assert effect["proof_status"] == _PROOF_UNAVAILABLE, effect
    assert effect.get("held_quantity") is None, effect


@pytest.mark.parametrize(
    ("report_cancel", "expected_reason"),
    [
        (_cancel_on_the_same_row, "cancelled_after_fill"),
        (_cancel_as_a_separate_row, "derived_order_row"),
    ],
    ids=["cancel-on-the-original-row", "cancel-as-a-separate-row-measured"],
)
def test_a_partially_filled_entry_blocks_new_risk_and_cannot_be_exited_that_day(
    report_cancel: object,
    expected_reason: str,
    config_dir_with_risk_state: Path,
    data_dir: Path,
    custody_root: Path,
    monkeypatch: pytest.MonkeyPatch,
    server: FakeKisServer,
) -> None:
    """지금의 동작을 고정한다 — 바꾸려면 등급 A: 부분 체결된 진입은 그 날 보유 증명을 못 얻어 청산도 나가지 않는다."""
    tenant = faults._boot_tenant(
        config_dir_with_risk_state, data_dir, custody_root, server, monkeypatch
    )
    try:
        quantity, odno, ord_tmd = _entry_that_partially_fills(
            tenant, seq=1, filled=_PARTIAL_FILLED
        )
        posts = tenant.order_posts()
        assert _consumed_kinds(tenant) == ["ACK", "PARTIAL_FILL"], faults._diagnose(
            tenant
        )
        _assert_partially_consumed(
            tenant, filled=_PARTIAL_FILLED, remaining=quantity - _PARTIAL_FILLED
        )

        tenant.next_bar()
        blocked_entry = _entry_attempt(tenant, seq=2)
        _assert_entry_blocked_at_the_ledger(
            tenant,
            blocked_entry,
            posts_before=posts,
            outstanding_state=CapacityState.PARTIALLY_CONSUMED.value,
        )

        # SAFETY: 청산이 멎는 원인은 원장이 POSITION_CONSUMED 가 아니어서 close_bound 가 거부하는 것이다(보유 증명도 별도로, 그 날 주문 행이 PARTIAL 이라 `_quantity_for_snapshot` 에서 거부된다) — 부분 체결된 포지션을 들고 급락을 맞으면 청산이 나가지 못하는 자리다
        tenant.next_bar()
        blocked_exit = _exit_attempt(tenant, seq=3, held=_PARTIAL_FILLED)
        _assert_the_exit_has_no_bound_to_size_from(
            tenant, blocked_exit, posts_before=posts
        )

        # 브로커가 잔량을 정리해도 체결분이 있는 그 행은 취소로 읽히지 않는다 — `_classify` 가
        # 먼저 부르는 `_cancel_reason` 이 보류 사유를 내고, 그 시도는 그대로 묶인다.
        report_cancel(  # type: ignore[operator]
            tenant,
            odno=odno,
            quantity=quantity,
            filled=_PARTIAL_FILLED,
            ord_tmd=ord_tmd,
            held=_PARTIAL_FILLED,
        )
        faults._poll_until(
            tenant,
            lambda: _rows(tenant.runtime, FILL_OBSERVER_CANCEL_UNSUPPORTED_KIND) != [],
            "the cancel-after-a-partial-fill left no durable hold",
        )
        (hold,) = _rows(tenant.runtime, FILL_OBSERVER_CANCEL_UNSUPPORTED_KIND)
        assert hold["reason"] == expected_reason, hold
        assert hold["broker_execution_id"] == odno, hold
        faults._poll_the_observer(tenant)
        assert "CANCEL_ACK" not in _consumed_kinds(tenant), faults._diagnose(tenant)
        _assert_partially_consumed(
            tenant, filled=_PARTIAL_FILLED, remaining=quantity - _PARTIAL_FILLED
        )

        tenant.next_bar()
        still_blocked = _exit_attempt(tenant, seq=4, held=_PARTIAL_FILLED)
        _assert_the_exit_has_no_bound_to_size_from(
            tenant, still_blocked, posts_before=posts
        )
        assert tenant.order_posts() == posts, "a second order was sent"

        tenant.next_bar()
        denied_entry = _entry_attempt(tenant, seq=5)
        _assert_entry_blocked_at_the_ledger(
            tenant,
            denied_entry,
            posts_before=posts,
            outstanding_state=CapacityState.PARTIALLY_CONSUMED.value,
        )
    finally:
        _close(tenant.runtime)


def test_a_partial_that_stays_partial_blocks_the_scope_across_a_reboot(
    config_dir_with_risk_state: Path,
    data_dir: Path,
    custody_root: Path,
    monkeypatch: pytest.MonkeyPatch,
    server: FakeKisServer,
) -> None:
    """지금의 동작을 고정한다 — 바꾸려면 등급 A: 잔량이 PARTIAL 로 남아 있는 한 그 종목은 청산도 진입도 못 한다."""
    tenant = faults._boot_tenant(
        config_dir_with_risk_state, data_dir, custody_root, server, monkeypatch
    )
    try:
        quantity, _odno, _ord_tmd = _entry_that_partially_fills(
            tenant, seq=1, filled=_PARTIAL_FILLED
        )
        posts = tenant.order_posts()
        remaining = quantity - _PARTIAL_FILLED

        # SAFETY: DAY 주문의 잔량이 장 마감까지 채워지지 않은 모양의 근사 — 취소 요청도 없다. 이 구간이 길어지면 그 종목은 손절도 신규 진입도 하지 못한다
        for seq in (2, 3):
            tenant.next_bar()
            blocked_exit = _exit_attempt(tenant, seq=seq, held=_PARTIAL_FILLED)
            _assert_the_exit_has_no_bound_to_size_from(
                tenant, blocked_exit, posts_before=posts
            )
            _assert_partially_consumed(
                tenant, filled=_PARTIAL_FILLED, remaining=remaining
            )

        tenant.next_bar()
        blocked_entry = _entry_attempt(tenant, seq=4)
        _assert_entry_blocked_at_the_ledger(
            tenant,
            blocked_entry,
            posts_before=posts,
            outstanding_state=CapacityState.PARTIALLY_CONSUMED.value,
        )

        tenant = _reboot(tenant, data_dir)
        assert tenant.order_posts() == posts, "the reboot re-sent the partial entry"
        _assert_partially_consumed(tenant, filled=_PARTIAL_FILLED, remaining=remaining)

        tenant.next_bar()
        after_reboot_exit = _exit_attempt(tenant, seq=5, held=_PARTIAL_FILLED)
        _assert_the_exit_has_no_bound_to_size_from(
            tenant, after_reboot_exit, posts_before=posts
        )

        tenant.next_bar()
        after_reboot_entry = _entry_attempt(tenant, seq=6)
        _assert_entry_blocked_at_the_ledger(
            tenant,
            after_reboot_entry,
            posts_before=posts,
            outstanding_state=CapacityState.PARTIALLY_CONSUMED.value,
        )
        assert tenant.order_posts() == posts
    finally:
        _close(tenant.runtime)


def test_the_remainder_filling_later_is_what_lets_the_partial_entry_be_exited(
    config_dir_with_risk_state: Path,
    data_dir: Path,
    custody_root: Path,
    monkeypatch: pytest.MonkeyPatch,
    server: FakeKisServer,
) -> None:
    """풀리는 조건을 고정한다: 잔량이 뒤늦게 체결돼 그 날의 주문 행이 FILLED 가 되면 청산이 나간다."""
    tenant = faults._boot_tenant(
        config_dir_with_risk_state, data_dir, custody_root, server, monkeypatch
    )
    try:
        quantity, odno, ord_tmd = _entry_that_partially_fills(
            tenant, seq=1, filled=_PARTIAL_FILLED
        )
        posts = tenant.order_posts()

        _report_order(
            tenant,
            odno=odno,
            quantity=quantity,
            filled=quantity,
            ord_tmd=ord_tmd,
            held=quantity,
        )
        faults._poll_until(
            tenant,
            lambda: CapacityState.POSITION_CONSUMED
            in faults._reservation_states(tenant).values(),
            "the completed fill never reached POSITION_CONSUMED",
        )
        assert _consumed_kinds(tenant) == [
            "ACK",
            "PARTIAL_FILL",
            "FULL_FILL",
        ], faults._diagnose(tenant)
        assert tenant.order_posts() == posts, "observing the rest sent an order"

        tenant.next_bar()
        # 청산 수량은 전송 수량 전체이고, 위험 단계가 증명한 보유 수량은 브로커가 들고 있는 전량이다.
        assert tenant.close_fills(seq=2, held=quantity) == quantity
        assert tenant.order_posts() == posts + 1
        effect = _close_effect(tenant)
        assert effect["proof_status"] == _PROOF_ACCEPTED, effect
        assert Decimal(effect["held_quantity"]) == quantity, effect
    finally:
        _close(tenant.runtime)
