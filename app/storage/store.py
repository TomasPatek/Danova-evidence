"""Entry point to the data directory: hands out tables wired to the audit log."""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path

from app.storage.atomic import atomic_write_text
from app.storage.audit import AuditAction, AuditLog
from app.storage.csvformat import TableSchema
from app.storage.table import CsvTable

_YEAR_RE = re.compile(r"^[0-9]{4}$")
# Years the app keeps records for; anything else is a typo or a crafted id.
MIN_YEAR = 1900
MAX_YEAR = 2100


class InvalidYearError(ValueError):
    """A year outside the records (e.g. from a mistyped id); shown as "not found"."""

    def __init__(self, year: object) -> None:
        super().__init__(f"neplatný rok: {year}")


def valid_year(year: object) -> bool:
    text = str(year)
    return bool(_YEAR_RE.match(text)) and text.isascii() and MIN_YEAR <= int(text) <= MAX_YEAR


LOCK_MARKER = ".uzamceno"

# In a locked year these columns may still change: an invoice, a document or an EET
# receipt from that year can be paid (or sent) later. Everything else in the year is read-only.
LOCK_EXEMPT: dict[str, frozenset[str]] = {
    "faktury-vydane.csv": frozenset({"stav", "datum_uhrady", "datum_odeslani"}),
    "doklady-prijate.csv": frozenset({"stav", "datum_uhrady", "zpusob_uhrady"}),
    # A QR or card receipt from the end of a year is paid (matched in the bank) next year.
    "uctenky.csv": frozenset({"stav", "datum_uhrady", "denik_id"}),
}


class LockedYearError(Exception):
    """Write into a locked year (message is Czech)."""

    def __init__(self, year: int) -> None:
        super().__init__(
            f"Rok {year} je uzamčený a jeho záznamy nejde měnit. "
            "Odemknout ho můžete v Nastavení → Uzamčení roku."
        )
        self.year = year


class Storage:
    def __init__(self, data_dir: Path) -> None:
        self.data_dir = data_dir
        self.audit = AuditLog(data_dir / "audit.csv")
        self._tables: dict[str, CsvTable] = {}

    def table(self, schema: TableSchema, year: int | None = None) -> CsvTable:
        """Global table (``kontakty.csv``) or per-year one (``2026/denik.csv``)."""
        guard = None
        if year is not None:
            if not valid_year(year):
                raise InvalidYearError(year)
            rel = f"{year}/{schema.name}"
            guard = self._guard(int(year), LOCK_EXEMPT.get(schema.name, frozenset()))
        else:
            rel = schema.name
        if rel not in self._tables:
            self._tables[rel] = CsvTable(self.data_dir / rel, schema, self.audit, rel, guard)
        return self._tables[rel]

    def _guard(self, year: int, exempt: frozenset[str]):  # type: ignore[no-untyped-def]
        def check(operation: str, columns: set[str] | None) -> None:
            if not self.is_locked(year):
                return
            if operation == "update" and columns is not None and columns <= exempt:
                return
            raise LockedYearError(year)

        return check

    # -- year lock -------------------------------------------------------------------

    def is_locked(self, year: int) -> bool:
        return (self.data_dir / str(year) / LOCK_MARKER).exists()

    def locked_years(self) -> list[int]:
        if not self.data_dir.exists():
            return []
        return sorted(
            int(p.name)
            for p in self.data_dir.iterdir()
            if p.is_dir() and _YEAR_RE.match(p.name) and (p / LOCK_MARKER).exists()
        )

    def lockable_years(self, start: date | None, today: date | None = None) -> list[int]:
        """Years that may be locked: those with records, or from the start of the cash book.

        Never a future year; anything else would only create an empty year folder.
        """
        this_year = (today or date.today()).year
        years = {
            int(p.name)
            for p in (self.data_dir.iterdir() if self.data_dir.exists() else ())
            if p.is_dir() and _YEAR_RE.match(p.name) and any(p.glob("*.csv"))
        }
        if start is not None:
            years |= set(range(start.year, this_year + 1))
        return sorted(y for y in years if valid_year(y) and y <= this_year)

    def set_locked(self, year: int, locked: bool) -> None:
        marker = self.data_dir / str(year) / LOCK_MARKER
        if marker.exists() == locked:
            return
        if locked:
            atomic_write_text(marker, f"Rok {year} je uzamčený proti změnám.\n")
        else:
            marker.unlink()
        before, after = ("ne", "ano") if locked else ("ano", "ne")
        self.audit.record_change(
            f"{year}/", "rok", AuditAction.UPDATE, {"uzamceno": before}, {"uzamceno": after}
        )

    def ensure_layout(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
