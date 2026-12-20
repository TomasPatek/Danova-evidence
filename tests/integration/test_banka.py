"""Phase 3 through the web UI: bank movements, matching, mail status and manual fetch."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.mail.dkim import signed_by
from app.main import create_app
from tests import dkim_helper
from tests.conftest import FakeAres, FakeMailer, complete_wizard, get_csrf
from tests.integration.test_fakturace import issue, new_contact
from tests.unit.test_mail_fetch import FakeMailbox, doc_mail, other_mail

AIRBANK = Path(__file__).parents[1] / "fixtures" / "airbank"


def token(client: TestClient) -> str:
    return get_csrf(client, "/nastaveni")


def use_airbank_account(client: TestClient) -> None:
    resp = client.post(
        "/pruvodce/banka", data={"csrf_token": token(client), "ucet": "1000000005/3030"}
    )
    assert resp.status_code == 303


@pytest.fixture
def ready(client: TestClient) -> TestClient:
    complete_wizard(client)
    use_airbank_account(client)
    return client


@pytest.fixture
def mailbox() -> FakeMailbox:
    return FakeMailbox([])


@pytest.fixture
def mail_client(
    settings: Settings, fake_ares: FakeAres, fake_mailer: FakeMailer, mailbox: FakeMailbox
) -> Iterator[TestClient]:
    configured = replace(
        settings,
        imap_host="imap.example.cz",
        imap_user="fakturace@example.cz",
        imap_password="tajne",
        posta_interval_min=0,
    )
    app = create_app(
        configured, ares=fake_ares, mailer=fake_mailer, mailbox_factory=lambda: mailbox
    )
    with TestClient(app, follow_redirects=False) as c:
        complete_wizard(c)
        use_airbank_account(c)
        yield c


def upload_eml(client: TestClient, *names: str) -> str:
    files = [("soubory", (n, (AIRBANK / n).read_bytes(), "message/rfc822")) for n in names]
    resp = client.post("/banka/nahrat", data={"csrf_token": token(client)}, files=files)
    return resp.text


def test_pages_need_login(client: TestClient) -> None:
    complete_wizard(client)
    client.cookies.clear()
    for path in ("/banka", "/posta"):
        assert "/prihlaseni" in client.get(path).headers["location"]


def test_upload_notification_matches_invoice(ready: TestClient) -> None:
    cid = new_contact(ready)
    cislo = issue(ready, cid)  # 4 100 Kč
    # The sample carries VS 20260001; use the number this year's invoice got.
    data = (AIRBANK / "prichozi-uhrada.eml").read_bytes().replace(b"20260001", cislo.encode())
    resp = ready.post(
        "/banka/nahrat",
        data={"csrf_token": token(ready)},
        files=[("soubory", ("n.eml", data, "message/rfc822"))],
    )
    assert "automaticky spárováno: 1" in resp.text
    assert "uhrazena" in ready.get(f"/faktury/{cislo}").text
    assert "900000000004" in ready.get("/denik").text


def test_unmatched_movement_actions(ready: TestClient) -> None:
    upload_eml(ready, "odchozi-uhrada.eml", "vklad-bankomat.eml", "platba-cvakem.eml")
    page = ready.get("/banka").text
    assert 'Ke spárování <span class="badge">3</span>' in page
    ids = sorted(set(__import__("re").findall(r'id="(BP\d{4}-\d{4})"', page)))
    out, deposit, card = ids[0], ids[1], ids[2]
    # Write as another movement (social insurance), transfer and ignore.
    resp = ready.post(
        f"/banka/{out}/zapsat",
        data={"csrf_token": token(ready), "kategorie": "21", "popis": "Pojistné", "zakazka_id": ""},
    )
    assert resp.status_code == 303
    # The deposit is more than the cash desk has: a warning first, then saved anyway.
    resp = ready.post(f"/banka/{deposit}/prevod", data={"csrf_token": token(ready)})
    assert resp.status_code == 400 and "Pokladna by k" in resp.text
    assert "Vklad hotovosti na účet" not in ready.get("/denik").text
    data = {"csrf_token": token(ready), "pokladna_minus": "1"}
    assert ready.post(f"/banka/{deposit}/prevod", data=data).status_code == 303
    resp = ready.post(f"/banka/{card}/ignorovat", data={"csrf_token": token(ready), "duvod": ""})
    assert resp.status_code == 400 and "důvod" in resp.text
    ready.post(f"/banka/{card}/ignorovat", data={"csrf_token": token(ready), "duvod": "duplicita"})
    assert "Vše je spárované" in ready.get("/banka").text
    journal = ready.get("/denik").text
    assert "Pojistné" in journal and "Vklad hotovosti na účet" in journal
    # Undo the transfer.
    ready.post(f"/banka/{deposit}/zrusit", data={"csrf_token": token(ready)})
    assert "Vklad hotovosti na účet" not in ready.get("/denik").text


def test_card_payment_matches_document_paid_later_with_its_code(ready: TestClient) -> None:
    from tests.integration.test_evidence import confirm_data

    # The bank notification comes first (267 Kč, code 900000000005, 14. 2. 2026).
    upload_eml(ready, "platba-kartou.eml")
    assert 'Ke spárování <span class="badge">1</span>' in ready.get("/banka").text
    # The invoice is entered afterwards, paid by card, with the code from the notification.
    resp = ready.post(
        "/doklady/novy",
        data=confirm_data(
            ready,
            castka="267",
            datum_vystaveni="2026-02-14",
            datum_uhrady="2026-02-14",
            uhrazeno="1",
            zpusob_uhrady="karta",
            kod_transakce="900000000005",
        ),
    )
    assert resp.status_code == 303, resp.text
    assert "Vše je spárované" in ready.get("/banka").text


def test_upload_rejects_other_mail(ready: TestClient) -> None:
    resp = ready.post(
        "/banka/nahrat",
        data={"csrf_token": token(ready)},
        files=[("soubory", ("x.eml", other_mail(), "message/rfc822"))],
    )
    assert resp.status_code == 400 and "není to notifikace" in resp.text


def test_mail_page_without_configuration(ready: TestClient) -> None:
    page = ready.get("/posta").text
    assert "není nastavené" in page and "IMAP_" in page


def test_manual_fetch(
    mail_client: TestClient, mailbox: FakeMailbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The bank's DKIM key is the test key; the signature itself is checked for real.
    monkeypatch.setattr(
        "app.mail.fetch.signed_by", lambda raw, domain: signed_by(raw, domain, dkim_helper.dns)
    )
    notification = dkim_helper.sign((AIRBANK / "platba-cvakem.eml").read_bytes())
    mailbox.inbox.update({"1": notification, "2": doc_mail(), "3": other_mail()})
    page = mail_client.get("/posta").text
    assert "imap.example.cz" in page and "Pošta se zatím nestahovala" in page
    resp = mail_client.post("/posta/stahnout", data={"csrf_token": token(mail_client)})
    assert resp.headers["location"] == "/posta?hotovo=1"
    page = mail_client.get("/posta").text
    assert "1 (spárováno 0)" in page and "Doklady z příloh</dt><dd>1" in page
    assert set(mailbox.inbox) == {"3"}
    assert "Platby ke spárování: 1" in mail_client.get("/").text


def test_unknown_mail_warning_on_dashboard(mail_client: TestClient, mailbox: FakeMailbox) -> None:
    mailbox.inbox.update({"1": other_mail("Pozvánka na veletrh")})
    assert "nenašla faktura" not in mail_client.get("/").text
    mail_client.post("/posta/stahnout", data={"csrf_token": token(mail_client)})
    page = mail_client.get("/").text
    assert "nenašla faktura" in page and "Pozvánka na veletrh" in page
    assert "Pozvánka na veletrh" in mail_client.get("/posta").text
    resp = mail_client.post(
        "/posta/nezname/skryt", data={"csrf_token": token(mail_client), "zpet": "/posta"}
    )
    assert resp.status_code == 303 and resp.headers["location"] == "/posta"
    assert "nenašla faktura" not in mail_client.get("/").text
    assert set(mailbox.inbox) == {"1"}  # the mail itself stays in the inbox


def test_balance_message_check_on_dashboard(ready: TestClient) -> None:
    page = upload_eml(ready, "zustatky/2026-09-30.eml")
    assert "Zůstatků ke kontrole: 1" in page
    dashboard = ready.get("/").text
    assert "nesedí s bankou" in dashboard and "pohyby v Bance dávají" in dashboard
    # The bank's balance as the app has it (opening 50 000 Kč, no movements): it agrees.
    raw = (AIRBANK / "zustatky" / "2026-09-30.eml").read_bytes()
    files = [("soubory", ("z.eml", raw.replace(b"12 340,50", b"50 000,00"), "message/rfc822"))]
    ready.post("/banka/nahrat", data={"csrf_token": token(ready)}, files=files)
    dashboard = ready.get("/").text
    assert "sedí s bankou" in dashboard and "nesedí" not in dashboard


def test_dropped_connection_during_fetch_is_reported(
    mail_client: TestClient, mailbox: FakeMailbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken_move(uid: str, folder: str) -> None:
        raise ConnectionResetError

    monkeypatch.setattr(mailbox, "move", broken_move)
    mailbox.inbox.update({"1": doc_mail()})
    resp = mail_client.post("/posta/stahnout", data={"csrf_token": token(mail_client)})
    assert resp.headers["location"] == "/posta?chyba=1"
    assert "ConnectionResetError" in mail_client.get("/posta").text
