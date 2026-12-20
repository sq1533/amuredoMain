"""load_config_json: 환경변수(JSON) 우선 + database 파일 폴백 검증."""
import importlib
import json

from api import config_loader


def test_env_json_takes_precedence(monkeypatch, tmp_path):
    (tmp_path / "sample.json").write_text(json.dumps({"client_id": "from-file"}), encoding="utf-8")
    monkeypatch.setattr(config_loader, "DATABASE_DIR", str(tmp_path))
    monkeypatch.setenv("AMUREDO_SAMPLE_JSON", json.dumps({"client_id": "from-env"}))

    assert config_loader.load_config_json("sample.json", "AMUREDO_SAMPLE_JSON") == {"client_id": "from-env"}


def test_invalid_env_json_falls_back_to_file(monkeypatch, tmp_path):
    (tmp_path / "sample.json").write_text(json.dumps({"client_id": "from-file"}), encoding="utf-8")
    monkeypatch.setattr(config_loader, "DATABASE_DIR", str(tmp_path))
    monkeypatch.setenv("AMUREDO_SAMPLE_JSON", "{not-json")

    assert config_loader.load_config_json("sample.json", "AMUREDO_SAMPLE_JSON") == {"client_id": "from-file"}


def test_missing_env_and_file_returns_empty(monkeypatch, tmp_path):
    monkeypatch.setattr(config_loader, "DATABASE_DIR", str(tmp_path))
    monkeypatch.delenv("AMUREDO_SAMPLE_JSON", raising=False)

    assert config_loader.load_config_json("sample.json", "AMUREDO_SAMPLE_JSON") == {}


def test_user_module_reads_naver_config_from_env(monkeypatch):
    import api.user as user_module

    monkeypatch.setenv(
        "AMUREDO_NAVER_API_JSON",
        json.dumps(
            {
                "client_id": "env-id",
                "client_secret": "env-secret",
                "redirect_uri": "https://amuredo.shop/api/user/callback/naver",
            }
        ),
    )
    try:
        reloaded = importlib.reload(user_module)
        assert reloaded.NAVER_CLIENT_ID == "env-id"
        assert reloaded.NAVER_CLIENT_SECRET == "env-secret"
        assert reloaded.NAVER_REDIRECT_URI == "https://amuredo.shop/api/user/callback/naver"
    finally:
        monkeypatch.delenv("AMUREDO_NAVER_API_JSON", raising=False)
        importlib.reload(user_module)
