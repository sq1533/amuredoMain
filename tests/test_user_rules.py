"""회원 가입 연령 제한 및 예약 슬롯 경계값 검증."""
from datetime import date, timedelta

import pytest

from api.bookings import get_next_hour_slot
from api.user import is_under_14

TODAY = date.today()


def test_age_boundary_exactly_14_today_is_allowed():
    """만 14세가 된 당일은 가입 가능해야 한다."""
    birthday = f"{TODAY.month:02d}-{TODAY.day:02d}"
    assert is_under_14(TODAY.year - 14, birthday) is False


def test_age_boundary_one_day_before_14th_birthday_is_blocked():
    """만 14세 생일 하루 전(만 13세)은 가입이 제한되어야 한다."""
    tomorrow = TODAY + timedelta(days=1)
    birthday = f"{tomorrow.month:02d}-{tomorrow.day:02d}"
    assert is_under_14(TODAY.year - 14, birthday) is True


def test_year_only_fallback_is_conservative():
    """생일 정보가 없으면 연도 차이만으로 보수적으로 판정한다."""
    assert is_under_14(TODAY.year - 14) is True
    assert is_under_14(TODAY.year - 15) is False


@pytest.mark.parametrize("value", ["", None, "abcd", "20o1"])
def test_missing_or_invalid_birthyear_is_blocked(value):
    assert is_under_14(value) is True


@pytest.mark.parametrize(
    "current, expected",
    [
        ("1300", "1400"),
        ("2200", "2300"),
        ("2359", ""),  # 자정을 넘어가는 슬롯은 예약 불가
        ("2300", ""),
        ("2400", ""),
        ("0960", ""),  # 분 단위 오류
        ("140", ""),   # 자릿수 오류
        ("abcd", ""),
        ("", ""),
    ],
)
def test_next_hour_slot_boundaries(current, expected):
    assert get_next_hour_slot(current) == expected
