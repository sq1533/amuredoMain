"""판매중 여부(event == 'open') 판별 및 상품 API on_sale 노출 검증."""
from fastapi.testclient import TestClient

import main


class FakeDoc:
    def __init__(self, doc_id, data=None):
        self.id = doc_id
        self._data = data

    @property
    def exists(self):
        return self._data is not None

    def to_dict(self):
        return self._data


class FakeQuery:
    def __init__(self, docs):
        self._docs = docs

    def where(self, field, op, value):
        assert op == "=="
        return FakeQuery([d for d in self._docs if (d._data or {}).get(field) == value])

    def limit(self, count):
        return FakeQuery(self._docs[:count])

    def stream(self):
        return list(self._docs)


class FakeCollection:
    def __init__(self, docs):
        self._docs = {d.id: d for d in docs}

    def where(self, field, op, value):
        return FakeQuery(list(self._docs.values())).where(field, op, value)

    def select(self, fields):
        return self

    def stream(self):
        return list(self._docs.values())

    def document(self, doc_id):
        doc = self._docs.get(doc_id)

        class _Ref:
            def get(self_inner):
                return doc or FakeDoc(doc_id, None)

        return _Ref()


class FakeDb:
    def __init__(self, collections):
        self._collections = collections

    def collection(self, name):
        return self._collections.get(name, FakeCollection([]))


DOCS = {
    "item": [
        FakeDoc("A1", {
            "name": "판매중 안경",
            "price": 269000,
            "sort": "oxford",
            "event": "open",
            "paths": ["/static/img/a1.jpg"],
            "desc": "설명",
        }),
    ],
    "item_ato": [
        FakeDoc("B1", {
            "name": "준비중 안경",
            "price": 320000,
            "sort": "chesterfield",
            "event": None,
            "paths": ["/static/img/b1.jpg"],
            "desc": "설명",
        }),
        FakeDoc("B2", {
            "name": "이벤트 표기 안경",
            "price": 300000,
            "sort": "trench",
            "event": "trenchNew",
            "paths": ["/static/img/b2.jpg"],
        }),
    ],
}


def test_is_item_on_sale_only_accepts_open():
    assert main._is_item_on_sale({"event": "open"}) is True
    assert main._is_item_on_sale({"event": " OPEN "}) is True
    for data in ({}, {"event": None}, {"event": ""}, {"event": "trenchNew"}):
        assert main._is_item_on_sale(data) is False


def test_category_items_expose_on_sale(monkeypatch):
    monkeypatch.setattr(main, "db", FakeDb({
        "item": FakeCollection(DOCS["item"]),
        "item_ato": FakeCollection(DOCS["item_ato"]),
    }))
    client = TestClient(main.app)

    on_sale = client.get("/api/items", params={"category": "oxford"}).json()["items"]
    assert [i["on_sale"] for i in on_sale] == [True]

    not_on_sale = client.get("/api/items", params={"category": "chesterfield"}).json()["items"]
    assert [i["on_sale"] for i in not_on_sale] == [False]


def test_detail_and_search_expose_on_sale(monkeypatch):
    monkeypatch.setattr(main, "db", FakeDb({
        "item": FakeCollection(DOCS["item"]),
        "item_ato": FakeCollection(DOCS["item_ato"]),
    }))
    client = TestClient(main.app)

    assert client.get("/api/items/A1").json()["on_sale"] is True
    assert client.get("/api/items/B1").json()["on_sale"] is False

    found = client.get("/api/items/search", params={"q": "안경"}).json()["items"]
    by_id = {i["id"]: i["on_sale"] for i in found}
    assert by_id == {"A1": True, "B1": False, "B2": False}


def test_chesterfield_category_page_serves_item_list(monkeypatch):
    monkeypatch.setattr(main, "db", FakeDb({
        "item_ato": FakeCollection(DOCS["item_ato"]),
    }))
    client = TestClient(main.app)

    response = client.get("/chesterfield")
    assert response.status_code == 200
    assert 'id="categoryGrid"' in response.text


def test_empty_category_page_serves_ready_page(monkeypatch):
    monkeypatch.setattr(main, "db", FakeDb({}))
    client = TestClient(main.app)

    response = client.get("/chesterfield")
    assert response.status_code == 200
    assert "ready-page-title" in response.text
