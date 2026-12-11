"""Tests for ``KisOrderWireCodec``."""

from __future__ import annotations

import hashlib
import json
from decimal import Decimal

import pytest
from tos_runtime.transport.kis_mock.codec import (
    KIS_ORDER_CASH_WIRE_FIELDS,
    KisOrderWireCodec,
    KisOrderWireCodecError,
)

from ._seal_fixtures import build_seal

FIELD_MAP = {
    "account": "CANO",
    "instrument": "PDNO",
    "quantity": "ORD_QTY",
    "price": "ORD_UNPR",
}
STATIC_FIELDS = {
    "ACNT_PRDT_CD": "01",
    "ORD_DVSN": "00",
    "EXCG_ID_DVSN_CD": "KRX",
    "SLL_TYPE": "",
    "CNDT_PRIC": "",
}


def test_kis_order_cash_wire_fields_is_exactly_the_nine_n17_fields() -> None:
    assert (
        frozenset(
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
        == KIS_ORDER_CASH_WIRE_FIELDS
    )


def test_encode_produces_deterministic_sorted_no_whitespace_json() -> None:
    seal = build_seal(
        field_map=FIELD_MAP,
        static_body_fields=STATIC_FIELDS,
        account="12345678-01",
        instrument="005930",
        quantity=Decimal("10"),
        price=Decimal("70000"),
    )
    body = KisOrderWireCodec.encode(
        seal, field_map=FIELD_MAP, price_scale=1, static_body_fields=STATIC_FIELDS
    )
    expected = json.dumps(
        {
            "CANO": "12345678",
            "PDNO": "005930",
            "ORD_QTY": "10",
            "ORD_UNPR": "70000",
            "ACNT_PRDT_CD": "01",
            "ORD_DVSN": "00",
            "EXCG_ID_DVSN_CD": "KRX",
            "SLL_TYPE": "",
            "CNDT_PRIC": "",
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("utf-8")
    assert body == expected
    assert b" " not in body


def test_digest_is_sha256_hex() -> None:
    body = b'{"x":"y"}'
    assert KisOrderWireCodec.digest(body) == hashlib.sha256(body).hexdigest()


def test_account_is_read_from_the_sealed_account_coordinate() -> None:
    """(F2) The 'account' dynamic source is ``seal.account`` — the sealed outbound"""
    seal = build_seal(
        field_map=FIELD_MAP, static_body_fields=STATIC_FIELDS, account="33333333-01"
    )
    body = KisOrderWireCodec.encode(
        seal, field_map=FIELD_MAP, price_scale=1, static_body_fields=STATIC_FIELDS
    )
    decoded = json.loads(body)
    assert seal.account == "33333333-01"
    assert decoded["CANO"] == "33333333"


def test_account_is_the_seal_field_never_instrument_key_account() -> None:
    """The codec must use ``seal.account`` even when"""
    seal = build_seal(
        field_map=FIELD_MAP,
        static_body_fields=STATIC_FIELDS,
        account="44444444-01",
        instrument_key_account="55555555-01",
    )
    assert seal.account == "44444444-01"
    assert seal.instrument_key.account == "55555555-01"
    body = KisOrderWireCodec.encode(
        seal, field_map=FIELD_MAP, price_scale=1, static_body_fields=STATIC_FIELDS
    )
    decoded = json.loads(body)
    assert decoded["CANO"] == "44444444"
    assert decoded["CANO"] != "55555555"


def test_quantity_and_price_are_plain_decimal_strings_never_scientific_notation() -> (
    None
):
    seal = build_seal(
        field_map=FIELD_MAP,
        static_body_fields=STATIC_FIELDS,
        quantity=Decimal("100"),
        price=Decimal("1.5E+7"),
    )
    body = KisOrderWireCodec.encode(
        seal, field_map=FIELD_MAP, price_scale=100, static_body_fields=STATIC_FIELDS
    )
    decoded = json.loads(body)
    assert decoded["ORD_QTY"] == "100"
    assert decoded["ORD_UNPR"] == "150000"
    assert "E" not in decoded["ORD_UNPR"] and "e" not in decoded["ORD_UNPR"]


def test_a_x100_sealed_price_goes_out_as_whole_krw() -> None:
    """The defect this pins: every CP-3 tree prices off ``close_x100``, so a 270,000원 close"""
    seal = build_seal(
        field_map=FIELD_MAP,
        static_body_fields=STATIC_FIELDS,
        instrument="005930",
        quantity=Decimal("1"),
        price=Decimal("27000000"),
    )
    body = json.loads(
        KisOrderWireCodec.encode(
            seal, field_map=FIELD_MAP, static_body_fields=STATIC_FIELDS, price_scale=100
        )
    )
    assert body["ORD_UNPR"] == "270000"
    assert body["ORD_QTY"] == "1"


@pytest.mark.parametrize("price", ["27000050", "27000000.5"])
def test_a_price_that_is_not_whole_krw_is_refused_not_rounded(price: str) -> None:
    with pytest.raises(KisOrderWireCodecError, match="not a whole-KRW"):
        KisOrderWireCodec.encode_fields(
            account="12345678-01",
            instrument="005930",
            quantity=Decimal("1"),
            price=Decimal(price),
            field_map=FIELD_MAP,
            static_body_fields=STATIC_FIELDS,
            price_scale=100,
        )


_WIDE = 10**30


def test_a_price_wider_than_the_decimal_context_goes_out_exact() -> None:
    body = json.loads(
        KisOrderWireCodec.encode_fields(
            account="12345678-01",
            instrument="005930",
            quantity=Decimal("1"),
            price=Decimal(_WIDE + 100),
            field_map=FIELD_MAP,
            static_body_fields=STATIC_FIELDS,
            price_scale=100,
        )
    )
    assert body["ORD_UNPR"] == str(10**28 + 1)


@pytest.mark.parametrize("account", ["88888888-01", "8888888801"])
def test_the_sealed_8_2_account_goes_out_as_cano_8_and_the_matching_product_code(
    account: str,
) -> None:
    """KIS official example (order_cash): ``"CANO": "12345678", "ACNT_PRDT_CD": "01"``. Before"""
    body = json.loads(
        KisOrderWireCodec.encode_fields(
            account=account,
            instrument="005930",
            quantity=Decimal("1"),
            price=Decimal("27000000"),
            field_map=FIELD_MAP,
            static_body_fields=STATIC_FIELDS,
            price_scale=100,
        )
    )
    assert body["CANO"] == "88888888"
    assert body["ACNT_PRDT_CD"] == "01"


@pytest.mark.parametrize(
    "account",
    [
        "88888888",
        "888888888-1",
        "88888888-01-",
        "８８８８８８８８０１",
        "acct-compose",
    ],
)
def test_an_account_that_is_not_kis_8_2_is_refused(account: str) -> None:
    with pytest.raises(KisOrderWireCodecError, match="8-2|10 ASCII"):
        KisOrderWireCodec.encode_fields(
            account=account,
            instrument="005930",
            quantity=Decimal("1"),
            price=Decimal("27000000"),
            field_map=FIELD_MAP,
            static_body_fields=STATIC_FIELDS,
            price_scale=100,
        )


def test_a_product_code_that_disagrees_with_the_static_field_is_refused() -> None:
    """Config ACNT_PRDT_CD "01" beside an account ending in "02": two sources for one fact."""
    with pytest.raises(KisOrderWireCodecError, match="ACNT_PRDT_CD does not match"):
        KisOrderWireCodec.encode_fields(
            account="88888888-02",
            instrument="005930",
            quantity=Decimal("1"),
            price=Decimal("27000000"),
            field_map=FIELD_MAP,
            static_body_fields=STATIC_FIELDS,
            price_scale=100,
        )
