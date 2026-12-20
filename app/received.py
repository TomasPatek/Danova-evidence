"""Received documents (přijaté doklady) in ``RRRR/doklady-prijate.csv``.

Flow: upload -> automatic reading -> queue "ke kontrole" -> user confirms (contact,
category, job) -> paid now or later -> expense row in the cash book.
The year folder is the year the document entered the records; the cash book row is
dated by the payment.

One payment can have several documents: a proforma (zálohová faktura) paid by card and
the final tax invoice that deducts it, or an invoice sent twice. A later document with
the same supplier account and variable symbol is linked to the first one
(``navazuje_na``): it only supports the payment, never writes its own expense, and
follows the first document's payment state.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import StrEnum
from pathlib import Path
from typing import Any

from app.ares.ico import normalize_ico, validate_ico
from app.banks.ucet import AccountError, account_key, iban_is_valid, parse_cz_account
from app.config import FirmaConfig
from app.contacts import KONTAKTY_SCHEMA, ContactType, new_contact_id
from app.ingest.files import FileKind, detect
from app.ingest.model import Extraction
from app.ingest.own_invoice import Customer, OwnInvoice, read_own_invoice
from app.ingest.pdftext import extract_text_fields, pdf_text
from app.ingest.pipeline import read_document
from app.ingest.templates import SupplierTemplates
from app.invoices.service import InvoiceDraft, InvoiceError, InvoiceService
from app.jobs import ZAKAZKY_SCHEMA
from app.journal import Account, EntryDraft, Journal, JournalError, PaymentMethod
from app.money import ZERO, max_amount_message, over_max
from app.storage import CsvTable, LockedYearError, Record, Storage
from app.storage.atomic import atomic_write_bytes, file_lock
from app.storage.csvformat import Column, ColumnKind, TableSchema
from app.storage.table import ChangesFactory
from app.tax.categories import EXPENSE_COLUMNS, Direction


class DocState(StrEnum):
    REVIEW = "ke kontrole"
    CONFIRMED = "potvrzen"
    PAID = "uhrazen"


class DocType(StrEnum):
    INVOICE = "faktura"
    RECEIPT = "účtenka"
    OTHER = "jiný"


# A document recognised as the user's own invoice issued elsewhere; it waits in the queue
# until it is taken over into the issued invoices (never confirmed as an expense).
OWN_INVOICE_TYPE = "vydaná faktura"


class DocSource(StrEnum):
    EMAIL = "e-mail"
    PHOTO = "foto"
    UPLOAD = "upload"
    MANUAL = "ručně"


DOKLADY_SCHEMA = TableSchema(
    name="doklady-prijate.csv",
    per_year=True,
    description=(
        "Přijaté doklady (faktury a účtenky od dodavatelů). Soubory leží ve složce "
        "`doklady/` roku a jmenují se podle `id`. Výdaj se do deníku zapíše při úhradě."
    ),
    columns=(
        Column("id", description="Neměnný identifikátor `PDRRRR-NNN`, např. `PD2027-001`."),
        Column(
            "typ",
            description=(
                "`faktura`, `účtenka` nebo `jiný`; `vydaná faktura` = vaše faktura vystavená "
                "jinde (Air Bank), čeká na převzetí do vydaných faktur."
            ),
        ),
        Column("kontakt_id", description="Dodavatel, odkaz na `kontakty.csv` (po potvrzení)."),
        Column("dodavatel_ico", description="IČO dodavatele, jak bylo na dokladu."),
        Column("dodavatel_nazev", description="Název dodavatele, jak byl na dokladu."),
        Column("cislo_dodavatele", description="Číslo dokladu u dodavatele."),
        Column("datum_vystaveni", ColumnKind.DATE, "Datum vystavení."),
        Column("datum_splatnosti", ColumnKind.DATE, "Datum splatnosti."),
        Column(
            "castka", ColumnKind.MONEY, "Celková částka včetně DPH (neplátce DPH ji uplatní celou)."
        ),
        Column("mena", description="Měna, zatím jen `CZK`."),
        Column("vs", description="Variabilní symbol pro úhradu."),
        Column("ucet", description="Účet dodavatele (číslo/kód banky nebo IBAN)."),
        Column("popis", description="Co bylo nakoupeno."),
        Column("kategorie", ColumnKind.INT, "Sloupec výdajů ET 328 (15–23)."),
        Column("zakazka_id", description="Zakázka, na kterou byl nákup; prázdné = režie."),
        Column("soubor", description="Soubor dokladu, cesta v rámci složky roku."),
        Column("zdroj", description="`e-mail`, `foto`, `upload` nebo `ručně`."),
        Column("stav", description="`ke kontrole`, `potvrzen` nebo `uhrazen`."),
        Column("datum_uhrady", ColumnKind.DATE, "Kdy byl doklad zaplacen."),
        Column("zpusob_uhrady", description="`převod`, `hotovost`, `karta` nebo `QR na místě`."),
        Column(
            "navazuje_na",
            description=(
                "Doklad patří ke stejné platbě jako uvedený doklad (stejný účet dodavatele a "
                "VS, např. konečná faktura k zaplacené záloze); výdaj se do deníku zapisuje "
                "jen jednou, u uvedeného dokladu."
            ),
        ),
        Column(
            "samostatny",
            ColumnKind.BOOL,
            "Uživatel potvrdil, že doklad je samostatná platba; automaticky se nepropojí.",
        ),
        Column(
            "nejista_pole",
            description=(
                "Pole, která aplikace přečetla nejistě (oddělená čárkou); po kontrole prázdné."
            ),
        ),
        Column("poznamka", description="Volná poznámka."),
        Column(
            "otisk",
            description=(
                "SHA-256 otisk souboru dokladu, podle kterého se pozná stejný soubor nahraný "
                "znovu. U starších dokladů může být prázdný; aplikace ho pak spočítá ze "
                "souboru, až ho potřebuje."
            ),
        ),
        Column(
            "neni_duplicita",
            ColumnKind.BOOL,
            "Uživatel potvrdil, že doklad není duplicitou dříve nahraného dokladu.",
        ),
        Column(
            "interni_cislo",
            description=(
                "Interní číslo `VRRRR-NNNN` ze souvislé řady roku, např. `V2027-0001`. "
                "Přidělí se při potvrzení dokladu (rok podle složky dokladu) a už se nemění; "
                "doklad, který čeká na kontrolu, ho ještě nemá."
            ),
        ),
    ),
)

EDITABLE = (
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
    "poznamka",
)


class ReceivedError(ValueError):
    """User-facing validation error (Czech message)."""


@dataclass
class Confirmation:
    """Values from the review form, already parsed."""

    typ: str
    dodavatel_ico: str
    dodavatel_nazev: str
    cislo_dodavatele: str
    datum_vystaveni: date | None
    datum_splatnosti: date | None
    castka: Decimal | None
    vs: str
    ucet: str
    popis: str
    kategorie: int
    zakazka_id: str
    zpusob_uhrady: str
    datum_uhrady: date | None
    poznamka: str = ""
    kod_transakce: str = ""
    # The user ticked "Není duplicita" for a document that looks like an earlier one.
    neni_duplicita: bool = False


@dataclass
class Duplicate:
    """An earlier document the checked one may duplicate, and why."""

    doc: Record
    reason: str


def file_hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _doc_number(text: object) -> str:
    """Supplier's document number for comparing: ``FV-2027/1`` and ``fv 20271`` are equal."""
    return re.sub(r"[\W_]+", "", str(text or "")).casefold()


def _same_supplier(a: Record, b: Record) -> bool:
    ico_a, ico_b = str(a.get("dodavatel_ico") or ""), str(b.get("dodavatel_ico") or "")
    if ico_a and ico_b:
        return ico_a.zfill(8) == ico_b.zfill(8)
    if a.get("kontakt_id") and b.get("kontakt_id"):
        return bool(a["kontakt_id"] == b["kontakt_id"])
    name_a = str(a.get("dodavatel_nazev") or "").strip().casefold()
    return bool(name_a) and name_a == str(b.get("dodavatel_nazev") or "").strip().casefold()


# How far apart the issue dates of two documents of one payment may be; keeps a supplier
# that reuses one variable symbol (customer number) from swallowing later purchases.
LINK_DAYS = 120


def _seq(doc_id: str) -> int:
    m = re.match(r"^PD[0-9]{4}-([0-9]+)$", doc_id)
    return int(m.group(1)) if m else 0


def entry_text(popis: str, supplier: str) -> str:
    """Cash book text of a document: what was bought and from whom, the supplier once.

    The suggested description is already "Nákup – <supplier>"; appending the supplier
    again gave "Nákup – Firma – Firma".
    """
    text = popis.strip() or "Nákup"
    supplier = supplier.strip()
    if supplier and supplier.casefold() not in text.casefold():
        text = f"{text} – {supplier}"
    return text[:200]


def _account_ok(text: str) -> bool:
    """A Czech account number or an IBAN, both with a valid checksum."""
    try:
        parse_cz_account(text)
    except AccountError:
        return iban_is_valid(text)
    return True


def year_of(doc_id: str) -> int | None:
    m = re.match(r"^PD([0-9]{4})-[0-9]+$", doc_id)
    return int(m.group(1)) if m else None


_INTERNAL_RE = re.compile(r"V([0-9]{4})-([0-9]{4,})")


def next_internal_number(rows: list[Record], year: int) -> str:
    """Next number of the year's gap-free series of confirmed documents."""
    used = [
        int(m.group(2))
        for r in rows
        if (m := _INTERNAL_RE.fullmatch(str(r.get("interni_cislo") or "")))
        and int(m.group(1)) == year
    ]
    return f"V{year}-{max(used, default=0) + 1:04d}"


def _numbered(values: Record, year: int) -> ChangesFactory:
    """Changes that also give the document its internal number, if it has none yet."""

    def changes(rows: list[Record], current: Record) -> Record:
        if current.get("interni_cislo") or values.get("stav", current["stav"]) == DocState.REVIEW:
            return values
        return {**values, "interni_cislo": next_internal_number(rows, year)}

    return changes


def backfill_internal_numbers(storage: Storage) -> int:
    """Number confirmed documents saved before internal numbers existed (in PD order).

    Runs at start-up. Locked years stay as they are. Returns how many documents got a number.
    """
    done = 0
    data = storage.data_dir
    years = sorted(
        int(p.name)
        for p in (data.iterdir() if data.exists() else [])
        if p.is_dir() and re.fullmatch(r"[0-9]{4}", p.name) and (p / DOKLADY_SCHEMA.name).exists()
    )
    for year in years:
        if storage.is_locked(year):
            continue
        table = storage.table(DOKLADY_SCHEMA, year)
        missing = sorted(
            (r for r in table.all() if not r["interni_cislo"] and r["stav"] != DocState.REVIEW),
            key=lambda r: _seq(r["id"]),
        )
        for rec in missing:
            table.update(rec["id"], _numbered({}, year))
            done += 1
    return done


class ReceivedDocs:
    def __init__(self, storage: Storage, firma: FirmaConfig) -> None:
        self.storage = storage
        self.firma = firma
        self.templates = SupplierTemplates(storage.data_dir)

    def table(self, year: int) -> CsvTable:
        return self.storage.table(DOKLADY_SCHEMA, year)

    # -- reading -------------------------------------------------------------------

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
                and (p / DOKLADY_SCHEMA.name).exists()
            ),
            reverse=True,
        )

    def all(self) -> list[Record]:
        out: list[Record] = []
        for y in self.years():
            out.extend(self.table(y).all())
        return out

    def get(self, doc_id: str) -> Record | None:
        year = year_of(doc_id)
        return self.table(year).get(doc_id) if year else None

    def require(self, doc_id: str) -> Record:
        doc = self.get(doc_id)
        if doc is None:
            raise ReceivedError("Doklad neexistuje.")
        return doc

    def queue(self) -> list[Record]:
        return [d for d in self.all() if d["stav"] == DocState.REVIEW]

    def file_path(self, doc: Record) -> Path | None:
        if not doc["soubor"]:
            return None
        year = year_of(doc["id"])
        path = (self.storage.data_dir / str(year) / doc["soubor"]).resolve()
        base = (self.storage.data_dir / str(year) / "doklady").resolve()
        if base not in path.parents:
            return None  # never serve anything outside the documents folder
        return path if path.is_file() else None

    def children(self, doc_id: str) -> list[Record]:
        """Documents linked to this one (same payment)."""
        return [d for d in self.all() if d["navazuje_na"] == doc_id]

    def for_job(self, job_id: str) -> list[Record]:
        return [d for d in self.all() if d["zakazka_id"] == job_id and d["stav"] != DocState.REVIEW]

    # -- duplicates ----------------------------------------------------------------

    def duplicates(self, doc: Record) -> list[Duplicate]:
        """Earlier documents this one may duplicate: the same file, or the same supplier
        and supplier's document number.

        Only earlier ones (by number), so the original never warns about its copy.
        Documents linked to the same payment are not reported: that is already decided.
        Old records without a stored file hash are hashed on demand, and only when the
        file size matches, so the check stays cheap.
        """
        doc_id = str(doc.get("id") or "")
        own_path = self.file_path(doc) if doc.get("soubor") and doc_id else None
        own_hash = str(doc.get("otisk") or "")
        if not own_hash and own_path is not None:
            own_hash = file_hash(own_path.read_bytes())
        own_size = own_path.stat().st_size if own_path is not None else None
        number = _doc_number(doc.get("cislo_dodavatele"))
        own_invoice = doc.get("typ") == OWN_INVOICE_TYPE
        order = (year_of(doc_id) or 0, _seq(doc_id)) if doc_id else None
        out: list[Duplicate] = []
        for d in self.all():
            if d["id"] == doc_id or d["id"] == doc.get("navazuje_na"):
                continue
            if doc_id and d["navazuje_na"] == doc_id:
                continue
            if order is not None and (year_of(d["id"]) or 0, _seq(d["id"])) >= order:
                continue
            reasons = []
            if own_hash and self._has_hash(d, own_hash, own_size):
                reasons.append("stejný soubor")
            if (
                number
                and not own_invoice
                and d["typ"] != OWN_INVOICE_TYPE
                and _doc_number(d["cislo_dodavatele"]) == number
                and _same_supplier(doc, d)
            ):
                reasons.append("stejný dodavatel a číslo dokladu")
            if reasons:
                out.append(Duplicate(d, " a ".join(reasons)))
        out.sort(key=lambda dup: (year_of(dup.doc["id"]) or 0, _seq(dup.doc["id"])))
        return out

    def _has_hash(self, doc: Record, wanted: str, size: int | None) -> bool:
        if doc["otisk"]:
            return bool(doc["otisk"] == wanted)
        path = self.file_path(doc)
        if path is None or size is None or path.stat().st_size != size:
            return False
        return file_hash(path.read_bytes()) == wanted

    # -- intake --------------------------------------------------------------------

    def _new_record(self, rows: list[Record], year: int, **values: Any) -> Record:
        record: Record = {c: "" for c in DOKLADY_SCHEMA.column_names}
        record.update(
            datum_vystaveni=None,
            datum_splatnosti=None,
            datum_uhrady=None,
            castka=None,
            kategorie=None,
            mena="CZK",
            samostatny=False,
            neni_duplicita=False,
        )
        record.update(values)
        # Numbers of discarded documents are not reused (the audit log remembers them).
        used = {r["id"] for r in rows} | self.storage.audit.created_ids(
            f"{year}/{DOKLADY_SCHEMA.name}"
        )
        record["id"] = f"PD{year}-{max((_seq(i) for i in used), default=0) + 1:03d}"
        return record

    def upload(
        self, data: bytes, source: DocSource = DocSource.UPLOAD, today: date | None = None
    ) -> Record:
        kind = detect(data)
        year = (today or date.today()).year
        ex = read_document(
            data,
            kind,
            self.firma.firma.ico,
            self.firma.banka.ucet,
            self.templates,
            self.storage.table(KONTAKTY_SCHEMA).all(),
            self.storage.table(ZAKAZKY_SCHEMA).all(),
            own_iban=self.firma.banka.iban,
        )
        table = self.table(year)
        values = self._values_from(ex)

        def factory(rows: list[Record]) -> Record:
            rec = self._new_record(rows, year, **values)
            rec["soubor"] = f"doklady/{rec['id']}.{kind.ext}"
            rec["zdroj"] = source.value
            rec["stav"] = DocState.REVIEW.value
            rec["otisk"] = file_hash(data)
            return rec

        record = table.insert(factory)
        atomic_write_bytes(self.storage.data_dir / str(year) / record["soubor"], data)
        if self.duplicates(record):
            # The user decides in the queue (delete it, or confirm it is not a duplicate);
            # it is never linked to the original's payment behind their back.
            return record
        parent = self.payment_root(record)
        if parent is not None:
            record = self.link(record["id"], parent["id"])
        return record

    @staticmethod
    def _values_from(ex: Extraction) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for key in (*EDITABLE, "kontakt_id"):
            if key in ex.values:
                out[key] = ex.values[key]
        if ex.get("uhrazeno_predem") and ex.issue_date:
            out["datum_uhrady"] = ex.issue_date
            ex.uncertain.add("datum_uhrady")
        out["nejista_pole"] = ",".join(sorted(ex.uncertain))
        return out

    def file_kind(self, doc: Record) -> FileKind | None:
        path = self.file_path(doc)
        if path is None:
            return None
        with path.open("rb") as fh:
            head = fh.read(8192)
        try:
            return detect(head if not head.startswith(b"PK") else path.read_bytes())
        except ValueError:
            return None

    # -- confirmation ---------------------------------------------------------------

    def _validate(self, c: Confirmation, today: date) -> list[str]:
        errors = []
        if not c.dodavatel_nazev.strip():
            errors.append("Vyplňte dodavatele.")
        if c.dodavatel_ico and not validate_ico(c.dodavatel_ico):
            errors.append("IČO dodavatele nemá platný kontrolní součet.")
        if c.datum_vystaveni is None:
            errors.append("Vyplňte datum vystavení.")
        elif c.datum_splatnosti is not None and c.datum_splatnosti < c.datum_vystaveni:
            errors.append("Datum splatnosti nesmí být dřív než datum vystavení.")
        vs = c.vs.strip()
        if vs and not re.fullmatch(r"[0-9]{1,10}", vs):
            errors.append("Variabilní symbol může obsahovat jen číslice (nejvýš 10).")
        if c.ucet.strip() and not _account_ok(c.ucet):
            errors.append(
                "Účet dodavatele zadejte ve tvaru [předčíslí-]číslo/kód banky nebo jako IBAN "
                "(se správným kontrolním součtem)."
            )
        if c.castka is None or c.castka <= ZERO:
            errors.append("Částka musí být kladná.")
        elif over_max(c.castka):
            errors.append(max_amount_message("Částka"))
        if c.kategorie not in {cat.column for cat in EXPENSE_COLUMNS}:
            errors.append("Vyberte kategorii výdaje.")
        if c.zpusob_uhrady not in {m.value for m in PaymentMethod}:
            errors.append("Vyberte způsob úhrady.")
        if c.zakazka_id and self.storage.table(ZAKAZKY_SCHEMA).get(c.zakazka_id) is None:
            errors.append("Zakázka neexistuje.")
        if c.datum_uhrady and c.datum_uhrady > today:
            errors.append("Datum úhrady nesmí být v budoucnosti.")
        return errors

    def _contact_for(self, c: Confirmation, linked_id: str = "") -> str:
        """Supplier contact of the document; a new one only when no existing one fits.

        The contact the document is already linked to stays, even when the name printed on
        the document differs (a typo fixed, "s.r.o." added); only another IČO moves the
        document to another supplier. The existing contact is never renamed here.
        """
        contacts = self.storage.table(KONTAKTY_SCHEMA)
        ico = normalize_ico(c.dodavatel_ico) if c.dodavatel_ico else ""
        rows = contacts.all()
        linked = next((r for r in rows if linked_id and r["id"] == linked_id), None)
        match = None
        if ico:
            match = next((r for r in rows if r["ico"] == ico), None)
            if match is None and linked is not None and not linked["ico"]:
                match = linked
        else:
            match = linked or next(
                (r for r in rows if r["nazev"] == c.dodavatel_nazev.strip()), None
            )
        if match is not None:
            if match["typ"] == ContactType.CUSTOMER:
                contacts.update(match["id"], {"typ": ContactType.BOTH.value})
            return str(match["id"])
        new = contacts.insert(
            lambda rows: {
                "id": new_contact_id(rows, self.storage.audit.path),
                "typ": ContactType.SUPPLIER.value,
                "ico": ico,
                "dic": "",
                "nazev": c.dodavatel_nazev.strip(),
                "ulice": "",
                "mesto": "",
                "psc": "",
                "email": "",
                "telefon": "",
                "poznamka": "",
                "ares_aktualizovano": None,
            }
        )
        return str(new["id"])

    def confirm(self, doc_id: str | None, c: Confirmation, today: date | None = None) -> Record:
        """Confirm a queued document, save a manual one (doc_id None) or edit a confirmed one."""
        errors = self._validate(c, today or date.today())
        if errors:
            raise ReceivedError("\n".join(errors))
        duplicates = self._planned_duplicates(doc_id, c)
        if duplicates and not c.neni_duplicita:
            first = duplicates[0]
            raise ReceivedError(
                f"Doklad vypadá jako duplicita dokladu {first.doc['id']} ({first.reason}). "
                "Pokud jde o jiný doklad, zaškrtněte „Není duplicita“; jinak ho smažte."
            )
        target_year = (today or date.today()).year if doc_id is None else (year_of(doc_id) or 0)
        if self.storage.is_locked(target_year):
            raise LockedYearError(target_year)  # before a supplier contact is created
        linked_id = ""
        if doc_id is not None:
            existing = self.require(doc_id)
            if existing["typ"] == OWN_INVOICE_TYPE:
                # Your own invoice is income; it is taken over, never confirmed as an expense.
                raise ReceivedError("Vaši vlastní fakturu nejde potvrdit jako výdaj.")
            linked_id = str(existing["kontakt_id"] or "")
        kontakt_id = self._contact_for(c, linked_id)
        values: Record = {
            "typ": c.typ if c.typ in {t.value for t in DocType} else DocType.OTHER.value,
            "kontakt_id": kontakt_id,
            "dodavatel_ico": normalize_ico(c.dodavatel_ico) if c.dodavatel_ico else "",
            "dodavatel_nazev": c.dodavatel_nazev.strip(),
            "cislo_dodavatele": c.cislo_dodavatele.strip(),
            "datum_vystaveni": c.datum_vystaveni,
            "datum_splatnosti": c.datum_splatnosti,
            "castka": c.castka,
            "vs": c.vs.strip(),
            "ucet": c.ucet.strip(),
            "popis": c.popis.strip(),
            "kategorie": c.kategorie,
            "zakazka_id": c.zakazka_id,
            "zpusob_uhrady": c.zpusob_uhrady,
            "nejista_pole": "",
            "poznamka": c.poznamka.strip(),
            "neni_duplicita": bool(duplicates) and c.neni_duplicita,
            "stav": DocState.CONFIRMED.value,
            "datum_uhrady": None,
        }
        parent = None
        if doc_id is not None:
            current = self.require(doc_id)
            if current["navazuje_na"]:
                parent = self.require(current["navazuje_na"])
            elif current["stav"] == DocState.REVIEW and not self.children(doc_id):
                # VS or account typed in by hand can reveal the first document too.
                parent = self.payment_root({**current, **values})
            if parent is not None:
                values.update(self._mirror(parent), navazuje_na=parent["id"])
        paired: list[tuple[int, Record]] = []
        if doc_id is None:
            year = (today or date.today()).year
            record = self.table(year).insert(
                lambda rows: self._new_record(
                    rows,
                    year,
                    zdroj=DocSource.MANUAL.value,
                    interni_cislo=next_internal_number(rows, year),
                    **values,
                )
            )
        else:
            self.require(doc_id)
            doc_year = year_of(doc_id) or 0
            if self.storage.is_locked(doc_year):
                raise LockedYearError(doc_year)  # before anything is removed
            journal = Journal(self.storage, self.firma)
            old_rows = {r["id"] for r in journal.for_document(doc_id)}
            paired = journal.bank_movements_of(old_rows) if old_rows else []
            # Editing a paid document replaces its cash book row.
            journal.remove_for_document(doc_id)
            record = self.table(doc_year).update(doc_id, _numbered(values, doc_year))
        self.templates.learn(values["dodavatel_ico"], values)
        if parent is not None:
            return record  # the payment belongs to the first document
        if c.datum_uhrady is not None:
            code = c.kod_transakce or next((m["kod_transakce"] for _, m in paired), "")
            record = self.pay(record["id"], c.datum_uhrady, PaymentMethod(c.zpusob_uhrady), code)
        self._repair_bank(record, paired)
        return record

    def _planned_duplicates(self, doc_id: str | None, c: Confirmation) -> list[Duplicate]:
        """Duplicates of the document as it is about to be saved (values from the form)."""
        current = self.require(doc_id) if doc_id is not None else {}
        ico = c.dodavatel_ico.strip()
        planned: Record = {
            **current,
            "typ": c.typ,
            "dodavatel_ico": normalize_ico(ico) if ico and validate_ico(ico) else ico,
            "dodavatel_nazev": c.dodavatel_nazev,
            "cislo_dodavatele": c.cislo_dodavatele,
            # The contact is resolved from IČO or name on saving; compare those instead.
            "kontakt_id": "",
        }
        return self.duplicates(planned)

    def _repair_bank(self, doc: Record, paired: list[tuple[int, Record]]) -> None:
        """After an edit, point the bank movement back at the new cash book row.

        If the document is no longer paid from the account with the same amount, the
        movement stays unmatched and shows up in the bank to be resolved.
        """
        if not paired or doc["stav"] != DocState.PAID:
            return
        from app.banks.book import BANKA_SCHEMA, MatchState  # the bank book imports this module

        rows = [
            r
            for r in Journal(self.storage, self.firma).for_document(doc["id"])
            if r["ucet"] == Account.BANK
        ]
        for year, m in paired:
            row = next((r for r in rows if r["castka"] == m["castka"]), None)
            if row is None:
                continue
            self.storage.table(BANKA_SCHEMA, year).update(
                m["id"],
                {
                    "stav": MatchState.MATCHED.value,
                    "parovani": doc["id"],
                    "denik_id": row["id"],
                    "poznamka": m["poznamka"],
                },
            )

    def pay(
        self, doc_id: str, when: date, method: PaymentMethod, kod_transakce: str = ""
    ) -> Record:
        self.require(doc_id)  # an unknown id fails here, with the usual message
        # One payment at a time: a second one at once would write the expense twice.
        with file_lock(self.table(year_of(doc_id) or 0).path.with_name("platby")):
            return self._pay(doc_id, when, method, kod_transakce)

    def _pay(self, doc_id: str, when: date, method: PaymentMethod, kod_transakce: str) -> Record:
        doc = self.require(doc_id)
        if doc["navazuje_na"]:
            raise ReceivedError(
                f"Doklad patří k platbě dokladu {doc['navazuje_na']}, úhradu zadejte tam."
            )
        if doc["stav"] == DocState.REVIEW:
            raise ReceivedError("Doklad nejdřív zkontrolujte a potvrďte.")
        if doc["stav"] == DocState.PAID:
            raise ReceivedError("Doklad už je uhrazený.")
        journal = Journal(self.storage, self.firma)
        start = journal.start
        if start is not None and when >= start:
            try:
                journal.add(
                    EntryDraft(
                        datum=when,
                        ucet=Account.CASH if method is PaymentMethod.CASH else Account.BANK,
                        smer=Direction.EXPENSE.value,
                        castka=doc["castka"],
                        kategorie=doc["kategorie"],
                        popis=entry_text(doc["popis"], doc["dodavatel_nazev"]),
                        zpusob_uhrady=method,
                        doklad_id=doc_id,
                        zakazka_id=doc["zakazka_id"],
                        kod_transakce=kod_transakce,
                        cislo_dokladu=doc["interni_cislo"],
                    )
                )
            except JournalError as exc:
                raise ReceivedError(str(exc)) from exc
        record = self.table(year_of(doc_id) or 0).update(
            doc_id,
            {"stav": DocState.PAID.value, "datum_uhrady": when, "zpusob_uhrady": method.value},
        )
        self._sync_children(record)
        return record

    def unpay(self, doc_id: str) -> Record:
        doc = self.require(doc_id)
        if doc["navazuje_na"]:
            raise ReceivedError(
                f"Doklad patří k platbě dokladu {doc['navazuje_na']}, úhradu zrušte tam."
            )
        if doc["stav"] != DocState.PAID:
            raise ReceivedError("Doklad není uhrazený.")
        Journal(self.storage, self.firma).remove_for_document(doc_id)
        record = self.table(year_of(doc_id) or 0).update(
            doc_id, {"stav": DocState.CONFIRMED.value, "datum_uhrady": None}
        )
        self._sync_children(record)
        return record

    # -- several documents of one payment --------------------------------------------

    def payment_root(self, doc: Record) -> Record | None:
        """The first document with the same supplier account and variable symbol."""
        vs = str(doc.get("vs") or "").lstrip("0")
        account = account_key(str(doc.get("ucet") or ""))
        if not vs or not account or doc.get("typ") == OWN_INVOICE_TYPE or doc.get("samostatny"):
            return None
        issued = doc.get("datum_vystaveni")
        found: list[Record] = []
        for d in self.all():
            if d["id"] == doc.get("id") or d["navazuje_na"] or d["typ"] == OWN_INVOICE_TYPE:
                continue
            if d["vs"].lstrip("0") != vs or account_key(d["ucet"]) != account:
                continue
            other = d["datum_vystaveni"]
            if issued and other and abs((issued - other).days) > LINK_DAYS:
                continue
            found.append(d)
        found.sort(key=lambda d: (year_of(d["id"]) or 0, _seq(d["id"])))
        return found[0] if found else None

    def link_options(self, doc: Record) -> list[Record]:
        """Documents of the same supplier this one could be linked to."""
        if doc["navazuje_na"] or doc["typ"] == OWN_INVOICE_TYPE or self.children(doc["id"]):
            return []
        ico, kontakt = doc["dodavatel_ico"], doc["kontakt_id"]
        return [
            d
            for d in self.all()
            if d["id"] != doc["id"]
            and not d["navazuje_na"]
            and d["typ"] != OWN_INVOICE_TYPE
            and ((ico and d["dodavatel_ico"] == ico) or (kontakt and d["kontakt_id"] == kontakt))
        ]

    @staticmethod
    def _mirror(parent: Record) -> Record:
        """Payment state a linked document takes over from the first document."""
        paid = parent["stav"] == DocState.PAID
        return {
            "stav": DocState.PAID.value if paid else DocState.CONFIRMED.value,
            "datum_uhrady": parent["datum_uhrady"] if paid else None,
            "zpusob_uhrady": parent["zpusob_uhrady"],
        }

    def _sync_children(self, parent: Record) -> None:
        for child in self.children(parent["id"]):
            self.table(year_of(child["id"]) or 0).update(child["id"], self._mirror(parent))

    def _bank_paired(self, doc_id: str) -> bool:
        from app.banks.book import BankBook  # the bank book imports this module

        return any(m["parovani"] == doc_id for m in BankBook(self.storage, self.firma).all())

    def link(self, doc_id: str, parent_id: str) -> Record:
        """Make ``doc_id`` a further document of the payment of ``parent_id``.

        Its own cash book row (a double expense) is removed; it takes over the supplier,
        category and job where it has none and follows the first document's payment.
        """
        doc = self.require(doc_id)
        parent = self.require(parent_id)
        if parent["navazuje_na"]:
            parent = self.require(parent["navazuje_na"])
        if parent["id"] == doc_id:
            raise ReceivedError("Doklad nemůže navazovat sám na sebe.")
        if OWN_INVOICE_TYPE in (doc["typ"], parent["typ"]):
            raise ReceivedError("Vaše vlastní faktury se s přijatými doklady nepropojují.")
        if self._bank_paired(doc_id):
            raise ReceivedError(
                "Doklad je spárovaný s pohybem v bance. Nejdřív zrušte spárování v Bance, "
                "nebo propojte opačně (tento doklad jako první)."
            )
        if self.storage.is_locked(year_of(doc_id) or 0):
            raise LockedYearError(year_of(doc_id) or 0)  # before the cash book row is removed
        Journal(self.storage, self.firma).remove_for_document(doc_id)
        values: Record = {"navazuje_na": parent["id"], "samostatny": False, **self._mirror(parent)}
        for key in ("kontakt_id", "kategorie", "zakazka_id", "dodavatel_nazev"):
            if not doc[key] and parent[key]:
                values[key] = parent[key]
        if doc["stav"] == DocState.REVIEW:
            values["nejista_pole"] = ""
        record = self.table(year_of(doc_id) or 0).update(
            doc_id, _numbered(values, year_of(doc_id) or 0)
        )
        for child in self.children(doc_id):  # keep one level: re-point its own followers
            self.table(year_of(child["id"]) or 0).update(
                child["id"], {"navazuje_na": parent["id"], **self._mirror(parent)}
            )
        return record

    def unlink(self, doc_id: str, standalone: bool = True) -> Record:
        """Not the same payment after all: back to the queue as a standalone document.

        ``standalone`` remembers the user's decision, so it is not linked again.
        """
        doc = self.require(doc_id)
        if not doc["navazuje_na"]:
            raise ReceivedError("Doklad na žádný jiný nenavazuje.")
        return self.table(year_of(doc_id) or 0).update(
            doc_id,
            {
                "navazuje_na": "",
                "samostatny": standalone,
                "stav": DocState.REVIEW.value,
                "datum_uhrady": None,
            },
        )

    def own_invoice(self, doc: Record) -> OwnInvoice | None:
        """Details of a queued own invoice, read again from its file."""
        path = self.file_path(doc)
        if doc["typ"] != OWN_INVOICE_TYPE or path is None:
            return None
        data = path.read_bytes()
        ex = Extraction()
        extract_text_fields(pdf_text(data), ex, self.firma.firma.ico, self.firma.banka.ucet)
        return read_own_invoice(data, ex, self.firma.firma.ico)

    def take_over(
        self,
        doc_id: str,
        cislo: str,
        customer: Customer,
        draft: InvoiceDraft,
        vs: str = "",
        source: str = "Air Bank",
        paid: tuple[date, PaymentMethod] | None = None,
    ) -> Record:
        """Move a queued own invoice into the issued invoices and drop it from the queue.

        ``paid`` (date, method) records the payment the invoice says already arrived.
        """
        doc = self.require(doc_id)
        path = self.file_path(doc)
        if doc["typ"] != OWN_INVOICE_TYPE or doc["stav"] != DocState.REVIEW or path is None:
            raise ReceivedError("Tento doklad nejde převzít jako vydanou fakturu.")
        # Both writes must be possible before anything is created (invoice, PDF, contact).
        for year in (year_of(doc_id) or 0, draft.datum_vystaveni.year):
            if self.storage.is_locked(year):
                raise LockedYearError(year)
        draft.kontakt_id = draft.kontakt_id or self._customer_for(customer)
        try:
            record = InvoiceService(self.storage, self.firma).import_external(
                cislo.strip(), draft, path.read_bytes(), source, vs.strip()
            )
        except InvoiceError as exc:
            raise ReceivedError(str(exc)) from exc
        self.discard(doc_id)
        if paid is not None:
            try:
                record = InvoiceService(self.storage, self.firma).mark_paid(
                    record["cislo"], paid[0], method=paid[1]
                )
            except InvoiceError as exc:
                raise ReceivedError(
                    f"Faktura {record['cislo']} je převzatá, ale úhradu nešlo zapsat: {exc} "
                    "Zapište ji v detailu faktury."
                ) from exc
        return record

    def _customer_for(self, c: Customer) -> str:
        if not c.nazev.strip():
            raise ReceivedError("Vyberte nebo vyplňte odběratele.")
        if c.ico and not validate_ico(c.ico):
            raise ReceivedError("IČO odběratele nemá platný kontrolní součet.")
        contacts = self.storage.table(KONTAKTY_SCHEMA)
        ico = normalize_ico(c.ico) if c.ico else ""
        for row in contacts.all():
            if (ico and row["ico"] == ico) or (not ico and row["nazev"] == c.nazev.strip()):
                return str(row["id"])
        new = contacts.insert(
            lambda rows: {
                "id": new_contact_id(rows, self.storage.audit.path),
                "typ": ContactType.CUSTOMER.value,
                "ico": ico,
                "dic": "",
                "nazev": c.nazev.strip(),
                "ulice": c.ulice.strip(),
                "mesto": c.mesto.strip(),
                "psc": c.psc.strip(),
                "email": "",
                "telefon": "",
                "poznamka": "",
                "ares_aktualizovano": None,
            }
        )
        return str(new["id"])

    def backfill_internal_numbers(self) -> int:
        return backfill_internal_numbers(self.storage)

    def discard(self, doc_id: str) -> None:
        """Remove a document that is still waiting for review (wrong upload, duplicate)."""
        doc = self.require(doc_id)
        if doc["stav"] != DocState.REVIEW:
            raise ReceivedError("Smazat lze jen doklad, který čeká na kontrolu.")
        if doc["interni_cislo"]:
            raise ReceivedError(
                f"Doklad už má interní číslo {doc['interni_cislo']} a řada musí zůstat bez "
                "mezer, proto ho smazat nejde. Opravte ho a potvrďte."
            )
        for child in self.children(doc_id):
            self.unlink(child["id"], standalone=False)
        path = self.file_path(doc)
        self.table(year_of(doc_id) or 0).delete(doc_id)
        if path is not None:
            path.unlink(missing_ok=True)
