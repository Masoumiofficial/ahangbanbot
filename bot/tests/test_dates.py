from datetime import date, datetime

import pytest

from bot.utils.dates import format_jalali_date
from bot.utils.formatters import song_caption


@pytest.mark.parametrize(
    ("gregorian", "expected"),
    [
        ("2024/03/19", "1402/12/29"),
        ("2024/03/20", "1403/01/01"),
        ("2025/03/20", "1403/12/30"),
        ("2026/03/21", "1405/01/01"),
        ("2026/10/18", "1405/07/26"),
        ("2000-01-01", "1378/10/11"),
    ],
)
def test_format_jalali_date_converts_gregorian_dates_with_ascii_digits(gregorian, expected):
    assert format_jalali_date(gregorian) == expected


def test_format_jalali_date_accepts_iso_datetime_with_timezone():
    assert format_jalali_date("2026-10-18T23:59:59+00:00") == "1405/07/26"


def test_format_jalali_date_accepts_compact_acf_ymd_release_date():
    assert format_jalali_date("20261018") == "1405/07/26"


def test_format_jalali_date_normalizes_persian_and_arabic_digits():
    assert format_jalali_date("۲۰۲۶/۱۰/۱۸") == "1405/07/26"
    assert format_jalali_date("٢٠٢٦/١٠/١٨") == "1405/07/26"


def test_format_jalali_date_preserves_already_jalali_release_date_with_ascii_digits():
    assert format_jalali_date("۱۴۰۳/۰۱/۰۱") == "1403/01/01"


def test_format_jalali_date_accepts_python_date_objects():
    assert format_jalali_date(date(2026, 10, 18)) == "1405/07/26"
    assert format_jalali_date(datetime(2026, 10, 18, 23, 59)) == "1405/07/26"


@pytest.mark.parametrize(
    "invalid_date",
    ["", None, "not-a-date", "2024/02/30", "۱۴۰۳/۱۳/۰۱", "field_abc123"],
)
def test_format_jalali_date_rejects_missing_malformed_and_non_date_values(invalid_date):
    assert format_jalali_date(invalid_date) == ""


def test_song_caption_displays_original_release_date_not_wordpress_post_date():
    caption = song_caption(
        {
            "title": "نمونه",
            "release_date": "2000-01-01",
            # These legacy REST fields describe the WordPress post, not the track.
            "date_jalali": "2026/10/18",
            "date": "2026-10-17 22:00:00",
        }
    )

    assert "📅 انتشار: 1378/10/11" in caption
    assert "۱۴۰۵/۰۷/۲۶" not in caption
    assert "2026" not in caption


def test_song_caption_normalizes_original_release_date_digits():
    caption = song_caption({"title": "نمونه", "release_date": "۱۴۰۳/۰۱/۰۱"})

    assert "📅 انتشار: 1403/01/01" in caption
    assert "۱۴۰۳" not in caption


def test_song_caption_omits_date_when_original_release_metadata_is_missing():
    caption = song_caption(
        {
            "title": "نمونه",
            "date_jalali": "2026/10/18",
            "date": "2026-10-18T00:00:00Z",
        }
    )

    assert "📅 انتشار:" not in caption
