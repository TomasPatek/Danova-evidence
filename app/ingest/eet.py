"""Receipts (účtenky) issued in the state's MOJE eet web app, read from their PDF.

The legal registration of a sale in EET 2.0 happens in MOJE eet; the app only takes the
receipt over into the records. A receipt is recognised by the cash register name
"Pokladna MOJE EET", a receipt number ``EJ<unit>_<sequence>/<year>`` and the seller's
IČO. The text layer reads, line by line (values made up)::

    Číslo dokladu EJ100200_00001/2027
    Datum a čas 15.01.2027 10:05:00
    Evidenční jedn. č. 100200
    Pokladna MOJE EET
    Položka Kč/MJ Počet Cena Kč
    Oprava pračky 850,00 1 850,00
    Celková cena 850,00 Kč
    POK: 5f0c3a1e-7b2d-4e8f-9a61-0c2d3e4f5a6b-01

The receipt does not say how it was paid (cash, QR code or card); the user picks that
when checking it.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import date, time
from decimal import Decimal, InvalidOperation
from typing import Any

from app.ares.ico import normalize_ico, validate_ico
from app.money import format_csv_decimal, format_display_amount, round_money

log = logging.getLogger(__name__)

RECEIPT_NUMBER_RE = re.compile(r"EJ[0-9]+_[0-9]+/[0-9]{4}")
_NUMBER_RE = re.compile(r"(?<![A-Za-z0-9])(EJ[0-9]+_[0-9]+/[0-9]{4})(?![0-9])")
_REGISTER_RE = re.compile(r"pokladna\s*:?\s*moje\s*eet", re.IGNORECASE)
_ICO_RE = re.compile(r"\bI[ČC]O?\s*[:.]?\s*(\d{8})\b", re.IGNORECASE)
_DATETIME_RE = re.compile(
    r"datum(?:\s+a\s+čas)?\s*:?\s*(\d{1,2})\.\s?(\d{1,2})\.\s?(\d{4})"
    r"(?:\s+(\d{1,2}):(\d{2})(?::(\d{2}))?)?",
    re.IGNORECASE,
)
_UNIT_RE = re.compile(
    r"evidenční\s+jedn(?:otka|\.)?\s*(?:č(?:íslo|\.)?)?\s*:?\s*([0-9]+)", re.IGNORECASE
)
_REGISTER_NAME_RE = re.compile(r"^pokladna\s*:?\s+(.+)$", re.IGNORECASE | re.MULTILINE)
_ITEMS_HEAD_RE = re.compile(r"^položka\b.*\bcena\b", re.IGNORECASE)
_TOTAL_RE = re.compile(
    r"^celková\s+cena\s*:?\s*([-−]?\s?[0-9][0-9 ]*(?:[,.][0-9]{1,2})?)\s*(?:kč|czk)?\s*$",
    re.IGNORECASE | re.MULTILINE,
)
_POK_RE = re.compile(r"\bPOK\s*:?\s*([0-9A-Fa-f]{8}(?:-[0-9A-Fa-f]{2,12}){3,6})")
_QTY_RE = re.compile(r"[-−]?[0-9]+(?:[,.][0-9]+)?")

NO_POK = "bez POK"


@dataclass
class ReceiptItem:
    nazev: str
    cena_mj: Decimal | None = None
    pocet: Decimal | None = None
    cena: Decimal | None = None

    def line(self) -> str:
        """One CSV-friendly line: ``Oprava pračky: 1 × 850,00 Kč = 850,00 Kč``."""
        if self.cena is None:
            return self.nazev
        qty = format_csv_decimal(self.pocet) if self.pocet is not None else "?"
        unit = format_display_amount(self.cena_mj) if self.cena_mj is not None else "?"
        return f"{self.nazev}: {qty} × {unit} = {format_display_amount(self.cena)}".replace(
            "\u00a0", " "
        )


@dataclass
class EetReceipt:
    cislo: str
    ico: str = ""
    datum: date | None = None
    cas: str = ""
    evidencni_jednotka: str = ""
    pokladna: str = ""
    polozky: list[ReceiptItem] = field(default_factory=list)
    castka: Decimal | None = None
    pok: str = ""
    warnings: list[str] = field(default_factory=list)

    def items_text(self) -> str:
        return "\n".join(i.line() for i in self.polozky)

    def as_json(self) -> dict[str, Any]:
        """Plain values for golden-file tests."""

        def num(v: Decimal | None) -> str | None:
            return None if v is None else str(v)

        return {
            "cislo": self.cislo,
            "ico": self.ico,
            "datum": self.datum.isoformat() if self.datum else None,
            "cas": self.cas,
            "evidencni_jednotka": self.evidencni_jednotka,
            "pokladna": self.pokladna,
            "polozky": [
                {
                    "nazev": i.nazev,
                    "cena_mj": num(i.cena_mj),
                    "pocet": num(i.pocet),
                    "cena": num(i.cena),
                }
                for i in self.polozky
            ],
            "castka": num(self.castka),
            "pok": self.pok,
            "warnings": self.warnings,
        }


def _amount(text: str) -> Decimal | None:
    cleaned = re.sub(r"\s", "", text).replace("−", "-").replace(",", ".")
    try:
        return round_money(Decimal(cleaned))
    except InvalidOperation:
        return None


def _qty(text: str) -> Decimal | None:
    try:
        return Decimal(text.replace("−", "-").replace(",", "."))
    except InvalidOperation:
        return None


def _amount_tokens(tokens: list[str]) -> Decimal | None:
    """Tokens that together form one printed amount ("1", "234,50" -> 1234.50)."""
    if not tokens or not re.fullmatch(r"[-−]?[0-9]+,[0-9]{2}", tokens[-1]):
        return None
    if len(tokens) > 1:
        # Thousands groups: the first one has 1-3 digits, the others exactly three.
        if not re.fullmatch(r"[-−]?[0-9]{1,3}", tokens[0]):
            return None
        if not all(re.fullmatch(r"[0-9]{3}", t) for t in tokens[1:-1]):
            return None
        if not re.fullmatch(r"[0-9]{3},[0-9]{2}", tokens[-1]):
            return None
    return _amount("".join(tokens))


def parse_item(line: str) -> ReceiptItem | None:
    """``<name> <Kč/MJ> <count> <price>``; amounts may have thousands separators.

    Every split of the trailing numbers is tried; the one where count × unit price
    gives the price wins, so "Kabel 2 500,00 1 500,00" is "Kabel 2" for 500 Kč.
    """
    tokens = line.split()
    if len(tokens) < 4:
        return None
    found: list[tuple[bool, int, ReceiptItem]] = []
    n = len(tokens)
    for k in range(1, min(4, n - 2) + 1):  # tokens of the price
        price = _amount_tokens(tokens[n - k :])
        if price is None:
            continue
        qi = n - k - 1
        if not _QTY_RE.fullmatch(tokens[qi]):
            continue
        qty = _qty(tokens[qi])
        for j in range(1, min(4, qi - 1) + 1):  # tokens of the unit price
            unit = _amount_tokens(tokens[qi - j : qi])
            if unit is None or qi - j < 1:
                continue
            name = " ".join(tokens[: qi - j])
            consistent = qty is not None and round_money(unit * qty) == price
            found.append((consistent, len(name), ReceiptItem(name, unit, qty, price)))
    if not found:
        return None
    # A consistent split first; among those the longest name (fewest digits in amounts).
    found.sort(key=lambda f: (not f[0], -f[1]))
    return found[0][2]


def _items(lines: list[str]) -> list[ReceiptItem]:
    start = next((i for i, line in enumerate(lines) if _ITEMS_HEAD_RE.search(line)), None)
    if start is None:
        return []
    items: list[ReceiptItem] = []
    pending: list[str] = []  # a long name wrapped onto several lines
    for line in lines[start + 1 :]:
        if not line:
            continue
        if _TOTAL_RE.match(line) or re.match(r"^celková\s+cena", line, re.IGNORECASE):
            break
        item = parse_item(" ".join([*pending, line]))
        if item is None:
            pending.append(line)
            continue
        items.append(item)
        pending = []
    if pending:
        items.append(ReceiptItem(" ".join(pending)))
    return items


def is_eet_receipt_text(text: str) -> bool:
    """A receipt from MOJE eet: its cash register and a receipt number."""
    return bool(_REGISTER_RE.search(text)) and bool(_NUMBER_RE.search(text))


def parse_receipt(text: str) -> EetReceipt | None:
    """Fields of a MOJE eet receipt from its text layer; None for any other document."""
    if not is_eet_receipt_text(text):
        return None
    number = _NUMBER_RE.search(text)
    assert number is not None  # noqa: S101 - checked above
    receipt = EetReceipt(cislo=number.group(1))
    lines = [line.strip() for line in text.split("\n")]
    for m in _ICO_RE.finditer(text):
        if validate_ico(m.group(1)):
            receipt.ico = normalize_ico(m.group(1))
            break
    when = _DATETIME_RE.search(text)
    if when is not None:
        g = when.groups()
        try:
            receipt.datum = date(int(g[2]), int(g[1]), int(g[0]))
            if g[3] is not None:
                receipt.cas = time(int(g[3]), int(g[4]), int(g[5] or 0)).isoformat()
        except ValueError:
            receipt.datum = None
    if receipt.datum is None:
        receipt.warnings.append("Datum účtenky se nepodařilo přečíst.")
    unit = _UNIT_RE.search(text)
    if unit is not None:
        receipt.evidencni_jednotka = unit.group(1)
    for m in _REGISTER_NAME_RE.finditer(text):
        if _REGISTER_RE.search(m.group(0)):
            receipt.pokladna = re.sub(r"\s+", " ", m.group(1)).strip()
            break
    receipt.polozky = _items(lines)
    total = _TOTAL_RE.search(text)
    if total is not None:
        receipt.castka = _amount(total.group(1))
    if receipt.castka is None:
        receipt.warnings.append("Celkovou cenu účtenky se nepodařilo přečíst.")
    pok = _POK_RE.search(text)
    if pok is not None:
        receipt.pok = pok.group(1).lower()
    else:
        receipt.warnings.append(NO_POK)
    if receipt.castka is not None and receipt.polozky:
        priced = [i.cena for i in receipt.polozky if i.cena is not None]
        if len(priced) == len(receipt.polozky) and sum(priced, Decimal(0)) != receipt.castka:
            receipt.warnings.append("Součet položek nesedí s celkovou cenou účtenky.")
    return receipt


def read_receipt(data: bytes, own_ico: str) -> EetReceipt | None:
    """The receipt in a PDF, if it is a MOJE eet receipt of the user (their own IČO).

    Someone else's receipt (a purchase) is an ordinary received document: None.
    """
    if not own_ico or not data.startswith(b"%PDF-"):
        return None
    from app.ingest.pdftext import pdf_text  # pdfium is loaded only for PDFs

    try:
        text = pdf_text(data)
    except Exception:
        log.info("PDF text layer could not be read")
        return None
    receipt = parse_receipt(text)
    if receipt is None:
        return None
    icos = {normalize_ico(m.group(1)) for m in _ICO_RE.finditer(text) if validate_ico(m.group(1))}
    if normalize_ico(own_ico) not in icos:
        return None
    receipt.ico = normalize_ico(own_ico)
    return receipt


def invoice_numbers_in(receipt_items: str, numbers: list[str]) -> list[str]:
    """Numbers from ``numbers`` (issued invoices) written in the item texts."""
    return [
        n
        for n in numbers
        if n and re.search(rf"(?<![0-9A-Za-z]){re.escape(n)}(?![0-9A-Za-z])", receipt_items)
    ]
