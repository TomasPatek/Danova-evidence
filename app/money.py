"""Money handling: the single place that defines parsing, formatting and rounding.

All monetary amounts are ``Decimal``; floats are rejected. Amounts are rounded to
whole haléře (0.01) using commercial rounding (ROUND_HALF_UP).
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

HALER = Decimal("0.01")
ZERO = Decimal("0.00")
ROUNDING = ROUND_HALF_UP

_CSV_AMOUNT_RE = re.compile(r"^-?[0-9]+(,[0-9]{1,2})?$")
_CSV_DECIMAL_RE = re.compile(r"^-?[0-9]+(,[0-9]+)?$")
_USER_AMOUNT_RE = re.compile(r"^-?[0-9]+([.,][0-9]+)?$")
_NBSP = "\u00a0"  # no-break space between thousands and before the currency
# Typed numbers are limited so that products and sums stay exact in the decimal context.
MAX_USER_VALUE = Decimal("1000000000000")  # 10^12
# Highest amount of one document, invoice line, payment or cash book row. Far above what
# a sole trader invoices; anything higher is a typo (an extra zero or two).
MAX_AMOUNT = Decimal("99999999.99")


def _require_decimal(value: object) -> Decimal:
    if not isinstance(value, Decimal):
        raise TypeError(f"expected Decimal, got {type(value).__name__}")
    if not value.is_finite():
        raise ValueError("amount must be finite")
    return value


def round_money(value: Decimal) -> Decimal:
    """Round to whole haléře. The only rounding rule for money in the app."""
    return _require_decimal(value).quantize(HALER, rounding=ROUNDING)


def sum_money(values: Iterable[Decimal]) -> Decimal:
    """Sum amounts, rounding each one to haléře first (as printed)."""
    total = ZERO
    for v in values:
        total += round_money(v)
    return total


def parse_csv_amount(text: str) -> Decimal:
    """Parse the CSV storage format ``1234,50`` (no thousands separator)."""
    text = text.strip()
    if not _CSV_AMOUNT_RE.match(text):
        raise ValueError(f"neplatná částka: {text!r}")
    return Decimal(text.replace(",", ".")).quantize(HALER)


def format_csv_amount(value: Decimal) -> str:
    """Format an amount for CSV storage: ``1234,50``. Value must be already rounded."""
    value = _require_decimal(value)
    if value != value.quantize(HALER):
        raise ValueError(f"částka není zaokrouhlena na haléře: {value}")
    return f"{value.quantize(HALER):f}".replace(".", ",")


def parse_csv_decimal(text: str) -> Decimal:
    """Parse a non-money decimal (e.g. quantity) from CSV: ``1,5``."""
    text = text.strip()
    if not _CSV_DECIMAL_RE.match(text):
        raise ValueError(f"neplatné číslo: {text!r}")
    return Decimal(text.replace(",", "."))


def format_csv_decimal(value: Decimal) -> str:
    """Format a non-money decimal for CSV without trailing zeros: ``1,5``."""
    value = _require_decimal(value)
    text = f"{value.normalize():f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text.replace(".", ",")


def parse_user_amount(text: str) -> Decimal:
    """Parse an amount typed by the user: tolerates spaces and a dot or comma."""
    cleaned = text.strip().replace(" ", "").replace(_NBSP, "")
    if not _USER_AMOUNT_RE.match(cleaned):
        raise ValueError(f"neplatná částka: {text!r}")
    if len(re.split(r"[.,]", cleaned + ".")[1]) > 2:
        # "1 234,567" is a typo, not a price in tenths of haléř; never round it silently.
        raise ValueError(f"částka má víc než dvě desetinná místa: {text!r}")
    try:
        value = round_money(Decimal(cleaned.replace(",", ".")))
    except InvalidOperation as exc:  # pragma: no cover - regex guards this
        raise ValueError(f"neplatná částka: {text!r}") from exc
    if abs(value) >= MAX_USER_VALUE:
        raise ValueError(f"částka je příliš velká: {text!r}")
    return value


def amount_error(exc: ValueError, label: str = "Částka", invalid: str = "není platné číslo") -> str:
    """Czech form message for an amount ``parse_user_amount`` refused."""
    if "desetinná" in str(exc):
        return f"{label} může mít nejvýš dvě desetinná místa (haléře)."
    if "velká" in str(exc):
        return f"{label} je příliš velká."
    return f"{label} {invalid}."


def over_max(value: Decimal) -> bool:
    """True for an amount above ``MAX_AMOUNT`` (in either direction)."""
    return abs(_require_decimal(value)) > MAX_AMOUNT


def max_amount_message(label: str) -> str:
    return f"{label} je vyšší než nejvyšší povolená částka {format_display_amount(MAX_AMOUNT)}."


def parse_user_decimal(text: str) -> Decimal:
    """Parse a non-money number typed by the user (quantity): ``1,5`` or ``1.5``."""
    cleaned = text.strip().replace(" ", "").replace(_NBSP, "")
    if not _USER_AMOUNT_RE.match(cleaned):
        raise ValueError(f"neplatné číslo: {text!r}")
    integer, _, fraction = cleaned.lstrip("-").replace(",", ".").partition(".")
    if len(integer.lstrip("0")) > 12 or len(fraction) > 6:
        raise ValueError(f"číslo má příliš mnoho číslic: {text!r}")
    return Decimal(cleaned.replace(",", "."))


def format_display_amount(value: Decimal, currency: str = "Kč") -> str:
    """Human-readable amount for UI and PDFs: ``1 234,50 Kč`` (non-breaking spaces)."""
    value = round_money(value)
    sign = "-" if value < 0 else ""
    whole, frac = f"{abs(value):f}".split(".")
    groups: list[str] = []
    while whole:
        groups.insert(0, whole[-3:])
        whole = whole[:-3]
    return f"{sign}{_NBSP.join(groups)},{frac}{_NBSP}{currency}"
