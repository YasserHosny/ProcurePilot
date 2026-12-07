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
# the document's currency even when every amount is printed bare. Only the label's own value
# counts, so "Currency" elsewhere in a sentence or an address never does.
_LABELLED = re.compile(
    r"(?<![^\W\d_])(?:currency|العمل[ةه])\s*[:：]\s*(?P<value>[^\n\r]{1,40})", re.IGNORECASE
)
_LABEL_NAMES = (
    ("EGP", re.compile(r"(?<![^\W\d_])egyptian\s+pounds?(?![^\W\d_])", re.IGNORECASE)),
    ("SAR", re.compile(r"(?<![^\W\d_])saudi\s+riyals?(?![^\W\d_])", re.IGNORECASE)),
    ("EUR", re.compile(r"(?<![^\W\d_])euros?(?![^\W\d_])", re.IGNORECASE)),
    (
        "OTHER",
        re.compile(r"(?<![^\W\d_])(?:dollars?|pounds?\s+sterling)(?![^\W\d_])", re.IGNORECASE),
    ),
)
_ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")


def detect_currency(text: str) -> str | None:
    """Return EGP, SAR or EUR from amount-adjacent markers or a labelled declaration; any
    conflict between them, or with another currency, is unknown."""
    currencies = {
        code
        for code, pattern in (("EGP", _EGP_MARKER), ("SAR", _SAR_MARKER), ("EUR", _EUR_MARKER))
        if any(_adjacent_to_number(text, *match.span()) for match in pattern.finditer(text))
    }
    declared = labelled_currencies(text)
    currencies |= declared - {"OTHER"}
    if len(currencies) != 1 or "OTHER" in declared:
        return None
    if any(_adjacent_to_number(text, *match.span()) for match in _OTHER_MARKER.finditer(text)):
        return None
    return currencies.pop()


def labelled_currencies(text: str) -> set[str]:
    """Currencies named by a "Currency:" / «العملة:» label; "OTHER" for any we do not support."""
    found: set[str] = set()
    for label in _LABELLED.finditer(text):
        value = label["value"]
        for code, pattern in (("EGP", _EGP_MARKER), ("SAR", _SAR_MARKER), ("EUR", _EUR_MARKER)):
            if pattern.search(value):
                found.add(code)
        for code, pattern in _LABEL_NAMES:
            if pattern.search(value):
                found.add(code)
        if _OTHER_MARKER.search(value):
            found.add("OTHER")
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
