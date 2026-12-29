"""Neutral KOSPI futures contract-code helpers."""

from __future__ import annotations

from datetime import date

KOSPI200_PREFIX = "101"
KOSPI_MINI_PREFIX = "105"

KOSPI200_LEGACY_PREFIX = "A01"
KOSPI_MINI_LEGACY_PREFIX = "A05"

YEAR_CODES = {
    2020: "Q",
    2021: "R",
    2022: "S",
    2023: "T",
    2024: "V",
    2025: "W",
    2026: "X",
    2027: "Y",
    2028: "Z",
    2029: "A",
    2030: "B",
}


def get_expiry_date(year: int, month: int) -> date:
    """Return the second Thursday expiry date for a KOSPI futures contract."""
    first_day = date(year, month, 1)
    first_weekday = first_day.weekday()

    if first_weekday <= 3:
        first_thursday = 1 + (3 - first_weekday)
    else:
        first_thursday = 1 + (7 - first_weekday + 3)

    second_thursday = first_thursday + 7
    return date(year, month, second_thursday)


def make_code(
    year: int,
    month: int,
    prefix: str | None = None,
    legacy: bool = True,
) -> str:
    """Generate a Korea Investment futures contract code."""
    if legacy:
        return make_code_legacy(year, month, prefix)

    if prefix is None:
        prefix = KOSPI_MINI_PREFIX

    year_code = YEAR_CODES.get(year)
    if year_code is None:
        raise ValueError(f"Unsupported year: {year}")

    return f"{prefix}{year_code}{month:02d}"


def make_code_legacy(year: int, month: int, prefix: str | None = None) -> str:
    """Generate a futures code using the legacy A-code format."""
    if prefix is None:
        prefix = KOSPI_MINI_LEGACY_PREFIX

    year_digit = str(year)[-1]
    return f"{prefix}{year_digit}{month:02d}"


def get_front_month_code(
    product: str = "kospi200",
    target_date: date | None = None,
    legacy: bool = True,
) -> str:
    """Return the nearest active futures contract code for the product."""
    if target_date is None:
        target_date = date.today()

    if product not in {"kospi200", "mini"}:
        raise ValueError(f"Unsupported product: {product}")

    if product == "kospi200":
        quarterly_months = [3, 6, 9, 12]
        y = target_date.year
        m = next((qm for qm in quarterly_months if qm >= target_date.month), None)
        if m is None:
            y += 1
            m = quarterly_months[0]

        expiry = get_expiry_date(y, m)
        if target_date > expiry:
            idx = quarterly_months.index(m) + 1
            if idx >= len(quarterly_months):
                y += 1
                m = quarterly_months[0]
            else:
                m = quarterly_months[idx]

        prefix = KOSPI200_LEGACY_PREFIX if legacy else KOSPI200_PREFIX
        return make_code(y, m, prefix=prefix, legacy=legacy)

    y, m = target_date.year, target_date.month
    expiry = get_expiry_date(y, m)
    if target_date > expiry:
        m += 1
        if m > 12:
            m = 1
            y += 1

    prefix = KOSPI_MINI_LEGACY_PREFIX if legacy else KOSPI_MINI_PREFIX
    return make_code(y, m, prefix=prefix, legacy=legacy)


def get_front_expiry_month(
    product: str = "kospi200",
    target_date: date | None = None,
) -> tuple[int, int]:
    """Return the ``(year, month)`` of the current front contract's expiry.

    KOSPI200 (full) lists quarterly (Mar/Jun/Sep/Dec); mini lists monthly. The
    front contract is the nearest not-yet-expired listing on ``target_date``
    (once ``target_date`` passes an expiry, the front rolls to the next month).
    """
    if target_date is None:
        target_date = date.today()
    if product not in {"kospi200", "mini"}:
        raise ValueError(f"Unsupported product: {product}")

    if product == "kospi200":
        quarterly_months = [3, 6, 9, 12]
        y = target_date.year
        m = next((qm for qm in quarterly_months if qm >= target_date.month), None)
        if m is None:
            y += 1
            m = quarterly_months[0]
        expiry = get_expiry_date(y, m)
        if target_date > expiry:
            idx = quarterly_months.index(m) + 1
            if idx >= len(quarterly_months):
                y += 1
                m = quarterly_months[0]
            else:
                m = quarterly_months[idx]
        return y, m

    y, m = target_date.year, target_date.month
    expiry = get_expiry_date(y, m)
    if target_date > expiry:
        m += 1
        if m > 12:
            m = 1
            y += 1
    return y, m
