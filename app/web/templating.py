"""Jinja2 environment shared by all routes."""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

from fastapi import Request
from fastapi.templating import Jinja2Templates
from starlette.responses import Response

from app import __version__
from app.banks.ucet import format_iban
from app.config import ConfigError, FirmaConfig
from app.journal import is_receipt_number
from app.money import format_csv_decimal, format_display_amount
from app.receipts import is_receipt_id
from app.receipts import summary as receipt_summary
from app.web.branding import logo_path
from app.web.security import CSRF_FIELD, csrf_token, is_logged_in

ERROR_TEMPLATE = "chyba.html"

templates = Jinja2Templates(directory=Path(__file__).parent / "templates")
templates.env.globals["app_version"] = __version__
templates.env.globals["csrf_field"] = CSRF_FIELD


def _czk(value: Decimal, currency: str = "Kč") -> str:
    return format_display_amount(value, currency).rstrip().rstrip("\u00a0")


def _cz_date(value: date | None) -> str:
    return f"{value.day}. {value.month}. {value.year}" if value else ""


# Invoice states are stored without diacritics (CSV compatibility); people read these.
INVOICE_STATE_LABELS = {
    "vystavena": "vystavená",
    "odeslana": "odeslaná",
    "uhrazena": "uhrazená",
    "stornovana": "stornovaná",
}

# Pages reached from a section's page belong to that section in the main menu.
NAV_ALIASES = {
    "/prehledy": "/denik",
    "/majetek": "/denik",
    "/posta": "/banka",
    "/uctenky": "/faktury",
    "/zaloha": "/nastaveni",
    "/pruvodce": "/nastaveni",
}


def _invoice_state(value: object) -> str:
    text = str(value or "")
    return INVOICE_STATE_LABELS.get(text, text)


def nav_section(path: str) -> str:
    """URL prefix of the main menu item a page belongs to ("/" for the dashboard)."""
    first = "/" + path.strip("/").split("/", 1)[0]
    return NAV_ALIASES.get(first, first)


def journal_url(entry: Mapping[str, Any]) -> str:
    """Link to one cash book row: its month page, scrolled to and highlighting the row."""
    when = entry["datum_uhrady"]
    return f"/denik?rok={when.year}&mesic={when.month}#{entry['id']}"


def doc_url(doklad_id: object) -> str:
    """Page of the document a cash book row or a bank movement belongs to."""
    text = str(doklad_id or "")
    if not text:
        return ""
    if re.fullmatch(r"PD[0-9]{4}-[0-9]+", text):
        return f"/doklady/{text}"
    if is_receipt_id(text):
        return f"/uctenky/{text}"
    return f"/faktury/{text}"


templates.env.filters["czk"] = _czk
templates.env.filters["cz_date"] = _cz_date
templates.env.filters["iban"] = format_iban
templates.env.filters["qty"] = lambda v: format_csv_decimal(v) if isinstance(v, Decimal) else v
templates.env.filters["invoice_state"] = _invoice_state
templates.env.globals["nav_section"] = nav_section
templates.env.globals["journal_url"] = journal_url
templates.env.globals["doc_url"] = doc_url
templates.env.globals["is_receipt_id"] = is_receipt_id
templates.env.globals["receipt_summary"] = receipt_summary
templates.env.globals["is_receipt_number"] = is_receipt_number
templates.env.filters["amount_input"] = lambda v: (
    f"{v:.2f}".replace(".", ",") if isinstance(v, Decimal) else ""
)


def render(request: Request, name: str, status_code: int = 200, **context: Any) -> Response:
    settings = request.app.state.settings
    try:
        firma = FirmaConfig.load(settings.firma_path)
    except ConfigError:
        # The error page must render even when firma.toml itself is the problem.
        if name != ERROR_TEMPLATE:
            raise
        firma = FirmaConfig()
    base = {
        "csrf_token": csrf_token(request),
        "logged_in": is_logged_in(request),
        "firma": firma,
        "has_logo": logo_path(settings.branding_dir) is not None,
    }
    return templates.TemplateResponse(request, name, {**base, **context}, status_code=status_code)
