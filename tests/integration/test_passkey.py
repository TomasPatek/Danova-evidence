"""Passkeys: registration, login, and the password being off once a passkey exists."""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import cbor2
import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient
from webauthn.helpers import bytes_to_base64url

from app.config import ConfigError, Settings
from app.main import create_app
from app.passkeys import CHALLENGE_TTL
from tests.conftest import PASSWORD, get_csrf, set_password

HOST = "ucty.example.cz"
ORIGIN = f"https://{HOST}"
UP, UV, AT = 0x01, 0x04, 0x40


class Authenticator:
    """Software passkey: signs what a phone or a security key would sign."""

    def __init__(self, rp_id: str = HOST, origin: str = ORIGIN) -> None:
        self.rp_id, self.origin = rp_id, origin
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.id = os.urandom(32)
        self.count = 0

    def _auth_data(self, flags: int) -> bytes:
        self.count += 1
        return (
            hashlib.sha256(self.rp_id.encode()).digest()
            + bytes([flags])
            + self.count.to_bytes(4, "big")
        )

    def _client(self, kind: str, challenge: str) -> bytes:
        return json.dumps({"type": kind, "challenge": challenge, "origin": self.origin}).encode()

    def _credential(self, **response: bytes) -> dict[str, Any]:
        name = bytes_to_base64url(self.id)
        encoded = {k: bytes_to_base64url(v) for k, v in response.items()}
        return {"id": name, "rawId": name, "type": "public-key", "response": encoded}

    def create(self, options: dict[str, Any], flags: int = UP | UV) -> dict[str, Any]:
        n = self.key.public_key().public_numbers()
        cose = {1: 2, 3: -7, -1: 1, -2: n.x.to_bytes(32, "big"), -3: n.y.to_bytes(32, "big")}
        data = self._auth_data(flags | AT) + bytes(16) + len(self.id).to_bytes(2, "big")
        data += self.id + cbor2.dumps(cose)
        return self._credential(
            attestationObject=cbor2.dumps({"fmt": "none", "attStmt": {}, "authData": data}),
            clientDataJSON=self._client("webauthn.create", options["challenge"]),
        )

    def get(self, options: dict[str, Any], flags: int = UP | UV) -> dict[str, Any]:
        data = self._auth_data(flags)
        client = self._client("webauthn.get", options["challenge"])
        signed = data + hashlib.sha256(client).digest()
        return self._credential(
            authenticatorData=data,
            clientDataJSON=client,
            signature=self.key.sign(signed, ec.ECDSA(hashes.SHA256())),
        )


@pytest.fixture
def public_settings(settings: Settings) -> Settings:
    return replace(settings, public_url=ORIGIN, cookie_secure=True)


@pytest.fixture
def web(public_settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(public_settings), base_url=ORIGIN, follow_redirects=False) as c:
        set_password(c)
        _finish_wizard(public_settings)
        yield c


def _finish_wizard(settings: Settings) -> None:
    settings.firma_path.write_text("[aplikace]\npruvodce_dokoncen = true\n", encoding="utf-8")


def _post(web: TestClient, path: str, page: str, body: dict[str, Any] | None = None) -> Any:
    headers = {"X-CSRF-Token": get_csrf(web, page)}
    return web.post(path, headers=headers, json=body)


def _register(web: TestClient, auth: Authenticator, flags: int = UP | UV) -> Any:
    options = _post(web, "/nastaveni/passkey/moznosti", "/nastaveni").json()
    body = {"klic": auth.create(options, flags), "nazev": "notebook"}
    return _post(web, "/nastaveni/passkey", "/nastaveni", body)


def _logout(web: TestClient) -> None:
    web.post("/odhlaseni", data={"csrf_token": get_csrf(web, "/nastaveni")})


def _login(web: TestClient, auth: Authenticator, flags: int = UP | UV) -> Any:
    options = _post(web, "/prihlaseni/passkey/moznosti", "/prihlaseni").json()
    return _post(web, "/prihlaseni/passkey", "/prihlaseni", {"klic": auth.get(options, flags)})


def _logged_in(web: TestClient) -> bool:
    return web.get("/nastaveni").status_code == 200


def _password_login(web: TestClient) -> Any:
    token = get_csrf(web, "/prihlaseni")
    return web.post("/prihlaseni", data={"csrf_token": token, "heslo": PASSWORD, "next": "/"})


def test_register_and_login(web: TestClient, public_settings: Settings) -> None:
    auth = Authenticator()
    assert _register(web, auth).json() == {"url": "/nastaveni?ulozeno=1#passkey"}
    assert "notebook" in web.get("/nastaveni").text
    _logout(web)
    assert not _logged_in(web)
    assert _login(web, auth).json() == {"url": "/"}
    assert _logged_in(web)
    stored = json.loads(public_settings.passkeys_path.read_text(encoding="utf-8"))
    assert stored["passkeys"][0]["sign_count"] == auth.count
    assert public_settings.passkeys_path.stat().st_mode & 0o077 == 0


def test_password_is_off_once_a_passkey_exists(web: TestClient) -> None:
    _register(web, Authenticator())
    _logout(web)
    assert 'type="password"' not in web.get("/prihlaseni").text
    assert _password_login(web).status_code == 403
    assert not _logged_in(web)


def test_losing_public_url_does_not_bring_the_password_back(
    web: TestClient, public_settings: Settings
) -> None:
    _register(web, Authenticator())
    app = create_app(replace(public_settings, public_url=""))
    with TestClient(app, base_url=ORIGIN, follow_redirects=False) as other:
        page = other.get("/prihlaseni").text
        assert "PUBLIC_URL" in page and 'type="password"' not in page
        m = re.search(r'"X-CSRF-Token": "([^"]+)"', page)  # the page has no form
        assert m
        data = {"csrf_token": m.group(1), "heslo": PASSWORD, "next": "/"}
        assert other.post("/prihlaseni", data=data).status_code == 403


def test_deleting_the_file_restores_the_password(
    web: TestClient, public_settings: Settings
) -> None:
    _register(web, Authenticator())
    _logout(web)
    public_settings.passkeys_path.unlink()
    assert _password_login(web).status_code == 303
    assert _logged_in(web)


def test_damaged_file_does_not_restore_the_password(
    web: TestClient, public_settings: Settings
) -> None:
    _register(web, Authenticator())
    _logout(web)
    token = get_csrf(web, "/prihlaseni")
    public_settings.passkeys_path.write_text("{", encoding="utf-8")
    with pytest.raises(ValueError):
        web.post("/prihlaseni", data={"csrf_token": token, "heslo": PASSWORD, "next": "/"})
    assert not _logged_in(web)


def test_foreign_passkey_is_refused(web: TestClient) -> None:
    mine, foreign = Authenticator(), Authenticator()
    _register(web, mine)
    _logout(web)
    assert _login(web, foreign).status_code == 400
    foreign.id = mine.id  # known id, wrong key
    assert _login(web, foreign).status_code == 400
    assert not _logged_in(web)


@pytest.mark.parametrize("change", ["origin", "rp_id"])
def test_passkey_used_on_another_site_is_refused(web: TestClient, change: str) -> None:
    auth = Authenticator()
    _register(web, auth)
    _logout(web)
    setattr(auth, change, "https://podvod.example" if change == "origin" else "podvod.example")
    assert _login(web, auth).status_code == 400
    assert not _logged_in(web)


def test_user_verification_is_required(web: TestClient) -> None:
    auth = Authenticator()
    assert _register(web, auth, flags=UP).status_code == 400
    assert _register(web, auth).status_code == 200
    _logout(web)
    assert _login(web, auth, flags=UP).status_code == 400
    assert not _logged_in(web)


def test_captured_login_cannot_be_replayed(web: TestClient) -> None:
    """Even with the old session cookie, which still carries the used challenge."""
    auth = Authenticator()
    _register(web, auth)
    _logout(web)
    options = _post(web, "/prihlaseni/passkey/moznosti", "/prihlaseni").json()
    token = get_csrf(web, "/prihlaseni")
    cookie = web.cookies["de_session"]
    body = {"klic": auth.get(options)}
    headers = {"X-CSRF-Token": token}
    assert web.post("/prihlaseni/passkey", json=body, headers=headers).status_code == 200
    web.cookies.clear()
    headers["Cookie"] = f"de_session={cookie}"
    # Without the sign counter (synced passkeys report 0) only the challenge protects.
    store = web.app.state.passkeys.store  # type: ignore[attr-defined]
    store.set_sign_count(store.all()[0].id, 0)
    assert web.post("/prihlaseni/passkey", json=body, headers=headers).status_code == 400


def test_challenge_expires(web: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    auth = Authenticator()
    _register(web, auth)
    _logout(web)
    options = _post(web, "/prihlaseni/passkey/moznosti", "/prihlaseni").json()
    monkeypatch.setattr("app.passkeys.CHALLENGE_TTL", -1)
    r = _post(web, "/prihlaseni/passkey", "/prihlaseni", {"klic": auth.get(options)})
    assert r.status_code == 400 and "vypršela" in r.json()["chyba"]
    assert CHALLENGE_TTL == 300


def test_login_challenge_does_not_register(web: TestClient) -> None:
    options = _post(web, "/prihlaseni/passkey/moznosti", "/nastaveni")
    body = {"klic": Authenticator().create(options.json()), "nazev": "x"}
    assert _post(web, "/nastaveni/passkey", "/nastaveni", body).status_code == 400


def test_registration_needs_login_and_csrf(web: TestClient) -> None:
    assert web.post("/nastaveni/passkey/moznosti").status_code == 403
    _logout(web)
    for path in ("/nastaveni/passkey/moznosti", "/nastaveni/passkey", "/nastaveni/passkey/smazat"):
        r = web.post(path)
        assert r.status_code == 303 and r.headers["location"].startswith("/prihlaseni")


def test_removing_one_of_two_keys(web: TestClient) -> None:
    lost, kept = Authenticator(), Authenticator()
    _register(web, lost)
    _register(web, kept)
    data = {"csrf_token": get_csrf(web, "/nastaveni"), "id": bytes_to_base64url(lost.id)}
    assert web.post("/nastaveni/passkey/smazat", data=data).status_code == 303
    _logout(web)
    assert _login(web, lost).status_code == 400
    assert _login(web, kept).status_code == 200


@pytest.mark.parametrize("body", [b"", b"[]", b'{"klic": 1}', b"\xff", b'{"klic": {}}'])
def test_malformed_requests(web: TestClient, body: bytes) -> None:
    _register(web, Authenticator())
    _logout(web)
    headers = {"X-CSRF-Token": get_csrf(web, "/prihlaseni")}
    assert web.post("/prihlaseni/passkey", content=body, headers=headers).status_code == 400


def test_too_large_request(web: TestClient) -> None:
    headers = {"X-CSRF-Token": get_csrf(web, "/nastaveni")}
    r = web.post("/prihlaseni/passkey", content=b"x" * 100_000, headers=headers)
    assert r.status_code == 413


def test_off_without_public_url(client: TestClient, settings: Settings) -> None:
    set_password(client)
    _finish_wizard(settings)
    assert "passkey" not in client.get("/nastaveni").text
    headers = {"X-CSRF-Token": get_csrf(client, "/nastaveni")}
    assert client.post("/prihlaseni/passkey/moznosti", headers=headers).status_code == 404


@pytest.mark.parametrize(
    "url", ["http://ucty.example.cz", "ucty.example.cz", "https://ucty.example.cz/app", "https://"]
)
def test_invalid_public_url(tmp_path: Path, url: str) -> None:
    with pytest.raises(ConfigError, match="PUBLIC_URL"):
        Settings(data_dir=tmp_path, config_dir=tmp_path, secret_key="x", public_url=url)
