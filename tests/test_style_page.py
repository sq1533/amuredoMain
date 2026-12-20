"""STYLE(룩북) 페이지 및 /api/style 응답 검증."""
from fastapi.testclient import TestClient

import main


class FakeDoc:
    def __init__(self, doc_id, data):
        self.id = doc_id
        self._data = data

    def to_dict(self):
        return self._data


class FakeQuery:
    def __init__(self, docs):
        self._docs = docs

    def select(self, fields):
        return self

    def stream(self):
        return list(self._docs)


class FakeCollection:
    def __init__(self, docs):
        self._docs = docs

    def select(self, fields):
        return FakeQuery(self._docs)

    def stream(self):
        return list(self._docs)


class FakeDb:
    def __init__(self, collections):
        self._collections = collections

    def collection(self, name):
        return FakeCollection(self._collections.get(name, []))


DOCS = {
    "item": [
        FakeDoc("A1", {
            "name": "아무래도 옥스포드 01",
            "sort": "oxford",
            "event": "open",
            "created_at": "20261010",
            "model": ["https://example.com/a1_1.webp", "https://example.com/a1_2.webp"],
        }),
    ],
    "item_ato": [
        FakeDoc("B1", {
            "name": "안티오크 볼레로 01",
            "sort": "bolero",
            "event": "open",
            "created_at": "20261201",
            "model": ["https://example.com/b1_1.webp"],
        }),
        FakeDoc("B2", {
            "name": "안티오크 준비중 01",
            "sort": "chesterfield",
            "event": None,
            "created_at": "20261220",
            "model": ["https://example.com/b2_1.webp"],
        }),
        FakeDoc("B3", {
            "name": "모델 이미지 없는 상품",
            "sort": "trench",
            "event": "open",
            "created_at": "20261215",
        }),
    ],
}


def test_style_api_returns_only_open_models(monkeypatch):
    monkeypatch.setattr(main, "db", FakeDb({
        "item": DOCS["item"],
        "item_ato": DOCS["item_ato"],
    }))
    client = TestClient(main.app)

    data = client.get("/api/style").json()
    items = data["items"]

    # 판매중이 아닌 상품(B2)과 모델 이미지가 없는 상품(B3)은 제외
    assert {i["id"] for i in items} == {"A1", "B1"}
    assert len(items) == 3  # A1 모델 이미지 2장 + B1 1장
    assert [i["id"] for i in items] == ["B1", "A1", "A1"]  # created_at 내림차순
    assert items[1]["image_url"] == "https://example.com/a1_1.webp"


def test_style_page_is_served():
    client = TestClient(main.app)
    response = client.get("/style")
    assert response.status_code == 200
    assert 'id="styleGrid"' in response.text
