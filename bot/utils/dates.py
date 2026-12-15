"""Date formatting helpers for the Persian-language bot."""

import re
from datetime import date as GregorianDate
from datetime import datetime

import jdatetime

_GREGORIAN_DATE_RE = re.compile(
    r"^(?P<year>[0-9]{4})[/-](?P<month>[0-9]{1,2})[/-](?P<day>[0-9]{1,2})(?:$|[ Tt])"
)
_PERSIAN_DIGITS = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")


def format_jalali_date(value) -> str:
    """Convert a Gregorian date to Persian-digit Solar Hijri ``YYYY/MM/DD``.

    The existing REST field named ``date_jalali`` currently contains a Gregorian
    date (``YYYY/MM/DD``); parse that legacy value client-side without changing
    the API response shape.
    """
    if isinstance(value, datetime):
        gregorian = value.date()
    elif isinstance(value, GregorianDate):
        gregorian = value
    else:
        raw = str(value or "").strip()
        match = _GREGORIAN_DATE_RE.match(raw)
        if not match:
            return ""
        try:
            gregorian = GregorianDate(
                int(match.group("year")),
                int(match.group("month")),
                int(match.group("day")),
            )
        except ValueError:
            return ""

    try:
        jalali = jdatetime.date.fromgregorian(date=gregorian)
    except (OverflowError, ValueError):
        return ""
    return jalali.strftime("%Y/%m/%d").translate(_PERSIAN_DIGITS)
