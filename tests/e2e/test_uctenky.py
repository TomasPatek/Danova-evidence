"""EET receipt on desktop and iPhone: upload in Příjmy, review, cash, Příjmy and Deník."""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

from scripts.make_eet_fixtures import Item, Receipt, receipt_pdf
from tests.e2e.test_fakturace import login

pytestmark = pytest.mark.e2e


def test_upload_review_and_confirm_cash(page: Page, demo_url: str, tmp_path: Path) -> None:
    day = date.today() - timedelta(days=2)
    number = f"EJ100200_00010/{day.year}"
    path = tmp_path / "doklad_EJ100200_00010.pdf"
    path.write_bytes(
        receipt_pdf(
            Receipt(
                cislo=number,
                cas=datetime(day.year, day.month, day.day, 11, 30, 0),
                jednotka="100200",
                items=[Item("Seřízení dvířek myčky", "480,00", "1", "480,00")],
                celkem="480,00",
                pok="0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d-07",
            )
        )
    )
    login(page, demo_url)
    # The demo has one receipt waiting already.
    expect(page.get_by_role("link", name="Účtenky EET ke kontrole: 1")).to_be_visible()

    page.goto(demo_url + "/faktury")
    section = page.locator("#uctenky")
    section.locator("input[name=soubory]").set_input_files(str(path))
    section.get_by_role("button", name="Nahrát účtenky", exact=True).click()

    # Review: preview, values from the receipt, cash preselected.
    expect(page).to_have_url(re.compile(r"/uctenky/U\d{4}-\d{4}$"))
    expect(page.locator(".preview img").first).to_be_visible()
    expect(page.get_by_role("heading", level=1)).to_contain_text(number)
    expect(page.locator(".receipt-items")).to_contain_text("Seřízení dvířek myčky")
    expect(page.locator("input[name=zpusob_uhrady][value=hotovost]")).to_be_checked()
    job = page.locator(
        "select[name=zakazka_id] option", has_text="Rekonstrukce koupelny"
    ).get_attribute("value")
    page.select_option("select[name=zakazka_id]", job)
    page.get_by_role("button", name="Potvrdit").click()

    # The queue continues with the demo receipt still waiting.
    expect(page.get_by_text(re.compile(r"Účtenka U\d{4}-\d{4} je potvrzená"))).to_be_visible()

    page.goto(demo_url + "/faktury")
    row = page.locator("#uctenky tr", has_text=number)
    expect(row).to_contain_text("uhrazena")
    expect(row).to_contain_text("480,00")

    page.goto(f"{demo_url}/denik?rok={day.year}")
    entry = page.locator("table.list tr", has_text=number)
    expect(entry).to_contain_text("Tržba EET – Seřízení dvířek myčky")
    expect(entry.get_by_role("link", name=number)).to_be_visible()
    entry.get_by_role("link", name=number).click()
    expect(page).to_have_url(re.compile(r"/uctenky/U\d{4}-\d{4}$"))
    expect(page.get_by_text("Zapsáno do deníku")).to_be_visible()


def test_delete_waiting_receipt_asks_first(page: Page, demo_url: str) -> None:
    login(page, demo_url)
    page.get_by_role("link", name="Účtenky EET ke kontrole: 1").click()
    page.locator("table.receipts a").first.click()
    expect(page.locator(".receipt-items")).to_contain_text("Výměna jističe")
    page.once("dialog", lambda d: d.dismiss())
    page.get_by_role("button", name="Smazat účtenku").click()
    expect(page.get_by_role("button", name="Potvrdit")).to_be_visible()
    page.once("dialog", lambda d: d.accept())
    page.get_by_role("button", name="Smazat účtenku").click()
    expect(page.get_by_text("Účtenka je smazaná.")).to_be_visible()
    expect(page.get_by_text("Žádná účtenka nečeká na kontrolu.")).to_be_visible()
