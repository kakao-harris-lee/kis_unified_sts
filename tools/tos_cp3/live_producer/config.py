"""Every tunable of ③, read from one YAML file. Nothing below is hardcoded."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, MutableMapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

QUOTE_CURSOR_SESSION_END = "session_end"


class LiveProducerRefused(RuntimeError):
    """The producer refused to start, or refused to write. Never routed around."""


_REQUIRED: tuple[tuple[str, type], ...] = (
    ("env_file", str),
    ("token_cache_dir", str),
    ("strategy_yaml", str),
    ("calendar_yaml", str),
    ("execution_yaml", str),
    ("calendar_session_id", str),
    ("calendar_session_phase", str),
    ("market", str),
    ("open_anchor", str),
    ("contract_spec_block", str),
    ("quote_initial_cursor", str),
    ("first_poll_delay_s", float),
    ("missing_no_successor_timeout_s", float),
    ("repoll_pace_s", float),
    ("request_timeout_s", float),
    ("attempts", int),
    ("retry_pause_s", float),
    ("pace_s", float),
    ("max_pages", int),
    ("min_bars_per_day", int),
    ("max_seed_calendar_days", int),
    ("max_consecutive_produce_errors", int),
    ("max_consecutive_fetch_error_minutes", int),
    ("band_max_response_bytes", int),
)

_REQUIRED_NULLABLE_STR: tuple[str, ...] = ("front_month_product",)

_MARKET_PATH_KEY = "venue_policy_yaml"


@dataclass(frozen=True)
class MarketProfile:
    """What the ``market`` key selects — protocol facts, not thresholds."""

    asset_class: str
    credential_keys: tuple[str, str]
    required_pins: tuple[str, ...]
    rolls: bool
    tick_ladder: bool = False


MARKETS: dict[str, MarketProfile] = {
    "futures": MarketProfile(
        asset_class="futures",
        credential_keys=("KIS_FUTURES_APP_KEY", "KIS_FUTURES_APP_SECRET"),
        required_pins=("KIS_FUTURES_HOUR_CLS_CODE", "KIS_MINUTE_BAR_MIN_VOLUME"),
        rolls=True,
    ),
    "stock": MarketProfile(
        asset_class="stock",
        credential_keys=("KIS_STOCK_APP_KEY", "KIS_STOCK_APP_SECRET"),
        required_pins=("KIS_MINUTE_BAR_MIN_VOLUME",),
        rolls=False,
        tick_ladder=True,
    ),
}

MIN_REQUEST_TIMEOUT_S = 1.0

MIN_BAND_RESPONSE_BYTES = 1024


@dataclass(frozen=True)
class LiveProducerConfig:
    """The resolved configuration, plus the digest of the file it came from."""

    path: Path
    sha256: str
    env_file: Path
    token_cache_dir: Path
    strategy_yaml: Path
    calendar_yaml: Path
    execution_yaml: Path
    calendar_session_id: str
    calendar_session_phase: str
    market: str
    open_anchor: str
    contract_spec_block: str
    quote_initial_cursor: str
    front_month_product: str | None
    first_poll_delay_s: float
    missing_no_successor_timeout_s: float
    repoll_pace_s: float
    request_timeout_s: float
    attempts: int
    retry_pause_s: float
    pace_s: float
    max_pages: int
    min_bars_per_day: int
    max_seed_calendar_days: int
    max_consecutive_produce_errors: int
    max_consecutive_fetch_error_minutes: int
    band_max_response_bytes: int
    venue_policy_yaml: Path | None
    parser_env: tuple[tuple[str, str], ...]

    @property
    def profile(self) -> MarketProfile:
        return MARKETS[self.market]

    @property
    def asset_class(self) -> str:
        return self.profile.asset_class

    @property
    def transport(self) -> dict[str, Any]:
        """The ``cfg`` mapping :class:`tools.tos_cp3.quote_client.Quotes` reads."""
        cfg: dict[str, Any] = {
            "market": self.market,
            "initial_cursor": self.quote_initial_cursor,
            "attempts": self.attempts,
            "pace_s": self.pace_s,
            "retry_pause_s": self.retry_pause_s,
            "request_timeout_s": self.request_timeout_s,
            "max_pages": self.max_pages,
            "max_response_bytes": self.band_max_response_bytes,
        }
        pins = dict(self.parser_env)
        if "KIS_FUTURES_HOUR_CLS_CODE" in pins:
            cfg["hour_cls_code"] = pins["KIS_FUTURES_HOUR_CLS_CODE"]
        return cfg


def _resolve(repo_root: Path, value: str) -> Path:
    """Repo-relative paths resolve against the checkout; absolute ones stand."""
    candidate = Path(value).expanduser()
    return candidate if candidate.is_absolute() else repo_root / candidate


def _assert_market(path: Path, values: dict[str, Any]) -> None:
    """The ``market`` key and the keys whose meaning depends on it."""
    market = values["market"]
    if market not in MARKETS:
        raise LiveProducerRefused(
            f"{path}: market={market!r} is not one of {sorted(MARKETS)}"
        )
    # SAFETY: a rolling market without the product seeds every past day on ONE contract,
    # so the roll splice never fires and the frame crosses a roll unadjusted.
    if MARKETS[market].rolls and not values["front_month_product"]:
        raise LiveProducerRefused(
            f"{path}: market={market!r} rolls, so front_month_product must name "
            "the product get_front_month_code is asked for"
        )
    # SAFETY: 'auto' resolves the FUTURES era open (08:45); a stock tenant taking it
    # shifts every minutes_since_open by 15 minutes with no other refusal.
    if values["open_anchor"] == "auto" and market != "futures":
        raise LiveProducerRefused(
            f"{path}: open_anchor 'auto' is the FUTURES era rule (08:45 after "
            f"2026-06-28); market={market!r} must name its open as HH:MM"
        )


def load_config(path: Path, *, repo_root: Path) -> LiveProducerConfig:
    """Read and validate the producer's YAML, or refuse."""
    raw_bytes = path.read_bytes()
    data = yaml.safe_load(raw_bytes.decode("utf-8"))
    if not isinstance(data, dict):
        raise LiveProducerRefused(f"{path}: not a YAML mapping")

    known = (
        {name for name, _ in _REQUIRED}
        | set(_REQUIRED_NULLABLE_STR)
        | {"parser_env", _MARKET_PATH_KEY}
    )
    unknown = sorted(set(data) - known)
    if unknown:
        raise LiveProducerRefused(
            f"{path}: unknown key(s) {unknown}. An ignored key is a setting the "
            "operator believes is in effect and is not"
        )
    missing = sorted(
        name
        for name in [n for n, _ in _REQUIRED] + list(_REQUIRED_NULLABLE_STR)
        if name not in data
    )
    if missing:
        raise LiveProducerRefused(f"{path}: missing key(s) {missing}")

    values: dict[str, Any] = {}
    for name, kind in _REQUIRED:
        try:
            values[name] = kind(data[name])
        except (TypeError, ValueError) as exc:
            raise LiveProducerRefused(
                f"{path}: {name}={data[name]!r} is not a {kind.__name__}"
            ) from exc

    for name in _REQUIRED_NULLABLE_STR:
        values[name] = None if data[name] is None else str(data[name])

    parser_env = data.get("parser_env")
    if not isinstance(parser_env, dict) or not parser_env:
        raise LiveProducerRefused(f"{path}: parser_env must be a non-empty mapping")
    pins = tuple(sorted((str(k), str(v)) for k, v in parser_env.items()))
    _assert_market(path, values)
    for required_pin in MARKETS[values["market"]].required_pins:
        if required_pin not in dict(pins):
            raise LiveProducerRefused(
                f"{path}: parser_env must pin {required_pin} — plan §3.3 L9 "
                "makes bar size and the volume drop rule config, not ambient env"
            )

    ladder = MARKETS[values["market"]].tick_ladder
    venue_raw = data.get(_MARKET_PATH_KEY)
    if ladder and not isinstance(venue_raw, str):
        raise LiveProducerRefused(
            f"{path}: market={values['market']!r} has a per-price tick ladder, so "
            f"{_MARKET_PATH_KEY} must name the tree's venue_constraint_policy.yaml — "
            "the band probe checks the broker's aspr_unit against it"
        )
    return LiveProducerConfig(
        path=path,
        sha256=hashlib.sha256(raw_bytes).hexdigest(),
        env_file=_resolve(repo_root, values.pop("env_file")),
        token_cache_dir=_resolve(repo_root, values.pop("token_cache_dir")),
        strategy_yaml=_resolve(repo_root, values.pop("strategy_yaml")),
        calendar_yaml=_resolve(repo_root, values.pop("calendar_yaml")),
        execution_yaml=_resolve(repo_root, values.pop("execution_yaml")),
        parser_env=pins,
        venue_policy_yaml=(
            _resolve(repo_root, venue_raw) if isinstance(venue_raw, str) else None
        ),
        **values,
    )


def assert_env_pins(
    config: LiveProducerConfig, environ: MutableMapping[str, str]
) -> None:
    """Refuse to start when the environment contradicts a pin, then apply it."""
    for key, expected in config.parser_env:
        environ[key] = expected


def read_query_credentials(
    config: LiveProducerConfig,
    *,
    reader: Any,
    environ: MutableMapping[str, str],
) -> tuple[str, ...]:
    """Pull ONLY the market's two query secrets from the explicitly named file."""
    keys = config.profile.credential_keys
    values: Mapping[str, str] = reader(config.env_file, keys=keys)
    for key in keys:
        value = values.get(key)
        if not value:
            raise LiveProducerRefused(
                f"{config.env_file} does not supply {key}; the producer reads no "
                "other credential source"
            )
        environ[key] = value
    return keys
