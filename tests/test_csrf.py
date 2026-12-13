"""CSRF 방어 미들웨어 검증."""
import pytest
from fastapi.testclient import TestClient

import main


@pytest.fixture(scope="module")
def client():
    return TestClient(main.app)


def test_cross_origin_post_is_blocked(client):
    response = client.post(
        "/api/user/cart/sync",
        json={"cart": []},
        headers={"Origin": "https://evil.example"},
    )
    assert response.status_code == 403


def test_cross_site_fetch_metadata_is_blocked(client):
    response = client.post(
        "/api/user/cart/sync",
        json={"cart": []},
        headers={"Origin": "http://testserver", "Sec-Fetch-Site": "cross-site"},
    )
    assert response.status_code == 403


def test_same_origin_post_passes_csrf_layer(client):
    response = client.post(
        "/api/user/cart/sync",
        json={"cart": []},
        headers={"Origin": "http://testserver"},
    )
    # 세션이 없어 401이지만, CSRF 미들웨어(403)에서 막히지는 않아야 한다.
    assert response.status_code != 403


def test_payment_gateway_callback_is_exempt(client):
    response = client.post(
        "/api/payment/fail",
        headers={"Origin": "https://pay.example.com"},
        follow_redirects=False,
    )
    assert response.status_code != 403
