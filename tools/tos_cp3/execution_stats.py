"""체결 분류와 손절 집행 결과 및 가격 경로의 순수 계산."""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal

from tools.tos_cp3.risk_stats import adverse_diff


def classify_fill(ordered_qty: int, filled_qty: int | None) -> str:
    """주문 수량과 체결 수량으로 체결 상태를 분류한다."""
    if type(ordered_qty) is bool or ordered_qty <= 0:
        raise ValueError("ordered_qty must be positive")
    if filled_qty is None:
        return "UNKNOWN"
    if type(filled_qty) is bool or filled_qty < 0:
        raise ValueError("filled_qty must be nonnegative")
    if filled_qty == 0:
        return "UNFILLED"
    if filled_qty < ordered_qty:
        return "PARTIAL"
    return "FULL"


def fill_state_counts(
    fills: Sequence[tuple[int, int | None]],
) -> dict[str, int]:
    """체결 상태별 개수를 정해진 키 순서로 반환한다."""
    counts = {"full": 0, "partial": 0, "unfilled": 0, "unknown": 0}
    for ordered_qty, filled_qty in fills:
        counts[classify_fill(ordered_qty, filled_qty).lower()] += 1
    return counts


def same_side_retry_count_estimated(
    sends: Sequence[tuple[str, int | None]],
) -> int:
    """같은 방향의 미체결 직후 전송 횟수로 재시도를 추정한다."""
    count = 0
    for index, (side, filled_qty) in enumerate(sends):
        if side not in ("BUY", "SELL"):
            raise ValueError(f"unsupported side: {side!r}")
        if type(filled_qty) is bool:
            raise ValueError("filled_qty must not be bool")
        if index == 0:
            continue
        previous_side, previous_filled_qty = sends[index - 1]
        if side == previous_side and previous_filled_qty == 0:
            count += 1
    return count


def stop_execution(
    *,
    stop_fired: bool,
    sent: bool,
    ordered_qty: int | None,
    filled_qty: int | None,
    query_failed: bool,
) -> str | None:
    """손절 발화와 전송 및 체결 관측을 게이트 판정값으로 변환한다."""
    if type(ordered_qty) is bool or (
        ordered_qty is not None and ordered_qty <= 0
    ):
        raise ValueError("ordered_qty must be positive")
    if type(filled_qty) is bool or (filled_qty is not None and filled_qty < 0):
        raise ValueError("filled_qty must be nonnegative")
    if not stop_fired:
        return "UNOBSERVED"
    # SAFETY: 보내지 않은 주문에는 조회 실패가 없다 — query_failed 를 먼저 보면 나가지도 않은 손절이 「결과를 모른다」로 적혀, 집행이 멎은 사실이 조회 실패로 읽힌다
    if not sent:
        return "NOT_SENT"
    if query_failed:
        return "QUERY_FAILED"
    if filled_qty is not None:
        if filled_qty == 0:
            return "UNFILLED"
        if ordered_qty is not None:
            return "OBSERVED" if filled_qty >= ordered_qty else "PARTIAL"
    # SAFETY: 체결 수량을 모르거나 주문 수량을 몰라 부분·전량을 가를 수 없는 전송은 값을 만들지 않는다 — OBSERVED 로 적으면 결과를 모르는 손절이 집행 성공으로 보고된다
    return None


def price_path(
    side: str,
    decision_price: Decimal | None,
    sent_price: Decimal | None,
    fill_price: Decimal | None,
) -> dict[str, Decimal | None]:
    """결정가에서 전송가, 전송가에서 체결가까지의 불리한 차이를 계산한다."""
    decision_to_send_krw = decision_to_send_bp = None
    if decision_price is not None and sent_price is not None:
        decision_to_send_krw, decision_to_send_bp = adverse_diff(
            side, decision_price, sent_price
        )

    send_to_fill_krw = send_to_fill_bp = None
    if sent_price is not None and fill_price is not None:
        send_to_fill_krw, send_to_fill_bp = adverse_diff(side, sent_price, fill_price)

    return {
        "decision_to_send_krw": decision_to_send_krw,
        "decision_to_send_bp": decision_to_send_bp,
        "send_to_fill_krw": send_to_fill_krw,
        "send_to_fill_bp": send_to_fill_bp,
    }
