"""``KisMockTransportConfig`` — fail-closed boot config for the KIS MOCK stock transport"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

import yaml
from pydantic import (
    AfterValidator,
    BeforeValidator,
    Field,
    ValidationError,
    model_validator,
)

from tos_runtime.transport.endpoint import real_host_problem
from tos_runtime.transport.kis_mock.shared_pacer import (
    DEFAULT_SHARED_WINDOW_MARGIN_S,
)
from tos_runtime.venue._policy_primitives import (
    EmptyOrFilledStr,
    FilledStr,
    NonEmptyStr,
    PolicyDocumentModel,
    PositiveInt,
    render_validation_error,
)

__all__ = [
    "DEFAULT_SHARED_WINDOW_MARGIN_S",
    "DYNAMIC_FIELD_SOURCES",
    "KIS_ORDER_CASH_WIRE_FIELDS",
    "KisMockTransportConfig",
    "KisMockTransportConfigError",
    "load_kis_mock_transport_config",
]

_FORBIDDEN_TR_PREFIXES = ("T", "STTN", "CTF")

_TR_ID_PATTERN = re.compile(r"^V[A-Z]{3}\d{4}[A-Z]$")

_PAIRED_SETTINGS: tuple[tuple[str, str], ...] = (
    ("token_cache_path", "token_cache_refresh_margin_s"),
    ("shared_pacer_path", "shared_max_rps"),
    ("cancel_path", "tr_id_cancel"),
)

DYNAMIC_FIELD_SOURCES: frozenset[str] = frozenset(
    {"account", "instrument", "quantity", "price"}
)

KIS_ORDER_CASH_WIRE_FIELDS: frozenset[str] = frozenset(
    {
        "CANO",
        "ACNT_PRDT_CD",
        "PDNO",
        "ORD_DVSN",
        "ORD_QTY",
        "ORD_UNPR",
        "EXCG_ID_DVSN_CD",
        "SLL_TYPE",
        "CNDT_PRIC",
    }
)


class KisMockTransportConfigError(Exception):
    """The KIS MOCK transport config is missing, malformed, still named-TBD, or names an"""


@dataclass(frozen=True)
class KisMockTransportConfig:
    """The fully-valued, fail-closed-loaded KIS MOCK transport config (plan §2 결정 1; review"""

    mode: Literal["dry_run", "live"]
    endpoint_rest_base: str
    order_path: str
    token_path: str
    tr_id_buy: str
    tr_id_sell: str
    field_map: Mapping[str, str]
    static_body_fields: Mapping[str, str]
    price_scale: int
    min_send_interval_ms: int
    app_key_request_wait_budget_ms: int
    token_reissue_min_interval_s: int
    request_timeout_s: float
    allow_plaintext_for_tests: bool
    token_cache_path: str | None = None
    token_cache_refresh_margin_s: int | None = None
    shared_pacer_path: str | None = None
    shared_max_rps: float | None = None
    shared_window_margin_s: float = DEFAULT_SHARED_WINDOW_MARGIN_S
    # SAFETY: 짝이 없으면 None 이고, None 이면 취소 전송 전체가 꺼진다 — 기본값이 «켜짐» 이면 설정을 손대지 않은 잎에서 게이트웨이 밖의 POST 가 조용히 시작된다 (설계 §2 불변식 6)
    cancel_path: str | None = None
    tr_id_cancel: str | None = None


def _refuse_null(value: Any) -> Any:
    # SAFETY: a null leaf is this repo's named-TBD marker, not a type slip — strict mode's own "Input should be a valid string" would send an operator to correct a type where the only honest fix is to attest the value nobody has chosen yet
    if value is None:
        raise ValueError(
            "is still null (named-TBD) — refusing to start until an operator attests a "
            "concrete value"
        )
    return value


def _widen_yaml_number(value: Any) -> Any:
    # SAFETY: every live stock tenant writes an int for a second-valued leaf ("request_timeout_s: 10", setup_stock_mock_once.sh) and strict mode refuses an int for a float field — without this widening those tenants would refuse to boot on a config nobody changed
    value = _refuse_null(value)
    if isinstance(value, int) and not isinstance(value, bool):
        return float(value)
    return value


def _refuse_real_order_tr_id(value: str) -> str:
    # SAFETY: a 실전 TR id in this MOCK-only transport's config sends a real order against the real account; the prefixes are refused by name and every other shape generically, so a config cannot smuggle one past the loader (review F7)
    for forbidden in _FORBIDDEN_TR_PREFIXES:
        if value.startswith(forbidden):
            raise ValueError(
                f"{value!r} carries the {forbidden!r} prefix — that is a real-order (or "
                "real-night) TR id convention (module docstring); this MOCK-only transport "
                "admits only 'V'-prefixed TR ids"
            )
    if not _TR_ID_PATTERN.match(value):
        raise ValueError(
            f"{value!r} does not match the KIS mock order TR id shape ('V' + 3 letters + "
            "4 digits + 1 letter, e.g. VTTC0012U — module docstring, review F7)"
        )
    return value


def _resolve_shared_absolute_path(value: str) -> str:
    # SAFETY: every process sharing this app key must resolve this setting to the SAME file — a relative path names a different one per working directory, so two tenants would each believe they alone hold the token / pace file and the app key's counted rate would be split in two
    try:
        resolved = Path(value).expanduser()
    except RuntimeError as exc:
        raise ValueError(
            f"{value!r} starts with '~' and this process has no home directory to expand "
            "it against — name the absolute path"
        ) from exc
    if not resolved.is_absolute():
        raise ValueError(
            f"{value!r} is not absolute — every process sharing this app key must name "
            "the SAME file, and a relative path names a different one per working directory"
        )
    return str(resolved)


AttestedStr = Annotated[FilledStr, BeforeValidator(_refuse_null)]

AttestedStrOrEmpty = Annotated[EmptyOrFilledStr, BeforeValidator(_refuse_null)]

AttestedPositiveInt = Annotated[PositiveInt, BeforeValidator(_refuse_null)]

AttestedPositiveFloat = Annotated[
    float, Field(gt=0), BeforeValidator(_widen_yaml_number)
]

AttestedNumber = Annotated[float, BeforeValidator(_widen_yaml_number)]

AttestedBool = Annotated[bool, BeforeValidator(_refuse_null)]

MockOrderTrId = Annotated[AttestedStr, AfterValidator(_refuse_real_order_tr_id)]

SharedAbsolutePath = Annotated[
    AttestedStr, AfterValidator(_resolve_shared_absolute_path)
]

AttestedStrMap = Annotated[
    dict[NonEmptyStr, AttestedStr], Field(min_length=1), BeforeValidator(_refuse_null)
]

AttestedStrOrEmptyMap = Annotated[
    dict[NonEmptyStr, AttestedStrOrEmpty],
    Field(min_length=1),
    BeforeValidator(_refuse_null),
]

# SAFETY: the optional halves take `| None` for "the key is absent", so the null-refusal sits OUTSIDE the union — inside it the None arm would match and a `token_cache_path: null` would load as "sharing is off" instead of "an operator still owes this value"
OptionalSharedAbsolutePath = Annotated[
    SharedAbsolutePath | None, BeforeValidator(_refuse_null)
]

OptionalAttestedPositiveInt = Annotated[
    AttestedPositiveInt | None, BeforeValidator(_refuse_null)
]

OptionalAttestedPositiveFloat = Annotated[
    AttestedPositiveFloat | None, BeforeValidator(_refuse_null)
]

OptionalAttestedStr = Annotated[AttestedStr | None, BeforeValidator(_refuse_null)]

OptionalMockOrderTrId = Annotated[MockOrderTrId | None, BeforeValidator(_refuse_null)]


class KisMockTransportDocument(PolicyDocumentModel):
    """``kis_mock_transport.yaml`` — the declared shape of the MOCK-only order transport's boot config."""

    mode: Annotated[Literal["dry_run", "live"], BeforeValidator(_refuse_null)]
    endpoint_rest_base: AttestedStr
    order_path: AttestedStr
    token_path: AttestedStr
    tr_id_buy: MockOrderTrId
    tr_id_sell: MockOrderTrId
    field_map: AttestedStrMap
    static_body_fields: AttestedStrOrEmptyMap
    price_scale: AttestedPositiveInt
    min_send_interval_ms: AttestedPositiveInt
    app_key_request_wait_budget_ms: AttestedPositiveInt
    token_reissue_min_interval_s: AttestedPositiveInt
    request_timeout_s: AttestedPositiveFloat
    allow_plaintext_for_tests: AttestedBool
    token_cache_path: OptionalSharedAbsolutePath = None
    token_cache_refresh_margin_s: OptionalAttestedPositiveInt = None
    shared_pacer_path: OptionalSharedAbsolutePath = None
    shared_max_rps: OptionalAttestedPositiveFloat = None
    shared_window_margin_s: AttestedNumber = DEFAULT_SHARED_WINDOW_MARGIN_S
    cancel_path: OptionalAttestedStr = None
    tr_id_cancel: OptionalMockOrderTrId = None

    @model_validator(mode="after")
    def _refuse_half_a_paired_setting(self) -> KisMockTransportDocument:
        # SAFETY: half of a two-key setting leaves the missing half to this loader to invent — a cancel path with no TR id, or a shared pace file with no rate, would each boot on a default nobody attested
        for first, second in _PAIRED_SETTINGS:
            if (getattr(self, first) is None) != (getattr(self, second) is None):
                raise ValueError(
                    f"{first!r} and {second!r} are one setting — declaring one without "
                    "the other would leave the missing half to this loader to invent; "
                    "declare both or neither"
                )
        return self


def _validate_field_map_and_static_fields(
    field_map: Mapping[str, str], static_body_fields: Mapping[str, str], path: Path
) -> None:
    """(review F1) The two configs together must cover exactly the nine KIS wire fields."""
    unknown = sorted(set(field_map) - DYNAMIC_FIELD_SOURCES)
    if unknown:
        raise KisMockTransportConfigError(
            f"{path}: field_map names unrecognized dynamic source(s) {unknown!r} — only "
            f"{sorted(DYNAMIC_FIELD_SOURCES)!r} are recognized kernel-side values"
        )
    combined = list(field_map.values()) + list(static_body_fields.keys())
    if len(combined) != len(set(combined)):
        raise KisMockTransportConfigError(
            f"{path}: field_map and static_body_fields map two different sources onto the "
            f"same KIS wire field name (field_map={dict(field_map)!r}, "
            f"static_body_fields={dict(static_body_fields)!r}) — a body cannot carry the "
            "same key twice"
        )
    present = frozenset(combined)
    if present != KIS_ORDER_CASH_WIRE_FIELDS:
        missing = sorted(KIS_ORDER_CASH_WIRE_FIELDS - present)
        unexpected = sorted(present - KIS_ORDER_CASH_WIRE_FIELDS)
        raise KisMockTransportConfigError(
            f"{path}: field_map + static_body_fields do not cover exactly the nine KIS "
            f"order_cash fields (N-17 memo) — missing={missing!r} unexpected={unexpected!r}"
        )


def _validate_endpoint(
    endpoint_rest_base: str,
    *,
    instance_mock_rest_base: str,
    instance_real_rest_base: str,
    allow_plaintext_for_tests: bool,
    path: Path,
) -> None:
    if instance_real_rest_base is None:
        raise KisMockTransportConfigError(
            "REAL rest_base must be known (instance_real_rest_base was None) to be excluded — "
            "a caller that cannot state the REAL_PROD host cannot honestly prove this config "
            "excludes it (review F3)"
        )
    problem = real_host_problem(
        endpoint_rest_base,
        instance_mock_rest_base=instance_mock_rest_base,
        instance_real_rest_base=instance_real_rest_base,
    )
    if problem is not None:
        raise KisMockTransportConfigError(f"{path}: {problem}")
    if endpoint_rest_base != instance_mock_rest_base:
        raise KisMockTransportConfigError(
            f"{path}: endpoint_rest_base={endpoint_rest_base!r} does not byte-exact match the "
            f"INSTANCE MOCK_VTS document's rest_base {instance_mock_rest_base!r} — a config "
            "value cannot invent its own broker host (decision 5, one source of truth)"
        )
    scheme = urlsplit(endpoint_rest_base).scheme
    if scheme == "http":
        if not allow_plaintext_for_tests:
            raise KisMockTransportConfigError(
                f"{path}: endpoint_rest_base={endpoint_rest_base!r} uses http:// but "
                "allow_plaintext_for_tests is false — plaintext is a test-only escape hatch"
            )
    elif scheme != "https":
        raise KisMockTransportConfigError(
            f"{path}: endpoint_rest_base={endpoint_rest_base!r} has unsupported scheme "
            f"{scheme!r} — only http (test-only) and https are supported"
        )


def _read_yaml_mapping(path: Path) -> dict[str, Any]:
    """Read + parse ``path`` as a top-level YAML mapping — the first three fail-closed checks"""
    if not path.is_file():
        raise KisMockTransportConfigError(
            f"KIS MOCK transport config file not found: {path}"
        )
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise KisMockTransportConfigError(
            f"KIS MOCK transport config file could not be read: {path}"
        ) from exc
    try:
        raw = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise KisMockTransportConfigError(
            f"KIS MOCK transport config file is not valid YAML: {path}"
        ) from exc
    if not isinstance(raw, dict):
        raise KisMockTransportConfigError(
            f"KIS MOCK transport config file must be a top-level mapping: {path}"
        )
    return raw


def load_kis_mock_transport_config(
    path: Path,
    *,
    instance_mock_rest_base: str,
    instance_real_rest_base: str,
) -> KisMockTransportConfig:
    """Load + fail-closed-validate the KIS MOCK transport config from ``path``."""
    raw = _read_yaml_mapping(path)
    try:
        document = KisMockTransportDocument.model_validate(raw)
    except ValidationError as exc:
        raise KisMockTransportConfigError(
            render_validation_error(exc, path, "KIS MOCK transport config")
        ) from exc
    _validate_endpoint(
        document.endpoint_rest_base,
        instance_mock_rest_base=instance_mock_rest_base,
        instance_real_rest_base=instance_real_rest_base,
        allow_plaintext_for_tests=document.allow_plaintext_for_tests,
        path=path,
    )
    _validate_field_map_and_static_fields(
        document.field_map, document.static_body_fields, path
    )
    return KisMockTransportConfig(
        mode=document.mode,
        endpoint_rest_base=document.endpoint_rest_base,
        order_path=document.order_path,
        token_path=document.token_path,
        tr_id_buy=document.tr_id_buy,
        tr_id_sell=document.tr_id_sell,
        field_map=dict(document.field_map),
        static_body_fields=dict(document.static_body_fields),
        price_scale=document.price_scale,
        min_send_interval_ms=document.min_send_interval_ms,
        app_key_request_wait_budget_ms=document.app_key_request_wait_budget_ms,
        token_reissue_min_interval_s=document.token_reissue_min_interval_s,
        request_timeout_s=document.request_timeout_s,
        allow_plaintext_for_tests=document.allow_plaintext_for_tests,
        token_cache_path=document.token_cache_path,
        token_cache_refresh_margin_s=document.token_cache_refresh_margin_s,
        shared_pacer_path=document.shared_pacer_path,
        shared_max_rps=document.shared_max_rps,
        shared_window_margin_s=document.shared_window_margin_s,
        cancel_path=document.cancel_path,
        tr_id_cancel=document.tr_id_cancel,
    )
