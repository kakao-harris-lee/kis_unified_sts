"""접수된 청산 LIMIT 이 여러 봉 미체결일 때 — R2 설계 §3-3 의 동작을 관측한 대로 고정한다."""

from __future__ import annotations

from collections import Counter
from decimal import Decimal
from pathlib import Path

import pytest
import yaml
from tos.rcl import CapacityState
from tos_runtime.posttrade.fill_observer import (
    FILL_OBSERVER_CONFIG_NAME,
    FILL_OBSERVER_OVERDUE_KIND,
)

from ..recon._measured_cancel import measured_rows
from ..transport.kis_mock._fake_kis_server import FakeKisServer
from . import test_mock_fault_scenarios as faults
from ._kis_faults import ORDER_PATH, TOKEN_PATH, Call
from .test_kis_mock_fill_finality_e2e import _close, _row, _rows
from .test_r2_exit_blocked_while_unresolved import (
    _assert_entry_blocked_at_the_ledger,
    _assert_exit_stopped_at_the_risk_stage,
    _assert_no_new_holdings_snapshot,
    _close_effect,
    _entry_attempt,
    _exit_attempt,
    _exit_event,
)

pytestmark = pytest.mark.usefixtures("_hermetic_network_guard", "_hermetic_write_guard")

_CONSUMED_KIND = "EGRESS_RESULT_CONSUMED"
_PROOF_ACCEPTED = "PROOF_ACCEPTED"
_QUANTITY_UNKNOWN = "QUANTITY_UNKNOWN"
# 전송이 떠 있는 동안의 거부 사유와, 그것이 해제된 뒤에도 남는 거부 사유.
_NOT_SOLE_CONSUMED = "ENTRY_NOT_SOLE_CONSUMED_POSITION"
_FILL_UNPROVEN = "FILL_UNPROVEN"

_OVERDUE_AFTER_MS = 500

_CANCEL_SHAPES = ("single_row", "measured_separate_row")
_DERIVED_CANCEL_ODNO = f"{faults._ODNO_PREFIX}9"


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


def _outstanding_states(tenant: faults._Tenant) -> Counter[CapacityState]:
    """RELEASED 가 아닌 RCL 예약 상태들 — 보유 증명 폴링의 자격 조건을 읽는 자리."""
    # SAFETY: 개수로만 센다 — rcl.gates.reservation_rows 는 reservation_id(내용 주소 다이제스트) 순으로 돌려주므로 생성 순서와 무관하고, 순서를 비교하면 그 다이제스트에 따라 들쭉날쭉 깨진다
    return Counter(
        state
        for state in faults._reservation_states(tenant).values()
        if state is not CapacityState.RELEASED
    )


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


def _drop_rows_for(tenant: faults._Tenant, odno: str) -> None:
    """그 주문과 그것을 원주문으로 가리키는 행들을 브로커 조회 응답에서 뺀다."""
    tenant.rows[:] = [
        row
        for row in tenant.rows
        if row["odno"] != odno and row.get("orgn_odno") != odno
    ]


def _broker_reports_working(
    tenant: faults._Tenant,
    *,
    odno: str,
    quantity: Decimal,
    ord_tmd: str | None,
    held: Decimal,
) -> None:
    """브로커 주문조회가 그 주문을 체결 0 · 잔량 전부로 싣는다 — 보유는 그대로다."""
    _drop_rows_for(tenant, odno)
    tenant.rows.append(
        _row(
            odno=odno,
            date=tenant.date,
            ord_qty=quantity,
            filled=Decimal(0),
            remaining=quantity,
            ord_tmd=ord_tmd,
        )
    )
    tenant.broker_holds(held)


def _broker_settles_the_cancel(
    tenant: faults._Tenant,
    *,
    odno: str,
    quantity: Decimal,
    ord_tmd: str | None,
    held: Decimal,
    shape: str,
) -> None:
    """브로커가 그 미체결 청산을 정리한다 — 한 행 모양과 2026-11-24 실측 두 행 모양."""
    cancel_row, original_row = measured_rows()
    # SAFETY: 실측 모양의 정의를 여기 한 번 대조한다 — 원주문 행은 cncl_yn=N 에 취소확인수량만 싣고 cncl_yn=Y 는 orgn_odno 를 든 별도 행에 온다(#1169). 이 두 줄이 그 정의가 바뀌면 깨지고, 깨지지 않으면 아래 고정본은 실측과 같은 모양이다
    assert (original_row["cncl_yn"], original_row["rmn_qty"]) == ("N", "0")
    assert cancel_row["cncl_yn"] == "Y"
    assert cancel_row["orgn_odno"] == original_row["odno"]

    _drop_rows_for(tenant, odno)
    if shape == "single_row":
        tenant.rows.append(
            _row(
                odno=odno,
                date=tenant.date,
                ord_qty=quantity,
                filled=Decimal(0),
                remaining=quantity,
                cancelled="Y",
                cancel_confirmed=quantity,
                ord_tmd=ord_tmd,
            )
        )
    else:
        tenant.rows.append(
            _row(
                odno=_DERIVED_CANCEL_ODNO,
                orgn_odno=odno,
                date=tenant.date,
                ord_qty=quantity,
                filled=Decimal(0),
                remaining=Decimal(0),
                cancelled="Y",
                cancel_confirmed=Decimal(0),
                ord_tmd=ord_tmd,
            )
        )
        tenant.rows.append(
            _row(
                odno=odno,
                date=tenant.date,
                ord_qty=quantity,
                filled=Decimal(0),
                remaining=Decimal(0),
                cancel_confirmed=quantity,
                ord_tmd=ord_tmd,
            )
        )
    tenant.broker_holds(held)


@pytest.mark.parametrize("cancel_shape", _CANCEL_SHAPES)
def test_an_acked_exit_limit_that_never_fills_is_neither_cancelled_nor_resent(
    cancel_shape: str,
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
        _broker_reports_working(
            tenant, odno=exit_odno, quantity=quantity, ord_tmd=ord_tmd, held=opened
        )

        # SAFETY: 세 봉 동안 청산 규칙이 계속 참이어도 두 번째 전송은 없다 — 이 보류가 급락 때 손실을 키운다
        for seq in (3, 4, 5):
            tenant.next_bar()
            publishes = len(tenant.published)
            blocked_exit = _exit_attempt(tenant, seq=seq, held=opened)
            _assert_no_new_holdings_snapshot(tenant, publishes)
            _assert_exit_stopped_at_the_risk_stage(
                tenant,
                blocked_exit,
                posts_before=posts,
                entry_bound_refusal=_NOT_SOLE_CONSUMED,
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
        _broker_settles_the_cancel(
            tenant,
            odno=exit_odno,
            quantity=quantity,
            ord_tmd=ord_tmd,
            held=opened,
            shape=cancel_shape,
        )
        faults._poll_until(
            tenant,
            lambda: "CANCEL_ACK" in _consumed_kinds(tenant),
            "the settled cancel was never consumed",
        )
        faults._poll_until(
            tenant,
            lambda: _outstanding_states(tenant)
            == Counter({CapacityState.POSITION_CONSUMED: 1}),
            "the cancelled exit never gave its reservation back",
        )
        assert tenant.order_posts() == posts, "the cancel handling sent an order"

        tenant.next_bar()
        publishes = len(tenant.published)
        still_blocked = _exit_attempt(tenant, seq=7, held=opened)
        # SAFETY: 취소 뒤에는 보유 FETCH 가 다시 돌지만 증명이 되지 않는다 — 그 진입의 이력에 증명되지 않은 청산이 남아 있는 동안 청산은 나가지 못한다
        assert len(tenant.published) > publishes, faults._diagnose(tenant)
        _assert_exit_stopped_at_the_risk_stage(
            tenant,
            still_blocked,
            posts_before=posts,
            entry_bound_refusal=_FILL_UNPROVEN,
        )
        assert _outstanding_states(tenant) == Counter(
            {CapacityState.POSITION_CONSUMED: 1}
        ), _outstanding_states(tenant)
        assert _non_token_posts(tenant) == [ORDER_PATH, ORDER_PATH]
    finally:
        _close(tenant.runtime)


def test_a_cancel_the_broker_stops_reporting_still_leaves_the_exit_refused(
    config_dir_with_risk_state: Path,
    data_dir: Path,
    custody_root: Path,
    monkeypatch: pytest.MonkeyPatch,
    server: FakeKisServer,
) -> None:
    """지금의 동작을 고정한다 — 바꾸려면 등급 A: 증명은 생겨도 청산은 QUANTITY_UNKNOWN 으로 멎는다(날짜를 넘긴 것이 아니라 그 행을 조회 응답에서 지워 다음 거래일의 모양을 근사했다)."""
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
        posts = tenant.order_posts()
        _broker_settles_the_cancel(
            tenant,
            odno=exit_odno,
            quantity=quantity,
            ord_tmd=ord_tmd,
            held=opened,
            shape="single_row",
        )
        faults._poll_until(
            tenant,
            lambda: "CANCEL_ACK" in _consumed_kinds(tenant),
            "the settled cancel was never consumed",
        )

        # 그 취소 행이 조회 응답에서 사라진다 — 보유 증명은 다시 만들어진다.
        _drop_rows_for(tenant, exit_odno)
        tenant.broker_holds(opened)
        tenant.next_bar()
        publishes = len(tenant.published)
        still_blocked = _exit_attempt(tenant, seq=3, held=opened)
        assert len(tenant.published) > publishes, faults._diagnose(tenant)
        # SAFETY: 증명이 생겨도 그 진입의 이력에 최종 체결이 증명되지 않은 청산이 남아 있으면 원장 상한이 «모름» 이 되고 청산은 나가지 못한다 — 날짜가 바뀌어도 그대로다
        _assert_exit_stopped_at_the_risk_stage(
            tenant,
            still_blocked,
            posts_before=posts,
            proof_status=_QUANTITY_UNKNOWN,
            entry_bound_refusal=_FILL_UNPROVEN,
        )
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
        _broker_reports_working(
            tenant, odno=exit_odno, quantity=quantity, ord_tmd=ord_tmd, held=opened
        )
        balance_reads = tenant.broker.calls(Call.WITNESS_BALANCE)
        ccld_reads = tenant.broker.calls(Call.DAILY_CCLD)
        publishes = len(tenant.published)
        faults._poll_the_observer(tenant)

        # 주문조회는 계속 돌지만 잔고(포지션)는 다시 읽히지 않는다 — 증명도 발행되지 않는다.
        assert tenant.broker.calls(Call.DAILY_CCLD) > ccld_reads
        assert tenant.broker.calls(Call.WITNESS_BALANCE) == balance_reads
        _assert_no_new_holdings_snapshot(tenant, publishes)
        assert _outstanding_states(tenant) == Counter(
            {
                CapacityState.POSITION_CONSUMED: 1,
                CapacityState.COMMITTED_UNBOUND: 1,
            }
        ), _outstanding_states(tenant)
        effect = _close_effect(tenant)
        assert effect["proof_status"] == _PROOF_ACCEPTED, effect
        assert Decimal(effect["held_quantity"]) == opened, effect
        assert [row["kind"] for row in _rows(tenant.runtime, "FILL_OBSERVED")] == [
            "FULL_FILL"
        ], faults._diagnose(tenant)
    finally:
        _close(tenant.runtime)
