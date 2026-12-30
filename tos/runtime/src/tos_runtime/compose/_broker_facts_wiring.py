"""Item 12's broker-side readers for the option (a) mock class (PR-3a, operator decision"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from tos.brokercap import mock_order_without_position_or_cash
from tos.egressgw import OrderConstructionStage

from tos_runtime.brokercap import BrokerScopesConfig
from tos_runtime.compose._attempt_arm import CLOSE_EFFECT, attempt_position_effect
from tos_runtime.compose._kis_credential_wiring import (
    KisCredentialSessionsCell,
    kis_mock_credential_session,
    kis_transport_pacing,
)
from tos_runtime.risk.ledger_stages import OPEN_EFFECT
from tos_runtime.time.sources import MonotonicSource
from tos_runtime.transport.kis_mock.broker_facts import (
    BROKER_FACTS_CONFIG_NAME,
    KisMockBrokerFacts,
    load_broker_facts_config,
)
from tos_runtime.transport.kis_mock.client import build_client
from tos_runtime.transport.kis_mock.config import KisMockTransportConfig
from tos_runtime.transport.kis_mock.credential_session import KisCredentialSessions
from tos_runtime.transport.kis_mock.token import EvidenceRecorder

__all__ = ["BrokerFactsWiring", "build_broker_facts"]

FlagReader = Callable[[], bool | None]


def _closes_position(construction_stage: OrderConstructionStage) -> bool:
    """Whether THIS attempt's arm positively CLOSES a position (no arm, or an OPEN: ``False``)."""
    return attempt_position_effect(construction_stage) == CLOSE_EFFECT


class BrokerFactsWiring:
    """The (possibly absent) mock-account source plus the readers compose hands on."""

    def __init__(self) -> None:
        self.source: KisMockBrokerFacts | None = None
        self.enabled = False

    def _pick(
        self, own: FlagReader, mock: Callable[[KisMockBrokerFacts], bool | None]
    ) -> FlagReader:
        def _read() -> bool | None:
            if not self.enabled:
                return own()
            return None if self.source is None else mock(self.source)

        return _read

    def tradability(
        self, own: FlagReader, *, construction_stage: OrderConstructionStage
    ) -> FlagReader:
        return self._pick(
            own,
            lambda facts: facts.tradability_facts_current(
                closes_position=_closes_position(construction_stage)
            ),
        )

    def account(
        self, own: FlagReader, *, construction_stage: OrderConstructionStage
    ) -> FlagReader:
        """``account_facts_current``, where an OPEN also needs a balance free of this symbol."""
        # SAFETY: 진입 여부는 이 자리에서만 알 수 있다 — 청산에도 거부를 걸면 원장이 아는 보유조차 팔 수 없다
        return self._pick(
            own,
            lambda facts: facts.account_facts_current(
                opens_new_risk=(
                    attempt_position_effect(construction_stage) == OPEN_EFFECT
                ),
                closes_position=_closes_position(construction_stage),
            ),
        )

    def generation(self, *, construction_stage: OrderConstructionStage) -> FlagReader:
        """``broker_constraint_generation_current``'s mock-class source; ``None`` otherwise"""
        # SAFETY: 세 리더가 같은 시도 안에서 «청산인가» 를 같은 식으로 알아야 한다 — 이 리더가 먼저 불리므로, 이것만 모르면 청산의 재읽기가 일어나지 않는다 (#1546)
        return self._pick(
            lambda: None,
            lambda facts: facts.generation_current(
                closes_position=_closes_position(construction_stage)
            ),
        )


def build_broker_facts(
    *,
    config_dir: Path,
    broker_scopes: BrokerScopesConfig,
    transport_config: KisMockTransportConfig | None,
    credential_sessions_cell: KisCredentialSessionsCell,
    monotonic: MonotonicSource,
    evidence_sink: EvidenceRecorder,
    account: str,
    instrument: str,
) -> BrokerFactsWiring:
    """Build the wiring (module docstring)."""
    wiring = BrokerFactsWiring()
    if transport_config is None or not mock_order_without_position_or_cash(
        broker_scopes.active_scope.capability_tuples
    ):
        return wiring
    wiring.enabled = True
    config = load_broker_facts_config(config_dir / BROKER_FACTS_CONFIG_NAME)
    client = build_client(transport_config)

    def _build(sessions: KisCredentialSessions) -> None:
        wiring.source = KisMockBrokerFacts(
            config=config,
            client=client,
            credential_session=kis_mock_credential_session(
                sessions,
                client=client,
                token_endpoint_base=transport_config.endpoint_rest_base,
                token_path=transport_config.token_path,
                token_reissue_min_interval_s=transport_config.token_reissue_min_interval_s,
                pacing=kis_transport_pacing(transport_config),
            ),
            monotonic=monotonic,
            evidence_sink=evidence_sink,
            account=account,
            instrument=instrument,
        )

    credential_sessions_cell.on_ready(_build)
    return wiring
