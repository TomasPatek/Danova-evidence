"""Monthly balance check: the bank's balance against bank movements and the cash book.

The bank sends the account balance at the end of each month. Movements in the app start
from the opening bank balance of the records, so at that day they must reach the same
amount; a difference means a notification was missed (or a fee came without one). The
cash book must agree too; a difference there means a double or missing entry. Only the
bank's figure is stored, the app's figures are computed again on each view, so a fixed
entry clears the warning.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from app.banks.model import BalanceNotice, Direction
from app.banks.ucet import account_key
from app.config import FirmaConfig
from app.journal import Account, Journal
from app.storage import Record, Storage
from app.storage.atomic import file_lock
from app.storage.csvformat import Column, ColumnKind, TableSchema

ZUSTATKY_SCHEMA = TableSchema(
    name="zustatky.csv",
    description=(
        "Zůstatky podnikatelského účtu, jak je banka oznámila e-mailem (obvykle ke konci "
        "měsíce). Slouží ke kontrole, že pohyby v bance i peněžní deník dávají stejný "
        "zůstatek; ten se počítá vždy znovu, ukládá se jen údaj banky."
    ),
    columns=(
        Column("id", description="Den zůstatku `RRRR-MM-DD`; jedna zpráva na den."),
        Column("datum", ColumnKind.DATE, "Den, ke kterému (na jeho konci) zůstatek platí."),
        Column("ucet", description="Účet, číslo/kód banky."),
        Column("zustatek", ColumnKind.MONEY, "Zůstatek podle banky (dostupný zůstatek)."),
        Column("prijato", ColumnKind.DATETIME, "Kdy aplikace zprávu zpracovala."),
    ),
)


class BalanceError(ValueError):
    """User-facing error (Czech message)."""


@dataclass(frozen=True)
class BalanceCheck:
    datum: date
    banka: Decimal
    pohyby: Decimal | None  # None: the day is before the start of the records
    denik: Decimal | None

    @property
    def ok(self) -> bool:
        return self.pohyby == self.banka and self.denik == self.banka

    @property
    def verifiable(self) -> bool:
        return self.pohyby is not None and self.denik is not None


class Balances:
    def __init__(self, storage: Storage, firma: FirmaConfig) -> None:
        self.storage = storage
        self.firma = firma
        self.table = storage.table(ZUSTATKY_SCHEMA)

    def record(self, notice: BalanceNotice, now: datetime | None = None) -> Record:
        own = self.firma.banka.ucet
        if not own or account_key(notice.ucet) != account_key(own):
            raise BalanceError(f"Zůstatek se týká jiného účtu ({notice.ucet}) než firemního.")
        key = notice.datum.isoformat()
        values: Record = {
            "id": key,
            "datum": notice.datum,
            "ucet": notice.ucet,
            "zustatek": notice.zustatek,
            "prijato": (now or datetime.now()).replace(microsecond=0),
        }
        with file_lock(self.storage.data_dir / "zustatky"):
            if self.table.get(key) is not None:
                return self.table.update(key, values)
            return self.table.insert(values)

    def _movements(self, day: date, start: date, opening: Decimal) -> Decimal:
        from app.banks.book import BankBook  # the bank book imports the journal too

        total = opening
        for m in BankBook(self.storage, self.firma).all():
            if start <= m["datum"] <= day:
                total += m["castka"] if m["smer"] == Direction.IN else -m["castka"]
        return total

    @staticmethod
    def _journal(journal: Journal, day: date, opening: Decimal) -> Decimal:
        total = opening
        for year in journal.years():
            if year > day.year:
                continue
            for e in journal.entries(year):
                if e["ucet"] == Account.BANK and e["datum_uhrady"] <= day:
                    total += e["castka"] if e["smer"] == Direction.IN else -e["castka"]
        return total

    def check(self, row: Record) -> BalanceCheck:
        day: date = row["datum"]
        journal = Journal(self.storage, self.firma)
        start = journal.start
        if start is None or day < start:
            return BalanceCheck(day, row["zustatek"], None, None)
        opening = journal.opening_config()[1]  # bank balance at the start of the records
        return BalanceCheck(
            day,
            row["zustatek"],
            self._movements(day, start, opening),
            self._journal(journal, day, opening),
        )

    def latest(self) -> BalanceCheck | None:
        rows = self.table.all()
        if not rows:
            return None
        return self.check(max(rows, key=lambda r: r["datum"]))

    def history(self) -> list[BalanceCheck]:
        return [self.check(r) for r in sorted(self.table.all(), key=lambda r: r["datum"])][::-1]
