"""일반 고객 온라인 주문 조회/생성 검증."""
import asyncio
from unittest.mock import patch

from fastapi import BackgroundTasks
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


class FakeDoc:
    def __init__(self, data=None):
        self._data = data

    @property
    def exists(self):
        return self._data is not None

    def to_dict(self):
        return self._data or {}


class FakeDocRef:
    def __init__(self, data=None):
        self._data = data

    def get(self):
        return FakeDoc(self._data)


class FakeUsersCollection:
    def __init__(self, users):
        self._users = users

    def document(self, doc_id):
        return FakeDocRef(self._users.get(doc_id))


class FakeFs:
    def __init__(self, users):
        self._users = users

    def collection(self, name):
        assert name == "general_users"
        return FakeUsersCollection(self._users)


def make_json_request(session, body):
    request = Request({"type": "http", "method": "POST", "path": "/", "headers": [], "session": session})

    async def _json():
        return body

    request.json = _json
    return request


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

UNIFIED_ORDER = {
    "status": "배송중",
    "amount": 129000,
    "createdAt": "2024-03-01T10:00:00",
    "paidAt": "2024-03-01T10:01:00",
    "method": "KAKAOPAY",
    "cart": [
        {"id": "A1", "name": "안경 A", "unit_price": 129000, "quantity": 1, "total_price": 129000},
    ],
    "customer": {"email": "me@example.com", "name": "나", "phone": "01012345678"},
    "shipping": {"postcode": "08800", "address": "서울시 관악구", "detailAddress": "1층"},
    "courier": "CJ대한통운",
    "trackingNumber": "123456789012",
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
    # 레거시(items) 주문도 cart 스냅샷 형태로 반환
    assert first["cart"][0]["name"] == "테스트 안경"
    assert first["cart"][0]["unit_price"] == 10000
    assert first["amount"] == 10000


def test_load_general_orders_returns_unified_fields():
    with patch.object(general_orders.rtdb, "reference", lambda path: FakeRef({"GORD9": UNIFIED_ORDER})):
        orders = general_orders._load_general_orders("me@example.com")

    assert len(orders) == 1
    order = orders[0]
    assert order["cart"][0]["name"] == "안경 A"
    assert order["shipping"] == {"postcode": "08800", "address": "서울시 관악구", "detailAddress": "1층"}
    assert order["trackingNumber"] == "123456789012"
    assert order["courier"] == "CJ대한통운"
    assert order["customer"] == {"name": "나", "phone": "01012345678"}


def test_pending_general_order_saves_unified_record():
    writes = {}

    class RecordingRef(FakeRef):
        def __init__(self, path):
            super().__init__()
            self._path = path

        def set(self, data):
            writes[self._path] = data

    users = {"me@naver.com": {"name": "홍길동", "phoneNumber": "01000000000"}}
    with patch.object(general_orders.rtdb, "reference", lambda path: RecordingRef(path)), \
            patch.object(general_orders.firestore, "client", lambda: FakeFs(users)), \
            patch.object(general_orders, "_get_items_map_from_any_col",
                         lambda db, ids: {"A1": {"name": "안경 A", "price": 89000}}):
        response = asyncio.run(general_orders.create_pending_general_order(make_json_request(
            {"user_id": "me@naver.com"},
            {
                "items": ["A1"],
                "address": "서울시 관악구",
                "detailAddress": "1층",
                "postcode": "08800",
                "phone": "01012345678",
            },
        )))

    assert response["status"] == "success"
    path, record = next(iter(writes.items()))
    assert path.startswith("booking_orders/GORD")
    assert record["amount"] == 89000
    assert record["cart"] == [
        {"id": "A1", "name": "안경 A", "unit_price": 89000, "quantity": 1, "total_price": 89000}
    ]
    assert record["shipping"] == {"postcode": "08800", "address": "서울시 관악구", "detailAddress": "1층"}
    assert record["customer"] == {"name": "홍길동", "phone": "01012345678", "email": "me@naver.com"}
    assert record["status"] == "결제대기"
    assert "items" not in record


class FakeClaimRtdb:
    def __init__(self, orders):
        self.orders = orders

    def reference(self, path):
        if path == "booking_orders":
            return FakeRef(self.orders)
        if path.startswith("booking_orders/"):
            order_id = path.split("/", 1)[1]
            orders = self.orders

            class OrderRef:
                def get(self_inner):
                    return orders.get(order_id)

                def update(self_inner, data):
                    orders.setdefault(order_id, {}).update(data)

            return OrderRef()
        return FakeRef(None)


def _run_claim(status):
    orders = {
        "G1": {
            "status": status,
            "amount": 50000,
            "bookingId": "DIRECT-1",
            "customer": {"email": "me@naver.com", "name": "나", "phone": "010"},
        }
    }
    fake_rtdb = FakeClaimRtdb(orders)
    with patch.object(general_orders.rtdb, "reference", fake_rtdb.reference), \
            patch.object(general_orders, "send_telegram_message", lambda *a, **k: None):
        request = make_json_request({"user_id": "me@naver.com"}, {"orderId": "G1"})
        response = asyncio.run(
            general_orders._handle_general_order_claim(request, BackgroundTasks(), "취소", "🚨")
        )
    return response, orders


def test_claim_allowed_for_shipping_status():
    response, orders = _run_claim("배송중")
    assert response["status"] == "success"
    assert orders["G1"]["status"] == "취소 요청 완료"


def test_claim_blocked_for_pending_order():
    response, orders = _run_claim("결제대기")
    assert response.status_code == 400
    assert orders["G1"]["status"] == "결제대기"


def test_general_orders_requires_login():
    request = Request({"type": "http", "method": "GET", "path": "/", "headers": [], "session": {}})
    response = general_orders.get_general_orders(request)
    assert response.status_code == 403


def test_pending_general_order_requires_login():
    request = make_json_request({}, {})
    response = asyncio.run(general_orders.create_pending_general_order(request))
    assert response.status_code == 403
