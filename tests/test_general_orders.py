"""일반 고객 온라인 주문 조회/생성 검증."""
import asyncio
from unittest.mock import patch

from starlette.requests import Request

import api.general_orders as general_orders


class FakeRef:
    def __init__(self, data=None):
        self._data = data

    def get(self):
        return self._data

    def set(self, data):
        self._data = data

    def update(self, data):
        self._data.update(data)

    def delete(self):
        pass


ORDERS = {
    "GORD1": {
        "status": "결제 완료",
        "amount": 10000,
        "createdAt": "2024-01-01T10:00:00",
        "items": ["a"],
        "customer": {"email": "me@example.com", "name": "나"},
    },
    "GORD2": {
        "status": "결제대기",
        "amount": 5000,
        "createdAt": "2024-01-02T10:00:00",
        "items": ["a"],
        "customer": {"email": "me@example.com", "name": "나"},
    },
    "GORD3": {
        "status": "결제 완료",
        "amount": 20000,
        "createdAt": "2024-01-03T10:00:00",
        "items": ["a"],
        "customer": {"email": "other@example.com", "name": "남"},
    },
    "GORD4": {
        "status": "취소 요청 완료",
        "amount": 30000,
        "createdAt": "2024-02-01T10:00:00",
        "items": [],
        "customer": {"email": "me@example.com", "name": "나"},
    },
}


def test_load_general_orders_filters_and_sorts():
    with patch.object(general_orders.rtdb, "reference", lambda path: FakeRef(ORDERS)), \
            patch.object(general_orders.firestore, "client", lambda: object()), \
            patch.object(general_orders, "_get_items_map_from_any_col",
                         lambda db, ids: {"a": {"name": "테스트 안경", "price": 10000}}):
        orders = general_orders._load_general_orders("me@example.com")

    ids = [o["orderId"] for o in orders]
    assert ids == ["GORD4", "GORD1"]  # 최신순, 결제대기/타인 주문 제외
    first = orders[1]
    assert first["items"][0]["name"] == "테스트 안경"
    assert first["amount"] == 10000


def test_general_orders_requires_login():
    request = Request({"type": "http", "method": "GET", "path": "/", "headers": [], "session": {}})
    response = general_orders.get_general_orders(request)
    assert response.status_code == 403


def test_pending_general_order_requires_login():
    async def _json():
        return {}

    request = Request({"type": "http", "method": "POST", "path": "/", "headers": [], "session": {}})
    request.json = _json
    response = asyncio.run(general_orders.create_pending_general_order(request))
    assert response.status_code == 403
