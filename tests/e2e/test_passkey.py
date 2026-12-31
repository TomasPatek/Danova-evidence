"""Passkey in a real browser with Chrome's virtual authenticator."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
from demo import DEMO_SETUP_TOKEN, free_port, prepare, serve
from playwright.sync_api import Page, expect

pytestmark = pytest.mark.e2e
PASSWORD = "dlouhe-heslo-pro-test"


def test_passkey_replaces_the_password(page: Page, tmp_path: Path) -> None:
    cdp = page.context.new_cdp_session(page)
    cdp.send("WebAuthn.enable")
    authenticator = {
        "protocol": "ctap2",
        "transport": "internal",
        "hasResidentKey": True,
        "hasUserVerification": True,
        "isUserVerified": True,
        "automaticPresenceSimulation": True,
    }
    cdp.send("WebAuthn.addVirtualAuthenticator", {"options": authenticator})
    port = free_port()
    url = f"http://localhost:{port}"
    settings = replace(prepare(tmp_path, configured=False), public_url=url)
    with serve(settings, port=port):
        page.goto(url)
        page.fill("[name=kod]", DEMO_SETUP_TOKEN)
        page.fill("[name=heslo]", PASSWORD)
        page.fill("[name=heslo2]", PASSWORD)
        page.locator("main button[type=submit]").first.click()
        page.wait_for_url("**/pruvodce/firma")
        settings.firma_path.write_text("[aplikace]\npruvodce_dokoncen = true\n", encoding="utf-8")

        page.goto(f"{url}/nastaveni")
        page.fill("[name=nazev]", "notebook")
        page.get_by_role("button", name="Přidat přístupový klíč").click()
        expect(page.locator("#passkey")).to_contain_text("Přihlášení heslem je vypnuté")
        # The same device again: a clear message instead of a second key.
        page.fill("[name=nazev]", "podruhé")
        page.get_by_role("button", name="Přidat přístupový klíč").click()
        expect(page.locator("#passkey [data-passkey-error]")).to_contain_text("už přístupový klíč")

        page.get_by_role("button", name="Odhlásit").click()
        page.goto(f"{url}/nastaveni")
        expect(page.locator("[name=heslo]")).to_have_count(0)
        page.get_by_role("button", name="Přihlásit přístupovým klíčem").click()
        page.wait_for_url("**/nastaveni")
        expect(page.locator("#passkey")).to_contain_text("notebook")
