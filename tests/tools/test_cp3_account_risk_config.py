"""계좌 위험 설정 로더 — 출하 설정의 승인값과 설계 §5 의 거부 경우."""

from __future__ import annotations

import re
from datetime import date, datetime, time
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
import yaml

from tools.tos_cp3 import account_risk_config as arc

D = Decimal
REPO_ROOT = Path(__file__).resolve().parents[2]
STOCK_KEY = "KIS_STOCK_ACCOUNT_NO"
FUTURES_KEY = "KIS_FUTURES_ACCOUNT_NO"
TREE = "cp3-setup-d-stock-005930"
OTHER_TREE = "cp3-setup-d-stock-000660"


def _account(**overrides: Any) -> dict[str, Any]:
    block: dict[str, Any] = {
        "account_env_key": STOCK_KEY,
        "tenants": [TREE],
        "pnl_basis": "REALIZED",
        "base_capital_krw": 30000000,
        "daily_loss_limit_pct": 10,
        "max_drawdown_pct": 10,
        "consecutive_loss_limit": 3,
        "liquidation_deadline": "15:30",
        "max_holding_trading_days": 5,
    }
    block.update(overrides)
    return block


def _document(**overrides: Any) -> dict[str, Any]:
    document: dict[str, Any] = {
        "schema": arc.SCHEMA,
        "effective_from": "2026-12-10",
        "mark_max_age_s": 120,
        "accounts": {"stock-mock": _account()},
    }
    document.update(overrides)
    return document


def _trees(tmp_path: Path, trees: dict[str, str | None]) -> Path:
    config_dir = tmp_path / "tos_runtime"
    config_dir.mkdir(exist_ok=True)
    for name, env_key in trees.items():
        tree = config_dir / name
        tree.mkdir(exist_ok=True)
        body = f'tree_id: "{name}"\n'
        if env_key is not None:
            body += f'account:\n  env_key: "{env_key}"\n'
        (tree / arc.RENDER_MANIFEST_NAME).write_text(body, encoding="utf-8")
    return config_dir


def _load(
    tmp_path: Path,
    document: dict[str, Any] | str,
    trees: dict[str, str | None] | None = None,
) -> arc.ConfigLoad:
    path = tmp_path / "tos_account_risk.yaml"
    text = (
        document
        if isinstance(document, str)
        else yaml.safe_dump(document, allow_unicode=True, sort_keys=False)
    )
    path.write_text(text, encoding="utf-8")
    config_dir = _trees(tmp_path, {TREE: STOCK_KEY} if trees is None else trees)
    return arc.load(path, tenant_config_dir=config_dir)


_ACCOUNT_LINES: tuple[tuple[str, Any], ...] = (
    ("account_env_key", f'"{STOCK_KEY}"'),
    ("tenants", f'["{TREE}"]'),
    ("pnl_basis", '"REALIZED"'),
    ("base_capital_krw", 30000000),
    ("daily_loss_limit_pct", 10),
    ("max_drawdown_pct", 10),
    ("consecutive_loss_limit", 3),
    ("liquidation_deadline", '"15:30"'),
    ("max_holding_trading_days", 5),
)


def _text(
    *,
    field: tuple[str, str] | None = None,
    account_extra: str = "",
    document_extra: str = "",
    mark_max_age_s: str = "120",
    repeat_account: bool = False,
) -> str:
    """설계 §5 의 문서를 글자로 적는다 — 중복 키와 비유한 수는 dict 로 적을 수 없다."""
    account = (
        "".join(
            f"    {name}: {field[1] if field and field[0] == name else value}\n"
            for name, value in _ACCOUNT_LINES
        )
        + account_extra
    )
    return (
        f'schema: "{arc.SCHEMA}"\n'
        'effective_from: "2026-12-10"\n'
        f"mark_max_age_s: {mark_max_age_s}\n"
        f"{document_extra}"
        "accounts:\n"
        f"  stock-mock:\n{account}"
    ) + (f"  stock-mock:\n{account}" if repeat_account else "")


def test_shipped_config_pins_the_operator_approved_amounts() -> None:
    load = arc.load()

    assert load.unreadable == ""
    assert load.effective_from == date(2026, 12, 10)
    assert load.mark_max_age_s == 120
    assert sorted(load.accounts) == ["futures-synthetic", "stock-mock"]

    stock = load.accounts["stock-mock"]
    assert stock.account_env_key == STOCK_KEY
    assert stock.tenants == (
        "cp3-setup-d-stock-005930",
        "cp3-setup-d-stock-000660",
        "cp3-setup-d-stock-005380",
    )
    assert stock.pnl_basis == "REALIZED"
    assert stock.base_capital_krw == D(30_000_000)
    assert stock.daily_loss_limit_krw == D(3_000_000)
    assert stock.max_drawdown_limit_krw == D(3_000_000)
    assert stock.consecutive_loss_limit == 3
    assert stock.liquidation_deadline == time(15, 30)
    assert stock.max_holding_trading_days == 5
    assert stock.flat_by_deadline_daily is False

    futures = load.accounts["futures-synthetic"]
    assert futures.account_env_key == FUTURES_KEY
    assert futures.tenants == ("cp3-setup-d-long", "cp3-setup-d-short")
    assert futures.pnl_basis == "HYPOTHETICAL"
    assert futures.base_capital_krw == D(20_000_000)
    assert futures.daily_loss_limit_krw == D(2_000_000)
    assert futures.max_drawdown_limit_krw == D(2_000_000)
    assert futures.max_holding_trading_days == 2
    assert futures.flat_by_deadline_daily is True


def test_shipped_config_carries_no_account_number() -> None:
    text = (REPO_ROOT / "config" / "tos_account_risk.yaml").read_text(encoding="utf-8")

    assert re.search(r"\d{10}", text) is None
    assert re.search(r"\d{8}-\d{2}", text) is None
    assert STOCK_KEY in text and FUTURES_KEY in text


def test_shipped_config_covers_every_cp3_tenant_tree() -> None:
    load = arc.load()

    listed = {tenant for limits in load.accounts.values() for tenant in limits.tenants}
    trees = {
        path.parent.name
        for path in (REPO_ROOT / "config" / "tos_runtime").glob(
            f"{arc.TENANT_TREE_GLOB}/{arc.RENDER_MANIFEST_NAME}"
        )
    }
    assert listed == trees


def test_missing_file_makes_every_account_unknown_not_not_configured(
    tmp_path: Path,
) -> None:
    load = arc.load(tmp_path / "absent.yaml", tenant_config_dir=_trees(tmp_path, {}))

    assert load.accounts == {}
    assert "absent.yaml" in load.unreadable
    for alias in ("stock-mock", "anything"):
        assert load.resolve(alias).kind == arc.UNREADABLE
        assert load.resolve(alias).reason == load.unreadable


def test_unparseable_file_makes_every_account_unknown(tmp_path: Path) -> None:
    load = _load(tmp_path, "accounts: [unclosed\n")

    assert load.resolve("stock-mock").kind == arc.UNREADABLE


def test_schema_invalid_file_makes_every_account_unknown(tmp_path: Path) -> None:
    load = _load(tmp_path, _document(schema="tos-account-risk/2"))

    assert load.resolve("stock-mock").kind == arc.UNREADABLE
    assert "schema" in load.unreadable


def test_valid_file_without_the_asked_account_is_not_configured(tmp_path: Path) -> None:
    load = _load(tmp_path, _document())

    assert load.unreadable == ""
    resolution = load.resolve("futures-synthetic")
    assert resolution.kind == arc.NOT_CONFIGURED
    assert resolution.limits is None
    assert load.resolve("stock-mock").kind == arc.VALID


@pytest.mark.parametrize(
    ("capital", "pct", "expected"),
    [(30000000, 10, D(3_000_000)), (20000000, 10, D(2_000_000)), (1000, 2.5, D(25))],
    ids=["stock", "futures", "fractional-pct"],
)
def test_percent_limits_use_exact_integer_arithmetic(
    tmp_path: Path, capital: int, pct: float, expected: Decimal
) -> None:
    load = _load(
        tmp_path,
        _document(
            accounts={
                "stock-mock": _account(
                    base_capital_krw=capital,
                    daily_loss_limit_pct=pct,
                    max_drawdown_pct=pct,
                )
            }
        ),
    )

    limits = load.accounts["stock-mock"]
    assert limits.daily_loss_limit_krw == expected
    assert limits.max_drawdown_limit_krw == expected
    assert limits.daily_loss_limit_krw == int(limits.daily_loss_limit_krw)


@pytest.mark.parametrize("text", [".nan", ".inf", "-.inf"])
@pytest.mark.parametrize(
    "key",
    [
        "base_capital_krw",
        "daily_loss_limit_pct",
        "max_drawdown_pct",
        "consecutive_loss_limit",
        "max_holding_trading_days",
    ],
)
def test_a_non_finite_number_in_any_account_field_is_schema_invalid(
    tmp_path: Path, key: str, text: str
) -> None:
    load = _load(tmp_path, _text(field=(key, text)))

    assert load.resolve("stock-mock").kind == arc.UNREADABLE
    assert load.accounts == {}
    # SAFETY: 스키마 검사가 거부해야 한다 — 산술 예외를 그물이 받아 적으면 사유가 값을 가리킨다
    assert key in load.unreadable and "InvalidOperation" not in load.unreadable


@pytest.mark.parametrize("text", [".nan", ".inf"])
def test_a_non_finite_mark_max_age_is_schema_invalid(tmp_path: Path, text: str) -> None:
    load = _load(tmp_path, _text(mark_max_age_s=text))

    assert load.resolve("stock-mock").kind == arc.UNREADABLE


@pytest.mark.parametrize(
    ("duplicate", "shown"),
    [
        ("    consecutive_loss_limit: 30\n", "consecutive_loss_limit"),
        ("    max_holding_trading_days: 500\n", "max_holding_trading_days"),
        ('    pnl_basis: "HYPOTHETICAL"\n', "pnl_basis"),
    ],
    ids=["consecutive-loss-limit", "max-holding-days", "pnl-basis"],
)
def test_a_duplicate_account_key_is_unreadable(
    tmp_path: Path, duplicate: str, shown: str
) -> None:
    """같은 키를 두 번 적으면 뒤의 값이 조용히 이긴다 — 읽지 않고 거부한다."""
    load = _load(tmp_path, _text(account_extra=duplicate))

    assert load.resolve("stock-mock").kind == arc.UNREADABLE
    assert shown in load.unreadable and "두 번" in load.unreadable


def test_a_valid_document_written_as_text_still_loads(tmp_path: Path) -> None:
    load = _load(tmp_path, _text())

    assert load.unreadable == ""
    assert load.accounts["stock-mock"].consecutive_loss_limit == 3


def test_a_duplicate_top_level_key_is_unreadable(tmp_path: Path) -> None:
    load = _load(tmp_path, _text(document_extra='effective_from: "2027-01-04"\n'))

    assert load.resolve("stock-mock").kind == arc.UNREADABLE
    assert "effective_from" in load.unreadable and "두 번" in load.unreadable


def test_a_duplicate_alias_is_unreadable(tmp_path: Path) -> None:
    load = _load(tmp_path, _text(repeat_account=True))

    assert load.resolve("stock-mock").kind == arc.UNREADABLE
    assert "stock-mock" in load.unreadable and "두 번" in load.unreadable


def test_a_duplicate_key_in_a_tenant_tree_manifest_is_unreadable(
    tmp_path: Path,
) -> None:
    config_dir = _trees(tmp_path, {TREE: STOCK_KEY})
    manifest = config_dir / TREE / arc.RENDER_MANIFEST_NAME
    manifest.write_text(
        f'tree_id: "{TREE}"\n'
        f'account:\n  env_key: "{STOCK_KEY}"\n'
        f'account:\n  env_key: "{FUTURES_KEY}"\n',
        encoding="utf-8",
    )
    path = tmp_path / "tos_account_risk.yaml"
    path.write_text(
        yaml.safe_dump(_document(), allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )

    load = arc.load(path, tenant_config_dir=config_dir)

    assert load.resolve("stock-mock").kind == arc.UNREADABLE
    assert arc.RENDER_MANIFEST_NAME in load.unreadable


@pytest.mark.parametrize(
    "overrides",
    [
        {"base_capital_krw": 1001, "daily_loss_limit_pct": 2.5},
        {"base_capital_krw": 1, "daily_loss_limit_pct": 10},
    ],
    ids=["fractional-won", "under-one-won"],
)
def test_limit_amount_that_is_not_a_whole_won_is_refused(
    tmp_path: Path, overrides: dict[str, Any]
) -> None:
    load = _load(tmp_path, _document(accounts={"stock-mock": _account(**overrides)}))

    assert load.resolve("stock-mock").kind == arc.UNREADABLE


@pytest.mark.parametrize(
    "overrides",
    [
        {"base_capital_krw": 0},
        {"base_capital_krw": -30000000},
        {"base_capital_krw": True},
        {"daily_loss_limit_pct": 0},
        {"daily_loss_limit_pct": 100.5},
        {"daily_loss_limit_pct": -10},
        {"daily_loss_limit_pct": "10"},
        {"max_drawdown_pct": 0},
        {"consecutive_loss_limit": 0},
        {"consecutive_loss_limit": -1},
        {"consecutive_loss_limit": True},
        {"max_holding_trading_days": 0},
        {"liquidation_deadline": "15h30"},
        {"liquidation_deadline": 1530},
        {"pnl_basis": "GROSS"},
        {"flat_by_deadline_daily": "yes"},
        {"tenants": []},
        {"tenants": [TREE, TREE]},
        {"account_env_key": ""},
        {"liquidation_limit": "15:30"},
    ],
    ids=[
        "zero-capital",
        "negative-capital",
        "boolean-capital",
        "zero-pct",
        "pct-over-hundred",
        "negative-pct",
        "pct-as-text",
        "zero-mdd-pct",
        "zero-streak-limit",
        "negative-streak-limit",
        "boolean-streak-limit",
        "zero-holding-days",
        "malformed-deadline",
        "deadline-without-colon",
        "unknown-pnl-basis",
        "non-boolean-flag",
        "no-tenants",
        "duplicate-tenant",
        "empty-env-key",
        "unknown-account-key",
    ],
)
def test_nonsensical_account_values_are_schema_invalid(
    tmp_path: Path, overrides: dict[str, Any]
) -> None:
    load = _load(tmp_path, _document(accounts={"stock-mock": _account(**overrides)}))

    assert load.resolve("stock-mock").kind == arc.UNREADABLE


def test_missing_required_account_key_is_schema_invalid(tmp_path: Path) -> None:
    block = _account()
    del block["consecutive_loss_limit"]

    load = _load(tmp_path, _document(accounts={"stock-mock": block}))

    assert load.resolve("stock-mock").kind == arc.UNREADABLE
    assert "consecutive_loss_limit" in load.unreadable


@pytest.mark.parametrize(
    "overrides",
    [
        {"mark_max_age_s": 0},
        {"mark_max_age_s": "120"},
        {"effective_from": "2026-13-01"},
        {"effective_from": datetime(2026, 12, 10, 9, 0)},
        {"accounts": {}},
        {"accounts": []},
        {"effective_from_date": "2026-12-10"},
    ],
    ids=[
        "zero-mark-age",
        "mark-age-as-text",
        "impossible-date",
        "date-with-a-time",
        "no-accounts",
        "accounts-not-a-mapping",
        "unknown-document-key",
    ],
)
def test_nonsensical_document_values_are_schema_invalid(
    tmp_path: Path, overrides: dict[str, Any]
) -> None:
    load = _load(tmp_path, _document(**overrides))

    assert load.resolve("stock-mock").kind == arc.UNREADABLE


def test_tenant_in_two_accounts_is_refused(tmp_path: Path) -> None:
    load = _load(
        tmp_path,
        _document(
            accounts={
                "stock-mock": _account(),
                "stock-twin": _account(account_env_key=FUTURES_KEY),
            }
        ),
    )

    assert load.resolve("stock-mock").kind == arc.UNREADABLE
    assert "한 계좌에만" in load.unreadable


def test_two_accounts_sharing_one_env_key_are_refused(tmp_path: Path) -> None:
    load = _load(
        tmp_path,
        _document(
            accounts={
                "stock-mock": _account(),
                "stock-twin": _account(tenants=[OTHER_TREE]),
            }
        ),
        trees={TREE: STOCK_KEY, OTHER_TREE: STOCK_KEY},
    )

    assert load.resolve("stock-mock").kind == arc.UNREADABLE
    assert "둘로 갈린다" in load.unreadable


def test_tenant_tree_pointing_at_another_env_key_is_refused(tmp_path: Path) -> None:
    load = _load(tmp_path, _document(), trees={TREE: FUTURES_KEY})

    assert load.resolve("stock-mock").kind == arc.UNREADABLE
    assert "account.env_key" in load.unreadable


def test_tree_without_an_account_block_reads_the_renderer_default(
    tmp_path: Path,
) -> None:
    document = _document(
        accounts={
            "futures-synthetic": _account(
                account_env_key=arc.DEFAULT_ACCOUNT_ENV_KEY,
                tenants=["cp3-setup-d-long"],
            )
        }
    )

    load = _load(tmp_path, document, trees={"cp3-setup-d-long": None})

    assert load.unreadable == ""
    assert load.accounts["futures-synthetic"].account_env_key == FUTURES_KEY


def test_unlisted_tree_using_the_accounts_env_key_is_refused(tmp_path: Path) -> None:
    load = _load(tmp_path, _document(), trees={TREE: STOCK_KEY, OTHER_TREE: STOCK_KEY})

    assert load.resolve("stock-mock").kind == arc.UNREADABLE
    assert OTHER_TREE in load.unreadable


def test_unlisted_tree_on_another_env_key_is_tolerated(tmp_path: Path) -> None:
    load = _load(
        tmp_path, _document(), trees={TREE: STOCK_KEY, "cp3-setup-d-long": FUTURES_KEY}
    )

    assert load.unreadable == ""


def test_listed_tenant_without_a_tree_is_refused(tmp_path: Path) -> None:
    load = _load(tmp_path, _document(), trees={})

    assert load.resolve("stock-mock").kind == arc.UNREADABLE
    assert TREE in load.unreadable


def test_tree_with_an_empty_account_env_key_is_refused(tmp_path: Path) -> None:
    load = _load(tmp_path, _document(), trees={TREE: ""})

    assert load.resolve("stock-mock").kind == arc.UNREADABLE
