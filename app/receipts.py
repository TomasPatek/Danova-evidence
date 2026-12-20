"""EET receipts (účtenky) issued in MOJE eet, in ``RRRR/uctenky.csv``.

From 1. 1. 2027 sales paid in person are registered in EET 2.0. The user issues the
receipt in the state's MOJE eet web app (that is the legal registration) and forwards
the PDF to the app's mailbox or uploads it in Příjmy. The app only records it:

upload -> queue "ke kontrole" -> the user picks how it was paid ->
* cash: income row in the cash desk with the receipt number as the document number,
  or a cash payment of an issued invoice named on the receipt;
* QR code or card: waits ("čeká na platbu") for the incoming bank movement, which is
  matched to it in Banka and becomes the income row; a receipt paying an invoice this
  way only refers to the invoice, whose payment is matched as usual.

The year folder is the year of the receipt date. A receipt with a negative total (storno)
is not booked: it waits in the queue with a note that it has to be handled by hand.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import StrEnum
from pathlib import Path
from typing import Any

from app.config import FirmaConfig
from app.contacts import KONTAKTY_SCHEMA
from app.ingest.eet import NO_POK, EetReceipt, invoice_numbers_in, read_receipt
from app.invoices.service import OPEN_STATES, InvoiceError, InvoiceService
from app.jobs import ZAKAZKY_SCHEMA
from app.journal import Account, EntryDraft, Journal, JournalError, PaymentMethod
from app.money import ZERO, over_max
from app.received import DocSource, ReceivedDocs, file_hash
from app.storage import CsvTable, LockedYearError, Record, Storage
from app.storage.atomic import atomic_write_bytes, file_lock
from app.storage.csvformat import Column, ColumnKind, TableSchema
from app.tax.categories import Direction, default_category

# A QR payment arrives at once, a card payment within a few working days.
BANK_DAYS = 7
RECEIPT_DIR = "uctenky"
STORNO_NOTE = (
    "Účtenka má zápornou částku (storno). Aplikace ji zatím nezapisuje: opravu zapište "
    "ručně v Deníku (např. výdaj z pokladny, když jste peníze vrátili) a účtenku pak smažte."
)


class ReceiptState(StrEnum):
    REVIEW = "ke kontrole"
    WAITING = "čeká na platbu"
    PAID = "uhrazena"
    INVOICE = "k faktuře"


class ReceiptPayment(StrEnum):
    CASH = "hotovost"
    NON_CASH = "QR nebo karta"


UCTENKY_SCHEMA = TableSchema(
    name="uctenky.csv",
    per_year=True,
    description=(
        "Účtenky EET vystavené v aplikaci MOJE eet a převzaté do evidence (rok podle data "
        "účtenky). PDF leží ve složce `uctenky/` roku a jmenuje se podle `id`. Zákonnou "
        "evidenci tržby provedla MOJE eet; tady je jen záznam a vazba na peněžní deník."
    ),
    columns=(
        Column("id", description="Neměnný identifikátor `URRRR-NNNN`, např. `U2027-0001`."),
        Column("cislo", description="Číslo účtenky z MOJE eet, např. `EJ100200_00001/2027`."),
        Column("evidencni_jednotka", description="Číslo evidenční jednotky z účtenky."),
        Column("pokladna", description="Pokladna z účtenky, např. `MOJE EET`."),
        Column("datum", ColumnKind.DATE, "Datum z účtenky (místní čas)."),
        Column("cas", description="Čas z účtenky `HH:MM:SS`."),
        Column(
            "castka",
            ColumnKind.MONEY,
            "Celková cena z účtenky; u storna záporná.",
        ),
        Column(
            "polozky",
            description=(
                "Položky účtenky, každá na vlastním řádku: `název: počet × cena za MJ = cena`."
            ),
        ),
        Column("pok", description="Potvrzovací kód POK z účtenky; prázdné = účtenka bez POK."),
        Column("soubor", description="PDF účtenky, cesta v rámci složky roku."),
        Column("zdroj", description="`e-mail` nebo `upload`."),
        Column("otisk", description="SHA-256 otisk PDF, podle kterého se pozná stejný soubor."),
        Column(
            "stav",
            description=(
                "`ke kontrole`, `čeká na platbu` (QR nebo karta, čeká na platbu v bance), "
                "`uhrazena` (je v peněžním deníku) nebo `k faktuře` (QR nebo karta, platí "
                "fakturu; úhrada se páruje u faktury)."
            ),
        ),
        Column("zpusob_uhrady", description="`hotovost` nebo `QR nebo karta` (po kontrole)."),
        Column("datum_uhrady", ColumnKind.DATE, "Datum zápisu úhrady do deníku."),
        Column("zakazka_id", description="Zakázka, ke které tržba patří; prázdné = bez zakázky."),
        Column("kontakt_id", description="Odběratel, odkaz na `kontakty.csv` (nepovinné)."),
        Column("faktura", description="Vydaná faktura, kterou účtenka platí (nepovinné)."),
        Column(
            "denik_id",
            description="Zápisy v deníku vytvořené z účtenky (oddělené čárkou).",
        ),
        Column("poznamka", description="Volná poznámka."),
    ),
)

_ID_RE = re.compile(r"^U([0-9]{4})-([0-9]{4,})$")


class ReceiptError(ValueError):
    """User-facing error (Czech message)."""


def is_receipt_id(text: object) -> bool:
    return bool(_ID_RE.fullmatch(str(text or "")))


def year_of(receipt_id: str) -> int | None:
    m = _ID_RE.fullmatch(receipt_id)
    return int(m.group(1)) if m else None


def _seq(receipt_id: str) -> int:
    m = _ID_RE.fullmatch(receipt_id)
    return int(m.group(2)) if m else 0


def item_names(receipt: Record) -> list[str]:
    """Names of the items (the stored lines are ``name: count × price = total``)."""
    names = []
    for line in str(receipt.get("polozky") or "").splitlines():
        name, sep, _ = line.rpartition(": ")
        names.append(name if sep and " × " in line else line)
    return [n for n in names if n.strip()]


def summary(receipt: Record, limit: int = 120) -> str:
    text = ", ".join(item_names(receipt)) or "bez položek"
    return text if len(text) <= limit else text[: limit - 1] + "…"


def entry_text(receipt: Record) -> str:
    return f"Tržba EET – {summary(receipt, 160)}"


def warnings(receipt: Record) -> list[str]:
    out = []
    if not receipt.get("pok"):
        out.append(
            "Účtenka je bez POK (potvrzovacího kódu). Tržbu MOJE eet asi nezaevidovala; "
            "zkontrolujte to v MOJE eet. Do deníku ji zapsat můžete."
        )
    amount = receipt.get("castka")
    if amount is not None and amount < ZERO:
        out.append(STORNO_NOTE)
    elif amount is None or amount == ZERO:
        out.append("Účtenka nemá čitelnou kladnou celkovou cenu; zapište ji ručně v Deníku.")
    return out


@dataclass
class Intake:
    """What happened to one uploaded file."""

    kind: str  # "uctenka" | "doklad"
    record: Record
    duplicate: bool = False
    reason: str = ""


@dataclass
class ReceiptConfirmation:
    zpusob_uhrady: str
    zakazka_id: str = ""
    kontakt_id: str = ""
    faktura: str = ""
    poznamka: str = ""


class Receipts:
    def __init__(self, storage: Storage, firma: FirmaConfig) -> None:
        self.storage = storage
        self.firma = firma

    def table(self, year: int) -> CsvTable:
        return self.storage.table(UCTENKY_SCHEMA, year)

    # -- reading -----------------------------------------------------------------

    def years(self) -> list[int]:
        data = self.storage.data_dir
        if not data.exists():
            return []
        return sorted(
            (
                int(p.name)
                for p in data.iterdir()
                if p.is_dir()
                and re.fullmatch(r"[0-9]{4}", p.name)
                and (p / UCTENKY_SCHEMA.name).exists()
            ),
            reverse=True,
        )

    def all(self) -> list[Record]:
        out: list[Record] = []
        for y in self.years():
            out.extend(self.table(y).all())
        return out

    def get(self, receipt_id: str) -> Record | None:
        year = year_of(receipt_id)
        return self.table(year).get(receipt_id) if year else None

    def require(self, receipt_id: str) -> Record:
        rec = self.get(receipt_id)
        if rec is None:
            raise ReceiptError("Účtenka neexistuje.")
        return rec

    def queue(self) -> list[Record]:
        return sorted(
            (r for r in self.all() if r["stav"] == ReceiptState.REVIEW), key=lambda r: r["id"]
        )

    def waiting(self) -> list[Record]:
        return [r for r in self.all() if r["stav"] == ReceiptState.WAITING]

    def for_job(self, job_id: str) -> list[Record]:
        return [
            r for r in self.all() if r["zakazka_id"] == job_id and r["stav"] != ReceiptState.REVIEW
        ]

    def file_path(self, receipt: Record) -> Path | None:
        year = year_of(str(receipt.get("id") or ""))
        if not receipt.get("soubor") or year is None:
            return None
        base = (self.storage.data_dir / str(year) / RECEIPT_DIR).resolve()
        path = (self.storage.data_dir / str(year) / receipt["soubor"]).resolve()
        if path.parent != base:
            return None  # never serve anything outside the receipts folder
        return path if path.is_file() else None

    def journal_rows(self, receipt: Record) -> list[Record]:
        """Cash book rows the receipt created (also the payment of an invoice)."""
        ids = set(filter(None, str(receipt.get("denik_id") or "").split(",")))
        if not ids:
            return []
        journal = Journal(self.storage, self.firma)
        out = []
        for entry_id in sorted(ids):
            try:
                out.append(journal.get(entry_id))
            except JournalError:
                continue  # removed elsewhere (e.g. the invoice payment was cancelled)
        return out

    def open_invoices(self) -> list[Record]:
        svc = InvoiceService(self.storage, self.firma)
        rows = [i for i in svc.all_invoices() if i["stav"] in OPEN_STATES]
        rows.sort(key=lambda i: i["cislo"], reverse=True)
        return rows

    def suggested_invoice(self, receipt: Record) -> str:
        """An unpaid issued invoice whose number is written in the items, if just one is."""
        found = invoice_numbers_in(
            str(receipt.get("polozky") or ""), [i["cislo"] for i in self.open_invoices()]
        )
        return found[0] if len(found) == 1 else ""

    # -- intake --------------------------------------------------------------------

    def duplicate_of(self, parsed: EetReceipt, digest: str) -> tuple[Record, str] | None:
        for r in sorted(self.all(), key=lambda r: (year_of(r["id"]) or 0, _seq(r["id"]))):
            if parsed.pok and r["pok"] == parsed.pok:
                return r, "stejný POK"
            if r["cislo"] == parsed.cislo:
                return r, "stejné číslo účtenky"
            if r["otisk"] == digest:
                return r, "stejný soubor"
        return None

    def take(
        self, data: bytes, source: DocSource = DocSource.UPLOAD, today: date | None = None
    ) -> Intake | None:
        """Store a MOJE eet receipt of the user; None when the file is not one."""
        parsed = read_receipt(data, self.firma.firma.ico)
        if parsed is None:
            return None
        digest = file_hash(data)
        when = parsed.datum or today or date.today()
        with file_lock(self.storage.data_dir / "uctenky-prijem"):
            dup = self.duplicate_of(parsed, digest)
            if dup is not None:
                return Intake("uctenka", dup[0], duplicate=True, reason=dup[1])
            note = "" if parsed.datum else "Datum nešlo přečíst, je to datum nahrání."
            record = self.table(when.year).insert(
                lambda rows: self._new_record(rows, when, parsed, digest, source, note)
            )
        atomic_write_bytes(self.storage.data_dir / str(when.year) / record["soubor"], data)
        return Intake("uctenka", record)

    def _new_record(
        self,
        rows: list[Record],
        when: date,
        parsed: EetReceipt,
        digest: str,
        source: DocSource,
        note: str,
    ) -> Record:
        year = when.year
        # Ids of deleted receipts are not reused (the audit log remembers them).
        used = {r["id"] for r in rows} | self.storage.audit.created_ids(
            f"{year}/{UCTENKY_SCHEMA.name}"
        )
        receipt_id = f"U{year}-{max((_seq(i) for i in used), default=0) + 1:04d}"
        return {
            "id": receipt_id,
            "cislo": parsed.cislo,
            "evidencni_jednotka": parsed.evidencni_jednotka,
            "pokladna": parsed.pokladna,
            "datum": when,
            "cas": parsed.cas,
            "castka": parsed.castka,
            "polozky": parsed.items_text(),
            "pok": parsed.pok,
            "soubor": f"{RECEIPT_DIR}/{receipt_id}.pdf",
            "zdroj": source.value if source is DocSource.EMAIL else DocSource.UPLOAD.value,
            "otisk": digest,
            "stav": ReceiptState.REVIEW.value,
            "zpusob_uhrady": "",
            "datum_uhrady": None,
            "zakazka_id": "",
            "kontakt_id": "",
            "faktura": "",
            "denik_id": "",
            "poznamka": note,
        }

    # -- review --------------------------------------------------------------------

    def _check_lock(self, *years: int) -> None:
        for year in years:
            if self.storage.is_locked(year):
                raise LockedYearError(year)

    def confirm(self, receipt_id: str, c: ReceiptConfirmation, today: date | None = None) -> Record:
        """Book a checked receipt by the chosen payment method (see the module doc)."""
        year = year_of(receipt_id) or 0
        self.require(receipt_id)
        with file_lock(self.table(year).path.with_name("uctenky-platby")):
            return self._confirm(receipt_id, c, today or date.today())

    def _confirm(self, receipt_id: str, c: ReceiptConfirmation, today: date) -> Record:
        rec = self.require(receipt_id)
        if rec["stav"] != ReceiptState.REVIEW:
            raise ReceiptError("Účtenka už je potvrzená.")
        amount: Decimal | None = rec["castka"]
        if amount is None or amount <= ZERO:
            raise ReceiptError(
                STORNO_NOTE if amount is not None and amount < ZERO else warnings(rec)[-1]
            )
        if over_max(amount):
            raise ReceiptError("Částka účtenky je nepřiměřeně vysoká, zapište ji ručně.")
        try:
            method = ReceiptPayment(c.zpusob_uhrady)
        except ValueError:
            raise ReceiptError("Vyberte, jak zákazník platil.") from None
        journal = Journal(self.storage, self.firma)
        start = journal.start
        if start is None:
            raise ReceiptError("Nejdřív nastavte začátek evidence a počáteční stavy (Nastavení).")
        when: date = rec["datum"]
        if when < start:
            raise ReceiptError(
                f"Účtenka je z doby před začátkem evidence ({start.day}. {start.month}. "
                f"{start.year}); zapište ji v původní evidenci a tady ji smažte."
            )
        if when > today:
            raise ReceiptError("Účtenka má datum v budoucnosti. Zkontrolujte datum v MOJE eet.")
        self._check_lock(year_of(receipt_id) or 0, when.year)
        values: Record = {
            "zpusob_uhrady": method.value,
            "poznamka": c.poznamka.strip(),
            "faktura": "",
            "denik_id": "",
            "datum_uhrady": None,
        }
        invoice = None
        if c.faktura.strip():
            svc = InvoiceService(self.storage, self.firma)
            invoice = svc.get(c.faktura.strip())
            if invoice is None:
                raise ReceiptError("Faktura neexistuje.")
            if invoice["stav"] not in OPEN_STATES:
                raise ReceiptError(f"Faktura {invoice['cislo']} už je uhrazená nebo stornovaná.")
            # The payment belongs to the invoice: its job and customer.
            values.update(
                faktura=invoice["cislo"],
                zakazka_id=invoice["zakazka_id"],
                kontakt_id=invoice["kontakt_id"],
            )
        else:
            job = self.storage.table(ZAKAZKY_SCHEMA).get(c.zakazka_id) if c.zakazka_id else None
            if c.zakazka_id and job is None:
                raise ReceiptError("Zakázka neexistuje.")
            if c.kontakt_id and self.storage.table(KONTAKTY_SCHEMA).get(c.kontakt_id) is None:
                raise ReceiptError("Odběratel neexistuje.")
            kontakt_id = c.kontakt_id
            if job is not None:
                # The job's customer, unless another one was picked by mistake.
                if kontakt_id and job["kontakt_id"] and kontakt_id != job["kontakt_id"]:
                    raise ReceiptError("Zakázka patří jinému odběrateli, než je vybraný.")
                kontakt_id = kontakt_id or job["kontakt_id"]
            values.update(zakazka_id=c.zakazka_id, kontakt_id=kontakt_id)
        if method is ReceiptPayment.CASH:
            if invoice is not None:
                ids = self._pay_invoice_in_cash(rec, invoice["cislo"], journal, today)
            else:
                ids = [self._book(rec, values["zakazka_id"], journal)["id"]]
            values.update(stav=ReceiptState.PAID.value, datum_uhrady=when, denik_id=",".join(ids))
        else:
            values["stav"] = (
                ReceiptState.INVOICE.value if invoice is not None else ReceiptState.WAITING.value
            )
        return self.table(year_of(receipt_id) or 0).update(receipt_id, values)

    def _pay_invoice_in_cash(
        self, rec: Record, cislo: str, journal: Journal, today: date
    ) -> list[str]:
        svc = InvoiceService(self.storage, self.firma)
        before = {r["id"] for r in journal.for_document(cislo)}
        try:
            svc.mark_paid(
                cislo,
                rec["datum"],
                today=today,
                method=PaymentMethod.CASH,
                amount=rec["castka"],
                cislo_dokladu=rec["cislo"],
            )
        except InvoiceError as exc:
            raise ReceiptError(str(exc)) from exc
        return [r["id"] for r in journal.for_document(cislo) if r["id"] not in before]

    def _book(
        self,
        rec: Record,
        zakazka_id: str,
        journal: Journal,
        account: Account = Account.CASH,
        when: date | None = None,
        method: PaymentMethod = PaymentMethod.CASH,
        kod_transakce: str = "",
    ) -> Record:
        pok = f"POK {rec['pok']}" if rec["pok"] else NO_POK
        try:
            return journal.add(
                EntryDraft(
                    datum=when or rec["datum"],
                    ucet=account,
                    smer=Direction.INCOME.value,
                    castka=rec["castka"],
                    kategorie=default_category(Direction.INCOME).column,
                    popis=entry_text(rec),
                    zpusob_uhrady=method,
                    doklad_id=rec["id"],
                    zakazka_id=zakazka_id,
                    poznamka=f"Účtenka {rec['cislo']}, {pok}",
                    kod_transakce=kod_transakce,
                    cislo_dokladu=rec["cislo"],
                    own_number=True,
                )
            )
        except JournalError as exc:
            raise ReceiptError(str(exc)) from exc

    def bank_paired(self, receipt: Record) -> bool:
        ids = {r["id"] for r in self.journal_rows(receipt) if r["ucet"] == Account.BANK}
        return bool(ids) and bool(Journal(self.storage, self.firma).bank_movements_of(ids))

    def reopen(self, receipt_id: str) -> Record:
        """Undo the confirmation: the receipt's cash book rows go, it is checked again."""
        rec = self.require(receipt_id)
        if rec["stav"] == ReceiptState.REVIEW:
            return rec
        if self.bank_paired(rec):
            raise ReceiptError(
                "Úhrada účtenky je spárovaná s platbou v Bance. Nejdřív zrušte spárování v Bance."
            )
        rows = self.journal_rows(rec)
        self._check_lock(year_of(receipt_id) or 0, *{r["datum_uhrady"].year for r in rows})
        journal = Journal(self.storage, self.firma)
        try:
            if rows and rec["faktura"]:
                InvoiceService(self.storage, self.firma).remove_payment(
                    rec["faktura"], [r["id"] for r in rows]
                )
            elif rows:
                journal.remove_for_document(receipt_id, only={r["id"] for r in rows})
        except (InvoiceError, JournalError) as exc:
            raise ReceiptError(str(exc)) from exc
        return self.table(year_of(receipt_id) or 0).update(
            receipt_id,
            {
                "stav": ReceiptState.REVIEW.value,
                "datum_uhrady": None,
                "denik_id": "",
                "faktura": "",
            },
        )

    def delete(self, receipt_id: str) -> None:
        """Remove a receipt still waiting for review (wrong upload, storno handled by hand)."""
        rec = self.require(receipt_id)
        if rec["stav"] != ReceiptState.REVIEW:
            raise ReceiptError("Smazat lze jen účtenku, která čeká na kontrolu.")
        path = self.file_path(rec)
        self.table(year_of(receipt_id) or 0).delete(receipt_id)
        if path is not None:
            path.unlink(missing_ok=True)

    # -- bank ------------------------------------------------------------------------

    def bank_candidates(self, movement_date: date, amount: Decimal) -> list[Record]:
        """Receipts paid by QR or card that an incoming movement can pay."""
        return [
            r
            for r in self.waiting()
            if r["castka"] == amount and 0 <= (movement_date - r["datum"]).days <= BANK_DAYS
        ]

    def pay_from_bank(
        self, receipt_id: str, when: date, amount: Decimal, kod_transakce: str, card: bool
    ) -> list[str]:
        """The incoming bank movement of a QR or card receipt: the income row."""
        year = year_of(receipt_id) or 0
        self.require(receipt_id)
        with file_lock(self.table(year).path.with_name("uctenky-platby")):
            rec = self.require(receipt_id)
            if rec["stav"] != ReceiptState.WAITING:
                raise ReceiptError("Účtenka nečeká na platbu z banky.")
            if rec["castka"] != amount:
                raise ReceiptError("Částka účtenky se liší od platby.")
            row = self._book(
                rec,
                rec["zakazka_id"],
                Journal(self.storage, self.firma),
                account=Account.BANK,
                when=when,
                method=PaymentMethod.CARD if card else PaymentMethod.QR_ON_SITE,
                kod_transakce=kod_transakce,
            )
            self.table(year).update(
                receipt_id,
                {"stav": ReceiptState.PAID.value, "datum_uhrady": when, "denik_id": row["id"]},
            )
        return [row["id"]]

    def unpay_from_bank(self, receipt_id: str) -> Record:
        """The bank match was undone: the income row goes, the receipt waits again."""
        rec = self.require(receipt_id)
        rows = self.journal_rows(rec)
        self._check_lock(*{r["datum_uhrady"].year for r in rows})
        Journal(self.storage, self.firma).remove_for_document(
            receipt_id, only={r["id"] for r in rows}
        )
        return self.table(year_of(receipt_id) or 0).update(
            receipt_id,
            {"stav": ReceiptState.WAITING.value, "datum_uhrady": None, "denik_id": ""},
        )


def intake(
    storage: Storage,
    firma: FirmaConfig,
    data: bytes,
    source: DocSource = DocSource.UPLOAD,
    today: date | None = None,
) -> Intake:
    """One uploaded or e-mailed file: an own EET receipt, else a received document."""
    got = Receipts(storage, firma).take(data, source, today)
    if got is not None:
        return got
    return Intake("doklad", ReceivedDocs(storage, firma).upload(data, source, today=today))


def receipt_view(receipts: Receipts, rec: Record) -> dict[str, Any]:
    """Things the detail page shows besides the record itself."""
    invoice = None
    paid = ZERO
    if rec["faktura"]:
        svc = InvoiceService(receipts.storage, receipts.firma)
        invoice = svc.get(rec["faktura"])
        paid = svc.paid_amount(rec["faktura"]) if invoice is not None else ZERO
    rows = receipts.journal_rows(rec)
    lost = rec["stav"] == ReceiptState.PAID and bool(rec["denik_id"]) and not rows
    return {"invoice": invoice, "invoice_paid": paid, "journal_rows": rows, "lost_payment": lost}


__all__ = [
    "UCTENKY_SCHEMA",
    "Intake",
    "ReceiptConfirmation",
    "ReceiptError",
    "ReceiptPayment",
    "ReceiptState",
    "Receipts",
    "intake",
    "is_receipt_id",
]
