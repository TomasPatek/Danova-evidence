"""Bank movements: import, duplicates, automatic and suggested matching, booking."""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from app.banks.book import BankBook, BankError, MatchState
from app.banks.model import BankMovement, Direction, Source
from app.config import FirmaConfig
from app.contacts import KONTAKTY_SCHEMA
from app.invoices.service import DraftLine, InvoiceDraft, InvoiceService
from app.jobs import ZAKAZKY_SCHEMA
from app.journal import Journal, PaymentMethod
from app.received import Confirmation, ReceivedDocs, ReceivedError
from app.storage import Storage

D = Decimal
OWN = "1000000005/3030"


@pytest.fixture
def firma() -> FirmaConfig:
    cfg = FirmaConfig()
    cfg.firma.ico = "99999994"
    cfg.banka.ucet = OWN
    cfg.evidence.zacatek = "2026-01-01"
    cfg.evidence.pocatecni_banka = "10000,00"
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
            "id": "Z2026-001",
            "kontakt_id": "K0001",
            "nazev": "Oprava",
            "adresa_realizace": "",
            "stav": "rozpracováno",
            "datum_zalozeni": date(2026, 1, 2),
            "datum_dokonceni": None,
            "poznamka": "",
            "stav_prace": "",
        }
    )
    return s


@pytest.fixture
def book(storage: Storage, firma: FirmaConfig) -> BankBook:
    return BankBook(storage, firma)


def invoice(storage: Storage, firma: FirmaConfig, amount: str = "4100", job: str = "") -> str:
    svc = InvoiceService(storage, firma)
    draft = InvoiceDraft(
        "K0001",
        date(2026, 10, 1),
        date(2026, 10, 15),
        [DraftLine("Práce", D("1"), "ks", D(amount))],
        job,
    )
    return str(svc.issue(draft)["cislo"])


def movement(**kw: object) -> BankMovement:
    base = BankMovement(
        datum=date(2026, 10, 10),
        smer=Direction.IN,
        castka=D("4100.00"),
        ucet=OWN,
        kod_transakce="900000000004",
        protiucet="4000000009/2010",
        vs="20260001",
    )
    return replace(base, **kw)  # type: ignore[arg-type]


def test_import_and_duplicate_notification(book: BankBook) -> None:
    rec, created = book.import_movement(movement())
    assert created and rec["id"] == "BP2026-0001" and rec["stav"] == "nespárováno"
    again, created = book.import_movement(movement())
    assert not created and again["id"] == rec["id"]
    assert len(book.all()) == 1


def test_statement_completes_notification(book: BankBook) -> None:
    book.import_movement(movement(zprava="", ks=""))
    merged, created = book.import_movement(
        movement(zdroj=Source.STATEMENT, ks="0308", zprava="Faktura")
    )
    assert not created
    assert merged["zdroj"] == "notifikace, výpis"
    assert (merged["ks"], merged["zprava"]) == ("0308", "Faktura")


def test_other_account_is_refused(book: BankBook) -> None:
    with pytest.raises(BankError, match="jinému účtu"):
        book.import_movement(movement(ucet="2000000018/3030"))


def test_vs_and_amount_match_automatically(
    book: BankBook, storage: Storage, firma: FirmaConfig
) -> None:
    cislo = invoice(storage, firma, job="Z2026-001")
    rec, _ = book.import_movement(movement(vs=cislo))
    done = book.auto_match(rec)
    assert done["stav"] == "spárováno" and done["parovani"] == cislo
    inv = InvoiceService(storage, firma).get(cislo)
    assert (
        inv is not None and inv["stav"] == "uhrazena" and inv["datum_uhrady"] == date(2026, 10, 10)
    )
    (row,) = Journal(storage, firma).for_document(cislo)
    assert row["cislo_dokladu"] == "900000000004" and row["castka"] == D("4100.00")
    assert done["denik_id"] == row["id"]
    assert storage.table(ZAKAZKY_SCHEMA).get("Z2026-001")["stav"] == "uhrazeno"  # type: ignore[index]


def test_partial_payment_is_only_suggested(
    book: BankBook, storage: Storage, firma: FirmaConfig
) -> None:
    cislo = invoice(storage, firma)
    rec, _ = book.import_movement(movement(vs=cislo, castka=D("1000.00")))
    assert book.auto_match(rec)["stav"] == "nespárováno"
    (cand,) = book.candidates(rec)
    assert cand.target == cislo and not cand.exact and "částečná úhrada" in cand.note
    book.match(rec["id"], "faktura", cislo)
    svc = InvoiceService(storage, firma)
    assert svc.get(cislo)["stav"] == "vystavena"  # type: ignore[index]
    assert svc.remaining(svc.get(cislo)) == D("3100.00")  # type: ignore[arg-type]
    # The rest arrives later and matches automatically (VS and remaining amount).
    rest, _ = book.import_movement(
        movement(vs=cislo, castka=D("3100.00"), kod_transakce="900000000005")
    )
    assert book.auto_match(rest)["stav"] == "spárováno"
    assert svc.get(cislo)["stav"] == "uhrazena"  # type: ignore[index]


def test_overpayment_is_suggested(book: BankBook, storage: Storage, firma: FirmaConfig) -> None:
    cislo = invoice(storage, firma)
    rec, _ = book.import_movement(movement(vs=cislo, castka=D("4200.00")))
    (cand,) = book.candidates(rec)
    assert "přeplatek 100,00" in cand.note
    book.match(rec["id"], "faktura", cislo)
    assert Journal(storage, firma).for_document(cislo)[0]["castka"] == D("4200.00")


def test_amount_only_is_suggestion(book: BankBook, storage: Storage, firma: FirmaConfig) -> None:
    invoice(storage, firma)
    rec, _ = book.import_movement(movement(vs=""))
    (cand,) = book.candidates(rec)
    assert not cand.exact and cand.note == "sedí jen částka"
    assert book.auto_match(rec)["stav"] == "nespárováno"


def test_two_exact_candidates_are_not_matched(
    book: BankBook, storage: Storage, firma: FirmaConfig
) -> None:
    a = invoice(storage, firma)
    invoice(storage, firma)
    rec, _ = book.import_movement(movement(vs=a.lstrip("0")))
    # Only one invoice has this VS, so it is matched; amount-only one stays a suggestion.
    assert book.auto_match(rec)["parovani"] == a


def confirm_doc(storage: Storage, firma: FirmaConfig, **kw: object) -> str:
    docs = ReceivedDocs(storage, firma)
    base: dict[str, object] = dict(
        typ="faktura",
        dodavatel_ico="",
        dodavatel_nazev="Díly Vzor s.r.o.",
        cislo_dodavatele="1",
        datum_vystaveni=date(2026, 9, 20),
        datum_splatnosti=None,
        castka=D("1815.00"),
        vs="2027000123",
        ucet="3000000004/0800",
        popis="Díly",
        kategorie=15,
        zakazka_id="",
        zpusob_uhrady="převod",
        datum_uhrady=None,
    )
    base.update(kw)
    return str(docs.confirm(None, Confirmation(**base), today=date(2026, 12, 31))["id"])  # type: ignore[arg-type]


def test_outgoing_payment_pays_document(
    book: BankBook, storage: Storage, firma: FirmaConfig
) -> None:
    doc_id = confirm_doc(storage, firma)
    rec, _ = book.import_movement(
        movement(
            smer=Direction.OUT,
            castka=D("1815.00"),
            vs="2027000123",
            protiucet="3000000004/0800",
            kod_transakce="900000000001",
        )
    )
    done = book.auto_match(rec)
    assert done["parovani"] == doc_id
    (row,) = Journal(storage, firma).for_document(doc_id)
    assert (row["smer"], row["cislo_dokladu"], row["kategorie"]) == ("výdaj", "900000000001", 15)
    assert ReceivedDocs(storage, firma).get(doc_id)["stav"] == "uhrazen"  # type: ignore[index]
    book.unmatch(done["id"])
    assert ReceivedDocs(storage, firma).get(doc_id)["stav"] == "potvrzen"  # type: ignore[index]
    assert Journal(storage, firma).for_document(doc_id) == []


def test_account_and_amount_without_vs_is_suggestion(
    book: BankBook, storage: Storage, firma: FirmaConfig
) -> None:
    doc_id = confirm_doc(storage, firma, vs="")
    rec, _ = book.import_movement(
        movement(smer=Direction.OUT, castka=D("1815.00"), vs="", protiucet="3000000004/0800")
    )
    (cand,) = book.candidates(rec)
    assert cand.target == doc_id and not cand.exact and cand.note == "sedí účet a částka"


def test_card_payment_attaches_code_to_paid_document(
    book: BankBook, storage: Storage, firma: FirmaConfig
) -> None:
    doc_id = confirm_doc(
        storage,
        firma,
        castka=D("249.00"),
        vs="",
        zpusob_uhrady="karta",
        datum_uhrady=date(2026, 10, 10),
    )
    journal = Journal(storage, firma)
    number = ReceivedDocs(storage, firma).require(doc_id)["interni_cislo"]
    assert number.startswith("V2026-")
    assert journal.for_document(doc_id)[0]["cislo_dokladu"] == number
    rec, _ = book.import_movement(
        movement(
            smer=Direction.OUT,
            castka=D("249.00"),
            vs="",
            protiucet="",
            popis="Platba Cvakem",
            datum=date(2026, 10, 12),
            kod_transakce="900000000002",
        )
    )
    (cand,) = book.candidates(rec)
    assert cand.attach_code
    book.match(rec["id"], "doklad", doc_id)
    (row,) = journal.for_document(doc_id)
    assert row["cislo_dokladu"] == "900000000002"
    book.unmatch(rec["id"])
    assert journal.for_document(doc_id)[0]["cislo_dokladu"] == number
    assert ReceivedDocs(storage, firma).get(doc_id)["stav"] == "uhrazen"  # type: ignore[index]


def test_card_payment_with_code_already_typed_in_matches_automatically(
    book: BankBook, storage: Storage, firma: FirmaConfig
) -> None:
    # The supplier's account and VS have nothing to do with a card payment.
    doc_id = confirm_doc(
        storage,
        firma,
        castka=D("1374.00"),
        zpusob_uhrady="karta",
        datum_uhrady=date(2026, 11, 15),
        kod_transakce="29569590083",
    )
    journal = Journal(storage, firma)
    assert journal.for_document(doc_id)[0]["cislo_dokladu"] == "29569590083"
    rec, _ = book.import_movement(
        movement(
            smer=Direction.OUT,
            castka=D("1374.00"),
            vs="",
            protiucet="",
            popis="Platba kartou (nezaúčtováno) v rpishop.cz, Roudne, 000",
            datum=date(2026, 11, 15),
            kod_transakce="29569590083",
        )
    )
    (cand,) = book.candidates(rec)
    assert cand.exact and cand.attach_code
    matched = book.auto_match(rec)
    assert matched["stav"] == MatchState.MATCHED and matched["parovani"] == doc_id
    (row,) = journal.for_document(doc_id)
    assert matched["denik_id"] == row["id"] and row["cislo_dokladu"] == "29569590083"
    # Undoing the match leaves the document and its cash book row alone.
    book.unmatch(rec["id"])
    (row,) = journal.for_document(doc_id)
    assert row["cislo_dokladu"] == "29569590083"
    assert ReceivedDocs(storage, firma).get(doc_id)["stav"] == "uhrazen"  # type: ignore[index]


def test_same_code_but_different_amount_is_only_suggested(
    book: BankBook, storage: Storage, firma: FirmaConfig
) -> None:
    doc_id = confirm_doc(
        storage,
        firma,
        castka=D("1300.00"),
        zpusob_uhrady="karta",
        datum_uhrady=date(2026, 11, 15),
        kod_transakce="29569590083",
    )
    rec, _ = book.import_movement(
        movement(
            smer=Direction.OUT,
            castka=D("1374.00"),
            vs="",
            protiucet="",
            datum=date(2026, 11, 15),
            kod_transakce="29569590083",
        )
    )
    (cand,) = book.candidates(rec)
    assert cand.target == doc_id and not cand.exact
    assert book.auto_match(rec)["stav"] == MatchState.OPEN


def test_book_other_and_transfer(book: BankBook, storage: Storage, firma: FirmaConfig) -> None:
    fee, _ = book.import_movement(
        movement(smer=Direction.OUT, castka=D("2900.00"), vs="", kod_transakce="1")
    )
    book.book_other(fee["id"], 21, "Záloha na sociální pojištění")
    deposit, _ = book.import_movement(
        movement(
            castka=D("3000.00"), vs="", kod_transakce="2", popis="Vklad na aliančním bankomatu"
        )
    )
    book.book_transfer(deposit["id"])
    rows = Journal(storage, firma).entries(2026)
    # Same day: income first, then expenses in the order they were entered.
    assert [(r["cislo_dokladu"], r["kategorie"], r["ucet"]) for r in rows] == [
        ("2", 7, "banka"),
        ("1", 21, "banka"),
        ("VPD1/26", 6, "hotovost"),
    ]
    book.unmatch(deposit["id"])
    assert [r["cislo_dokladu"] for r in Journal(storage, firma).entries(2026)] == ["1"]


def test_ignore_requires_reason_and_processed_cannot_be_matched_again(book: BankBook) -> None:
    rec, _ = book.import_movement(movement(vs=""))
    with pytest.raises(BankError, match="důvod"):
        book.ignore(rec["id"], " ")
    book.ignore(rec["id"], "Soukromá platba omylem z podnikatelského účtu, vrácena")
    with pytest.raises(BankError, match="zpracovaný"):
        book.book_other(rec["id"], 23, "x")
    assert book.open_movements() == []
    assert book.unmatch(rec["id"])["stav"] == MatchState.OPEN


def test_wrong_direction_is_refused(book: BankBook, storage: Storage, firma: FirmaConfig) -> None:
    cislo = invoice(storage, firma)
    rec, _ = book.import_movement(movement(smer=Direction.OUT, vs=cislo))
    with pytest.raises(BankError, match="příchozí"):
        book.match(rec["id"], "faktura", cislo)


def test_cash_invoice_method_untouched(storage: Storage, firma: FirmaConfig) -> None:
    # Manual payments keep working next to bank matching.
    cislo = invoice(storage, firma)
    InvoiceService(storage, firma).mark_paid(cislo, date(2026, 10, 2), method=PaymentMethod.CASH)
    assert Journal(storage, firma).for_document(cislo)[0]["cislo_dokladu"] == "PPD1/26"


def test_linked_document_is_no_candidate_and_follows_bank_payment(
    book: BankBook, storage: Storage, firma: FirmaConfig
) -> None:
    first = confirm_doc(storage, firma)
    second = confirm_doc(storage, firma, cislo_dodavatele="2", ucet="CZ12 0800 0000 0030 0000 0004")
    docs = ReceivedDocs(storage, firma)
    assert docs.payment_root(docs.require(second))["id"] == first  # type: ignore[index]
    docs.link(second, first)
    rec, _ = book.import_movement(
        movement(
            smer=Direction.OUT,
            castka=D("1815.00"),
            vs="2027000123",
            protiucet="3000000004/0800",
            kod_transakce="900000000001",
        )
    )
    assert [c.target for c in book.candidates(rec)] == [first]
    assert book.auto_match(rec)["parovani"] == first
    assert docs.require(second)["stav"] == "uhrazen"
    assert len(Journal(storage, firma).entries(2026)) == 1


def test_document_paired_with_bank_cannot_be_linked(
    book: BankBook, storage: Storage, firma: FirmaConfig
) -> None:
    first = confirm_doc(storage, firma, vs="")
    second = confirm_doc(storage, firma, vs="", cislo_dodavatele="2", castka=D("99.00"))
    rec, _ = book.import_movement(
        movement(smer=Direction.OUT, castka=D("99.00"), vs="", protiucet="3000000004/0800")
    )
    book.match(rec["id"], "doklad", second)
    with pytest.raises(ReceivedError, match="spárovaný"):
        ReceivedDocs(storage, firma).link(second, first)


# -- undoing one of several payments --------------------------------------------------


def _two_partial_payments(book: BankBook, storage: Storage, firma: FirmaConfig) -> tuple:
    cislo = invoice(storage, firma)
    a, _ = book.import_movement(movement(vs=cislo, castka=D("2000.00"), kod_transakce="A1"))
    b, _ = book.import_movement(movement(vs=cislo, castka=D("2100.00"), kod_transakce="B2"))
    book.match(a["id"], "faktura", cislo)
    book.match(b["id"], "faktura", cislo)
    return cislo, a["id"], b["id"]


def test_unmatch_removes_only_that_payment(
    book: BankBook, storage: Storage, firma: FirmaConfig
) -> None:
    cislo, a, b = _two_partial_payments(book, storage, firma)
    svc = InvoiceService(storage, firma)
    assert svc.get(cislo)["stav"] == "uhrazena"  # type: ignore[index]
    book.unmatch(a)
    (row,) = Journal(storage, firma).for_document(cislo)
    assert row["cislo_dokladu"] == "B2"
    assert book.get(b)["denik_id"] == row["id"] and book.get(b)["stav"] == "spárováno"
    inv = svc.get(cislo)
    assert inv["stav"] == "vystavena" and inv["datum_uhrady"] is None  # type: ignore[index]
    assert svc.remaining(inv) == D("2000.00")  # type: ignore[arg-type]
    book.unmatch(b)  # used to fail with "Faktura není uhrazená"
    assert Journal(storage, firma).for_document(cislo) == []


def test_unmatch_of_overlapping_payment_keeps_invoice_paid(
    book: BankBook, storage: Storage, firma: FirmaConfig
) -> None:
    cislo = invoice(storage, firma, amount="1000")
    a, _ = book.import_movement(movement(vs=cislo, castka=D("1000.00"), kod_transakce="A1"))
    book.match(a["id"], "faktura", cislo)
    svc = InvoiceService(storage, firma)
    assert svc.get(cislo)["stav"] == "uhrazena"  # type: ignore[index]
    book.unmatch(a["id"])
    assert svc.get(cislo)["stav"] == "vystavena"  # type: ignore[index]


def test_cancelling_payment_on_invoice_releases_bank_movements(
    book: BankBook, storage: Storage, firma: FirmaConfig
) -> None:
    cislo, a, b = _two_partial_payments(book, storage, firma)
    InvoiceService(storage, firma).mark_unpaid(cislo)
    assert book.get(a)["stav"] == "nespárováno" and book.get(a)["denik_id"] == ""
    assert book.get(b)["stav"] == "nespárováno"


def test_deleting_bank_row_in_journal_releases_movement(
    book: BankBook, storage: Storage, firma: FirmaConfig
) -> None:
    fee, _ = book.import_movement(
        movement(smer=Direction.OUT, castka=D("2900.00"), vs="", kod_transakce="1")
    )
    done = book.book_other(fee["id"], 21, "Záloha na sociální pojištění")
    Journal(storage, firma).delete(done["denik_id"])
    assert book.get(fee["id"])["stav"] == "nespárováno"


def test_editing_bank_paid_document_keeps_pairing(
    book: BankBook, storage: Storage, firma: FirmaConfig
) -> None:
    doc_id = confirm_doc(storage, firma)
    rec, _ = book.import_movement(
        movement(
            smer=Direction.OUT,
            castka=D("1815.00"),
            vs="2027000123",
            protiucet="3000000004/0800",
            kod_transakce="900000000001",
        )
    )
    book.auto_match(rec)
    docs = ReceivedDocs(storage, firma)
    doc = docs.require(doc_id)
    edited = Confirmation(
        typ="faktura",
        dodavatel_ico="",
        dodavatel_nazev=doc["dodavatel_nazev"],
        cislo_dodavatele="1",
        datum_vystaveni=doc["datum_vystaveni"],
        datum_splatnosti=None,
        castka=doc["castka"],
        vs=doc["vs"],
        ucet=doc["ucet"],
        popis="Díly na střechu",
        kategorie=16,
        zakazka_id="",
        zpusob_uhrady="převod",
        datum_uhrady=date(2026, 10, 10),
    )
    docs.confirm(doc_id, edited, today=date(2026, 12, 31))
    (row,) = Journal(storage, firma).for_document(doc_id)
    assert row["kategorie"] == 16 and row["cislo_dokladu"] == "900000000001"
    m = book.get(rec["id"])
    assert m["stav"] == "spárováno" and m["denik_id"] == row["id"]


def test_paid_document_row_cannot_be_claimed_by_two_movements(
    book: BankBook, storage: Storage, firma: FirmaConfig
) -> None:
    doc_id = confirm_doc(storage, firma, castka=D("777.00"))
    ReceivedDocs(storage, firma).pay(doc_id, date(2026, 10, 8), PaymentMethod.CARD)
    first, _ = book.import_movement(
        movement(smer=Direction.OUT, castka=D("777.00"), vs="", kod_transakce="TXA")
    )
    second, _ = book.import_movement(
        movement(smer=Direction.OUT, castka=D("777.00"), vs="", kod_transakce="TXB")
    )
    book.match(first["id"], "doklad", doc_id)
    with pytest.raises(BankError, match="jiným pohybem"):
        book.match(second["id"], "doklad", doc_id)  # e.g. from a stale page
    (row,) = Journal(storage, firma).for_document(doc_id)
    assert row["cislo_dokladu"] == "TXA"
    assert book.get(second["id"])["stav"] == "nespárováno"
