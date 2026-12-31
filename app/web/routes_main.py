"""Dashboard, settings, branding assets and health check."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, Request
from starlette.responses import FileResponse, RedirectResponse, Response

from app.banks.balance import Balances
from app.banks.book import BankBook
from app.config import FirmaConfig
from app.invoices.schemas import InvoiceState
from app.invoices.service import OPEN_STATES, InvoiceService
from app.jobs import ZAKAZKY_SCHEMA, is_running
from app.journal import Journal
from app.mail.fetch import MailProcessor
from app.money import ZERO, sum_money
from app.receipts import Receipts, ReceiptState
from app.received import DocState, ReceivedDocs
from app.storage import Record
from app.updates import RELEASES_PAGE, UPDATE_GUIDE, UpdateChecker, state_path
from app.web.branding import logo_path, theme_path
from app.web.routes_jobs import job_warnings
from app.web.security import verify_csrf
from app.web.templating import render

router = APIRouter(dependencies=[Depends(verify_csrf)])


def _updates(request: Request) -> UpdateChecker:
    settings = request.app.state.settings
    return UpdateChecker(state_path(settings.data_dir), request.app.state.update_fetch)


def _update_context(request: Request) -> dict[str, Any]:
    checker = _updates(request)
    return {
        "update": checker.available() if request.app.state.settings.update_check else None,
        "update_guide": UPDATE_GUIDE,
        "releases_page": RELEASES_PAGE,
    }


@router.get("/favicon.ico")
def favicon() -> Response:
    return FileResponse(
        Path(__file__).parent / "static" / "icons" / "icon-192.png", media_type="image/png"
    )


@router.get("/zdravi")
def health() -> dict[str, str]:
    return {"stav": "ok"}


@router.get("/")
def dashboard(request: Request) -> Response:
    firma = FirmaConfig.load(request.app.state.settings.firma_path)
    if not firma.aplikace.pruvodce_dokoncen:
        return RedirectResponse("/pruvodce", status_code=303)
    return render(request, "prehled.html", **_overview(request, firma), **_update_context(request))


def _overview(request: Request, firma: FirmaConfig) -> dict[str, Any]:
    svc = InvoiceService(request.app.state.storage, firma)
    today = date.today()
    invoices = svc.all_invoices()
    unpaid = [i for i in invoices if i["stav"] in OPEN_STATES]
    paid = svc.paid_amounts()
    overdue = [i for i in unpaid if i["datum_splatnosti"] < today]
    this_year = [
        i
        for i in invoices
        if i["datum_vystaveni"].year == today.year and i["stav"] != InvoiceState.CANCELLED
    ]
    jobs = request.app.state.storage.table(ZAKAZKY_SCHEMA).all()
    # Work still going on, also when a deposit invoice is already issued (or paid).
    running = [j for j in jobs if is_running(j)]
    received = ReceivedDocs(request.app.state.storage, firma)
    docs = received.all()
    booked = [d for d in docs if d["stav"] != DocState.REVIEW]
    receipts = Receipts(request.app.state.storage, firma).all()
    warn_jobs = [
        j
        for j in jobs
        if job_warnings(
            j,
            svc_job(invoices, j["id"]),
            [d for d in booked if d["zakazka_id"] == j["id"]],
            [r for r in receipts if r["zakazka_id"] == j["id"]],
        )
    ]
    journal = Journal(request.app.state.storage, firma)
    report = journal.et_report(today.year) if journal.ready else None
    return {
        "receipt_queue": sum(1 for r in receipts if r["stav"] == ReceiptState.REVIEW),
        "receipt_waiting": sum(1 for r in receipts if r["stav"] == ReceiptState.WAITING),
        # Partial payments are already in the cash book: only the rest is owed.
        "unpaid_sum": sum_money(
            max(i["castka"] - paid.get(i["cislo"], ZERO), ZERO) for i in unpaid
        ),
        "unpaid_count": len(unpaid),
        "overdue": sorted(overdue, key=lambda i: i["datum_splatnosti"]),
        "invoiced_year": sum_money(i["castka"] for i in this_year),
        "paid_year": sum_money(i["castka"] for i in this_year if i["stav"] == InvoiceState.PAID),
        "year": today.year,
        "running_jobs": len(running),
        "warn_jobs": warn_jobs,
        "queue_count": sum(1 for d in docs if d["stav"] == DocState.REVIEW),
        "unpaid_docs": [
            d for d in docs if d["stav"] == DocState.CONFIRMED and not d["navazuje_na"]
        ],
        "journal_report": report,
        "bank_open": len(BankBook(request.app.state.storage, firma).open_movements()),
        "balance": Balances(request.app.state.storage, firma).latest(),
        "unknown_mail": MailProcessor(
            request.app.state.storage, firma, request.app.state.settings
        ).unknown(),
    }


def svc_job(invoices: list[Record], job_id: str) -> list[Record]:
    return [i for i in invoices if i["zakazka_id"] == job_id]


@router.get("/nastaveni")
def settings_page(request: Request) -> Response:
    storage = request.app.state.storage
    firma = FirmaConfig.load(request.app.state.settings.firma_path)
    lockable = storage.lockable_years(Journal(storage, firma).start)
    return render(
        request,
        "nastaveni.html",
        locked_years=storage.locked_years(),
        lockable_years=lockable,
        lock_default=date.today().year - 1,
        passkey_enabled=request.app.state.passkeys.enabled,
        passkeys=request.app.state.passkeys.store.all(),
        update_check=request.app.state.settings.update_check,
        update_state=_updates(request).state(),
        **_update_context(request),
    )


@router.post("/nastaveni/aktualizace")
def check_updates(request: Request) -> Response:
    """Check for a new version right now (the button in Nastavení)."""
    if not request.app.state.settings.update_check:
        return RedirectResponse("/nastaveni#verze", status_code=303)
    _updates(request).check()
    return RedirectResponse("/nastaveni?zkontrolovano=1#verze", status_code=303)


@router.get("/branding/theme.css")
def theme_css(request: Request) -> Response:
    path = theme_path(request.app.state.settings.branding_dir)
    return FileResponse(path, media_type="text/css", headers={"Cache-Control": "no-cache"})


@router.get("/branding/logo")
def logo(request: Request) -> Response:
    path = logo_path(request.app.state.settings.branding_dir)
    if path is None:
        return Response(status_code=404)
    media = "image/svg+xml" if path.suffix == ".svg" else "image/png"
    return FileResponse(
        path,
        media_type=media,
        headers={
            "Cache-Control": "no-cache",
            # SVG opened directly must not run anything.
            "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; sandbox",
        },
    )
