"""접수된 청산 LIMIT 이 여러 봉 미체결일 때 — R2 설계 §3-3 의 동작을 관측한 대로 고정한다."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest
import yaml
from tos.rcl import CapacityState
from tos_runtime.posttrade.fill_observer import (
    FILL_OBSERVER_CONFIG_NAME,
    FILL_OBSERVER_OVERDUE_KIND,
)

from ..transport.kis_mock._fake_kis_server import FakeKisServer
from . import test_mock_fault_scenarios as faults
from ._kis_faults import ORDER_PATH, TOKEN_PATH, Call
from .test_kis_mock_fill_finality_e2e import _close, _row, _rows
from .test_r2_exit_blocked_while_unresolved import (
    _assert_entry_blocked_at_the_ledger,
    _assert_exit_stopped_for_want_of_a_proof,
    _assert_no_new_holdings_snapshot,
    _close_effect,
    _entry_attempt,
    _exit_attempt,
    _exit_event,
)

pytestmark = pytest.mark.usefixtures("_hermetic_network_guard", "_hermetic_write_guard")

_CONSUMED_KIND = "EGRESS_RESULT_CONSUMED"
_PROOF_ACCEPTED = "PROOF_ACCEPTED"

_OVERDUE_AFTER_MS = 500


def _make_the_wait_visible(monkeypatch: pytest.MonkeyPatch) -> None:
    """미체결 대기가 증거에 남는 지점을 봉 하나 안으로 당긴다(출하값은 10분)."""
    original = faults._compress_waiting_bounds

    def compress_then_shorten(config_dir: Path) -> None:
        original(config_dir)
        path = config_dir / FILL_OBSERVER_CONFIG_NAME
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        raw["overdue_after_ms"] = _OVERDUE_AFTER_MS
        path.write_text(yaml.safe_dump(raw, sort_keys=False), encoding="utf-8")

    monkeypatch.setattr(faults, "_compress_waiting_bounds", compress_then_shorten)


def _non_token_posts(tenant: faults._Tenant) -> list[str]:
    """토큰 발급을 뺀 POST 경로들 — 주문 말고 다른 POST(취소)가 있으면 여기 나온다."""
    return [
        request.path
        for request in tenant.server.all_requests
        if request.method == "POST" and request.path != TOKEN_PATH
    ]


def _consumed_kinds(tenant: faults._Tenant) -> list[str]:
    return [row["egress_result_kind"] for row in _rows(tenant.runtime, _CONSUMED_KIND)]


def _outstanding_states(tenant: faults._Tenant) -> list[CapacityState]:
    """RELEASED 가 아닌 RCL 예약 상태들 — 보유 증명 폴링의 자격 조건을 읽는 자리."""
    return [
        state
        for state in faults._reservation_states(tenant).values()
        if state is not CapacityState.RELEASED
    ]


def _exit_that_is_acked_but_never_fills(
    tenant: faults._Tenant, *, seq: int, held: Decimal
) -> tuple[Decimal, str, str | None]:
    """청산 LIMIT 하나가 접수(ACK)된다 — 체결은 끝까지 오지 않는다."""
    event = _exit_event(seq)
    odno = tenant.next_odno()
    ord_tmd = tenant.own_ord_tmd
    tenant.propose(event)
    tenant.broker_holds(held)
    tenant.settle()
    quantity = tenant.quantity()
    tenant.broker.order_ack(odno)
    posts_before = tenant.order_posts()
    result = tenant.transmit(event)
    assert result.flow is not None and result.flow.handed_off is True, faults._diagnose(
        tenant
    )
    assert (
        tenant.order_posts() == posts_before + 1
    ), "the exit POST never reached the broker"
    effect = _close_effect(tenant)
    assert effect["proof_status"] == _PROOF_ACCEPTED, effect
    assert Decimal(effect["held_quantity"]) == held, effect
    return quantity, odno, ord_tmd


def _broker_reports(
    tenant: faults._Tenant,
    *,
    odno: str,
    quantity: Decimal,
    ord_tmd: str | None,
    held: Decimal,
    cancelled: bool,
) -> None:
    """브로커 주문조회가 그 주문을 체결 0 으로 싣는다 — 정리되면 취소확인수량이 잔량을 덮는다."""
    tenant.rows[:] = [row for row in tenant.rows if row["odno"] != odno]
    tenant.rows.append(
        _row(
            odno=odno,
            date=tenant.date,
            ord_qty=quantity,
            filled=Decimal(0),
            remaining=quantity,
            cancelled="Y" if cancelled else "N",
            cancel_confirmed=quantity if cancelled else None,
            ord_tmd=ord_tmd,
        )
    )
    tenant.broker_holds(held)


def test_an_acked_exit_limit_that_never_fills_is_neither_cancelled_nor_resent(
    config_dir_with_risk_state: Path,
    data_dir: Path,
    custody_root: Path,
    monkeypatch: pytest.MonkeyPatch,
    server: FakeKisServer,
) -> None:
    """지금의 동작을 고정한다 — 바꾸려면 등급 A: 접수된 청산이 미체결이면 취소도 재전송도 없다."""
    _make_the_wait_visible(monkeypatch)
    tenant = faults._boot_tenant(
        config_dir_with_risk_state, data_dir, custody_root, server, monkeypatch
    )
    try:
        opened = tenant.open_fills(seq=1)

        tenant.next_bar()
        quantity, exit_odno, ord_tmd = _exit_that_is_acked_but_never_fills(
            tenant, seq=2, held=opened
        )
        assert quantity == opened, (quantity, opened)
        posts = tenant.order_posts()
        _broker_reports(
            tenant,
            odno=exit_odno,
            quantity=quantity,
            ord_tmd=ord_tmd,
            held=opened,
            cancelled=False,
        )

        # SAFETY: 세 봉 동안 청산 규칙이 계속 참이어도 두 번째 전송은 없다 — 이 보류가 급락 때 손실을 키운다
        for seq in (3, 4, 5):
            tenant.next_bar()
            publishes = len(tenant.published)
            blocked_exit = _exit_attempt(tenant, seq=seq, held=opened)
            _assert_no_new_holdings_snapshot(tenant, publishes)
            _assert_exit_stopped_for_want_of_a_proof(
                tenant, blocked_exit, posts_before=posts
            )
            assert _consumed_kinds(tenant) == [
                "ACK",
                "FULL_FILL",
                "ACK",
            ], faults._diagnose(tenant)

        blocked_entry = _entry_attempt(tenant, seq=6)
        _assert_entry_blocked_at_the_ledger(
            tenant,
            blocked_entry,
            posts_before=posts,
            outstanding_state="POTENTIALLY_LIVE",
        )
        assert _non_token_posts(tenant) == [ORDER_PATH, ORDER_PATH], "a third POST"

        overdue = _rows(tenant.runtime, FILL_OBSERVER_OVERDUE_KIND)
        assert [row["broker_execution_id"] for row in overdue] == [
            exit_odno
        ], faults._diagnose(tenant)
        assert int(overdue[-1]["waited_ms"]) >= _OVERDUE_AFTER_MS, overdue[-1]

        # 브로커가 그 주문을 정리한다 — 자본은 돌아오지만 그것이 청산을 풀어 주지는 않는다.
        _broker_reports(
            tenant,
            odno=exit_odno,
            quantity=quantity,
            ord_tmd=ord_tmd,
            held=opened,
            cancelled=True,
        )
        faults._poll_until(
            tenant,
            lambda: "CANCEL_ACK" in _consumed_kinds(tenant),
            "the settled cancel was never consumed",
        )
        faults._poll_until(
            tenant,
            lambda: _outstanding_states(tenant) == [CapacityState.POSITION_CONSUMED],
            "the cancelled exit never gave its reservation back",
        )
        assert tenant.order_posts() == posts, "the cancel handling sent an order"

        tenant.next_bar()
        publishes = len(tenant.published)
        still_blocked = _exit_attempt(tenant, seq=7, held=opened)
        # SAFETY: 취소 뒤에는 보유 FETCH 가 다시 돌지만 증명이 되지 않는다 — 체결이 아닌 그 날의 주문 행 하나가 남아 있으면 그 날 내내 청산이 나가지 못한다
        assert len(tenant.published) > publishes, faults._diagnose(tenant)
        _assert_exit_stopped_for_want_of_a_proof(
            tenant, still_blocked, posts_before=posts
        )
        assert _outstanding_states(tenant) == [
            CapacityState.POSITION_CONSUMED
        ], _outstanding_states(tenant)
        assert _non_token_posts(tenant) == [ORDER_PATH, ORDER_PATH]
    finally:
        _close(tenant.runtime)


def test_the_position_the_blocked_exit_last_saw_is_not_read_again(
    config_dir_with_risk_state: Path,
    data_dir: Path,
    custody_root: Path,
    monkeypatch: pytest.MonkeyPatch,
    server: FakeKisServer,
) -> None:
    """지금의 동작을 고정한다 — 바꾸려면 등급 A: 미체결 청산이 떠 있는 동안 포지션 값은 증명으로 다시 읽히지 않는다."""
    _make_the_wait_visible(monkeypatch)
    tenant = faults._boot_tenant(
        config_dir_with_risk_state, data_dir, custody_root, server, monkeypatch
    )
    try:
        opened = tenant.open_fills(seq=1)
        tenant.next_bar()
        quantity, exit_odno, ord_tmd = _exit_that_is_acked_but_never_fills(
            tenant, seq=2, held=opened
        )
        _broker_reports(
            tenant,
            odno=exit_odno,
            quantity=quantity,
            ord_tmd=ord_tmd,
            held=opened,
            cancelled=False,
        )
        balance_reads = tenant.broker.calls(Call.WITNESS_BALANCE)
        ccld_reads = tenant.broker.calls(Call.DAILY_CCLD)
        publishes = len(tenant.published)
        faults._poll_the_observer(tenant)

        # 주문조회는 계속 돌지만 잔고(포지션)는 다시 읽히지 않는다 — 증명도 발행되지 않는다.
        assert tenant.broker.calls(Call.DAILY_CCLD) > ccld_reads
        assert tenant.broker.calls(Call.WITNESS_BALANCE) == balance_reads
        _assert_no_new_holdings_snapshot(tenant, publishes)
        assert _outstanding_states(tenant) == [
            CapacityState.POSITION_CONSUMED,
            CapacityState.COMMITTED_UNBOUND,
        ], _outstanding_states(tenant)
        effect = _close_effect(tenant)
        assert effect["proof_status"] == _PROOF_ACCEPTED, effect
        assert Decimal(effect["held_quantity"]) == opened, effect
        assert [row["kind"] for row in _rows(tenant.runtime, "FILL_OBSERVED")] == [
            "FULL_FILL"
        ], faults._diagnose(tenant)
    finally:
        _close(tenant.runtime)
