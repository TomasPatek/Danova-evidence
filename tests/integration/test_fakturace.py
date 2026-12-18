"""Phase 1 through the web UI: contacts, jobs, invoices, PDF, ISDOC, e-mail."""

from __future__ import annotations

import io
import re
from datetime import date, timedelta
from pathlib import Path

import pdfplumber
import pytest
from fastapi.testclient import TestClient
from lxml import etree
from pyzbar.pyzbar import decode

from app.contacts import KONTAKTY_SCHEMA
from app.storage.csvformat import ColumnKind
from tests.conftest import FakeAres, FakeMailer, complete_wizard, get_csrf

XSD = Path(__file__).parents[1] / "fixtures" / "isdoc" / "isdoc-invoice-6.0.2.xsd"
TODAY = date.today()


@pytest.fixture
def ready(client: TestClient) -> TestClient:
    complete_wizard(client)
    return client


def token(client: TestClient) -> str:
    return get_csrf(client, "/nastaveni")


def new_contact(client: TestClient, **fields: str) -> str:
    data = {
        "csrf_token": token(client),
        "typ": "odběratel",
        "nazev": "Petr Zákazník",
        "ico": "",
        "dic": "",
        "ulice": "Dlouhá 1",
        "mesto": "Brno",
        "psc": "60200",
        "email": "petr@example.cz",
        "telefon": "",
        "poznamka": "",
        **fields,
    }
    resp = client.post("/kontakty/novy", data=data)
    assert resp.status_code == 303, resp.text
    return resp.headers["location"].rsplit("/", 1)[1]


def new_job(client: TestClient, kontakt: str, **fields: str) -> str:
    data = {
        "csrf_token": token(client),
        "kontakt_id": kontakt,
        "nazev": "Oprava střechy",
        "adresa_realizace": "Dlouhá 1, Brno",
        "stav": "rozpracováno",
        "datum_zalozeni": TODAY.isoformat(),
        "datum_dokonceni": "",
        "poznamka": "",
        **fields,
    }
    resp = client.post("/zakazky/nova", data=data)
    assert resp.status_code == 303, resp.text
    return resp.headers["location"].rsplit("/", 1)[1]


def issue(client: TestClient, kontakt: str, zakazka: str = "", **extra: object) -> str:
    data: dict[str, object] = {
        "csrf_token": token(client),
        "kontakt_id": kontakt,
        "zakazka_id": zakazka,
        "datum_vystaveni": TODAY.isoformat(),
        "datum_splatnosti": (TODAY + timedelta(days=14)).isoformat(),
        "poznamka": "Děkuji za zakázku.",
        "popis": ["Práce na střeše", "Střešní krytina", ""],
        "mnozstvi": ["8", "1,5", "1"],
        "jednotka": ["hod", "m²", "ks"],
        "cena": ["450", "333,33", ""],
        **extra,
    }
    resp = client.post("/faktury/nova", data=data)
    assert resp.status_code == 303, resp.text
    return resp.headers["location"].split("/")[2].split("?")[0]


# -- access ------------------------------------------------------------------


@pytest.mark.parametrize(
    "path",
    ["/kontakty", "/kontakty/novy", "/zakazky", "/zakazky/nova", "/faktury", "/faktury/nova"],
)
def test_pages_need_login(client: TestClient, path: str) -> None:
    complete_wizard(client)
    client.cookies.clear()
    resp = client.get(path)
    assert resp.status_code == 303
    assert "/prihlaseni" in resp.headers["location"]


def test_post_without_csrf_is_rejected(ready: TestClient) -> None:
    resp = ready.post("/kontakty/novy", data={"nazev": "X", "typ": "odběratel"})
    assert resp.status_code == 403


# -- contacts ----------------------------------------------------------------


def test_contact_from_ares(ready: TestClient) -> None:
    resp = ready.get("/kontakty/ares", params={"ico": "00006947", "typ": "odběratel"})
    assert "Ministerstvo financí" in resp.text
    assert 'name="ares_aktualizovano"' in resp.text
    resp = ready.get("/kontakty/ares", params={"ico": "12345678"})
    assert "kontrolní součet" in resp.text
    resp = ready.get("/kontakty/ares", params={"ico": "27074358"})
    assert "neexistuje" in resp.text


def test_contact_ares_down_is_reported(ready: TestClient, fake_ares: FakeAres) -> None:
    fake_ares.down = True
    assert "nedostupný" in ready.get("/kontakty/ares", params={"ico": "00006947"}).text


def test_contact_create_edit_refresh_delete(ready: TestClient, fake_ares: FakeAres) -> None:
    cid = new_contact(ready, ico="00006947", nazev="Staré jméno", ares_aktualizovano="2026-01-02")
    assert cid == "K0001"
    page = ready.get(f"/kontakty/{cid}").text
    assert "Staré jméno" in page
    assert "Naposledy 2. 1. 2026" in page

    # Duplicate IČO is reported.
    resp = ready.post(
        "/kontakty/novy",
        data={
            "csrf_token": token(ready),
            "typ": "odběratel",
            "nazev": "Dvojník",
            "ico": "00006947",
        },
    )
    assert resp.status_code == 400
    assert "už existuje" in resp.text

    resp = ready.post(
        f"/kontakty/{cid}",
        data={
            "csrf_token": token(ready),
            "typ": "obojí",
            "nazev": "Nové jméno",
            "ico": "00006947",
            "email": "spatne",
        },
    )
    assert resp.status_code == 400
    assert "E-mail" in resp.text
    resp = ready.post(
        f"/kontakty/{cid}",
        data={"csrf_token": token(ready), "typ": "obojí", "nazev": "Nové jméno", "ico": "00006947"},
    )
    assert resp.status_code == 303
    assert "Nové jméno" in ready.get("/kontakty").text

    resp = ready.post(f"/kontakty/{cid}/ares", data={"csrf_token": token(ready)})
    assert "Ministerstvo financí" in resp.text
    assert "aktualizovány z ARES" in resp.text

    resp = ready.post(f"/kontakty/{cid}/smazat", data={"csrf_token": token(ready)})
    assert resp.status_code == 303
    assert ready.get(f"/kontakty/{cid}").status_code == 404


def test_contact_search_and_filter(ready: TestClient) -> None:
    new_contact(ready, nazev="Alfa s.r.o.")
    new_contact(ready, nazev="Beta dodavatel", typ="dodavatel", email="beta@example.cz")
    page = ready.get("/kontakty", params={"q": "alfa"}).text
    assert "Alfa s.r.o." in page and "Beta dodavatel" not in page
    page = ready.get("/kontakty", params={"typ": "dodavatel"}).text
    assert "Beta dodavatel" in page and "Alfa s.r.o." not in page


def test_contact_with_invoice_cannot_be_deleted(ready: TestClient) -> None:
    cid = new_contact(ready)
    issue(ready, cid)
    resp = ready.post(f"/kontakty/{cid}/smazat", data={"csrf_token": token(ready)})
    assert resp.status_code == 400
    assert "nejde smazat" in resp.text


def _received_doc(client: TestClient, kontakt_id: str, year: int = 2025) -> None:
    from app.received import DOKLADY_SCHEMA

    storage = client.app.state.storage  # type: ignore[attr-defined]
    row = {c.name: "" if c.kind is ColumnKind.TEXT else None for c in DOKLADY_SCHEMA.columns}
    row.update(id=f"PD{year}-001", kontakt_id=kontakt_id)
    storage.table(DOKLADY_SCHEMA, year).insert(row)


def test_contact_with_received_document_cannot_be_deleted(ready: TestClient) -> None:
    cid = new_contact(ready, typ="dodavatel")
    _received_doc(ready, cid, year=2025)  # an older year than the current one
    resp = ready.post(f"/kontakty/{cid}/smazat", data={"csrf_token": token(ready)})
    assert resp.status_code == 400
    assert "nejde smazat" in resp.text
    assert ready.get(f"/kontakty/{cid}").status_code == 200


def test_deleted_contact_id_is_never_reused(ready: TestClient) -> None:
    from app.ingest.templates import SupplierTemplates

    new_contact(ready, nazev="První")
    second = new_contact(ready, nazev="Druhý")
    templates = SupplierTemplates(ready.app.state.storage.data_dir)  # type: ignore[attr-defined]
    templates.learn("00006947", {"kontakt_id": second, "kategorie": 17})
    resp = ready.post(f"/kontakty/{second}/smazat", data={"csrf_token": token(ready)})
    assert resp.status_code == 303
    # The supplier template no longer assigns mail to the deleted contact...
    assert templates.get("00006947") == {"kategorie": 17}
    # ...and its id is not handed out to the next contact.
    assert new_contact(ready, nazev="Třetí") == "K0003"


def test_contact_edit_keeps_type_changed_meanwhile(ready: TestClient) -> None:
    cid = new_contact(ready, nazev="Petr")
    page = ready.get(f"/kontakty/{cid}").text
    assert 'name="puvodni_typ" value="odběratel"' in page
    # While the form is open, the mail job turns the customer into a supplier as well.
    ready.app.state.storage.table(KONTAKTY_SCHEMA).update(cid, {"typ": "obojí"})  # type: ignore[attr-defined]
    fields = {
        "typ": "odběratel",
        "nazev": "Petr Nový",
        "ulice": "Dlouhá 1",
        "mesto": "Brno",
        "psc": "60200",
        "email": "petr@example.cz",
    }
    orig = {f"puvodni_{k}": v for k, v in fields.items()} | {"puvodni_nazev": "Petr"}
    resp = ready.post(f"/kontakty/{cid}", data={"csrf_token": token(ready), **fields, **orig})
    assert resp.status_code == 303
    rec = ready.app.state.storage.table(KONTAKTY_SCHEMA).get(cid)  # type: ignore[attr-defined]
    assert rec["nazev"] == "Petr Nový"
    assert rec["typ"] == "obojí"


def test_contact_save_and_continue(ready: TestClient) -> None:
    resp = ready.post(
        "/kontakty/novy",
        data={"csrf_token": token(ready), "typ": "odběratel", "nazev": "Rychlý", "dal": "faktura"},
    )
    assert resp.headers["location"] == "/faktury/nova?kontakt=K0001"


# -- jobs ----------------------------------------------------------------------


def test_job_create_and_warnings(ready: TestClient) -> None:
    cid = new_contact(ready)
    jid = new_job(ready, cid)
    assert jid == f"Z{TODAY.year}-001"
    assert new_job(ready, cid, nazev="Druhá") == f"Z{TODAY.year}-002"
    resp = ready.post(
        f"/zakazky/{jid}",
        data={
            "csrf_token": token(ready),
            "kontakt_id": cid,
            "nazev": "Oprava střechy",
            "stav": "dokončeno",
            "datum_zalozeni": TODAY.isoformat(),
        },
    )
    assert resp.status_code == 303
    detail = ready.get(f"/zakazky/{jid}").text
    assert "dokončená, ale nemá fakturu" in detail
    assert TODAY.isoformat() in detail  # completion date filled in automatically
    assert "Dokončené bez faktury" in ready.get("/").text


def test_job_validation(ready: TestClient) -> None:
    resp = ready.post(
        "/zakazky/nova",
        data={
            "csrf_token": token(ready),
            "kontakt_id": "K404",
            "nazev": "",
            "stav": "x",
            "datum_zalozeni": "zitra",
        },
    )
    assert resp.status_code == 400
    for msg in ("Vyberte zákazníka", "Vyplňte název", "Neznámý stav", "nemá platný tvar"):
        assert msg in resp.text


def test_new_job_prefills_address(ready: TestClient) -> None:
    cid = new_contact(ready)
    assert "Dlouhá 1, Brno" in ready.get("/zakazky/nova", params={"kontakt": cid}).text


# -- invoices --------------------------------------------------------------------


def test_issue_invoice_end_to_end(ready: TestClient, settings: object) -> None:
    cid = new_contact(ready)
    jid = new_job(ready, cid)
    form = ready.get("/faktury/nova", params={"zakazka": jid}).text
    assert f'value="{jid}" selected' in form
    assert (TODAY + timedelta(days=14)).isoformat() in form

    cislo = issue(ready, cid, jid)
    assert cislo == f"{TODAY.year}0001"
    detail = ready.get(f"/faktury/{cislo}").text
    assert "4\xa0100,00" in detail
    assert "vystavena" in detail
    assert f"/faktury/{cislo}/qr.svg" in detail
    assert "vyfakturováno" in ready.get(f"/zakazky/{jid}").text
    assert cislo in ready.get("/faktury").text


def test_invoice_pdf_contains_mandatory_data_and_readable_qr(ready: TestClient) -> None:
    cid = new_contact(ready, ico="00006947", nazev="Ministerstvo financí")
    cislo = issue(ready, cid)
    resp = ready.get(f"/faktury/{cislo}/pdf")
    assert resp.headers["content-type"] == "application/pdf"
    with pdfplumber.open(io.BytesIO(resp.content)) as pdf:
        assert len(pdf.pages) == 1
        page = pdf.pages[0]
        text = page.extract_text().replace("\xa0", " ")
        image = page.to_image(resolution=200).original
    for expected in (
        f"Faktura {cislo}",
        "Jan Testovací",  # supplier
        "IČO: 00006947",
        "Zapsán v živnostenském rejstříku.",
        "Ministerstvo financí",
        "Nejsem plátce DPH.",
        "19-2000145399/0800",
        "4 100,00 Kč",
        "Děkuji za zakázku.",
    ):
        assert expected in text, expected
    codes = decode(image)
    assert len(codes) == 1
    payload = codes[0].data.decode()
    assert payload.startswith("SPD*1.0*ACC:CZ6508000000192000145399*AM:4100.00*CC:CZK")
    assert f"*X-VS:{cislo}" in payload


def test_pdf_is_regenerated_when_missing(ready: TestClient, settings: object) -> None:
    cid = new_contact(ready)
    cislo = issue(ready, cid)
    pdf = Path(settings.data_dir) / cislo[:4] / "doklady" / f"{cislo}.pdf"  # type: ignore[attr-defined]
    assert pdf.exists()
    pdf.unlink()
    assert ready.get(f"/faktury/{cislo}/pdf").content.startswith(b"%PDF")
    assert pdf.exists()


def test_isdoc_is_valid(ready: TestClient) -> None:
    cid = new_contact(ready, ico="00006947", dic="CZ00006947")
    cislo = issue(ready, cid)
    resp = ready.get(f"/faktury/{cislo}/isdoc")
    assert "attachment" in resp.headers["content-disposition"]
    schema = etree.XMLSchema(etree.parse(str(XSD)))
    doc = etree.fromstring(resp.content)
    assert schema.validate(doc), schema.error_log
    ns = {"i": "http://isdoc.cz/namespace/2013"}
    assert doc.findtext("i:ID", namespaces=ns) == cislo
    assert doc.findtext("i:VATApplicable", namespaces=ns) == "false"
    assert doc.findtext("i:LegalMonetaryTotal/i:PayableAmount", namespaces=ns) == "4100.00"
    assert doc.findtext(".//i:VariableSymbol", namespaces=ns) == cislo
    assert len(doc.findall("i:InvoiceLines/i:InvoiceLine", namespaces=ns)) == 2


def test_isdoc_for_private_person_is_valid(ready: TestClient) -> None:
    cid = new_contact(ready)  # no IČO
    cislo = issue(ready, cid)
    schema = etree.XMLSchema(etree.parse(str(XSD)))
    assert schema.validate(etree.fromstring(ready.get(f"/faktury/{cislo}/isdoc").content))


def test_issue_form_errors_keep_input(ready: TestClient) -> None:
    cid = new_contact(ready)
    resp = ready.post(
        "/faktury/nova",
        data={
            "csrf_token": token(ready),
            "kontakt_id": cid,
            "datum_vystaveni": TODAY.isoformat(),
            "datum_splatnosti": TODAY.isoformat(),
            "popis": ["Práce", "Něco"],
            "mnozstvi": ["x", "1"],
            "jednotka": ["hod", "ks"],
            "cena": ["100", "abc"],
        },
    )
    assert resp.status_code == 400
    assert "Položka 1: množství není číslo" in resp.text
    assert "Položka 2: cena není platná" in resp.text
    assert 'value="Práce"' in resp.text
    assert ready.get("/faktury").text.count("/faktury/2") == 0


def test_issue_requires_lines(ready: TestClient) -> None:
    cid = new_contact(ready)
    resp = ready.post(
        "/faktury/nova",
        data={
            "csrf_token": token(ready),
            "kontakt_id": cid,
            "datum_vystaveni": TODAY.isoformat(),
            "datum_splatnosti": TODAY.isoformat(),
        },
    )
    assert resp.status_code == 400
    assert "aspoň jednu položku" in resp.text


def test_live_total_and_extra_row(ready: TestClient) -> None:
    resp = ready.post(
        "/faktury/soucet",
        data={
            "popis": ["A", "B", ""],
            "mnozstvi": ["2", "1,5", "1"],
            "jednotka": ["ks"] * 3,
            "cena": ["100", "10", ""],
        },
        headers={"X-CSRF-Token": token(ready)},
    )
    assert "215,00" in resp.text
    assert 'name="popis"' in ready.get("/faktury/radek").text


def test_pay_unpay_and_cancel(ready: TestClient) -> None:
    cid = new_contact(ready)
    jid = new_job(ready, cid)
    cislo = issue(ready, cid, jid)
    future = (TODAY + timedelta(days=1)).isoformat()
    resp = ready.post(
        f"/faktury/{cislo}/uhrazena", data={"csrf_token": token(ready), "datum_uhrady": future}
    )
    assert resp.status_code == 400
    assert "budoucnosti" in resp.text
    resp = ready.post(
        f"/faktury/{cislo}/uhrazena",
        data={"csrf_token": token(ready), "datum_uhrady": TODAY.isoformat()},
    )
    assert resp.status_code == 303
    assert "uhrazena" in ready.get(f"/faktury/{cislo}").text
    assert "uhrazeno" in ready.get(f"/zakazky/{jid}").text
    assert (
        ready.post(f"/faktury/{cislo}/neuhrazena", data={"csrf_token": token(ready)}).status_code
        == 303
    )

    resp = ready.post(f"/faktury/{cislo}/storno", data={"csrf_token": token(ready), "duvod": ""})
    assert resp.status_code == 400
    resp = ready.post(
        f"/faktury/{cislo}/storno", data={"csrf_token": token(ready), "duvod": "Omyl"}
    )
    assert resp.status_code == 303
    page = ready.get(f"/faktury/{cislo}").text
    assert "Stornováno: Omyl" in page
    assert "qr.svg" not in page
    assert ready.get(f"/faktury/{cislo}/qr.svg").status_code == 404
    # The number is kept: the next invoice continues the series.
    assert issue(ready, cid) == f"{TODAY.year}0002"


def test_assign_job_to_paid_invoice(ready: TestClient) -> None:
    cid = new_contact(ready)
    jid = new_job(ready, cid)
    first = issue(ready, cid)
    second = issue(ready, cid, jid)
    for cislo in (first, second):
        resp = ready.post(
            f"/faktury/{cislo}/uhrazena",
            data={"csrf_token": token(ready), "datum_uhrady": TODAY.isoformat()},
        )
        assert resp.status_code == 303
    detail = ready.get(f"/faktury/{first}").text
    assert f'action="/faktury/{first}/zakazka"' in detail
    assert f'<option value="{jid}">' in detail
    resp = ready.post(
        f"/faktury/{first}/zakazka", data={"csrf_token": token(ready), "zakazka_id": jid}
    )
    assert resp.status_code == 303
    assert resp.headers["location"] == f"/faktury/{first}?zakazka=1"
    job_page = ready.get(f"/zakazky/{jid}").text
    assert first in job_page and second in job_page
    assert "8\xa0200,00" in job_page  # both invoices counted
    assert "uhrazeno" in job_page
    # A third invoice for the paid job reopens it.
    issue(ready, cid, jid)
    assert "vyfakturováno" in ready.get(f"/zakazky/{jid}").text


def test_assign_job_of_other_customer_is_refused(ready: TestClient) -> None:
    cid = new_contact(ready)
    other = new_contact(ready, nazev="Jiný zákazník")
    jid = new_job(ready, other)
    cislo = issue(ready, cid)
    resp = ready.post(
        f"/faktury/{cislo}/zakazka", data={"csrf_token": token(ready), "zakazka_id": jid}
    )
    assert resp.status_code == 400
    assert "jinému zákazníkovi" in resp.text


def test_overdue_invoice_on_dashboard(ready: TestClient) -> None:
    cid = new_contact(ready)
    past = TODAY - timedelta(days=30)
    cislo = issue(
        ready,
        cid,
        datum_vystaveni=past.isoformat(),
        datum_splatnosti=(past + timedelta(days=14)).isoformat(),
    )
    home = ready.get("/").text
    assert "Po splatnosti" in home
    assert cislo in home
    assert "po splatnosti" in ready.get("/faktury").text


def test_send_invoice(ready: TestClient, fake_mailer: FakeMailer) -> None:
    cid = new_contact(ready)
    cislo = issue(ready, cid)
    form = ready.get(f"/faktury/{cislo}/odeslat").text
    assert 'value="petr@example.cz"' in form
    resp = ready.post(
        f"/faktury/{cislo}/odeslat",
        data={
            "csrf_token": token(ready),
            "komu": "petr@example.cz",
            "predmet": f"Faktura {cislo}",
            "text": "Dobrý den",
            "isdoc": "1",
        },
    )
    assert resp.status_code == 303
    (msg,) = fake_mailer.sent
    assert msg["To"] == "petr@example.cz"
    assert msg["Subject"] == f"Faktura {cislo}"
    assert "fakturace@example.cz" in msg["From"]
    names = [p.get_filename() for p in msg.iter_attachments()]
    assert names == [f"faktura-{cislo}.pdf", f"faktura-{cislo}.isdoc"]
    pdf = next(msg.iter_attachments()).get_content()
    assert pdf.startswith(b"%PDF")
    detail = ready.get(f"/faktury/{cislo}").text
    assert "odeslana" in detail
    assert "Odesláno" in detail


def test_send_failure_keeps_state(ready: TestClient, fake_mailer: FakeMailer) -> None:
    fake_mailer.fail = True
    cid = new_contact(ready)
    cislo = issue(ready, cid)
    resp = ready.post(
        f"/faktury/{cislo}/odeslat",
        data={"csrf_token": token(ready), "komu": "petr@example.cz", "predmet": "x", "text": ""},
    )
    assert resp.status_code == 400
    assert "nepovedlo" in resp.text
    assert re.search(r"badge-vystavena", ready.get(f"/faktury/{cislo}").text)


def test_send_without_smtp_explains_setup(ready: TestClient, fake_mailer: FakeMailer) -> None:
    fake_mailer.configured = False
    cid = new_contact(ready)
    cislo = issue(ready, cid)
    page = ready.get(f"/faktury/{cislo}/odeslat").text
    assert "není nastavené" in page
    assert "SMTP_" in page


def test_unknown_invoice_is_404(ready: TestClient) -> None:
    assert ready.get("/faktury/20269999").status_code == 404
    assert ready.get("/faktury/nesmysl/pdf").status_code == 404


def test_numbering_format_locked_after_first_invoice(ready: TestClient) -> None:
    issue(ready, new_contact(ready))
    resp = ready.post(
        "/pruvodce/rada",
        data={
            "csrf_token": token(ready),
            "format_cisla": "RRRRNNN",
            "pocatecni_cislo": "1",
            "splatnost_dni": "14",
            "text_dph": "Nejsem plátce DPH.",
        },
    )
    assert resp.status_code == 400
    assert "nejde změnit" in resp.text


# -- editing ---------------------------------------------------------------------


def edit_data(client: TestClient, kontakt: str, **extra: object) -> dict[str, object]:
    return {
        "csrf_token": token(client),
        "kontakt_id": kontakt,
        "zakazka_id": "",
        "datum_vystaveni": TODAY.isoformat(),
        "datum_splatnosti": (TODAY + timedelta(days=30)).isoformat(),
        "poznamka": "Opravená faktura",
        "popis": ["Práce na střeše", ""],
        "mnozstvi": ["10", "1"],
        "jednotka": ["hod", "ks"],
        "cena": ["450", ""],
        **extra,
    }


def test_edit_unsent_invoice(ready: TestClient) -> None:
    cid = new_contact(ready)
    cislo = issue(ready, cid)
    assert f"/faktury/{cislo}/upravit" in ready.get(f"/faktury/{cislo}").text
    form = ready.get(f"/faktury/{cislo}/upravit").text
    assert "Úprava faktury" in form
    assert 'value="333,33"' in form and 'value="1,5"' in form
    assert "už byla odeslána" not in form
    resp = ready.post(f"/faktury/{cislo}/upravit", data=edit_data(ready, cid))
    assert resp.status_code == 303
    assert resp.headers["location"] == f"/faktury/{cislo}?upraveno=1"
    detail = ready.get(f"/faktury/{cislo}?upraveno=1").text
    assert "4\xa0500,00" in detail
    assert "Faktura upravena" in detail
    with pdfplumber.open(io.BytesIO(ready.get(f"/faktury/{cislo}/pdf").content)) as pdf:
        text = pdf.pages[0].extract_text().replace("\xa0", " ")
    assert "4 500,00 Kč" in text and "Opravená faktura" in text


def test_edit_sent_invoice_warns_first(ready: TestClient, fake_mailer: FakeMailer) -> None:
    cid = new_contact(ready)
    cislo = issue(ready, cid)
    ready.post(
        f"/faktury/{cislo}/odeslat",
        data={"csrf_token": token(ready), "komu": "petr@example.cz", "predmet": "F", "text": ""},
    )
    warning = ready.get(f"/faktury/{cislo}/upravit").text
    assert "Upravit odeslanou fakturu?" in warning
    assert "už byla odeslána" in warning
    assert 'name="popis"' not in warning
    assert f"/faktury/{cislo}/upravit?potvrzeno=1" in warning

    form = ready.get(f"/faktury/{cislo}/upravit", params={"potvrzeno": "1"}).text
    assert 'name="potvrzeno"' in form
    assert "Po uložení pošlete odběrateli opravenou verzi" in form

    # Saving without the confirmation shows the warning again and changes nothing.
    resp = ready.post(f"/faktury/{cislo}/upravit", data=edit_data(ready, cid))
    assert resp.status_code == 400
    assert "Upravit odeslanou fakturu?" in resp.text

    resp = ready.post(f"/faktury/{cislo}/upravit", data=edit_data(ready, cid, potvrzeno="1"))
    assert resp.status_code == 303
    detail = ready.get(f"/faktury/{cislo}?upraveno=1").text
    assert "pošlete mu opravenou" in detail
    assert "badge-odeslana" in detail


def test_edit_errors_keep_input(ready: TestClient) -> None:
    cid = new_contact(ready)
    cislo = issue(ready, cid)
    resp = ready.post(f"/faktury/{cislo}/upravit", data=edit_data(ready, cid, cena=["abc", ""]))
    assert resp.status_code == 400
    assert "cena není platná" in resp.text
    assert f'action="/faktury/{cislo}/upravit"' in resp.text


def test_paid_invoice_cannot_be_edited(ready: TestClient) -> None:
    cid = new_contact(ready)
    cislo = issue(ready, cid)
    ready.post(
        f"/faktury/{cislo}/uhrazena",
        data={"csrf_token": token(ready), "datum_uhrady": TODAY.isoformat()},
    )
    assert f"/faktury/{cislo}/upravit" not in ready.get(f"/faktury/{cislo}").text
    assert ready.get(f"/faktury/{cislo}/upravit").status_code == 400
    resp = ready.post(f"/faktury/{cislo}/upravit", data=edit_data(ready, cid))
    assert resp.status_code == 400


def test_pdf_payment_details_do_not_overlap_dates(ready: TestClient) -> None:
    # Regression: a non-wrapping IBAN used to run into the "Data" column.
    cid = new_contact(ready)
    cislo = issue(ready, cid)
    with pdfplumber.open(io.BytesIO(ready.get(f"/faktury/{cislo}/pdf").content)) as pdf:
        words = pdf.pages[0].extract_words()
    start = next(i for i, w in enumerate(words) if w["text"] == "IBAN") + 1
    iban = words[start : start + 6]  # "CZ65 0800 0000 1920 0014 5399"
    assert "".join(w["text"] for w in iban) == "CZ6508000000192000145399"
    iban_end = max(w["x1"] for w in iban)
    dates_start = min(w["x0"] for w in words if w["text"] == "Datum")
    assert iban_end + 10 < dates_start, (iban_end, dates_start)


def test_resubmitted_new_invoice_form_issues_nothing_more(ready: TestClient) -> None:
    cid = new_contact(ready)
    page = ready.get("/faktury/nova").text
    form_id = page.split('name="form_id" value="', 1)[1].split('"', 1)[0]
    first = issue(ready, cid, form_id=form_id)
    # Back + Submit again (or a double click) sends the same form once more.
    data = {
        "csrf_token": token(ready),
        "form_id": form_id,
        "kontakt_id": cid,
        "datum_vystaveni": TODAY.isoformat(),
        "datum_splatnosti": (TODAY + timedelta(days=14)).isoformat(),
        "popis": ["Práce na střeše"],
        "mnozstvi": ["8"],
        "jednotka": ["hod"],
        "cena": ["450"],
    }
    resp = ready.post("/faktury/nova", data=data)
    assert resp.headers["location"] == f"/faktury/{first}?opakovane=1"
    assert "druhá se nevystavila" in ready.get(resp.headers["location"]).text
    assert first[:-1] + str(int(first[-1]) + 1) not in ready.get("/faktury").text
    # A fresh form issues a new invoice as usual.
    assert issue(ready, cid) != first


def test_invoice_cannot_be_dated_in_the_future(ready: TestClient) -> None:
    cid = new_contact(ready)
    data = {
        "csrf_token": token(ready),
        "kontakt_id": cid,
        "datum_vystaveni": (TODAY + timedelta(days=1)).isoformat(),
        "datum_splatnosti": (TODAY + timedelta(days=15)).isoformat(),
        "popis": ["Práce"],
        "mnozstvi": ["1"],
        "jednotka": ["hod"],
        "cena": ["450"],
    }
    resp = ready.post("/faktury/nova", data=data)
    assert resp.status_code == 400 and "v budoucnosti" in resp.text
