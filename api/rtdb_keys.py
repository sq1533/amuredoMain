"""Realtime Database 키 정규화 유틸.

이메일은 RTDB 키로 사용할 수 없는 문자(`.`, `$`, `#`, `[`, `]`, `/`)를 포함하므로
노드 성격에 따라 아래 두 스킴으로 치환합니다. 기존 데이터와의 호환을 위해 두 스킴을
동시에 유지하며, 새 노드를 추가할 때는 반드시 이 모듈의 함수를 사용합니다.

- 장바구니(`cart/`) 노드:  `.` -> `_dot_`, `@` -> `_at_`
- 주문/예약(`ws_orders/`, `booking/`) 노드: `.` -> `,`  (레거시 스킴)
    * `,` 스킴을 바꾸려면 기존 데이터 마이그레이션(키 rename)이 선행되어야 합니다.
"""


def sanitize_cart_key(email: str) -> str:
    """장바구니 노드용 키 (`cart/{key}`)."""
    return (email or "").replace(".", "_dot_").replace("@", "_at_")


def sanitize_order_key(email: str) -> str:
    """주문/예약 노드용 키 (`ws_orders/{key}`, `booking/{key}`)."""
    return (email or "").replace(".", ",")
