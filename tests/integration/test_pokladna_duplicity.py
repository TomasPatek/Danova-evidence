"""Warning before the cash desk goes negative; duplicate received documents (audit 2026-12)."""

from __future__ import annotations

from datetime import date

import pytest
from fastapi.testclient import TestClient

from tests.conftest import complete_wizard
from tests.integration.test_evidence import confirm_data, token, upload

TODAY = date.today()


@pytest.fixture
def ready(client: TestClient) -> TestClient:
    complete_wizard(client)  # cash 1 000 Kč, bank 50 000 Kč from 1. 1. 2026
    return client


WARNING = "Pokladna by k {d.day}. {d.month}. {d.year} byla v minusu o {amount}\xa0Kč."


def warning(amount: str, day: date = TODAY) -> str:
    return WARNING.format(d=day, amount=amount)


def cash_expense(client: TestClient, amount: str, **extra: str) -> dict[str, str]:
    return {
        "csrf_token": token(client),
        "smer": "výdaj",
        "ucet": "hotovost",
        "datum": TODAY.isoformat(),
        "castka": amount,
        "kategorie": "15",
        "popis": "Materiál za hotové",
        "zpusob_uhrady": "převod",
        "zakazka_id": "",
        "poznamka": "drobnosti",
        **extra,
    }


# -- cash desk would go negative (cash 1 000 Kč at the start) ------------------------


def test_cash_expense_warns_and_saves_only_when_confirmed(ready: TestClient) -> None:
    resp = ready.post("/denik/novy", data=cash_expense(ready, "1 200"))
    assert resp.status_code == 400
    assert warning("200,00") + " Chybí příjem nebo vklad?" in resp.text
    # The form keeps what was typed and offers to save anyway.
    assert 'value="1 200"' in resp.text and 'value="drobnosti"' in resp.text
    assert 'name="pokladna_minus" value="1"' in resp.text
    assert "Materiál za hotové" not in ready.get("/denik").text
    resp = ready.post("/denik/novy", data=cash_expense(ready, "1 200", pokladna_minus="1"))
    assert resp.status_code == 303
    assert "Materiál za hotové" in ready.get("/denik").text


def test_cash_expense_within_balance_and_bank_expense_need_nothing(ready: TestClient) -> None:
    assert ready.post("/denik/novy", data=cash_expense(ready, "1 000")).status_code == 303
    bank = cash_expense(ready, "5 000", ucet="banka")
    assert ready.post("/denik/novy", data=bank).status_code == 303
    income = cash_expense(ready, "5", smer="příjem", kategorie="9")
    assert ready.post("/denik/novy", data=income).status_code == 303


def test_transfer_from_cash_warns(ready: TestClient) -> None:
    data = {
        "csrf_token": token(ready),
        "smer": "na-ucet",
        "datum": TODAY.isoformat(),
        "castka": "999 999",
        "popis": "",
        "kod_transakce": "",
    }
    resp = ready.post("/denik/prevod", data=data)
    assert resp.status_code == 400 and warning("998\xa0999,00") in resp.text
    assert 'value="999 999"' in resp.text
    assert ready.post("/denik/prevod", data={**data, "pokladna_minus": "1"}).status_code == 303
    # A withdrawal to the cash desk never warns.
    data.update(smer="do-pokladny", castka="10", csrf_token=token(ready))
    assert ready.post("/denik/prevod", data=data).status_code == 303


def test_received_document_paid_in_cash_on_confirm(ready: TestClient) -> None:
    doc = upload(ready, "faktura-radky.pdf")
    data = confirm_data(ready, uhrazeno="1", zpusob_uhrady="hotovost")  # 1 500 Kč
    resp = ready.post(doc, data=data)
    assert resp.status_code == 400 and warning("500,00") in resp.text
    page = ready.get(doc).text
    assert "ke kontrole" in page  # nothing saved
    assert ready.post(doc, data={**data, "pokladna_minus": "1"}).status_code == 303
    assert "VPD1/" in ready.get("/denik").text
    # Saving the paid document again keeps the same cash payment: no new warning.
    assert (
        ready.post(
            doc, data=confirm_data(ready, uhrazeno="1", zpusob_uhrady="hotovost", poznamka="znovu")
        ).status_code
        == 303
    )


def test_manual_document_paid_in_cash_warns(ready: TestClient) -> None:
    data = confirm_data(ready, uhrazeno="1", zpusob_uhrady="hotovost", castka="2 000")
    resp = ready.post("/doklady/novy", data=data)
    assert resp.status_code == 400 and warning("1\xa0000,00") in resp.text
    assert "Ruční zadání dokladu" in resp.text
    assert ready.post("/doklady/novy", data={**data, "pokladna_minus": "1"}).status_code == 303


# -- duplicate received documents ---------------------------------------------------


def test_same_file_twice_goes_to_queue_with_warning(ready: TestClient) -> None:
    first = upload(ready, "faktura-radky.pdf").rsplit("/", 1)[1]
    assert ready.post(f"/doklady/{first}", data=confirm_data(ready)).status_code == 303
    second = upload(ready, "faktura-radky.pdf").rsplit("/", 1)[1]
    queue = ready.get("/doklady?filtr=kontrola").text
    assert second in queue and "Možná duplicita" in queue
    assert f'<a href="/doklady/{first}">{first}</a>' in queue
    page = ready.get(f"/doklady/{second}").text
    assert "ke kontrole" in page and "Možná duplicita." in page
    assert f'href="/doklady/{first}"' in page and "stejný soubor" in page
    assert 'name="neni_duplicita"' in page
    # Without the tick the server refuses, whatever the browser sends.
    resp = ready.post(f"/doklady/{second}", data=confirm_data(ready))
    assert resp.status_code == 400 and "zaškrtněte „Není duplicita“" in resp.text
    assert "ke kontrole" in ready.get(f"/doklady/{second}").text
    resp = ready.post(f"/doklady/{second}", data=confirm_data(ready, neni_duplicita="1"))
    assert resp.status_code == 303
    page = ready.get(f"/doklady/{second}").text
    assert 'name="neni_duplicita" value="1" checked' in page
    assert "Potvrdili jste, že nejde o duplicitu" in page and "Možná duplicita." not in page
    # Deleting a duplicate from the queue is the other way out.
    third = upload(ready, "faktura-radky.pdf").rsplit("/", 1)[1]
    ready.post(f"/doklady/{third}/smazat", data={"csrf_token": token(ready)})
    assert third not in ready.get("/doklady?filtr=kontrola").text


def test_typed_number_of_known_document_needs_confirmation(ready: TestClient) -> None:
    ready.post("/doklady/novy", data=confirm_data(ready, cislo_dodavatele="FV-77"))
    resp = ready.post("/doklady/novy", data=confirm_data(ready, cislo_dodavatele="fv 77"))
    assert resp.status_code == 400
    assert "Možná duplicita." in resp.text and "stejný dodavatel a číslo dokladu" in resp.text
    data = confirm_data(ready, cislo_dodavatele="fv 77", neni_duplicita="1")
    assert ready.post("/doklady/novy", data=data).status_code == 303
