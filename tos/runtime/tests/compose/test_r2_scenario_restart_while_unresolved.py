"""전송이 미해결인 채로 내려갔다 같은 디렉터리로 다시 부팅 — R2.2 시나리오 4 를 관측한 대로 고정한다."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest
from tos.engine.vocabulary import EgressKnowledge
from tos.rcl import CapacityState
from tos_runtime.calendar.ports import FixedWallClockReference
from tos_runtime.compose._transport_wiring import TransportKind
from tos_runtime.compose.root import compose_paper_runtime
from tos_runtime.posttrade.uncertain_send import (
    BOUND,
    NEVER_ACCEPTED,
    UNCERTAIN_SEND_RECONCILED_KIND,
)
from tos_runtime.posttrade.unsent_release import NEVER_ACCEPTED_CAUSE
from tos_runtime.riskstate.service import RiskStateService

from ..transport.kis_mock._fake_kis_server import FakeKisServer
from . import _fixtures as fx
from . import test_kis_mock_close_risk_e2e as riskfx
from . import test_mock_fault_scenarios as faults
from .test_kis_mock_fill_finality_e2e import _close, _rows
from .test_r2_exit_blocked_while_unresolved import (
    _assert_entry_blocked_at_the_ledger,
    _assert_exit_stopped_at_the_risk_stage,
    _assert_still_unresolved,
    _entry_attempt,
    _exit_attempt,
    _hold_the_empty_read_open,
)

pytestmark = pytest.mark.usefixtures("_hermetic_network_guard", "_hermetic_write_guard")

_DISCARD_KIND = "RESERVATION_DISCARDED_UNSENT"


def _reboot(tenant: faults._Tenant, data_dir: Path) -> faults._Tenant:
    """같은 설정 · 데이터 · 커스터디 디렉터리로 다시 부팅한다 — 브로커 대역과 시계는 그대로 쓴다."""
    _close(tenant.runtime)
    runtime = compose_paper_runtime(
        tenant.config_dir,
        data_dir,
        tenant.custody_root,
        riskfx._ENVIRONMENT_LABEL,
        construction=fx.construction_config(),
        aggregate_risk_inputs_provider=None,
        action_flow_inputs_provider=None,
        transport_kind=TransportKind.KIS_MOCK,
        monotonic_source=tenant.clock,
        wall_clock=FixedWallClockReference(fx.DEFAULT_WALL_CLOCK_UNIX_MS),
    )
    assert type(runtime.risk_state) is RiskStateService
    assert runtime.recovery is not None and runtime.recovery.ready is True
    assert runtime.session_facts is not None
    assert runtime.session_facts.trading_date_now(fx.INSTRUMENT_CLASS) == tenant.date
    published, _bridge = riskfx._capture_published(runtime.fill_observer)
    tenant.runtime = runtime
    tenant.published = published
    return tenant


def test_a_reboot_over_an_unresolved_send_resends_nothing_and_stays_blocked(
    config_dir_with_risk_state: Path,
    data_dir: Path,
    custody_root: Path,
    monkeypatch: pytest.MonkeyPatch,
    server: FakeKisServer,
) -> None:
    """지금의 동작을 고정한다 — 바꾸려면 등급 A: 미해결을 들고 다시 부팅해도 재전송은 없고 청산도 풀리지 않는다."""
    # SAFETY: 이 관측은 settle 창을 넓힌 조건의 것이다 — 출하값에서는 「주문조회 비어 있음 + 잔고는 보유」 가 빈 조회 2회 뒤 NEVER_ACCEPTED 로 닫혀 다른 상태가 되고(같은 파일의 두 번째 테스트가 그 결말을 잰다), 무기한 미해결은 조회 실패 · AMBIGUOUS 같은 경우뿐이다
    _hold_the_empty_read_open(monkeypatch)
    tenant = faults._boot_tenant(
        config_dir_with_risk_state, data_dir, custody_root, server, monkeypatch
    )
    try:
        quantity, odno = faults._open_that_times_out(tenant, seq=1)
        posts = tenant.order_posts()
        # SAFETY: 잔고는 그 체결을 보여주고 주문조회는 아직 그 주문을 싣지 않은 구간에서 내려간다 — 재부팅이 이 조합을 「없던 일」 로 읽으면 브로커에 있는 포지션 위에 두 번째 주문이 나간다
        tenant.broker_holds(quantity)
        faults._assert_quarantined_unknown(tenant, transport_kind="TIMEOUT")

        before = tenant.runtime.core.ledger.outstanding(fx.instrument_key())
        assert before is not None and before.attempt_id is not None
        attempt_id = before.attempt_id

        tenant = _reboot(tenant, data_dir)

        after = tenant.runtime.core.ledger.outstanding(fx.instrument_key())
        assert after is not None, faults._diagnose(tenant)
        assert after.attempt_id == attempt_id, (after.attempt_id, attempt_id)
        assert after.capacity_state is CapacityState.QUARANTINED_UNKNOWN
        assert after.knowledge is EgressKnowledge.UNKNOWN
        assert tenant.order_posts() == posts, "the reboot re-sent the unresolved order"
        assert _rows(tenant.runtime, _DISCARD_KIND) == [], faults._diagnose(tenant)
        assert set(faults._reservation_states(tenant).values()) == {
            CapacityState.COMMITTED_UNBOUND
        }, faults._diagnose(tenant)

        publishes = len(tenant.published)
        blocked_exit = _exit_attempt(tenant, seq=2, held=quantity)
        _assert_exit_stopped_at_the_risk_stage(tenant, blocked_exit, posts_before=posts)
        assert len(tenant.published) == publishes, faults._diagnose(tenant)
        _assert_still_unresolved(tenant)

        blocked_entry = _entry_attempt(tenant, seq=3)
        _assert_entry_blocked_at_the_ledger(tenant, blocked_entry, posts_before=posts)
        assert tenant.order_posts() == posts

        # 풀리는 조건: 브로커 이력이 그 주문을 싣는 순간 미해결이 확정되고, 그 뒤 청산이 나간다.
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
        assert set(faults._reservation_states(tenant).values()) == {
            CapacityState.RELEASED
        }, faults._diagnose(tenant)
    finally:
        _close(tenant.runtime)


def test_a_reboot_over_an_unresolved_send_the_broker_never_took_releases_it_once(
    config_dir_with_risk_state: Path,
    data_dir: Path,
    custody_root: Path,
    monkeypatch: pytest.MonkeyPatch,
    server: FakeKisServer,
) -> None:
    """같은 재부팅의 다른 결말을 고정한다: 브로커가 받지 않은 전송은 한 번만 풀리고 거래가 돌아온다."""
    tenant = faults._boot_tenant(
        config_dir_with_risk_state, data_dir, custody_root, server, monkeypatch
    )
    try:
        faults._open_that_answers_500(tenant, seq=1)
        posts = tenant.order_posts()
        tenant.broker_holds(Decimal(0))
        faults._assert_quarantined_unknown(tenant, transport_kind="UNKNOWN")

        tenant = _reboot(tenant, data_dir)
        assert tenant.order_posts() == posts, "the reboot re-sent the unresolved order"
        assert (
            tenant.runtime.core.ledger.outstanding(fx.instrument_key()) is not None
        ), "the reboot alone does not release an unresolved send"

        # 미해결은 재부팅이 아니라 브로커 이력에 대한 조정이 푼다 — 그 조정은 재부팅 뒤 새로 돈다.
        tenant.next_bar()
        faults._reconciled(tenant, NEVER_ACCEPTED)
        faults._assert_recovers_to_trading(tenant, first_seq=2)
        discards = _rows(tenant.runtime, _DISCARD_KIND)
        assert [row["reason"] for row in discards] == [NEVER_ACCEPTED_CAUSE], discards
    finally:
        _close(tenant.runtime)
