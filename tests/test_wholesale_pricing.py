"""도매 주문 금액 서버 재계산 로직 검증."""
import pytest

from api.payment_common import _compute_wholesale_order

ITEMS = {
    "a": {"name": "A", "wsPrice": 24000, "price": 50000},
    "b": {"name": "B", "wsPrice": 99000, "price": 200000},
    "c": {"name": "C", "price": 30000},
}


@pytest.mark.parametrize(
    "cart, expected_amount",
    [
        # web.md 예시 1: 24,000원 x 5개 = 120,000 → 수량 할인 5% → 114,000
        ([{"id": "a", "quantity": 5}], 114000),
        # web.md 예시 2: 99,000원 x 4개 = 396,000 → 금액 할인 5% → 376,200
        ([{"id": "b", "quantity": 4}], 376200),
        # web.md 예시 3: 99,000원 x 5개 = 495,000 → 수량+금액 10% → 445,500
        ([{"id": "b", "quantity": 5}], 445500),
        # 조건 미충족: 할인 없음
        ([{"id": "c", "quantity": 1}], 30000),
    ],
)
def test_wholesale_discount_examples(cart, expected_amount):
    result = _compute_wholesale_order(cart, ITEMS)
    assert result is not None
    _, amount, raw_amount, discount_amount = result
    assert amount == expected_amount
    assert raw_amount - discount_amount == amount


def test_client_unit_price_is_ignored():
    """클라이언트가 단가를 1원으로 위조해도 서버 도매가로 재계산해야 한다."""
    result = _compute_wholesale_order([{"id": "a", "quantity": 5, "unit_price": 1}], ITEMS)
    assert result is not None
    sanitized_cart, amount, _, _ = result
    assert sanitized_cart[0]["unit_price"] == 24000
    assert sanitized_cart[0]["total_price"] == 120000
    assert amount == 114000


def test_ws_price_falls_back_to_price():
    result = _compute_wholesale_order([{"id": "c", "quantity": 2}], ITEMS)
    assert result is not None
    assert result[0][0]["unit_price"] == 30000


@pytest.mark.parametrize(
    "cart",
    [
        [],
        [{"id": "unknown", "quantity": 1}],
        [{"id": "a", "quantity": 0}],
        [{"id": "a", "quantity": -3}],
        [{"id": "a", "quantity": "abc"}],
        [{"id": "", "quantity": 1}],
        ["not-a-dict"],
    ],
)
def test_invalid_cart_is_rejected(cart):
    assert _compute_wholesale_order(cart, ITEMS) is None
