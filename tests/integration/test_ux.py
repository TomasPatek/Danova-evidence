"""UX of the second audit round: confirmations, locked year, settings, labels, navigation."""

from __future__ import annotations

import html
import re
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from app.web.templating import journal_url, nav_section
from tests.conftest import PNG_1PX, complete_wizard, get_csrf, set_password
from tests.integration.test_banka import AIRBANK, use_airbank_account
from tests.integration.test_fakturace import issue, new_contact, new_job

TODAY = date.today()
YEAR = TODAY.year


@pytest.fixture
def ready(client: TestClient) -> TestClient:
    complete_wizard(client)
    return client


def token(client: TestClient) -> str:
    return get_csrf(client, "/nastaveni")


def lock(client: TestClient, year: int = YEAR) -> None:
    resp = client.post("/nastaveni/zamek", data={"csrf_token": token(client), "rok": str(year)})
    assert resp.status_code == 303


def confirms(page: str) -> list[str]:
    return [html.unescape(m) for m in re.findall(r'data-confirm="([^"]*)"', page)]


# -- navigation and labels ---------------------------------------------------------


@pytest.mark.parametrize(
    ("path", "section"),
    [
        ("/", "/"),
        ("/faktury/nova", "/faktury"),
        ("/doklady", "/doklady"),
        ("/prehledy", "/denik"),
        ("/majetek/novy", "/denik"),
        ("/posta", "/banka"),
        ("/pruvodce/firma", "/nastaveni"),
        ("/zaloha", "/nastaveni"),
    ],
)
def test_nav_section(path: str, section: str) -> None:
    assert nav_section(path) == section


def test_menu_marks_current_section(ready: TestClient) -> None:
    page = ready.get("/prehledy").text
    assert re.findall(r'<a href="([^"]+)" aria-current="page"', page) == ["/denik"]
    page = ready.get("/kontakty/novy").text
    assert re.findall(r'<a href="([^"]+)" aria-current="page"', page) == ["/kontakty"]


def test_invoice_states_have_diacritics(ready: TestClient) -> None:
    kontakt = new_contact(ready)
    cislo = issue(ready, kontakt)
    detail = ready.get(f"/faktury/{cislo}").text
    assert '<span class="badge badge-vystavena">vystavená</span>' in detail
    ready.post(f"/faktury/{cislo}/storno", data={"csrf_token": token(ready), "duvod": "Omyl"})
    assert ">stornovaná</span>" in ready.get("/faktury").text
    assert ">stornovaná</span>" in ready.get(f"/kontakty/{kontakt}").text


def test_invoice_detail_shows_job_once(ready: TestClient) -> None:
    kontakt = new_contact(ready)
    job = new_job(ready, kontakt, nazev="Oprava komína")
    cislo = issue(ready, kontakt, zakazka=job)
    page = ready.get(f"/faktury/{cislo}").text
    # Once as a link; the change form waits behind "Změnit".
    assert page.count(f">{job} Oprava komína</a>") == 1
    assert re.search(r"<details class=\"inline-details\">\s*<summary>Změnit</summary>", page)


def test_payment_links_to_its_journal_row() -> None:
    row = {"id": "D2026-0007", "datum_uhrady": date(2026, 11, 20)}
    assert journal_url(row) == "/denik?rok=2026&mesic=11#D2026-0007"


def test_invoice_payment_link_opens_its_month(ready: TestClient) -> None:
    cislo = issue(ready, new_contact(ready))
    ready.post(
        f"/faktury/{cislo}/uhrazena",
        data={"csrf_token": token(ready), "datum_uhrady": TODAY.isoformat()},
    )
    page = ready.get(f"/faktury/{cislo}").text
    m = re.search(r'V deníku: <a href="([^"]+)"', page)
    assert m is not None
    link = html.unescape(m.group(1))
    assert link.startswith(f"/denik?rok={YEAR}&mesic={TODAY.month}#D{YEAR}-")
    row_id = link.rsplit("#", 1)[1]
    assert f'<tr id="{row_id}">' in ready.get(link.split("#")[0]).text


# -- confirmations ------------------------------------------------------------------


def test_irreversible_actions_ask_first(ready: TestClient) -> None:
    kontakt = new_contact(ready, nazev="Pavel Smazatelný")
    assert any("Pavel Smazatelný" in c for c in confirms(ready.get(f"/kontakty/{kontakt}").text))
    assert any("Uzamknout rok {rok}" in c for c in confirms(ready.get("/nastaveni").text))

    cislo = issue(ready, kontakt)
    ready.post(
        f"/faktury/{cislo}/uhrazena",
        data={"csrf_token": token(ready), "datum_uhrady": TODAY.isoformat()},
    )
    texts = confirms(ready.get(f"/faktury/{cislo}").text)
    assert any(f"faktury {cislo}" in t and "spárované z banky" in t for t in texts)

    ready.post(
        "/denik/prevod",
        data={
            "csrf_token": token(ready),
            "datum": TODAY.isoformat(),
            "smer": "do-pokladny",
            "castka": "500",
        },
    )
    texts = confirms(ready.get("/denik").text)
    assert any("druhá strana převodu" in t for t in texts)


def test_journal_delete_is_not_hidden_on_phone(ready: TestClient) -> None:
    ready.post(
        "/denik/novy",
        data={
            "csrf_token": token(ready),
            "smer": "výdaj",
            "ucet": "hotovost",
            "datum": TODAY.isoformat(),
            "castka": "120",
            "kategorie": "19",
            "popis": "Známky",
        },
    )
    page = ready.get("/denik").text
    cell = re.search(
        r'<td class="([^"]*)">[^<]*<form method="post" action="/denik/[^"]+/smazat"', page
    )
    assert cell is not None and "hide-mobile" not in cell.group(1)
    assert any("Známky" in t and "nejde vrátit" in t for t in confirms(page))


# -- locked year: the form comes back filled in ---------------------------------------------


def test_locked_year_keeps_invoice_form(ready: TestClient) -> None:
    kontakt = new_contact(ready)
    lock(ready)
    resp = ready.post(
        "/faktury/nova",
        data={
            "csrf_token": token(ready),
            "kontakt_id": kontakt,
            "zakazka_id": "",
            "datum_vystaveni": TODAY.isoformat(),
            "datum_splatnosti": (TODAY + timedelta(days=14)).isoformat(),
            "poznamka": "Poznámka k zamčenému roku",
            "popis": ["Výměna žlabu", ""],
            "mnozstvi": ["2", "1"],
            "jednotka": ["m", "ks"],
            "cena": ["990", ""],
        },
    )
    assert resp.status_code == 409
    assert f"Rok {YEAR} je uzamčený" in resp.text
    assert 'value="Výměna žlabu"' in resp.text
    assert "Poznámka k zamčenému roku" in resp.text


def test_locked_year_keeps_journal_and_document_forms(ready: TestClient) -> None:
    lock(ready)
    resp = ready.post(
        "/denik/novy",
        data={
            "csrf_token": token(ready),
            "smer": "výdaj",
            "ucet": "hotovost",
            "datum": TODAY.isoformat(),
            "castka": "345",
            "kategorie": "19",
            "popis": "Kancelářské potřeby",
        },
    )
    assert resp.status_code == 409
    assert "je uzamčený" in resp.text and 'value="Kancelářské potřeby"' in resp.text
    assert "<form" in resp.text  # the form, not a bare error page

    resp = ready.post(
        "/doklady/novy",
        data={
            "csrf_token": token(ready),
            "typ": "účtenka",
            "dodavatel_nazev": "Papírnictví Vzor",
            "datum_vystaveni": TODAY.isoformat(),
            "castka": "89",
            "kategorie": "19",
            "zpusob_uhrady": "hotovost",
            "uhrazeno": "1",
            "datum_uhrady": TODAY.isoformat(),
        },
    )
    assert resp.status_code == 409
    assert "je uzamčený" in resp.text and 'value="Papírnictví Vzor"' in resp.text


def test_locked_year_keeps_payment_form(ready: TestClient) -> None:
    cislo = issue(ready, new_contact(ready))
    lock(ready)
    resp = ready.post(
        f"/faktury/{cislo}/uhrazena",
        data={
            "csrf_token": token(ready),
            "datum_uhrady": TODAY.isoformat(),
            "castka": "100,00",
            "zpusob_uhrady": "hotovost",
            "kod_transakce": "ABC123",
        },
    )
    assert resp.status_code == 409
    assert "je uzamčený" in resp.text
    assert 'value="100,00"' in resp.text and 'value="ABC123"' in resp.text
    assert '<option value="hotovost" selected>' in resp.text


def test_photo_rejected_in_locked_year_shows_message(ready: TestClient) -> None:
    lock(ready)
    resp = ready.post(
        "/doklady/nahrat",
        data={"csrf_token": token(ready), "zdroj": "foto"},
        files=[("soubory", ("uctenka.png", PNG_1PX, "image/png"))],
    )
    assert resp.status_code == 400
    assert "je uzamčený" in resp.text
    # Back in the browser returns to the list, not to a resent upload.
    assert 'data-replace-url="/doklady?filtr=kontrola"' in resp.text


def test_dashboard_photo_button_opens_camera(ready: TestClient) -> None:
    page = ready.get("/").text
    form = re.search(r'<form method="post" action="/doklady/nahrat"[^>]*>(.*?)</form>', page, re.S)
    assert form is not None and "data-autosubmit" in form.group(0)
    assert 'capture="environment"' in form.group(1)


# -- settings and the setup wizard ---------------------------------------------------------


@pytest.mark.parametrize(
    ("path", "data"),
    [
        (
            "/pruvodce/firma",
            {
                "nazev": "Jan Upravený",
                "ico": "00006947",
                "ulice": "Nová 2",
                "mesto": "Brno",
                "psc": "60200",
            },
        ),
        ("/pruvodce/banka", {"ucet": "19-2000145399/0800"}),
        ("/pruvodce/vzhled", {"primary": "#334455", "accent": "#ffcc00"}),
        (
            "/pruvodce/rada",
            {
                "format_cisla": "RRRRNNNN",
                "pocatecni_cislo": "1",
                "splatnost_dni": "21",
                "text_dph": "Nejsem plátce DPH.",
            },
        ),
        ("/pruvodce/posta", {}),
    ],
)
def test_settings_edit_returns_to_settings(
    ready: TestClient, path: str, data: dict[str, str]
) -> None:
    page = ready.get(path).text
    assert "Zpět do Nastavení" in page and 'class="steps"' not in page
    resp = ready.post(path, data={"csrf_token": token(ready), **data})
    assert resp.status_code == 303
    assert resp.headers["location"] == "/nastaveni?ulozeno=1"


def test_wizard_steps_are_links_with_back(client: TestClient) -> None:
    set_password(client)
    page = client.get("/pruvodce/banka").text
    assert '<a href="/pruvodce/firma">Firma</a>' in page
    assert '<a href="/pruvodce/heslo">' not in page  # closed once the password is set
    assert '<a class="button" href="/pruvodce/firma">← Zpět</a>' in page
    assert '/pruvodce/evidence">' not in page  # later steps are not links yet
    # A step shown again with errors replaces its history entry (no resend on Back).
    resp = client.post(
        "/pruvodce/banka", data={"csrf_token": get_csrf(client, "/pruvodce/banka"), "ucet": "1"}
    )
    assert resp.status_code == 400
    assert 'data-replace-url="/pruvodce/banka"' in resp.text
    assert "data-replace-url" not in client.get("/pruvodce/banka").text


# -- forms keep what was typed ---------------------------------------------------------------


def test_contact_heading_survives_empty_name(ready: TestClient) -> None:
    kontakt = new_contact(ready, nazev="Marie Původní")
    resp = ready.post(
        f"/kontakty/{kontakt}",
        data={"csrf_token": token(ready), "typ": "odběratel", "nazev": "", "psc": "60200"},
    )
    assert resp.status_code == 400
    assert "<h1>Marie Původní</h1>" in resp.text


def test_cancel_reason_is_kept_after_error(ready: TestClient) -> None:
    cislo = issue(ready, new_contact(ready))
    lock(ready)
    resp = ready.post(
        f"/faktury/{cislo}/storno",
        data={"csrf_token": token(ready), "duvod": "Duplicitní faktura"},
    )
    assert resp.status_code == 409
    assert 'name="duvod" value="Duplicitní faktura"' in resp.text


def test_unmatching_a_bank_payment_asks_first(ready: TestClient) -> None:
    use_airbank_account(ready)
    cislo = issue(ready, new_contact(ready))
    data = (AIRBANK / "prichozi-uhrada.eml").read_bytes().replace(b"20260001", cislo.encode())
    ready.post(
        "/banka/nahrat",
        data={"csrf_token": token(ready)},
        files=[("soubory", ("n.eml", data, "message/rfc822"))],
    )
    texts = confirms(ready.get("/banka?filtr=vse").text)
    assert any(
        t.startswith("Zrušit spárování platby +") and f"s fakturou {cislo}" in t for t in texts
    ), texts
