"""Conservative document-level VAT evidence, independent of extraction provider."""

import re
from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class VatBasis:
    prices_include_vat: bool
    rate: Decimal
    evidence: str
    confidence: float


_NORMALISE = str.maketrans("٠١٢٣٤٥٦٧٨٩٪", "0123456789%")
_TOTAL = r"(?P<total>(?:الإجمالي|الاجمالي|المجموع|(?:grand\s+)?total)\s+)?"
_RATE = r"\(?(?P<percent>\d+(?:[.,]\d+)?)\s*%\)?"
_STATEMENT = re.compile(
    rf"(?<!\w){_TOTAL}"
    r"(?:(?:(?:الأسعار|الاسعار|السعر)\s+)?شامل[ةه]?\s+ضريب[ةه]"
    r"(?:\s+القيم[ةه]\s+المضاف[ةه])?|"
    r"prices?\s+(?:including|include|incl\.?)\s+VAT|inclusive\s+of\s+VAT|VAT\s+inclusive|"
    r"(?:including|incl\.?)\s+VAT)"
    rf"\s*{_RATE}",
    re.IGNORECASE,
)
# A statement right after a negation ("do not include", "not incl.", «غير شامل») is not evidence.
_NEGATED = re.compile(
    r"(?:\bnot|n't|\bnon|\bwithout|(?<!\w)غير|(?<!\w)لا)[\s-]*(?:\w+\s+)?$", re.IGNORECASE
)
# PPS-289: English quotes often print the rate before "VAT" ("All prices include 14% VAT").
_STATEMENT_RATE_FIRST = re.compile(
    rf"(?<!\w){_TOTAL}(?:(?:all\s+)?prices?\s+)?(?:including|include|incl\.?)\s+{_RATE}\s*VAT(?!\w)",
    re.IGNORECASE,
)


def detect_vat_basis(
    text: str, *, line_sum: Decimal | None, stated_total: Decimal | None
) -> VatBasis | None:
    normalised = text.translate(_NORMALISE)
    candidates: list[VatBasis] = []
    matches = sorted(
        (*_STATEMENT.finditer(normalised), *_STATEMENT_RATE_FIRST.finditer(normalised)),
        key=lambda match: match.start(),
    )
    for match in matches:
        if _NEGATED.search(normalised[max(0, match.start() - 20) : match.start()]):
            continue
        rate = Decimal(match["percent"].replace(",", ".")) / 100
        if not 0 <= rate < 1:
            continue
        evidence = text[match.start() : match.end()]
        if match["total"] is None:
            return VatBasis(True, rate, evidence, 0.80)
        if line_sum is None or stated_total is None:
            continue
        if abs(line_sum - stated_total) <= Decimal("0.01"):
            candidates.append(VatBasis(True, rate, evidence, 0.80))
        elif abs(line_sum * (1 + rate) - stated_total) <= Decimal("0.01"):
            candidates.append(VatBasis(False, rate, evidence, 0.80))
    return candidates[0] if candidates else None
