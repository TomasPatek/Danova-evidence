"""Issuing and lifecycle of invoices: numbering under a lock, state changes, job updates."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path

from app.config import FirmaConfig
from app.contacts import KONTAKTY_SCHEMA
from app.invoices.numbering import NumberingError, next_number, parse_number
from app.invoices.schemas import FAKTURY_SCHEMA, POLOZKY_SCHEMA, InvoiceState
from app.invoices.spayd import SpaydError, build_spayd
from app.invoices.totals import invoice_total, line_total
from app.jobs import ZAKAZKY_SCHEMA, refresh_job_state
from app.journal import (
    Account,
    EntryDraft,
    Journal,
    JournalError,
    PaymentMethod,
    attachment_kind,
)
from app.money import format_display_amount, max_amount_message, over_max, sum_money
from app.storage import CsvTable, LockedYearError, Record, Storage
from app.storage.atomic import atomic_write_bytes, file_lock
from app.tax.categories import Direction, default_category

CURRENCY = "CZK"
_YEAR_DIR_RE = re.compile(r"^[0-9]{4}$")

# States from which an invoice can still be paid or cancelled.
OPEN_STATES = (InvoiceState.ISSUED, InvoiceState.SENT)


class InvoiceError(ValueError):
    """User-facing validation error (message is Czech)."""


@dataclass
class DraftLine:
    popis: str
    mnozstvi: Decimal
    jednotka: str
    cena_jednotkova: Decimal

    @property
    def celkem(self) -> Decimal:
        return line_total(self.mnozstvi, self.cena_jednotkova)


@dataclass
class InvoiceDraft:
    kontakt_id: str
    datum_vystaveni: date
    datum_splatnosti: date
    lines: list[DraftLine] = field(default_factory=list)
    zakazka_id: str = ""
    poznamka: str = ""

    @property
    def total(self) -> Decimal:
        return invoice_total(line.celkem for line in self.lines)


@dataclass
class InvoiceView:
    """Everything needed to render one invoice (detail page, PDF, ISDOC, e-mail)."""

    invoice: Record
    items: list[Record]
    customer: Record
    job: Record | None
    firma: FirmaConfig
    spayd: str | None
    # Why an unpaid invoice has no payment QR code (e.g. amount over the QR Platba limit).
    qr_note: str = ""

    @property
    def cislo(self) -> str:
        return str(self.invoice["cislo"])

    @property
    def year(self) -> int:
        return int(self.cislo[:4])


PdfRenderer = Callable[[InvoiceView], bytes]


class InvoiceService:
    def __init__(self, storage: Storage, firma: FirmaConfig) -> None:
        self.storage = storage
        self.firma = firma

    # -- reading ---------------------------------------------------------------

    def years(self) -> list[int]:
        """Years that have an invoice file, newest first."""
        data = self.storage.data_dir
        if not data.exists():
            return []
        years = [
            int(p.name)
            for p in data.iterdir()
            if p.is_dir() and _YEAR_DIR_RE.match(p.name) and (p / FAKTURY_SCHEMA.name).exists()
        ]
        return sorted(years, reverse=True)

    def invoices(self, year: int) -> list[Record]:
        return self.storage.table(FAKTURY_SCHEMA, year).all()

    def all_invoices(self) -> list[Record]:
        out: list[Record] = []
        for year in self.years():
            out.extend(self.invoices(year))
        return out

    def get(self, cislo: str) -> Record | None:
        year = _year_of(cislo)
        if year is None:
            return None
        return self.storage.table(FAKTURY_SCHEMA, year).get(cislo)

    def items(self, cislo: str) -> list[Record]:
        year = _year_of(cislo)
        if year is None:
            return []
        rows = self.storage.table(POLOZKY_SCHEMA, year).all()
        return sorted((r for r in rows if r["faktura_cislo"] == cislo), key=lambda r: r["poradi"])

    def view(self, cislo: str) -> InvoiceView | None:
        invoice = self.get(cislo)
        if invoice is None:
            return None
        customer = self.storage.table(KONTAKTY_SCHEMA).get(invoice["kontakt_id"]) or {}
        spayd, note = self._payment_qr(invoice)
        job = None
        if invoice["zakazka_id"]:
            job = self.storage.table(ZAKAZKY_SCHEMA).get(invoice["zakazka_id"])
        return InvoiceView(
            invoice=invoice,
            items=self.items(cislo),
            customer=customer,
            job=job,
            firma=self.firma,
            spayd=spayd,
            qr_note=note,
        )

    def payment_qr(self, invoice: Record) -> str | None:
        return self._payment_qr(invoice)[0]

    def _payment_qr(self, invoice: Record) -> tuple[str | None, str]:
        """QR Platba payload, or None with the reason when an unpaid invoice gets none."""
        if not self.firma.banka.iban or invoice["stav"] not in OPEN_STATES:
            return None, ""
        rest = self.remaining(invoice)
        if rest <= 0:
            return None, ""
        try:
            return (
                build_spayd(
                    self.firma.banka.iban,
                    rest,
                    vs=invoice["vs"],
                    message=f"Faktura {invoice['cislo']}",
                    currency=invoice["mena"],
                    due=invoice["datum_splatnosti"],
                ),
                "",
            )
        except SpaydError as exc:
            return None, f"QR kód pro platbu není k dispozici: {exc}."

    def pdf_path(self, invoice: Record) -> Path:
        year = _year_of(invoice["cislo"])
        return self.storage.data_dir / str(year) / "doklady" / f"{invoice['cislo']}.pdf"

    # -- issuing ---------------------------------------------------------------

    def problems(self, draft: InvoiceDraft, lines: bool = True, dates: bool = True) -> list[str]:
        """Everything wrong with a draft (Czech messages).

        ``lines=False`` skips the checks of the lines and the total (the form already
        reported its own line errors); ``dates=False`` skips comparing the dates (one of
        them did not parse).
        """
        errors = []
        if self.storage.table(KONTAKTY_SCHEMA).get(draft.kontakt_id) is None:
            errors.append("Vyberte odběratele.")
        if draft.zakazka_id:
            job = self.storage.table(ZAKAZKY_SCHEMA).get(draft.zakazka_id)
            if job is None:
                errors.append("Zakázka neexistuje.")
            elif job["kontakt_id"] != draft.kontakt_id:
                errors.append("Zakázka patří jinému zákazníkovi.")
        if lines:
            if not draft.lines:
                errors.append("Faktura musí mít aspoň jednu položku.")
            for i, line in enumerate(draft.lines, start=1):
                if not line.popis.strip():
                    errors.append(f"Položka {i}: chybí popis.")
                if line.mnozstvi == 0:
                    errors.append(f"Položka {i}: množství nesmí být nula.")
                elif over_max(line.cena_jednotkova) or over_max(line.celkem):
                    errors.append(f"Položka {i}: {max_amount_message('cena')}")
            if draft.lines:
                try:
                    total = draft.total
                except ValueError:
                    errors.append("Celková částka faktury musí být kladná.")
                else:
                    if over_max(total):
                        errors.append(max_amount_message("Celková částka faktury"))
        if dates and draft.datum_splatnosti < draft.datum_vystaveni:
            errors.append("Datum splatnosti nesmí být dřív než datum vystavení.")
        return errors

    def _validate(self, draft: InvoiceDraft) -> None:
        errors = self.problems(draft)
        if errors:
            raise InvoiceError("\n".join(errors))

    def _start_for(self, year: int) -> int:
        # The configured start number only applies to the very first invoice in the app;
        # every later year starts again at 1.
        if any(self.invoices(y) for y in self.years() if y != year):
            return 1
        return self.firma.fakturace.pocatecni_cislo

    def issue(self, draft: InvoiceDraft, render_pdf: PdfRenderer | None = None) -> Record:
        self._validate(draft)
        year = draft.datum_vystaveni.year
        fmt = self.firma.fakturace.format_cisla
        invoices = self.storage.table(FAKTURY_SCHEMA, year)
        items = self.storage.table(POLOZKY_SCHEMA, year)
        lock_target = self.storage.data_dir / str(year) / "faktury-vydane-cislovani"
        # One lock around number allocation and both files keeps the series gap-free
        # even when two invoices are issued at the same moment.
        with file_lock(lock_target):
            existing = invoices.all()
            last = max((r["datum_vystaveni"] for r in existing), default=None)
            if last is not None and draft.datum_vystaveni < last:
                raise InvoiceError(
                    "Datum vystavení nesmí být dřív než u poslední faktury roku "
                    f"({last.day}. {last.month}. {last.year}), aby řada šla popořadě."
                )
            try:
                cislo = next_number(
                    (r["cislo"] for r in existing), year, fmt, start=self._start_for(year)
                )
            except NumberingError as exc:
                raise InvoiceError(
                    f"Číslo další faktury nejde určit: {exc}. Zkontrolujte formát číselné "
                    "řady v Nastavení, musí odpovídat fakturám, které už v roce jsou."
                ) from exc
            # Items first: a crash in between leaves orphan items (removed here on retry),
            # never an invoice without items.
            self._replace_items(items, cislo, draft.lines)
            record = invoices.insert(
                {
                    "cislo": cislo,
                    "kontakt_id": draft.kontakt_id,
                    "zakazka_id": draft.zakazka_id,
                    "datum_vystaveni": draft.datum_vystaveni,
                    "datum_splatnosti": draft.datum_splatnosti,
                    "vs": cislo,
                    "castka": draft.total,
                    "mena": CURRENCY,
                    "stav": InvoiceState.ISSUED.value,
                    "datum_odeslani": None,
                    "datum_uhrady": None,
                    "duvod_storna": "",
                    "soubor_pdf": "",
                    "poznamka": draft.poznamka.strip(),
                    "zdroj": "",
                }
            )
        if draft.zakazka_id:
            self._attach_job(draft.zakazka_id)
        if render_pdf is not None:
            record = self.write_pdf(record, render_pdf)
        return record

    @staticmethod
    def _replace_items(items: CsvTable, cislo: str, lines: list[DraftLine]) -> None:
        for old in [r for r in items.all() if r["faktura_cislo"] == cislo]:
            items.delete(old["id"])
        for poradi, line in enumerate(lines, start=1):
            items.insert(
                {
                    "id": f"{cislo}-{poradi}",
                    "faktura_cislo": cislo,
                    "poradi": poradi,
                    "popis": line.popis.strip(),
                    "mnozstvi": line.mnozstvi,
                    "jednotka": line.jednotka.strip(),
                    "cena_jednotkova": line.cena_jednotkova,
                    "celkem": line.celkem,
                }
            )

    # -- editing ---------------------------------------------------------------

    def draft_of(self, cislo: str) -> InvoiceDraft:
        """Current content of an invoice as a draft (for the edit form)."""
        invoice = self._require(cislo)
        return InvoiceDraft(
            kontakt_id=invoice["kontakt_id"],
            zakazka_id=invoice["zakazka_id"],
            datum_vystaveni=invoice["datum_vystaveni"],
            datum_splatnosti=invoice["datum_splatnosti"],
            poznamka=invoice["poznamka"],
            lines=[
                DraftLine(i["popis"], i["mnozstvi"], i["jednotka"], i["cena_jednotkova"])
                for i in self.items(cislo)
            ],
        )

    def update(
        self, cislo: str, draft: InvoiceDraft, render_pdf: PdfRenderer | None = None
    ) -> Record:
        """Change an issued (unpaid, not cancelled) invoice. The number stays the same."""
        invoice = self._require(cislo)
        self._check_lock(invoice)
        if invoice["stav"] not in OPEN_STATES:
            raise InvoiceError("Upravit lze jen neuhrazenou a nestornovanou fakturu.")
        if invoice.get("zdroj"):
            raise InvoiceError(
                f"Faktura vznikla v {invoice['zdroj']}; opravte ji tam a převezměte znovu."
            )
        self._validate(draft)
        paid = self.paid_amount(cislo)
        if paid and draft.total < paid:
            raise InvoiceError(
                f"Na fakturu už je zaplaceno {format_display_amount(paid)}; "
                "nová částka nesmí být nižší. "
                "Nejdřív zrušte úhradu."
            )
        year = invoice["datum_vystaveni"].year
        if draft.datum_vystaveni.year != year:
            raise InvoiceError(
                f"Datum vystavení musí zůstat v roce {year}, ke kterému patří číslo."
            )
        invoices = self.storage.table(FAKTURY_SCHEMA, year)
        items = self.storage.table(POLOZKY_SCHEMA, year)
        with file_lock(self.storage.data_dir / str(year) / "faktury-vydane-cislovani"):
            others = [r for r in invoices.all() if r["cislo"] != cislo]
            before = max((r["datum_vystaveni"] for r in others if r["cislo"] < cislo), default=None)
            after = min((r["datum_vystaveni"] for r in others if r["cislo"] > cislo), default=None)
            if before is not None and draft.datum_vystaveni < before:
                raise InvoiceError(
                    "Datum vystavení nesmí být dřív než u předchozí faktury "
                    f"({before.day}. {before.month}. {before.year})."
                )
            if after is not None and draft.datum_vystaveni > after:
                raise InvoiceError(
                    "Datum vystavení nesmí být později než u následující faktury "
                    f"({after.day}. {after.month}. {after.year})."
                )
            if draft.zakazka_id != invoice["zakazka_id"]:
                Journal(self.storage, self.firma).set_job(cislo, draft.zakazka_id)
            self._replace_items(items, cislo, draft.lines)
            record = invoices.update(
                cislo,
                {
                    "kontakt_id": draft.kontakt_id,
                    "zakazka_id": draft.zakazka_id,
                    "datum_vystaveni": draft.datum_vystaveni,
                    "datum_splatnosti": draft.datum_splatnosti,
                    "castka": draft.total,
                    "poznamka": draft.poznamka.strip(),
                },
            )
        old_job = invoice["zakazka_id"]
        if old_job and old_job != draft.zakazka_id:
            self._release_job(old_job)
        if draft.zakazka_id:
            self._attach_job(draft.zakazka_id)
        if paid and paid >= record["castka"]:
            # Paid in full by the payments already recorded.
            last = max(
                r["datum_uhrady"] for r in Journal(self.storage, self.firma).for_document(cislo)
            )
            record = self._table_for(cislo).update(
                cislo, {"stav": InvoiceState.PAID.value, "datum_uhrady": last}
            )
            self._sync_job_after_payment(record["zakazka_id"])
        if render_pdf is not None:
            record = self.write_pdf(record, render_pdf)
        return record

    def import_external(
        self,
        cislo: str,
        draft: InvoiceDraft,
        pdf: bytes,
        source: str,
        vs: str = "",
    ) -> Record:
        """Take over an invoice issued elsewhere under its own number, keeping its PDF.

        It continues the same number series: the next invoice issued in the app gets the
        following number.
        """
        fmt = self.firma.fakturace.format_cisla
        try:
            year, _ = parse_number(cislo, fmt)
        except NumberingError as exc:
            raise InvoiceError(
                f"Číslo {cislo} neodpovídá číselné řadě {fmt}. "
                "Převzít lze jen faktury ze stejné řady."
            ) from exc
        self._validate(draft)
        if draft.datum_vystaveni.year != year:
            raise InvoiceError(f"Datum vystavení musí být v roce {year} podle čísla faktury.")
        invoices = self.storage.table(FAKTURY_SCHEMA, year)
        items = self.storage.table(POLOZKY_SCHEMA, year)
        with file_lock(self.storage.data_dir / str(year) / "faktury-vydane-cislovani"):
            if invoices.get(cislo) is not None:
                raise InvoiceError(f"Faktura {cislo} už v aplikaci je.")
            self._replace_items(items, cislo, draft.lines)
            record = invoices.insert(
                {
                    "cislo": cislo,
                    "kontakt_id": draft.kontakt_id,
                    "zakazka_id": draft.zakazka_id,
                    "datum_vystaveni": draft.datum_vystaveni,
                    "datum_splatnosti": draft.datum_splatnosti,
                    "vs": vs or cislo,
                    "castka": draft.total,
                    "mena": CURRENCY,
                    "stav": InvoiceState.ISSUED.value,
                    "datum_odeslani": None,
                    "datum_uhrady": None,
                    "duvod_storna": "",
                    "soubor_pdf": "",
                    "poznamka": draft.poznamka.strip(),
                    "zdroj": source,
                }
            )
        path = self.pdf_path(record)
        atomic_write_bytes(path, pdf)
        record = invoices.update(cislo, {"soubor_pdf": f"doklady/{path.name}"})
        if draft.zakazka_id:
            self._attach_job(draft.zakazka_id)
        return record

    def write_pdf(self, invoice: Record, render_pdf: PdfRenderer) -> Record:
        view = self.view(invoice["cislo"])
        if view is None:
            raise InvoiceError("Faktura neexistuje.")
        path = self.pdf_path(invoice)
        atomic_write_bytes(path, render_pdf(view))
        rel = f"doklady/{path.name}"
        if invoice["soubor_pdf"] != rel:
            invoice = self._table_for(invoice["cislo"]).update(
                invoice["cislo"], {"soubor_pdf": rel}
            )
        return invoice

    # -- lifecycle -------------------------------------------------------------

    def _check_lock(self, invoice: Record) -> None:
        year = invoice["datum_vystaveni"].year
        if self.storage.is_locked(year):
            raise LockedYearError(year)

    def _table_for(self, cislo: str) -> CsvTable:
        year = _year_of(cislo)
        if year is None:
            raise InvoiceError("Neplatné číslo faktury.")
        return self.storage.table(FAKTURY_SCHEMA, year)

    def _require(self, cislo: str) -> Record:
        invoice = self.get(cislo)
        if invoice is None:
            raise InvoiceError("Faktura neexistuje.")
        return invoice

    def mark_sent(self, cislo: str, when: date) -> Record:
        invoice = self._require(cislo)
        if invoice["stav"] == InvoiceState.CANCELLED:
            raise InvoiceError("Stornovanou fakturu nelze odeslat.")
        changes: Record = {"datum_odeslani": when}
        if invoice["stav"] == InvoiceState.ISSUED:
            changes["stav"] = InvoiceState.SENT.value
        return self._table_for(cislo).update(cislo, changes)

    def mark_sent_by_hand(self, cislo: str, when: date, today: date | None = None) -> Record:
        """The user sent the PDF another way (own mail, in person): same state as e-mail.

        Like sending by e-mail it is allowed in a locked year (only the sending columns
        change); the change is in the audit log as every other one.
        """
        invoice = self._require(cislo)
        if invoice["stav"] != InvoiceState.ISSUED:
            raise InvoiceError("Jako odeslanou lze označit jen vystavenou fakturu.")
        if when > (today or date.today()):
            raise InvoiceError("Datum odeslání nesmí být v budoucnosti.")
        if when < invoice["datum_vystaveni"]:
            raise InvoiceError("Datum odeslání nesmí být dřív než datum vystavení.")
        return self.mark_sent(cislo, when)

    def paid_amount(self, cislo: str) -> Decimal:
        """Sum of payments of the invoice recorded in the cash book."""
        rows = Journal(self.storage, self.firma).for_document(cislo)
        return sum_money(r["castka"] for r in rows if r["smer"] == Direction.INCOME)

    def paid_amounts(self) -> dict[str, Decimal]:
        """Payments recorded in the cash book for every invoice (one pass over the book)."""
        journal = Journal(self.storage, self.firma)
        out: dict[str, Decimal] = {}
        for year in journal.years():
            for r in journal.entries(year):
                if r["doklad_id"] and r["smer"] == Direction.INCOME:
                    out[r["doklad_id"]] = out.get(r["doklad_id"], Decimal(0)) + r["castka"]
        return out

    def remaining(self, invoice: Record) -> Decimal:
        total: Decimal = invoice["castka"]
        return total - self.paid_amount(invoice["cislo"])

    def mark_paid(
        self,
        cislo: str,
        when: date,
        today: date | None = None,
        method: PaymentMethod = PaymentMethod.TRANSFER,
        kod_transakce: str = "",
        amount: Decimal | None = None,
        attachment: bytes | None = None,
        cislo_dokladu: str = "",
    ) -> Record:
        """Record a payment and write it into the cash book (from its start date on).

        Without ``amount`` the rest of the invoice is paid. A smaller amount is a partial
        payment (the invoice stays open), a larger one an overpayment (cash basis: the
        cash book gets what really arrived). ``attachment`` is a photo or scan of the
        document (e.g. the cash receipt) attached to the cash book entry. ``cislo_dokladu``
        is the number of the payment's own document (an EET receipt): the cash book row
        gets it instead of a PPD voucher number.
        """
        # One payment at a time: two at once (double click, bank match while the mail
        # poller matches) would both see the same remaining amount.
        with file_lock(self._table_for(cislo).path.with_name("platby")):
            return self._mark_paid(
                cislo, when, today, method, kod_transakce, amount, attachment, cislo_dokladu
            )

    def _mark_paid(
        self,
        cislo: str,
        when: date,
        today: date | None,
        method: PaymentMethod,
        kod_transakce: str,
        amount: Decimal | None,
        attachment: bytes | None,
        cislo_dokladu: str = "",
    ) -> Record:
        invoice = self._require(cislo)
        if invoice["stav"] not in OPEN_STATES:
            raise InvoiceError("Uhradit lze jen vystavenou nebo odeslanou fakturu.")
        if when > (today or date.today()):
            raise InvoiceError("Datum úhrady nesmí být v budoucnosti.")
        journal = Journal(self.storage, self.firma)
        start = journal.start
        booked = start is not None and when >= start
        paid_before = self.paid_amount(cislo)
        value = amount if amount is not None else invoice["castka"] - paid_before
        if value <= 0:
            raise InvoiceError("Částka úhrady musí být kladná.")
        if attachment is not None:
            if not booked:
                raise InvoiceError(
                    "Úhrada před začátkem evidence se do deníku nezapisuje, "
                    "fotku dokladu k ní nejde připojit."
                )
            try:
                attachment_kind(attachment)  # refuse a bad file before anything is written
            except JournalError as exc:
                raise InvoiceError(str(exc)) from exc
        if booked:
            customer = self.storage.table(KONTAKTY_SCHEMA).get(invoice["kontakt_id"]) or {}
            try:
                entry = journal.add(
                    EntryDraft(
                        datum=when,
                        ucet=Account.CASH if method is PaymentMethod.CASH else Account.BANK,
                        smer=Direction.INCOME.value,
                        castka=value,
                        kategorie=default_category(Direction.INCOME).column,
                        popis=f"Úhrada faktury {cislo} – {customer.get('nazev', '')}".strip(" –"),
                        zpusob_uhrady=method,
                        doklad_id=cislo,
                        zakazka_id=invoice["zakazka_id"],
                        kod_transakce=kod_transakce,
                        cislo_dokladu=cislo_dokladu,
                        own_number=bool(cislo_dokladu),
                    )
                )
                if attachment is not None:
                    journal.attach(entry["id"], attachment)
            except JournalError as exc:
                raise InvoiceError(str(exc)) from exc
            if paid_before + value < invoice["castka"]:
                return invoice  # partial payment, the invoice stays open
        record = self._table_for(cislo).update(
            cislo, {"stav": InvoiceState.PAID.value, "datum_uhrady": when}
        )
        self._sync_job_after_payment(record["zakazka_id"])
        return record

    def mark_unpaid(self, cislo: str) -> Record:
        """Undo all payments entered by mistake (also partial ones)."""
        invoice = self._require(cislo)
        if invoice["stav"] == InvoiceState.CANCELLED:
            if not self.paid_amount(cislo):
                raise InvoiceError("Faktura je stornovaná a nemá žádnou úhradu.")
            # Cancelled with a payment still booked (possible before 1.6): only the
            # payment goes, the invoice stays cancelled.
            Journal(self.storage, self.firma).remove_for_document(cislo)
            return invoice
        if invoice["stav"] != InvoiceState.PAID and not self.paid_amount(cislo):
            raise InvoiceError("Faktura není uhrazená.")
        Journal(self.storage, self.firma).remove_for_document(cislo)
        return self._reopen(invoice)

    def remove_payment(self, cislo: str, entry_ids: list[str]) -> Record:
        """Undo one payment (its cash book rows); other payments of the invoice stay.

        Without ``entry_ids`` (a payment before the start of the records, never written
        into the cash book) the invoice is just open again.
        """
        invoice = self._require(cislo)
        if invoice["stav"] == InvoiceState.CANCELLED:
            raise InvoiceError("Faktura je stornovaná.")
        if entry_ids:
            Journal(self.storage, self.firma).remove_for_document(cislo, only=set(entry_ids))
            if (
                invoice["stav"] == InvoiceState.PAID
                and self.paid_amount(cislo) >= invoice["castka"]
            ):
                return invoice  # what is left still pays the invoice in full
        if invoice["stav"] != InvoiceState.PAID:
            return invoice
        return self._reopen(invoice)

    def _reopen(self, invoice: Record) -> Record:
        state = InvoiceState.SENT if invoice["datum_odeslani"] else InvoiceState.ISSUED
        cislo = invoice["cislo"]
        record = self._table_for(cislo).update(cislo, {"stav": state.value, "datum_uhrady": None})
        self._sync_job(record["zakazka_id"])
        return record

    def cancel(self, cislo: str, reason: str, render_pdf: PdfRenderer | None = None) -> Record:
        invoice = self._require(cislo)
        if invoice["stav"] not in OPEN_STATES:
            raise InvoiceError("Stornovat lze jen neuhrazenou fakturu.")
        paid = self.paid_amount(cislo)
        if paid:
            raise InvoiceError(
                f"Na fakturu už je zaplaceno {format_display_amount(paid)}. Nejdřív zrušte úhradu "
                "(peníze vraťte zvlášť), pak fakturu stornujte."
            )
        if not reason.strip():
            raise InvoiceError("Uveďte důvod storna.")
        record = self._table_for(cislo).update(
            cislo, {"stav": InvoiceState.CANCELLED.value, "duvod_storna": reason.strip()}
        )
        if render_pdf is not None and not record.get("zdroj"):
            # The PDF gets the cancellation banner and loses the payment QR code.
            record = self.write_pdf(record, render_pdf)
        self._sync_job(record["zakazka_id"])
        return record

    # -- jobs ------------------------------------------------------------------

    def job_invoices(self, job_id: str) -> list[Record]:
        return [i for i in self.all_invoices() if i["zakazka_id"] == job_id]

    def assign_job(self, cislo: str, job_id: str) -> Record:
        """Attach the invoice to another job (or none) without touching anything else.

        Works for paid and taken-over invoices too; the number, amount and PDF stay as issued.
        """
        invoice = self._require(cislo)
        if invoice["stav"] == InvoiceState.CANCELLED:
            raise InvoiceError("Stornovanou fakturu nejde přiřadit k zakázce.")
        if job_id:
            job = self.storage.table(ZAKAZKY_SCHEMA).get(job_id)
            if job is None:
                raise InvoiceError("Zakázka neexistuje.")
            if job["kontakt_id"] != invoice["kontakt_id"]:
                raise InvoiceError("Zakázka patří jinému zákazníkovi.")
        old_job = invoice["zakazka_id"]
        if old_job == job_id:
            return invoice
        self._check_lock(invoice)  # before the cash book rows are moved
        # The payments go with the invoice: job income comes from the cash book.
        Journal(self.storage, self.firma).set_job(cislo, job_id)
        record = self._table_for(cislo).update(cislo, {"zakazka_id": job_id})
        if old_job:
            self._release_job(old_job)
        if job_id:
            self._attach_job(job_id)
        return record

    def _attach_job(self, job_id: str) -> None:
        """A job got an invoice: it is invoiced, or paid if all its invoices are paid."""
        self._sync_job(job_id)

    def _release_job(self, job_id: str) -> None:
        """A job lost an invoice: back to its work state if none is left."""
        self._sync_job(job_id)

    def _sync_job_after_payment(self, job_id: str) -> None:
        self._sync_job(job_id)

    def _sync_job(self, job_id: str) -> None:
        """Recompute the job's overall state; the work state set by hand is never touched."""
        if job_id:
            refresh_job_state(self.storage.table(ZAKAZKY_SCHEMA), job_id, self.job_invoices(job_id))


def _year_of(cislo: str) -> int | None:
    if not re.fullmatch(r"[0-9]{7,8}", cislo):
        return None
    return int(cislo[:4])
