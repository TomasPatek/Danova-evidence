"""Contacts: list, create (optionally from ARES), edit, refresh from ARES, delete."""

from __future__ import annotations

from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from starlette.responses import RedirectResponse, Response

from app.ares.client import AresSubjekt, AresUnavailable
from app.ares.ico import normalize_ico, validate_ico
from app.config import FirmaConfig
from app.contacts import KONTAKTY_SCHEMA, ContactType, new_contact_id
from app.ingest.templates import SupplierTemplates
from app.invoices.service import InvoiceService
from app.jobs import ZAKAZKY_SCHEMA
from app.received import ReceivedDocs
from app.storage import CsvTable, Record
from app.storage.store import valid_year
from app.web.forms import DIC_RE, EMAIL_RE, PSC_RE
from app.web.security import verify_csrf
from app.web.templating import render

router = APIRouter(prefix="/kontakty", dependencies=[Depends(verify_csrf)])

# Hidden form fields carrying the values the edit form was rendered with.
ORIG_PREFIX = "puvodni_"

FIELDS = ("typ", "ico", "dic", "nazev", "ulice", "mesto", "psc", "email", "telefon", "poznamka")


def _table(request: Request) -> CsvTable:
    return request.app.state.storage.table(KONTAKTY_SCHEMA)  # type: ignore[no-any-return]


def _empty() -> Record:
    rec: Record = dict.fromkeys(FIELDS, "")
    rec["typ"] = ContactType.CUSTOMER.value
    rec["ares_aktualizovano"] = None
    return rec


def _from_form(form: dict[str, str]) -> tuple[Record, list[str]]:
    rec: Record = {k: form.get(k, "").strip() for k in FIELDS}
    rec["dic"] = rec["dic"].replace(" ", "").upper()
    errors = []
    if rec["typ"] not in {t.value for t in ContactType}:
        errors.append("Vyberte typ kontaktu.")
    if not rec["nazev"]:
        errors.append("Vyplňte název nebo jméno.")
    if rec["ico"]:
        if validate_ico(rec["ico"]):
            rec["ico"] = normalize_ico(rec["ico"])
        else:
            errors.append("IČO nemá platný kontrolní součet.")
    if rec["dic"] and not DIC_RE.match(rec["dic"]):
        errors.append("DIČ zadejte ve tvaru CZ12345678.")
    if rec["psc"] and not PSC_RE.match(rec["psc"]):
        errors.append("PSČ zadejte jako pět číslic.")
    if rec["email"] and not EMAIL_RE.match(rec["email"]):
        errors.append("E-mail nemá správný tvar.")
    return rec, errors


def _ares_date(text: str) -> date | None:
    """Hidden field with the date of the ARES lookup; anything else means typed by hand."""
    try:
        value = date.fromisoformat(text.strip())
    except ValueError:
        return None
    return value if valid_year(value.year) and value <= date.today() else None


async def _form(request: Request) -> dict[str, str]:
    data = await request.form()
    return {k: v for k, v in data.items() if isinstance(v, str)}


def _apply_ares(rec: Record, subj: AresSubjekt) -> Record:
    return {
        **rec,
        "ico": subj.ico,
        "nazev": subj.nazev,
        "dic": subj.dic,
        "ulice": subj.ulice,
        "mesto": subj.mesto,
        "psc": subj.psc,
        "ares_aktualizovano": date.today(),
    }


def _ares_lookup(request: Request, ico: str) -> tuple[AresSubjekt | None, str | None]:
    if not validate_ico(ico):
        return None, "IČO nemá platný kontrolní součet."
    try:
        subj = request.app.state.ares.lookup(ico)
    except AresUnavailable:
        return None, "ARES je teď nedostupný. Údaje vyplňte ručně."
    if subj is None:
        return None, "Subjekt s tímto IČO v ARES neexistuje."
    return subj, None


def _duplicate(request: Request, ico: str, own_id: str = "") -> Record | None:
    if not ico:
        return None
    for r in _table(request).all():
        if r["ico"] == ico and r["id"] != own_id:
            return r
    return None


@router.get("")
def contact_list(request: Request, q: str = "", typ: str = "") -> Response:
    rows = _table(request).all()
    if typ:
        rows = [r for r in rows if r["typ"] in (typ, ContactType.BOTH)]
    if q:
        needle = q.strip().casefold()
        rows = [
            r
            for r in rows
            if needle in r["nazev"].casefold()
            or needle in r["ico"]
            or needle in r["email"].casefold()
        ]
    rows.sort(key=lambda r: r["nazev"].casefold())
    return render(request, "kontakty/seznam.html", rows=rows, q=q, typ=typ, types=ContactType)


@router.get("/novy")
def contact_new(request: Request, typ: str = "") -> Response:
    rec = _empty()
    if typ in {t.value for t in ContactType}:
        rec["typ"] = typ
    return render(request, "kontakty/novy.html", c=rec, types=ContactType)


@router.get("/ares")
def contact_ares(request: Request, ico: str = "", id: str = "") -> Response:
    """HTMX: contact fields pre-filled from ARES."""
    form = dict(request.query_params)
    rec, _ = _from_form(form)
    rec["ares_aktualizovano"] = None
    subj, error = _ares_lookup(request, ico)
    ctx: dict[str, Any] = {"c": rec, "types": ContactType}
    if subj is None:
        ctx["errors"] = [error]
    else:
        ctx["c"] = _apply_ares(rec, subj)
        dup = _duplicate(request, subj.ico, id)
        ctx["info"] = "Údaje načteny z ARES."
        if dup:
            ctx["warning"] = dup
    return render(request, "kontakty/_pole.html", **ctx)


@router.post("/novy")
async def contact_create(request: Request) -> Response:
    form = await _form(request)
    rec, errors = _from_form(form)
    rec["ares_aktualizovano"] = _ares_date(form.get("ares_aktualizovano", ""))
    dup = _duplicate(request, rec["ico"])
    if dup and not form.get("i_tak"):
        errors.append(f"Kontakt s tímto IČO už existuje: {dup['nazev']}.")
    if errors:
        return render(
            request,
            "kontakty/novy.html",
            status_code=400,
            c=rec,
            types=ContactType,
            errors=errors,
        )
    audit_path = request.app.state.storage.audit.path
    new = _table(request).insert(lambda rows: {"id": new_contact_id(rows, audit_path), **rec})
    target = form.get("dal", "")
    if target == "zakazka":
        return RedirectResponse(f"/zakazky/nova?kontakt={new['id']}", status_code=303)
    if target == "faktura":
        return RedirectResponse(f"/faktury/nova?kontakt={new['id']}", status_code=303)
    return RedirectResponse(f"/kontakty/{new['id']}", status_code=303)


def _get(request: Request, contact_id: str) -> Record:
    rec = _table(request).get(contact_id)
    if rec is None:
        raise HTTPException(404, "Kontakt neexistuje.")
    return rec


def _detail(
    request: Request,
    rec: Record,
    status_code: int = 200,
    orig: Record | None = None,
    **ctx: Any,
) -> Response:
    firma = FirmaConfig.load(request.app.state.settings.firma_path)
    invoices = [
        i
        for i in InvoiceService(request.app.state.storage, firma).all_invoices()
        if i["kontakt_id"] == rec["id"]
    ]
    invoices.sort(key=lambda i: i["cislo"], reverse=True)
    jobs = [
        j
        for j in request.app.state.storage.table(ZAKAZKY_SCHEMA).all()
        if j["kontakt_id"] == rec["id"]
    ]
    jobs.sort(key=lambda j: j["id"], reverse=True)
    return render(
        request,
        "kontakty/detail.html",
        status_code=status_code,
        c=rec,
        orig={k: (orig or rec).get(k, "") for k in FIELDS},
        types=ContactType,
        invoices=invoices,
        jobs=jobs,
        **ctx,
    )


@router.get("/{contact_id}")
def contact_detail(request: Request, contact_id: str) -> Response:
    return _detail(request, _get(request, contact_id))


@router.post("/{contact_id}")
async def contact_save(request: Request, contact_id: str) -> Response:
    old = _get(request, contact_id)
    form = await _form(request)
    rec, errors = _from_form(form)
    # Values the form was rendered with; the mail job may have changed the contact since
    # (e.g. odběratel → obojí), so only fields the user actually edited are written.
    shown = {k: form[ORIG_PREFIX + k] for k in FIELDS if ORIG_PREFIX + k in form}
    dup = _duplicate(request, rec["ico"], contact_id) if rec["ico"] != old["ico"] else None
    if dup:
        errors.append(
            f"Kontakt s IČO {rec['ico']} už máte: {dup['nazev']} ({dup['id']}). "
            "Dva kontakty se stejným IČO by se pletly u faktur a dokladů."
        )
    if errors:
        return _detail(
            request,
            {**old, **rec},
            status_code=400,
            orig={**old, **shown},
            errors=errors,
            heading=old["nazev"],  # the stored name, even if the field was cleared
        )
    changes = {k: v for k, v in rec.items() if k not in shown or v != shown[k]}
    if changes:
        _table(request).update(contact_id, changes)
    return RedirectResponse(f"/kontakty/{contact_id}?ulozeno=1", status_code=303)


@router.post("/{contact_id}/ares")
def contact_refresh(request: Request, contact_id: str) -> Response:
    rec = _get(request, contact_id)
    subj, error = _ares_lookup(request, rec["ico"])
    if subj is None:
        return _detail(request, rec, status_code=400, errors=[error])
    updated = _table(request).update(contact_id, _apply_ares(rec, subj))
    return _detail(request, updated, info="Údaje aktualizovány z ARES.")


@router.post("/{contact_id}/smazat")
def contact_delete(request: Request, contact_id: str) -> Response:
    rec = _get(request, contact_id)
    storage = request.app.state.storage
    firma = FirmaConfig.load(request.app.state.settings.firma_path)
    used = (
        any(i["kontakt_id"] == contact_id for i in InvoiceService(storage, firma).all_invoices())
        or any(j["kontakt_id"] == contact_id for j in storage.table(ZAKAZKY_SCHEMA).all())
        or any(d["kontakt_id"] == contact_id for d in ReceivedDocs(storage, firma).all())
    )
    if used:
        return _detail(
            request,
            rec,
            status_code=400,
            errors=["Kontakt má faktury, zakázky nebo přijaté doklady, proto ho nejde smazat."],
        )
    _table(request).delete(contact_id)
    # Otherwise the supplier's next e-mail would be assigned to a contact that no longer exists.
    SupplierTemplates(storage.data_dir).forget_contact(contact_id)
    return RedirectResponse("/kontakty", status_code=303)


def contact_choices(request: Request) -> list[Record]:
    rows = _table(request).all()
    rows.sort(key=lambda r: r["nazev"].casefold())
    return rows
