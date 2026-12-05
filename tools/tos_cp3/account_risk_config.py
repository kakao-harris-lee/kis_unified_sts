"""계좌 위험 한도 설정과 계좌 ↔ tenant 검증 — A1.

설계 ``docs/plans/2026-12-05-tos-account-risk-design.md`` §5 의 문서를 읽어, 비율을
기준 자본에 곱한 **한도 금액까지 굳힌** 표현으로 돌려주고 그 계좌 목록이 실제 tenant
트리와 맞는지 확인한다.

«읽지 못한 설정» 과 «항목이 없는 계좌» 는 서로 **다른 결과**다(설계 §4.1): 앞은 모든
계좌가 ``UNKNOWN`` 이고 뒤만 ``NOT_CONFIGURED`` 다. 그래서 이 모듈은 설정의 문제를
호출자에게 예외로 올리지 않고 :class:`ConfigLoad` 로 돌려준다.

``account.env_key`` 블록이 없는 트리의 기본값은 렌더러의 것과 같은 값이다
(``scripts/tos/render_paper_config.py`` ``ACCOUNT_ENV_KEY`` · 같은 파일의
``raw.get("account", {"env_key": ACCOUNT_ENV_KEY})``). 방화벽 때문에 그 스크립트를
import 하지 않고 값과 출처를 함께 적는다.

Firewall: legacy side (``tools/``). ``tos`` / ``tos_runtime`` import 없음.
"""

from __future__ import annotations

import sys
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, time
from decimal import Decimal
from pathlib import Path
from typing import Any, Final, Literal

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.tos_cp3 import session_day  # noqa: E402

__all__ = [
    "AccountLimits",
    "ConfigLoad",
    "ConfigResolution",
    "DEFAULT_ACCOUNT_ENV_KEY",
    "DEFAULT_CONFIG_PATH",
    "HYPOTHETICAL",
    "NOT_CONFIGURED",
    "PNL_BASES",
    "REALIZED",
    "SCHEMA",
    "TENANT_TREE_GLOB",
    "UNREADABLE",
    "VALID",
    "load",
]

SCHEMA: Final = "tos-account-risk/1"

DEFAULT_CONFIG_PATH = REPO_ROOT / "config" / "tos_account_risk.yaml"
DEFAULT_TENANT_CONFIG_DIR = REPO_ROOT / "config" / "tos_runtime"

#: CP-3 tenant 트리만 — ``perf.TENANT_TREE_GLOB`` 과 같은 다섯이다. 같은 디렉터리의
#: ``paper`` 트리는 CP-3 tenant 가 아니므로 계좌 목록의 대상이 아니다.
TENANT_TREE_GLOB: Final = "cp3-setup-d-*"
RENDER_MANIFEST_NAME: Final = "RENDER.yaml"

#: ``account:`` 블록이 없는 트리가 가리키는 env 키 — 렌더러의 기본값과 같은 값
#: (``scripts/tos/render_paper_config.py::ACCOUNT_ENV_KEY``).
DEFAULT_ACCOUNT_ENV_KEY: Final = "KIS_FUTURES_ACCOUNT_NO"

#: 설정의 ``pnl_basis`` 두 값(설계 §5). ``REALIZED`` 는 브로커 체결, ``HYPOTHETICAL``
#: 은 주문이 나가지 않는 tenant 의 «체결됐다면» 손익이다. 글자는 여기 한 자리에 둔다 —
#: 판정 · 사실 · 기록이 같은 값을 보고 가른다.
REALIZED: Final = "REALIZED"
HYPOTHETICAL: Final = "HYPOTHETICAL"

PNL_BASES: frozenset[str] = frozenset({REALIZED, HYPOTHETICAL})

VALID: Final = "VALID"
NOT_CONFIGURED: Final = "NOT_CONFIGURED"
UNREADABLE: Final = "UNREADABLE"

ResolutionKind = Literal["VALID", "NOT_CONFIGURED", "UNREADABLE"]

_DOCUMENT_KEYS: frozenset[str] = frozenset(
    {"schema", "effective_from", "mark_max_age_s", "accounts"}
)
_REQUIRED_ACCOUNT_KEYS: frozenset[str] = frozenset(
    {
        "account_env_key",
        "tenants",
        "pnl_basis",
        "base_capital_krw",
        "daily_loss_limit_pct",
        "max_drawdown_pct",
        "consecutive_loss_limit",
        "liquidation_deadline",
        "max_holding_trading_days",
    }
)
_OPTIONAL_ACCOUNT_KEYS: frozenset[str] = frozenset({"flat_by_deadline_daily"})

_HUNDRED = Decimal(100)


class _Refused(RuntimeError):
    """문서 · 트리가 설계 §5 를 만족하지 않는다 — :func:`load` 가 사유 문장으로 바꾼다."""


class _StrictLoader(yaml.SafeLoader):
    """어느 깊이에서든 같은 매핑에 같은 키가 두 번 나오면 거부하는 YAML 로더."""

    def construct_mapping(
        self, node: yaml.MappingNode, deep: bool = False
    ) -> dict[Any, Any]:
        seen: set[Any] = set()
        for key_node, _ in node.value:
            key = self.construct_object(key_node, deep=deep)
            # SAFETY: 중복 키는 뒤의 값이 조용히 이긴다 — 한도 3 아래에 30 을 적어도 30 으로 읽힌다
            if key in seen:
                raise _Refused(
                    f"같은 매핑에 키 {key!r} 가 두 번 있다"
                    f"({node.start_mark.line + 1} 행부터)"
                )
            seen.add(key)
        mapping: dict[Any, Any] = super().construct_mapping(node, deep=deep)
        return mapping


@dataclass(frozen=True)
class AccountLimits:
    """계좌 하나의 한도 — 비율과, 기준 자본에 곱해 굳힌 금액."""

    alias: str
    account_env_key: str
    tenants: tuple[str, ...]
    pnl_basis: str
    base_capital_krw: Decimal
    daily_loss_limit_pct: Decimal
    max_drawdown_pct: Decimal
    daily_loss_limit_krw: Decimal
    max_drawdown_limit_krw: Decimal
    consecutive_loss_limit: int
    liquidation_deadline: time
    max_holding_trading_days: int
    flat_by_deadline_daily: bool


@dataclass(frozen=True)
class ConfigResolution:
    """한 계좌를 물었을 때 설정이 주는 답 — 한도, 또는 A1 이 이미 가른 판정."""

    alias: str
    kind: ResolutionKind
    reason: str
    limits: AccountLimits | None
    effective_from: date | None
    mark_max_age_s: int | None


@dataclass(frozen=True)
class ConfigLoad:
    """읽은 문서 전체, 또는 모든 계좌를 ``UNKNOWN`` 으로 만드는 한 가지 사유."""

    source: str
    accounts: Mapping[str, AccountLimits]
    effective_from: date | None
    mark_max_age_s: int | None
    unreadable: str

    def resolve(self, alias: str) -> ConfigResolution:
        """*alias* 의 한도, 또는 ``NOT_CONFIGURED`` · ``UNREADABLE``."""
        if self.unreadable:
            return ConfigResolution(
                alias=alias,
                kind=UNREADABLE,
                reason=self.unreadable,
                limits=None,
                effective_from=None,
                mark_max_age_s=None,
            )
        limits = self.accounts.get(alias)
        return ConfigResolution(
            alias=alias,
            kind=VALID if limits is not None else NOT_CONFIGURED,
            reason="",
            limits=limits,
            effective_from=self.effective_from,
            mark_max_age_s=self.mark_max_age_s,
        )


def load(
    config_path: Path | None = None,
    *,
    tenant_config_dir: Path | None = None,
    tree_glob: str = TENANT_TREE_GLOB,
) -> ConfigLoad:
    """설정을 읽는다. 읽지 못하면 예외가 아니라 ``unreadable`` 사유를 담아 돌려준다."""
    path = DEFAULT_CONFIG_PATH if config_path is None else config_path
    config_dir = (
        DEFAULT_TENANT_CONFIG_DIR if tenant_config_dir is None else tenant_config_dir
    )
    try:
        return _parse(path, config_dir=config_dir, tree_glob=tree_glob)
    # SAFETY: 설정 내용의 어떤 문제도 예외로 새어 나가면 호출자가 삼켜 «한도 없음 = 허용» 이 된다 — 설계 §4.1 은 모든 계좌 UNKNOWN 이고, 넓게 잡는 쪽이 안전한 방향이다
    except Exception as exc:
        return ConfigLoad(
            source=str(path),
            accounts={},
            effective_from=None,
            mark_max_age_s=None,
            unreadable=f"{path}: {exc}",
        )


def _parse(path: Path, *, config_dir: Path, tree_glob: str) -> ConfigLoad:
    raw = yaml.load(path.read_text(encoding="utf-8"), Loader=_StrictLoader)
    if not isinstance(raw, Mapping):
        raise _Refused("YAML 매핑이 아니다")
    _refuse_unknown_keys(raw, _DOCUMENT_KEYS, where="문서")
    if raw.get("schema") != SCHEMA:
        raise _Refused(f"schema 가 {SCHEMA!r} 가 아니다: {raw.get('schema')!r}")
    effective_from = _as_date(raw.get("effective_from"), where="effective_from")
    mark_max_age_s = _as_count(raw.get("mark_max_age_s"), where="mark_max_age_s")

    accounts_raw = raw.get("accounts")
    if not isinstance(accounts_raw, Mapping) or not accounts_raw:
        raise _Refused("accounts 가 비어 있지 않은 매핑이 아니다")
    accounts: dict[str, AccountLimits] = {}
    owner: dict[str, str] = {}
    for alias in sorted(accounts_raw, key=str):
        if not isinstance(alias, str) or not alias:
            raise _Refused(f"계좌 별칭이 비어 있지 않은 문자열이 아니다: {alias!r}")
        limits = _account(alias, accounts_raw[alias])
        for tenant in limits.tenants:
            if tenant in owner:
                raise _Refused(
                    f"tenant {tenant!r} 가 계좌 {owner[tenant]!r} 와 {alias!r} 둘에 "
                    "속한다 — 한 tenant 는 한 계좌에만 속한다"
                )
            owner[tenant] = alias
        accounts[alias] = limits
    _validate_trees(accounts, config_dir=config_dir, tree_glob=tree_glob)
    return ConfigLoad(
        source=str(path),
        accounts=accounts,
        effective_from=effective_from,
        mark_max_age_s=mark_max_age_s,
        unreadable="",
    )


def _account(alias: str, raw: Any) -> AccountLimits:
    where = f"accounts.{alias}"
    if not isinstance(raw, Mapping):
        raise _Refused(f"{where} 가 매핑이 아니다")
    _refuse_unknown_keys(
        raw, _REQUIRED_ACCOUNT_KEYS | _OPTIONAL_ACCOUNT_KEYS, where=where
    )
    missing = sorted(_REQUIRED_ACCOUNT_KEYS - {str(key) for key in raw})
    if missing:
        raise _Refused(f"{where} 에 {missing} 가 없다")

    env_key = raw["account_env_key"]
    if not isinstance(env_key, str) or not env_key:
        raise _Refused(f"{where}.account_env_key 가 비어 있지 않은 문자열이 아니다")
    tenants = _tenants(raw["tenants"], where=where)
    pnl_basis = raw["pnl_basis"]
    if pnl_basis not in PNL_BASES:
        raise _Refused(
            f"{where}.pnl_basis={pnl_basis!r} 가 {sorted(PNL_BASES)} 중 하나가 아니다"
        )
    base_capital = Decimal(
        _as_count(raw["base_capital_krw"], where=f"{where}.base_capital_krw")
    )
    daily_pct = _as_pct(
        raw["daily_loss_limit_pct"], where=f"{where}.daily_loss_limit_pct"
    )
    mdd_pct = _as_pct(raw["max_drawdown_pct"], where=f"{where}.max_drawdown_pct")
    flat_by_deadline_daily = raw.get("flat_by_deadline_daily", False)
    if not isinstance(flat_by_deadline_daily, bool):
        raise _Refused(f"{where}.flat_by_deadline_daily 가 참/거짓이 아니다")
    return AccountLimits(
        alias=alias,
        account_env_key=env_key,
        tenants=tenants,
        pnl_basis=str(pnl_basis),
        base_capital_krw=base_capital,
        daily_loss_limit_pct=daily_pct,
        max_drawdown_pct=mdd_pct,
        daily_loss_limit_krw=_limit_krw(
            base_capital, daily_pct, where=f"{where}.daily_loss_limit_pct"
        ),
        max_drawdown_limit_krw=_limit_krw(
            base_capital, mdd_pct, where=f"{where}.max_drawdown_pct"
        ),
        consecutive_loss_limit=_as_count(
            raw["consecutive_loss_limit"], where=f"{where}.consecutive_loss_limit"
        ),
        liquidation_deadline=session_day.parse_hhmm(
            raw["liquidation_deadline"], where=f"{where}.liquidation_deadline"
        ),
        max_holding_trading_days=_as_count(
            raw["max_holding_trading_days"], where=f"{where}.max_holding_trading_days"
        ),
        flat_by_deadline_daily=flat_by_deadline_daily,
    )


def _tenants(raw: Any, *, where: str) -> tuple[str, ...]:
    if not isinstance(raw, list) or not raw:
        raise _Refused(f"{where}.tenants 가 비어 있지 않은 목록이 아니다")
    out: list[str] = []
    for entry in raw:
        if not isinstance(entry, str) or not entry:
            raise _Refused(f"{where}.tenants 에 빈 이름이 있다: {entry!r}")
        if entry in out:
            raise _Refused(f"{where}.tenants 가 {entry!r} 를 두 번 적는다")
        out.append(entry)
    return tuple(out)


def _refuse_unknown_keys(
    raw: Mapping[Any, Any], allowed: frozenset[str], *, where: str
) -> None:
    unknown = sorted(str(key) for key in raw if str(key) not in allowed)
    if unknown:
        raise _Refused(f"{where} 에 모르는 키 {unknown} 가 있다")


def _as_count(value: Any, *, where: str) -> int:
    # SAFETY: bool 은 int 의 하위형이라 isinstance 만으로는 `true` 가 1 로 통과한다
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise _Refused(f"{where}={value!r} 가 1 이상의 정수가 아니다")
    return value


def _as_pct(value: Any, *, where: str) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise _Refused(f"{where}={value!r} 가 수가 아니다")
    pct = Decimal(str(value))
    # SAFETY: Decimal nan 은 범위 비교에서 InvalidOperation 을 올리고 inf 는 금액을 정수로 만들 수 없다
    if not pct.is_finite():
        raise _Refused(f"{where}={value!r} 가 유한한 수가 아니다")
    if not Decimal(0) < pct <= _HUNDRED:
        raise _Refused(f"{where}={value!r} 가 (0, 100] 밖이다")
    return pct


def _as_date(value: Any, *, where: str) -> date:
    # SAFETY: datetime 은 date 의 하위형이라 먼저 걸러야 한다 — 거래일 비교가 영원히 거짓이 된다
    if isinstance(value, datetime):
        raise _Refused(f"{where}={value} 가 시각을 담았다 — YYYY-MM-DD 로 적는다")
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value))
    except (TypeError, ValueError) as exc:
        raise _Refused(f"{where}={value!r} 가 YYYY-MM-DD 가 아니다: {exc}") from exc


def _limit_krw(base_capital: Decimal, pct: Decimal, *, where: str) -> Decimal:
    amount = base_capital * pct / _HUNDRED
    if amount != amount.to_integral_value():
        raise _Refused(
            f"{where}: 기준 자본 {base_capital} 원의 {pct}% = {amount} 원 — "
            "원 단위 정수가 아니다"
        )
    if amount < 1:
        raise _Refused(
            f"{where}: 한도 금액이 {amount} 원이다 — 1 원 미만은 한도가 아니다"
        )
    return Decimal(int(amount))


def _validate_trees(
    accounts: Mapping[str, AccountLimits], *, config_dir: Path, tree_glob: str
) -> None:
    by_env_key: dict[str, str] = {}
    for alias, limits in accounts.items():
        other = by_env_key.get(limits.account_env_key)
        if other is not None:
            raise _Refused(
                f"계좌 {other!r} 와 {alias!r} 가 같은 env 키 "
                f"{limits.account_env_key!r} 를 쓴다 — 한 계좌의 합산이 둘로 갈린다"
            )
        by_env_key[limits.account_env_key] = alias

    listed = {
        tenant: alias for alias, limits in accounts.items() for tenant in limits.tenants
    }
    for tenant, alias in sorted(listed.items()):
        manifest = config_dir / tenant / RENDER_MANIFEST_NAME
        if not manifest.is_file():
            raise _Refused(f"계좌 {alias!r} 의 tenant {tenant!r} 에 {manifest} 가 없다")
        env_key = _tree_env_key(manifest)
        if env_key != accounts[alias].account_env_key:
            raise _Refused(
                f"{manifest}: account.env_key={env_key!r} 인데 계좌 {alias!r} 는 "
                f"{accounts[alias].account_env_key!r} 를 쓴다"
            )

    for manifest in sorted(config_dir.glob(f"{tree_glob}/{RENDER_MANIFEST_NAME}")):
        tenant = manifest.parent.name
        if tenant in listed:
            continue
        env_key = _tree_env_key(manifest)
        if env_key in by_env_key:
            raise _Refused(
                f"{manifest}: tenant {tenant!r} 가 계좌 {by_env_key[env_key]!r} 의 "
                f"env 키 {env_key!r} 를 쓰는데 목록에 없다 — 합산에서 빠진 손실이다"
            )


def _tree_env_key(manifest: Path) -> str:
    try:
        raw = yaml.load(manifest.read_text(encoding="utf-8"), Loader=_StrictLoader)
    except _Refused as exc:
        raise _Refused(f"{manifest}: {exc}") from exc
    if not isinstance(raw, Mapping):
        raise _Refused(f"{manifest}: YAML 매핑이 아니다")
    if "account" not in raw:
        return DEFAULT_ACCOUNT_ENV_KEY
    block = raw["account"]
    env_key = block.get("env_key") if isinstance(block, Mapping) else None
    if not isinstance(env_key, str) or not env_key:
        raise _Refused(f"{manifest}: account.env_key 가 비어 있지 않은 문자열이 아니다")
    return env_key
