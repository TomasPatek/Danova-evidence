"""Monthly balance check: bank's balance against bank movements and the cash book."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from app.banks.balance import BalanceError, Balances
from app.banks.book import BankBook
from app.banks.model import BalanceNotice, BankMovement, Direction
from app.config import FirmaConfig
from app.journal import Account, EntryDraft, Journal, PaymentMethod
from app.storage import Storage

D = Decimal
OWN = "1000000005/3030"


@pytest.fixture
def firma() -> FirmaConfig:
    cfg = FirmaConfig()
    cfg.firma.ico = "99999994"
    cfg.banka.ucet = OWN
    cfg.evidence.zacatek = "2026-10-01"
    cfg.evidence.pocatecni_banka = "1000,00"
    return cfg


@pytest.fixture
def storage(tmp_path: Path) -> Storage:
    return Storage(tmp_path / "data")


def notice(day: date = date(2026, 10, 31), amount: str = "1500.00") -> BalanceNotice:
    return BalanceNotice(datum=day, ucet=OWN, zustatek=D(amount))


def deposit(storage: Storage, firma: FirmaConfig, day: date, code: str) -> None:
    """A movement and its cash book row, as matching would create them."""
    BankBook(storage, firma).import_movement(
        BankMovement(day, Direction.IN, D("500.00"), OWN, code, popis="Vklad")
    )
    Journal(storage, firma).add(
        EntryDraft(
            datum=day,
            ucet=Account.BANK,
            smer="příjem",
            castka=D("500.00"),
            kategorie=12,
            popis="Vklad",
            zpusob_uhrady=PaymentMethod.TRANSFER,
        )
    )


def test_balance_agrees(storage: Storage, firma: FirmaConfig) -> None:
    deposit(storage, firma, date(2026, 10, 5), "1")
    deposit(storage, firma, date(2026, 11, 2), "2")  # after the day: not counted
    balances = Balances(storage, firma)
    balances.record(notice(), now=datetime(2026, 11, 1, 0, 10))
    check = balances.latest()
    assert check is not None and check.verifiable and check.ok
    assert (check.banka, check.pohyby, check.denik) == (D("1500.00"),) * 3


def test_double_journal_entry_is_reported_and_clears_when_fixed(
    storage: Storage, firma: FirmaConfig
) -> None:
    deposit(storage, firma, date(2026, 10, 5), "1")
    journal = Journal(storage, firma)
    extra = journal.add(
        EntryDraft(
            datum=date(2026, 10, 6),
            ucet=Account.BANK,
            smer="výdaj",
            castka=D("200.00"),
            kategorie=15,
            popis="Stejný nákup podruhé",
            zpusob_uhrady=PaymentMethod.CARD,
        )
    )
    balances = Balances(storage, firma)
    balances.record(notice())
    check = balances.latest()
    assert check is not None and not check.ok
    assert (check.pohyby, check.denik) == (D("1500.00"), D("1300.00"))
    journal.delete(extra["id"])
    assert balances.latest().ok  # type: ignore[union-attr]


def test_missing_movement_is_reported(storage: Storage, firma: FirmaConfig) -> None:
    balances = Balances(storage, firma)
    balances.record(notice())
    check = balances.latest()
    assert check is not None and check.pohyby == D("1000.00") and not check.ok


def test_before_start_cannot_be_verified(storage: Storage, firma: FirmaConfig) -> None:
    balances = Balances(storage, firma)
    balances.record(notice(date(2026, 9, 30)))
    check = balances.latest()
    assert check is not None and not check.verifiable


def test_same_day_is_replaced_and_latest_wins(storage: Storage, firma: FirmaConfig) -> None:
    balances = Balances(storage, firma)
    balances.record(notice(amount="1.00"))
    balances.record(notice(amount="1000.00"))
    balances.record(notice(date(2026, 11, 30), "1000.00"))
    assert len(balances.table.all()) == 2
    assert [c.datum for c in balances.history()] == [date(2026, 11, 30), date(2026, 10, 31)]
    assert balances.latest().ok  # type: ignore[union-attr]


def test_other_account_is_refused(storage: Storage, firma: FirmaConfig) -> None:
    with pytest.raises(BalanceError, match="jiného účtu"):
        Balances(storage, firma).record(
            BalanceNotice(date(2026, 10, 31), "2000000018/3030", D("1.00"))
        )
