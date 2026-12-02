"""포지션 저장소 읽기가 실패하는 봉 — R2.2 시나리오 2 를 관측한 대로 고정한다.

운영에서 그 실패가 날 수 있는 자리는 두 곳이고, 사유 코드가 서로 다르다.

- RCL 투영의 ``scope_reservations`` 읽기 실패: ``DurableEntryCloseBoundReader.read`` 가
  예외를 삼켜 ``SCOPE_READ_FAILED`` 거부로 바꾸므로, 봉의 사유는 ``BOUND_REFUSED`` 이고
  그 거부 사유가 옆 칸에 실린다 — ``STORE_READ_FAILED`` 가 아니다.
- 증거 저장소의 포지션 폴드(``EvidencePositionReader.observe``) 실패: 이쪽은 투영기
  자신이 ``_UNREADABLE`` 로 잡아 ``STORE_READ_FAILED`` 로 적는다.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from decimal import Decimal
from pathlib import Path

import pytest
from tos.dsl import PositionContext
from tos.engine import InstrumentKey
from tos.rcl import CapacityState, CapacityVector
from tos_runtime.compose import _riskstate_wiring
from tos_runtime.marketfeed.ports import AbsentPositionContext, PositionContextReason
from tos_runtime.rcl.projection import (
    ReservationProjectionReader,
    ScopeReservation,
    SqliteReservationProjectionReader,
)
from tos_runtime.riskstate.close_bound import CloseBoundRefusal
from tos_runtime.riskstate.position import EvidencePositionReader, PositionObservation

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
    exit_fills,
    position_reader,
    use_position_guarded_strategy,
)

pytestmark = pytest.mark.usefixtures("_hermetic_network_guard", "_hermetic_write_guard")

_LOCKED = "database is locked"

_SCOPE_READ_FAILED = CloseBoundRefusal.SCOPE_READ_FAILED.value

#: 주입 지점 이름 → (그 봉에 관측되는 사유, 옆 칸의 한도 거부 사유).
_PROJECTION = "projection-scope-read"
_EVIDENCE_FOLD = "evidence-position-fold"

_OBSERVED: dict[str, tuple[PositionContextReason, str | None]] = {
    _PROJECTION: (PositionContextReason.BOUND_REFUSED, _SCOPE_READ_FAILED),
    _EVIDENCE_FOLD: (PositionContextReason.STORE_READ_FAILED, None),
}


class _ProjectionWhoseScopeReadCanFail(ReservationProjectionReader):
    """실제 투영 리더에 전부 위임하되, 무장된 횟수만큼 ``scope_reservations`` 가 sqlite 오류를 낸다."""

    def __init__(self, inner: SqliteReservationProjectionReader) -> None:
        self._inner = inner
        self._failures = 0

    def arm_one_failure(self) -> None:
        self._failures += 1

    def reservation_state(self, reservation_id: str) -> CapacityState | None:
        return self._inner.reservation_state(reservation_id)

    def reservation_last_seq(self, reservation_id: str) -> int | None:
        return self._inner.reservation_last_seq(reservation_id)

    def all_reservations(self) -> Mapping[str, CapacityState]:
        return self._inner.all_reservations()

    def reservation_committed_vector(
        self, reservation_id: str
    ) -> CapacityVector | None:
        return self._inner.reservation_committed_vector(reservation_id)

    def scope_reservations(self, key: InstrumentKey) -> tuple[ScopeReservation, ...]:
        if self._failures > 0:
            self._failures -= 1
            # SAFETY: 던지는 것은 sqlite 오류여야 한다 — 우리 코드의 TypeError 를 여기서 던지게 하면 실제 런타임이 잡지 않고 틱을 터뜨리는 결함을 「포지션 모름」 으로 고정해 버린다
            raise sqlite3.OperationalError(_LOCKED)
        return self._inner.scope_reservations(key)


def _position_fold_class_that_can_fail(failures: list[int]) -> type:
    """``EvidencePositionReader`` 의 ``observe`` 만 무장된 횟수만큼 sqlite 오류로 실패시키는 하위 클래스."""

    class _FoldWhoseReadCanFail(EvidencePositionReader):
        def observe(self) -> PositionObservation:
            if failures[0] > 0:
                failures[0] -= 1
                # SAFETY: 위와 같은 이유로 sqlite 오류만 던진다
                raise sqlite3.OperationalError(_LOCKED)
            return super().observe()

    return _FoldWhoseReadCanFail


class _Armed:
    """한 봉만 저장소 읽기가 실패하도록 무장하는 손잡이 — 주입 지점마다 하나다."""

    def __init__(
        self,
        where: str,
        projection: _ProjectionWhoseScopeReadCanFail,
        fold_failures: list[int],
    ) -> None:
        self._where = where
        self._projection = projection
        self._fold_failures = fold_failures

    def arm_one_failure(self) -> None:
        if self._where == _PROJECTION:
            self._projection.arm_one_failure()
        else:
            self._fold_failures[0] += 1


def _boot_with_a_failing_store(
    where: str,
    config_dir: Path,
    data_dir: Path,
    custody_root: Path,
    server: FakeKisServer,
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[faults._Tenant, list[PositionContext | AbsentPositionContext], _Armed]:
    """포지션 가드 전략으로 부팅하고, ``where`` 지점이 한 봉만 실패하도록 무장할 수 있게 한다."""
    use_position_guarded_strategy(monkeypatch)
    tenant = faults._boot_tenant(
        config_dir, data_dir, custody_root, server, monkeypatch
    )
    projection = _ProjectionWhoseScopeReadCanFail(
        SqliteReservationProjectionReader(tenant.runtime.rcl_log)
    )
    fold_failures = [0]
    # SAFETY: 이름 바꿔치기는 이 투영기를 만드는 동안만이다 — 위험 상태 서비스는 이미 부팅 때 실제 클래스로 지어졌고, 패치를 테스트 내내 열어 두면 그쪽이 다시 지어질 때 우리 결함을 물려받는다
    with monkeypatch.context() as patched:
        patched.setattr(
            _riskstate_wiring,
            "EvidencePositionReader",
            _position_fold_class_that_can_fail(fold_failures),
        )
        reader = position_reader(tenant, projection=projection)
    readings = carry_position_context(monkeypatch, reader)
    return tenant, readings, _Armed(where, projection, fold_failures)


@pytest.mark.parametrize("where", sorted(_OBSERVED))
def test_a_store_read_failure_leaves_a_held_position_with_no_exit_evaluation(
    where: str,
    config_dir_with_risk_state: Path,
    data_dir: Path,
    custody_root: Path,
    monkeypatch: pytest.MonkeyPatch,
    server: FakeKisServer,
) -> None:
    """지금의 동작을 고정한다 — 바꾸려면 등급 A: 저장소 읽기가 실패한 봉에서는 손절도 평가되지 않는다."""
    reason, bound_refusal = _OBSERVED[where]
    tenant, readings, armed = _boot_with_a_failing_store(
        where, config_dir_with_risk_state, data_dir, custody_root, server, monkeypatch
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
        armed.arm_one_failure()
        decisions = len(decision_kinds(tenant))
        unreadable = drive_one_bar(tenant, seq=2, close=_STOP_LOSS_CLOSE)
        assert_the_namespace_was_absent(readings, reason, bound_refusal=bound_refusal)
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


@pytest.mark.parametrize("where", sorted(_OBSERVED))
def test_a_store_read_failure_refuses_new_risk_on_a_bar_that_would_enter(
    where: str,
    config_dir_with_risk_state: Path,
    data_dir: Path,
    custody_root: Path,
    monkeypatch: pytest.MonkeyPatch,
    server: FakeKisServer,
) -> None:
    """같은 봉의 다른 면: 진입의 비가격 비교가 전부 참이어도 저장소를 못 읽으면 제안되지 않는다."""
    reason, bound_refusal = _OBSERVED[where]
    tenant, readings, armed = _boot_with_a_failing_store(
        where, config_dir_with_risk_state, data_dir, custody_root, server, monkeypatch
    )
    try:
        tenant.broker_holds(Decimal(0))
        posts = tenant.order_posts()
        assert posts == 0, "nothing may have been sent before the first bar"

        armed.arm_one_failure()
        decisions = len(decision_kinds(tenant))
        unreadable = drive_one_bar(tenant, seq=1)
        assert_the_namespace_was_absent(readings, reason, bound_refusal=bound_refusal)
        assert_the_bar_proposed_nothing(
            tenant, unreadable, posts_before=posts, decisions_before=decisions
        )
        assert faults._reservation_states(tenant) == {}, faults._diagnose(tenant)

        tenant.next_bar()
        assert tenant.open_fills(seq=2) > 0
        assert tenant.order_posts() == posts + 1
    finally:
        _close(tenant.runtime)
