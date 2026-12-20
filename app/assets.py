"""Tangible assets (``majetek.csv``) and their tax depreciation."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import StrEnum

from app.money import ZERO, max_amount_message, over_max, sum_money
from app.storage import CsvTable, Record, Storage
from app.storage.csvformat import Column, ColumnKind, TableSchema
from app.tax.depreciation import (
    GROUPS,
    THRESHOLD,
    DepreciationError,
    Method,
    YearRow,
    schedule,
)

MAJETEK_SCHEMA = TableSchema(
    name="majetek.csv",
    description=(
        "Karty hmotného majetku nad 80 000 Kč. Odpisy se počítají podle odpisové skupiny "
        "a způsobu a do základu daně se připočítávají v ročním přehledu."
    ),
    columns=(
        Column("id", description="Neměnný identifikátor `M0001`."),
        Column("nazev", description="Název majetku."),
        Column("datum_porizeni", ColumnKind.DATE, "Datum pořízení a uvedení do užívání."),
        Column("vstupni_cena", ColumnKind.MONEY, "Vstupní cena včetně DPH (neplátce)."),
        Column("odpisova_skupina", ColumnKind.INT, "Odpisová skupina 1–6 (§ 30 ZDP)."),
        Column("zpusob_odpisu", description="`rovnoměrný` (§ 31) nebo `zrychlený` (§ 32)."),
        Column(
            "datum_vyrazeni", ColumnKind.DATE, "Datum vyřazení (prodej, likvidace); jinak prázdné."
        ),
        Column(
            "zpusob_vyrazeni",
            description=(
                "`prodej` nebo `likvidace`: zůstatková cena je v roce vyřazení výdajem "
                "(§ 24 odst. 2 písm. b) ZDP); `jiný` (dar, škoda, osobní spotřeba): "
                "zůstatková cena se automaticky neuplatní. Prázdné u nevyřazeného majetku "
                "(u staršího záznamu s datem vyřazení se bere jako `jiný`)."
            ),
        ),
        Column("doklad_id", description="Přijatý doklad o pořízení, např. `PD2027-005`."),
        Column("preruseno", description="Roky, ve kterých se neodpisuje, oddělené čárkou."),
        Column("poznamka", description="Volná poznámka."),
    ),
)


class AssetError(ValueError):
    """User-facing validation error (Czech message)."""


class Disposal(StrEnum):
    SALE = "prodej"
    SCRAP = "likvidace"
    OTHER = "jiný"


# Disposals after which the remaining tax value is an expense (§ 24 odst. 2 písm. b) ZDP).
DEDUCTIBLE_DISPOSALS = (Disposal.SALE, Disposal.SCRAP)


@dataclass
class AssetDraft:
    nazev: str
    datum_porizeni: date
    vstupni_cena: Decimal
    odpisova_skupina: int
    zpusob_odpisu: str
    doklad_id: str = ""
    poznamka: str = ""


def interrupted_years(asset: Record) -> set[int]:
    return {int(y) for y in re.findall(r"[0-9]{4}", asset.get("preruseno") or "")}


def asset_schedule(asset: Record) -> list[YearRow]:
    disposal = asset["datum_vyrazeni"].year if asset["datum_vyrazeni"] else None
    return schedule(
        asset["vstupni_cena"],
        asset["odpisova_skupina"],
        Method(asset["zpusob_odpisu"]),
        asset["datum_porizeni"].year,
        interrupted=interrupted_years(asset),
        disposal_year=disposal,
    )


def remaining_value_at_disposal(asset: Record) -> Decimal:
    """Tax value left when the asset was disposed of (after the half-year depreciation)."""
    disposal = asset["datum_vyrazeni"]
    if disposal is None:
        return ZERO
    left: Decimal = asset["vstupni_cena"]
    for row in asset_schedule(asset):
        if row.rok <= disposal.year:
            left = row.zustatkova_cena
    return left


def disposal_expense(asset: Record, year: int) -> Decimal:
    """Remaining value claimed as an expense in ``year`` (sale or scrapping only)."""
    disposal = asset["datum_vyrazeni"]
    if disposal is None or disposal.year != year:
        return ZERO
    if asset.get("zpusob_vyrazeni") not in DEDUCTIBLE_DISPOSALS:
        return ZERO
    return remaining_value_at_disposal(asset)


def _tax_effect(asset: Record | None) -> dict[int, Decimal]:
    """What an asset puts into the tax base, year by year (depreciation + disposal)."""
    if asset is None:
        return {}
    try:
        rows = asset_schedule(asset)
    except DepreciationError:
        return {}
    out = {r.rok: r.odpis for r in rows}
    disposal = asset["datum_vyrazeni"]
    if disposal is not None:
        out[disposal.year] = out.get(disposal.year, ZERO) + disposal_expense(asset, disposal.year)
    return out


class AssetBook:
    def __init__(self, storage: Storage) -> None:
        self.storage = storage
        self.table: CsvTable = storage.table(MAJETEK_SCHEMA)

    def _guard(self, before: Record | None, after: Record) -> None:
        """A change must not alter depreciation of a locked (filed) year."""
        old, new = _tax_effect(before), _tax_effect(after)
        changed = sorted(y for y in set(old) | set(new) if old.get(y, ZERO) != new.get(y, ZERO))
        locked = [y for y in changed if self.storage.is_locked(y)]
        if locked:
            raise AssetError(
                f"Změna by upravila odpisy uzamčeného roku {locked[0]}. "
                "Odemkněte rok v Nastavení, nebo změnu nedělejte."
            )

    def _write(self, before: Record, changes: Record) -> Record:
        self._guard(before, {**before, **changes})
        return self.table.update(before["id"], changes)

    def all(self) -> list[Record]:
        rows = self.table.all()
        rows.sort(key=lambda r: r["id"])
        return rows

    def get(self, asset_id: str) -> Record:
        rec = self.table.get(asset_id)
        if rec is None:
            raise AssetError("Majetek neexistuje.")
        return rec

    def _values(self, d: AssetDraft) -> Record:
        errors = []
        if not d.nazev.strip():
            errors.append("Vyplňte název majetku.")
        if over_max(d.vstupni_cena):
            errors.append(max_amount_message("Vstupní cena"))
        if d.doklad_id.strip() and not self._document_exists(d.doklad_id.strip()):
            errors.append(f"Doklad {d.doklad_id.strip()} v přijatých dokladech není.")
        if d.vstupni_cena <= THRESHOLD:
            errors.append(
                "Evidují se jen věci se vstupní cenou nad 80 000 Kč; levnější jsou výdaj."
            )
        if d.odpisova_skupina not in GROUPS:
            errors.append("Vyberte odpisovou skupinu 1 až 6.")
        if d.zpusob_odpisu not in {m.value for m in Method}:
            errors.append("Vyberte způsob odpisování.")
        if errors:
            raise AssetError("\n".join(errors))
        return {
            "nazev": d.nazev.strip(),
            "datum_porizeni": d.datum_porizeni,
            "vstupni_cena": d.vstupni_cena,
            "odpisova_skupina": d.odpisova_skupina,
            "zpusob_odpisu": d.zpusob_odpisu,
            "doklad_id": d.doklad_id.strip(),
            "poznamka": d.poznamka.strip(),
        }

    def _document_exists(self, doc_id: str) -> bool:
        from app.received import DOKLADY_SCHEMA, year_of  # the received docs import far more

        year = year_of(doc_id)
        if year is None or not (self.storage.data_dir / str(year) / DOKLADY_SCHEMA.name).exists():
            return False
        return self.storage.table(DOKLADY_SCHEMA, year).get(doc_id) is not None

    def add(self, d: AssetDraft) -> Record:
        values = self._values(d)
        self._guard(
            None, {"datum_vyrazeni": None, "preruseno": "", "zpusob_vyrazeni": "", **values}
        )

        def factory(rows: list[Record]) -> Record:
            numbers = [r["id"][1:] for r in rows]
            seq = max((int(n) for n in numbers if n.isascii() and n.isdigit()), default=0) + 1
            return {
                "id": f"M{seq:04d}",
                "datum_vyrazeni": None,
                "zpusob_vyrazeni": "",
                "preruseno": "",
                **values,
            }

        return self.table.insert(factory)

    def update(self, asset_id: str, d: AssetDraft) -> Record:
        return self._write(self.get(asset_id), self._values(d))

    def dispose(self, asset_id: str, when: date | None, how: str = "") -> Record:
        asset = self.get(asset_id)
        if when is not None and when < asset["datum_porizeni"]:
            raise AssetError("Datum vyřazení nesmí být před pořízením.")
        if when is None:
            how = ""
        elif how not in {d.value for d in Disposal}:
            raise AssetError("Vyberte, jak byl majetek vyřazen (prodej, likvidace, jinak).")
        return self._write(asset, {"datum_vyrazeni": when, "zpusob_vyrazeni": how})

    def toggle_interruption(self, asset_id: str, year: int) -> Record:
        asset = self.get(asset_id)
        years = interrupted_years(asset)
        years.symmetric_difference_update({year})
        return self._write(asset, {"preruseno": ",".join(str(y) for y in sorted(years))})

    def depreciation(self, year: int) -> list[tuple[Record, Decimal]]:
        """Depreciation of every asset in ``year`` (zero rows left out)."""
        out = []
        for asset in self.all():
            try:
                rows = asset_schedule(asset)
            except DepreciationError:
                continue
            amount = next((r.odpis for r in rows if r.rok == year), ZERO)
            if amount:
                out.append((asset, amount))
        return out

    def total_depreciation(self, year: int) -> Decimal:
        return sum_money(amount for _, amount in self.depreciation(year))

    def disposals(self, year: int) -> list[tuple[Record, Decimal]]:
        """Assets disposed of in ``year`` with the remaining value claimed as an expense."""
        out = []
        for asset in self.all():
            disposal = asset["datum_vyrazeni"]
            if disposal is None or disposal.year != year:
                continue
            try:
                out.append((asset, disposal_expense(asset, year)))
            except DepreciationError:
                continue
        return out
