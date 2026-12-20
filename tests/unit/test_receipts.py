"""EET receipts: intake, duplicates, review effects in the cash book, bank pairing, lock."""

from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from app.banks.book import BankBook, MatchState
from app.banks.model import BankMovement, Direction
from app.config import FirmaConfig
from app.contacts import KONTAKTY_SCHEMA
from app.invoices.schemas import InvoiceState
from app.invoices.service import DraftLine, InvoiceDraft, InvoiceService
from app.jobs import ZAKAZKY_SCHEMA
from app.journal import Account, EntryDraft, Journal, JournalError, PaymentMethod
from app.receipts import (
    UCTENKY_SCHEMA,
    ReceiptConfirmation,
    ReceiptError,
    ReceiptPayment,
    Receipts,
    ReceiptState,
    intake,
)
from app.received import DocSource, ReceivedDocs
from app.storage import LockedYearError, Storage
from app.tax.annual import annual_report
from scripts.make_eet_fixtures import Item, Receipt, receipt_pdf

FIXTURES = Path(__file__).parents[1] / "fixtures" / "eet"
OWN = "1000000005/3030"
TODAY = date(2027, 5, 1)
D = Decimal
CASH = ReceiptConfirmation(zpusob_uhrady=ReceiptPayment.CASH.value)
QR = ReceiptConfirmation(zpusob_uhrady=ReceiptPayment.NON_CASH.value)


def fixture(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def custom(n: int, when: datetime, amount: str, item: str = "Oprava", pok: str = "") -> bytes:
    return receipt_pdf(
        Receipt(
            cislo=f"EJ100200_{n:05d}/{when.year}",
            cas=when,
            jednotka="100200",
            items=[Item(item, amount, "1", amount)],
            celkem=amount,
            pok=pok or f"00000000-0000-4000-8000-{n:012d}-01",
        )
    )


@pytest.fixture
def firma() -> FirmaConfig:
    cfg = FirmaConfig()
    cfg.firma.ico = "99999994"
    cfg.banka.ucet = OWN
    cfg.evidence.zacatek = "2027-01-01"
    cfg.evidence.pocatecni_hotovost = "100,00"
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
            "nazev": "Oprava pračky",
            "adresa_realizace": "",
            "stav": "rozpracováno",
            "datum_zalozeni": date(2027, 1, 2),
            "datum_dokonceni": None,
            "poznamka": "",
            "stav_prace": "",
        }
    )
    return s


@pytest.fixture
def receipts(storage: Storage, firma: FirmaConfig) -> Receipts:
    return Receipts(storage, firma)


def take(receipts: Receipts, data: bytes) -> str:
    got = receipts.take(data, DocSource.UPLOAD)
    assert got is not None and not got.duplicate
    return str(got.record["id"])


def issue(storage: Storage, firma: FirmaConfig, amount: str, day: date) -> str:
    svc = InvoiceService(storage, firma)
    draft = InvoiceDraft(
        "K0001", day, day + timedelta(days=14), [DraftLine("Oprava", D(1), "", D(amount))]
    )
    draft.zakazka_id = "Z2027-001"
    return str(svc.issue(draft)["cislo"])


# -- intake and duplicates -------------------------------------------------------------


def test_take_stores_receipt_in_year_of_its_date(receipts: Receipts, storage: Storage) -> None:
    got = receipts.take(fixture("uctenka-polozky.pdf"), DocSource.EMAIL)
    assert got is not None and got.kind == "uctenka" and not got.duplicate
    rec = got.record
    assert rec["id"] == "U2027-0001"
    assert rec["cislo"] == "EJ100200_00002/2027"
    assert rec["datum"] == date(2027, 1, 18) and rec["cas"] == "16:42:07"
    assert rec["castka"] == D("2211.25")
    assert rec["stav"] == ReceiptState.REVIEW
    assert rec["zdroj"] == "e-mail"
    assert rec["polozky"].splitlines() == [
        "Výměna topného tělesa 2000 W: 1 × 1 250,00 Kč = 1 250,00 Kč",
        "Kabel CYKY 3x1,5: 2,5 × 24,50 Kč = 61,25 Kč",
        "Práce technika: 2 × 450,00 Kč = 900,00 Kč",
    ]
    path = storage.data_dir / "2027" / "uctenky" / "U2027-0001.pdf"
    assert path.read_bytes() == fixture("uctenka-polozky.pdf")
    assert receipts.file_path(rec) == path.resolve()
    assert (storage.data_dir / "2027" / UCTENKY_SCHEMA.name).exists()


def test_not_a_receipt(receipts: Receipts) -> None:
    other = Path(__file__).parents[1] / "fixtures" / "doklady" / "vydana-airbank.pdf"
    assert receipts.take(other.read_bytes()) is None


@pytest.mark.parametrize(
    ("second", "reason"),
    [
        ("same", "stejný POK"),
        ("number", "stejné číslo účtenky"),
        ("pok", "stejný POK"),
    ],
)
def test_duplicates_are_not_stored_twice(receipts: Receipts, second: str, reason: str) -> None:
    first = custom(1, datetime(2027, 2, 1, 9, 0), "100,00", pok="aaaaaaaa-0000-4000-8000-1-01")
    rid = take(receipts, first)
    data = {
        "same": first,
        # Another file (other item text) with the same receipt number.
        "number": custom(1, datetime(2027, 2, 1, 9, 0), "100,00", item="Jiná"),
        # Same POK, other number (e.g. retyped in MOJE eet).
        "pok": custom(2, datetime(2027, 2, 1, 9, 0), "100,00", pok="aaaaaaaa-0000-4000-8000-1-01"),
    }[second]
    got = receipts.take(data)
    assert got is not None and got.duplicate
    assert got.record["id"] == rid and got.reason == reason
    assert len(receipts.all()) == 1


def test_same_file_without_pok_is_a_duplicate(receipts: Receipts) -> None:
    take(receipts, fixture("uctenka-bez-pok.pdf"))
    got = receipts.take(fixture("uctenka-bez-pok.pdf"))
    assert got is not None and got.duplicate and got.reason == "stejné číslo účtenky"


def test_ids_of_deleted_receipts_are_not_reused(receipts: Receipts) -> None:
    first = take(receipts, fixture("uctenka-hotove.pdf"))
    receipts.delete(first)
    assert not (receipts.storage.data_dir / "2027" / "uctenky" / f"{first}.pdf").exists()
    second = take(receipts, fixture("uctenka-polozky.pdf"))
    assert (first, second) == ("U2027-0001", "U2027-0002")


def test_intake_sends_other_files_to_received_documents(
    storage: Storage, firma: FirmaConfig
) -> None:
    got = intake(storage, firma, fixture("uctenka-hotove.pdf"))
    assert got.kind == "uctenka"
    other = Path(__file__).parents[1] / "fixtures" / "doklady" / "faktura-radky.pdf"
    doc = intake(storage, firma, other.read_bytes())
    assert doc.kind == "doklad" and doc.record["id"].startswith("PD")
    assert ReceivedDocs(storage, firma).all() == [
        ReceivedDocs(storage, firma).require(doc.record["id"])
    ]


def test_someone_elses_receipt_is_a_received_document(storage: Storage, firma: FirmaConfig) -> None:
    firma.firma.ico = "00006947"
    got = intake(storage, firma, fixture("uctenka-hotove.pdf"))
    assert got.kind == "doklad"
    assert Receipts(storage, firma).all() == []


# -- confirmation: cash ----------------------------------------------------------------


def test_cash_receipt_is_cash_income_with_receipt_number(
    receipts: Receipts, storage: Storage, firma: FirmaConfig
) -> None:
    rid = take(receipts, fixture("uctenka-hotove.pdf"))
    rec = receipts.confirm(
        rid, replace(CASH, zakazka_id="Z2027-001", kontakt_id="K0001"), today=TODAY
    )
    assert rec["stav"] == ReceiptState.PAID
    assert rec["datum_uhrady"] == date(2027, 1, 15)
    journal = Journal(storage, firma)
    (row,) = journal.entries(2027)
    assert row["id"] == rec["denik_id"]
    assert row["cislo_dokladu"] == "EJ100200_00001/2027"
    assert row["doklad_id"] == rid
    assert row["ucet"] == Account.CASH and row["zpusob_uhrady"] == PaymentMethod.CASH
    assert row["smer"] == "příjem" and row["kategorie"] == 9 and row["danove_uznatelny"]
    assert row["castka"] == D("850.00") and row["datum_uhrady"] == date(2027, 1, 15)
    assert row["zakazka_id"] == "Z2027-001"
    assert row["popis"] == "Tržba EET – Oprava pračky"
    assert "5f0c3a1e-7b2d-4e8f-9a61-0c2d3e4f5a6b-01" in row["poznamka"]
    # ET 328: cash income (column 1) and sales (column 9) in the totals.
    report = journal.et_report(2027)
    assert report.totals[1] == D("850.00") and report.totals[9] == D("850.00")
    assert report.closing_cash == D("950.00") and report.checks_ok
    # The annual overview reads the cash book too.
    assert annual_report(storage, firma, 2027).income == D("850.00")


def test_receipt_number_does_not_disturb_ppd_series(
    receipts: Receipts, storage: Storage, firma: FirmaConfig
) -> None:
    journal = Journal(storage, firma)
    draft = EntryDraft(
        date(2027, 1, 10), Account.CASH, "příjem", D(10), 9, "Vklad", PaymentMethod.CASH
    )
    assert journal.add(draft)["cislo_dokladu"] == "PPD1/27"
    receipts.confirm(take(receipts, fixture("uctenka-hotove.pdf")), CASH, today=TODAY)
    assert journal.add(draft)["cislo_dokladu"] == "PPD2/27"
    eet = next(r for r in journal.entries(2027) if r["doklad_id"].startswith("U"))
    with pytest.raises(JournalError, match="číslo účtenky"):
        journal.set_cash_number(eet["id"], "5")


def test_bank_row_with_cislo_dokladu_keeps_transaction_code(
    storage: Storage, firma: FirmaConfig
) -> None:
    journal = Journal(storage, firma)
    row = journal.add(
        EntryDraft(
            date(2027, 1, 10),
            Account.BANK,
            "příjem",
            D(10),
            9,
            "Tržba",
            kod_transakce="ABC123",
            cislo_dokladu="EJ1_1/2027",
            own_number=True,
        )
    )
    assert row["cislo_dokladu"] == "ABC123"


def test_cash_receipt_pays_invoice_partly_then_fully(
    receipts: Receipts, storage: Storage, firma: FirmaConfig
) -> None:
    cislo = issue(storage, firma, "2000", date(2027, 1, 20))
    data = custom(10, datetime(2027, 2, 3, 9, 0), "1 500,00", item=f"Faktura {cislo}")
    rid = take(receipts, data)
    assert receipts.suggested_invoice(receipts.require(rid)) == cislo
    rec = receipts.confirm(rid, replace(CASH, faktura=cislo, zakazka_id=""), today=TODAY)
    svc = InvoiceService(storage, firma)
    assert rec["faktura"] == cislo and rec["stav"] == ReceiptState.PAID
    # The invoice's job, not the form's.
    assert rec["zakazka_id"] == "Z2027-001" and rec["kontakt_id"] == "K0001"
    assert svc.paid_amount(cislo) == D("1500.00")
    assert svc.get(cislo)["stav"] == InvoiceState.ISSUED  # type: ignore[index]
    (row,) = Journal(storage, firma).for_document(cislo)
    assert row["id"] == rec["denik_id"]
    assert row["cislo_dokladu"] == "EJ100200_00010/2027"
    assert row["ucet"] == Account.CASH and row["castka"] == D("1500.00")
    # No second income for the receipt itself.
    assert Journal(storage, firma).for_document(rid) == []
    rest = take(receipts, custom(11, datetime(2027, 2, 10, 9, 0), "500,00", item="Doplatek"))
    assert receipts.suggested_invoice(receipts.require(rest)) == ""
    receipts.confirm(rest, replace(CASH, faktura=cislo), today=TODAY)
    assert svc.get(cislo)["stav"] == InvoiceState.PAID  # type: ignore[index]
    # Undo the first payment only: the invoice is open again with the second one kept.
    receipts.reopen(rid)
    assert svc.paid_amount(cislo) == D("500.00")
    assert svc.get(cislo)["stav"] == InvoiceState.ISSUED  # type: ignore[index]
    assert receipts.require(rid)["stav"] == ReceiptState.REVIEW
    assert receipts.require(rid)["faktura"] == ""


def test_reopen_cash_receipt_removes_its_row(
    receipts: Receipts, storage: Storage, firma: FirmaConfig
) -> None:
    rid = take(receipts, fixture("uctenka-hotove.pdf"))
    receipts.confirm(rid, CASH, today=TODAY)
    rec = receipts.reopen(rid)
    assert rec["stav"] == ReceiptState.REVIEW and rec["denik_id"] == ""
    assert Journal(storage, firma).entries(2027) == []
    assert receipts.confirm(rid, CASH, today=TODAY)["stav"] == ReceiptState.PAID


def test_confirm_refusals(receipts: Receipts, firma: FirmaConfig, storage: Storage) -> None:
    storno = take(receipts, fixture("uctenka-storno.pdf"))
    with pytest.raises(ReceiptError, match="storno"):
        receipts.confirm(storno, CASH, today=TODAY)
    receipts.delete(storno)
    rid = take(receipts, fixture("uctenka-hotove.pdf"))
    with pytest.raises(ReceiptError, match="jak zákazník platil"):
        receipts.confirm(rid, ReceiptConfirmation(zpusob_uhrady="karta"), today=TODAY)
    with pytest.raises(ReceiptError, match="budoucnosti"):
        receipts.confirm(rid, CASH, today=date(2027, 1, 14))
    with pytest.raises(ReceiptError, match="Zakázka neexistuje"):
        receipts.confirm(rid, replace(CASH, zakazka_id="Z2027-999"), today=TODAY)
    with pytest.raises(ReceiptError, match="jinému odběrateli"):
        storage.table(KONTAKTY_SCHEMA).insert(
            {**storage.table(KONTAKTY_SCHEMA).get("K0001"), "id": "K0002"}  # type: ignore[dict-item]
        )
        receipts.confirm(
            rid, replace(CASH, zakazka_id="Z2027-001", kontakt_id="K0002"), today=TODAY
        )
    with pytest.raises(ReceiptError, match="Faktura neexistuje"):
        receipts.confirm(rid, replace(CASH, faktura="20279999"), today=TODAY)
    firma.evidence.zacatek = "2027-02-01"
    with pytest.raises(ReceiptError, match="před začátkem evidence"):
        receipts.confirm(rid, CASH, today=TODAY)
    firma.evidence.zacatek = "2027-01-01"
    receipts.confirm(rid, CASH, today=TODAY)
    with pytest.raises(ReceiptError, match="už je potvrzená"):
        receipts.confirm(rid, CASH, today=TODAY)
    with pytest.raises(ReceiptError, match="čeká na kontrolu"):
        receipts.delete(rid)


def test_receipt_without_pok_can_be_booked(receipts: Receipts) -> None:
    rid = take(receipts, fixture("uctenka-bez-pok.pdf"))
    rec = receipts.confirm(rid, replace(CASH, zakazka_id="Z2027-001"), today=TODAY)
    assert rec["kontakt_id"] == "K0001"  # the job's customer
    (row,) = receipts.journal_rows(rec)
    assert "bez POK" in row["poznamka"]


# -- QR code or card ---------------------------------------------------------------------


def movement(
    day: date, amount: str, code: str = "T1", popis: str = "Příchozí platba"
) -> BankMovement:
    return BankMovement(
        datum=day, smer=Direction.IN, castka=D(amount), ucet=OWN, kod_transakce=code, popis=popis
    )


def test_qr_receipt_waits_and_is_matched_automatically(
    receipts: Receipts, storage: Storage, firma: FirmaConfig
) -> None:
    rid = take(receipts, fixture("uctenka-hotove.pdf"))
    rec = receipts.confirm(rid, replace(QR, zakazka_id="Z2027-001"), today=TODAY)
    assert rec["stav"] == ReceiptState.WAITING and rec["zpusob_uhrady"] == "QR nebo karta"
    journal = Journal(storage, firma)
    assert journal.entries(2027) == []
    book = BankBook(storage, firma)
    m, _ = book.import_movement(movement(date(2027, 1, 16), "850.00", "QR77", "Platba kartou"))
    (cand,) = book.candidates(m)
    assert (cand.kind, cand.target, cand.exact) == ("uctenka", rid, False)
    m = book.auto_match(m)
    assert m["stav"] == MatchState.MATCHED and m["parovani"] == rid
    (row,) = journal.entries(2027)
    assert m["denik_id"] == row["id"]
    assert row["ucet"] == Account.BANK and row["cislo_dokladu"] == "QR77"
    assert row["doklad_id"] == rid and row["zpusob_uhrady"] == PaymentMethod.CARD
    assert row["datum_uhrady"] == date(2027, 1, 16) and row["zakazka_id"] == "Z2027-001"
    rec = receipts.require(rid)
    assert rec["stav"] == ReceiptState.PAID and rec["denik_id"] == row["id"]
    with pytest.raises(ReceiptError, match="spárovaná"):
        receipts.reopen(rid)
    book.unmatch(m["id"])
    assert journal.entries(2027) == []
    rec = receipts.require(rid)
    assert rec["stav"] == ReceiptState.WAITING and rec["denik_id"] == ""
    assert rec["datum_uhrady"] is None
    assert book.get(m["id"])["stav"] == MatchState.OPEN


@pytest.mark.parametrize(
    ("day", "amount", "found"),
    [
        (date(2027, 1, 15), "850.00", True),  # QR payment the same day
        (date(2027, 1, 22), "850.00", True),  # card, 7 days later
        (date(2027, 1, 23), "850.00", False),
        (date(2027, 1, 14), "850.00", False),  # before the receipt
        (date(2027, 1, 16), "851.00", False),
    ],
)
def test_bank_window(
    receipts: Receipts, storage: Storage, firma: FirmaConfig, day: date, amount: str, found: bool
) -> None:
    rid = take(receipts, fixture("uctenka-hotove.pdf"))
    receipts.confirm(rid, QR, today=TODAY)
    book = BankBook(storage, firma)
    m, _ = book.import_movement(movement(day, amount))
    assert [c.target for c in book.candidates(m)] == ([rid] if found else [])


def test_no_automatic_match_when_an_invoice_fits_too(
    receipts: Receipts, storage: Storage, firma: FirmaConfig
) -> None:
    issue(storage, firma, "850", date(2027, 1, 10))
    receipts.confirm(take(receipts, fixture("uctenka-hotove.pdf")), QR, today=TODAY)
    book = BankBook(storage, firma)
    m, _ = book.import_movement(movement(date(2027, 1, 16), "850.00"))
    assert {c.kind for c in book.candidates(m)} == {"faktura", "uctenka"}
    assert book.auto_match(m)["stav"] == MatchState.OPEN


def test_no_automatic_match_between_two_receipts(
    receipts: Receipts, storage: Storage, firma: FirmaConfig
) -> None:
    for n in (1, 2):
        rid = take(receipts, custom(n, datetime(2027, 1, 15, 9, n), "850,00"))
        receipts.confirm(rid, QR, today=TODAY)
    book = BankBook(storage, firma)
    m, _ = book.import_movement(movement(date(2027, 1, 16), "850.00"))
    assert len(book.candidates(m)) == 2
    assert book.auto_match(m)["stav"] == MatchState.OPEN
    target = book.candidates(m)[1].target
    m = book.match(m["id"], "uctenka", target)
    assert m["parovani"] == target
    assert (
        len(book.candidates(book.import_movement(movement(date(2027, 1, 16), "850.00", "T2"))[0]))
        == 1
    )


def test_qr_receipt_of_invoice_only_refers_to_it(
    receipts: Receipts, storage: Storage, firma: FirmaConfig
) -> None:
    cislo = issue(storage, firma, "1500", date(2027, 1, 20))
    rid = take(receipts, custom(3, datetime(2027, 2, 3, 9, 0), "1 500,00", f"Faktura {cislo}"))
    rec = receipts.confirm(rid, replace(QR, faktura=cislo), today=TODAY)
    assert rec["stav"] == ReceiptState.INVOICE and rec["faktura"] == cislo
    book = BankBook(storage, firma)
    m, _ = book.import_movement(movement(date(2027, 2, 3), "1500.00"))
    # The movement is the invoice's payment; the receipt is not offered (no double income).
    assert [(c.kind, c.target) for c in book.candidates(m)] == [("faktura", cislo)]
    InvoiceService(storage, firma).mark_paid(cislo, date(2027, 2, 3), today=TODAY)
    assert InvoiceService(storage, firma).get(cislo)["stav"] == InvoiceState.PAID  # type: ignore[index]
    assert len(Journal(storage, firma).entries(2027)) == 1
    assert receipts.reopen(rid)["stav"] == ReceiptState.REVIEW
    assert InvoiceService(storage, firma).get(cislo)["stav"] == InvoiceState.PAID  # type: ignore[index]


# -- year lock ---------------------------------------------------------------------------


def test_locked_year(receipts: Receipts, storage: Storage, firma: FirmaConfig) -> None:
    rid = take(receipts, custom(5, datetime(2027, 12, 30, 18, 0), "850,00"))
    other = take(receipts, custom(6, datetime(2027, 12, 31, 8, 0), "300,00"))
    receipts.confirm(rid, QR, today=date(2028, 1, 5))
    storage.set_locked(2027, True)
    with pytest.raises(LockedYearError):
        receipts.confirm(other, CASH, today=date(2028, 1, 5))
    with pytest.raises(LockedYearError):
        receipts.delete(other)
    with pytest.raises(LockedYearError):
        receipts.take(custom(7, datetime(2027, 12, 31, 9, 0), "100,00"))
    # A QR receipt from the end of the locked year is paid in January: allowed.
    book = BankBook(storage, firma)
    m, _ = book.import_movement(movement(date(2028, 1, 2), "850.00"))
    m = book.auto_match(m)
    assert m["stav"] == MatchState.MATCHED
    assert receipts.require(rid)["stav"] == ReceiptState.PAID
    (row,) = Journal(storage, firma).entries(2028)
    assert row["doklad_id"] == rid
    # ...and the pairing can be undone again.
    book.unmatch(m["id"])
    assert receipts.require(rid)["stav"] == ReceiptState.WAITING
    with pytest.raises(LockedYearError):
        receipts.reopen(rid)
