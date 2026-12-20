"""Jobs (zakázky): list with warnings, create, detail with invoices, payments and photos."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from datetime import date
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from starlette.datastructures import UploadFile
from starlette.responses import RedirectResponse, Response

from app.config import FirmaConfig
from app.contacts import KONTAKTY_SCHEMA
from app.invoices.schemas import InvoiceState
from app.invoices.service import InvoiceService
from app.job_photos import MAX_FILES, JobPhotos, PhotoError
from app.jobs import (
    BILLING_STATES,
    WORK_STATES,
    ZAKAZKY_SCHEMA,
    JobState,
    billing_state,
    job_state,
    new_job_id,
    work_state,
)
from app.journal import TRANSIT_EXPENSE, TRANSIT_INCOME, Journal
from app.money import format_display_amount, sum_money
from app.receipts import Receipts, ReceiptState, summary
from app.received import ReceivedDocs
from app.storage import CsvTable, Record
from app.tax.categories import Direction
from app.web.forms import parse_date
from app.web.routes_contacts import contact_choices
from app.web.security import verify_csrf
from app.web.templating import render

router = APIRouter(prefix="/zakazky", dependencies=[Depends(verify_csrf)])
log = logging.getLogger(__name__)


def _table(request: Request) -> CsvTable:
    return request.app.state.storage.table(ZAKAZKY_SCHEMA)  # type: ignore[no-any-return]


def _invoices(request: Request) -> InvoiceService:
    firma = FirmaConfig.load(request.app.state.settings.firma_path)
    return InvoiceService(request.app.state.storage, firma)


MATERIAL_COLUMNS = (15, 16)


def job_warnings(
    job: Record,
    invoices: list[Record],
    docs: list[Record] | None = None,
    receipts: list[Record] | None = None,
) -> list[str]:
    active = [i for i in invoices if i["stav"] != InvoiceState.CANCELLED]
    warnings = []
    # A job paid on the spot with an EET receipt needs no invoice.
    if work_state(job) == JobState.DONE and not active and not job_sales(receipts or []):
        warnings.append("Zakázka je dokončená, ale nemá fakturu.")
    if active and docs:
        last = max(i["datum_vystaveni"] for i in active)
        later = [
            d
            for d in own_costs(docs)
            if d["kategorie"] in MATERIAL_COLUMNS
            and d["datum_vystaveni"]
            and d["datum_vystaveni"] > last
        ]
        if later:
            amount = format_display_amount(sum_money(d["castka"] for d in later))
            warnings.append(
                f"Materiál za {amount} je nakoupený po poslední faktuře. "
                "Nezapomněli jste ho přeúčtovat zákazníkovi?"
            )
    return warnings


def own_costs(docs: list[Record]) -> list[Record]:
    """Documents that carry a cost of their own.

    A linked document (``navazuje_na``, e.g. the final invoice deducting a paid proforma)
    only supports the first document's payment, so counting it would double the cost.
    """
    return [d for d in docs if not d["navazuje_na"]]


def job_sales(receipts: list[Record]) -> list[Record]:
    """Confirmed EET receipts that are sales of their own (not a payment of an invoice)."""
    return [
        r
        for r in receipts
        if r["stav"] != ReceiptState.REVIEW
        and not r["faktura"]
        and r["castka"] is not None
        and r["castka"] > 0
    ]


def paid_amounts(journal: Journal, docs: list[Record]) -> dict[str, Decimal]:
    """What the cash book says was really paid for each document (e.g. rounded cash)."""
    ids = {d["id"] for d in docs}
    out: dict[str, Decimal] = {}
    for year in journal.years():
        for r in journal.entries(year):
            if r["doklad_id"] in ids and r["smer"] == Direction.EXPENSE:
                out[r["doklad_id"]] = out.get(r["doklad_id"], Decimal(0)) + r["castka"]
    return out


def direct_costs(journal: Journal, job_id: str) -> list[Record]:
    """Expenses written straight into the cash book for the job (no received document)."""
    out: list[Record] = []
    for year in journal.years():
        out.extend(
            r
            for r in journal.entries(year)
            if r["zakazka_id"] == job_id
            and not r["doklad_id"]
            and r["smer"] == Direction.EXPENSE
            and r["kategorie"] not in (TRANSIT_INCOME, TRANSIT_EXPENSE)
        )
    return out


def job_payments(
    journal: Journal,
    invoices: list[Record],
    docs: list[Record],
    customer: str,
    receipts: list[Record] | None = None,
) -> dict[str, Any]:
    """Every cash book payment of the job's invoices, EET receipts and received documents.

    Each partial payment is a row of its own. Read only: payments are entered at the
    invoice, the document or in the cash book.
    """
    targets: dict[str, dict[str, str]] = {
        i["cislo"]: {
            "label": f"Faktura {i['cislo']}",
            "detail": "",
            "href": f"/faktury/{i['cislo']}",
            "counterparty": customer,
        }
        for i in invoices
    }
    for d in docs:
        targets[d["id"]] = {
            "label": f"Doklad {d['id']}",
            "detail": d["cislo_dodavatele"],
            "href": f"/doklady/{d['id']}",
            "counterparty": d["dodavatel_nazev"],
        }
    for r in receipts or []:
        targets[r["id"]] = {
            "label": f"Účtenka {r['cislo']}",
            "detail": summary(r, 60),
            "href": f"/uctenky/{r['id']}",
            "counterparty": customer,
        }
    rows: list[dict[str, Any]] = []
    for year in journal.years():
        for entry in journal.entries(year):
            target = targets.get(entry["doklad_id"])
            if target is not None:
                rows.append({"entry": entry, **target})
    income = [r["entry"]["castka"] for r in rows if r["entry"]["smer"] == Direction.INCOME]
    expense = [r["entry"]["castka"] for r in rows if r["entry"]["smer"] == Direction.EXPENSE]
    return {"rows": rows, "prijato": sum_money(income), "zaplaceno": sum_money(expense)}


def job_totals(
    invoices: list[Record],
    docs: list[Record] | None = None,
    paid_docs: Mapping[str, Decimal] | None = None,
    entries: list[Record] | None = None,
    paid_invoices: Mapping[str, Decimal] | None = None,
    receipts: list[Record] | None = None,
) -> dict[str, Any]:
    active = [i for i in invoices if i["stav"] != InvoiceState.CANCELLED]
    paid = [i for i in active if i["stav"] == InvoiceState.PAID]
    invoiced = sum_money(i["castka"] for i in active)
    sales = sum_money(r["castka"] for r in job_sales(receipts or []))
    paid_docs = paid_docs or {}
    costs = sum_money(paid_docs.get(d["id"], d["castka"]) for d in own_costs(docs or []))
    costs += sum_money(r["castka"] for r in entries or [])
    return {
        "fakturovano": invoiced,
        # Paid in full, plus what partly paid invoices have received so far.
        "uhrazeno": sum_money(i["castka"] for i in paid)
        + sum_money(
            (paid_invoices or {}).get(i["cislo"], Decimal(0))
            for i in active
            if i["stav"] != InvoiceState.PAID
        ),
        "trzby": sales,
        "naklady": costs,
        "rozdil": invoiced + sales - costs,
    }


async def _form(request: Request) -> dict[str, str]:
    data = await request.form()
    return {k: v for k, v in data.items() if isinstance(v, str)}


def _from_form(request: Request, form: dict[str, str]) -> tuple[Record, list[str]]:
    """The form sets the work state only; vyfakturováno/uhrazeno come from the invoices."""
    errors: list[str] = []
    state = form.get("stav", JobState.INQUIRY.value)
    rec: Record = {
        "kontakt_id": form.get("kontakt_id", "").strip(),
        "nazev": form.get("nazev", "").strip(),
        "adresa_realizace": form.get("adresa_realizace", "").strip(),
        "stav": state,
        "stav_prace": state,
        "poznamka": form.get("poznamka", "").strip(),
    }
    if request.app.state.storage.table(KONTAKTY_SCHEMA).get(rec["kontakt_id"]) is None:
        errors.append("Vyberte zákazníka.")
    if not rec["nazev"]:
        errors.append("Vyplňte název zakázky.")
    if state in {s.value for s in BILLING_STATES}:
        errors.append(
            f"Stav „{state}“ nejde nastavit ručně. Aplikace ho nastaví sama podle faktur "
            "zakázky. Vyberte stav práce: poptávka, rozpracováno nebo dokončeno."
        )
    elif state not in {s.value for s in WORK_STATES}:
        errors.append("Neznámý stav zakázky.")
    rec["datum_zalozeni"] = parse_date(form.get("datum_zalozeni", ""), "datum založení", errors)
    rec["datum_dokonceni"] = parse_date(
        form.get("datum_dokonceni", ""), "datum dokončení", errors, required=False
    )
    if state == JobState.DONE and not rec["datum_dokonceni"]:
        rec["datum_dokonceni"] = date.today()
    if (
        rec["datum_zalozeni"]
        and rec["datum_dokonceni"]
        and rec["datum_dokonceni"] < rec["datum_zalozeni"]
    ):
        errors.append("Datum dokončení nesmí být dřív než datum založení.")
    return rec, errors


@router.get("")
def job_list(request: Request, stav: str = "") -> Response:
    jobs = _table(request).all()
    invoices = _invoices(request).all_invoices()
    all_docs = [d for d in _received(request).all() if d["stav"] != "ke kontrole"]
    contacts = {c["id"]: c for c in request.app.state.storage.table(KONTAKTY_SCHEMA).all()}
    if stav:
        # "rozpracováno" also lists running jobs that already have a (deposit) invoice.
        jobs = [j for j in jobs if stav in (j["stav"], work_state(j).value)]
    jobs.sort(key=lambda j: j["id"], reverse=True)
    rows = []
    all_receipts = _receipts(request).all()
    for j in jobs:
        inv = [i for i in invoices if i["zakazka_id"] == j["id"]]
        docs = [d for d in all_docs if d["zakazka_id"] == j["id"]]
        sales = [r for r in all_receipts if r["zakazka_id"] == j["id"]]
        rows.append(
            {
                "job": j,
                "contact": contacts.get(j["kontakt_id"]),
                "work": work_state(j),
                "warnings": job_warnings(j, inv, docs, sales),
            }
        )
    return render(request, "zakazky/seznam.html", rows=rows, stav=stav, states=JobState)


@router.get("/nova")
def job_new(request: Request, kontakt: str = "") -> Response:
    rec: Record = {
        "kontakt_id": kontakt,
        "nazev": "",
        "adresa_realizace": "",
        "stav": JobState.INQUIRY.value,
        "stav_prace": JobState.INQUIRY.value,
        "datum_zalozeni": date.today(),
        "datum_dokonceni": None,
        "poznamka": "",
    }
    contact = request.app.state.storage.table(KONTAKTY_SCHEMA).get(kontakt)
    if contact and contact["ulice"]:
        rec["adresa_realizace"] = f"{contact['ulice']}, {contact['mesto']}"
    return render(
        request,
        "zakazky/nova.html",
        j=rec,
        contacts=contact_choices(request),
        states=WORK_STATES,
    )


@router.post("/nova")
async def job_create(request: Request) -> Response:
    form = await _form(request)
    rec, errors = _from_form(request, form)
    if errors:
        return render(
            request,
            "zakazky/nova.html",
            status_code=400,
            j=rec,
            contacts=contact_choices(request),
            states=WORK_STATES,
            errors=errors,
        )
    year = rec["datum_zalozeni"].year
    new = _table(request).insert(lambda rows: {"id": new_job_id(rows, year), **rec})
    return RedirectResponse(f"/zakazky/{new['id']}", status_code=303)


def _get(request: Request, job_id: str) -> Record:
    rec = _table(request).get(job_id)
    if rec is None:
        raise HTTPException(404, "Zakázka neexistuje.")
    return rec


def _receipts(request: Request) -> Receipts:
    firma = FirmaConfig.load(request.app.state.settings.firma_path)
    return Receipts(request.app.state.storage, firma)


def _received(request: Request) -> ReceivedDocs:
    firma = FirmaConfig.load(request.app.state.settings.firma_path)
    return ReceivedDocs(request.app.state.storage, firma)


def _detail(request: Request, job: Record, status_code: int = 200, **ctx: Any) -> Response:
    invoices = _invoices(request).job_invoices(job["id"])
    invoices.sort(key=lambda i: i["cislo"])
    docs = _received(request).for_job(job["id"])
    docs.sort(key=lambda d: d["datum_vystaveni"] or job["datum_zalozeni"])
    contact = request.app.state.storage.table(KONTAKTY_SCHEMA).get(job["kontakt_id"])
    firma = FirmaConfig.load(request.app.state.settings.firma_path)
    journal = Journal(request.app.state.storage, firma)
    paid_docs = paid_amounts(journal, docs)
    entries = direct_costs(journal, job["id"])
    receipts = _receipts(request).for_job(job["id"])
    receipts.sort(key=lambda r: (r["datum"], r["cas"]))
    photos = JobPhotos(request.app.state.storage)
    return render(
        request,
        "zakazky/detail.html",
        status_code=status_code,
        j=job,
        contact=contact,
        contacts=contact_choices(request),
        states=WORK_STATES,
        work=work_state(job),
        billing=billing_state(invoices),
        invoices=invoices,
        docs=docs,
        paid_docs=paid_docs,
        entries=entries,
        totals=job_totals(
            invoices,
            docs,
            paid_docs,
            entries,
            InvoiceService(request.app.state.storage, firma).paid_amounts(),
            receipts,
        ),
        warnings=job_warnings(job, invoices, docs, receipts),
        payments=job_payments(
            journal, invoices, docs, contact["nazev"] if contact else "", receipts
        ),
        receipts=receipts,
        photos=photos.for_job(job["id"]),
        max_photos=MAX_FILES,
        **ctx,
    )


@router.get("/{job_id}")
def job_detail(request: Request, job_id: str) -> Response:
    return _detail(request, _get(request, job_id))


@router.post("/{job_id}")
async def job_save(request: Request, job_id: str) -> Response:
    old = _get(request, job_id)
    form = await _form(request)
    rec, errors = _from_form(request, form)
    if rec["kontakt_id"] != old["kontakt_id"] and _invoices(request).job_invoices(job_id):
        errors.append("Zákazníka nejde změnit, zakázka už má faktury.")
    if errors:
        return _detail(request, {**old, **rec, "stav": old["stav"]}, status_code=400, errors=errors)
    # The form sets the work state; the overall state still follows the invoices.
    rec["stav"] = job_state(rec, _invoices(request).job_invoices(job_id)).value
    _table(request).update(job_id, rec)
    return RedirectResponse(f"/zakazky/{job_id}?ulozeno=1", status_code=303)


# -- photos taken on site ---------------------------------------------------------


def _photo(request: Request, job_id: str, photo_id: str) -> tuple[JobPhotos, Record]:
    photos = JobPhotos(request.app.state.storage)
    photo = photos.get(job_id, photo_id)
    if photo is None:
        raise HTTPException(404, "Fotka neexistuje.")
    return photos, photo


def _back_to_photos(request: Request, job_id: str, flag: str) -> Response:
    target = f"/zakazky/{job_id}?{flag}=1#fotky"
    if request.headers.get("HX-Request"):
        return Response(status_code=204, headers={"HX-Redirect": target})
    return RedirectResponse(target, status_code=303)


@router.post("/{job_id}/fotky")
async def photo_upload(request: Request, job_id: str) -> Response:
    job = _get(request, job_id)
    form = await request.form()
    files = [f for f in form.getlist("fotky") if isinstance(f, UploadFile) and f.filename]
    caption = str(form.get("popisek") or "")
    errors: list[str] = []
    if not files:
        errors.append("Vyberte fotku.")
    if len(files) > MAX_FILES:
        errors.append(f"Najednou jde nahrát nejvýš {MAX_FILES} fotek, další vyberte znovu.")
    limit = request.app.state.settings.max_upload_bytes
    photos = JobPhotos(request.app.state.storage)
    added = 0
    for f in files[:MAX_FILES]:
        data = await f.read(limit + 1)
        name = (f.filename or "fotka")[:80]
        if len(data) > limit:
            errors.append(f"{name}: soubor je větší než {limit // (1024 * 1024)} MB.")
            continue
        try:
            photos.add(job_id, data, f.filename or "", caption)
            added += 1
        except PhotoError as exc:
            errors.append(f"{name}: {exc}")
    log.info("Added %d photos to a job", added)
    if errors:
        info = f"Nahráno fotek: {added}." if added else None
        return _detail(request, job, status_code=400, errors=errors, photo_info=info)
    return _back_to_photos(request, job_id, "fotky")


@router.get("/{job_id}/fotky/{photo_id}")
def photo_file(request: Request, job_id: str, photo_id: str) -> Response:
    return _photo_response(request, job_id, photo_id, thumbnail=False)


@router.get("/{job_id}/fotky/{photo_id}/nahled")
def photo_thumbnail(request: Request, job_id: str, photo_id: str) -> Response:
    return _photo_response(request, job_id, photo_id, thumbnail=True)


def _photo_response(request: Request, job_id: str, photo_id: str, thumbnail: bool) -> Response:
    photos, photo = _photo(request, job_id, photo_id)
    path = photos.thumbnail(photo) if thumbnail else photos.path(photo)
    if path is None:
        raise HTTPException(404, "Soubor fotky chybí.")
    suffix = "-nahled" if thumbnail else ""
    return Response(
        path.read_bytes(),
        media_type="image/jpeg",
        headers={
            "Content-Disposition": f'inline; filename="{job_id}-{photo_id}{suffix}.jpg"',
            # Only for this browser; the photo of an id never changes.
            "Cache-Control": "private, max-age=86400",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post("/{job_id}/fotky/{photo_id}")
async def photo_caption(request: Request, job_id: str, photo_id: str) -> Response:
    photos, photo = _photo(request, job_id, photo_id)
    form = await _form(request)
    photos.set_caption(photo, form.get("popisek", ""))
    return _back_to_photos(request, job_id, "popisek")


@router.post("/{job_id}/fotky/{photo_id}/smazat")
def photo_delete(request: Request, job_id: str, photo_id: str) -> Response:
    photos, photo = _photo(request, job_id, photo_id)
    photos.delete(photo)
    log.info("Deleted a job photo")
    return _back_to_photos(request, job_id, "smazano")
