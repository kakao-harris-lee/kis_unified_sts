"""GET-only KIS 모의투자 (VTS) account / tradability facts for item 12 (PR-3a, option (a))."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import urlencode

import yaml

from tos_runtime._named_tbd import reject_named_tbd
from tos_runtime.time.sources import MonotonicSource
from tos_runtime.transport.kis_mock.account import KisAccountError, split_kis_account
from tos_runtime.transport.kis_mock.client import RawResponse, kis_fault_fields
from tos_runtime.transport.kis_mock.credential_session import KisCredentialSession
from tos_runtime.transport.kis_mock.token import (
    EvidenceRecorder,
)

__all__ = [
    "BALANCE_HOLDS_UNLEDGERED_POSITION",
    "BALANCE_QUANTITY_UNREADABLE",
    "BALANCE_RT_CD_NOT_OK",
    "BROKER_FACTS_CONFIG_NAME",
    "BROKER_FACTS_OBSERVED_KIND",
    "BrokerFactsConfig",
    "BrokerFactsConfigError",
    "BrokerFactsObservation",
    "KisMockBrokerFacts",
    "load_broker_facts_config",
]

BROKER_FACTS_CONFIG_NAME = "broker_facts.yaml"
BROKER_FACTS_OBSERVED_KIND = "BROKER_FACTS_OBSERVED"

BALANCE_HOLDS_UNLEDGERED_POSITION = "balance_holds_unledgered_position"
BALANCE_QUANTITY_UNREADABLE = "balance_quantity_unreadable"
BALANCE_RT_CD_NOT_OK = "balance_rt_cd_not_ok"

_KEYS = (
    "balance_tr_id",
    "balance_path",
    "balance_params",
    "quote_tr_id",
    "quote_path",
    "quote_market_div_code",
    "max_age_ms",
)


class BrokerFactsConfigError(Exception):
    """``broker_facts.yaml`` is missing or malformed — a boot refusal."""


@dataclass(frozen=True)
class BrokerFactsConfig:
    """``broker_facts.yaml``, validated (module docstring)."""

    balance_tr_id: str
    balance_path: str
    balance_params: tuple[tuple[str, str], ...]
    quote_tr_id: str
    quote_path: str
    quote_market_div_code: str
    max_age_ms: int


def load_broker_facts_config(path: Path) -> BrokerFactsConfig:
    """Read and validate ``broker_facts.yaml``."""
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise BrokerFactsConfigError(f"{path}: cannot be read ({exc})") from exc
    if not isinstance(raw, dict) or set(raw) != set(_KEYS):
        raise BrokerFactsConfigError(
            f"{path}: expected exactly the keys {sorted(_KEYS)}, got "
            f"{sorted(raw) if isinstance(raw, dict) else type(raw).__name__}"
        )
    strings = {k: raw[k] for k in _KEYS if k not in ("balance_params", "max_age_ms")}
    for key, value in strings.items():
        if not isinstance(value, str) or not value:
            raise BrokerFactsConfigError(f"{path}: {key} must be a non-empty string")
        reject_named_tbd(
            value, field=key, context=str(path), error_cls=BrokerFactsConfigError
        )
    if not strings["balance_tr_id"].startswith("V"):
        raise BrokerFactsConfigError(
            f"{path}: balance_tr_id {strings['balance_tr_id']!r} is not a 모의 (V-prefixed) "
            "TR — this source reads the mock account only"
        )
    for key in ("balance_path", "quote_path"):
        if not strings[key].startswith("/"):
            raise BrokerFactsConfigError(f"{path}: {key} must start with '/'")
    params = raw["balance_params"]
    if not isinstance(params, dict) or any(
        not isinstance(k, str) or not isinstance(v, str) for k, v in params.items()
    ):
        raise BrokerFactsConfigError(
            f"{path}: balance_params must map strings to strings"
        )
    for key, value in params.items():
        reject_named_tbd(
            value,
            field=f"balance_params.{key}",
            context=str(path),
            error_cls=BrokerFactsConfigError,
        )
    if {"CANO", "ACNT_PRDT_CD"} & set(params):
        raise BrokerFactsConfigError(
            f"{path}: balance_params may not carry CANO/ACNT_PRDT_CD — the account comes "
            "from the sealed instrument key, never from config"
        )
    max_age = raw["max_age_ms"]
    if not isinstance(max_age, int) or isinstance(max_age, bool) or max_age < 1:
        raise BrokerFactsConfigError(f"{path}: max_age_ms must be a positive int")
    return BrokerFactsConfig(
        balance_tr_id=strings["balance_tr_id"],
        balance_path=strings["balance_path"],
        balance_params=tuple(sorted(params.items())),
        quote_tr_id=strings["quote_tr_id"],
        quote_path=strings["quote_path"],
        quote_market_div_code=strings["quote_market_div_code"],
        max_age_ms=max_age,
    )


def _holding_quantity(value: Any) -> Decimal | None:
    """One ``output1`` row's ``hldg_qty`` as a quantity, or ``None`` when that cell is not one."""
    try:
        quantity = Decimal(str(value))
    except (ArithmeticError, ValueError):
        return None
    return quantity if quantity.is_finite() else None


class _GetClient(Protocol):
    def get_quote(
        self,
        tr_id: str,
        query: str,
        *,
        access_token: str,
        app_key: bytes,
        app_secret: bytes,
        path: str,
    ) -> RawResponse: ...


@dataclass(frozen=True)
class BrokerFactsObservation:
    """One refresh: when, and what each GET established."""

    as_of_ms: int
    account_ok: bool
    tradable: bool | None
    reason: str
    open_refusal: str | None = None


class KisMockBrokerFacts:
    """Item 12's three broker-side facts from two mock GETs (module docstring)."""

    def __init__(
        self,
        *,
        config: BrokerFactsConfig,
        client: _GetClient,
        credential_session: KisCredentialSession,
        monotonic: MonotonicSource,
        evidence_sink: EvidenceRecorder,
        account: str,
        instrument: str,
    ) -> None:
        self._config = config
        self._client = client
        self._session = credential_session
        self._monotonic = monotonic
        self._evidence = evidence_sink
        self._account = account
        self._instrument = instrument
        self._observation: BrokerFactsObservation | None = None

    def account_facts_current(
        self, *, opens_new_risk: bool, closes_position: bool = False
    ) -> bool | None:
        observation = self._current(closes_position=closes_position)
        if observation is None:
            return None
        if opens_new_risk and observation.open_refusal is not None:
            return False
        return observation.account_ok

    def tradability_facts_current(
        self, *, closes_position: bool = False
    ) -> bool | None:
        observation = self._current(closes_position=closes_position)
        if observation is None or observation.tradable is None:
            return None
        return observation.tradable

    def generation_current(self, *, closes_position: bool = False) -> bool | None:
        observation = self._current(closes_position=closes_position)
        if observation is None:
            return None
        return observation.account_ok and observation.tradable is not None

    def _current(self, *, closes_position: bool) -> BrokerFactsObservation | None:
        observation = self._observation
        if observation is None or self._expired(observation):
            observation = self.refresh()
            if closes_position and observation.reason == BALANCE_RT_CD_NOT_OK:
                # SAFETY: 청산 시도에서 브로커가 답한 잔고 거절 한 번이 그 봉의 청산을 통째로 버린다 — 12-29 10:21 005930 의 EGW00215 는 다음 신호까지 42분을 더 보유하게 했고, 그 실패가 15:15~15:18 네 봉에 겹치면 보유가 다음 거래일로 넘어간다; 두 번째 읽기가 최종이라 루프는 없다 (#1546)
                observation = self.refresh()
            if self._expired(observation):
                return None
        return observation

    def _expired(self, observation: BrokerFactsObservation) -> bool:
        return self._monotonic.now_ms() - observation.as_of_ms > self._config.max_age_ms

    def refresh(self) -> BrokerFactsObservation:
        """Two GETs now; replaces the held observation and writes one evidence row."""
        as_of_ms = self._monotonic.now_ms()
        account_ok, tradable, reason = False, None, "ok"
        open_refusal: str | None = None
        fault: dict[str, str] = {}
        try:
            token = self._session.ensure_token_string()
            account_ok, reason, open_refusal, fault = self._read_account(token)
            tradable, quote_reason = self._read_tradability(token)
            if reason == "ok":
                reason = quote_reason
        except Exception as exc:  # noqa: BLE001 - fail closed, never crash the resolver
            account_ok, tradable = False, None
            reason = type(exc).__name__
        observation = BrokerFactsObservation(
            as_of_ms=as_of_ms,
            account_ok=account_ok,
            tradable=tradable,
            reason=reason,
            open_refusal=open_refusal,
        )
        self._observation = observation
        self._evidence(
            BROKER_FACTS_OBSERVED_KIND,
            {
                "instrument": self._instrument,
                "account_ok": account_ok,
                "tradable": tradable,
                "reason": reason,
                "open_refusal": open_refusal,
                "balance_tr_id": self._config.balance_tr_id,
                "quote_tr_id": self._config.quote_tr_id,
                "as_of_ms": as_of_ms,
                **fault,
            },
        )
        return observation

    def _get(self, token: str, tr_id: str, path: str, params: dict[str, str]) -> Any:
        with self._session.app_credentials() as credentials:
            response = self._client.get_quote(
                tr_id,
                urlencode(params),
                access_token=token,
                app_key=credentials.app_key(),
                app_secret=credentials.app_secret(),
                path=path,
            )
        return response.json

    def _read_account(self, token: str) -> tuple[bool, str, str | None, dict[str, str]]:
        try:
            account = split_kis_account(self._account)
        except KisAccountError:
            return False, "account_not_kis_8_2", None, {}
        body = self._get(
            token,
            self._config.balance_tr_id,
            self._config.balance_path,
            {
                "CANO": account.cano,
                "ACNT_PRDT_CD": account.acnt_prdt_cd,
                **dict(self._config.balance_params),
            },
        )
        if not isinstance(body, dict):
            return False, "balance_malformed", None, {}
        if body.get("rt_cd") != "0":
            # SAFETY: 코드 없이는 EGW00201(호출 한도)과 다른 거절을 증거로 가를 수 없다 — 11-23 09:16:08 005930 의 SEND_REFUSED_BEFORE_TRANSPORT 가 그 경우다 (#1161)
            return (
                False,
                BALANCE_RT_CD_NOT_OK,
                None,
                kis_fault_fields(body, prefix="balance_"),
            )
        return True, "ok", self._open_refusal(body), {}

    def _open_refusal(self, body: dict[str, Any]) -> str | None:
        """Why an OPEN may not be sent against this 잔고조회 body, or ``None``."""
        # SAFETY: 원장이 모르는 보유 위에 새 위험을 더하면 청산할 수 없는 노출이 쌓인다 — 11-17~11-19 005930 세대에서 브로커 보유가 원장 진입 수량을 넘었고 그 잎은 교체됐다 (#1243)
        rows = body.get("output1")
        for row in rows if isinstance(rows, list) else ():
            if not isinstance(row, dict):
                continue
            if str(row.get("pdno") or "").strip() != self._instrument:
                continue
            quantity = _holding_quantity(row.get("hldg_qty"))
            if quantity is None:
                return BALANCE_QUANTITY_UNREADABLE
            if quantity > 0:
                return BALANCE_HOLDS_UNLEDGERED_POSITION
        return None

    def _read_tradability(self, token: str) -> tuple[bool | None, str]:
        body = self._get(
            token,
            self._config.quote_tr_id,
            self._config.quote_path,
            {
                "FID_COND_MRKT_DIV_CODE": self._config.quote_market_div_code,
                "FID_INPUT_ISCD": self._instrument,
            },
        )
        if not isinstance(body, dict) or body.get("rt_cd") != "0":
            return None, "quote_not_ok"
        output = body.get("output")
        flag = output.get("temp_stop_yn") if isinstance(output, dict) else None
        if flag == "N":
            return True, "ok"
        if flag == "Y":
            return False, "temp_stop_yn=Y"
        return None, "temp_stop_yn_unrecognized"
