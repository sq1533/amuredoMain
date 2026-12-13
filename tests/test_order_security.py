"""주문 소유권·결제 금액 신뢰 경계 검증."""
import asyncio
from unittest.mock import patch

import pytest
from starlette.requests import Request

import api.general_orders as general_orders
import api.orders as orders
import api.payment_common as payment_common


class FakeRef:
    """Realtime Database reference 대역 객체"""

    def __init__(self, data=None):
        self._data = data

    def get(self):
        return self._data

    def set(self, data):
        self._data = data

    def update(self, data):
        self._data.update(data)

    def child(self, key):
        return FakeRef(None)

    def delete(self):
        pass


def make_request(session=None, body=None):
    scope = {
        "type": "http",
        "method": "POST",
        "path": "/",
        "headers": [],
        "session": session or {},
    }

    async def _json():
        return body or {}

    request = Request(scope)
    request.json = _json
    return request


def test_resolve_order_amount_uses_stored_amount():
    order = {"customer": {"email": "me@example.com"}, "amount": 114000, "status": "결제대기"}
    with patch.object(payment_common.rtdb, "reference", lambda path: FakeRef(order)):
        amount, error = payment_common._resolve_order_amount("me@example.com", "ORDER_1")
    assert amount == 114000
    assert error is None


def test_resolve_order_amount_rejects_other_owner_general_order():
    order = {"customer": {"email": "other@example.com"}, "amount": 10000, "status": "결제대기"}
    with patch.object(payment_common.rtdb, "reference", lambda path: FakeRef(order)):
        amount, error = payment_common._resolve_order_amount("me@example.com", "GORD1")
    assert amount is None
    assert error


def test_resolve_order_amount_rejects_already_paid_order():
    order = {"customer": {"email": "me@example.com"}, "amount": 10000, "status": "결제 완료"}
    with patch.object(payment_common.rtdb, "reference", lambda path: FakeRef(order)):
        amount, _ = payment_common._resolve_order_amount("me@example.com", "ORDER_2")
    assert amount is None


def test_resolve_order_amount_rejects_missing_order():
    with patch.object(payment_common.rtdb, "reference", lambda path: FakeRef(None)):
        amount, _ = payment_common._resolve_order_amount("me@example.com", "ORDER_3")
    assert amount is None


def test_general_order_detail_blocks_other_owner():
    """IDOR: 주문 소유자가 아니면 상세 조회를 거부해야 한다."""
    order = {
        "orderId": "GORD999",
        "bookingId": "B1",
        "amount": 10000,
        "items": ["a"],
        "customer": {"name": "타인", "phone": "010", "email": "other@example.com"},
        "status": "결제 완료",
    }
    with patch.object(general_orders.rtdb, "reference", lambda path: FakeRef(order)):
        response = general_orders.get_general_order_detail(make_request({"user_id": "me@example.com"}), "GORD999")
    assert response.status_code == 403


@pytest.mark.parametrize("session", [{}, {"user_id": "me@example.com"}])
def test_pending_order_requires_wholesale_session(session):
    """비로그인/일반 고객 세션은 도매 가주문을 만들 수 없다."""
    response = asyncio.run(
        orders.create_pending_order(make_request(session, {"orderId": "ORDER_4", "cart": []}))
    )
    assert response.status_code == 403
