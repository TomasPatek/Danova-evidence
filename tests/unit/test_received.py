"""Received documents: upload, queue, confirmation, payment into the cash book."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from app.config import FirmaConfig
from app.contacts import KONTAKTY_SCHEMA
from app.ingest.files import UploadError
from app.jobs import ZAKAZKY_SCHEMA
from app.journal import Journal, PaymentMethod
from app.received import Confirmation, ReceivedDocs, ReceivedError, entry_text
from app.storage import LockedYearError, Storage

FIXTURES = Path(__file__).parents[1] / "fixtures" / "doklady"
D = Decimal
TODAY = date(2027, 5, 1)


@pytest.fixture
def firma() -> FirmaConfig:
    cfg = FirmaConfig()
    cfg.firma.ico = "99999994"
    cfg.banka.ucet = "1234567899/0100"
    cfg.evidence.zacatek = "2027-01-01"
    return cfg


@pytest.fixture
def storage(tmp_path: Path) -> Storage:
    s = Storage(tmp_path / "data")
    s.table(ZAKAZKY_SCHEMA).insert(
        {
            "id": "Z2027-001",
            "kontakt_id": "K0001",
            "nazev": "Oprava trouby",
            "adresa_realizace": "Lipová 3",
            "stav": "rozpracováno",
            "datum_zalozeni": date(2027, 1, 2),
            "datum_dokonceni": None,
            "poznamka": "",
            "stav_prace": "",
        }
    )
    return s


@pytest.fixture
def docs(storage: Storage, firma: FirmaConfig) -> ReceivedDocs:
    return ReceivedDocs(storage, firma)


def confirmation(**kw: object) -> Confirmation:
    base: dict[str, object] = dict(
        typ="faktura",
        dodavatel_ico="99990032",
        dodavatel_nazev="Díly Vzor s.r.o.",
        cislo_dodavatele="2027000123",
        datum_vystaveni=date(2027, 1, 5),
        datum_splatnosti=date(2027, 1, 19),
        castka=D("1500.00"),
        vs="2027000123",
        ucet="19-2000145399/0800",
        popis="Topné těleso",
        kategorie=15,
        zakazka_id="Z2027-001",
        zpusob_uhrady="převod",
        datum_uhrady=None,
    )
    base.update(kw)
    return Confirmation(**base)  # type: ignore[arg-type]


def test_upload_reads_and_queues(docs: ReceivedDocs, storage: Storage) -> None:
    rec = docs.upload((FIXTURES / "faktura-radky.pdf").read_bytes(), today=TODAY)
    assert rec["id"] == "PD2027-001"
    assert rec["stav"] == "ke kontrole"
    assert rec["castka"] == D("1500.00")
    assert rec["dodavatel_ico"] == "99990032"
    assert rec["zakazka_id"] == "Z2027-001"  # the only running job is suggested
    assert "kategorie" in rec["nejista_pole"]
    assert (storage.data_dir / "2027" / "doklady" / "PD2027-001.pdf").exists()
    assert [d["id"] for d in docs.queue()] == ["PD2027-001"]


def test_upload_paid_by_card_prefills_payment(docs: ReceivedDocs) -> None:
    rec = docs.upload((FIXTURES / "faktura-sloupce.pdf").read_bytes(), today=TODAY)
    assert rec["zpusob_uhrady"] == "karta"
    assert rec["datum_uhrady"] == date(2027, 2, 14)
    assert "datum_uhrady" in rec["nejista_pole"]


def test_upload_rejects_unknown_type(docs: ReceivedDocs) -> None:
    with pytest.raises(UploadError):
        docs.upload(b"MZ\x90\x00", today=TODAY)
    assert docs.all() == []


def test_confirm_creates_supplier_and_learns_template(docs: ReceivedDocs, storage: Storage) -> None:
    rec = docs.upload((FIXTURES / "faktura-radky.pdf").read_bytes(), today=TODAY)
    done = docs.confirm(rec["id"], confirmation(kategorie=19))
    assert done["stav"] == "potvrzen"
    assert done["nejista_pole"] == ""
    contact = storage.table(KONTAKTY_SCHEMA).get(done["kontakt_id"])
    assert contact is not None and contact["typ"] == "dodavatel" and contact["ico"] == "99990032"
    assert docs.templates.get("99990032")["kategorie"] == 19  # type: ignore[index]
    # The next document from the same supplier gets the learned category and contact.
    again = docs.upload((FIXTURES / "faktura-radky.pdf").read_bytes(), today=TODAY)
    assert again["kategorie"] == 19
    assert again["kontakt_id"] == done["kontakt_id"]
    assert "kategorie" not in again["nejista_pole"]


def test_confirm_with_payment_writes_expense(
    docs: ReceivedDocs, storage: Storage, firma: FirmaConfig
) -> None:
    rec = docs.upload((FIXTURES / "faktura-sloupce.pdf").read_bytes(), today=TODAY)
    done = docs.confirm(
        rec["id"],
        confirmation(
            dodavatel_ico="99990041",
            dodavatel_nazev="Spotřebiče Pokus s.r.o.",
            castka=D("829.00"),
            zpusob_uhrady="karta",
            datum_uhrady=date(2027, 2, 14),
            popis="Ohřívač vody",
        ),
        today=TODAY,
    )
    assert done["stav"] == "uhrazen"
    (row,) = Journal(storage, firma).entries(2027)
    assert (row["smer"], row["ucet"], row["kategorie"], row["castka"]) == (
        "výdaj",
        "banka",
        15,
        D("829.00"),
    )
    assert row["cislo_dokladu"] == "V2027-0001"  # internal number, not the PD id
    assert row["zakazka_id"] == "Z2027-001"
    assert row["popis"] == "Ohřívač vody – Spotřebiče Pokus s.r.o."
    # Editing the paid document replaces the cash book row.
    docs.confirm(
        rec["id"],
        confirmation(castka=D("830.00"), zpusob_uhrady="hotovost", datum_uhrady=date(2027, 2, 15)),
        today=TODAY,
    )
    (row,) = Journal(storage, firma).entries(2027)
    assert (row["ucet"], row["castka"], row["cislo_dokladu"]) == (
        "hotovost",
        D("830.00"),
        "VPD1/27",
    )


def test_pay_later_and_undo(docs: ReceivedDocs, storage: Storage, firma: FirmaConfig) -> None:
    rec = docs.confirm(None, confirmation())
    assert rec["zdroj"] == "ručně" and rec["soubor"] == ""
    docs.pay(rec["id"], date(2027, 1, 18), PaymentMethod.TRANSFER)
    assert len(Journal(storage, firma).entries(2027)) == 1
    back = docs.unpay(rec["id"])
    assert back["stav"] == "potvrzen"
    assert Journal(storage, firma).entries(2027) == []


def test_pay_requires_review_first(docs: ReceivedDocs) -> None:
    rec = docs.upload((FIXTURES / "faktura-radky.pdf").read_bytes(), today=TODAY)
    with pytest.raises(ReceivedError, match="zkontrolujte"):
        docs.pay(rec["id"], date(2027, 1, 18), PaymentMethod.TRANSFER)


def test_payment_before_start_is_not_journaled(
    docs: ReceivedDocs, storage: Storage, firma: FirmaConfig
) -> None:
    rec = docs.confirm(
        None,
        confirmation(datum_vystaveni=date(2026, 12, 20), datum_uhrady=date(2026, 12, 28)),
        today=TODAY,
    )
    assert rec["stav"] == "uhrazen"
    assert Journal(storage, firma).entries(2026) == []


@pytest.mark.parametrize(
    ("kw", "message"),
    [
        ({"dodavatel_nazev": ""}, "dodavatele"),
        ({"dodavatel_ico": "12345678"}, "kontrolní"),
        ({"datum_vystaveni": None}, "datum vystavení"),
        ({"castka": D("0")}, "kladná"),
        ({"kategorie": 9}, "kategorii"),
        ({"zpusob_uhrady": "šekem"}, "způsob"),
        ({"zakazka_id": "Z9"}, "Zakázka"),
    ],
)
def test_validation(docs: ReceivedDocs, kw: dict[str, object], message: str) -> None:
    with pytest.raises(ReceivedError, match=message):
        docs.confirm(None, confirmation(**kw))


def test_existing_customer_becomes_both(docs: ReceivedDocs, storage: Storage) -> None:
    storage.table(KONTAKTY_SCHEMA).insert(
        {
            "id": "K0001",
            "typ": "odběratel",
            "ico": "99990032",
            "dic": "",
            "nazev": "Díly Vzor s.r.o.",
            "ulice": "",
            "mesto": "",
            "psc": "",
            "email": "",
            "telefon": "",
            "poznamka": "",
            "ares_aktualizovano": None,
        }
    )
    rec = docs.confirm(None, confirmation())
    assert rec["kontakt_id"] == "K0001"
    assert storage.table(KONTAKTY_SCHEMA).get("K0001")["typ"] == "obojí"  # type: ignore[index]


def test_discard_only_in_queue(docs: ReceivedDocs, storage: Storage) -> None:
    rec = docs.upload((FIXTURES / "uctenka-qr.png").read_bytes(), today=TODAY)
    path = docs.file_path(rec)
    assert path is not None and path.exists()
    docs.discard(rec["id"])
    assert not path.exists() and docs.all() == []
    kept = docs.confirm(None, confirmation())
    with pytest.raises(ReceivedError):
        docs.discard(kept["id"])


def test_file_path_stays_inside_documents_folder(docs: ReceivedDocs) -> None:
    rec = docs.confirm(None, confirmation())
    rec["soubor"] = "../../config/auth.json"
    assert docs.file_path(rec) is None


def test_payment_with_transaction_code(
    docs: ReceivedDocs, storage: Storage, firma: FirmaConfig
) -> None:
    rec = docs.confirm(None, confirmation())
    docs.pay(rec["id"], date(2027, 1, 18), PaymentMethod.CARD, kod_transakce="4455667788")
    (row,) = Journal(storage, firma).entries(2027)
    assert row["cislo_dokladu"] == "4455667788"
    docs.unpay(rec["id"])
    done = docs.confirm(
        None,
        confirmation(cislo_dodavatele="F-2", datum_uhrady=date(2027, 1, 20), kod_transakce="111"),
        today=TODAY,
    )
    assert Journal(storage, firma).for_document(done["id"])[0]["cislo_dokladu"] == "111"


# -- several documents of one payment ---------------------------------------------


def test_final_invoice_after_paid_proforma_is_linked_not_paid_twice(
    docs: ReceivedDocs, storage: Storage, firma: FirmaConfig
) -> None:
    """Zálohová faktura paid by card, then the tax invoice deducting it (same account + VS)."""
    first = docs.confirm(
        None,
        confirmation(cislo_dodavatele="ZF-1", zpusob_uhrady="karta", datum_uhrady=date(2027, 1, 6)),
        today=TODAY,
    )
    second = docs.upload((FIXTURES / "faktura-radky.pdf").read_bytes(), today=TODAY)
    assert second["navazuje_na"] == first["id"]
    assert (second["stav"], second["datum_uhrady"], second["zpusob_uhrady"]) == (
        "uhrazen",
        date(2027, 1, 6),
        "karta",
    )
    assert second["zakazka_id"] == "Z2027-001" and second["nejista_pole"] == ""
    assert docs.queue() == []
    assert len(Journal(storage, firma).entries(2027)) == 1
    with pytest.raises(ReceivedError, match=first["id"]):
        docs.pay(second["id"], date(2027, 1, 7), PaymentMethod.CARD)
    # Saving the linked document keeps it linked and writes nothing to the cash book.
    kept = docs.confirm(second["id"], confirmation(castka=D("0.01")), today=TODAY)
    assert kept["navazuje_na"] == first["id"] and kept["stav"] == "uhrazen"
    assert len(Journal(storage, firma).entries(2027)) == 1


def test_linked_document_follows_payment_of_the_first(
    docs: ReceivedDocs, storage: Storage, firma: FirmaConfig
) -> None:
    first = docs.confirm(None, confirmation(), today=TODAY)
    second = docs.confirm(None, confirmation(cislo_dodavatele="F-2"), today=TODAY)
    assert docs.payment_root(second)["id"] == first["id"]  # type: ignore[index]
    docs.link(second["id"], first["id"])
    assert docs.require(second["id"])["stav"] == "potvrzen"
    docs.pay(first["id"], date(2027, 1, 18), PaymentMethod.TRANSFER)
    assert docs.require(second["id"])["stav"] == "uhrazen"
    docs.unpay(first["id"])
    assert docs.require(second["id"])["stav"] == "potvrzen"
    assert Journal(storage, firma).entries(2027) == []


def test_manual_link_removes_double_expense_and_unlink_returns_to_queue(
    docs: ReceivedDocs, storage: Storage, firma: FirmaConfig
) -> None:
    pay = dict(zpusob_uhrady="karta", datum_uhrady=date(2027, 1, 6))
    first = docs.confirm(None, confirmation(**pay), today=TODAY)
    second = docs.confirm(None, confirmation(vs="", cislo_dodavatele="F-2", **pay), today=TODAY)
    assert len(Journal(storage, firma).entries(2027)) == 2
    assert [o["id"] for o in docs.link_options(second)] == [first["id"]]
    docs.link(second["id"], first["id"])
    (row,) = Journal(storage, firma).entries(2027)
    assert row["doklad_id"] == first["id"]
    assert docs.children(first["id"])[0]["id"] == second["id"]
    back = docs.unlink(second["id"])
    assert (back["navazuje_na"], back["stav"], back["datum_uhrady"]) == ("", "ke kontrole", None)
    # The decision is remembered: confirming it again writes its own expense.
    again = docs.confirm(second["id"], confirmation(cislo_dodavatele="F-2", **pay), today=TODAY)
    assert again["navazuje_na"] == "" and again["stav"] == "uhrazen"
    assert len(Journal(storage, firma).entries(2027)) == 2
    # Linking by hand still works and clears the decision.
    assert docs.link(second["id"], first["id"])["samostatny"] is False


@pytest.mark.parametrize(
    "kw",
    [
        {"vs": "999"},
        {"ucet": "2000145399/0800"},
        {"datum_vystaveni": date(2027, 6, 1), "datum_splatnosti": date(2027, 6, 15)},
    ],
)
def test_not_linked_without_same_account_vs_and_close_date(
    docs: ReceivedDocs, kw: dict[str, object]
) -> None:
    docs.confirm(None, confirmation(), today=date(2027, 7, 1))
    other = docs.confirm(None, confirmation(cislo_dodavatele="F-2", **kw), today=date(2027, 7, 1))
    assert docs.payment_root(other) is None


def test_discarding_first_document_releases_linked_ones(docs: ReceivedDocs) -> None:
    first = docs.upload((FIXTURES / "faktura-radky.pdf").read_bytes(), today=TODAY)
    second = docs.upload((FIXTURES / "faktura-radky.pdf").read_bytes(), today=TODAY)
    assert second["navazuje_na"] == ""  # the same file: a duplicate, the user decides
    docs.link(second["id"], first["id"])
    docs.discard(first["id"])
    assert docs.require(second["id"])["navazuje_na"] == ""
    assert not docs.require(second["id"])["samostatny"]
    assert docs.require(second["id"])["stav"] == "ke kontrole"


def test_document_cannot_be_paid_twice(
    docs: ReceivedDocs, storage: Storage, firma: FirmaConfig
) -> None:
    rec = docs.confirm(None, confirmation())
    docs.pay(rec["id"], date(2027, 1, 18), PaymentMethod.TRANSFER)
    with pytest.raises(ReceivedError, match="už je uhrazený"):
        docs.pay(rec["id"], date(2027, 1, 18), PaymentMethod.TRANSFER)
    assert len(Journal(storage, firma).entries(2027)) == 1


def test_editing_paid_document_of_locked_year_keeps_expense(
    docs: ReceivedDocs, storage: Storage, firma: FirmaConfig
) -> None:
    firma.evidence.zacatek = "2026-10-01"
    rec = docs.confirm(
        None, confirmation(datum_vystaveni=date(2026, 12, 20)), today=date(2026, 12, 31)
    )
    docs.pay(rec["id"], date(2027, 1, 5), PaymentMethod.TRANSFER)
    storage.set_locked(2026, True)
    with pytest.raises(LockedYearError):
        docs.confirm(
            rec["id"],
            confirmation(datum_vystaveni=date(2026, 12, 20), datum_uhrady=date(2027, 1, 5)),
            today=date(2027, 1, 10),
        )
    assert len(Journal(storage, firma).for_document(rec["id"])) == 1
    assert docs.require(rec["id"])["stav"] == "uhrazen"


def test_linking_document_of_locked_year_keeps_expense(
    docs: ReceivedDocs, storage: Storage, firma: FirmaConfig
) -> None:
    firma.evidence.zacatek = "2026-10-01"
    first = docs.confirm(None, confirmation(vs="1"), today=date(2026, 12, 31))
    second = docs.confirm(
        None,
        confirmation(vs="2", cislo_dodavatele="F-2", datum_vystaveni=date(2026, 12, 20)),
        today=date(2026, 12, 31),
    )
    docs.pay(second["id"], date(2027, 1, 5), PaymentMethod.TRANSFER)
    storage.set_locked(2026, True)
    with pytest.raises(LockedYearError):
        docs.link(second["id"], first["id"])
    assert len(Journal(storage, firma).for_document(second["id"])) == 1


def test_document_in_locked_year_creates_no_contact(docs: ReceivedDocs, storage: Storage) -> None:
    storage.set_locked(2027, True)
    with pytest.raises(LockedYearError):
        docs.confirm(
            None, confirmation(dodavatel_nazev="Nový dodavatel s.r.o."), today=date(2027, 3, 1)
        )
    assert storage.table(KONTAKTY_SCHEMA).all() == []


def test_number_of_discarded_document_is_not_reused(docs: ReceivedDocs) -> None:
    first = docs.upload((FIXTURES / "faktura-radky.pdf").read_bytes(), today=TODAY)
    docs.discard(first["id"])
    again = docs.upload((FIXTURES / "faktura-radky.pdf").read_bytes(), today=TODAY)
    assert again["id"] == "PD2027-002"  # an old link to PD2027-001 must not find it


def test_paying_twice_at_once_writes_one_expense(
    docs: ReceivedDocs, storage: Storage, firma: FirmaConfig
) -> None:
    import threading

    doc = docs.confirm(None, confirmation(), today=TODAY)
    results: list[str] = []

    def pay() -> None:
        try:
            docs.pay(doc["id"], TODAY, PaymentMethod.CASH)
            results.append("ok")
        except ReceivedError as exc:
            results.append(str(exc))

    threads = [threading.Thread(target=pay) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert results.count("ok") == 1
    assert len(Journal(storage, firma).for_document(doc["id"])) == 1


# -- duplicates (audit 2026-12, round 2) ------------------------------------------------


def test_same_file_again_waits_in_queue_as_duplicate(docs: ReceivedDocs) -> None:
    """Uploaded twice: no silent link to the first payment, the user decides in the queue."""
    data = (FIXTURES / "faktura-radky.pdf").read_bytes()
    first = docs.upload(data, today=TODAY)
    docs.confirm(
        first["id"],
        confirmation(zpusob_uhrady="karta", datum_uhrady=date(2027, 1, 6)),
        today=TODAY,
    )
    second = docs.upload(data, today=TODAY)
    assert (second["stav"], second["navazuje_na"]) == ("ke kontrole", "")
    assert len(second["otisk"]) == 64
    assert [d["id"] for d in docs.queue()] == [second["id"]]
    (dup,) = docs.duplicates(second)
    assert dup.doc["id"] == first["id"]
    assert dup.reason == "stejný soubor a stejný dodavatel a číslo dokladu"
    assert docs.duplicates(docs.require(first["id"])) == []  # the original does not warn
    # Confirming needs the explicit "Není duplicita".
    with pytest.raises(ReceivedError, match=f"duplicita dokladu {first['id']}"):
        docs.confirm(second["id"], confirmation(cislo_dodavatele="F-2"), today=TODAY)
    assert docs.require(second["id"])["stav"] == "ke kontrole"
    done = docs.confirm(
        second["id"], confirmation(cislo_dodavatele="F-2", neni_duplicita=True), today=TODAY
    )
    assert done["neni_duplicita"] is True
    # Same account and VS as the first: it is linked to that payment on confirming.
    assert done["navazuje_na"] == first["id"]


def test_same_supplier_and_number_is_a_duplicate(
    docs: ReceivedDocs, storage: Storage, firma: FirmaConfig
) -> None:
    first = docs.confirm(None, confirmation(), today=TODAY)
    with pytest.raises(ReceivedError, match="Není duplicita"):
        docs.confirm(None, confirmation(cislo_dodavatele=" 2027 000123 "), today=TODAY)
    # Another supplier with the same number is fine; so is the same supplier by name only.
    docs.confirm(None, confirmation(dodavatel_ico="", dodavatel_nazev="Jiný"), today=TODAY)
    with pytest.raises(ReceivedError, match=first["id"]):
        docs.confirm(None, confirmation(dodavatel_ico="", vs="9"), today=TODAY)
    kept = docs.confirm(None, confirmation(vs="9", neni_duplicita=True), today=TODAY)
    assert kept["neni_duplicita"] is True
    # A document without its own number is never a number duplicate.
    docs.confirm(None, confirmation(cislo_dodavatele=""), today=TODAY)
    docs.confirm(None, confirmation(cislo_dodavatele=""), today=TODAY)


def test_old_record_without_hash_is_hashed_on_demand(docs: ReceivedDocs) -> None:
    data = (FIXTURES / "faktura-radky.pdf").read_bytes()
    first = docs.upload(data, today=TODAY)
    # Uploaded before hashes were stored (and no number read).
    docs.table(2027).update(first["id"], {"otisk": "", "cislo_dodavatele": ""})
    second = docs.upload(data, today=TODAY)
    assert [(d.doc["id"], d.reason) for d in docs.duplicates(second)] == [
        (first["id"], "stejný soubor")
    ]
    other = docs.upload((FIXTURES / "faktura-qr.pdf").read_bytes(), today=TODAY)
    assert docs.duplicates(other) == []


def test_discarded_original_is_no_duplicate(docs: ReceivedDocs) -> None:
    data = (FIXTURES / "faktura-radky.pdf").read_bytes()
    first = docs.upload(data, today=TODAY)
    second = docs.upload(data, today=TODAY)
    assert docs.duplicates(second)
    docs.discard(first["id"])
    assert docs.duplicates(docs.require(second["id"])) == []
    docs.confirm(second["id"], confirmation(), today=TODAY)


def test_linked_documents_are_not_reported(docs: ReceivedDocs) -> None:
    data = (FIXTURES / "faktura-radky.pdf").read_bytes()
    first = docs.upload(data, today=TODAY)
    second = docs.upload(data, today=TODAY)
    docs.link(second["id"], first["id"])  # the user said: the same payment
    assert docs.duplicates(docs.require(second["id"])) == []


def test_renamed_supplier_keeps_its_contact(docs: ReceivedDocs, storage: Storage) -> None:
    contacts = storage.table(KONTAKTY_SCHEMA)
    doc = docs.confirm(None, confirmation(dodavatel_ico="", dodavatel_nazev="Spotřebiče Pokus"))
    before = contacts.all()
    renamed = docs.confirm(
        doc["id"], confirmation(dodavatel_ico="", dodavatel_nazev="Spotřebiče Pokus s.r.o.")
    )
    assert renamed["kontakt_id"] == doc["kontakt_id"]
    assert renamed["dodavatel_nazev"] == "Spotřebiče Pokus s.r.o."
    assert contacts.all() == before  # no new contact, the old one is not renamed either


def test_other_ico_moves_the_document_to_that_supplier(
    docs: ReceivedDocs, storage: Storage
) -> None:
    doc = docs.confirm(None, confirmation())
    moved = docs.confirm(doc["id"], confirmation(dodavatel_ico="00006947", dodavatel_nazev="MF"))
    assert moved["kontakt_id"] != doc["kontakt_id"]
    assert storage.table(KONTAKTY_SCHEMA).get(moved["kontakt_id"])["ico"] == "00006947"  # type: ignore[index]


@pytest.mark.parametrize(
    ("kw", "message"),
    [
        ({"datum_splatnosti": date(2027, 1, 4)}, "splatnosti nesmí být dřív"),
        ({"vs": "12A"}, "jen číslice"),
        ({"vs": "12345678901"}, "nejvýš 10"),
        ({"vs": "٢٠٢٧"}, "jen číslice"),
        ({"ucet": "123/45"}, "Účet dodavatele"),
        ({"ucet": "2000145398/0800"}, "Účet dodavatele"),  # wrong checksum
        ({"ucet": "CZ00 0800 0000 1920 0014 5399"}, "Účet dodavatele"),
        ({"castka": D("100000000.00")}, "nejvyšší povolená částka"),
    ],
)
def test_confirmation_validation(docs: ReceivedDocs, kw: dict[str, object], message: str) -> None:
    with pytest.raises(ReceivedError, match=message):
        docs.confirm(None, confirmation(**kw))


def test_foreign_iban_and_czech_account_are_accepted(docs: ReceivedDocs) -> None:
    docs.confirm(None, confirmation(ucet="DE89 3704 0044 0532 0130 00"))
    docs.confirm(
        None, confirmation(ucet="CZ65 0800 0000 1920 0014 5399", vs="", cislo_dodavatele="")
    )


@pytest.mark.parametrize(
    ("popis", "supplier", "expected"),
    [
        (
            "Nákup – Spotřebiče Pokus s.r.o.",
            "Spotřebiče Pokus s.r.o.",
            "Nákup – Spotřebiče Pokus s.r.o.",
        ),
        ("Topné těleso", "Díly Vzor s.r.o.", "Topné těleso – Díly Vzor s.r.o."),
        ("", "Díly Vzor s.r.o.", "Nákup – Díly Vzor s.r.o."),
        ("Benzín", "", "Benzín"),
    ],
)
def test_entry_text_names_the_supplier_once(popis: str, supplier: str, expected: str) -> None:
    assert entry_text(popis, supplier) == expected


# -- internal numbering V2027-0001 (gap-free series of confirmed documents) ------------


def test_internal_number_is_given_on_confirming_in_order(docs: ReceivedDocs) -> None:
    first = docs.upload((FIXTURES / "faktura-radky.pdf").read_bytes(), today=TODAY)
    second = docs.upload((FIXTURES / "faktura-qr.pdf").read_bytes(), today=TODAY)
    assert first["interni_cislo"] == second["interni_cislo"] == ""  # queued: no number yet
    # Confirmed in a different order than uploaded: the series follows confirming.
    b = docs.confirm(second["id"], confirmation(cislo_dodavatele="B-1", vs="1"), today=TODAY)
    a = docs.confirm(first["id"], confirmation(cislo_dodavatele="A-1", vs="2"), today=TODAY)
    assert (b["interni_cislo"], a["interni_cislo"]) == ("V2027-0001", "V2027-0002")
    manual = docs.confirm(None, confirmation(cislo_dodavatele="C-1", vs="3"), today=TODAY)
    assert manual["interni_cislo"] == "V2027-0003"
    # Editing keeps the number.
    edited = docs.confirm(a["id"], confirmation(cislo_dodavatele="A-1", vs="4"), today=TODAY)
    assert edited["interni_cislo"] == "V2027-0002"


def test_discarded_upload_leaves_no_gap(docs: ReceivedDocs) -> None:
    wrong = docs.upload((FIXTURES / "faktura-radky.pdf").read_bytes(), today=TODAY)
    docs.discard(wrong["id"])
    rec = docs.confirm(None, confirmation(), today=TODAY)
    assert rec["interni_cislo"] == "V2027-0001"  # PD id has a gap, V does not


def test_numbered_document_keeps_number_and_cannot_be_deleted(docs: ReceivedDocs) -> None:
    first = docs.confirm(None, confirmation(), today=TODAY)
    second = docs.confirm(None, confirmation(cislo_dodavatele="2027000124", vs="124"), today=TODAY)
    linked = docs.link(second["id"], first["id"])  # the user says: the same payment
    assert linked["interni_cislo"] == "V2027-0002"
    back = docs.unlink(linked["id"])
    assert (back["stav"], back["interni_cislo"]) == ("ke kontrole", "V2027-0002")
    with pytest.raises(ReceivedError, match="V2027-0002"):
        docs.discard(linked["id"])


def test_linking_a_queued_document_numbers_it(docs: ReceivedDocs) -> None:
    first = docs.confirm(None, confirmation(), today=TODAY)
    queued = docs.upload((FIXTURES / "faktura-qr.pdf").read_bytes(), today=TODAY)
    if queued["navazuje_na"]:
        docs.unlink(queued["id"])
    linked = docs.link(queued["id"], first["id"])
    assert linked["stav"] != "ke kontrole"
    assert linked["interni_cislo"] == "V2027-0002"


def test_bank_payment_row_uses_internal_number(docs: ReceivedDocs, storage: Storage) -> None:
    rec = docs.confirm(None, confirmation(), today=TODAY)
    docs.pay(rec["id"], date(2027, 1, 20), PaymentMethod.TRANSFER)
    (row,) = Journal(storage, docs.firma).for_document(rec["id"])
    assert row["cislo_dokladu"] == "V2027-0001"


def test_backfill_numbers_confirmed_documents_in_pd_order(
    docs: ReceivedDocs, storage: Storage
) -> None:
    a = docs.confirm(None, confirmation(cislo_dodavatele="A", vs="1"), today=TODAY)
    queued = docs.upload((FIXTURES / "faktura-radky.pdf").read_bytes(), today=TODAY)
    b = docs.confirm(None, confirmation(cislo_dodavatele="B", vs="2"), today=TODAY)
    # As written by an older version: no internal numbers at all.
    for rec in (a, b):
        docs.table(2027).update(rec["id"], {"interni_cislo": ""})
    old = docs.confirm(None, confirmation(cislo_dodavatele="O", vs="3"), today=date(2026, 6, 1))
    docs.table(2026).update(old["id"], {"interni_cislo": ""})
    storage.set_locked(2026, True)

    assert docs.backfill_internal_numbers() == 2
    numbers = {r["id"]: r["interni_cislo"] for r in docs.all()}
    assert numbers[a["id"]] == "V2027-0001" and numbers[b["id"]] == "V2027-0002"
    assert numbers[queued["id"]] == ""  # still waiting for review
    assert numbers[old["id"]] == ""  # locked year is left as it is
    assert docs.backfill_internal_numbers() == 0  # idempotent
    nxt = docs.confirm(None, confirmation(cislo_dodavatele="N", vs="4"), today=TODAY)
    assert nxt["interni_cislo"] == "V2027-0003"
