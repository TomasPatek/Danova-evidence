"""EET receipts from MOJE eet through the web UI: upload, review, cash book, bank, jobs."""

from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.banks.book import BankBook
from app.banks.model import BankMovement, Direction
from app.config import FirmaConfig
from app.contacts import KONTAKTY_SCHEMA
from app.invoices.service import DraftLine, InvoiceDraft, InvoiceService
from app.jobs import ZAKAZKY_SCHEMA
from app.journal import Journal
from app.receipts import Receipts
from app.received import ReceivedDocs
from app.storage import Storage
from scripts.make_eet_fixtures import Item, Receipt, receipt_pdf
from tests.conftest import complete_wizard, get_csrf

OTHER = Path(__file__).parents[1] / "fixtures" / "doklady" / "faktura-radky.pdf"
OWN = "1000000005/3030"
DAY = date.today() - timedelta(days=2)
YEAR = DAY.year


def token(client: TestClient) -> str:
    return get_csrf(client, "/nastaveni")


def pdf(n: int, amount: str = "850,00", item: str = "Oprava pračky", pok: bool = True) -> bytes:
    return receipt_pdf(
        Receipt(
            cislo=f"EJ100200_{n:05d}/{YEAR}",
            cas=datetime.combine(DAY, time(10, 5)),
            jednotka="100200",
            items=[Item(item, amount.lstrip("-"), "-1" if amount.startswith("-") else "1", amount)],
            celkem=amount,
            pok=f"5f0c3a1e-7b2d-4e8f-9a61-{n:012d}-01" if pok else "",
        )
    )


@pytest.fixture
def ready(client: TestClient) -> TestClient:
    complete_wizard(client)
    # Receipts are issued by the demo company with this IČO.
    resp = client.post(
        "/pruvodce/firma",
        data={
            "csrf_token": token(client),
            "nazev": "Jana Vzorová",
            "ico": "99999994",
            "dic": "",
            "ulice": "Ukázková 12",
            "mesto": "Horní Dolní",
            "psc": "54321",
            "email": "",
            "telefon": "",
            "web": "",
            "zapis_rejstrik": "",
        },
    )
    assert resp.status_code == 303
    client.post("/pruvodce/banka", data={"csrf_token": token(client), "ucet": OWN})
    storage: Storage = client.app.state.storage  # type: ignore[attr-defined]
    storage.table(KONTAKTY_SCHEMA).insert(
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
    storage.table(ZAKAZKY_SCHEMA).insert(
        {
            "id": f"Z{YEAR}-001",
            "kontakt_id": "K0001",
            "nazev": "Oprava pračky",
            "adresa_realizace": "",
            "stav": "rozpracováno",
            "datum_zalozeni": DAY,
            "datum_dokonceni": None,
            "poznamka": "",
            "stav_prace": "rozpracováno",
        }
    )
    return client


def firma(client: TestClient) -> FirmaConfig:
    return FirmaConfig.load(client.app.state.settings.firma_path)  # type: ignore[attr-defined]


def storage_of(client: TestClient) -> Storage:
    return client.app.state.storage  # type: ignore[attr-defined,no-any-return]


def upload(client: TestClient, data: bytes, path: str = "/uctenky/nahrat", name: str = "u.pdf"):  # type: ignore[no-untyped-def]
    return client.post(
        path,
        data={"csrf_token": token(client)},
        files=[("soubory", (name, data, "application/pdf"))],
    )


def confirm(client: TestClient, receipt_id: str, **kw: str):  # type: ignore[no-untyped-def]
    data = {
        "csrf_token": token(client),
        "zpusob_uhrady": "hotovost",
        "faktura": "",
        "zakazka_id": "",
        "kontakt_id": "",
        "poznamka": "",
    }
    data.update(kw)
    return client.post(f"/uctenky/{receipt_id}", data=data)


def test_upload_review_and_confirm_cash(ready: TestClient) -> None:
    resp = upload(ready, pdf(1))
    assert resp.status_code == 303
    rid = f"U{YEAR}-0001"
    assert resp.headers["location"] == f"/uctenky/{rid}"
    page = ready.get(f"/uctenky/{rid}").text
    assert f"EJ100200_00001/{YEAR}" in page and "Potvrdit" in page
    assert re.search(r'value="hotovost"\s+checked', page)
    assert "5f0c3a1e-7b2d-4e8f-9a61-000000000001-01" in page
    assert 'data-confirm="Smazat účtenku' in page
    assert ready.get(f"/uctenky/{rid}/nahled.png").headers["content-type"] == "image/png"
    assert ready.get(f"/uctenky/{rid}/soubor").content.startswith(b"%PDF")
    # The queue is counted on the dashboard and in Příjmy.
    assert "Účtenky EET ke kontrole: 1" in ready.get("/").text
    assert re.search(r"Ke kontrole <span class=\"badge\">1</span>", ready.get("/faktury").text)

    resp = confirm(ready, rid, zakazka_id=f"Z{YEAR}-001", kontakt_id="K0001")
    assert resp.status_code == 303 and resp.headers["location"] == f"/uctenky/{rid}?ulozeno=1"
    (row,) = Journal(storage_of(ready), firma(ready)).entries(YEAR)
    assert row["cislo_dokladu"] == f"EJ100200_00001/{YEAR}" and row["ucet"] == "hotovost"
    assert row["castka"] == Decimal("850.00") and row["datum_uhrady"] == DAY
    detail = ready.get(f"/uctenky/{rid}").text
    assert "Zapsáno do deníku" in detail and f"#{row['id']}" in detail
    assert "Vrátit ke kontrole" in detail
    journal = ready.get(f"/denik?rok={YEAR}").text
    assert f'<a href="/uctenky/{rid}">EJ100200_00001/{YEAR}</a>' in journal
    assert "Opravit číslo" not in journal  # the receipt number is not a PPD voucher
    income = ready.get(f"/faktury?rok={YEAR}").text
    assert f"EJ100200_00001/{YEAR}" in income and "uhrazena" in income
    job = ready.get(f"/zakazky/Z{YEAR}-001").text
    assert "Tržby z účtenek EET" in job and f"Účtenka EJ100200_00001/{YEAR}" in job
    # Undo: back to the queue, the cash book row is gone.
    resp = ready.post(f"/uctenky/{rid}/vratit", data={"csrf_token": token(ready)})
    assert resp.status_code == 303
    assert Journal(storage_of(ready), firma(ready)).entries(YEAR) == []


def test_duplicate_upload_is_reported(ready: TestClient) -> None:
    upload(ready, pdf(1))
    resp = upload(ready, pdf(1))
    assert resp.status_code == 200
    assert "už v evidenci je (stejný POK)" in resp.text
    assert f'<a href="/uctenky/U{YEAR}-0001">U{YEAR}-0001</a>' in resp.text
    assert len(Receipts(storage_of(ready), firma(ready)).all()) == 1


def test_receipt_uploaded_in_vydaje_goes_to_prijmy(ready: TestClient) -> None:
    resp = upload(ready, pdf(2), path="/doklady/nahrat")
    assert resp.status_code == 303 and resp.headers["location"] == f"/uctenky/U{YEAR}-0001"
    assert ReceivedDocs(storage_of(ready), firma(ready)).all() == []
    again = upload(ready, pdf(2), path="/doklady/nahrat")
    assert again.status_code == 200 and "už v evidenci je" in again.text
    # Mixed batch: a supplier's invoice stays in Výdaje, the receipt is pointed to.
    resp = ready.post(
        "/doklady/nahrat",
        data={"csrf_token": token(ready)},
        files=[
            ("soubory", ("f.pdf", OTHER.read_bytes(), "application/pdf")),
            ("soubory", ("u.pdf", pdf(3), "application/pdf")),
        ],
    )
    assert resp.status_code == 200
    assert "čeká ke kontrole v Příjmech" in resp.text
    assert len(ReceivedDocs(storage_of(ready), firma(ready)).all()) == 1


def test_other_pdf_is_refused_in_prijmy(ready: TestClient) -> None:
    resp = upload(ready, OTHER.read_bytes())
    assert resp.status_code == 400
    assert "není to účtenka z MOJE eet s vaším IČO" in resp.text
    assert ReceivedDocs(storage_of(ready), firma(ready)).all() == []


def test_receipt_pays_invoice_in_cash(ready: TestClient) -> None:
    svc = InvoiceService(storage_of(ready), firma(ready))
    issued = DAY - timedelta(days=3)
    cislo = svc.issue(
        InvoiceDraft(
            "K0001",
            issued,
            issued + timedelta(days=14),
            [DraftLine("Oprava", Decimal(1), "", Decimal("1500"))],
            f"Z{YEAR}-001",
        )
    )["cislo"]
    upload(ready, pdf(4, "1 500,00", f"Faktura {cislo}"))
    rid = f"U{YEAR}-0001"
    page = ready.get(f"/uctenky/{rid}").text
    assert re.search(rf'<option value="{cislo}" selected>Účtenka je úhradou faktury {cislo}', page)
    assert confirm(ready, rid, faktura=cislo).status_code == 303
    assert svc.get(cislo)["stav"] == "uhrazena"  # type: ignore[index]
    (row,) = Journal(storage_of(ready), firma(ready)).entries(YEAR)
    assert row["doklad_id"] == cislo and row["cislo_dokladu"] == f"EJ100200_00004/{YEAR}"
    detail = ready.get(f"/uctenky/{rid}").text
    assert f'Účtenka je úhradou faktury <a href="/faktury/{cislo}">{cislo}</a>' in detail
    assert (
        f'<a href="/faktury/{cislo}">EJ100200_00004/{YEAR}</a>'
        in ready.get(f"/denik?rok={YEAR}").text
    )


def test_qr_receipt_waits_for_bank_and_unmatches(ready: TestClient) -> None:
    upload(ready, pdf(5))
    rid = f"U{YEAR}-0001"
    assert confirm(ready, rid, zpusob_uhrady="QR nebo karta").status_code == 303
    assert "čeká na platbu" in ready.get(f"/uctenky/{rid}").text
    assert Journal(storage_of(ready), firma(ready)).entries(YEAR) == []
    book = BankBook(storage_of(ready), firma(ready))
    m, _ = book.import_movement(
        BankMovement(DAY + timedelta(days=1), Direction.IN, Decimal("850"), OWN, "QR5", popis="QR")
    )
    bank = ready.get("/banka").text
    assert f"Účtenka EJ100200_00005/{YEAR}" in bank and f'value="uctenka:{rid}"' in bank
    resp = ready.post(
        f"/banka/{m['id']}/parovat", data={"csrf_token": token(ready), "cil": f"uctenka:{rid}"}
    )
    assert resp.status_code == 303
    (row,) = Journal(storage_of(ready), firma(ready)).entries(YEAR)
    assert row["ucet"] == "banka" and row["cislo_dokladu"] == "QR5" and row["doklad_id"] == rid
    detail = ready.get(f"/uctenky/{rid}").text
    assert "uhrazena" in detail and "zrušte nejdřív spárování" in detail
    assert f'<a href="/uctenky/{rid}">účtenkou {rid}</a>' in ready.get("/banka?filtr=vse").text
    resp = ready.post(f"/banka/{m['id']}/zrusit", data={"csrf_token": token(ready)})
    assert resp.status_code == 303
    assert Receipts(storage_of(ready), firma(ready)).require(rid)["stav"] == "čeká na platbu"
    assert Journal(storage_of(ready), firma(ready)).entries(YEAR) == []


def test_qr_payment_already_on_account_is_matched_on_confirm(ready: TestClient) -> None:
    book = BankBook(storage_of(ready), firma(ready))
    book.import_movement(
        BankMovement(DAY, Direction.IN, Decimal("850"), OWN, "QR6", popis="Platba QR")
    )
    upload(ready, pdf(6))
    confirm(ready, f"U{YEAR}-0001", zpusob_uhrady="QR nebo karta")
    assert Receipts(storage_of(ready), firma(ready)).require(f"U{YEAR}-0001")["stav"] == "uhrazena"


def test_delete_from_queue(ready: TestClient) -> None:
    upload(ready, pdf(7))
    rid = f"U{YEAR}-0001"
    resp = ready.post(f"/uctenky/{rid}/smazat", data={"csrf_token": token(ready)})
    assert resp.status_code == 303
    assert ready.get(f"/uctenky/{rid}").status_code == 404
    assert "Účtenka je smazaná." in ready.get(resp.headers["location"]).text


def test_storno_receipt_is_not_booked(ready: TestClient) -> None:
    upload(ready, pdf(8, "-850,00"))
    rid = f"U{YEAR}-0001"
    page = ready.get(f"/uctenky/{rid}").text
    assert "storno" in page and "ručně v Deníku" in page
    assert ">Potvrdit</button>" not in page
    resp = confirm(ready, rid)
    assert resp.status_code == 400 and "storno" in resp.text
    assert Journal(storage_of(ready), firma(ready)).entries(YEAR) == []


def test_receipt_without_pok_is_flagged(ready: TestClient) -> None:
    upload(ready, pdf(9, pok=False))
    page = ready.get(f"/uctenky/U{YEAR}-0001").text
    assert "bez POK" in page and "Potvrdit" in page
    assert "bez POK" in ready.get("/uctenky?filtr=kontrola").text


def test_unknown_receipt_is_404(ready: TestClient) -> None:
    for path in ("/uctenky/U2027-9999", "/uctenky/X", "/uctenky/U2027-9999/nahled.png"):
        assert ready.get(path).status_code == 404
