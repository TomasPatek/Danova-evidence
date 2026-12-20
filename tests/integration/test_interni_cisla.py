"""Confirmed received documents from older versions get internal numbers at start-up."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from app.config import Settings
from app.main import create_app
from app.received import DOKLADY_SCHEMA
from app.storage import Storage


def _doc(doc_id: str, stav: str) -> dict[str, object]:
    record: dict[str, object] = {c.name: "" for c in DOKLADY_SCHEMA.columns}
    record.update(
        id=doc_id,
        typ="účtenka",
        datum_vystaveni=date(2026, 10, 5),
        castka=Decimal("100.00"),
        mena="CZK",
        kategorie=15,
        stav=stav,
        samostatny=False,
        neni_duplicita=False,
        datum_uhrady=None,
        datum_splatnosti=None,
    )
    return record


def test_startup_numbers_old_confirmed_documents(settings: Settings) -> None:
    table = Storage(settings.data_dir).table(DOKLADY_SCHEMA, 2026)
    for doc_id, stav in [
        ("PD2026-002", "potvrzen"),
        ("PD2026-001", "uhrazen"),
        ("PD2026-003", "ke kontrole"),
    ]:
        table.insert(_doc(doc_id, stav))

    create_app(settings)

    numbers = {
        r["id"]: r["interni_cislo"]
        for r in Storage(settings.data_dir).table(DOKLADY_SCHEMA, 2026).all()
    }
    assert numbers == {"PD2026-001": "V2026-0001", "PD2026-002": "V2026-0002", "PD2026-003": ""}
