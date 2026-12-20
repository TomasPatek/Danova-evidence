"""Received documents: upload, review queue, manual entry, payment, preview."""

from __future__ import annotations

import io
import logging
from datetime import date
from decimal import Decimal
from typing import Any

import pypdfium2 as pdfium
from fastapi import APIRouter, Depends, HTTPException, Request
from PIL import Image, ImageOps
from starlette.datastructures import FormData, UploadFile
from starlette.responses import RedirectResponse, Response

from app.ares.client import AresUnavailable
from app.ares.ico import normalize_ico, validate_ico
from app.banks.book import BankBook
from app.config import FirmaConfig
from app.contacts import KONTAKTY_SCHEMA
from app.ingest.files import ACCEPT, UploadError
from app.ingest.own_invoice import Customer
from app.ingest.pdfrender import render_page
from app.invoices.service import DraftLine, InvoiceDraft
from app.jobs import ZAKAZKY_SCHEMA
from app.journal import Journal, PaymentMethod
from app.money import amount_error, parse_user_amount
from app.receipts import intake
from app.received import (
    OWN_INVOICE_TYPE,
    Confirmation,
    DocSource,
    DocState,
    DocType,
    Duplicate,
    ReceivedDocs,
    ReceivedError,
    year_of,
)
from app.storage import LockedYearError, Record
from app.tax.categories import EXPENSE_COLUMNS, hints_for_expense
from app.web.forms import (
    MAX_UPLOAD_FILES,
    error_status,
    over_file_limit,
    parse_date,
    parse_year,
)
from app.web.routes_receipts import duplicate_notice, new_notice
from app.web.security import verify_csrf
from app.web.templating import render

log = logging.getLogger(__name__)
router = APIRouter(prefix="/doklady", dependencies=[Depends(verify_csrf)])

PREVIEW_SCALE = 1.4


def _docs(request: Request) -> ReceivedDocs:
    firma = FirmaConfig.load(request.app.state.settings.firma_path)
    return ReceivedDocs(request.app.state.storage, firma)


def _rematch_bank(request: Request) -> None:
    """A document just paid (maybe with a transaction code) can match an open bank movement."""
    book = BankBook(request.app.state.storage, _docs(request).firma)
    for movement in book.open_movements():
        book.auto_match(movement)


def _jobs(request: Request, current: str = "") -> list[Record]:
    # Costs can arrive after invoicing too (that is what the job warning is for).
    jobs = [
        j
        for j in request.app.state.storage.table(ZAKAZKY_SCHEMA).all()
        if j["stav"] != "uhrazeno" or j["id"] == current
    ]
    jobs.sort(key=lambda j: j["id"], reverse=True)
    return jobs


def _cash_warning(
    request: Request, doc_id: str | None, when: date | None, method: str, amount: Decimal | None
) -> str | None:
    """Warning when paying a document in cash would take the cash desk below zero.

    Nothing is written for a document that follows the payment of another one, and an
    edit that keeps the same cash payment changes nothing either.
    """
    if when is None or amount is None or method != PaymentMethod.CASH.value:
        return None
    docs = _docs(request)
    journal = Journal(request.app.state.storage, docs.firma)
    exclude: set[str] = set()
    if doc_id is not None:
        doc = docs.get(doc_id)
        if doc is None or doc["navazuje_na"]:
            return None
        rows = journal.for_document(doc_id)
        if any(
            r["ucet"] == "hotovost" and r["datum_uhrady"] == when and r["castka"] == amount
            for r in rows
        ):
            return None
        exclude = {r["id"] for r in rows}
    short = journal.cash_shortfall(when, amount, exclude=exclude)
    return short.message() if short is not None else None


def _review_cash_warning(
    request: Request, doc_id: str | None, conf: Confirmation, form: FormData
) -> str | None:
    if form.get("pokladna_minus") or conf.datum_uhrady is None:
        return None
    if doc_id is not None:
        docs = _docs(request)
        doc = docs.require(doc_id)
        planned = {
            **doc,
            "typ": conf.typ,
            "vs": conf.vs.strip(),
            "ucet": conf.ucet.strip(),
            "datum_vystaveni": conf.datum_vystaveni,
        }
        if (
            doc["stav"] == DocState.REVIEW
            and not doc["navazuje_na"]
            and not docs.children(doc_id)
            and docs.payment_root(planned) is not None
        ):
            return None  # it will follow the payment of the first document
    return _cash_warning(request, doc_id, conf.datum_uhrady, conf.zpusob_uhrady, conf.castka)


# -- list and upload ------------------------------------------------------------


@router.get("")
def doc_list(request: Request, filtr: str = "", rok: str = "") -> Response:
    docs = _docs(request)
    rows = docs.all()
    queue = [d for d in rows if d["stav"] == DocState.REVIEW]
    unpaid = [d for d in rows if d["stav"] == DocState.CONFIRMED]
    if filtr == "kontrola":
        shown = queue
    elif filtr == "neuhrazene":
        shown = unpaid
    else:
        years = docs.years()
        year = parse_year(rok) or (years[0] if years else date.today().year)
        shown = [d for d in rows if year_of(d["id"]) == year]
    shown.sort(key=lambda d: d["id"], reverse=True)
    return render(
        request,
        "doklady/seznam.html",
        rows=shown,
        duplicates=_queue_duplicates(docs, shown),
        queue_count=len(queue),
        unpaid_count=len(unpaid),
        filtr=filtr,
        accept=ACCEPT,
        years=docs.years(),
        rok=rok,
    )


@router.post("/nahrat")
async def doc_upload(request: Request) -> Response:
    form = await request.form()
    files = [f for f in form.getlist("soubory") if isinstance(f, UploadFile) and f.filename]
    source = DocSource.PHOTO if form.get("zdroj") == "foto" else DocSource.UPLOAD
    if not files:
        return _list_with_errors(request, ["Vyberte soubor s dokladem."])
    limit = request.app.state.settings.max_upload_bytes
    docs = _docs(request)
    created: list[str] = []
    receipts: list[str] = []
    notices: list[dict[str, str]] = []
    errors = over_file_limit([f.filename or "soubor" for f in files])
    for f in files[:MAX_UPLOAD_FILES]:
        data = await f.read(limit + 1)
        name = (f.filename or "soubor")[:80]
        if len(data) > limit:
            errors.append(f"{name}: soubor je větší než {limit // (1024 * 1024)} MB.")
            continue
        try:
            got = intake(request.app.state.storage, docs.firma, data, source)
        except (UploadError, LockedYearError) as exc:
            errors.append(f"{name}: {exc}")
            continue
        # Your own receipt from MOJE eet is income: it waits in Příjmy, not here.
        if got.duplicate:
            notices.append(duplicate_notice(name, got.record, got.reason))
        elif got.kind == "uctenka":
            receipts.append(got.record["id"])
            notices.append(new_notice(name, got.record))
        else:
            created.append(got.record["id"])
    log.info("Uploaded %d received documents, %d EET receipts", len(created), len(receipts))
    if not errors and not created and len(receipts) == 1 and len(notices) == 1:
        return RedirectResponse(f"/uctenky/{receipts[0]}", status_code=303)
    if errors or notices:
        return _list_with_errors(request, errors, uploaded=len(created), notices=notices)
    target = f"/doklady/{created[0]}" if len(created) == 1 else "/doklady?filtr=kontrola"
    if request.headers.get("HX-Request"):
        # Photo form submitted by HTMX: let the browser load the review page.
        return Response(status_code=204, headers={"HX-Redirect": target})
    return RedirectResponse(target, status_code=303)


def _queue_duplicates(docs: ReceivedDocs, rows: list[Record]) -> dict[str, list[Duplicate]]:
    """Possible duplicates of the documents waiting for review (shown in the list)."""
    out = {}
    for d in rows:
        if d["stav"] == DocState.REVIEW and (found := docs.duplicates(d)):
            out[d["id"]] = found
    return out


def _list_with_errors(
    request: Request,
    errors: list[str],
    uploaded: int = 0,
    notices: list[dict[str, str]] | None = None,
) -> Response:
    docs = _docs(request)
    rows = docs.queue()
    return render(
        request,
        "doklady/seznam.html",
        status_code=400 if errors else 200,
        notices=notices or [],
        rows=rows,
        duplicates=_queue_duplicates(docs, rows),
        queue_count=len(rows),
        unpaid_count=len([d for d in docs.all() if d["stav"] == DocState.CONFIRMED]),
        filtr="kontrola",
        accept=ACCEPT,
        years=docs.years(),
        rok="",
        errors=errors,
        info=f"Nahráno dokladů: {uploaded}." if uploaded else None,
        replace_url="/doklady?filtr=kontrola",
    )


# -- form ----------------------------------------------------------------------


def _form_page(request: Request, doc: Record, status_code: int = 200, **ctx: Any) -> Response:
    uncertain = set(filter(None, str(doc.get("nejista_pole") or "").split(",")))
    hints = []
    if doc.get("castka") and doc.get("kategorie"):
        hints = hints_for_expense(int(doc["kategorie"]), doc["castka"])
    docs = _docs(request)
    kind = docs.file_kind(doc) if doc.get("id") and doc.get("soubor") else None
    pages = 0
    if kind is not None and kind.is_pdf:
        path = docs.file_path(doc)
        if path is not None:
            try:
                pdf = pdfium.PdfDocument(str(path))
                pages = min(len(pdf), 5)
                pdf.close()
            except pdfium.PdfiumError:
                pages = 0
    elif kind is not None and kind.is_image:
        pages = 1
    return render(
        request,
        "doklady/detail.html",
        status_code=status_code,
        d=doc,
        uncertain=uncertain,
        hints=hints,
        kind=kind,
        pages=pages,
        categories=EXPENSE_COLUMNS,
        methods=PaymentMethod,
        types=DocType,
        jobs=_jobs(request, str(doc.get("zakazka_id") or "")),
        children=docs.children(str(doc["id"])) if doc.get("id") else [],
        link_options=docs.link_options(doc) if doc.get("id") and "navazuje_na" in doc else [],
        duplicates=_duplicates_of(docs, doc),
        journal_ready=Journal(request.app.state.storage, docs.firma).ready,
        journal_rows=(
            Journal(request.app.state.storage, docs.firma).for_document(str(doc["id"]))
            if doc.get("id")
            else []
        ),
        today=date.today(),
        **ctx,
    )


def _duplicates_of(docs: ReceivedDocs, doc: Record) -> list[Duplicate]:
    """Earlier documents the shown one may duplicate (also for values typed in the form)."""
    if not doc.get("id") and not doc.get("cislo_dodavatele"):
        return []
    return docs.duplicates(doc)


def _confirmation(form: FormData) -> tuple[Confirmation, list[str], dict[str, Any]]:
    errors: list[str] = []
    raw = {
        k: str(form.get(k, "")).strip()
        for k in (
            "typ",
            "dodavatel_ico",
            "dodavatel_nazev",
            "cislo_dodavatele",
            "datum_vystaveni",
            "datum_splatnosti",
            "castka",
            "vs",
            "ucet",
            "popis",
            "kategorie",
            "zakazka_id",
            "zpusob_uhrady",
            "datum_uhrady",
            "poznamka",
            "kod_transakce",
        )
    }
    issued = parse_date(raw["datum_vystaveni"], "datum vystavení", errors, required=False)
    due = parse_date(raw["datum_splatnosti"], "datum splatnosti", errors, required=False)
    paid = None
    if form.get("uhrazeno"):
        paid = parse_date(raw["datum_uhrady"], "datum úhrady", errors)
    amount = None
    if raw["castka"]:
        try:
            amount = parse_user_amount(raw["castka"])
        except ValueError as exc:
            errors.append(amount_error(exc))
    try:
        column = int(raw["kategorie"])
    except ValueError:
        column = 0
    conf = Confirmation(
        typ=raw["typ"],
        dodavatel_ico=raw["dodavatel_ico"].replace(" ", ""),
        dodavatel_nazev=raw["dodavatel_nazev"],
        cislo_dodavatele=raw["cislo_dodavatele"],
        datum_vystaveni=issued,
        datum_splatnosti=due,
        castka=amount,
        vs=raw["vs"],
        ucet=raw["ucet"],
        popis=raw["popis"],
        kategorie=column,
        zakazka_id=raw["zakazka_id"],
        zpusob_uhrady=raw["zpusob_uhrady"],
        datum_uhrady=paid,
        poznamka=raw["poznamka"],
        kod_transakce=raw["kod_transakce"],
        neni_duplicita=bool(form.get("neni_duplicita")),
    )
    # Values to redisplay the form after an error.
    echo: dict[str, Any] = {
        **raw,
        "castka": amount,
        "kategorie": column or None,
        "datum_vystaveni": issued,
        "datum_splatnosti": due,
        "datum_uhrady": paid,
        "neni_duplicita": conf.neni_duplicita,
    }
    return conf, errors, echo


@router.get("/novy")
def doc_new(request: Request) -> Response:
    doc: Record = {
        "id": "",
        "typ": "faktura",
        "stav": "",
        "kategorie": 15,
        "zpusob_uhrady": "převod",
        "datum_vystaveni": date.today(),
        "mena": "CZK",
        "soubor": "",
        "nejista_pole": "",
    }
    return _form_page(request, doc, manual=True)


@router.post("/novy")
async def doc_create(request: Request) -> Response:
    form = await request.form()
    conf, errors, echo = _confirmation(form)
    status = 400
    cash_warning = None if errors else _review_cash_warning(request, None, conf, form)
    if not errors and not cash_warning:
        try:
            rec = _docs(request).confirm(None, conf)
        except (ReceivedError, LockedYearError) as exc:
            errors = str(exc).splitlines()
            status = error_status(exc)
        else:
            _rematch_bank(request)
            return RedirectResponse(f"/doklady/{rec['id']}?ulozeno=1", status_code=303)
    doc = {"id": "", "stav": "", "soubor": "", "nejista_pole": "", **echo}
    return _form_page(
        request, doc, status_code=status, errors=errors, manual=True, cash_warning=cash_warning
    )


@router.get("/ares")
def doc_ares(request: Request, dodavatel_ico: str = "") -> Response:
    """HTMX: supplier fields from ARES."""
    ico = dodavatel_ico.replace(" ", "")
    ctx: dict[str, Any] = {
        "ico": ico,
        "supplier_name": request.query_params.get("dodavatel_nazev", ""),
    }
    if not validate_ico(ico):
        ctx["errors"] = ["IČO nemá platný kontrolní součet."]
    else:
        try:
            subj = request.app.state.ares.lookup(ico)
        except AresUnavailable:
            subj = None
            ctx["errors"] = ["ARES je teď nedostupný."]
        if subj is not None:
            ctx.update(
                ico=normalize_ico(ico), supplier_name=subj.nazev, info="Dodavatel ověřen v ARES."
            )
        elif "errors" not in ctx:
            ctx["errors"] = ["Subjekt s tímto IČO v ARES neexistuje."]
    return render(request, "doklady/_dodavatel.html", uncertain=set(), **ctx)


# -- detail ---------------------------------------------------------------------


def _get(request: Request, doc_id: str) -> Record:
    doc = _docs(request).get(doc_id)
    if doc is None:
        raise HTTPException(404, "Doklad neexistuje.")
    return doc


def _own_page(request: Request, doc: Record, status_code: int = 200, **ctx: Any) -> Response:
    docs = _docs(request)
    own = docs.own_invoice(doc)
    contacts = request.app.state.storage.table(KONTAKTY_SCHEMA).all()
    contacts.sort(key=lambda c: c["nazev"].casefold())
    v = ctx.pop("v", None)
    if v is None and own is not None:
        c = own.customer
        match = next(
            (k for k in contacts if (c.ico and k["ico"] == c.ico) or k["nazev"] == c.nazev), None
        )
        v = {
            "cislo": own.cislo,
            "vs": own.vs,
            "kontakt_id": match["id"] if match else "",
            "nazev": c.nazev,
            "ulice": c.ulice,
            "psc": c.psc,
            "mesto": c.mesto,
            "ico": c.ico,
            "datum_vystaveni": own.datum_vystaveni.isoformat() if own.datum_vystaveni else "",
            "datum_splatnosti": own.datum_splatnosti.isoformat() if own.datum_splatnosti else "",
            "castka": f"{own.castka:.2f}".replace(".", ",") if own.castka else "",
            "popis": own.popis,
            "zakazka_id": "",
            # Read from the PDF ("Zaplaceno", "Forma úhrady: hotově"): paid before issuing.
            "uhrazeno": "1" if doc["datum_uhrady"] else "",
            "datum_uhrady": doc["datum_uhrady"].isoformat() if doc["datum_uhrady"] else "",
            "zpusob_uhrady": doc["zpusob_uhrady"] or PaymentMethod.TRANSFER.value,
        }
    pages = 0
    path = docs.file_path(doc)
    if path is not None:
        try:
            pdf = pdfium.PdfDocument(str(path))
            pages = min(len(pdf), 5)
            pdf.close()
        except pdfium.PdfiumError:
            pages = 0
    return render(
        request,
        "doklady/vydana.html",
        status_code=status_code,
        d=doc,
        v=v or {},
        contacts=contacts,
        jobs=_jobs(request),
        pages=pages,
        methods=PaymentMethod,
        today=date.today(),
        **ctx,
    )


@router.get("/{doc_id}")
def doc_detail(request: Request, doc_id: str) -> Response:
    doc = _get(request, doc_id)
    if doc["typ"] == OWN_INVOICE_TYPE and doc["stav"] == DocState.REVIEW:
        return _own_page(request, doc)
    return _form_page(request, doc)


@router.post("/{doc_id}/prevzit")
async def doc_take_over(request: Request, doc_id: str) -> Response:
    doc = _get(request, doc_id)
    form = await request.form()
    v = {
        k: str(form.get(k, "")).strip()
        for k in (
            "cislo",
            "vs",
            "kontakt_id",
            "nazev",
            "ulice",
            "psc",
            "mesto",
            "ico",
            "datum_vystaveni",
            "datum_splatnosti",
            "castka",
            "popis",
            "zakazka_id",
            "uhrazeno",
            "datum_uhrady",
            "zpusob_uhrady",
        )
    }
    errors: list[str] = []
    issued = parse_date(v["datum_vystaveni"], "datum vystavení", errors)
    paid = None
    if v["uhrazeno"]:
        when = parse_date(v["datum_uhrady"], "datum úhrady", errors)
        if when is not None and when > date.today():
            errors.append("Datum úhrady nesmí být v budoucnosti.")
        method = (
            PaymentMethod(v["zpusob_uhrady"])
            if v["zpusob_uhrady"] in {m.value for m in PaymentMethod}
            else PaymentMethod.TRANSFER
        )
        if when is not None:
            paid = (when, method)
    due = parse_date(v["datum_splatnosti"], "datum splatnosti", errors)
    try:
        amount = parse_user_amount(v["castka"])
    except ValueError as exc:
        errors.append(amount_error(exc))
        amount = None
    if not v["popis"]:
        errors.append("Vyplňte, co fakturujete.")
    status = 400
    if not errors and issued and due and amount is not None:
        draft = InvoiceDraft(
            kontakt_id=v["kontakt_id"],
            zakazka_id=v["zakazka_id"],
            datum_vystaveni=issued,
            datum_splatnosti=due,
            lines=[DraftLine(v["popis"], Decimal("1"), "", amount)],
        )
        customer = Customer(
            nazev=v["nazev"],
            ulice=v["ulice"],
            psc=v["psc"].replace(" ", ""),
            mesto=v["mesto"],
            ico=v["ico"].replace(" ", ""),
        )
        docs = _docs(request)
        try:
            invoice = docs.take_over(doc_id, v["cislo"], customer, draft, vs=v["vs"], paid=paid)
        except (ReceivedError, LockedYearError) as exc:
            errors = str(exc).splitlines()
            status = error_status(exc)
        else:
            _rematch_bank(request)
            log.info("Own invoice taken over")
            return RedirectResponse(f"/faktury/{invoice['cislo']}?prevzato=1", status_code=303)
    return _own_page(request, doc, status_code=status, v=v, errors=errors)


@router.post("/{doc_id}")
async def doc_confirm(request: Request, doc_id: str) -> Response:
    doc = _get(request, doc_id)
    form = await request.form()
    conf, errors, echo = _confirmation(form)
    status = 400
    cash_warning = None if errors else _review_cash_warning(request, doc_id, conf, form)
    if not errors and not cash_warning:
        try:
            _docs(request).confirm(doc_id, conf)
        except (ReceivedError, LockedYearError) as exc:
            errors = str(exc).splitlines()
            status = error_status(exc)
        else:
            _rematch_bank(request)
            nxt = _docs(request).queue()
            if doc["stav"] == DocState.REVIEW and nxt:
                return RedirectResponse(
                    f"/doklady/{nxt[0]['id']}?potvrzeno={doc_id}", status_code=303
                )
            return RedirectResponse(f"/doklady/{doc_id}?ulozeno=1", status_code=303)
    return _form_page(
        request, {**doc, **echo}, status_code=status, errors=errors, cash_warning=cash_warning
    )


@router.post("/{doc_id}/uhradit")
async def doc_pay(request: Request, doc_id: str) -> Response:
    form = await request.form()
    errors: list[str] = []
    when = parse_date(str(form.get("datum_uhrady", "")), "datum úhrady", errors)
    method = str(form.get("zpusob_uhrady", ""))
    if method not in {m.value for m in PaymentMethod}:
        errors.append("Vyberte způsob úhrady.")
    if when and when > date.today():
        errors.append("Datum úhrady nesmí být v budoucnosti.")
    status = 400
    cash_warning = None
    if not errors and when and not form.get("pokladna_minus"):
        doc = _get(request, doc_id)
        if doc["stav"] == DocState.CONFIRMED and not doc["navazuje_na"]:
            cash_warning = _cash_warning(request, doc_id, when, method, doc["castka"])
    if cash_warning:
        return _form_page(
            request,
            _get(request, doc_id),
            status_code=400,
            pay_warning=cash_warning,
            pay_values={
                "datum_uhrady": when.isoformat() if when else "",
                "zpusob_uhrady": method,
                "kod_transakce": str(form.get("kod_transakce", "")).strip(),
            },
        )
    if not errors and when:
        try:
            _docs(request).pay(
                doc_id, when, PaymentMethod(method), str(form.get("kod_transakce", "")).strip()
            )
        except (ReceivedError, LockedYearError) as exc:
            errors.append(str(exc))
            status = error_status(exc)
    if errors:
        return _form_page(
            request, _get(request, doc_id), status_code=status, errors=errors, pay_form=form
        )
    _rematch_bank(request)
    return RedirectResponse(f"/doklady/{doc_id}", status_code=303)


@router.post("/{doc_id}/neuhrazeno")
def doc_unpay(request: Request, doc_id: str) -> Response:
    try:
        _docs(request).unpay(doc_id)
    except (ReceivedError, LockedYearError) as exc:
        return _form_page(
            request, _get(request, doc_id), status_code=error_status(exc), errors=[str(exc)]
        )
    return RedirectResponse(f"/doklady/{doc_id}", status_code=303)


@router.post("/{doc_id}/navazat")
async def doc_link(request: Request, doc_id: str) -> Response:
    form = await request.form()
    try:
        _docs(request).link(doc_id, str(form.get("k", "")).strip())
    except (ReceivedError, LockedYearError) as exc:
        return _form_page(
            request, _get(request, doc_id), status_code=error_status(exc), errors=[str(exc)]
        )
    log.info("Received document linked to another one of the same payment")
    return RedirectResponse(f"/doklady/{doc_id}?ulozeno=1", status_code=303)


@router.post("/{doc_id}/samostatne")
def doc_unlink(request: Request, doc_id: str) -> Response:
    try:
        _docs(request).unlink(doc_id)
    except (ReceivedError, LockedYearError) as exc:
        return _form_page(
            request, _get(request, doc_id), status_code=error_status(exc), errors=[str(exc)]
        )
    return RedirectResponse(f"/doklady/{doc_id}", status_code=303)


@router.post("/{doc_id}/smazat")
def doc_discard(request: Request, doc_id: str) -> Response:
    try:
        _docs(request).discard(doc_id)
    except (ReceivedError, LockedYearError) as exc:
        return _form_page(
            request, _get(request, doc_id), status_code=error_status(exc), errors=[str(exc)]
        )
    return RedirectResponse("/doklady?filtr=kontrola", status_code=303)


# -- files ----------------------------------------------------------------------


@router.get("/{doc_id}/soubor")
def doc_file(request: Request, doc_id: str) -> Response:
    docs = _docs(request)
    doc = _get(request, doc_id)
    path, kind = docs.file_path(doc), docs.file_kind(doc)
    if path is None or kind is None:
        raise HTTPException(404, "Doklad nemá soubor.")
    return Response(
        path.read_bytes(),
        media_type=kind.mime,
        headers={"Content-Disposition": f'attachment; filename="{doc_id}.{kind.ext}"'},
    )


@router.get("/{doc_id}/nahled.png")
def doc_preview(request: Request, doc_id: str, strana: int = 1) -> Response:
    """Page preview as PNG (works on iPhone, never runs anything from the document)."""
    docs = _docs(request)
    doc = _get(request, doc_id)
    path, kind = docs.file_path(doc), docs.file_kind(doc)
    if path is None or kind is None or not (kind.is_pdf or kind.is_image):
        raise HTTPException(404, "Náhled není k dispozici.")
    try:
        if kind.is_pdf:
            pdf = pdfium.PdfDocument(str(path))
            try:
                if not 1 <= strana <= len(pdf):
                    raise HTTPException(404, "Strana neexistuje.")
                image = render_page(pdf[strana - 1], PREVIEW_SCALE)
            finally:
                pdf.close()
        else:
            image = ImageOps.exif_transpose(Image.open(path))
            image.thumbnail((1400, 1400))
    except (pdfium.PdfiumError, OSError, ValueError, Image.DecompressionBombError) as exc:
        raise HTTPException(404, "Náhled se nepodařilo vytvořit.") from exc
    buf = io.BytesIO()
    image.convert("RGB").save(buf, format="PNG")
    return Response(buf.getvalue(), media_type="image/png", headers={"Cache-Control": "no-cache"})
