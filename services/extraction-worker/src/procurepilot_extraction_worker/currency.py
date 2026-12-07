from __future__ import annotations

import re
import unicodedata
from decimal import Decimal

from procurepilot_extraction_worker.validation import decimal_from_extracted

_EGP_MARKER = re.compile(
    r"(?<![^\W\d_])(?:جنيه\s+مصري|جنيه|ج\.م\.?|L\.E\.|LE|EGP)(?![^\W\d_])",
    re.IGNORECASE,
)
_SAR_MARKER = re.compile(
    # SR is case-sensitive and must touch an amount on the same line: "Sr." is a
    # common serial-number header, not evidence of Saudi riyals.
    r"(?<![^\W\d_])(?:ر\.\s*س\.?|ريال\s+سعودي|SAR|"
    r"(?-i:SR)(?=[ \t]*\d)|(?<=\d)[ \t]*(?-i:SR))(?![^\W\d_])",
    re.IGNORECASE,
)
_EUR_MARKER = re.compile(
    # "euro"/"euros" must appear right after an amount with a decimal part;
    # non-currency text like "10 Euro pallets" or "Euro 5" must not count.
    r"(?<![^\W\d_])(?:EUR|€)(?![^\W\d_])|"
    r"(?<=\d[.,٫]\d\d)[ \t]*euros?(?![^\W\d_])",
    re.IGNORECASE,
)
_OTHER_MARKER = re.compile(
    r"(?<![^\W\d_])(?:ريال\s+قطري|ريال\s+عُ?ماني|"
    r"USD|GBP|AED|QAR|KWD|BHD|OMR|JPY|CAD|AUD|\$|£)(?![^\W\d_])",
    re.IGNORECASE,
)
# PPS-287: a labelled declaration ("Currency: Egyptian Pound (EGP)", «العملة: جنيه مصري») states
# the document's currency even when every amount is printed bare. Only the currency written right
# after the label's colon counts (optionally followed by a code in brackets): Azure joins table
# cells with spaces, so the next cell's text ("Euro pallets") must never be read as part of it.
_CURRENCY_NAMES = (
    ("EGP", r"egyptian\s+pounds?|جنيه\s+مصري|جنيه(?!\s+[إا]سترليني)|ج\.م\.?|L\.E\.|LE|EGP"),
    ("SAR", r"saudi\s+riyals?|ريال\s+سعودي|ر\.\s*س\.?|SAR"),
    ("EUR", r"euros?|EUR|€"),
    ("USD", r"us\s+dollars?|dollars?|USD|\$"),
    ("GBP", r"pounds?\s+sterling|جنيه\s+[إا]سترليني|GBP|£"),
    ("AED", r"AED"),
    # Anything else written as a currency, including an unknown three-letter code (e.g. CHF).
    ("OTHER", r"ريال\s+قطري|ريال\s+عُ?ماني|[A-Za-z]{3}"),
)
_CURRENCY_EXPR = "|".join(f"(?:{pattern})" for _, pattern in _CURRENCY_NAMES)
_LABELLED = re.compile(
    r"(?<![^\W\d_])(?:currency|العمل[ةه])\s*[:：]\s*"
    rf"(?P<first>{_CURRENCY_EXPR})(?![^\W\d_])"
    rf"(?:\s*\(\s*(?P<second>{_CURRENCY_EXPR})\s*\))?",
    re.IGNORECASE,
)
_CURRENCY_NAME_PATTERNS = tuple(
    (code, re.compile(rf"^(?:{pattern})$", re.IGNORECASE)) for code, pattern in _CURRENCY_NAMES
)
# The currencies amount-adjacent detection resolves; any other declared currency is unresolved.
_DETECTABLE = frozenset({"EGP", "SAR", "EUR"})
_ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")


def detect_currency(text: str, *, labels: bool = True) -> str | None:
    """Return EGP, SAR or EUR from amount-adjacent markers or, unless ``labels`` is off, a
    labelled declaration; any conflict between them, or with another currency, is unknown."""
    currencies = {
        code
        for code, pattern in (("EGP", _EGP_MARKER), ("SAR", _SAR_MARKER), ("EUR", _EUR_MARKER))
        if any(_adjacent_to_number(text, *match.span()) for match in pattern.finditer(text))
    }
    if any(_adjacent_to_number(text, *match.span()) for match in _OTHER_MARKER.finditer(text)):
        return None
    if labels:
        declared = labelled_currencies(text)
        if declared - _DETECTABLE:
            return None
        currencies |= declared
    return currencies.pop() if len(currencies) == 1 else None


def adjacent_currency_codes(text: str) -> set[str]:
    """Currencies printed beside an amount, by code ("OTHER" for one we do not name)."""
    codes = {
        code
        for code, pattern in (("EGP", _EGP_MARKER), ("SAR", _SAR_MARKER), ("EUR", _EUR_MARKER))
        if any(_adjacent_to_number(text, *match.span()) for match in pattern.finditer(text))
    }
    for match in _OTHER_MARKER.finditer(text):
        if _adjacent_to_number(text, *match.span()):
            token = match.group(0).upper()
            codes.add(
                {"$": "USD", "£": "GBP"}.get(
                    token, token if token in {"USD", "GBP", "AED"} else "OTHER"
                )
            )
    return codes


# ISO 4217 codes a supplier might print; any of them anywhere means "not printed bare".
_ISO_CODES = re.compile(
    r"(?<![A-Za-z])(?:AED|AUD|BHD|BRL|CAD|CHF|CNY|DKK|DZD|EGP|EUR|GBP|HKD|INR|IQD|JOD|JPY|KRW|"
    r"KWD|LBP|LYD|MAD|NOK|NZD|OMR|PKR|QAR|RUB|SAR|SDG|SEK|SGD|SYP|TND|TRY|USD|YER|ZAR)(?![A-Za-z])"
)
_CURRENCY_WORD = re.compile(
    r"(?<![^\W\d_])(?:currency|currencies|العمل[ةه])(?![^\W\d_])", re.IGNORECASE
)


def mentions_any_currency(text: str) -> bool:
    """True when the text names a currency anywhere, beside an amount or not (PPS-298).

    Deliberately broad: a quote counts as printed without currency only when this is False, and
    a false positive merely leaves its amounts for the reviewer to enter."""
    markers = (_EGP_MARKER, _SAR_MARKER, _EUR_MARKER, _OTHER_MARKER)
    return (
        bool(_ISO_CODES.search(text))
        or bool(_CURRENCY_WORD.search(text))
        or any(pattern.search(text) for pattern in markers)
    )


def labelled_currencies(text: str) -> set[str]:
    """Currencies named by a "Currency:" / «العملة:» label, by code ("OTHER" for any other).

    Each value takes the first pattern it matches, in `_CURRENCY_NAMES` order."""
    found: set[str] = set()
    for label in _LABELLED.finditer(text):
        for value in (label["first"], label["second"]):
            if value:
                found.add(
                    next(code for code, pattern in _CURRENCY_NAME_PATTERNS if pattern.match(value))
                )
    return found


def parse_localised_decimal(value: str | int | Decimal) -> Decimal:
    """Parse Western or Arabic-Indic digits and Arabic separators without float conversion."""
    if isinstance(value, Decimal):
        return value
    text = str(value).translate(_ARABIC_DIGITS).replace("٫", ".").replace("٬", "")
    text = text.replace("−", "-").replace("﹣", "-").strip()
    text = _EUR_MARKER.sub("", _SAR_MARKER.sub("", _EGP_MARKER.sub("", text))).strip()
    # Leave ASCII separators intact so the established import parser can reject
    # ambiguous comma-only values (for example, "1,234") consistently.
    return decimal_from_extracted(text)


def _adjacent_to_number(text: str, start: int, end: int) -> bool:
    before = text[:start].rstrip()
    after = text[end:].lstrip()
    return bool((before and _is_digit(before[-1])) or (after and _is_digit(after[0])))


def _is_digit(char: str) -> bool:
    return char.isdigit() or unicodedata.category(char) == "Nd"
