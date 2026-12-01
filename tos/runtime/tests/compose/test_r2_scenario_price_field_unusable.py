"""가격 필드를 쓸 수 없는 봉 — R2.2 시나리오 1 의 동작을 관측한 대로 고정한다.

이 파일은 출하 트리에서 포지션 가드 규칙만 옮긴 축소 전략으로 부팅한 tenant 를 만든다 —
시나리오 2(저장소 읽기 실패)가 같은 틀을 import 해서 쓴다.
"""

from __future__ import annotations

from collections.abc import Callable
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
import yaml
from tos.dsl import (
    POSITION_NAMESPACE,
    NoActionOutcome,
    PositionContext,
    PositionSide,
)
from tos.engine import DecisionTickPayload, EngineEvent, EventKind
from tos.rcl import CapacityState
from tos_runtime.compose._marketfeed_wiring import MARKETFEED_CONFIG_NAME
from tos_runtime.compose._riskstate_wiring import build_position_context_reader
from tos_runtime.marketfeed.ports import AbsentPositionContext, PositionContextReason
from tos_runtime.rcl.projection import (
    ReservationProjectionReader,
    SqliteReservationProjectionReader,
)
from tos_runtime.riskstate.close_bound import (
    DurableEntryCloseBoundReader,
    EntryCloseBound,
)
from tos_runtime.riskstate.position_context import (
    ENTRY_PRICE_BASIS_ORDER,
    EvidencePositionContextReader,
)

from ..transport.kis_mock._fake_kis_server import FakeKisServer
from . import _fixtures as fx
from . import test_kis_mock_close_risk_e2e as riskfx
from . import test_marketfeed_wiring as mfw
from . import test_mock_fault_scenarios as faults
from .test_kis_mock_fill_finality_e2e import _close, _rows

pytestmark = pytest.mark.usefixtures("_hermetic_network_guard", "_hermetic_write_guard")

#: 손절 임계값(bp)과 그 임계값을 넘기는 봉 가격. 진입가는 ``fx.CROSSING_CLOSE`` 다.
_STOP_LOSS_BP = -50
_STOP_LOSS_CLOSE = 4_476_000
_STOP_LOSS_BP_AT_THAT_CLOSE = -51

#: 봉 하나를 1 로 센다 — ``fx.crossing_event`` 의 ``as_of`` 가 봉 번호 그대로이기 때문이다.
_BAR_INTERVAL_MS = 1

#: 가격 필드가 정수가 아닌 봉. 문자열은 ``admitted_shape_price_from_view`` 가 거부하는 모양이다.
_UNUSABLE_CLOSE = str(_STOP_LOSS_CLOSE)

_DECISION_KIND = "DECISION_OUTCOME_EMITTED"

_HOLD_RATIONALE = "neither the entry guard nor the stop fired — hold, no proposal"


def enable_position_context(config_dir: Path) -> None:
    """이 트리가 포지션 값을 켠다고 선언한다 — 켜지 않으면 부팅이 포지션 참조를 거부한다.

    ``marketfeed.yaml`` 이 있으면 부팅이 그 문서 전체와 ``critical_input_policy.yaml`` 을
    요구하므로, 이 스위트는 marketfeed 틀의 기존 작성자들로 완전한 문서를 쓴다. 봉은
    여기서도 ``fx.crossing_event`` 로 몰기 때문에 일지(journal)는 비워 둔다.
    """
    journal_path = config_dir.parent / "r2-scenario-journal.jsonl"
    mfw._write_journal(journal_path, [])
    mfw._write_critical_input_policy(config_dir)
    mfw._write_marketfeed_config(
        config_dir, journal_path=journal_path, instruments=(fx.INSTRUMENT,)
    )
    path = config_dir / MARKETFEED_CONFIG_NAME
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    raw["position_context"] = {"enabled": True, "bar_interval_ms": _BAR_INTERVAL_MS}
    path.write_text(yaml.safe_dump(raw, sort_keys=False), encoding="utf-8")


def _position_guarded_mapping() -> dict[str, object]:
    """출하 트리에서 **포지션 가드 규칙만 옮긴 축소 모양** — 진입 ``side EQ FLAT``, 손절 ``side EQ LONG``.

    출하 트리(``config/tos_runtime/cp3-setup-d-stock-000660/strategies/``)의 R1 · R5 · R6 만
    닮았고, 그 트리의 나머지 규칙은 여기 없다.
    """
    return {
        "dsl_version": "dsl-compose-position",
        "config_binding_version": "cfg-bind-compose-position",
        "policy": {
            "rules": [
                {
                    "all_of": [
                        {
                            "left": {"ref": ["capsule", POSITION_NAMESPACE, "side"]},
                            "op": "EQ",
                            "right": {"const": PositionSide.FLAT.value},
                        },
                        # SAFETY: 진입의 두 번째 비교는 price_field_key("close")가 아닌 두 필드다 — close 를 읽으면 「가격 필드를 쓸 수 없는 봉」 에서 그 비교 자신이 거짓이 되어, 진입이 멈춘 원인이 포지션 가드인지 가격 비교인지 테스트가 가리지 못한다
                        {
                            "left": {
                                "ref": ["capsule", fx.VALUE_NAMESPACE, "lower_band"]
                            },
                            "op": "LT",
                            "right": {
                                "ref": ["capsule", fx.VALUE_NAMESPACE, "upper_band"]
                            },
                        },
                    ],
                    "decision": {
                        "kind": "ACTION",
                        "rationale": "R1-ENTRY: proven flat and the band is ordered",
                        "target": {
                            "kind": "ACTION",
                            "account": fx.ACCOUNT,
                            "instrument": fx.INSTRUMENT,
                            "direction": "LONG",
                            "position_effect": "OPEN",
                            "quantity_basis": "RISK",
                            "edge_or_confidence": "r2-scenario-position",
                            "rationale": "R1-ENTRY: open a new long",
                        },
                    },
                },
                {
                    "all_of": [
                        {
                            "left": {"ref": ["capsule", POSITION_NAMESPACE, "side"]},
                            "op": "EQ",
                            "right": {"const": PositionSide.LONG.value},
                        },
                        {
                            "left": {
                                "ref": ["capsule", POSITION_NAMESPACE, "unrealized_bp"]
                            },
                            "op": "LE",
                            "right": {"const": _STOP_LOSS_BP},
                        },
                    ],
                    # SAFETY: 이 스위트가 고정하는 것은 포지션을 읽는 청산(손절 · 목표)이 평가되지 않는다는 것뿐이다 — 출하 트리의 R2-EXIT-VWAP-REVERTED · R3-EXIT-EOD 는 포지션 참조가 없어 포지션 값이 없는 봉에서도 그대로 평가된다. 그 둘은 `kind: FLAT`(보유 증명으로 수량을 정함)이고 여기 손절은 `kind: ACTION`(RISK 수량)이라 전송 경로의 수량 유래도 다르다
                    "decision": {
                        "kind": "ACTION",
                        "rationale": "R5-EXIT-STOP-LOSS: the proven long reached its stop",
                        "target": {
                            "kind": "ACTION",
                            "account": fx.ACCOUNT,
                            "instrument": fx.INSTRUMENT,
                            "direction": "SHORT",
                            "position_effect": "CLOSE",
                            "quantity_basis": "RISK",
                            "edge_or_confidence": "r2-scenario-position",
                            "rationale": "R5-EXIT-STOP-LOSS: close the long at its stop",
                        },
                    },
                },
            ],
            "default": {"kind": "NO_ACTION", "rationale": _HOLD_RATIONALE},
        },
    }


def use_position_guarded_strategy(monkeypatch: pytest.MonkeyPatch) -> None:
    """``faults._boot_tenant`` 이 쓰는 전략을 포지션 가드가 있는 것으로 갈아 끼운다."""

    def write(config_dir: Path, inner: pytest.MonkeyPatch) -> None:
        inner.setattr(fx, "band_reversion_strategy_mapping", _position_guarded_mapping)
        fx.write_band_strategy_file(config_dir)
        enable_position_context(config_dir)

    monkeypatch.setattr(riskfx, "_write_close_strategy", write)


def durable_close_bound_reader(
    tenant: faults._Tenant,
    *,
    projection: ReservationProjectionReader | None = None,
) -> Callable[[], EntryCloseBound]:
    """그 tenant 의 RCL 로그와 증거에서 진입 청산 한도를 읽는 실제 리더."""
    construction = fx.construction_config()
    return DurableEntryCloseBoundReader(
        rcl_log=tenant.runtime.rcl_log,
        evidence_store=tenant.runtime.evidence_store,
        projection=(
            SqliteReservationProjectionReader(tenant.runtime.rcl_log)
            if projection is None
            else projection
        ),
        account=construction.account,
        instrument=construction.instrument,
    ).read


def position_reader(
    tenant: faults._Tenant,
    *,
    projection: ReservationProjectionReader | None = None,
) -> EvidencePositionContextReader:
    """그 tenant 의 실제 내구 저장소 위에 선 포지션 투영기 — 라이브의 marketfeed 가 쓰는 그것."""
    construction = fx.construction_config()
    price_field_key = construction.price_field_key
    assert price_field_key is not None
    resolved: ReservationProjectionReader = (
        SqliteReservationProjectionReader(tenant.runtime.rcl_log)
        if projection is None
        else projection
    )
    return build_position_context_reader(
        config_dir=tenant.config_dir,
        scheme=fx.SCHEME,
        construction=construction,
        evidence_store=tenant.runtime.evidence_store,
        inbox=tenant.runtime.inbox,
        projection=resolved,
        # SAFETY: 한도 리더도 같은 투영 객체를 쓴다 — 투영 읽기가 실패하는 봉을 만들 때 두 자리가 서로 다른 객체를 보면 그 봉의 사유가 운영의 그것과 달라진다
        close_bound_reader=durable_close_bound_reader(tenant, projection=resolved),
        price_field_key=price_field_key,
        bar_interval_ms=_BAR_INTERVAL_MS,
    )


def carry_position_context(
    monkeypatch: pytest.MonkeyPatch,
    reader: EvidencePositionContextReader,
) -> list[PositionContext | AbsentPositionContext]:
    """봉마다 그 투영을 payload 에 싣는다 — 라이브의 ``_with_position_context`` 와 같은 순서."""
    original = fx.crossing_event
    readings: list[PositionContext | AbsentPositionContext] = []

    def with_context(*, seq: int = 1, close: Any = fx.CROSSING_CLOSE) -> EngineEvent:
        base = original(seq=seq, close=close)
        payload = base.decision_tick
        assert payload is not None
        reading = reader.read(payload.value_view)
        readings.append(reading)
        if isinstance(reading, AbsentPositionContext):
            return base
        # SAFETY: 새 payload 를 만든다 — model_copy(update=…) 는 검증을 건너뛰어, 자기 내용을 묶지 않는 digest 가 inbox 에 들어가고 다음 부팅이 그것을 커널이 투영한 값처럼 믿게 된다
        return EngineEvent(
            kind=EventKind.DECISION_TICK,
            decision_tick=DecisionTickPayload(
                instrument_key=payload.instrument_key,
                capsule=payload.capsule,
                time=payload.time,
                reference=payload.reference,
                value_view=payload.value_view,
                position_context=reading,
            ),
        )

    monkeypatch.setattr(fx, "crossing_event", with_context)
    return readings


def boot_position_tenant(
    config_dir: Path,
    data_dir: Path,
    custody_root: Path,
    server: FakeKisServer,
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[faults._Tenant, list[PositionContext | AbsentPositionContext]]:
    """포지션 가드 전략으로 부팅한 tenant 와, 봉마다 실제로 투영된 값의 기록."""
    use_position_guarded_strategy(monkeypatch)
    tenant = faults._boot_tenant(
        config_dir, data_dir, custody_root, server, monkeypatch
    )
    readings = carry_position_context(monkeypatch, position_reader(tenant))
    return tenant, readings


def decision_kinds(tenant: faults._Tenant) -> list[str]:
    return [row["outcome_type"] for row in _rows(tenant.runtime, _DECISION_KIND)]


def assert_the_namespace_was_absent(
    readings: list[PositionContext | AbsentPositionContext],
    reason: PositionContextReason,
    *,
    bound_refusal: str | None = None,
) -> AbsentPositionContext:
    """그 봉의 포지션 값이 없었고, 사유(그리고 한도 거부 사유)가 그대로였음을 단언한다."""
    absent = readings[-1]
    assert isinstance(absent, AbsentPositionContext), absent
    assert absent.reason is reason, absent
    assert absent.bound_refusal == bound_refusal, absent
    return absent


def assert_the_bar_proposed_nothing(
    tenant: faults._Tenant, result: Any, *, posts_before: int, decisions_before: int
) -> None:
    """포지션 값이 없는 봉은 제안도 전송도 남기지 않는다 — 결정은 관망 하나다."""
    assert result.pipeline is not None, result
    assert result.pipeline.proposal is None, result.pipeline.proposal
    assert result.flow is None, result.flow
    assert tenant.order_posts() == posts_before, faults._diagnose(tenant)
    kinds = decision_kinds(tenant)
    assert len(kinds) == decisions_before + 1, kinds
    assert kinds[-1] == NoActionOutcome.__name__, kinds


def drive_one_bar(
    tenant: faults._Tenant, *, seq: int, close: Any = fx.CROSSING_CLOSE
) -> Any:
    """봉 하나를 그대로 흘린다 — 승인 파일을 쓰지 않으므로 제안이 없으면 아무 일도 없다."""
    return tenant.runtime.run_once((fx.crossing_event(seq=seq, close=close),))[0]


def exit_fills(
    tenant: faults._Tenant, *, seq: int, held: Decimal, close: int
) -> Decimal:
    """손절 봉 하나가 제안 · 승인 · 전송 · 접수 · 체결까지 가는 길(``close_fills`` 과 같은 순서)."""
    event = fx.crossing_event(seq=seq, close=close)
    odno = tenant.next_odno()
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
    assert tenant.order_posts() == posts_before + 1, faults._diagnose(tenant)
    tenant.broker_filled(odno, quantity)
    tenant.broker_holds(held - quantity)
    snapshot = tenant.release_snapshot()
    assert snapshot["read_ok"] is True, snapshot
    return quantity


def _assert_held_long(
    readings: list[PositionContext | AbsentPositionContext], *, quantity: Decimal
) -> PositionContext:
    context = readings[-1]
    assert isinstance(context, PositionContext), context
    assert context.side is PositionSide.LONG, context
    assert context.held_qty == int(quantity), context
    assert context.entry_price == fx.CROSSING_CLOSE, context
    assert context.entry_price_basis == ENTRY_PRICE_BASIS_ORDER, context
    return context


def test_an_unusable_price_field_leaves_a_held_position_with_no_exit_evaluation(
    config_dir_with_risk_state: Path,
    data_dir: Path,
    custody_root: Path,
    monkeypatch: pytest.MonkeyPatch,
    server: FakeKisServer,
) -> None:
    """지금의 동작을 고정한다 — 바꾸려면 등급 A: 가격 필드를 못 읽는 봉에서는 손절도 평가되지 않는다."""
    tenant, readings = boot_position_tenant(
        config_dir_with_risk_state, data_dir, custody_root, server, monkeypatch
    )
    try:
        opened = tenant.open_fills(seq=1)
        posts = tenant.order_posts()
        assert (
            CapacityState.POSITION_CONSUMED
            in faults._reservation_states(tenant).values()
        ), faults._diagnose(tenant)

        # SAFETY: 이 봉이 손절선 아래인데도 결정이 관망이다 — 「관망」 과 「평가 불가」 를 한 줄로 읽으면 운영자가 급락을 놓친다
        tenant.next_bar()
        decisions = len(decision_kinds(tenant))
        unusable = drive_one_bar(tenant, seq=2, close=_UNUSABLE_CLOSE)
        assert_the_namespace_was_absent(
            readings, PositionContextReason.PRICE_FIELD_UNUSABLE
        )
        assert_the_bar_proposed_nothing(
            tenant, unusable, posts_before=posts, decisions_before=decisions
        )

        # 풀리는 조건: 가격 필드가 다시 정수인 봉에서 같은 손절이 평가되고 전송된다.
        tenant.next_bar()
        assert exit_fills(tenant, seq=3, held=opened, close=_STOP_LOSS_CLOSE) == opened
        held = readings[-1]
        assert isinstance(held, PositionContext), held
        assert held.unrealized_bp == _STOP_LOSS_BP_AT_THAT_CLOSE, held
        assert tenant.order_posts() == posts + 1
        assert set(faults._reservation_states(tenant).values()) == {
            CapacityState.RELEASED
        }, faults._diagnose(tenant)
    finally:
        _close(tenant.runtime)


def test_an_unusable_price_field_refuses_new_risk_on_a_bar_that_would_enter(
    config_dir_with_risk_state: Path,
    data_dir: Path,
    custody_root: Path,
    monkeypatch: pytest.MonkeyPatch,
    server: FakeKisServer,
) -> None:
    """같은 봉의 다른 면: 진입의 가격 아닌 비교가 전부 참이어도 포지션 값이 없으면 제안되지 않는다."""
    tenant, readings = boot_position_tenant(
        config_dir_with_risk_state, data_dir, custody_root, server, monkeypatch
    )
    try:
        tenant.broker_holds(Decimal(0))
        posts = tenant.order_posts()
        assert posts == 0, "nothing may have been sent before the first bar"

        # SAFETY: 진입 규칙의 비가격 비교(lower_band LT upper_band)는 이 봉에서도 참이다 — 그래서 제안이 없는 유일한 원인이 `side EQ "FLAT"` 가드이고, 그 가드를 지우면 이 테스트가 깨진다(2026-12-02 확인)
        decisions = len(decision_kinds(tenant))
        unusable = drive_one_bar(tenant, seq=1, close=_UNUSABLE_CLOSE)
        assert_the_namespace_was_absent(
            readings, PositionContextReason.PRICE_FIELD_UNUSABLE
        )
        assert_the_bar_proposed_nothing(
            tenant, unusable, posts_before=posts, decisions_before=decisions
        )
        assert faults._reservation_states(tenant) == {}, faults._diagnose(tenant)

        tenant.next_bar()
        opened = tenant.open_fills(seq=2)
        assert tenant.order_posts() == posts + 1

        # 같은 투영기가 다음 봉에서는 보유를 낸다 — 앞 봉의 부재가 전략의 결손이 아니었음을 못박는다.
        tenant.next_bar()
        fx.crossing_event(seq=3, close=_STOP_LOSS_CLOSE)
        _assert_held_long(readings, quantity=opened)
    finally:
        _close(tenant.runtime)
