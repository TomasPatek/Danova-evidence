"""Issued invoices: list, issue form, detail, PDF/ISDOC/QR, send, pay, cancel."""

from __future__ import annotations

import logging
import secrets
import threading
from collections import OrderedDict
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from itertools import zip_longest
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from starlette.datastructures import FormData
from starlette.responses import RedirectResponse, Response

from app.config import FirmaConfig
from app.contacts import KONTAKTY_SCHEMA, ContactType
from app.invoices.isdoc import build_isdoc
from app.invoices.pdf import render_pdf
from app.invoices.schemas import InvoiceState
from app.invoices.service import (
    OPEN_STATES,
    DraftLine,
    InvoiceDraft,
    InvoiceError,
    InvoiceService,
    InvoiceView,
)
from app.invoices.spayd import qr_svg
from app.invoices.totals import line_total
from app.jobs import ZAKAZKY_SCHEMA, JobState
from app.journal import Journal, PaymentMethod
from app.mail.smtp import Attachment, MailError, build_message
from app.money import (
    amount_error,
    format_csv_amount,
    format_csv_decimal,
    parse_user_amount,
    parse_user_decimal,
    sum_money,
)
from app.receipts import Receipts, ReceiptState
from app.storage import LockedYearError, Record
from app.web.forms import EMAIL_RE, error_status, parse_date, parse_year, read_upload
from app.web.routes_contacts import contact_choices
from app.web.routes_receipts import ACCEPT_PDF
from app.web.security import verify_csrf
from app.web.templating import render

log = logging.getLogger(__name__)
router = APIRouter(prefix="/faktury", dependencies=[Depends(verify_csrf)])

BLANK_LINES = 3


LINE_FIELDS = ("popis", "mnozstvi", "jednotka", "cena")


@dataclass
class FormLine:
    popis: str = ""
    mnozstvi: str = "1"
    jednotka: str = "ks"
    cena: str = ""
    celkem: Decimal | None = None

    @property
    def blank(self) -> bool:
        return not self.popis.strip() and not self.cena.strip()

    @property
    def invalid(self) -> bool:
        """Filled in, but the quantity or the price is not a number (no line total)."""
        return not self.blank and self.celkem is None


def _service(request: Request) -> InvoiceService:
    firma = FirmaConfig.load(request.app.state.settings.firma_path)
    return InvoiceService(request.app.state.storage, firma)


def _pdf_renderer(request: Request):  # type: ignore[no-untyped-def]
    branding = request.app.state.settings.branding_dir
    return lambda view: render_pdf(view, branding)


def _form_lines(form: FormData) -> tuple[list[FormLine], bool]:
    """Lines as typed (in the order the user sees them) and whether the columns match.

    Every line sends all four fields; columns of different lengths mean a broken or
    forged form, which must not be issued with fields shifted between lines.
    """
    cols = [form.getlist(name) for name in LINE_FIELDS]
    malformed = len({len(c) for c in cols}) > 1
    lines = []
    for popis, mnozstvi, jednotka, cena in zip_longest(*cols, fillvalue=""):
        line = FormLine(str(popis), str(mnozstvi), str(jednotka), str(cena))
        try:
            line.celkem = line_total(
                parse_user_decimal(line.mnozstvi), parse_user_amount(line.cena)
            )
        except ValueError:
            line.celkem = None
        lines.append(line)
    return lines, malformed


def _line_errors(lines: list[FormLine]) -> tuple[list[DraftLine], list[str]]:
    """Valid lines and every problem of the others, numbered as on the screen."""
    errors: list[str] = []
    draft_lines = []
    for i, line in enumerate(lines, start=1):
        if line.blank:
            continue
        problems = []
        if not line.popis.strip():
            problems.append("chybí popis")
        qty = None
        try:
            qty = parse_user_decimal(line.mnozstvi)
        except ValueError:
            problems.append("množství není číslo")
        if qty is not None and qty == 0:
            problems.append("množství nesmí být nula")
        price = None
        if not line.cena.strip():
            problems.append("chybí cena")
        else:
            try:
                price = parse_user_amount(line.cena)
            except ValueError as exc:
                problems.append(amount_error(exc, "cena", "není platná částka").rstrip("."))
        if problems:
            errors.append(f"Položka {i}: {', '.join(problems)}.")
        elif qty is not None and price is not None:
            draft_lines.append(DraftLine(line.popis, qty, line.jednotka, price))
    return draft_lines, errors


def _form_total(lines: list[FormLine]) -> Decimal | None:
    totals = [line.celkem for line in lines if line.celkem is not None and not line.blank]
    return sum_money(totals) if totals else None


def _draft_from_form(
    request: Request, form: FormData
) -> tuple[InvoiceDraft | None, list[FormLine], list[str]]:
    """The draft, or all errors of the form at once (lines numbered as on the screen)."""
    errors: list[str] = []
    lines, malformed = _form_lines(form)
    if malformed:
        errors.append(
            "Položky faktury přišly neúplné (řádky nemají všechna pole). "
            "Načtěte formulář znovu a zkontrolujte položky."
        )
    draft_lines, line_errors = _line_errors(lines)
    errors.extend(line_errors)
    issued = parse_date(str(form.get("datum_vystaveni", "")), "datum vystavení", errors)
    due = parse_date(str(form.get("datum_splatnosti", "")), "datum splatnosti", errors)
    if issued is not None and issued > date.today():
        # Numbers run in order of issue; a future date would break that order.
        errors.append("Datum vystavení nesmí být v budoucnosti.")
    draft = InvoiceDraft(
        kontakt_id=str(form.get("kontakt_id", "")),
        zakazka_id=str(form.get("zakazka_id", "")),
        datum_vystaveni=issued or date.today(),
        datum_splatnosti=due or issued or date.today(),
        lines=draft_lines,
        poznamka=str(form.get("poznamka", "")),
    )
    # Customer, job, total and dates are checked even when a line is wrong, so the user
    # sees everything to fix after one submit.
    errors.extend(
        e
        for e in _service(request).problems(
            draft, lines=not (malformed or line_errors), dates=bool(issued and due)
        )
        if e not in errors
    )
    if errors:
        return None, lines, errors
    return draft, lines, errors


class _SubmittedForms:
    """Which new-invoice form (by its one-time id) produced which invoice.

    Back + Submit again, a reload of the POST or a double click send the same form
    once more; it must not issue a second invoice. Kept in memory, the last few hundred.
    """

    def __init__(self, size: int = 500) -> None:
        self._done: OrderedDict[str, str] = OrderedDict()
        self._lock = threading.Lock()
        self._size = size

    def get(self, form_id: str) -> str | None:
        with self._lock:
            return self._done.get(form_id) if form_id else None

    def add(self, form_id: str, cislo: str) -> None:
        if not form_id:
            return
        with self._lock:
            self._done[form_id] = cislo
            while len(self._done) > self._size:
                self._done.popitem(last=False)


def _submitted(request: Request) -> _SubmittedForms:
    state = request.app.state
    if not hasattr(state, "submitted_invoice_forms"):
        state.submitted_invoice_forms = _SubmittedForms()
    forms: _SubmittedForms = state.submitted_invoice_forms
    return forms


def _customer_choices(request: Request, current: str) -> list[Record]:
    """Customers for the select; the invoice's own contact stays even if it is a supplier."""
    return [
        c
        for c in contact_choices(request)
        if c["typ"] != ContactType.SUPPLIER or c["id"] == current
    ]


def _job_choices(request: Request, kontakt_id: str, current: str) -> list[Record]:
    """Open jobs of the chosen customer (the current one even if already paid)."""
    jobs = [
        j
        for j in request.app.state.storage.table(ZAKAZKY_SCHEMA).all()
        if j["id"] == current
        or (kontakt_id and j["kontakt_id"] == kontakt_id and j["stav"] != JobState.PAID)
    ]
    jobs.sort(key=lambda j: j["id"], reverse=True)
    return jobs


def _form_page(request: Request, status_code: int = 200, **ctx: Any) -> Response:
    if not ctx.get("edit_cislo"):
        ctx.setdefault("form_id", secrets.token_urlsafe(16))
    v = ctx.get("v", {})
    lines: list[FormLine] = ctx.get("lines", [])
    return render(
        request,
        "faktury/nova.html",
        status_code=status_code,
        contacts=_customer_choices(request, v.get("kontakt_id", "")),
        jobs=_job_choices(request, v.get("kontakt_id", ""), v.get("zakazka_id", "")),
        total=_form_total(lines),
        invalid_rows=[i for i, line in enumerate(lines, start=1) if line.invalid],
        **ctx,
    )


# -- list ------------------------------------------------------------------


@router.get("")
def invoice_list(request: Request, rok: str = "", stav: str = "") -> Response:
    svc = _service(request)
    years = svc.years()
    year = parse_year(rok) or (years[0] if years else date.today().year)
    rows = svc.invoices(year) if year in years else []
    if stav == "neuhrazene":
        rows = [r for r in rows if r["stav"] in OPEN_STATES]
    elif stav:
        rows = [r for r in rows if r["stav"] == stav]
    rows.sort(key=lambda r: r["cislo"], reverse=True)
    contacts = {c["id"]: c for c in request.app.state.storage.table(KONTAKTY_SCHEMA).all()}
    today = date.today()
    active = [r for r in rows if r["stav"] != InvoiceState.CANCELLED]
    receipts = Receipts(request.app.state.storage, svc.firma).all()
    receipt_rows = [r for r in receipts if r["datum"].year == year]
    receipt_rows.sort(key=lambda r: (r["datum"], r["cas"], r["id"]), reverse=True)
    return render(
        request,
        "faktury/seznam.html",
        receipts=receipt_rows,
        receipt_queue=sum(1 for r in receipts if r["stav"] == ReceiptState.REVIEW),
        receipt_waiting=sum(1 for r in receipts if r["stav"] == ReceiptState.WAITING),
        accept=ACCEPT_PDF,
        rows=rows,
        contacts=contacts,
        years=years,
        year=year,
        stav=stav,
        today=today,
        total=sum_money(r["castka"] for r in active),
        paid=svc.paid_amounts(),
    )


# -- issuing ---------------------------------------------------------------


@router.get("/nova")
def invoice_new(
    request: Request, kontakt: str = "", zakazka: str = "", podle: str = ""
) -> Response:
    if podle:
        return _similar_form(request, podle)
    firma = FirmaConfig.load(request.app.state.settings.firma_path)
    job = request.app.state.storage.table(ZAKAZKY_SCHEMA).get(zakazka) if zakazka else None
    if job is not None:
        kontakt = job["kontakt_id"]
    today = date.today()
    values = {
        "kontakt_id": kontakt,
        "zakazka_id": job["id"] if job else "",
        "datum_vystaveni": today.isoformat(),
        "datum_splatnosti": (today + timedelta(days=firma.fakturace.splatnost_dni)).isoformat(),
        "poznamka": "",
    }
    lines = [FormLine(popis=job["nazev"] if job else "")] + [
        FormLine() for _ in range(BLANK_LINES - 1)
    ]
    return _form_page(request, v=values, lines=lines)


def _similar_form(request: Request, cislo: str) -> Response:
    """New invoice prefilled from an existing one (also a cancelled one): "Vystavit podobnou".

    Customer, job, lines and note are copied; the dates start today with the same payment
    term and the number is assigned on issuing, as for any new invoice.
    """
    svc = _service(request)
    if svc.get(cislo) is None:
        raise HTTPException(404, "Faktura neexistuje.")
    draft = svc.draft_of(cislo)
    job = request.app.state.storage.table(ZAKAZKY_SCHEMA).get(draft.zakazka_id or "-")
    today = date.today()
    term = max((draft.datum_splatnosti - draft.datum_vystaveni).days, 0)
    values = {
        "kontakt_id": draft.kontakt_id,
        # A paid job is finished; the copy starts without it rather than reopening it.
        "zakazka_id": job["id"] if job and job["stav"] != JobState.PAID else "",
        "datum_vystaveni": today.isoformat(),
        "datum_splatnosti": (today + timedelta(days=term)).isoformat(),
        "poznamka": draft.poznamka,
    }
    lines = [
        FormLine(
            line.popis,
            format_csv_decimal(line.mnozstvi),
            line.jednotka,
            format_csv_amount(line.cena_jednotkova),
            line.celkem,
        )
        for line in draft.lines
    ]
    lines.append(FormLine())
    return _form_page(request, v=values, lines=lines, podle=cislo)


@router.get("/radek")
def invoice_line_row(request: Request) -> Response:
    """HTMX: one more empty line."""
    return render(request, "faktury/_radek.html", line=FormLine(), n=None)


@router.get("/zakazky")
def invoice_job_select(request: Request, kontakt_id: str = "", zakazka_id: str = "") -> Response:
    """HTMX: the job select limited to the chosen customer."""
    jobs = _job_choices(request, kontakt_id, "")
    selected = zakazka_id if any(j["id"] == zakazka_id for j in jobs) else ""
    return render(
        request,
        "faktury/_zakazky.html",
        jobs=jobs,
        v={"kontakt_id": kontakt_id, "zakazka_id": selected},
    )


@router.post("/soucet")
async def invoice_total_preview(request: Request) -> Response:
    """HTMX: recomputed line totals and invoice total while typing."""
    lines, _ = _form_lines(await request.form())
    return render(
        request,
        "faktury/_soucet.html",
        lines=lines,
        total=_form_total(lines),
        invalid_rows=[i for i, line in enumerate(lines, start=1) if line.invalid],
    )


def _form_values(form: FormData) -> dict[str, str]:
    return {
        k: str(form.get(k, ""))
        for k in ("kontakt_id", "zakazka_id", "datum_vystaveni", "datum_splatnosti", "poznamka")
    }


@router.post("/nova")
async def invoice_issue(request: Request) -> Response:
    form = await request.form()
    form_id = str(form.get("form_id", ""))[:64]
    done = _submitted(request).get(form_id)
    if done is not None:
        return RedirectResponse(f"/faktury/{done}?opakovane=1", status_code=303)
    draft, lines, errors = _draft_from_form(request, form)
    status = 400
    if draft is not None:
        try:
            record = _service(request).issue(draft, render_pdf=_pdf_renderer(request))
        except (InvoiceError, LockedYearError) as exc:
            errors = str(exc).splitlines()
            status = error_status(exc)
        else:
            _submitted(request).add(form_id, record["cislo"])
            log.info("Invoice issued")
            return RedirectResponse(f"/faktury/{record['cislo']}?nova=1", status_code=303)
    while len(lines) < BLANK_LINES:
        lines.append(FormLine())
    return _form_page(
        request,
        status_code=status,
        v=_form_values(form),
        lines=lines,
        errors=errors,
        form_id=form_id or secrets.token_urlsafe(16),
        podle=str(form.get("podle", ""))[:16],
    )


# -- detail and files -------------------------------------------------------


def _view(request: Request, cislo: str) -> InvoiceView:
    view = _service(request).view(cislo)
    if view is None:
        raise HTTPException(404, "Faktura neexistuje.")
    return view


def _detail(request: Request, cislo: str, status_code: int = 200, **ctx: Any) -> Response:
    view = _view(request, cislo)
    mailer = request.app.state.mailer
    svc = _service(request)
    paid = svc.paid_amount(cislo)
    return render(
        request,
        "faktury/detail.html",
        status_code=status_code,
        view=view,
        inv=view.invoice,
        open_states=OPEN_STATES,
        today=date.today(),
        mail_ready=mailer.configured,
        methods=PaymentMethod,
        journal_rows=Journal(request.app.state.storage, view.firma).for_document(cislo),
        paid=paid,
        remaining=max(view.invoice["castka"] - paid, Decimal(0)),
        customer_jobs=_customer_jobs(request, view.invoice["kontakt_id"]),
        **ctx,
    )


def _customer_jobs(request: Request, kontakt_id: str) -> list[Record]:
    jobs = [
        j
        for j in request.app.state.storage.table(ZAKAZKY_SCHEMA).all()
        if j["kontakt_id"] == kontakt_id
    ]
    jobs.sort(key=lambda j: j["id"], reverse=True)
    return jobs


@router.get("/{cislo}")
def invoice_detail(request: Request, cislo: str) -> Response:
    return _detail(request, cislo)


def _pdf_bytes(request: Request, cislo: str) -> bytes:
    svc = _service(request)
    view = _view(request, cislo)
    path = svc.pdf_path(view.invoice)
    if not path.exists():
        # Regenerate a missing file (e.g. restored data without attachments).
        svc.write_pdf(view.invoice, _pdf_renderer(request))
    return path.read_bytes()


@router.get("/{cislo}/pdf")
def invoice_pdf(request: Request, cislo: str) -> Response:
    data = _pdf_bytes(request, cislo)
    return Response(
        data,
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="faktura-{cislo}.pdf"'},
    )


@router.get("/{cislo}/isdoc")
def invoice_isdoc(request: Request, cislo: str) -> Response:
    return Response(
        build_isdoc(_view(request, cislo)),
        media_type="application/xml",
        headers={"Content-Disposition": f'attachment; filename="faktura-{cislo}.isdoc"'},
    )


@router.get("/{cislo}/qr.svg")
def invoice_qr(request: Request, cislo: str) -> Response:
    view = _view(request, cislo)
    if not view.spayd:
        raise HTTPException(404, "Faktura nemá QR platbu.")
    return Response(qr_svg(view.spayd), media_type="image/svg+xml")


# -- editing ------------------------------------------------------------------


def _editable(request: Request, cislo: str) -> Record:
    invoice = _view(request, cislo).invoice
    if invoice["stav"] not in OPEN_STATES:
        raise HTTPException(400, "Upravit lze jen neuhrazenou a nestornovanou fakturu.")
    if invoice.get("zdroj"):
        raise HTTPException(400, f"Faktura vznikla v {invoice['zdroj']}; opravte ji tam.")
    return invoice


@router.get("/{cislo}/upravit")
def invoice_edit_form(request: Request, cislo: str, potvrzeno: str = "") -> Response:
    invoice = _editable(request, cislo)
    if invoice["datum_odeslani"] and not potvrzeno:
        return render(request, "faktury/upravit-odeslanou.html", inv=invoice)
    draft = _service(request).draft_of(cislo)
    values = {
        "kontakt_id": draft.kontakt_id,
        "zakazka_id": draft.zakazka_id,
        "datum_vystaveni": draft.datum_vystaveni.isoformat(),
        "datum_splatnosti": draft.datum_splatnosti.isoformat(),
        "poznamka": draft.poznamka,
    }
    lines = [
        FormLine(
            line.popis,
            format_csv_decimal(line.mnozstvi),
            line.jednotka,
            format_csv_amount(line.cena_jednotkova),
            line.celkem,
        )
        for line in draft.lines
    ]
    lines.append(FormLine())
    return _form_page(
        request,
        v=values,
        lines=lines,
        edit_cislo=cislo,
        sent_on=invoice["datum_odeslani"],
    )


@router.post("/{cislo}/upravit")
async def invoice_edit(request: Request, cislo: str) -> Response:
    invoice = _editable(request, cislo)
    form = await request.form()
    if invoice["datum_odeslani"] and not form.get("potvrzeno"):
        return render(request, "faktury/upravit-odeslanou.html", status_code=400, inv=invoice)
    draft, lines, errors = _draft_from_form(request, form)
    status = 400
    if draft is not None:
        try:
            _service(request).update(cislo, draft, render_pdf=_pdf_renderer(request))
        except (InvoiceError, LockedYearError) as exc:
            errors = str(exc).splitlines()
            status = error_status(exc)
        else:
            log.info("Invoice updated")
            return RedirectResponse(f"/faktury/{cislo}?upraveno=1", status_code=303)
    return _form_page(
        request,
        status_code=status,
        v=_form_values(form),
        lines=lines,
        errors=errors,
        edit_cislo=cislo,
        sent_on=invoice["datum_odeslani"],
    )


# -- state changes ----------------------------------------------------------


@router.post("/{cislo}/uhrazena")
async def invoice_paid(request: Request, cislo: str) -> Response:
    form = await request.form()
    errors: list[str] = []
    when = parse_date(str(form.get("datum_uhrady", "")), "datum úhrady", errors)
    method_text = str(form.get("zpusob_uhrady", PaymentMethod.TRANSFER.value))
    method = (
        PaymentMethod(method_text)
        if method_text in {m.value for m in PaymentMethod}
        else PaymentMethod.TRANSFER
    )
    photo = await read_upload(form, "priloha", request.app.state.settings.max_upload_bytes, errors)
    amount = None
    if str(form.get("castka", "")).strip():
        try:
            amount = parse_user_amount(str(form.get("castka", "")))
        except ValueError as exc:
            errors.append(amount_error(exc, "Částka úhrady"))
    status = 400
    if when is not None and not errors:
        try:
            _service(request).mark_paid(
                cislo,
                when,
                method=method,
                kod_transakce=str(form.get("kod_transakce", "")),
                amount=amount,
                attachment=photo,
            )
        except (InvoiceError, LockedYearError) as exc:
            errors.append(str(exc))
            status = error_status(exc)
    if errors:
        return _detail(request, cislo, status_code=status, errors=errors, pay_form=form)
    return RedirectResponse(f"/faktury/{cislo}", status_code=303)


@router.post("/{cislo}/neuhrazena")
def invoice_unpaid(request: Request, cislo: str) -> Response:
    try:
        _service(request).mark_unpaid(cislo)
    except (InvoiceError, LockedYearError) as exc:
        return _detail(request, cislo, status_code=error_status(exc), errors=[str(exc)])
    return RedirectResponse(f"/faktury/{cislo}", status_code=303)


@router.post("/{cislo}/zakazka")
async def invoice_assign_job(request: Request, cislo: str) -> Response:
    form = await request.form()
    _view(request, cislo)
    try:
        _service(request).assign_job(cislo, str(form.get("zakazka_id", "")).strip())
    except (InvoiceError, LockedYearError) as exc:
        return _detail(
            request, cislo, status_code=error_status(exc), errors=[str(exc)], job_form_open=True
        )
    return RedirectResponse(f"/faktury/{cislo}?zakazka=1", status_code=303)


@router.post("/{cislo}/storno")
async def invoice_cancel(request: Request, cislo: str) -> Response:
    form = await request.form()
    reason = str(form.get("duvod", ""))
    try:
        _service(request).cancel(cislo, reason, render_pdf=_pdf_renderer(request))
    except (InvoiceError, LockedYearError) as exc:
        # The reason stays filled in, so it need not be typed again.
        return _detail(
            request, cislo, status_code=error_status(exc), errors=[str(exc)], duvod=reason
        )
    log.info("Invoice cancelled")
    return RedirectResponse(f"/faktury/{cislo}", status_code=303)


@router.post("/{cislo}/odeslana")
async def invoice_mark_sent(request: Request, cislo: str) -> Response:
    """Sent without the app (own mail, handed over): mark it as e-mail sending would."""
    form = await request.form()
    _view(request, cislo)
    errors: list[str] = []
    when = parse_date(str(form.get("datum_odeslani", "")), "datum odeslání", errors)
    if when is not None and not errors:
        try:
            _service(request).mark_sent_by_hand(cislo, when)
        except InvoiceError as exc:
            errors.append(str(exc))
    if errors:
        return _detail(request, cislo, status_code=400, errors=errors)
    log.info("Invoice marked as sent by hand")
    return RedirectResponse(f"/faktury/{cislo}?oznaceno=1", status_code=303)


# -- e-mail -------------------------------------------------------------------


def _default_mail(view: InvoiceView) -> dict[str, str]:
    inv, f = view.invoice, view.firma.firma
    amount = f"{inv['castka']:.2f}".replace(".", ",")
    due = inv["datum_splatnosti"]
    body = (
        "Dobrý den,\n\n"
        f"v příloze posílám fakturu č. {inv['cislo']} na částku {amount} Kč "
        f"se splatností {due.day}. {due.month}. {due.year}.\n"
        f"Variabilní symbol: {inv['vs']}. Na faktuře je QR kód pro rychlou platbu.\n\n"
        f"S pozdravem\n{f.nazev}\n{f.telefon}".rstrip()
        + "\n"
    )
    return {
        "komu": view.customer.get("email", ""),
        "predmet": f"Faktura {inv['cislo']} – {f.nazev}",
        "text": body,
        "isdoc": "",
    }


@router.get("/{cislo}/odeslat")
def invoice_send_form(request: Request, cislo: str) -> Response:
    view = _view(request, cislo)
    return render(
        request,
        "faktury/odeslat.html",
        view=view,
        inv=view.invoice,
        m=_default_mail(view),
        mail_ready=request.app.state.mailer.configured,
        sender=request.app.state.mailer.sender_address,
        today=date.today(),
    )


@router.post("/{cislo}/odeslat")
async def invoice_send(request: Request, cislo: str) -> Response:
    view = _view(request, cislo)
    mailer = request.app.state.mailer
    form = await request.form()
    m = {k: str(form.get(k, "")).strip() for k in ("komu", "predmet", "text", "isdoc")}
    errors = []
    if view.invoice["stav"] == InvoiceState.CANCELLED:
        errors.append("Stornovanou fakturu nelze odeslat.")
    if not EMAIL_RE.match(m["komu"]):
        errors.append("Zadejte platnou e-mailovou adresu příjemce.")
    if not m["predmet"]:
        errors.append("Vyplňte předmět.")
    if not errors:
        attachments = [
            Attachment(f"faktura-{cislo}.pdf", _pdf_bytes(request, cislo), "application", "pdf")
        ]
        if m["isdoc"]:
            attachments.append(
                Attachment(f"faktura-{cislo}.isdoc", build_isdoc(view), "application", "xml")
            )
        message = build_message(
            view.firma.firma.nazev,
            mailer.sender_address,
            m["komu"],
            m["predmet"],
            m["text"],
            attachments,
        )
        try:
            mailer.send(message)
        except MailError as exc:
            errors.append(str(exc))
        else:
            _service(request).mark_sent(cislo, date.today())
            return RedirectResponse(f"/faktury/{cislo}?odeslano=1", status_code=303)
    return render(
        request,
        "faktury/odeslat.html",
        status_code=400,
        view=view,
        inv=view.invoice,
        m=m,
        errors=errors,
        mail_ready=mailer.configured,
        sender=mailer.sender_address,
        today=date.today(),
    )
