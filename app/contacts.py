"""Contacts (customers and suppliers) stored in ``kontakty.csv``."""

from __future__ import annotations

import re
from enum import StrEnum
from pathlib import Path

from app.storage.csvformat import Column, ColumnKind, TableSchema
from app.storage.table import Record


class ContactType(StrEnum):
    CUSTOMER = "odběratel"
    SUPPLIER = "dodavatel"
    BOTH = "obojí"


KONTAKTY_SCHEMA = TableSchema(
    name="kontakty.csv",
    description="Odběratelé a dodavatelé. Faktury, zakázky a doklady na ně odkazují přes `id`.",
    columns=(
        Column("id", description="Neměnný identifikátor, např. `K0001`."),
        Column("typ", description="`odběratel`, `dodavatel` nebo `obojí`."),
        Column("ico", description="IČO (8 číslic), u soukromé osoby prázdné."),
        Column("dic", description="DIČ, např. `CZ12345678`."),
        Column("nazev", description="Název firmy nebo jméno a příjmení."),
        Column("ulice", description="Ulice a číslo."),
        Column("mesto", description="Obec."),
        Column("psc", description="PSČ."),
        Column("email", description="E-mail pro zasílání faktur."),
        Column("telefon", description="Telefon."),
        Column("poznamka", description="Volná poznámka."),
        Column(
            "ares_aktualizovano",
            ColumnKind.DATE,
            "Kdy byly údaje naposledy načteny z ARES; prázdné, pokud byly zadány ručně.",
        ),
    ),
)


# An audit row touching a contact: ``<cas>;kontakty.csv;K0001;vytvoření;...``.
_AUDIT_CREATE_RE = re.compile(r"^[^;]*;kontakty\.csv;K([0-9]+);")


def _highest_logged_id(audit_path: Path) -> int:
    """Highest contact number ever written to the audit log (deleted contacts included)."""
    try:
        text = audit_path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return 0
    numbers = [int(m.group(1)) for line in text.splitlines() if (m := _AUDIT_CREATE_RE.match(line))]
    return max(numbers, default=0)


def new_contact_id(records: list[Record], audit_path: Path | None = None) -> str:
    """Next free id. Ids of deleted contacts are never handed out again.

    Old documents, templates or e-mails may still reference a deleted id; reusing it would
    silently attach them to an unrelated contact. The audit log remembers every id ever
    created, so it serves as the high-water mark (no extra file, no schema change).
    """
    numbers = [int(r["id"][1:]) for r in records if r["id"][1:].isascii() and r["id"][1:].isdigit()]
    if audit_path is not None:
        numbers.append(_highest_logged_id(audit_path))
    return f"K{max(numbers, default=0) + 1:04d}"


def contact_label(record: Record | None) -> str:
    return record["nazev"] if record else "(neznámý kontakt)"
