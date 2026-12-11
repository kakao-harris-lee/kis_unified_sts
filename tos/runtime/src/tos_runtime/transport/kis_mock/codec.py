"""``KisOrderWireCodec`` — the single, shared KIS ``order_cash`` wire-body codec (independent"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from decimal import Decimal

from tos.canonical import CanonicalDecimal
from tos.egressgw import SendSeal

from tos_runtime.transport.kis_mock.account import KisAccountError, split_kis_account

__all__ = [
    "KIS_ORDER_CASH_WIRE_FIELDS",
    "KisOrderWireCodec",
    "KisOrderWireCodecError",
    "encode_cancel_fields",
]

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


class KisOrderWireCodecError(Exception):
    """The sealed values cannot be encoded into a KIS ``order_cash`` body this codec will send"""


def _decimal_to_kis_string(value: CanonicalDecimal) -> str:
    """KIS requires numeric body fields as plain (non-scientific) decimal strings."""
    return format(Decimal(value), "f")


def _price_to_kis_string(price: CanonicalDecimal, price_scale: int) -> str:
    """``price / price_scale`` as a whole-KRW string, or refuse."""
    exact = Decimal(price)
    numerator, denominator = exact.as_integer_ratio()
    krw, remainder = divmod(numerator, denominator * price_scale)
    if remainder:
        raise KisOrderWireCodecError(
            f"KisOrderWireCodec: price {price} at scale {price_scale} is "
            f"{exact / price_scale} — not a whole-KRW ORD_UNPR; refusing rather than rounding"
        )
    return str(krw)


_ACCOUNT_PRODUCT_FIELD = "ACNT_PRDT_CD"


def _account_coordinate(seal: SendSeal) -> str:
    """The sealed outbound ``account`` coordinate (review F2) — :attr:`SendSeal.account`, the"""
    return seal.account


class KisOrderWireCodec:
    """Stateless — pure static methods, grouped under one name so a future caller (T2's"""

    @staticmethod
    def encode_fields(
        *,
        account: str,
        instrument: str,
        quantity: CanonicalDecimal,
        price: CanonicalDecimal,
        field_map: Mapping[str, str],
        static_body_fields: Mapping[str, str],
        price_scale: int,
    ) -> bytes:
        """Serialize the four dynamic VALUES + static config into the KIS ``order_cash`` wire"""
        try:
            kis_account = split_kis_account(account)
        except KisAccountError as exc:
            raise KisOrderWireCodecError(f"KisOrderWireCodec: {exc}") from exc
        dynamic_sources: dict[str, str] = {
            "account": kis_account.cano,
            "instrument": instrument,
            "quantity": _decimal_to_kis_string(quantity),
            "price": _price_to_kis_string(price, price_scale),
        }
        fields: dict[str, str] = {
            wire_name: dynamic_sources[source_name]
            for source_name, wire_name in field_map.items()
        }
        for wire_name, literal in static_body_fields.items():
            fields[wire_name] = literal

        if fields[_ACCOUNT_PRODUCT_FIELD] != kis_account.acnt_prdt_cd:
            raise KisOrderWireCodecError(
                "KisOrderWireCodec: static ACNT_PRDT_CD does not match the sealed account's "
                "product code (its last two digits)"
            )

        return json.dumps(
            fields, sort_keys=True, separators=(",", ":"), ensure_ascii=True
        ).encode("utf-8")

    @staticmethod
    def encode(
        seal: SendSeal,
        *,
        field_map: Mapping[str, str],
        static_body_fields: Mapping[str, str],
        price_scale: int,
    ) -> bytes:
        """Serialize the sealed outbound + static config into the KIS ``order_cash`` wire body."""
        return KisOrderWireCodec.encode_fields(
            account=_account_coordinate(seal),
            instrument=seal.instrument_key.instrument,
            quantity=seal.outbound_quantity,
            price=seal.outbound_price,
            field_map=field_map,
            static_body_fields=static_body_fields,
            price_scale=price_scale,
        )

    @staticmethod
    def digest(body_bytes: bytes) -> str:
        """``sha256`` hex digest of already-encoded body bytes (recipe step 4 above)."""
        return hashlib.sha256(body_bytes).hexdigest()


# SAFETY: 취소(02) 하나만 만든다 — 정정(01)을 만들 수 있게 열면 떠 있는 주문의 가격·수량을 약정 흐름 밖에서 바꾸는 전송이 생긴다
_CANCEL_RVSE_CNCL_DVSN_CD = "02"
_CANCEL_QTY_ALL_ORD_YN = "Y"
_CANCEL_ORD_UNPR = "0"


def encode_cancel_fields(
    *,
    account: str,
    original_order_number: str,
    organisation_number: str,
    quantity: CanonicalDecimal,
    ord_dvsn: str,
    excg_id_dvsn_cd: str,
) -> bytes:
    """Serialize one KIS ``order_rvsecncl`` 전량취소 body — the official example's ten [필수]"""
    try:
        kis_account = split_kis_account(account)
    except KisAccountError as exc:
        raise KisOrderWireCodecError(f"encode_cancel_fields: {exc}") from exc
    # SAFETY: 둘 중 하나라도 비면 본문을 만들지 않는다 — 빈 값은 KIS 가 거절할 뿐 아니라, «ACK 에 적히지 않은 주문» 을 취소 대상으로 삼은 배선 실수다 (설계 §2 불변식 1)
    missing = [
        name
        for name, value in (
            ("ORGN_ODNO", original_order_number),
            ("KRX_FWDG_ORD_ORGNO", organisation_number),
        )
        if not value
    ]
    if missing:
        raise KisOrderWireCodecError(
            f"encode_cancel_fields: {missing!r} came from the ACK empty — that order cannot "
            "be cancelled, and an empty [필수] field is not a body this codec will send"
        )
    fields = {
        "CANO": kis_account.cano,
        "ACNT_PRDT_CD": kis_account.acnt_prdt_cd,
        "KRX_FWDG_ORD_ORGNO": organisation_number,
        "ORGN_ODNO": original_order_number,
        "ORD_DVSN": ord_dvsn,
        "RVSE_CNCL_DVSN_CD": _CANCEL_RVSE_CNCL_DVSN_CD,
        "ORD_QTY": _decimal_to_kis_string(quantity),
        "ORD_UNPR": _CANCEL_ORD_UNPR,
        "QTY_ALL_ORD_YN": _CANCEL_QTY_ALL_ORD_YN,
        "EXCG_ID_DVSN_CD": excg_id_dvsn_cd,
    }
    return json.dumps(
        fields, sort_keys=True, separators=(",", ":"), ensure_ascii=True
    ).encode("utf-8")
