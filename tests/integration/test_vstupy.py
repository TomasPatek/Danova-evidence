"""Nonsense and borderline input through the web UI: never HTTP 500, never junk data."""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from app.contacts import KONTAKTY_SCHEMA
from tests.conftest import (
    PASSWORD,
    PNG_1PX,
    SETUP_TOKEN,
    FakeAres,
    FakeMailer,
    complete_wizard,
    get_csrf,
    set_password,
)
from tests.integration.test_evidence import confirm_data
from tests.integration.test_fakturace import issue, new_contact

TODAY = date.today()


@pytest.fixture
def ready(client: TestClient) -> TestClient:
    complete_wizard(client)  # cash book from 1. 1. 2026
    return client


def token(client: TestClient) -> str:
    return get_csrf(client, "/pruvodce/firma")


# -- error pages ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("path", "code"),
    [
        ("/prehledy/abc.pdf", 404),
        ("/prehledy/abc.md", 404),
        ("/doklady/PD2026-001/nahled.png?strana=abc", 400),
        ("/neexistuje", 404),
        ("/banka/BP0001-0001", 404),
    ],
)
def test_bad_address_gets_the_html_error_page(ready: TestClient, path: str, code: int) -> None:
    resp = ready.get(path)
    assert resp.status_code == code
    assert resp.headers["content-type"].startswith("text/html")
    assert "Zpět na přehled" in resp.text and "detail" not in resp.text


@pytest.mark.parametrize(
    "query", ["rok=%C2%B2", "rok=%D9%A2%D9%A0%D9%A2%D9%A6", "rok=3100", "rok=99999999999999999999"]
)
@pytest.mark.parametrize(
    "page", ["/faktury", "/doklady", "/denik", "/denik/et328", "/majetek", "/prehledy"]
)
def test_odd_year_in_query_falls_back(ready: TestClient, page: str, query: str) -> None:
    assert ready.get(f"{page}?{query}").status_code == 200


def test_odd_month_and_ids_are_not_errors(ready: TestClient) -> None:
    assert ready.get("/denik?mesic=%C2%B2").status_code == 200
    for path in ("/faktury/00010001", "/doklady/PD0001-001", "/denik/D0999-0001/priloha"):
        assert ready.get(path).status_code == 404, path
    for path in ("/denik/-1/smazat", "/denik/20250001/smazat", "/denik/D%C2%B2%C2%B2-1/smazat"):
        assert ready.post(path, data={"csrf_token": token(ready)}).status_code in (303, 404)


# -- contacts ----------------------------------------------------------------------------


def test_contact_with_invalid_ares_date_is_saved_as_typed_by_hand(ready: TestClient) -> None:
    resp = ready.post(
        "/kontakty/novy",
        data={
            "csrf_token": token(ready),
            "typ": "odběratel",
            "nazev": "Ruční kontakt",
            "ares_aktualizovano": "x",
        },
    )
    assert resp.status_code == 303
    kontakt = resp.headers["location"].rsplit("/", 1)[1]
    stored = ready.app.state.storage.table(KONTAKTY_SCHEMA).get(kontakt)  # type: ignore[attr-defined]
    assert stored["ares_aktualizovano"] is None


def test_contact_edit_refuses_duplicate_ico(ready: TestClient) -> None:
    first = new_contact(ready, nazev="Ministerstvo", ico="00006947")
    second = new_contact(ready, nazev="Jiný odběratel")
    resp = ready.post(
        f"/kontakty/{second}",
        data={"csrf_token": token(ready), "typ": "odběratel", "nazev": "Jiný", "ico": "6947"},
    )
    assert resp.status_code == 400
    assert "IČO 00006947 už máte" in resp.text and first in resp.text
    # Saving the contact that has the IČO itself is fine.
    resp = ready.post(
        f"/kontakty/{first}",
        data={"csrf_token": token(ready), "typ": "obojí", "nazev": "MF", "ico": "00006947"},
    )
    assert resp.status_code == 303


def test_ares_on_contact_detail_does_not_warn_about_itself(ready: TestClient) -> None:
    first = new_contact(ready, nazev="Ministerstvo", ico="00006947")
    page = ready.get(f"/kontakty/{first}").text
    assert f'name="id" value="{first}"' in page
    own = ready.get(f"/kontakty/ares?ico=00006947&id={first}").text
    assert "už máte" not in own
    other = ready.get("/kontakty/ares?ico=00006947").text
    assert "už máte" in other


# -- e-mail ------------------------------------------------------------------------------


def test_subject_with_line_breaks_is_sent_on_one_line(
    ready: TestClient, fake_mailer: FakeMailer
) -> None:
    cislo = issue(ready, new_contact(ready))
    resp = ready.post(
        f"/faktury/{cislo}/odeslat",
        data={
            "csrf_token": token(ready),
            "komu": "petr@example.cz",
            "predmet": "Faktura\r\nBcc: x@example.cz",
            "text": "Dobrý den",
        },
    )
    assert resp.status_code == 303
    message = fake_mailer.sent[-1]
    assert message["Subject"] == "Faktura Bcc: x@example.cz"
    assert message["Bcc"] is None


# -- wizard ------------------------------------------------------------------------------


def test_numbering_step_with_absurd_values(client: TestClient) -> None:
    set_password(client)
    resp = client.post(
        "/pruvodce/rada",
        data={
            "csrf_token": token(client),
            "format_cisla": "N" * 5000,
            "pocatecni_cislo": "x",
            "splatnost_dni": "²",
            "text_dph": "Nejsem plátce DPH.",
        },
    )
    assert resp.status_code == 400
    for msg in ("Neznámý formát", "Počáteční číslo", "Splatnost"):
        assert msg in resp.text


def test_wizard_cannot_be_completed_without_company_and_account(client: TestClient) -> None:
    set_password(client)
    data = {
        "csrf_token": token(client),
        "format_cisla": "RRRRNNNN",
        "pocatecni_cislo": "1",
        "splatnost_dni": "14",
        "text_dph": "Nejsem plátce DPH.",
    }
    resp = client.post("/pruvodce/rada", data=data)
    assert resp.status_code == 400 and "krok Firma" in resp.text
    # Every other page leads to the step with missing data.
    for path in ("/", "/faktury/nova", "/nastaveni", "/kontakty"):
        assert client.get(path).headers["location"] == "/pruvodce/firma", path
    assert client.get("/faktury", headers={"HX-Request": "true"}).headers["HX-Redirect"] == (
        "/pruvodce/firma"
    )
    client.post(
        "/pruvodce/firma",
        data={
            "csrf_token": token(client),
            "nazev": "Jan Testovací",
            "ico": "00006947",
            "ulice": "Testovací 1",
            "mesto": "Praha 1",
            "psc": "11800",
        },
    )
    assert client.get("/faktury/nova").headers["location"] == "/pruvodce/banka"
    resp = client.post("/pruvodce/rada", data=data)
    assert resp.status_code == 400 and "krok Bankovní účet" in resp.text
    client.post("/pruvodce/banka", data={"csrf_token": token(client), "ucet": "2000145399/0800"})
    assert client.get("/faktury/nova").headers["location"] == "/pruvodce/rada"
    assert client.post("/pruvodce/rada", data=data).status_code == 303
    assert client.get("/faktury/nova").status_code == 200
    # Settings still edit the steps of a finished wizard.
    assert client.get("/nastaveni").status_code == 200
    resp = client.post("/pruvodce/rada", data={**data, "splatnost_dni": "30"})
    assert resp.status_code == 303


def test_setup_code_attempts_are_limited(client: TestClient) -> None:
    csrf = get_csrf(client, "/pruvodce/heslo")

    def attempt(kod: str) -> int:
        return client.post(
            "/pruvodce/heslo",
            data={"csrf_token": csrf, "kod": kod, "heslo": PASSWORD, "heslo2": PASSWORD},
        ).status_code

    for _ in range(10):
        assert attempt("SPATNY") == 400
    resp = client.post(
        "/pruvodce/heslo",
        data={"csrf_token": csrf, "kod": SETUP_TOKEN, "heslo": PASSWORD, "heslo2": PASSWORD},
    )
    assert resp.status_code == 429 and "Zkuste to znovu za 15 minut" in resp.text
    assert not client.app.state.passwords.is_set()  # type: ignore[attr-defined]


def test_setup_code_limit_lifts_after_the_window(client: TestClient) -> None:
    clock = [0.0]
    throttle = client.app.state.setup_throttle  # type: ignore[attr-defined]
    throttle._clock = lambda: clock[0]
    for _ in range(10):
        throttle.record_failure("setup")
    assert throttle.is_blocked("setup")
    clock[0] = 15 * 60 + 1
    assert not throttle.is_blocked("setup")
    set_password(client)


# -- year lock ---------------------------------------------------------------------------


@pytest.mark.parametrize("rok", ["-1", "0", "9999999999999", "١٢٣", "1950", str(TODAY.year + 1)])
def test_only_years_of_the_records_can_be_locked(ready: TestClient, rok: str) -> None:
    data_dir = ready.app.state.storage.data_dir  # type: ignore[attr-defined]
    before = sorted(p.name for p in data_dir.iterdir())
    resp = ready.post("/nastaveni/zamek", data={"csrf_token": token(ready), "rok": rok})
    assert resp.status_code == 303
    assert sorted(p.name for p in data_dir.iterdir()) == before
    assert ready.app.state.storage.locked_years() == []  # type: ignore[attr-defined]
    if "zamek_neplatny" in resp.headers["location"]:
        page = ready.get(resp.headers["location"]).text
        assert "Uzamknout jde jen rok" in page and str(TODAY.year) in page


def test_year_of_the_records_can_be_locked(ready: TestClient) -> None:
    resp = ready.post("/nastaveni/zamek", data={"csrf_token": token(ready), "rok": "2026"})
    assert "ulozeno" in resp.headers["location"]
    assert ready.app.state.storage.locked_years() == [2026]  # type: ignore[attr-defined]


# -- uploads -----------------------------------------------------------------------------


def test_files_over_the_upload_limit_are_named_not_dropped(ready: TestClient) -> None:
    files = [("soubory", (f"uctenka-{i:02d}.png", PNG_1PX, "image/png")) for i in range(52)]
    resp = ready.post("/doklady/nahrat", data={"csrf_token": token(ready)}, files=files)
    assert resp.status_code == 400
    assert "nejvýš 50 souborů" in resp.text
    assert "uctenka-50.png, uctenka-51.png" in resp.text
    assert "uctenka-49.png" not in resp.text
    assert "Nahráno dokladů: 50" in resp.text


# -- amounts -----------------------------------------------------------------------------


def test_absurd_invoice_amounts_are_refused(ready: TestClient) -> None:
    kontakt = new_contact(ready)
    base = {
        "csrf_token": token(ready),
        "kontakt_id": kontakt,
        "datum_vystaveni": TODAY.isoformat(),
        "datum_splatnosti": (TODAY + timedelta(days=14)).isoformat(),
        "popis": "Práce",
        "mnozstvi": "1",
        "jednotka": "ks",
    }
    resp = ready.post("/faktury/nova", data={**base, "cena": "99 999 999 999"})
    assert resp.status_code == 400 and "nejvyšší povolená částka 99" in resp.text
    resp = ready.post("/faktury/nova", data={**base, "mnozstvi": "3", "cena": "50 000 000"})
    assert resp.status_code == 400 and "Celková částka faktury je vyšší" in resp.text
    resp = ready.post("/faktury/nova", data={**base, "cena": "1 234,567"})
    assert resp.status_code == 400


def test_invoice_over_the_qr_limit_says_why_there_is_no_qr(ready: TestClient) -> None:
    cislo = issue(
        ready,
        new_contact(ready),
        popis="Stavba",
        mnozstvi="1",
        jednotka="ks",
        cena="45 000 000",
    )
    page = ready.get(f"/faktury/{cislo}").text
    assert "QR kód pro platbu není k dispozici" in page and "9 999 999,99" in page
    assert f"/faktury/{cislo}/qr.svg" not in page


# -- received documents --------------------------------------------------------------------


def test_received_document_validation(ready: TestClient) -> None:
    resp = ready.post(
        "/doklady/novy",
        data=confirm_data(
            ready,
            datum_vystaveni="0001-01-01",
            datum_splatnosti="9999-01-01",
            castka="1 234,567",
        ),
    )
    assert resp.status_code == 400
    for msg in ("nesmyslný rok", "dvě desetinná místa"):
        assert msg in resp.text
    resp = ready.post("/doklady/novy", data=confirm_data(ready, vs="12A", ucet="123/45"))
    assert resp.status_code == 400
    for msg in ("jen číslice", "Účet dodavatele"):
        assert msg in resp.text
    resp = ready.post(
        "/doklady/novy",
        data=confirm_data(
            ready,
            datum_vystaveni=TODAY.isoformat(),
            datum_splatnosti=(TODAY - timedelta(days=1)).isoformat(),
            vs="12345678901",
        ),
    )
    assert resp.status_code == 400
    assert "splatnosti nesmí být dřív" in resp.text and "nejvýš 10" in resp.text
    ok = ready.post(
        "/doklady/novy",
        data=confirm_data(ready, vs="2027000123", ucet="CZ65 0800 0000 1920 0014 5399"),
    )
    assert ok.status_code == 303, ok.text


def test_journal_text_names_the_supplier_once(ready: TestClient) -> None:
    resp = ready.post(
        "/doklady/novy",
        data=confirm_data(ready, popis="Nákup – Díly Vzor s.r.o.", uhrazeno="1"),
    )
    assert resp.status_code == 303
    page = ready.get(f"/denik?rok={TODAY.year}").text
    assert "Nákup – Díly Vzor s.r.o. – Díly Vzor s.r.o." not in page
    assert "Nákup – Díly Vzor s.r.o." in page


# -- assets ------------------------------------------------------------------------------


def test_asset_dates_and_document_are_checked(ready: TestClient) -> None:
    data = {
        "csrf_token": token(ready),
        "nazev": "Dodávka",
        "datum_porizeni": "0001-03-01",
        "vstupni_cena": "300 000",
        "odpisova_skupina": "2",
        "zpusob_odpisu": "rovnoměrný",
        "doklad_id": "",
    }
    resp = ready.post("/majetek/novy", data=data)
    assert resp.status_code == 400 and "nesmyslný rok" in resp.text
    resp = ready.post(
        "/majetek/novy",
        data={**data, "datum_porizeni": f"{TODAY.year}-01-02", "doklad_id": "PD2026-999"},
    )
    assert resp.status_code == 400 and "PD2026-999 v přijatých dokladech není" in resp.text
    resp = ready.post("/majetek/novy", data={**data, "datum_porizeni": f"{TODAY.year}-01-02"})
    assert resp.status_code == 303
    aid = resp.headers["location"].rsplit("/", 1)[1]
    resp = ready.post(
        f"/majetek/{aid}/vyradit",
        data={
            "csrf_token": token(ready),
            "datum_vyrazeni": (TODAY + timedelta(days=1)).isoformat(),
            "zpusob_vyrazeni": "prodej",
        },
    )
    assert resp.status_code == 400 and "vyřazení nesmí být v budoucnosti" in resp.text


# -- control characters ------------------------------------------------------------------


def test_control_characters_never_reach_the_csv(ready: TestClient, fake_ares: FakeAres) -> None:
    kontakt = new_contact(ready, nazev="Jana\x00Vzorová\x1b", poznamka="řádek 1\r\nřádek 2\x0b")
    raw = (ready.app.state.storage.data_dir / "kontakty.csv").read_text(encoding="utf-8")  # type: ignore[attr-defined]
    assert "\x00" not in raw and "\x1b" not in raw and "\x0b" not in raw
    page = ready.get(f"/kontakty/{kontakt}").text
    assert "JanaVzorová" in page and "řádek 1" in page
