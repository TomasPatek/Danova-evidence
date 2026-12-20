"""Annual overview: tax base, depreciation, receivables, payables, job profitability."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from app.assets import AssetBook, AssetDraft, AssetError
from app.config import FirmaConfig
from app.contacts import KONTAKTY_SCHEMA
from app.invoices.service import DraftLine, InvoiceDraft, InvoiceService
from app.jobs import ZAKAZKY_SCHEMA
from app.journal import Account, EntryDraft, Journal, PaymentMethod
from app.received import Confirmation, ReceivedDocs
from app.storage import Storage
from app.tax.annual import annual_report, to_markdown

D = Decimal


@pytest.fixture
def firma() -> FirmaConfig:
    cfg = FirmaConfig()
    cfg.firma.nazev, cfg.firma.ico = "Jana Vzorová", "99999994"
    cfg.evidence.zacatek = "2027-01-01"
    cfg.evidence.pocatecni_hotovost = "1000,00"
    cfg.evidence.pocatecni_banka = "20000,00"
    return cfg


@pytest.fixture
def storage(tmp_path: Path) -> Storage:
    s = Storage(tmp_path / "data")
    s.table(KONTAKTY_SCHEMA).insert(
        {
            "id": "K0001",
            "typ": "odběratel",
            "ico": "",
            "dic": "",
            "nazev": "Petr Zákazník",
            "ulice": "",
            "mesto": "",
            "psc": "",
            "email": "",
            "telefon": "",
            "poznamka": "",
            "ares_aktualizovano": None,
        }
    )
    s.table(ZAKAZKY_SCHEMA).insert(
        {
            "id": "Z2027-001",
            "kontakt_id": "K0001",
            "nazev": "Oprava střechy",
            "adresa_realizace": "",
            "stav": "rozpracováno",
            "datum_zalozeni": date(2027, 1, 2),
            "datum_dokonceni": None,
            "poznamka": "",
            "stav_prace": "",
        }
    )
    return s


def test_annual_report(storage: Storage, firma: FirmaConfig) -> None:
    svc = InvoiceService(storage, firma)
    paid = svc.issue(
        InvoiceDraft(
            "K0001",
            date(2027, 3, 1),
            date(2027, 3, 15),
            [DraftLine("Práce", D("1"), "ks", D("50000"))],
            "Z2027-001",
        )
    )
    svc.mark_paid(paid["cislo"], date(2027, 3, 10), today=date(2027, 12, 31))
    open_inv = svc.issue(
        InvoiceDraft(
            "K0001",
            date(2027, 12, 20),
            date(2028, 1, 5),
            [DraftLine("Práce", D("1"), "ks", D("8000"))],
        )
    )
    docs = ReceivedDocs(storage, firma)
    docs.confirm(
        None,
        Confirmation(
            typ="faktura",
            dodavatel_ico="",
            dodavatel_nazev="Díly s.r.o.",
            cislo_dodavatele="1",
            datum_vystaveni=date(2027, 3, 2),
            datum_splatnosti=None,
            castka=D("12000"),
            vs="",
            ucet="",
            popis="Krytina",
            kategorie=15,
            zakazka_id="Z2027-001",
            zpusob_uhrady="převod",
            datum_uhrady=date(2027, 3, 3),
        ),
        today=date(2027, 12, 31),
    )
    docs.confirm(
        None,
        Confirmation(
            typ="faktura",
            dodavatel_ico="",
            dodavatel_nazev="Telefon a.s.",
            cislo_dodavatele="2",
            datum_vystaveni=date(2027, 12, 28),
            datum_splatnosti=date(2028, 1, 10),
            castka=D("500"),
            vs="",
            ucet="",
            popis="Telefon",
            kategorie=19,
            zakazka_id="",
            zpusob_uhrady="převod",
            datum_uhrady=None,
        ),
        today=date(2027, 12, 31),
    )
    Journal(storage, firma).add(
        EntryDraft(
            date(2027, 6, 1),
            Account.BANK,
            "výdaj",
            D("3000"),
            21,
            "Záloha OSVČ",
            PaymentMethod.TRANSFER,
        )
    )
    AssetBook(storage).add(AssetDraft("Dodávka", date(2027, 4, 1), D("300000"), 2, "rovnoměrný"))

    r = annual_report(storage, firma, 2027)
    assert r.income == D("50000.00")
    assert r.expenses == D("12000.00")
    assert r.depreciation == D("33000.00")  # 300 000 × 11 %
    assert r.tax_base == D("5000.00")  # 50 000 − 12 000 − 33 000
    assert r.not_affecting_expenses == D("3000.00")
    assert r.closing_bank == D("20000") + D("50000") - D("12000") - D("3000")
    assert [i["cislo"] for i in r.receivables] == [open_inv["cislo"]]
    assert [d["dodavatel_nazev"] for d in r.payables] == ["Telefon a.s."]
    (job,) = r.jobs
    assert (job["id"], job["prijmy"], job["naklady"], job["rozdil"]) == (
        "Z2027-001",
        D("50000.00"),
        D("12000.00"),
        D("38000.00"),
    )
    assert r.vz_social == D("2750.00")  # 55 % of 5 000
    assert r.vz_health == D("2500.00")  # 50 % of 5 000
    md = to_markdown(r, firma)
    assert "# Roční přehled 2027" in md
    assert "| Dílčí základ daně (§ 7) | 5 000,00 Kč |" in md
    assert "Dodávka" in md and open_inv["cislo"] in md


def test_loss_has_no_negative_assessment_base(storage: Storage, firma: FirmaConfig) -> None:
    Journal(storage, firma).add(
        EntryDraft(
            date(2027, 2, 1), Account.BANK, "výdaj", D("1000"), 19, "Nájem", PaymentMethod.TRANSFER
        )
    )
    r = annual_report(storage, firma, 2027)
    assert r.tax_base == D("-1000.00")
    assert r.vz_social == 0 and r.vz_health == 0


def test_sold_asset_remaining_value_is_expense(storage: Storage, firma: FirmaConfig) -> None:
    book = AssetBook(storage)
    a = book.add(AssetDraft("Bagr", date(2026, 3, 1), D("100000"), 1, "rovnoměrný"))
    book.dispose(a["id"], date(2027, 5, 1), "prodej")
    r = annual_report(storage, firma, 2027)
    # 2026: 20 000; 2027: half of 40 000 = 20 000; remaining 60 000 is an expense.
    assert r.depreciation == D("20000.00")
    assert r.remaining_value == D("60000.00")
    assert r.tax_base == -D("80000.00")
    assert "Zůstatková cena" in to_markdown(r, firma)


def test_gifted_asset_remaining_value_is_not_expense(storage: Storage, firma: FirmaConfig) -> None:
    book = AssetBook(storage)
    a = book.add(AssetDraft("Bagr", date(2026, 3, 1), D("100000"), 1, "rovnoměrný"))
    book.dispose(a["id"], date(2027, 5, 1), "jiný")
    assert annual_report(storage, firma, 2027).remaining_value == D("0.00")


def test_locked_year_depreciation_cannot_change(storage: Storage, firma: FirmaConfig) -> None:
    book = AssetBook(storage)
    a = book.add(AssetDraft("Bagr", date(2026, 3, 1), D("100000"), 1, "rovnoměrný"))
    storage.set_locked(2026, True)
    with pytest.raises(AssetError, match="uzamčeného roku 2026"):
        book.toggle_interruption(a["id"], 2026)
    with pytest.raises(AssetError, match="2026"):
        book.update(a["id"], AssetDraft("Bagr", date(2026, 3, 1), D("120000"), 1, "rovnoměrný"))
    with pytest.raises(AssetError, match="2026"):
        book.add(AssetDraft("Valník", date(2026, 6, 1), D("90000"), 1, "rovnoměrný"))
    # Later years are still open.
    book.toggle_interruption(a["id"], 2027)
    book.dispose(a["id"], date(2028, 2, 1), "likvidace")
    book.update(a["id"], AssetDraft("Bagr CAT", date(2026, 3, 1), D("100000"), 1, "rovnoměrný"))


def test_year_end_receivables_and_payables(storage: Storage, firma: FirmaConfig) -> None:
    svc = InvoiceService(storage, firma)
    inv = svc.issue(
        InvoiceDraft(
            "K0001",
            date(2027, 11, 1),
            date(2027, 11, 15),
            [DraftLine("Práce", D("1"), "ks", D("5000"))],
        )
    )
    svc.mark_paid(inv["cislo"], date(2027, 11, 20), today=date(2027, 12, 31), amount=D("2000"))
    svc.mark_paid(inv["cislo"], date(2028, 1, 5), today=date(2028, 1, 5), amount=D("1000"))
    docs = ReceivedDocs(storage, firma)
    base = dict(
        typ="faktura",
        dodavatel_ico="",
        dodavatel_nazev="Díly s.r.o.",
        datum_splatnosti=None,
        castka=D("700"),
        vs="555",
        ucet="3000000004/0800",
        popis="Záloha",
        kategorie=15,
        zakazka_id="",
        zpusob_uhrady="převod",
        datum_uhrady=None,
    )
    first = docs.confirm(
        None,
        Confirmation(cislo_dodavatele="Z1", datum_vystaveni=date(2027, 12, 1), **base),  # type: ignore[arg-type]
        today=date(2027, 12, 31),
    )
    second = docs.confirm(
        None,
        Confirmation(cislo_dodavatele="F1", datum_vystaveni=date(2027, 12, 5), **base),  # type: ignore[arg-type]
        today=date(2027, 12, 31),
    )
    docs.link(second["id"], first["id"])
    r = annual_report(storage, firma, 2027)
    (rec,) = r.receivables
    assert rec["zbyva"] == D("3000.00")  # payment from January does not count
    assert [d["id"] for d in r.payables] == [first["id"]]


def test_asset_document_must_exist_and_price_is_capped(storage: Storage) -> None:
    book = AssetBook(storage)
    with pytest.raises(AssetError, match="PD2027-999 v přijatých dokladech není"):
        book.add(AssetDraft("Bagr", date(2027, 3, 1), D("100000"), 1, "rovnoměrný", "PD2027-999"))
    with pytest.raises(AssetError, match="nejvyšší povolená částka"):
        book.add(AssetDraft("Bagr", date(2027, 3, 1), D("100000000"), 1, "rovnoměrný"))
