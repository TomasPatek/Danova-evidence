"""Cash book (peněžní deník) in ``RRRR/denik.csv`` and its ET 328 view.

Each row is one money movement on the cash desk (``hotovost``) or the business bank
account (``banka``), dated by the actual payment, not by the document. ``kategorie`` is
the ET 328 column of the movement: 9-13 for income, 15-23 for expenses, and 6/7 for
transfers between cash and bank (průběžné položky).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from enum import StrEnum
from pathlib import Path

from app.config import FirmaConfig
from app.ingest.files import FileKind, UploadError, detect
from app.jobs import ZAKAZKY_SCHEMA
from app.money import (
    ZERO,
    format_display_amount,
    max_amount_message,
    over_max,
    parse_csv_amount,
    round_money,
    sum_money,
)
from app.storage import Record, Storage
from app.storage.atomic import atomic_write_bytes, file_lock
from app.storage.csvformat import Column, ColumnKind, TableSchema
from app.storage.store import LockedYearError
from app.tax.categories import Direction, categories, category

# Transit columns of ET 328: the counterpart of a transfer between cash and bank.
TRANSIT_INCOME = 6  # průběžné položky - příjmy (paired with a withdrawal from an account)
TRANSIT_EXPENSE = 7  # průběžné položky - výdaje (paired with a deposit to an account)


class Account(StrEnum):
    CASH = "hotovost"
    BANK = "banka"


class PaymentMethod(StrEnum):
    TRANSFER = "převod"
    CASH = "hotovost"
    CARD = "karta"
    QR_ON_SITE = "QR na místě"


DENIK_SCHEMA = TableSchema(
    name="denik.csv",
    per_year=True,
    description=(
        "Peněžní deník roku. Každý řádek je jeden pohyb peněz v pokladně nebo na účtu, "
        "s datem skutečné úhrady. Sloupec `kategorie` je číslo sloupce tiskopisu ET 328."
    ),
    columns=(
        Column("id", description="Neměnný identifikátor `DRRRR-NNNN`."),
        Column("datum_uhrady", ColumnKind.DATE, "Datum skutečné úhrady (ne datum vystavení)."),
        Column(
            "cislo_dokladu",
            description=(
                "Číslo dokladu ve sloupci *b* ET 328: u účtu kód transakce z notifikace banky, "
                "bez něj číslo faktury nebo přijatého dokladu, "
                "u hotovosti příjmový `PPD1/27…` nebo výdajový `VPD1/27…` pokladní doklad "
                "(číslo/dvojčíslí roku), u tržby z účtenky EET v hotovosti číslo účtenky "
                "(`EJ…`), "
                "u bankovního pohybu bez dokladu `B1…`."
            ),
        ),
        Column(
            "doklad_id",
            description="Vazba na vydanou fakturu, přijatý doklad nebo účtenku EET (`U…`).",
        ),
        Column("popis", description="Text zápisu (sloupec *c* ET 328)."),
        Column("smer", description="`příjem` nebo `výdaj` (z pohledu pokladny nebo účtu)."),
        Column("castka", ColumnKind.MONEY, "Částka, vždy kladná."),
        Column("ucet", description="`hotovost` (sloupce 1–3) nebo `banka` (sloupce 4–5)."),
        Column(
            "zpusob_uhrady",
            description="`převod`, `hotovost`, `karta` nebo `QR na místě` (pro případné EET).",
        ),
        Column(
            "kategorie",
            ColumnKind.INT,
            "Sloupec ET 328: příjmy 9–13, výdaje 15–23, převod mezi pokladnou a účtem 6 nebo 7.",
        ),
        Column(
            "danove_uznatelny",
            ColumnKind.BOOL,
            "`ano`, pokud zápis ovlivňuje základ daně (sloupce 9, 10 a 15–19).",
        ),
        Column("zakazka_id", description="Zakázka, ke které zápis patří; prázdné = režie."),
        Column("poznamka", description="Volná poznámka."),
        Column(
            "priloha",
            description=(
                "Fotka nebo sken dokladu k zápisu (hlavně pokladní doklad), "
                "např. `pokladna/D2027-0004.jpg` ve složce roku; jinak prázdné."
            ),
        ),
    ),
)

ATTACHMENT_DIR = "pokladna"
_ENTRY_ID_RE = re.compile(r"^D([0-9]{4})-[0-9]+$")


def attachment_kind(data: bytes) -> FileKind:
    """PDF or a photo (JPEG, PNG), detected from the content; Czech error otherwise."""
    try:
        kind = detect(data)
    except UploadError as exc:
        if not data:
            raise JournalError(str(exc)) from exc
        kind = None
    if kind is None or not (kind.is_pdf or kind.is_image):
        raise JournalError("Přiložte PDF nebo fotku dokladu (JPEG, PNG).")
    return kind


class JournalError(ValueError):
    """User-facing validation error (Czech message)."""


@dataclass
class EntryDraft:
    datum: date
    ucet: Account
    smer: str
    castka: Decimal
    kategorie: int
    popis: str
    zpusob_uhrady: PaymentMethod = PaymentMethod.TRANSFER
    doklad_id: str = ""
    zakazka_id: str = ""
    poznamka: str = ""
    # Bank "Kód transakce" (Air Bank notification); becomes the document number of bank rows.
    kod_transakce: str = ""
    # Number shown in column b instead of ``doklad_id`` (internal number of a received document).
    cislo_dokladu: str = ""
    # ``cislo_dokladu`` is the document's own number also for a cash row (an EET receipt
    # number instead of a PPD voucher); a bank row still prefers the transaction code.
    own_number: bool = False


_TRANSACTION_CODE_RE = re.compile(r"[\w./-]{1,40}")
# Number of a receipt issued in MOJE eet (EET 2.0), e.g. ``EJ100200_00001/2027``.
_RECEIPT_NUMBER_RE = re.compile(r"EJ[0-9]+_[0-9]+/[0-9]{4}")


def is_receipt_number(text: object) -> bool:
    return bool(_RECEIPT_NUMBER_RE.fullmatch(str(text or "")))


@dataclass
class EtRow:
    entry: Record
    columns: dict[int, Decimal]
    cash_balance: Decimal


@dataclass
class EtReport:
    year: int
    opening_cash: Decimal
    opening_bank: Decimal
    rows: list[EtRow] = field(default_factory=list)
    totals: dict[int, Decimal] = field(default_factory=dict)
    month_totals: dict[int, dict[int, Decimal]] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)

    @property
    def closing_cash(self) -> Decimal:
        return self.opening_cash + self.totals[1] - self.totals[2]

    @property
    def closing_bank(self) -> Decimal:
        return self.opening_bank + self.totals[4] - self.totals[5]

    @property
    def checks_ok(self) -> bool:
        t = self.totals
        income_ok = t[8] == sum_money(t[c] for c in range(9, 14))
        expense_ok = t[14] == sum_money(t[c] for c in range(15, 24))
        movements = t[1] - t[2] + t[4] - t[5] + t[6] - t[7]
        # Both halves of every cash <-> bank transfer must be there.
        transit_ok = t[TRANSIT_INCOME] == t[TRANSIT_EXPENSE]
        return income_ok and expense_ok and transit_ok and movements - t[8] + t[14] == ZERO

    @property
    def taxable_income(self) -> Decimal:
        return self.totals[9] + self.totals[10]

    @property
    def deductible_expenses(self) -> Decimal:
        return sum_money(self.totals[c] for c in range(15, 20))

    @property
    def profit(self) -> Decimal:
        return self.taxable_income - self.deductible_expenses


@dataclass(frozen=True)
class CashShortfall:
    """The cash desk would go negative: first day it happens and by how much."""

    datum: date
    chybi: Decimal

    def message(self) -> str:
        d = self.datum
        return (
            f"Pokladna by k {d.day}. {d.month}. {d.year} byla v minusu o "
            f"{format_display_amount(self.chybi)}. Chybí příjem nebo vklad?"
        )


ET_COLUMNS = tuple(range(1, 24))


def _empty_columns() -> dict[int, Decimal]:
    return dict.fromkeys(ET_COLUMNS, ZERO)


def _id_seq(entry_id: str) -> int:
    m = re.match(r"^D[0-9]{4}-([0-9]+)$", entry_id)
    return int(m.group(1)) if m else 0


class Journal:
    def __init__(self, storage: Storage, firma: FirmaConfig) -> None:
        self.storage = storage
        self.firma = firma

    # -- setup -------------------------------------------------------------------

    @property
    def start(self) -> date | None:
        try:
            return date.fromisoformat(self.firma.evidence.zacatek)
        except ValueError:
            return None

    @property
    def ready(self) -> bool:
        return self.start is not None

    def opening_config(self) -> tuple[Decimal, Decimal]:
        ev = self.firma.evidence
        return parse_csv_amount(ev.pocatecni_hotovost), parse_csv_amount(ev.pocatecni_banka)

    # -- reading -----------------------------------------------------------------

    def entries(self, year: int) -> list[Record]:
        rows = self.storage.table(DENIK_SCHEMA, year).all()
        # Within one day income goes first: the order of entry says nothing about the order
        # of payments, and the cash desk must not look negative just because a deposit to the
        # bank was entered before the cash income of the same day.
        rows.sort(
            key=lambda r: (r["datum_uhrady"], r["smer"] != Direction.INCOME, _id_seq(r["id"]))
        )
        return rows

    def for_document(self, doklad_id: str) -> list[Record]:
        out: list[Record] = []
        for year in self.years():
            out.extend(r for r in self.entries(year) if r["doklad_id"] == doklad_id)
        return out

    def years(self) -> list[int]:
        start = self.start
        if start is None:
            return []
        data = self.storage.data_dir
        found = {start.year}
        if data.exists():
            for p in data.iterdir():
                if (
                    p.is_dir()
                    and re.fullmatch(r"[0-9]{4}", p.name)
                    and (p / DENIK_SCHEMA.name).exists()
                ):
                    found.add(int(p.name))
        return sorted(found)

    # -- writing -----------------------------------------------------------------

    def _validate(self, d: EntryDraft) -> None:
        start = self.start
        if start is None:
            raise JournalError("Nejdřív nastavte začátek evidence a počáteční stavy (Nastavení).")
        if d.datum < start:
            raise JournalError(
                f"Evidence v aplikaci začíná {start.day}. {start.month}. {start.year}; "
                "starší pohyby patří do původní evidence."
            )
        if d.castka <= ZERO:
            raise JournalError("Částka musí být kladná.")
        if over_max(d.castka):
            raise JournalError(max_amount_message("Částka"))
        if d.smer not in (Direction.INCOME, Direction.EXPENSE):
            raise JournalError("Směr musí být příjem nebo výdaj.")
        allowed = {c.column for c in categories(Direction(d.smer))}
        allowed.add(TRANSIT_EXPENSE if d.smer == Direction.INCOME else TRANSIT_INCOME)
        if d.kategorie not in allowed:
            raise JournalError(f"Kategorie (sloupec {d.kategorie}) nepatří ke směru „{d.smer}“.")
        if (d.ucet is Account.CASH) != (d.zpusob_uhrady is PaymentMethod.CASH):
            raise JournalError(
                "Pohyb v pokladně musí mít způsob úhrady hotovost "
                "a pohyb na účtu jiný než hotovost."
            )
        if not d.popis.strip():
            raise JournalError("Vyplňte text zápisu.")
        code = d.kod_transakce.strip()
        if code and d.ucet is Account.BANK and not _TRANSACTION_CODE_RE.fullmatch(code):
            raise JournalError(
                "Kód transakce smí obsahovat jen písmena, číslice, / . - _ (do 40 znaků)."
            )

    @staticmethod
    def _number(rows: list[Record], d: EntryDraft) -> str:
        """Cash vouchers ``PPD1/27`` / ``VPD1/27`` per year; bank rows without document ``B1``.

        A cash row of a document with its own number (``own_number``, an EET receipt) keeps
        that number; the PPD/VPD series of the other rows is not affected.
        """
        if d.ucet is Account.CASH and d.own_number and d.cislo_dokladu.strip():
            return d.cislo_dokladu.strip()
        if d.ucet is Account.CASH:
            prefix = "PPD" if d.smer == Direction.INCOME else "VPD"
            suffix = f"/{d.datum.year % 100:02d}"
        elif d.kod_transakce.strip():
            return d.kod_transakce.strip()
        elif d.cislo_dokladu.strip() or d.doklad_id:
            return d.cislo_dokladu.strip() or d.doklad_id
        else:
            prefix, suffix = "B", ""
        pattern = re.compile(rf"{prefix}([0-9]+){re.escape(suffix)}")
        used = [int(m.group(1)) for r in rows if (m := pattern.fullmatch(r["cislo_dokladu"]))]
        return f"{prefix}{max(used, default=0) + 1}{suffix}"

    def _record(self, rows: list[Record], d: EntryDraft, year: int) -> Record:
        transit = d.kategorie in (TRANSIT_INCOME, TRANSIT_EXPENSE)
        # Ids of deleted rows are not reused: a bank movement may still name them.
        used = {r["id"] for r in rows} | self.storage.audit.created_ids(
            f"{year}/{DENIK_SCHEMA.name}"
        )
        return {
            "id": f"D{year}-{max((_id_seq(i) for i in used), default=0) + 1:04d}",
            "datum_uhrady": d.datum,
            "cislo_dokladu": self._number(rows, d),
            "doklad_id": d.doklad_id,
            "popis": d.popis.strip(),
            "smer": d.smer,
            "castka": round_money(d.castka),
            "ucet": d.ucet.value,
            "zpusob_uhrady": d.zpusob_uhrady.value,
            "kategorie": d.kategorie,
            "danove_uznatelny": False if transit else category(d.kategorie).affects_tax_base,
            "zakazka_id": d.zakazka_id,
            "poznamka": d.poznamka.strip(),
            "priloha": "",
        }

    def add(self, d: EntryDraft) -> Record:
        self._validate(d)
        if d.kategorie in (TRANSIT_INCOME, TRANSIT_EXPENSE):
            raise JournalError(
                "Převod mezi pokladnou a účtem zapište přes Převod, ať vzniknou obě strany."
            )
        if d.zakazka_id and self.storage.table(ZAKAZKY_SCHEMA).get(d.zakazka_id) is None:
            raise JournalError("Zakázka neexistuje.")
        year = d.datum.year
        table = self.storage.table(DENIK_SCHEMA, year)
        return table.insert(lambda rows: self._record(rows, d, year))

    def transfer(
        self,
        when: date,
        source: Account,
        target: Account,
        amount: Decimal,
        text: str,
        kod_transakce: str = "",
    ) -> tuple[Record, Record]:
        """Move money between the cash desk and the bank account (two rows, columns 6/7)."""
        if source is target:
            raise JournalError("Převod musí být mezi pokladnou a účtem.")
        out = EntryDraft(
            when,
            source,
            Direction.EXPENSE.value,
            amount,
            TRANSIT_INCOME,
            text,
            PaymentMethod.CASH if source is Account.CASH else PaymentMethod.TRANSFER,
            kod_transakce=kod_transakce,
        )
        inn = EntryDraft(
            when,
            target,
            Direction.INCOME.value,
            amount,
            TRANSIT_EXPENSE,
            text,
            PaymentMethod.CASH if target is Account.CASH else PaymentMethod.TRANSFER,
            kod_transakce=kod_transakce,
        )
        self._validate(out)
        self._validate(inn)
        table = self.storage.table(DENIK_SCHEMA, when.year)
        with file_lock(self.storage.data_dir / str(when.year) / "denik-prevod"):
            first = table.insert(lambda rows: self._record(rows, out, when.year))
            second = table.insert(lambda rows: self._record(rows, inn, when.year))
        return first, second

    def set_number(self, entry_id: str, number: str) -> Record:
        """Replace the document number of a bank row (e.g. with the transaction code)."""
        m = re.match(r"^D([0-9]{4})-[0-9]+$", entry_id)
        if not m or not _TRANSACTION_CODE_RE.fullmatch(number):
            raise JournalError("Neplatný zápis nebo číslo dokladu.")
        return self.storage.table(DENIK_SCHEMA, int(m.group(1))).update(
            entry_id, {"cislo_dokladu": number}
        )

    def set_cash_number(self, entry_id: str, typed: str) -> Record:
        """Correct the number of a cash voucher, e.g. to match the paper ``PPD3/26``.

        Just the sequence number (``3``) is enough; prefix and year are added. The
        automatic numbering continues from the highest number used.
        """
        entry = self.get(entry_id)
        if entry["ucet"] != Account.CASH:
            raise JournalError("Číslo pokladního dokladu jde opravit jen u zápisu v pokladně.")
        if is_receipt_number(entry["cislo_dokladu"]):
            raise JournalError("Zápis z účtenky EET má jako číslo dokladu číslo účtenky.")
        income = entry["smer"] == Direction.INCOME
        prefix = "PPD" if income else "VPD"
        year = entry["datum_uhrady"].year % 100
        text = re.sub(r"\s+", "", typed).upper()
        if text.isascii() and text.isdigit():
            text = f"{prefix}{text}/{year:02d}"
        m = re.fullmatch(r"(PPD|VPD)([1-9][0-9]{0,4})/([0-9]{2})", text)
        if not m:
            raise JournalError(f"Zadejte číslo ve tvaru {prefix}1/{year:02d}.")
        if m.group(1) != prefix:
            raise JournalError(
                "Příjem do pokladny má číslo PPD…" if income else "Výdaj z pokladny má číslo VPD…"
            )
        if int(m.group(3)) != year:
            raise JournalError(f"Na konci čísla musí být dvojčíslí roku úhrady {year:02d}.")
        for row in self.entries(entry["datum_uhrady"].year):
            if row["cislo_dokladu"] == text and row["id"] != entry_id:
                raise JournalError(f"Číslo {text} už má jiný zápis ({row['id']}).")
        if entry["cislo_dokladu"] == text:
            return entry
        return self.storage.table(DENIK_SCHEMA, int(entry_id[1:5])).update(
            entry_id, {"cislo_dokladu": text}
        )

    def transfer_pair(self, entry: Record) -> Record | None:
        """The other half of a cash <-> bank transfer.

        ``transfer`` writes the outgoing half (column 6) and right after it the incoming
        half (column 7), so the pair of column 6 is the next row and the pair of column 7
        the previous one. Two equal transfers on one day are never mixed up this way.
        """
        if entry["kategorie"] not in (TRANSIT_INCOME, TRANSIT_EXPENSE):
            return None
        outgoing = entry["kategorie"] == TRANSIT_INCOME
        want_seq = _id_seq(entry["id"]) + (1 if outgoing else -1)
        want_col = TRANSIT_EXPENSE if outgoing else TRANSIT_INCOME
        year = entry["datum_uhrady"].year
        for row in self.storage.table(DENIK_SCHEMA, year).all():
            if (
                _id_seq(row["id"]) == want_seq
                and row["kategorie"] == want_col
                and row["datum_uhrady"] == entry["datum_uhrady"]
                and row["castka"] == entry["castka"]
                and row["popis"] == entry["popis"]
                and row["ucet"] != entry["ucet"]
            ):
                return row
        return None

    def bank_movements_of(self, entry_ids: set[str]) -> list[tuple[int, Record]]:
        """Matched bank movements that point at any of ``entry_ids``."""
        from app.banks.book import BANKA_SCHEMA, MatchState  # the bank book imports this module

        years = {int(i[1:5]) for i in entry_ids if _ENTRY_ID_RE.match(i)}
        found: list[tuple[int, Record]] = []
        for year in sorted({y + d for y in years for d in (-1, 0, 1)}):
            if not (self.storage.data_dir / str(year) / BANKA_SCHEMA.name).exists():
                continue
            for m in self.storage.table(BANKA_SCHEMA, year).all():
                linked = set(filter(None, m["denik_id"].split(",")))
                if m["stav"] == MatchState.MATCHED and linked & entry_ids:
                    found.append((year, m))
        return found

    def delete(self, entry_id: str) -> None:
        """Remove a row; a transfer loses both halves, a bank movement its pairing."""
        m = re.match(r"^D([0-9]{4})-[0-9]+$", entry_id)
        if not m:
            raise JournalError("Neplatný zápis.")
        table = self.storage.table(DENIK_SCHEMA, int(m.group(1)))
        row = table.get(entry_id)
        if row is None:
            return
        rows = [row]
        pair = self.transfer_pair(row)
        if pair is not None:
            rows.append(pair)
        ids = {r["id"] for r in rows}
        movements = self.bank_movements_of(ids)
        # Check the year lock first, so nothing is half done.
        for year in {int(m.group(1))} | {y for y, _ in movements}:
            if self.storage.is_locked(year):
                raise LockedYearError(year)
        for r in rows:
            table.delete(r["id"])
            path = self.attachment_path(r)
            if path is not None:
                path.unlink(missing_ok=True)
        if movements:
            from app.banks.book import BANKA_SCHEMA, MatchState

            for year, mv in movements:
                self.storage.table(BANKA_SCHEMA, year).update(
                    mv["id"],
                    {
                        "stav": MatchState.OPEN.value,
                        "parovani": "",
                        "denik_id": "",
                        "poznamka": "",
                    },
                )

    def set_job(self, doklad_id: str, zakazka_id: str) -> None:
        """Move the cash book rows of a document to another job."""
        rows = [r for r in self.for_document(doklad_id) if r["zakazka_id"] != zakazka_id]
        for year in {r["datum_uhrady"].year for r in rows}:
            if self.storage.is_locked(year):
                raise LockedYearError(year)
        for r in rows:
            self.storage.table(DENIK_SCHEMA, r["datum_uhrady"].year).update(
                r["id"], {"zakazka_id": zakazka_id}
            )

    # -- attachments (photo of a cash document) ------------------------------------

    def get(self, entry_id: str) -> Record:
        m = _ENTRY_ID_RE.match(entry_id)
        row = self.storage.table(DENIK_SCHEMA, int(m.group(1))).get(entry_id) if m else None
        if row is None:
            raise JournalError("Zápis v deníku neexistuje.")
        return row

    def _attachment_dir(self, entry_id: str) -> Path:
        return self.storage.data_dir / entry_id[1:5] / ATTACHMENT_DIR

    def attachment_path(self, entry: Record) -> Path | None:
        """File attached to ``entry``; never anything outside the year's attachment folder."""
        name = entry.get("priloha") or ""
        if not name or not _ENTRY_ID_RE.match(str(entry.get("id", ""))):
            return None
        base = self._attachment_dir(entry["id"]).resolve()
        path = (base.parent / name).resolve()
        if path.parent != base:
            return None
        return path if path.is_file() else None

    def attach(self, entry_id: str, data: bytes) -> Record:
        """Attach (or replace) the photo or scan of the document of an entry."""
        kind = attachment_kind(data)
        entry = self.get(entry_id)
        old = self.attachment_path(entry)
        name = f"{ATTACHMENT_DIR}/{entry_id}.{kind.ext}"
        table = self.storage.table(DENIK_SCHEMA, int(entry_id[1:5]))
        # The row first: a locked year refuses the change before any file is written.
        record = table.update(entry_id, {"priloha": name})
        target = self._attachment_dir(entry_id) / f"{entry_id}.{kind.ext}"
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_bytes(target, data)
        except OSError:
            table.update(entry_id, {"priloha": entry["priloha"]})
            raise
        if old is not None and old != target.resolve():
            old.unlink(missing_ok=True)
        return record

    def remove_attachment(self, entry_id: str) -> Record:
        entry = self.get(entry_id)
        path = self.attachment_path(entry)
        record = self.storage.table(DENIK_SCHEMA, int(entry_id[1:5])).update(
            entry_id, {"priloha": ""}
        )
        if path is not None:
            path.unlink(missing_ok=True)
        return record

    def remove_for_document(self, doklad_id: str, only: set[str] | None = None) -> None:
        """Remove the rows of a document (or just those in ``only``)."""
        rows = [r for r in self.for_document(doklad_id) if only is None or r["id"] in only]
        for year in {r["datum_uhrady"].year for r in rows}:
            if self.storage.is_locked(year):
                raise LockedYearError(year)
        for r in rows:
            self.delete(r["id"])

    def cash_shortfall(
        self, when: date, amount: Decimal, exclude: set[str] | frozenset[str] = frozenset()
    ) -> CashShortfall | None:
        """Would taking ``amount`` out of the cash desk on ``when`` make its balance negative?

        The outflow is placed after everything else of that day (like a new row) and the
        running balance is followed to the last row of the book, so an expense dated back
        that leaves a later expense uncovered is found too. Rows in ``exclude`` (the ones an
        edit replaces) do not count. Only a warning for the user; nothing is refused.
        """
        start = self.start
        if start is None or when < start or amount <= ZERO:
            return None
        balance, _ = self.opening_config()
        placed = False
        for year in sorted({*self.years(), when.year}):
            for r in self.entries(year):
                day: date = r["datum_uhrady"]
                if not placed and day > when:
                    placed = True
                    balance -= amount
                    if balance < ZERO:
                        return CashShortfall(when, -balance)
                if r["id"] in exclude or r["ucet"] != Account.CASH:
                    continue
                balance += r["castka"] if r["smer"] == Direction.INCOME else -r["castka"]
                if placed and balance < ZERO:
                    return CashShortfall(day, -balance)
        if not placed:
            balance -= amount
            if balance < ZERO:
                return CashShortfall(when, -balance)
        return None

    # -- ET 328 ------------------------------------------------------------------

    def _opening(self, year: int) -> tuple[Decimal, Decimal]:
        """Balances at the start of ``year``: the configured ones carried year by year."""
        cash, bank = self.opening_config()
        start = self.start
        if start is None:
            return cash, bank
        for y in range(start.year, year):  # a loop, not recursion: any distance is fine
            prev = self._report(y, cash, bank)
            cash, bank = prev.closing_cash, prev.closing_bank
        return cash, bank

    def et_report(self, year: int) -> EtReport:
        cash, bank = self._opening(year)
        return self._report(year, cash, bank)

    def _report(self, year: int, cash: Decimal, bank: Decimal) -> EtReport:
        report = EtReport(year=year, opening_cash=cash, opening_bank=bank)
        totals = _empty_columns()
        balance = cash
        negative_on: date | None = None
        for r in self.entries(year):
            cols = _empty_columns()
            amount: Decimal = r["castka"]
            income = r["smer"] == Direction.INCOME
            if r["ucet"] == Account.CASH:
                cols[1 if income else 2] = amount
                balance += amount if income else -amount
                if balance < ZERO and negative_on is None:
                    negative_on = r["datum_uhrady"]
            else:
                cols[4 if income else 5] = amount
            col = r["kategorie"]
            cols[col] = amount
            if col in range(9, 14):
                cols[8] = amount
            elif col in range(15, 24):
                cols[14] = amount
            cols[3] = balance
            report.rows.append(EtRow(entry=r, columns=cols, cash_balance=balance))
            month = report.month_totals.setdefault(r["datum_uhrady"].month, _empty_columns())
            for c in ET_COLUMNS:
                if c != 3:
                    month[c] += cols[c]
                    totals[c] += cols[c]
        totals[3] = balance
        report.totals = totals
        if negative_on is not None:
            report.warnings.append(
                f"Pokladna má od {negative_on.day}. {negative_on.month}. záporný zůstatek. "
                "Chybí příjem do pokladny, nebo je některý zápis špatně."
            )
        return report
