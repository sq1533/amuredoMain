"""문의 접수(/api/contact): Storage 이미지 업로드 + RTDB 저장 + 백그라운드 텔레그램 알림 검증."""
import json

import pytest
from fastapi.testclient import TestClient

import main


class FakeBlob:
    def __init__(self, bucket, path):
        self._bucket = bucket
        self.path = path

    def upload_from_string(self, content, content_type=None):
        if self._bucket.fail_path_contains and self._bucket.fail_path_contains in self.path:
            raise RuntimeError("upload failed")
        self._bucket.objects[self.path] = {"content": content, "content_type": content_type}

    def delete(self):
        self._bucket.objects.pop(self.path, None)


class FakeBucket:
    def __init__(self):
        self.objects = {}
        self.fail_path_contains = None

    def blob(self, path):
        return FakeBlob(self, path)


class FakeRecordRef:
    def __init__(self, store, key):
        self._store = store
        self.key = key

    def set(self, data):
        self._store[self.key] = data

    def update(self, data):
        self._store[self.key].update(data)


class FakeInquiryRoot:
    def __init__(self, store):
        self._store = store
        self._pushed = 0

    def push(self):
        self._pushed += 1
        return FakeRecordRef(self._store, f"inquiry{self._pushed}")


class FakeRtdb:
    def __init__(self):
        self.inquiries = {}
        self._root = FakeInquiryRoot(self.inquiries)

    def reference(self, path):
        if path == "inquiries":
            return self._root
        if path.startswith("inquiries/"):
            return FakeRecordRef(self.inquiries, path.split("/", 1)[1])
        raise AssertionError(f"예상치 못한 RTDB 경로: {path}")


class FakeResponse:
    def __init__(self, ok=True):
        self.ok = ok

    def raise_for_status(self):
        if not self.ok:
            raise RuntimeError("telegram api error")


@pytest.fixture
def contact_env(monkeypatch):
    rtdb = FakeRtdb()
    bucket = FakeBucket()
    notified = []
    monkeypatch.setattr(main.rtdb, "reference", rtdb.reference)
    monkeypatch.setattr(main, "_get_storage_bucket", lambda: bucket)
    monkeypatch.setattr(main, "_notify_contact_inquiry", lambda *args: notified.append(args))
    return TestClient(main.app), rtdb, bucket, notified


FILES = [
    ("images", ("photo.jpg", b"\xff\xd8\xffjpegdata", "image/jpeg")),
    ("images", ("scan.PNG", b"\x89PNGpngdata", "image/png")),
]
MESSAGE = "안녕하세요, 안경 문의드립니다."


def _post_contact(client, message=MESSAGE, files=None):
    data = {"email": "guest@naver.com", "message": message, "consent": "true"}
    if files is None:
        files = FILES
    return client.post("/api/contact", data=data, files=files)


def test_contact_saves_inquiry_and_images(contact_env):
    client, rtdb, bucket, notified = contact_env
    response = _post_contact(client)

    assert response.json()["status"] == "success"
    assert len(rtdb.inquiries) == 1
    inquiry_id, record = next(iter(rtdb.inquiries.items()))
    assert record["email"] == "guest@naver.com"
    assert record["message"] == MESSAGE
    assert record["status"] == "new"
    assert record["imageCount"] == 2
    assert [img["name"] for img in record["images"]] == ["photo.jpg", "scan.PNG"]
    assert [img["contentType"] for img in record["images"]] == ["image/jpeg", "image/png"]

    prefix = f"contact/{record['createdAt'][:7].replace('-', '')}/{inquiry_id}"
    assert sorted(bucket.objects) == [f"{prefix}/01_photo.jpg", f"{prefix}/02_scan.png"]
    assert bucket.objects[f"{prefix}/01_photo.jpg"]["content"] == b"\xff\xd8\xffjpegdata"
    assert bucket.objects[f"{prefix}/02_scan.png"]["content_type"] == "image/png"

    assert len(notified) == 1
    assert notified[0][0] == inquiry_id
    assert len(notified[0][3]) == 2


def test_contact_without_images_skips_storage(contact_env, monkeypatch):
    client, rtdb, _, _ = contact_env

    def _should_not_be_called():
        raise AssertionError("이미지가 없으면 Storage를 조회하지 않아야 합니다.")

    monkeypatch.setattr(main, "_get_storage_bucket", _should_not_be_called)
    response = _post_contact(client, files=[])

    assert response.json()["status"] == "success"
    record = next(iter(rtdb.inquiries.values()))
    assert record["imageCount"] == 0
    assert record["images"] == []


def test_contact_upload_failure_rolls_back(contact_env):
    client, rtdb, bucket, notified = contact_env
    bucket.fail_path_contains = "02_"

    response = _post_contact(client)

    assert response.json()["status"] == "error"
    assert rtdb.inquiries == {}
    assert bucket.objects == {}
    assert notified == []


def test_contact_rejects_url_message(contact_env):
    client, rtdb, bucket, notified = contact_env

    response = _post_contact(client, message="자세한 내용은 https://example.com 참고 부탁드립니다.")

    assert response.json()["status"] == "error"
    assert rtdb.inquiries == {}
    assert bucket.objects == {}
    assert notified == []


def test_safe_object_name_keeps_extension_for_korean_filename():
    assert main._safe_object_name("두번째.png") == "image.png"
    assert main._safe_object_name("test photo.jpg") == "test_photo.jpg"
    assert main._safe_object_name("...") == "image"


def test_notify_contact_inquiry_uses_album_and_marks_sent(monkeypatch):
    rtdb = FakeRtdb()
    rtdb.inquiries["inquiry1"] = {"email": "guest@naver.com"}
    calls = []
    monkeypatch.setattr(main.rtdb, "reference", rtdb.reference)
    monkeypatch.setattr(main, "TELEGRAM_BOT_TOKEN", "token")
    monkeypatch.setattr(main, "TELEGRAM_CHAT_ID", "-100")
    monkeypatch.setattr(main.requests, "post", lambda url, **kwargs: calls.append((url, kwargs)) or FakeResponse(True))

    main._notify_contact_inquiry(
        "inquiry1",
        "guest@naver.com",
        "문의내용",
        [("a.jpg", "image/jpeg", b"a"), ("b.jpg", "image/jpeg", b"b")],
    )

    assert calls[0][0].endswith("/sendMessage")
    assert "접수번호: inquiry1" in calls[0][1]["data"]["text"]
    assert calls[1][0].endswith("/sendMediaGroup")
    media = json.loads(calls[1][1]["data"]["media"])
    assert [m["media"] for m in media] == ["attach://photo0", "attach://photo1"]
    assert rtdb.inquiries["inquiry1"]["notifyStatus"] == "sent"


def test_notify_contact_inquiry_single_image_and_failure(monkeypatch):
    rtdb = FakeRtdb()
    rtdb.inquiries["inquiry1"] = {"email": "guest@naver.com"}
    calls = []

    def fake_post(url, **kwargs):
        calls.append(url)
        return FakeResponse(ok=not url.endswith("/sendPhoto"))

    monkeypatch.setattr(main.rtdb, "reference", rtdb.reference)
    monkeypatch.setattr(main, "TELEGRAM_BOT_TOKEN", "token")
    monkeypatch.setattr(main, "TELEGRAM_CHAT_ID", "-100")
    monkeypatch.setattr(main.requests, "post", fake_post)

    main._notify_contact_inquiry("inquiry1", "guest@naver.com", "문의내용", [("a.jpg", "image/jpeg", b"a")])

    assert calls[0].endswith("/sendMessage")
    assert calls[1].endswith("/sendPhoto")
    assert rtdb.inquiries["inquiry1"]["notifyStatus"] == "failed"
