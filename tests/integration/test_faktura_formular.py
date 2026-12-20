"""Invoice form and detail (audit 2026-12, round 2): line errors, selects, copy, sent by hand."""

from __future__ import annotations

import re
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from tests.conftest import FakeMailer, complete_wizard
from tests.integration.test_fakturace import issue, new_contact, new_job, token

TODAY = date.today()


@pytest.fixture
def ready(client: TestClient) -> TestClient:
    complete_wizard(client)  # cash 1 000 Kč, bank 50 000 Kč from 1. 1. 2026
    return client


def form(client: TestClient, kontakt: str, **lines: list[str]) -> dict[str, object]:
    return {
        "csrf_token": token(client),
        "kontakt_id": kontakt,
        "zakazka_id": "",
        "datum_vystaveni": TODAY.isoformat(),
        "datum_splatnosti": (TODAY + timedelta(days=14)).isoformat(),
        "poznamka": "",
        **lines,
    }


def invoice_count(client: TestClient) -> int:
    return len(set(re.findall(r'href="/faktury/(\d{8})"', client.get("/faktury").text)))


# -- line errors -----------------------------------------------------------------


def test_all_line_errors_at_once_numbered_as_on_screen(ready: TestClient) -> None:
    # Row 1 empty, row 2 without description, row 3 with a typo in the price.
    data = form(
        ready,
        "",
        popis=["", "", "Montáž"],
        mnozstvi=["1", "2", "1"],
        jednotka=["ks", "ks", "hod"],
        cena=["", "100", "12OO"],
    )
    resp = ready.post("/faktury/nova", data=data)
    assert resp.status_code == 400
    assert "Položka 2: chybí popis." in resp.text
    assert "Položka 3: cena není platná částka." in resp.text
    assert "Položka 1:" not in resp.text
    # The customer error comes in the same answer, not after fixing the lines.
    assert "Vyberte odběratele." in resp.text
    assert 'value="12OO"' in resp.text
    assert "Součet je neúplný: položka 3" in resp.text
    assert invoice_count(ready) == 0


def test_line_price_with_three_decimals_says_why(ready: TestClient) -> None:
    data = form(ready, "", popis=["Montáž"], mnozstvi=["1"], jednotka=["hod"], cena=["1 234,567"])
    resp = ready.post("/faktury/nova", data=data)
    assert resp.status_code == 400
    assert "Položka 1: cena může mít nejvýš dvě desetinná místa (haléře)." in resp.text


def test_line_with_description_but_no_price(ready: TestClient) -> None:
    cid = new_contact(ready)
    data = form(ready, cid, popis=["Práce"], mnozstvi=["0"], jednotka=["hod"], cena=[""])
    resp = ready.post("/faktury/nova", data=data)
    assert resp.status_code == 400
    assert "Položka 1: množství nesmí být nula, chybí cena." in resp.text


def test_line_fields_of_different_lengths_are_refused(ready: TestClient) -> None:
    cid = new_contact(ready)
    data = form(
        ready,
        cid,
        popis=["Práce", "Materiál"],
        mnozstvi=["1", "1"],
        jednotka=["hod", "ks"],
        cena=["500"],  # the second price is missing: lines would be shifted or dropped
    )
    resp = ready.post("/faktury/nova", data=data)
    assert resp.status_code == 400
    assert "Položky faktury přišly neúplné" in resp.text
    assert 'value="Materiál"' in resp.text  # nothing silently dropped from the form
    assert invoice_count(ready) == 0


def test_live_total_marks_invalid_line(ready: TestClient) -> None:
    resp = ready.post(
        "/faktury/soucet",
        data={
            "popis": ["A", "B", ""],
            "mnozstvi": ["2", "1", "1"],
            "jednotka": ["ks"] * 3,
            "cena": ["100", "12OO", ""],
        },
        headers={"X-CSRF-Token": token(ready)},
    )
    assert "200,00" in resp.text
    assert "Součet je neúplný: položka 2 nemá platné množství nebo cenu." in resp.text
    states = re.findall(r'data-stav="(\w+)"', resp.text)
    assert states == ["ok", "invalid", "blank"]


def test_form_shows_line_numbers_totals_and_remove_buttons(ready: TestClient) -> None:
    cid = new_contact(ready)
    cislo = issue(ready, cid)
    page = ready.get(f"/faktury/{cislo}/upravit").text
    assert "Položka 1" in page and "Položka 2" in page
    assert "Celkem 3\xa0600,00\xa0Kč" in page  # 8 h × 450 Kč
    assert page.count("Odebrat řádek") == page.count('name="popis"')
    assert '<script src="/static/js/faktura.js"' in page
    assert ready.get("/static/js/faktura.js").status_code == 200


# -- customer and job selects --------------------------------------------------------


def test_customer_select_offers_customers_only(ready: TestClient) -> None:
    customer = new_contact(ready, nazev="Petr Zákazník")
    supplier = new_contact(ready, nazev="Stavebniny Dodavatel", typ="dodavatel")
    both = new_contact(ready, nazev="Soused Obojí", typ="obojí")
    page = ready.get("/faktury/nova").text
    assert f'value="{customer}"' in page and f'value="{both}"' in page
    assert f'value="{supplier}"' not in page
    # An invoice of a contact that has become a pure supplier keeps it on edit.
    cislo = issue(ready, customer)
    ready.post(
        f"/kontakty/{customer}",
        data={
            "csrf_token": token(ready),
            "typ": "dodavatel",
            "nazev": "Petr Zákazník",
            "ico": "",
            "dic": "",
            "ulice": "Dlouhá 1",
            "mesto": "Brno",
            "psc": "60200",
            "email": "",
            "telefon": "",
            "poznamka": "",
        },
    )
    page = ready.get(f"/faktury/{cislo}/upravit").text
    assert f'value="{customer}" selected' in page


def test_job_select_follows_customer(ready: TestClient) -> None:
    petr = new_contact(ready, nazev="Petr")
    jana = new_contact(ready, nazev="Jana")
    job_petr = new_job(ready, petr, nazev="Střecha Petr")
    job_jana = new_job(ready, jana, nazev="Kuchyň Jana")
    page = ready.get("/faktury/nova", params={"kontakt": petr}).text
    assert job_petr in page and job_jana not in page
    assert "po jeho výběru" in ready.get("/faktury/nova").text
    part = ready.get("/faktury/zakazky", params={"kontakt_id": jana, "zakazka_id": job_petr})
    assert part.status_code == 200
    assert f'value="{job_jana}"' in part.text and job_petr not in part.text
    assert "selected" not in part.text  # Petr's job is not kept for Jana
    part = ready.get("/faktury/zakazky", params={"kontakt_id": jana, "zakazka_id": job_jana})
    assert f'value="{job_jana}" selected' in part.text
    # The server still refuses a job of another customer.
    data = form(ready, jana, popis=["A"], mnozstvi=["1"], jednotka=["ks"], cena=["10"])
    data["zakazka_id"] = job_petr
    resp = ready.post("/faktury/nova", data=data)
    assert resp.status_code == 400 and "patří jinému zákazníkovi" in resp.text


# -- "Vystavit podobnou" -------------------------------------------------------------------


def test_issue_similar_invoice(ready: TestClient) -> None:
    cid = new_contact(ready)
    jid = new_job(ready, cid)
    first = issue(ready, cid, jid, datum_splatnosti=(TODAY + timedelta(days=30)).isoformat())
    assert "/faktury/nova?podle=" + first in ready.get(f"/faktury/{first}").text
    page = ready.get("/faktury/nova", params={"podle": first}).text
    assert f'Předvyplněno podle faktury <a href="/faktury/{first}">{first}</a>' in page
    assert f'value="{cid}" selected' in page and f'value="{jid}" selected' in page
    assert 'value="Práce na střeše"' in page and 'value="Střešní krytina"' in page
    assert f'name="datum_vystaveni" value="{TODAY.isoformat()}"' in page
    due = (TODAY + timedelta(days=30)).isoformat()
    assert f'name="datum_splatnosti" value="{due}"' in page
    assert "Děkuji za zakázku." in page
    assert "Vystavit fakturu" in page  # a new invoice, not an edit


def test_similar_to_cancelled_invoice_gets_new_number(ready: TestClient) -> None:
    cid = new_contact(ready)
    first = issue(ready, cid)
    ready.post(f"/faktury/{first}/storno", data={"csrf_token": token(ready), "duvod": "Omyl"})
    page = ready.get("/faktury/nova", params={"podle": first}).text
    assert 'value="Práce na střeše"' in page
    second = issue(ready, cid)
    assert second != first and second == f"{TODAY.year}0002"
    assert ready.get("/faktury/nova", params={"podle": "20999999"}).status_code == 404


# -- marking as sent without e-mail -------------------------------------------------


def test_mark_sent_by_hand(ready: TestClient, fake_mailer: FakeMailer, settings: object) -> None:
    fake_mailer.configured = False
    cid = new_contact(ready)
    cislo = issue(ready, cid)
    page = ready.get(f"/faktury/{cislo}").text
    assert "Odesílání e-mailů z aplikace není nastavené" in page
    assert "Označit jako odeslanou" in page
    assert "Označit jako odeslanou" in ready.get(f"/faktury/{cislo}/odeslat").text

    tomorrow = (TODAY + timedelta(days=1)).isoformat()
    resp = ready.post(
        f"/faktury/{cislo}/odeslana",
        data={"csrf_token": token(ready), "datum_odeslani": tomorrow},
    )
    assert resp.status_code == 400 and "budoucnosti" in resp.text

    resp = ready.post(
        f"/faktury/{cislo}/odeslana",
        data={"csrf_token": token(ready), "datum_odeslani": TODAY.isoformat()},
    )
    assert resp.status_code == 303
    page = ready.get(resp.headers["location"]).text
    assert "badge-odeslana" in page and "Faktura označena jako odeslaná." in page
    assert "Označit jako odeslanou" not in page
    audit = (settings.data_dir / "audit.csv").read_text(encoding="utf-8")  # type: ignore[attr-defined]
    assert re.search(rf"{cislo};změna;datum_odeslani;;{TODAY.isoformat()}", audit)
    # Only an issued invoice can be marked.
    resp = ready.post(
        f"/faktury/{cislo}/odeslana",
        data={"csrf_token": token(ready), "datum_odeslani": TODAY.isoformat()},
    )
    assert resp.status_code == 400 and "jen vystavenou" in resp.text


def test_mark_sent_in_locked_year_like_email(ready: TestClient) -> None:
    cid = new_contact(ready)
    cislo = issue(ready, cid)
    ready.post("/nastaveni/zamek", data={"csrf_token": token(ready), "rok": str(TODAY.year)})
    resp = ready.post(
        f"/faktury/{cislo}/odeslana",
        data={"csrf_token": token(ready), "datum_odeslani": TODAY.isoformat()},
    )
    # Sending (by e-mail or by hand) only changes the sending columns, allowed when locked.
    assert resp.status_code == 303
    assert "badge-odeslana" in ready.get(f"/faktury/{cislo}").text


def test_payment_form_shows_the_amount(ready: TestClient) -> None:
    cid = new_contact(ready)
    cislo = issue(ready, cid)  # 4 100 Kč
    page = ready.get(f"/faktury/{cislo}").text
    assert "celá faktura 4\xa0100,00\xa0Kč" in page
    assert 'name="castka" inputmode="decimal" value="4100,00"' in page
    ready.post(
        f"/faktury/{cislo}/uhrazena",
        data={
            "csrf_token": token(ready),
            "datum_uhrady": TODAY.isoformat(),
            "zpusob_uhrady": "převod",
            "castka": "1000",
        },
    )
    page = ready.get(f"/faktury/{cislo}").text
    assert "zbývá 3\xa0100,00\xa0Kč" in page
    assert 'value="3100,00"' in page
