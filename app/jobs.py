"""Jobs (zakázky) stored in ``zakazky.csv``.

A job has two kinds of state:

* the work state (``stav_prace``) the user sets by hand: poptávka, rozpracováno, dokončeno;
* the overall state (``stav``) shown in lists. Without an active invoice it equals the work
  state; with invoices it is vyfakturováno, or uhrazeno once every active invoice is paid.

Invoices therefore only ever change ``stav``: adding or removing one never loses what the
user set, and the billing states cannot be set by hand.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from enum import StrEnum

from app.invoices.schemas import InvoiceState
from app.storage.csvformat import Column, ColumnKind, TableSchema
from app.storage.table import CsvTable, Record


class JobState(StrEnum):
    INQUIRY = "poptávka"
    IN_PROGRESS = "rozpracováno"
    DONE = "dokončeno"
    INVOICED = "vyfakturováno"
    PAID = "uhrazeno"


# Set by the user; the billing states come from the invoices.
WORK_STATES = (JobState.INQUIRY, JobState.IN_PROGRESS, JobState.DONE)
BILLING_STATES = (JobState.INVOICED, JobState.PAID)
# Work on these jobs is still going on (dashboard "Rozběhnuté").
RUNNING_STATES = (JobState.INQUIRY, JobState.IN_PROGRESS)


ZAKAZKY_SCHEMA = TableSchema(
    name="zakazky.csv",
    description="Zakázky. Faktury, doklady a platby se k nim připojují přes `zakazka_id`.",
    columns=(
        Column("id", description="Neměnný identifikátor `ZRRRR-NNN`, např. `Z2026-001`."),
        Column("kontakt_id", description="Zákazník, odkaz na `kontakty.csv`."),
        Column("nazev", description="Krátký název zakázky."),
        Column("adresa_realizace", description="Kde se zakázka provádí."),
        Column(
            "stav",
            description=(
                "Celkový stav: `poptávka`, `rozpracováno`, `dokončeno`, `vyfakturováno` nebo "
                "`uhrazeno`. Bez nestornované faktury je stejný jako `stav_prace`; s fakturou "
                "ho aplikace nastaví na `vyfakturováno`, a když jsou všechny nestornované "
                "faktury zaplacené, na `uhrazeno`."
            ),
        ),
        Column("datum_zalozeni", ColumnKind.DATE, "Kdy byla zakázka založena."),
        Column("datum_dokonceni", ColumnKind.DATE, "Kdy byla dokončena; prázdné, dokud běží."),
        Column("poznamka", description="Volná poznámka."),
        Column(
            "stav_prace",
            description=(
                "Stav práce, jak ho nastavil uživatel: `poptávka`, `rozpracováno` nebo "
                "`dokončeno`. Faktury ho nemění. Prázdné u zakázek ze starších verzí: "
                "pak platí `stav`, a pokud je to `vyfakturováno` nebo `uhrazeno`, "
                "bere se zakázka jako `dokončeno`."
            ),
        ),
    ),
)

_JOB_ID_RE = re.compile(r"^Z([0-9]{4})-([0-9]{3,})$")
_WORK_VALUES = {s.value for s in WORK_STATES}


def new_job_id(records: list[Record], year: int) -> str:
    seqs = []
    for r in records:
        m = _JOB_ID_RE.match(r["id"])
        if m and int(m.group(1)) == year:
            seqs.append(int(m.group(2)))
    return f"Z{year}-{max(seqs, default=0) + 1:03d}"


def work_state(job: Record) -> JobState:
    """The state the user set by hand (also for rows written before it was stored)."""
    for value in (job.get("stav_prace"), job.get("stav")):
        if value in _WORK_VALUES:
            return JobState(value)
    # An older row that was already billed: the work on it was done.
    return JobState.DONE


def billing_state(invoices: Iterable[Record]) -> JobState | None:
    """Vyfakturováno or uhrazeno from the job's invoices; None without an active invoice."""
    active = [i for i in invoices if i["stav"] != InvoiceState.CANCELLED]
    if not active:
        return None
    if all(i["stav"] == InvoiceState.PAID for i in active):
        return JobState.PAID
    return JobState.INVOICED


def job_state(job: Record, invoices: Iterable[Record]) -> JobState:
    return billing_state(invoices) or work_state(job)


def is_running(job: Record) -> bool:
    """Work not finished yet, whatever the invoices (a deposit does not end the job)."""
    return work_state(job) in RUNNING_STATES


def refresh_job_state(table: CsvTable, job_id: str, invoices: Iterable[Record]) -> Record | None:
    """Recompute ``stav`` of the job from its invoices; ``stav_prace`` stays as it is.

    ``invoices`` are the job's invoices. An older row gets its work state written down
    on the way, so a later change of the invoices cannot lose it.
    """
    job = table.get(job_id)
    if job is None:
        return None
    work = work_state(job)
    changes: Record = {"stav": job_state(job, invoices).value}
    if job.get("stav_prace") != work.value:
        changes["stav_prace"] = work.value
    return table.update(job_id, changes)
