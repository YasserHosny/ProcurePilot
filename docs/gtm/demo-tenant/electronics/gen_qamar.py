"""Demo data for the electronics workspace «Qamar Circuits» (EGP, Egypt VAT 14%, English).

usage: PP_OWNER_GMAIL=<gmail username> apps/api/.venv/bin/python gen_qamar.py <BOM .xlsx> <out dir>

Writes <out>/seed.json (branches, cost centres, budgets, suppliers, 161 products, 3 RFQs, 5 quotes) and one PDF per
supplier quote. The catalogue comes from a BOM browse export (DEMO_BOM2); its USD prices only set the level of the
fictional EGP quotes and are not written anywhere. Company, supplier names, addresses and tax numbers are fictional.

The quotes look the way Egyptian suppliers send them: the currency stated once in the header, bare amounts, a pack
column ("piece", "reel of 5,000") and "All prices include 14% VAT". The extractor reads all three since PPS-287,
PPS-289 and PPS-290.
"""

import base64
import io
import json
import os
import pathlib
import random
import re
import sys

import openpyxl
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

USD_EGP = 50.5
QUOTE_DATE = "07/12/2026"
TENANT = "Qamar Circuits"
# Supplier contacts are Gmail plus-aliases of the owner's mailbox, given at run time (the repo is public).
OWNER_GMAIL = os.environ.get("PP_OWNER_GMAIL", "owner")
ALIAS = "pp-qc-"

BRANCHES = [
    {
        "key": "fac",
        "name": "Factory — 10th of Ramadan",
        "address": "Industrial Zone A3, 10th of Ramadan City",
        "region": "EG",
    },
    {
        "key": "rnd",
        "name": "R&D Centre — Smart Village",
        "address": "Smart Village, Cairo–Alexandria Desert Road",
        "region": "EG",
    },
]
COST_CENTRES = [
    {
        "key": "smt",
        "branch": "fac",
        "name": "SMT Production",
        "code": "PRD-SMT",
        "budget": "1500000",
    },
    {
        "key": "mnt",
        "branch": "fac",
        "name": "Maintenance & Spares",
        "code": "MNT-FAC",
        "budget": "150000",
    },
    {
        "key": "rnd",
        "branch": "rnd",
        "name": "R&D Prototyping",
        "code": "RND-SV",
        "budget": "350000",
    },
]
BUDGET_PERIODS = ["2026-12-01", "2027-01-01"]
SUPPLIERS = {  # key: name, terms, lead days, address, phone, tax no, quote prefix
    "ramses": (
        "Ramses Components",
        "Net 30 days",
        5,
        "22 Emad El-Din St, Downtown, Cairo",
        "Tel: 02 2591 4470",
        "Tax Reg. No. 611-204-875",
        "RC-Q",
    ),
    "delta": (
        "Delta Semiconductor Trading",
        "Net 30 days",
        10,
        "7 Makram Ebeid St, Nasr City, Cairo",
        "Tel: 02 2287 3315",
        "Tax Reg. No. 624-551-093",
        "DST",
    ),
    "orbit": (
        "Orbit Passives & Interconnect",
        "Net 45 days",
        7,
        "Plot 118, Industrial Zone 2, 6th of October City",
        "Tel: 02 3830 9912",
        "Tax Reg. No. 637-018-442",
        "OPI",
    ),
    "saqr": (
        "Saqr Electronics Supply",
        "Cash on delivery",
        2,
        "15 Talaat Harb St, Downtown, Cairo",
        "Mobile: 010 0662 4187",
        "Tax Reg. No. 648-772-310",
        "SQR",
    ),
}

# RFQs: key -> needed by, recipients, terms, lines [(MPN, qty in packs)]
RFQS = {
    "r1": {
        "needed_by": "2026-12-14",
        "recipients": ["ramses"],
        "terms": "Restock for the SMT line. Delivery to the Factory, 10th of Ramadan City. Payment within 30 days of "
        "receipt. Please quote prices including 14% VAT, per pack as listed.",
        "lines": [
            ("MAX485CSA+T", 300),
            ("MAX3221EAE+", 150),
            ("ISO1540DR", 300),
            ("MIC5319-3.3YD5-TR", 300),
            ("AT25256B-SSHL-T", 300),
            ("ICM7555ISA+", 150),
        ],
    },
    "r2": {
        "needed_by": "2026-12-21",
        "recipients": ["ramses", "delta", "orbit", "saqr"],
        "terms": "CB-200 controller board, pilot lot of 250. Delivery to the Factory, 10th of Ramadan City. Payment "
        "within 30 days of receipt. Partial quotes welcome. Please quote prices including 14% VAT, per pack "
        "as listed.",
        "lines": [
            ("MAX485CSA+T", 250),
            ("MAX3221EAE+", 250),
            ("ISO1540DR", 250),
            ("MIC5319-3.3YD5-TR", 250),
            ("AT25256B-SSHL-T", 250),
            ("STM8AF52A8TCX", 250),
            ("AT25DF041B-SSHN-T", 250),
            ("ICM7555ISA+", 250),
            ("CRCW060310K0FKEA", 1),
            ("VJ0603Y104KXAAC", 2),
            ("AC0402FR-07470KL", 1),
            ("GRM035R60J475ME15D", 1),
            ("BAV99,215", 1),
            ("430250400", 500),
            ("J0011D21BNL", 500),
        ],
    },
    "r3": {
        "needed_by": "2027-01-15",
        "recipients": ["ramses", "delta", "saqr"],
        "terms": "Memory and last-time-buy parts for the CB-300 prototype. Delivery to the R&D Centre, Smart Village. "
        "Please state date codes and whether parts are from franchised stock. Prices including 14% VAT.",
        "lines": [
            ("MT41K256M16TW-107 IT:P", 100),
            ("MT47H64M16NF-25E IT:M", 100),
            ("MT29F4G01ABAFDWB-IT:F", 100),
            ("MAX4618CUE+", 500),
            ("AT91SAM7X256C-AU", 100),
        ],
    },
}
IC_LINES = {
    "MAX485CSA+T",
    "MAX3221EAE+",
    "ISO1540DR",
    "MIC5319-3.3YD5-TR",
    "AT25256B-SSHL-T",
    "STM8AF52A8TCX",
    "AT25DF041B-SSHN-T",
    "ICM7555ISA+",
}
# Quotes: (rfq, supplier, number, {MPN: markup over the USD level}). Markups are fictional; RFQ 1 sets the last PO
# prices, RFQ 2 is the three-way comparison (Saqr stays silent), RFQ 3 has one broker quote left in review.
rng = random.Random(20261207)


def markups(lines, base, spread, only=None):
    return {
        m: round(base + rng.uniform(-spread, spread), 3)
        for m, _ in lines
        if only is None or only(m)
    }


QUOTES = [
    ("r1", "ramses", "RC-Q-26-1184", markups(RFQS["r1"]["lines"], 1.34, 0.02)),
    ("r2", "ramses", "RC-Q-26-1209", markups(RFQS["r2"]["lines"], 1.24, 0.06)),
    (
        "r2",
        "delta",
        "DST-2612-047",
        markups(RFQS["r2"]["lines"], 1.16, 0.07, lambda m: m in IC_LINES),
    ),
    (
        "r2",
        "orbit",
        "OPI/Q/26/388",
        markups(RFQS["r2"]["lines"], 1.13, 0.05, lambda m: m not in IC_LINES),
    ),
    (
        "r3",
        "saqr",
        "SQR-0912",
        {
            "MT41K256M16TW-107 IT:P": 1.21,
            "MT47H64M16NF-25E IT:M": 1.19,
            "MAX4618CUE+": 1.42,
        },
    ),
]
PRICE_FIX = {
    "SN74HC4852QPWRSV": 0.45,
    "XC18V512PCG20C": 12.0,
}  # export shows a placeholder 1.00


def pack_for(desc: str, mfr: str, usd: float) -> tuple[int, str]:
    """(pieces per pack, label). Parts under 10 US cents are bought by the reel or bag, the rest by the piece."""
    if usd >= 0.1:
        return 1, "piece"
    if mfr == "Molex":
        return 1000, "bag of 1,000"
    if mfr == "Samtec":
        return 100, "bag of 100"
    if " AXL " in f" {desc} ":
        return 5000, "ammo box of 5,000"
    if "0201" in desc:
        return 15000, "reel of 15,000"
    if "0402" in desc:
        return 10000, "reel of 10,000"
    if re.search(r"SOT-23|SC-70|SC-74A|SC-88A|SOT-143|5-Pin TSSOP|6-Pin TSSOP", desc):
        return 3000, "reel of 3,000"
    if re.search(r"8-Pin SO|14-Pin SO|16-Pin SO|SOIC", desc):
        return 2500, "reel of 2,500"
    return 5000, "reel of 5,000"


def short(desc: str, limit: int = 110) -> str:
    desc = re.sub(r"\s+", " ", desc).strip()
    if len(desc) <= limit:
        return desc
    return desc[:limit].rsplit(" ", 1)[0]


def load_products(xlsx: str) -> list[dict]:
    ws = openpyxl.load_workbook(xlsx, read_only=True).worksheets[0]
    rows = [r for r in ws.iter_rows(values_only=True)][6:]
    out = []
    for r in rows:
        if not r[2]:
            continue
        mpn, mfr, desc = str(r[2]).strip(), str(r[3]).strip(), str(r[6]).strip()
        usd = PRICE_FIX.get(mpn, float(r[10]))
        pcs, label = pack_for(desc, mfr, usd)
        suffix = "" if pcs == 1 else f" ({label})"
        name = f"{mpn} — {short(desc)}{suffix}"
        assert len(name) <= 200, name
        out.append(
            {
                "mpn": mpn,
                "brand": mfr,
                "name": name,
                "desc": short(desc, 90),
                "pcs": pcs,
                "label": label,
                "usd": usd,
                "lifecycle": str(r[7] or "").split("\n")[0],
            }
        )
    return out


def money(x: float) -> str:
    # Bare amounts: the header's "Currency:" line prices them (PPS-287).
    return f"{x:,.2f}"


def render_quote(
    path: pathlib.Path,
    sup: str,
    number: str,
    lines: list[tuple[dict, int, float]],
    valid_days: int,
):
    name, terms, lead, addr, phone, tax, _ = SUPPLIERS[sup]
    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=A4,
        leftMargin=14 * mm,
        rightMargin=14 * mm,
        topMargin=14 * mm,
        bottomMargin=14 * mm,
        title=f"{name} quotation {number}",
    )
    h = ParagraphStyle("h", fontName="Helvetica-Bold", fontSize=16, leading=19)
    s = ParagraphStyle("s", fontName="Helvetica", fontSize=8.5, leading=11)
    cell = ParagraphStyle("c", fontName="Helvetica", fontSize=7.5, leading=9)
    story = [
        Paragraph(name, h),
        Paragraph(f"{addr} — {phone} — {tax}", s),
        Spacer(1, 5 * mm),
        Paragraph(
            "<b>QUOTATION</b>",
            ParagraphStyle("t", fontName="Helvetica-Bold", fontSize=13),
        ),
        Spacer(1, 2 * mm),
    ]
    day, month, year = QUOTE_DATE.split("/")
    valid = (
        f"{int(day) + valid_days:02d}/{month}/{year}"
        if int(day) + valid_days <= 31
        else f"05/01/{int(year) + 1}"
    )
    meta = Table(
        [
            [f"Quotation No: {number}", f"Date: {QUOTE_DATE}"],
            [f"To: {TENANT} — Procurement", f"Valid until: {valid}"],
            ["Currency: Egyptian Pound (EGP)", f"Delivery: {lead} working days"],
        ],
        colWidths=[95 * mm, 85 * mm],
    )
    meta.setStyle(
        TableStyle(
            [
                ("FONT", (0, 0), (-1, -1), "Helvetica", 9),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
            ]
        )
    )
    story += [meta, Spacer(1, 4 * mm)]
    data = [
        [
            "#",
            "Part number / description",
            "Manufacturer",
            "Pack",
            "Qty",
            "Price per pack",
            "Amount",
        ]
    ]
    total = 0.0
    for i, (p, qty, price) in enumerate(lines, 1):
        amount = round(price * qty, 2)
        total += amount
        data.append(
            [
                str(i),
                Paragraph(f"<b>{p['mpn']}</b> {p['desc']}", cell),
                Paragraph(p["brand"], cell),
                Paragraph(p["label"], cell),
                str(qty),
                money(price),
                money(amount),
            ]
        )
    data.append(["", "Total including VAT 14%", "", "", "", "", money(total)])
    t = Table(
        data,
        colWidths=[7 * mm, 66 * mm, 25 * mm, 22 * mm, 11 * mm, 24 * mm, 27 * mm],
        repeatRows=1,
    )
    t.setStyle(
        TableStyle(
            [
                ("FONT", (0, 0), (-1, 0), "Helvetica-Bold", 8),
                ("FONT", (0, 1), (-1, -1), "Helvetica", 8),
                ("FONT", (0, -1), (-1, -1), "Helvetica-Bold", 8.5),
                ("SPAN", (1, -1), (5, -1)),
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#E8ECF2")),
                ("GRID", (0, 0), (-1, -1), 0.4, colors.grey),
                ("ALIGN", (4, 0), (-1, -1), "RIGHT"),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ]
        )
    )
    story += [
        t,
        Spacer(1, 5 * mm),
        Paragraph(
            f"Payment: {terms}. All prices include 14% VAT and are per pack. Parts are new and in "
            "original manufacturer packaging; date codes within two years.",
            s,
        ),
    ]
    doc.build(story)
    path.write_bytes(buf.getvalue())
    return round(total, 2)


def main(xlsx: str, out: pathlib.Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    products = load_products(xlsx)
    by_mpn = {p["mpn"]: p for p in products}
    for rfq in RFQS.values():
        for m, _ in rfq["lines"]:
            assert m in by_mpn, m
    quotes, totals = [], []
    for rfq, sup, number, mk in QUOTES:
        lines = []
        for m, qty in RFQS[rfq]["lines"]:
            if m in mk:
                p = by_mpn[m]
                lines.append((p, qty, round(p["usd"] * p["pcs"] * USD_EGP * mk[m], 2)))
        fname = f"{SUPPLIERS[sup][0]} quotation {number.replace('/', '-')}.pdf"
        total = render_quote(
            out / fname, sup, number, lines, 14 if sup != "saqr" else 3
        )
        quotes.append(
            {
                "rfq": rfq,
                "supplier": sup,
                "number": number,
                "file": fname,
                "total": total,
                "lines": [
                    {"mpn": p["mpn"], "qty": q, "price": pr} for p, q, pr in lines
                ],
                "b64": base64.b64encode((out / fname).read_bytes()).decode(),
            }
        )
        totals.append((rfq, sup, number, total, len(lines)))
    seed = {
        "tenant": TENANT,
        "currency": "EGP",
        "ns": "procurepilot-qc-demo",
        "branches": BRANCHES,
        "costCentres": COST_CENTRES,
        "budgetPeriods": BUDGET_PERIODS,
        "suppliers": [
            {
                "key": k,
                "name": v[0],
                "payment_terms": v[1],
                "lead_time_days": v[2],
                "contact_email": f"{OWNER_GMAIL}+{ALIAS}{k}@gmail.com",
            }
            for k, v in SUPPLIERS.items()
        ],
        "products": [
            {
                "mpn": p["mpn"],
                "tenant_name": p["name"],
                "brand": p["brand"],
                "pcs": p["pcs"],
            }
            for p in products
        ],
        "rfqs": {
            k: {**v, "lines": [list(x) for x in v["lines"]]} for k, v in RFQS.items()
        },
        "quotes": quotes,
    }
    (out / "seed.json").write_text(json.dumps(seed, ensure_ascii=False))
    print(f"products {len(products)}, reels/bags {sum(p['pcs'] > 1 for p in products)}")
    for t in totals:
        print("quote", *t)
    # RFQ 2 comparison: cheapest per line and the best single supplier
    q2 = [q for q in quotes if q["rfq"] == "r2"]
    best = {}
    for q in q2:
        for ln in q["lines"]:
            if ln["mpn"] not in best or ln["price"] < best[ln["mpn"]][1]:
                best[ln["mpn"]] = (q["supplier"], ln["price"], ln["qty"])
    split = {}
    for m, (s, pr, qty) in best.items():
        split[s] = split.get(s, 0) + pr * qty
    print(
        "r2 split",
        {k: round(v, 2) for k, v in split.items()},
        "total",
        round(sum(split.values()), 2),
    )
    print(
        "r2 lines won", {s: sum(1 for v in best.values() if v[0] == s) for s in split}
    )


if __name__ == "__main__":
    main(sys.argv[1], pathlib.Path(sys.argv[2]))
