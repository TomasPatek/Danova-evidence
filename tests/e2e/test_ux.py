"""Second audit round UX on desktop and iPhone: phone lists, confirmations, wizard, photos."""

from __future__ import annotations

import re
from datetime import date

import pytest
from playwright.sync_api import Dialog, Page, expect

from tests.conftest import PNG_1PX
from tests.e2e.test_fakturace import login

pytestmark = pytest.mark.e2e
YEAR = date.today().year


def _no_sideways_scroll(page: Page) -> None:
    assert not page.evaluate(
        "document.documentElement.scrollWidth > document.documentElement.clientWidth"
    ), page.url
    assert page.evaluate(
        "Array.from(document.querySelectorAll('.table-wrap'))"
        ".every(w => w.scrollWidth <= w.clientWidth)"
    ), page.url


def test_lists_fit_the_screen(page: Page, demo_url: str) -> None:
    login(page, demo_url)
    width = page.viewport_size["width"] if page.viewport_size else 0
    for path in ("/faktury", "/doklady", "/denik"):
        page.goto(demo_url + path)
        _no_sideways_scroll(page)
        # Status and amount of every row are on screen without scrolling sideways.
        for cell in page.locator("table.list tbody tr td.c-amount:not(:empty)").all():
            box = cell.bounding_box()
            assert box is not None and box["x"] + box["width"] <= width, path
    page.goto(demo_url + "/faktury")
    box = page.locator("tbody .badge").first.bounding_box()
    assert box is not None and box["x"] + box["width"] <= width
    page.goto(f"{demo_url}/prehledy?rok={YEAR}")
    _no_sideways_scroll(page)


def test_menu_marks_the_section(page: Page, demo_url: str) -> None:
    login(page, demo_url)
    page.goto(demo_url + "/faktury")
    expect(page.locator("nav.nav [aria-current=page]")).to_have_text("Faktury")
    page.goto(f"{demo_url}/prehledy?rok={YEAR}")
    expect(page.locator("nav.nav [aria-current=page]")).to_have_text("Deník")


def test_delete_asks_and_can_be_cancelled(page: Page, demo_url: str) -> None:
    login(page, demo_url)
    page.goto(demo_url + "/denik/novy")
    page.fill("input[name=castka]", "120")
    page.select_option("select[name=kategorie]", "19")
    page.fill("input[name=popis]", "Poštovné na zkoušku")
    page.get_by_role("button", name="Zapsat").click()
    row = page.locator("tbody tr", has_text="Poštovné na zkoušku")
    expect(row).to_have_count(1)

    asked: list[str] = []

    def dismiss(dialog: Dialog) -> None:
        asked.append(dialog.message)
        dialog.dismiss()

    page.once("dialog", dismiss)
    row.get_by_role("button", name=re.compile("Smazat zápis")).click()
    expect(row).to_have_count(1)  # cancelled: nothing deleted
    assert "Poštovné na zkoušku" in asked[0] and "120,00" in asked[0]

    page.once("dialog", lambda d: d.accept())
    row.get_by_role("button", name=re.compile("Smazat zápis")).click()
    expect(page.get_by_text("Zápis smazán.")).to_be_visible()
    expect(row).to_have_count(0)


def test_payment_link_highlights_the_journal_row(page: Page, demo_url: str) -> None:
    login(page, demo_url)
    page.goto(demo_url + "/faktury?stav=uhrazena")
    page.locator("table.list tbody a").first.click()
    page.locator(".journal-row a").first.click()
    expect(page).to_have_url(re.compile(r"/denik\?rok=\d{4}&mesic=\d+#D\d{4}-"))
    target = page.locator("tr:target")
    expect(target).to_have_count(1)
    expect(target).to_be_in_viewport()


def test_change_job_hides_behind_toggle(page: Page, demo_url: str) -> None:
    login(page, demo_url)
    page.goto(demo_url + "/faktury?stav=neuhrazene")
    page.locator("table.list tbody a").first.click()
    button = page.get_by_role("button", name="Změnit zakázku")
    expect(button).to_be_hidden()
    page.locator("summary", has_text="Změnit").click()
    expect(button).to_be_visible()


def test_rejected_photo_shows_why(page: Page, demo_url: str) -> None:
    login(page, demo_url)
    page.goto(demo_url + "/nastaveni")
    page.fill("input[name=rok][type=number]", str(YEAR))
    page.once("dialog", lambda d: d.accept())
    page.get_by_role("button", name="Uzamknout").click()
    expect(page.get_by_text(f"Rok {YEAR} je uzamčený.")).to_be_visible()

    # The photo button on the dashboard opens the camera and sends the photo right away.
    page.goto(demo_url + "/")
    camera = page.locator("form.photo-quick input[type=file]")
    expect(camera).to_have_attribute("capture", "environment")
    camera.set_input_files({"name": "uctenka.png", "mimeType": "image/png", "buffer": PNG_1PX})
    expect(page.get_by_role("alert")).to_contain_text(f"Rok {YEAR} je uzamčený")
    expect(page).to_have_url(re.compile(r"/doklady\?filtr=kontrola$"))


def test_wizard_back_and_no_resubmit(page: Page, fresh_url: str) -> None:
    page.goto(fresh_url + "/")
    page.fill("input[name=kod]", "DEMO0001")
    page.fill("input[name=heslo]", "nove-heslo-12345")
    page.fill("input[name=heslo2]", "nove-heslo-12345")
    page.click("button.primary")
    expect(page).to_have_url(re.compile(r"/pruvodce/firma"))
    page.fill("input[name=nazev]", "Petr Pokusný")
    page.fill("input[name=ico]", "99999994")
    page.fill("input[name=ulice]", "Zkušební 1")
    page.fill("input[name=psc]", "11000")
    page.fill("input[name=mesto]", "Praha 1")
    page.click("button.primary")

    # An error first, then a correct account.
    page.fill("input[name=ucet]", "123")
    page.click("button.primary")
    expect(page.get_by_role("alert")).to_be_visible()
    page.fill("input[name=ucet]", "1234567899/0100")
    page.click("button.primary")
    expect(page).to_have_url(re.compile(r"/pruvodce/evidence"))

    # Browser Back opens the step again instead of asking to resend the form.
    page.go_back()
    expect(page).to_have_url(re.compile(r"/pruvodce/banka$"))
    expect(page.locator("input[name=ucet]")).to_have_value("1234567899/0100")

    # Done steps are links, and there is a Back button.
    page.get_by_role("link", name="← Zpět").click()
    expect(page).to_have_url(re.compile(r"/pruvodce/firma$"))
    page.goto(fresh_url + "/pruvodce/evidence")
    page.locator(".steps").get_by_role("link", name="Bankovní účet").click()
    expect(page).to_have_url(re.compile(r"/pruvodce/banka$"))


def test_settings_edit_returns_to_settings(page: Page, demo_url: str) -> None:
    login(page, demo_url)
    page.goto(demo_url + "/nastaveni")
    page.locator("section.card", has=page.get_by_role("heading", name="Bankovní účet")).get_by_role(
        "link", name="Upravit"
    ).click()
    page.get_by_role("button", name="Uložit", exact=True).click()
    expect(page).to_have_url(re.compile(r"/nastaveni\?ulozeno=1$"))
    expect(page.get_by_text("Uloženo.")).to_be_visible()
