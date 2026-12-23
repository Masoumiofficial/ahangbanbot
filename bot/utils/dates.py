"""Date formatting helpers for the Persian-language bot."""

import re
from datetime import date as GregorianDate
from datetime import datetime

import jdatetime

_DATE_RE = re.compile(
    r"^(?P<year>[0-9]{4})[-/.](?P<month>[0-9]{1,2})[-/.](?P<day>[0-9]{1,2})(?:$|[ Tt])"
)
_COMPACT_DATE_RE = re.compile(r"^(?P<year>[0-9]{4})(?P<month>[0-9]{2})(?P<day>[0-9]{2})$")
_DIGITS_TO_ASCII = str.maketrans(
    "۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩",
    "01234567890123456789",
)


def _format_ymd(year: int, month: int, day: int) -> str:
    """Format a date with ASCII digits regardless of the input digit system."""
    return f"{int(year):04d}/{int(month):02d}/{int(day):02d}"


def format_jalali_date(value) -> str:
    """Format a WordPress release date as Solar Hijri ``YYYY/MM/DD`` with ASCII digits.

    WordPress may store the track's original release date as a Gregorian date, a
    compact ACF ``Ymd`` value, or an already-Jalali date. Persian and Arabic
    numerals are normalized before parsing. Unparseable values return an empty
    string so callers can omit the date rather than substituting post_date.
    """
    if isinstance(value, datetime):
        gregorian = value.date()
    elif isinstance(value, GregorianDate):
        gregorian = value
    else:
        raw = str(value or "").strip().translate(_DIGITS_TO_ASCII)
        match = _DATE_RE.match(raw) or _COMPACT_DATE_RE.match(raw)
        if not match:
            return ""

        year = int(match.group("year"))
        month = int(match.group("month"))
        day = int(match.group("day"))

        # A 13xx/14xx value is already a Solar Hijri date, not a Gregorian year.
        if 1200 <= year < 1600:
            try:
                jalali = jdatetime.date(year, month, day)
            except (OverflowError, TypeError, ValueError):
                return ""
            return _format_ymd(jalali.year, jalali.month, jalali.day)

        try:
            gregorian = GregorianDate(year, month, day)
        except ValueError:
            return ""

    try:
        jalali = jdatetime.date.fromgregorian(date=gregorian)
    except (OverflowError, ValueError):
        return ""
    return _format_ymd(jalali.year, jalali.month, jalali.day)
