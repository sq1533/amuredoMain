"""RTDB 이메일 키 정규화 규칙 고정 테스트."""
from api.payment_common import sanitize_email
from api.rtdb_keys import sanitize_cart_key, sanitize_order_key
from api.user import sanitize_email_for_rtdb


def test_cart_key_scheme():
    assert sanitize_cart_key("partner.id@example.com") == "partner_dot_id_at_example_dot_com"


def test_order_key_legacy_scheme():
    assert sanitize_order_key("partner.id@example.com") == "partner,id@example,com"


def test_modules_delegate_to_shared_rules():
    email = "a.b@c.com"
    assert sanitize_email_for_rtdb(email) == sanitize_cart_key(email)
    assert sanitize_email(email) == sanitize_order_key(email)


def test_empty_email_is_safe():
    assert sanitize_cart_key(None) == ""
    assert sanitize_order_key("") == ""
