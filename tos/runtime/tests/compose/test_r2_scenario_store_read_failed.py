"""포지션 저장소 읽기가 실패하는 봉 — R2.2 시나리오 2 를 관측한 대로 고정한다."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path

import pytest
from tos.dsl import PositionContext
from tos.rcl import CapacityState
from tos_runtime.marketfeed.ports import AbsentPositionContext, PositionContextReason
from tos_runtime.riskstate.close_bound import EntryCloseBound

from ..transport.kis_mock._fake_kis_server import FakeKisServer
from . import test_mock_fault_scenarios as faults
from .test_kis_mock_fill_finality_e2e import _close
from .test_r2_scenario_price_field_unusable import (
    _STOP_LOSS_CLOSE,
    assert_the_bar_proposed_nothing,
    assert_the_namespace_was_absent,
    carry_position_context,
    decision_kinds,
    drive_one_bar,
    durable_close_bound_reader,
    exit_fills,
    position_reader,
    use_position_guarded_strategy,
)

pytestmark = pytest.mark.usefixtures("_hermetic_network_guard", "_hermetic_write_guard")

_LOCKED = "database is locked"


def _a_store_read_that_fails_once(
    tenant: faults._Tenant,
) -> Callable[[], EntryCloseBound]:
    """첫 호출에서 내구 읽기가 sqlite 오류로 실패하고, 그 다음부터는 정상인 리더."""
    inner = durable_close_bound_reader(tenant)
    remaining = [1]

    def read() -> EntryCloseBound:
        if remaining[0] > 0:
            remaining[0] -= 1
            # SAFETY: 던지는 것은 sqlite 오류여야 한다 — 우리 코드의 TypeError 를 여기서 던지게 하면 실제 런타임이 잡지 않고 틱을 터뜨리는 결함을 「포지션 모름」 으로 고정해 버린다
            raise sqlite3.OperationalError(_LOCKED)
        return inner()

    return read


def _boot_with_a_failing_store(
    config_dir: Path,
    data_dir: Path,
    custody_root: Path,
    server: FakeKisServer,
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[
    faults._Tenant, list[PositionContext | AbsentPositionContext], Callable[[], None]
]:
    """포지션 가드 전략으로 부팅하고, 한 봉만 저장소 읽기가 실패하도록 무장한다."""
    use_position_guarded_strategy(monkeypatch)
    tenant = faults._boot_tenant(
        config_dir, data_dir, custody_root, server, monkeypatch
    )
    armed: list[Callable[[], EntryCloseBound]] = [durable_close_bound_reader(tenant)]

    def read() -> EntryCloseBound:
        return armed[0]()

    readings = carry_position_context(
        monkeypatch, position_reader(tenant, close_bound_reader=read)
    )

    def arm_one_failure() -> None:
        armed[0] = _a_store_read_that_fails_once(tenant)

    return tenant, readings, arm_one_failure


def test_a_store_read_failure_leaves_a_held_position_with_no_exit_evaluation(
    config_dir_with_risk_state: Path,
    data_dir: Path,
    custody_root: Path,
    monkeypatch: pytest.MonkeyPatch,
    server: FakeKisServer,
) -> None:
    """지금의 동작을 고정한다 — 바꾸려면 등급 A: 저장소 읽기가 실패한 봉에서는 손절도 평가되지 않는다."""
    tenant, readings, arm_one_failure = _boot_with_a_failing_store(
        config_dir_with_risk_state, data_dir, custody_root, server, monkeypatch
    )
    try:
        opened = tenant.open_fills(seq=1)
        posts = tenant.order_posts()
        assert (
            CapacityState.POSITION_CONSUMED
            in faults._reservation_states(tenant).values()
        ), faults._diagnose(tenant)

        # SAFETY: 읽기 실패는 「체결을 기다리는 중」 이 아니라 결함이다 — 같은 NO_ACTION 으로 읽히면 운영자가 손절이 죽은 것을 모른다
        tenant.next_bar()
        arm_one_failure()
        decisions = len(decision_kinds(tenant))
        unreadable = drive_one_bar(tenant, seq=2, close=_STOP_LOSS_CLOSE)
        assert_the_namespace_was_absent(
            readings, PositionContextReason.STORE_READ_FAILED
        )
        assert_the_bar_proposed_nothing(
            tenant, unreadable, posts_before=posts, decisions_before=decisions
        )

        # 풀리는 조건: 다음 정상 봉에서 같은 손절이 평가되고 전송된다.
        tenant.next_bar()
        assert exit_fills(tenant, seq=3, held=opened, close=_STOP_LOSS_CLOSE) == opened
        assert tenant.order_posts() == posts + 1
        assert set(faults._reservation_states(tenant).values()) == {
            CapacityState.RELEASED
        }, faults._diagnose(tenant)
    finally:
        _close(tenant.runtime)


def test_a_store_read_failure_refuses_new_risk_on_a_bar_that_would_enter(
    config_dir_with_risk_state: Path,
    data_dir: Path,
    custody_root: Path,
    monkeypatch: pytest.MonkeyPatch,
    server: FakeKisServer,
) -> None:
    """같은 봉의 다른 면: 진입 조건이 참이어도 저장소를 못 읽으면 신규 위험이 제안되지 않는다."""
    tenant, readings, arm_one_failure = _boot_with_a_failing_store(
        config_dir_with_risk_state, data_dir, custody_root, server, monkeypatch
    )
    try:
        tenant.broker_holds(Decimal(0))
        posts = tenant.order_posts()
        assert posts == 0, "nothing may have been sent before the first bar"

        arm_one_failure()
        decisions = len(decision_kinds(tenant))
        unreadable = drive_one_bar(tenant, seq=1)
        assert_the_namespace_was_absent(
            readings, PositionContextReason.STORE_READ_FAILED
        )
        assert_the_bar_proposed_nothing(
            tenant, unreadable, posts_before=posts, decisions_before=decisions
        )
        assert faults._reservation_states(tenant) == {}, faults._diagnose(tenant)

        tenant.next_bar()
        assert tenant.open_fills(seq=2) > 0
        assert tenant.order_posts() == posts + 1
    finally:
        _close(tenant.runtime)
