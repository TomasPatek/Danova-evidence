"""Invoice form in the browser (audit 2026-12, round 2): lines, selects, copy, sent by hand."""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.test_fakturace import login

pytestmark = pytest.mark.e2e


def test_lines_remove_subtotals_and_invalid_price(page: Page, demo_url: str) -> None:
    login(page, demo_url)
    page.goto(demo_url + "/faktury/nova")
    lines = page.locator("#polozky .line")
    expect(lines).to_have_count(3)

    lines.nth(0).locator("input[name=popis]").fill("Montáž")
    lines.nth(0).locator("input[name=mnozstvi]").fill("2")
    lines.nth(0).locator("input[name=cena]").fill("350")
    expect(lines.nth(0).locator(".line-sum")).to_have_text("Celkem 700,00 Kč")

    # A typo in the price: the line is marked and the total says it is incomplete.
    lines.nth(1).locator("input[name=popis]").fill("Lišty")
    lines.nth(1).locator("input[name=cena]").fill("12OO")
    expect(lines.nth(1)).to_have_class(re.compile("line-invalid"))
    expect(lines.nth(1).locator(".line-sum")).to_contain_text("neplatné")
    expect(page.locator("#soucet")).to_contain_text("Součet je neúplný: položka 2")
    expect(page.locator("#soucet .sum")).to_contain_text("700,00 Kč")
    lines.nth(1).locator("input[name=cena]").fill("1200")
    expect(lines.nth(1)).not_to_have_class(re.compile("line-invalid"))
    expect(page.locator("#soucet")).not_to_contain_text("neúplný")
    expect(page.locator("#soucet .sum")).to_contain_text("1 900,00 Kč")

    # Removing the first line renumbers the rest and recomputes the total.
    lines.nth(0).get_by_role("button", name="Odebrat řádek").click()
    expect(lines).to_have_count(2)
    expect(lines.nth(0).locator(".line-no")).to_have_text("Položka 1")
    expect(lines.nth(0).locator("input[name=popis]")).to_have_value("Lišty")
    expect(page.locator("#soucet .sum")).to_contain_text("1 200,00 Kč")

    # The last line is only emptied, never removed.
    lines.nth(1).get_by_role("button", name="Odebrat řádek").click()
    lines.nth(0).get_by_role("button", name="Odebrat řádek").click()
    expect(lines).to_have_count(1)
    expect(lines.nth(0).locator("input[name=popis]")).to_have_value("")
    expect(page.locator("#soucet .sum")).to_contain_text("—")

    # A line added later gets its number too.
    page.get_by_role("button", name="Přidat řádek").click()
    expect(lines.nth(1).locator(".line-no")).to_have_text("Položka 2")


def test_customer_and_job_selects(page: Page, demo_url: str) -> None:
    login(page, demo_url)
    page.goto(demo_url + "/faktury/nova")
    customer = page.locator("select[name=kontakt_id]")
    expect(customer.locator("option", has_text="Stavebniny Vzor")).to_have_count(0)
    jobs = page.locator("select[name=zakazka_id] option")
    expect(jobs).to_have_count(1)  # nothing until a customer is chosen
    customer.select_option(label="Obec Vzorov (99990016)")
    expect(page.locator("select[name=zakazka_id] option", has_text="koupelny")).to_have_count(1)
    expect(page.locator("select[name=zakazka_id] option", has_text="okapů")).to_have_count(1)
    bathroom = page.locator("select[name=zakazka_id] option", has_text="koupelny")
    page.locator("select[name=zakazka_id]").select_option(bathroom.get_attribute("value"))
    # Petr Novák's only job is paid: nothing of Obec Vzorov stays offered or selected.
    customer.select_option(label="Petr Novák")
    expect(page.locator("select[name=zakazka_id] option", has_text="koupelny")).to_have_count(0)
    expect(page.locator("select[name=zakazka_id]")).to_have_value("")


def test_issue_similar_and_mark_sent(page: Page, demo_url: str) -> None:
    login(page, demo_url)
    page.goto(demo_url + "/faktury")
    page.locator("table.list a[href^='/faktury/']").last.click()
    original = re.search(r"/faktury/(\d{8})", page.url).group(1)  # type: ignore[union-attr]
    page.get_by_role("link", name="Vystavit podobnou").click()
    expect(page).to_have_url(re.compile(rf"/faktury/nova\?podle={original}"))
    expect(page.get_by_text(f"Předvyplněno podle faktury {original}")).to_be_visible()
    expect(page.locator("input[name=popis]").first).not_to_have_value("")
    page.get_by_role("button", name="Vystavit fakturu").click()
    expect(page.get_by_role("heading", name=re.compile(r"Faktura \d{8}"))).to_be_visible()
    assert original not in page.url

    # E-mail is not set up in the demo: the invoice is marked as sent by hand.
    expect(page.get_by_text("Odesílání e-mailů z aplikace není nastavené")).to_be_visible()
    page.get_by_role("button", name="Označit jako odeslanou").click()
    expect(page.get_by_text("Faktura označena jako odeslaná.")).to_be_visible()
    expect(page.locator(".badge-odeslana")).to_be_visible()
