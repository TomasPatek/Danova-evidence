"""EET receipts from MOJE eet (Příjmy): upload, review queue, confirmation, preview."""

from __future__ import annotations

import io
import logging
from datetime import date
from typing import Any

import pypdfium2 as pdfium
from fastapi import APIRouter, Depends, HTTPException, Request
from starlette.datastructures import UploadFile
from starlette.responses import RedirectResponse, Response

from app.banks.book import BankBook
from app.config import FirmaConfig
from app.contacts import KONTAKTY_SCHEMA
from app.ingest.pdfrender import render_page
from app.invoices.service import InvoiceService
from app.jobs import ZAKAZKY_SCHEMA
from app.journal import Journal
from app.money import ZERO
from app.receipts import (
    ReceiptConfirmation,
    ReceiptError,
    ReceiptPayment,
    Receipts,
    ReceiptState,
    receipt_view,
    warnings,
    year_of,
)
from app.received import DocSource
from app.storage import LockedYearError, Record
from app.web.forms import MAX_UPLOAD_FILES, error_status, over_file_limit, parse_year
from app.web.security import verify_csrf
from app.web.templating import render

log = logging.getLogger(__name__)
router = APIRouter(prefix="/uctenky", dependencies=[Depends(verify_csrf)])

PREVIEW_SCALE = 1.6
ACCEPT_PDF = ".pdf,application/pdf"


def _receipts(request: Request) -> Receipts:
    firma = FirmaConfig.load(request.app.state.settings.firma_path)
    return Receipts(request.app.state.storage, firma)


def duplicate_notice(name: str, rec: Record, reason: str) -> dict[str, str]:
    return {
        "text": f"{name}: účtenka {rec['cislo']} už v evidenci je ({reason}), znovu se neuložila:",
        "href": f"/uctenky/{rec['id']}",
        "link": rec["id"],
    }


def new_notice(name: str, rec: Record) -> dict[str, str]:
    return {
        "text": f"{name}: účtenka EET {rec['cislo']} čeká ke kontrole v Příjmech:",
        "href": f"/uctenky/{rec['id']}",
        "link": rec["id"],
    }


# -- list and upload ------------------------------------------------------------


def _list(request: Request, filtr: str = "", rok: str = "", **ctx: Any) -> Response:
    receipts = _receipts(request)
    rows = receipts.all()
    queue = [r for r in rows if r["stav"] == ReceiptState.REVIEW]
    waiting = [r for r in rows if r["stav"] == ReceiptState.WAITING]
    years = receipts.years()
    year = parse_year(rok) or (years[0] if years else date.today().year)
    if filtr == "kontrola":
        shown = queue
    elif filtr == "cekajici":
        shown = waiting
    else:
        shown = [r for r in rows if year_of(r["id"]) == year]
    shown.sort(key=lambda r: (r["datum"], r["cas"], r["id"]), reverse=True)
    status = ctx.pop("status_code", 200)
    return render(
        request,
        "uctenky/seznam.html",
        status_code=status,
        rows=shown,
        queue_count=len(queue),
        waiting_count=len(waiting),
        filtr=filtr,
        years=years,
        year=year,
        accept=ACCEPT_PDF,
        **ctx,
    )


@router.get("")
def receipt_list(request: Request, filtr: str = "", rok: str = "") -> Response:
    return _list(request, filtr, rok)


@router.post("/nahrat")
async def receipt_upload(request: Request) -> Response:
    form = await request.form()
    files = [f for f in form.getlist("soubory") if isinstance(f, UploadFile) and f.filename]
    if not files:
        return _list(
            request,
            "kontrola",
            status_code=400,
            errors=["Vyberte PDF účtenky."],
            replace_url="/uctenky?filtr=kontrola",
        )
    limit = request.app.state.settings.max_upload_bytes
    receipts = _receipts(request)
    errors = over_file_limit([f.filename or "soubor" for f in files])
    notices: list[dict[str, str]] = []
    created: list[str] = []
    for f in files[:MAX_UPLOAD_FILES]:
        data = await f.read(limit + 1)
        name = (f.filename or "soubor")[:80]
        if len(data) > limit:
            errors.append(f"{name}: soubor je větší než {limit // (1024 * 1024)} MB.")
            continue
        try:
            got = receipts.take(data, DocSource.UPLOAD)
        except LockedYearError as exc:
            errors.append(f"{name}: {exc}")
            continue
        if got is None:
            errors.append(
                f"{name}: není to účtenka z MOJE eet s vaším IČO. Přijaté doklady (nákupy) "
                "nahrávejte ve Výdajích."
            )
        elif got.duplicate:
            notices.append(duplicate_notice(name, got.record, got.reason))
        else:
            created.append(got.record["id"])
            notices.append(new_notice(name, got.record))
    log.info("Uploaded %d EET receipts", len(created))
    if not errors and len(created) == 1 and len(notices) == 1:
        return RedirectResponse(f"/uctenky/{created[0]}", status_code=303)
    return _list(
        request,
        "kontrola",
        status_code=400 if errors else 200,
        errors=errors,
        notices=notices,
        replace_url="/uctenky?filtr=kontrola",
    )


# -- detail ---------------------------------------------------------------------


def _get(request: Request, receipt_id: str) -> Record:
    rec = _receipts(request).get(receipt_id)
    if rec is None:
        raise HTTPException(404, "Účtenka neexistuje.")
    return rec


def _pages(receipts: Receipts, rec: Record) -> int:
    path = receipts.file_path(rec)
    if path is None:
        return 0
    try:
        pdf = pdfium.PdfDocument(str(path))
    except pdfium.PdfiumError:
        return 0
    try:
        return min(len(pdf), 3)
    finally:
        pdf.close()


def _jobs(request: Request, current: str = "") -> list[Record]:
    jobs = [
        j
        for j in request.app.state.storage.table(ZAKAZKY_SCHEMA).all()
        if j["stav"] != "uhrazeno" or j["id"] == current
    ]
    jobs.sort(key=lambda j: j["id"], reverse=True)
    return jobs


def _detail(request: Request, rec: Record, status_code: int = 200, **ctx: Any) -> Response:
    receipts = _receipts(request)
    contacts = request.app.state.storage.table(KONTAKTY_SCHEMA).all()
    contacts.sort(key=lambda c: c["nazev"].casefold())
    invoices = receipts.open_invoices() if rec["stav"] == ReceiptState.REVIEW else []
    svc_paid = InvoiceService(receipts.storage, receipts.firma).paid_amounts() if invoices else {}
    v = ctx.pop("v", None) or {
        "zpusob_uhrady": rec["zpusob_uhrady"] or ReceiptPayment.CASH.value,
        "zakazka_id": rec["zakazka_id"],
        "kontakt_id": rec["kontakt_id"],
        "faktura": rec["faktura"] or receipts.suggested_invoice(rec),
        "poznamka": rec["poznamka"],
    }
    amount = rec["castka"]
    return render(
        request,
        "uctenky/detail.html",
        status_code=status_code,
        r=rec,
        v=v,
        warnings=warnings(rec),
        bookable=amount is not None and amount > ZERO,
        suggested=receipts.suggested_invoice(rec) if rec["stav"] == ReceiptState.REVIEW else "",
        pages=_pages(receipts, rec),
        contacts={c["id"]: c for c in contacts},
        contact_list=contacts,
        jobs=_jobs(request, rec["zakazka_id"]),
        invoices=invoices,
        invoice_rest={i["cislo"]: i["castka"] - svc_paid.get(i["cislo"], ZERO) for i in invoices},
        methods=ReceiptPayment,
        journal_ready=Journal(receipts.storage, receipts.firma).ready,
        bank_paired=receipts.bank_paired(rec),
        **receipt_view(receipts, rec),
        **ctx,
    )


@router.get("/{receipt_id}")
def receipt_detail(request: Request, receipt_id: str) -> Response:
    return _detail(request, _get(request, receipt_id))


@router.post("/{receipt_id}")
async def receipt_confirm(request: Request, receipt_id: str) -> Response:
    rec = _get(request, receipt_id)
    form = await request.form()
    v = {
        k: str(form.get(k, "")).strip()
        for k in ("zpusob_uhrady", "zakazka_id", "kontakt_id", "faktura", "poznamka")
    }
    receipts = _receipts(request)
    try:
        receipts.confirm(
            receipt_id,
            ReceiptConfirmation(
                zpusob_uhrady=v["zpusob_uhrady"],
                zakazka_id=v["zakazka_id"],
                kontakt_id=v["kontakt_id"],
                faktura=v["faktura"],
                poznamka=v["poznamka"],
            ),
        )
    except (ReceiptError, LockedYearError) as exc:
        return _detail(request, rec, status_code=error_status(exc), errors=[str(exc)], v=v)
    log.info("EET receipt confirmed")
    if v["zpusob_uhrady"] != ReceiptPayment.CASH.value:
        # The money may already be on the account (a QR payment is instant).
        book = BankBook(receipts.storage, receipts.firma)
        for movement in book.open_movements():
            book.auto_match(movement)
    nxt = receipts.queue()
    if nxt:
        return RedirectResponse(f"/uctenky/{nxt[0]['id']}?potvrzeno={receipt_id}", status_code=303)
    return RedirectResponse(f"/uctenky/{receipt_id}?ulozeno=1", status_code=303)


@router.post("/{receipt_id}/vratit")
def receipt_reopen(request: Request, receipt_id: str) -> Response:
    try:
        _receipts(request).reopen(receipt_id)
    except (ReceiptError, LockedYearError) as exc:
        return _detail(
            request, _get(request, receipt_id), status_code=error_status(exc), errors=[str(exc)]
        )
    return RedirectResponse(f"/uctenky/{receipt_id}", status_code=303)


@router.post("/{receipt_id}/smazat")
def receipt_delete(request: Request, receipt_id: str) -> Response:
    try:
        _receipts(request).delete(receipt_id)
    except (ReceiptError, LockedYearError) as exc:
        return _detail(
            request, _get(request, receipt_id), status_code=error_status(exc), errors=[str(exc)]
        )
    log.info("EET receipt deleted")
    return RedirectResponse("/uctenky?filtr=kontrola&smazano=1", status_code=303)


# -- files ----------------------------------------------------------------------


@router.get("/{receipt_id}/soubor")
def receipt_file(request: Request, receipt_id: str) -> Response:
    rec = _get(request, receipt_id)
    path = _receipts(request).file_path(rec)
    if path is None:
        raise HTTPException(404, "Účtenka nemá soubor.")
    name = rec["cislo"].replace("/", "-") or receipt_id
    return Response(
        path.read_bytes(),
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{name}.pdf"'},
    )


@router.get("/{receipt_id}/nahled.png")
def receipt_preview(request: Request, receipt_id: str, strana: int = 1) -> Response:
    """Page preview as PNG (works on iPhone, never runs anything from the PDF)."""
    rec = _get(request, receipt_id)
    path = _receipts(request).file_path(rec)
    if path is None:
        raise HTTPException(404, "Náhled není k dispozici.")
    try:
        pdf = pdfium.PdfDocument(str(path))
        try:
            if not 1 <= strana <= len(pdf):
                raise HTTPException(404, "Strana neexistuje.")
            image = render_page(pdf[strana - 1], PREVIEW_SCALE)
        finally:
            pdf.close()
    except (pdfium.PdfiumError, OSError, ValueError) as exc:
        raise HTTPException(404, "Náhled se nepodařilo vytvořit.") from exc
    buf = io.BytesIO()
    image.convert("RGB").save(buf, format="PNG")
    return Response(buf.getvalue(), media_type="image/png", headers={"Cache-Control": "no-cache"})
