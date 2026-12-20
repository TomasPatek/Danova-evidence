"""Job detail through the web UI: work state vs. billing state, payments, photos."""

from __future__ import annotations

import io
import re
from datetime import date, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.config import FirmaConfig
from app.jobs import ZAKAZKY_SCHEMA
from app.received import Confirmation, ReceivedDocs
from app.web.routes_jobs import job_warnings
from tests.conftest import complete_wizard, get_csrf

TODAY = date.today()


@pytest.fixture
def ready(client: TestClient) -> TestClient:
    complete_wizard(client)
    return client


def token(client: TestClient) -> str:
    return get_csrf(client, "/nastaveni")


def new_contact(client: TestClient) -> str:
    resp = client.post(
        "/kontakty/novy",
        data={
            "csrf_token": token(client),
            "typ": "odběratel",
            "nazev": "Petr Zákazník",
            "ulice": "Dlouhá 1",
            "mesto": "Brno",
            "psc": "60200",
        },
    )
    assert resp.status_code == 303, resp.text
    return resp.headers["location"].rsplit("/", 1)[1]


def job_form(client: TestClient, kontakt: str, **fields: str) -> dict[str, str]:
    return {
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


def new_job(client: TestClient, kontakt: str, **fields: str) -> str:
    resp = client.post("/zakazky/nova", data=job_form(client, kontakt, **fields))
    assert resp.status_code == 303, resp.text
    return resp.headers["location"].rsplit("/", 1)[1]


def issue(client: TestClient, kontakt: str, zakazka: str, cena: str = "1000") -> str:
    resp = client.post(
        "/faktury/nova",
        data={
            "csrf_token": token(client),
            "kontakt_id": kontakt,
            "zakazka_id": zakazka,
            "datum_vystaveni": TODAY.isoformat(),
            "datum_splatnosti": (TODAY + timedelta(days=14)).isoformat(),
            "popis": ["Záloha na práce"],
            "mnozstvi": ["1"],
            "jednotka": ["ks"],
            "cena": [cena],
        },
    )
    assert resp.status_code == 303, resp.text
    return resp.headers["location"].split("/")[2].split("?")[0]


def pay(client: TestClient, cislo: str, castka: str = "", zpusob: str = "převod") -> None:
    resp = client.post(
        f"/faktury/{cislo}/uhrazena",
        data={
            "csrf_token": token(client),
            "datum_uhrady": TODAY.isoformat(),
            "castka": castka,
            "zpusob_uhrady": zpusob,
        },
    )
    assert resp.status_code == 303, resp.text


def job_row(client: TestClient, jid: str) -> dict[str, object]:
    row = client.app.state.storage.table(ZAKAZKY_SCHEMA).get(jid)  # type: ignore[attr-defined]
    assert row is not None
    return row  # type: ignore[no-any-return]


def running_count(client: TestClient) -> int:
    m = re.search(r"Rozběhnuté: <strong>(\d+)</strong>", client.get("/").text)
    assert m is not None
    return int(m.group(1))


# -- states ---------------------------------------------------------------------


def test_billing_states_cannot_be_set_by_hand(ready: TestClient) -> None:
    cid = new_contact(ready)
    for state in ("vyfakturováno", "uhrazeno"):
        resp = ready.post("/zakazky/nova", data=job_form(ready, cid, stav=state))
        assert resp.status_code == 400
        assert "nejde nastavit ručně" in resp.text
    jid = new_job(ready, cid)
    resp = ready.post(f"/zakazky/{jid}", data=job_form(ready, cid, stav="uhrazeno"))
    assert resp.status_code == 400
    assert "nejde nastavit ručně" in resp.text
    assert job_row(ready, jid)["stav"] == "rozpracováno"
    form = ready.get(f"/zakazky/{jid}").text
    select = form.split('name="stav"')[1].split("</select>")[0]
    assert "uhrazeno" not in select and "vyfakturováno" not in select


def test_deposit_invoice_keeps_the_job_running(ready: TestClient) -> None:
    """Audit finding: "Rozběhnuté: 0" with a job in progress that has a deposit invoice."""
    cid = new_contact(ready)
    jid = new_job(ready, cid)
    cislo = issue(ready, cid, jid)
    assert running_count(ready) == 1
    pay(ready, cislo)
    row = job_row(ready, jid)
    assert (row["stav"], row["stav_prace"]) == ("uhrazeno", "rozpracováno")
    assert running_count(ready) == 1
    page = ready.get(f"/zakazky/{jid}").text
    assert "Stav práce: <strong>rozpracováno</strong>" in page
    assert "Fakturace: <strong>uhrazeno</strong>" in page
    assert jid in ready.get("/zakazky", params={"stav": "rozpracováno"}).text
    assert jid in ready.get("/zakazky", params={"stav": "uhrazeno"}).text

    # Finishing the work by hand keeps the billing state from the invoices.
    resp = ready.post(f"/zakazky/{jid}", data=job_form(ready, cid, stav="dokončeno"))
    assert resp.status_code == 303
    row = job_row(ready, jid)
    assert (row["stav"], row["stav_prace"]) == ("uhrazeno", "dokončeno")
    assert row["datum_dokonceni"] == TODAY
    assert running_count(ready) == 0
    # A paid, finished job is not "done without an invoice".
    assert "nemá fakturu" not in ready.get(f"/zakazky/{jid}").text


def test_removing_the_invoice_returns_the_work_state(ready: TestClient) -> None:
    cid = new_contact(ready)
    jid = new_job(ready, cid)
    cislo = issue(ready, cid, "")
    pay(ready, cislo)
    resp = ready.post(
        f"/faktury/{cislo}/zakazka", data={"csrf_token": token(ready), "zakazka_id": jid}
    )
    assert resp.status_code == 303
    assert job_row(ready, jid)["stav"] == "uhrazeno"
    resp = ready.post(
        f"/faktury/{cislo}/zakazka", data={"csrf_token": token(ready), "zakazka_id": ""}
    )
    assert resp.status_code == 303
    row = job_row(ready, jid)
    assert (row["stav"], row["stav_prace"]) == ("rozpracováno", "rozpracováno")


def test_warnings_follow_the_work_state() -> None:
    done = {"stav": "dokončeno", "stav_prace": ""}  # a row from an older version
    assert job_warnings(done, []) == ["Zakázka je dokončená, ale nemá fakturu."]
    invoice = {"stav": "uhrazena", "datum_vystaveni": date(2026, 5, 1), "cislo": "20260001"}
    finished = {"stav": "uhrazeno", "stav_prace": "dokončeno"}
    assert job_warnings(finished, [invoice]) == []
    cancelled = {**invoice, "stav": "stornovana"}
    assert job_warnings({"stav": "dokončeno", "stav_prace": "dokončeno"}, [cancelled])
    material = {
        "kategorie": 15,
        "datum_vystaveni": date(2026, 5, 10),
        "castka": Decimal("1500.00"),
        "navazuje_na": "",
    }
    [warning] = job_warnings(finished, [invoice], [material])
    assert "Materiál za 1\xa0500,00\xa0Kč je nakoupený po poslední faktuře" in warning


# -- payments -------------------------------------------------------------------


def test_payments_of_invoices_and_documents(ready: TestClient, settings: object) -> None:
    cid = new_contact(ready)
    jid = new_job(ready, cid)
    cislo = issue(ready, cid, jid, cena="4100")
    pay(ready, cislo, castka="1000", zpusob="hotovost")
    pay(ready, cislo)  # the rest by transfer
    storage = ready.app.state.storage  # type: ignore[attr-defined]
    firma = FirmaConfig.load(settings.firma_path)  # type: ignore[attr-defined]
    ReceivedDocs(storage, firma).confirm(
        None,
        Confirmation(
            typ="faktura",
            dodavatel_ico="",
            dodavatel_nazev="Stavebniny Vzor s.r.o.",
            cislo_dodavatele="FV-77",
            datum_vystaveni=TODAY,
            datum_splatnosti=TODAY,
            castka=Decimal("1500.00"),
            vs="",
            ucet="",
            popis="Střešní tašky",
            kategorie=15,
            zakazka_id=jid,
            zpusob_uhrady="hotovost",
            datum_uhrady=TODAY,
        ),
    )
    page = ready.get(f"/zakazky/{jid}").text
    section = page.split('id="platby"')[1].split("</section>")[0]
    assert section.count("<tr>") == 4  # header + two partial payments + the document
    assert "+1\xa0000,00\xa0Kč" in section and "+3\xa0100,00\xa0Kč" in section
    assert "−1\xa0500,00\xa0Kč" in section
    assert f'href="/faktury/{cislo}"' in section and "Stavebniny Vzor s.r.o." in section
    assert re.search(
        rf'href="/denik\?rok={TODAY.year}&amp;mesic={TODAY.month}#D{TODAY.year}-\d+"', section
    )
    assert "hotovost" in section and "banka" in section
    facts = section.split('class="facts"')[1]
    assert "Přijato</dt><dd>4\xa0100,00\xa0Kč" in facts
    assert "Zaplaceno</dt><dd>1\xa0500,00\xa0Kč" in facts


# -- photos ---------------------------------------------------------------------


def photo_bytes(size: tuple[int, int] = (2400, 1800)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, "teal").save(buf, format="JPEG")
    return buf.getvalue()


def upload(client: TestClient, jid: str, files: list[tuple[str, bytes]], popisek: str = ""):  # type: ignore[no-untyped-def]
    return client.post(
        f"/zakazky/{jid}/fotky",
        data={"csrf_token": token(client), "popisek": popisek},
        files=[("fotky", (name, data, "image/jpeg")) for name, data in files],
    )


def test_photo_gallery(ready: TestClient) -> None:
    cid = new_contact(ready)
    jid = new_job(ready, cid)
    page = ready.get(f"/zakazky/{jid}").text
    assert 'name="fotky" accept="image/*" multiple' in page
    assert "capture=" not in page.split('id="fotky"')[1].split("</form>")[0]

    files = [("IMG_1.JPG", photo_bytes()), ("IMG_2.JPG", photo_bytes())]
    resp = upload(ready, jid, files, "Střecha")
    assert resp.status_code == 303
    assert resp.headers["location"] == f"/zakazky/{jid}?fotky=1#fotky"
    page = ready.get(f"/zakazky/{jid}").text
    assert f'src="/zakazky/{jid}/fotky/F0001/nahled"' in page
    assert f'href="/zakazky/{jid}/fotky/F0002"' in page
    assert page.count("<figcaption>Střecha<br>") == 2

    full = ready.get(f"/zakazky/{jid}/fotky/F0001")
    assert full.status_code == 200
    assert full.headers["content-type"] == "image/jpeg"
    assert full.headers["cache-control"].startswith("private")
    assert full.headers["x-content-type-options"] == "nosniff"
    with Image.open(io.BytesIO(full.content)) as img:
        assert img.size == (2000, 1500)
    thumb = ready.get(f"/zakazky/{jid}/fotky/F0001/nahled")
    with Image.open(io.BytesIO(thumb.content)) as img:
        assert img.size == (400, 300)

    resp = ready.post(
        f"/zakazky/{jid}/fotky/F0001", data={"csrf_token": token(ready), "popisek": "Po opravě"}
    )
    assert resp.status_code == 303
    assert "<figcaption>Po opravě<br>" in ready.get(f"/zakazky/{jid}").text

    resp = ready.post(
        f"/zakazky/{jid}/fotky/F0002/smazat",
        data={"csrf_token": token(ready)},
        headers={"HX-Request": "true"},
    )
    assert resp.status_code == 204
    assert resp.headers["HX-Redirect"] == f"/zakazky/{jid}?smazano=1#fotky"
    assert ready.get(f"/zakazky/{jid}/fotky/F0002").status_code == 404
    assert "F0002" not in ready.get(f"/zakazky/{jid}").text


def test_photo_errors_and_access(ready: TestClient) -> None:
    cid = new_contact(ready)
    jid = new_job(ready, cid)
    other = new_job(ready, cid, nazev="Jiná")
    heic = b"\x00\x00\x00\x18ftypheic" + b"\x00" * 64
    resp = upload(ready, jid, [("IMG_3.HEIC", heic), ("ok.jpg", photo_bytes((300, 200)))])
    assert resp.status_code == 400
    assert "IMG_3.HEIC: Fotka je ve formátu HEIC" in resp.text
    assert "Nahráno fotek: 1." in resp.text
    assert upload(ready, jid, []).status_code == 400
    # A photo is reachable only through its own job; odd ids are just "not found".
    assert ready.get(f"/zakazky/{jid}/fotky/F0001").status_code == 200
    for path in (
        f"/zakazky/{other}/fotky/F0001",
        f"/zakazky/{jid}/fotky/F9999",
        f"/zakazky/{jid}/fotky/..%2F..%2Fzakazky.csv",
        f"/zakazky/{jid}/fotky/F0001%2F..%2F..%2Fx/nahled",
    ):
        assert ready.get(path).status_code == 404, path
    assert (
        ready.post(f"/zakazky/{other}/fotky/F0001/smazat", data={"csrf_token": token(ready)})
    ).status_code == 404
    # Without a valid form token nothing changes.
    assert ready.post(f"/zakazky/{jid}/fotky/F0001/smazat").status_code == 403
    # Without login the photo is not served.
    ready.cookies.clear()
    resp = ready.get(f"/zakazky/{jid}/fotky/F0001")
    assert resp.status_code == 303 and "/prihlaseni" in resp.headers["location"]
