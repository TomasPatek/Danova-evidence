"""Jobs (zakázky): list with warnings, create, detail with invoices and totals, edit."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from starlette.responses import RedirectResponse, Response

from app.config import FirmaConfig
from app.contacts import KONTAKTY_SCHEMA
from app.invoices.schemas import InvoiceState
from app.invoices.service import InvoiceService
from app.jobs import ZAKAZKY_SCHEMA, JobState, new_job_id
from app.journal import TRANSIT_EXPENSE, TRANSIT_INCOME, Journal
from app.money import format_display_amount, sum_money
from app.received import ReceivedDocs
from app.storage import CsvTable, Record
from app.tax.categories import Direction
from app.web.forms import parse_date
from app.web.routes_contacts import contact_choices
from app.web.security import verify_csrf
from app.web.templating import render

router = APIRouter(prefix="/zakazky", dependencies=[Depends(verify_csrf)])


def _table(request: Request) -> CsvTable:
    return request.app.state.storage.table(ZAKAZKY_SCHEMA)  # type: ignore[no-any-return]


def _invoices(request: Request) -> InvoiceService:
    firma = FirmaConfig.load(request.app.state.settings.firma_path)
    return InvoiceService(request.app.state.storage, firma)


MATERIAL_COLUMNS = (15, 16)


def job_warnings(
    job: Record, invoices: list[Record], docs: list[Record] | None = None
) -> list[str]:
    active = [i for i in invoices if i["stav"] != InvoiceState.CANCELLED]
    warnings = []
    if job["stav"] == JobState.DONE and not active:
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


def job_totals(
    invoices: list[Record],
    docs: list[Record] | None = None,
    paid_docs: Mapping[str, Decimal] | None = None,
    entries: list[Record] | None = None,
    paid_invoices: Mapping[str, Decimal] | None = None,
) -> dict[str, Any]:
    active = [i for i in invoices if i["stav"] != InvoiceState.CANCELLED]
    paid = [i for i in active if i["stav"] == InvoiceState.PAID]
    invoiced = sum_money(i["castka"] for i in active)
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
        "naklady": costs,
        "rozdil": invoiced - costs,
    }


async def _form(request: Request) -> dict[str, str]:
    data = await request.form()
    return {k: v for k, v in data.items() if isinstance(v, str)}


def _from_form(request: Request, form: dict[str, str]) -> tuple[Record, list[str]]:
    errors: list[str] = []
    rec: Record = {
        "kontakt_id": form.get("kontakt_id", "").strip(),
        "nazev": form.get("nazev", "").strip(),
        "adresa_realizace": form.get("adresa_realizace", "").strip(),
        "stav": form.get("stav", JobState.INQUIRY.value),
        "poznamka": form.get("poznamka", "").strip(),
    }
    if request.app.state.storage.table(KONTAKTY_SCHEMA).get(rec["kontakt_id"]) is None:
        errors.append("Vyberte zákazníka.")
    if not rec["nazev"]:
        errors.append("Vyplňte název zakázky.")
    if rec["stav"] not in {s.value for s in JobState}:
        errors.append("Neznámý stav zakázky.")
    rec["datum_zalozeni"] = parse_date(form.get("datum_zalozeni", ""), "datum založení", errors)
    rec["datum_dokonceni"] = parse_date(
        form.get("datum_dokonceni", ""), "datum dokončení", errors, required=False
    )
    if (
        rec["stav"] in (JobState.DONE, JobState.INVOICED, JobState.PAID)
        and not rec["datum_dokonceni"]
    ):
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
        jobs = [j for j in jobs if j["stav"] == stav]
    jobs.sort(key=lambda j: j["id"], reverse=True)
    rows = []
    for j in jobs:
        inv = [i for i in invoices if i["zakazka_id"] == j["id"]]
        docs = [d for d in all_docs if d["zakazka_id"] == j["id"]]
        rows.append(
            {
                "job": j,
                "contact": contacts.get(j["kontakt_id"]),
                "warnings": job_warnings(j, inv, docs),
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
        "datum_zalozeni": date.today(),
        "datum_dokonceni": None,
        "poznamka": "",
    }
    contact = request.app.state.storage.table(KONTAKTY_SCHEMA).get(kontakt)
    if contact and contact["ulice"]:
        rec["adresa_realizace"] = f"{contact['ulice']}, {contact['mesto']}"
    return render(
        request, "zakazky/nova.html", j=rec, contacts=contact_choices(request), states=JobState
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
            states=JobState,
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
    return render(
        request,
        "zakazky/detail.html",
        status_code=status_code,
        j=job,
        contact=contact,
        contacts=contact_choices(request),
        states=JobState,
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
        ),
        warnings=job_warnings(job, invoices, docs),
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
        return _detail(request, {**old, **rec}, status_code=400, errors=errors)
    _table(request).update(job_id, rec)
    return RedirectResponse(f"/zakazky/{job_id}?ulozeno=1", status_code=303)
