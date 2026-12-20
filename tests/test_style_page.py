"""STYLE(룩북) 페이지 및 /api/style(support/wood paths) 응답 검증."""
from fastapi.testclient import TestClient

import main


class FakeDoc:
    def __init__(self, data=None):
        self._data = data

    @property
    def exists(self):
        return self._data is not None

    def to_dict(self):
        return self._data


class FakeDocRef:
    def __init__(self, doc):
        self._doc = doc

    def get(self):
        return self._doc


class FakeCollection:
    def __init__(self, docs=None):
        self._docs = docs or {}

    def document(self, doc_id):
        return FakeDocRef(self._docs.get(doc_id, FakeDoc(None)))


class FakeDb:
    def __init__(self, collections):
        self._collections = collections

    def collection(self, name):
        return FakeCollection(self._collections.get(name))


WOOD_DOC = {
    "paths": {
        "01": {
            "date": "261218",
            "model": "Model A",
            "url": "https://example.com/a.webp",
            "desc": "A 착용 이미지",
            "item": "ATO001C1",
        },
        "02": {
            "date": "261220",
            "model": "Model B",
            "url": "https://example.com/b.webp",
            "desc": "B 착용 이미지",
            "item": "ATO002C1",
        },
        "03": {
            "date": "261221",
            "model": "URL 없는 항목",
            "url": "",
            "desc": "",
            "item": "ATO003C1",
        },
        "04": {
            "date": "261220",
            "model": "Model C",
            "url": " https://example.com/c.webp ",
            "desc": "C 착용 이미지",
            "item": "",
        },
    }
}


def test_style_api_reads_support_wood_paths_map(monkeypatch):
    monkeypatch.setattr(main, "db", FakeDb({"support": {"wood": FakeDoc(WOOD_DOC)}}))
    client = TestClient(main.app)

    items = client.get("/api/style").json()["items"]

    # url이 비어 있는 항목(03)은 제외, 날짜(YYMMDD) 내림차순 정렬
    assert [i["key"] for i in items] == ["04", "02", "01"]
    assert [i["id"] for i in items] == ["", "ATO002C1", "ATO001C1"]

    first = items[0]
    assert first["image_url"] == "https://example.com/c.webp"
    assert first["name"] == "Model C"
    assert first["model"] == "Model C"
    assert first["desc"] == "C 착용 이미지"
    assert first["item"] == ""
    assert first["date"] == "261220"


def test_style_api_accepts_paths_list(monkeypatch):
    doc = {"paths": [
        {"date": "261201", "model": "M1", "url": "https://example.com/1.webp", "desc": "", "item": "A1"},
        {"date": "261205", "model": "M2", "url": "https://example.com/2.webp", "desc": "", "item": "A2"},
    ]}
    monkeypatch.setattr(main, "db", FakeDb({"support": {"wood": FakeDoc(doc)}}))
    client = TestClient(main.app)

    items = client.get("/api/style").json()["items"]
    assert [i["id"] for i in items] == ["A2", "A1"]


def test_style_api_missing_document_returns_empty(monkeypatch):
    monkeypatch.setattr(main, "db", FakeDb({}))
    client = TestClient(main.app)

    assert client.get("/api/style").json()["items"] == []


def test_style_page_is_served():
    client = TestClient(main.app)
    response = client.get("/style")
    assert response.status_code == 200
    assert 'id="styleGrid"' in response.text
