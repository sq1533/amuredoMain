"""네이버/카카오 공통 소셜 로그인 처리(_complete_social_login) 검증."""
import asyncio
from datetime import date

import api.user as user_module
from api.user import _complete_social_login


class FakeSnapshot:
    def __init__(self, data):
        self._data = data

    @property
    def exists(self):
        return self._data is not None

    def to_dict(self):
        return self._data


class FakeDocRef:
    def __init__(self, data=None):
        self.data = data

    def get(self):
        return FakeSnapshot(self.data)

    def set(self, data):
        self.data = data


class FakeFirestore:
    def __init__(self, users):
        self._users = users

    def collection(self, name):
        assert name == "general_users"
        collections = self._users

        class _Col:
            def document(self_inner, doc_id):
                return collections.setdefault(doc_id, FakeDocRef())

        return _Col()


class FakeRequest:
    def __init__(self, session=None):
        self.session = dict(session or {})


class FakeRtdbRef:
    def __init__(self, data):
        self._data = data

    def get(self):
        return self._data


def _run_login(users, session, **kwargs):
    cart_data = kwargs.pop("cart_data", None)
    fake_db = FakeFirestore(users)
    original_client = user_module.firestore.client
    original_ref = user_module.rtdb.reference
    user_module.firestore.client = lambda: fake_db
    user_module.rtdb.reference = lambda path: FakeRtdbRef(cart_data)
    try:
        request = FakeRequest(session)
        kwargs.setdefault("email", "me@example.com")
        kwargs.setdefault("name", "테스트")
        kwargs.setdefault("mobile", "01012345678")
        kwargs.setdefault("birthyear", str(date.today().year - 30))
        kwargs.setdefault("birthday", "01-01")
        kwargs.setdefault("provider", "naver")
        response = asyncio.run(_complete_social_login(request, **kwargs))
        return response, request.session, fake_db
    finally:
        user_module.firestore.client = original_client
        user_module.rtdb.reference = original_ref


def test_existing_member_logs_in_and_loads_cart():
    users = {"me@example.com": FakeDocRef({"role": "general"})}
    response, session, _ = _run_login(
        users, {"social_next": "/general/cart", "social_agree": True}, cart_data=[{"id": "A1"}]
    )

    assert response.status_code in (302, 307)
    assert response.headers["location"] == "/general/cart"
    assert session == {"user_id": "me@example.com", "user_role": "general", "is_wholesale": False}
    cookies = [v.decode() for k, v in response.raw_headers if k.lower() == b"set-cookie"]
    assert any("amuredo_role=general" in c for c in cookies)
    assert any("general_cart=" in c for c in cookies)


def test_new_member_requires_agreement():
    users = {"me@example.com": FakeDocRef()}
    response, session, _ = _run_login(users, {})

    assert response.headers["location"] == "/login?error=agreement_required"
    assert "user_id" not in session


def test_new_member_under_14_is_blocked():
    users = {"me@example.com": FakeDocRef()}
    response, session, _ = _run_login(
        users,
        {"social_agree": True},
        birthyear=str(date.today().year - 10),
        birthday="01-01",
    )

    assert response.headers["location"] == "/login?error=under_14"
    assert "user_id" not in session


def test_new_member_signup_creates_user_and_redirects():
    users = {"me@example.com": FakeDocRef()}
    response, session, db = _run_login(users, {"social_agree": True}, provider="kakao")

    assert response.headers["location"] == "/?signup=success"
    assert session["user_role"] == "general"
    created = db.collection("general_users").document("me@example.com").data
    assert created["provider"] == "kakao"
    assert created["age_year"] == str(date.today().year - 30)
    assert created["terms_agreed"] is True


def test_kakao_without_birthyear_skips_age_rejection():
    """카카오는 생년월일이 없을 때 기존처럼 연령 검증을 생략한다."""
    users = {"me@example.com": FakeDocRef()}
    response, session, _ = _run_login(
        users,
        {"social_agree": True},
        provider="kakao",
        birthyear=None,
        birthday=None,
        check_age_only_with_birthyear=True,
    )

    assert response.headers["location"] == "/?signup=success"
    assert session["user_role"] == "general"
