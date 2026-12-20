"""Firebase 초기화 옵션(ADC 폴백) 및 DB 미연결 시 카테고리 페이지 처리 검증."""
import json

from starlette.requests import Request

import main


def make_request(path):
    return Request({
        "type": "http",
        "method": "GET",
        "path": path,
        "root_path": "",
        "query_string": b"",
        "headers": [],
        "scheme": "http",
        "server": ("testserver", 80),
    })


class FakeQuery:
    def __init__(self, docs):
        self._docs = docs

    def limit(self, count):
        return self

    def stream(self):
        return list(self._docs)


class FakeCollection:
    def __init__(self, docs):
        self._docs = docs

    def where(self, field, op, value):
        return FakeQuery(self._docs)


class FakeDb:
    def __init__(self, docs):
        self._docs = docs

    def collection(self, name):
        return FakeCollection(self._docs)


def test_load_firebase_options_reads_config_file(tmp_path, monkeypatch):
    cfg = tmp_path / "firebase_config.json"
    cfg.write_text(json.dumps({"databaseURL": "https://file-rtdb.example.com"}), encoding="utf-8")
    monkeypatch.setattr(main, "config_path", str(cfg))

    options = main._load_firebase_options()

    assert options["databaseURL"] == "https://file-rtdb.example.com"


def test_load_firebase_options_falls_back_to_env_and_default(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "config_path", str(tmp_path / "missing.json"))

    monkeypatch.setenv("AMUREDO_RTDB_URL", "https://env-rtdb.example.com")
    assert main._load_firebase_options()["databaseURL"] == "https://env-rtdb.example.com"

    monkeypatch.delenv("AMUREDO_RTDB_URL", raising=False)
    monkeypatch.delenv("FIREBASE_DATABASE_URL", raising=False)
    assert main._load_firebase_options()["databaseURL"] == main.DEFAULT_RTDB_URL


def test_category_page_returns_503_when_db_unavailable(monkeypatch):
    monkeypatch.setattr(main, "db", None)

    response = main.serve_category_page(make_request("/oxford"))

    assert response.status_code == 503
    assert "일시적인 서비스 오류" in response.body.decode("utf-8")


def test_category_page_serves_ready_page_when_no_items(monkeypatch):
    monkeypatch.setattr(main, "db", FakeDb([]))

    response = main.serve_category_page(make_request("/oxford"))

    assert response.status_code == 200
    assert "상품 준비중" in response.body.decode("utf-8")


def test_category_page_serves_list_when_items_exist(monkeypatch):
    monkeypatch.setattr(main, "db", FakeDb([object()]))

    response = main.serve_category_page(make_request("/oxford"))

    assert response.status_code == 200
    assert "categoryGrid" in response.body.decode("utf-8")
