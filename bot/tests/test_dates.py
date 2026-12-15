from datetime import date, datetime

import pytest

from bot.utils.dates import format_jalali_date
from bot.utils.formatters import song_caption


@pytest.mark.parametrize(
    ("gregorian", "expected"),
    [
        ("2024/03/19", "۱۴۰۲/۱۲/۲۹"),
        ("2024/03/20", "۱۴۰۳/۰۱/۰۱"),
        ("2025/03/20", "۱۴۰۳/۱۲/۳۰"),
        ("2026/03/21", "۱۴۰۵/۰۱/۰۱"),
        ("2026/10/18", "۱۴۰۵/۰۷/۲۶"),
        ("2000-01-01", "۱۳۷۸/۱۰/۱۱"),
    ],
)
def test_format_jalali_date_converts_gregorian_dates_and_boundaries(gregorian, expected):
    assert format_jalali_date(gregorian) == expected


def test_format_jalali_date_accepts_iso_datetime_with_timezone():
    assert format_jalali_date("2026-10-18T23:59:59+00:00") == "۱۴۰۵/۰۷/۲۶"


def test_format_jalali_date_accepts_python_date_objects():
    assert format_jalali_date(date(2026, 10, 18)) == "۱۴۰۵/۰۷/۲۶"
    assert format_jalali_date(datetime(2026, 10, 18, 23, 59)) == "۱۴۰۵/۰۷/۲۶"


@pytest.mark.parametrize(
    "invalid_date",
    ["", None, "not-a-date", "2024/02/30", "۱۴۰۳/۰۱/۰۱"],
)
def test_format_jalali_date_rejects_missing_malformed_and_non_gregorian_dates(invalid_date):
    assert format_jalali_date(invalid_date) == ""


def test_song_caption_displays_persian_jalali_date_from_legacy_rest_field():
    caption = song_caption(
        {
            "title": "نمونه",
            "date_jalali": "2026/10/18",
            # The REST `date` value can be a different UTC calendar day; prefer
            # the existing site-local `date_jalali` field for display.
            "date": "2026-10-17 22:00:00",
        }
    )

    assert "📅 انتشار: ۱۴۰۵/۰۷/۲۶" in caption
    assert "2026" not in caption


def test_song_caption_falls_back_to_rest_date_when_legacy_field_is_invalid():
    caption = song_caption(
        {"title": "نمونه", "date_jalali": "invalid", "date": "2026-10-18T00:00:00Z"}
    )

    assert "📅 انتشار: ۱۴۰۵/۰۷/۲۶" in caption


def test_song_caption_omits_unparseable_publication_date():
    caption = song_caption({"title": "نمونه", "date_jalali": "invalid", "date": ""})

    assert "📅 انتشار:" not in caption
