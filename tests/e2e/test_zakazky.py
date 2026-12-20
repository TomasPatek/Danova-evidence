"""Job detail on desktop and iPhone: photos taken on site, payments from the cash book."""

from __future__ import annotations

import io
import re

import pytest
from PIL import Image
from playwright.sync_api import Page, expect

from tests.e2e.test_fakturace import login

pytestmark = pytest.mark.e2e


def open_job(page: Page, url: str, name: str) -> str:
    page.goto(url + "/zakazky")
    page.get_by_role("row", name=re.compile(name)).get_by_role("link").first.click()
    expect(page.get_by_role("heading", name=re.compile(name))).to_be_visible()
    return page.url


def no_horizontal_scroll(page: Page) -> bool:
    return not page.evaluate(
        "document.documentElement.scrollWidth > document.documentElement.clientWidth"
    )


def photo() -> bytes:
    buf = io.BytesIO()
    image = Image.new("RGB", (1600, 1200), "teal")
    image.paste((240, 200, 0), (0, 0, 800, 1200))
    image.save(buf, format="JPEG")
    return buf.getvalue()


def test_add_caption_and_delete_photo(page: Page, demo_url: str) -> None:
    login(page, demo_url)
    job_url = open_job(page, demo_url, "Oprava střechy")
    gallery = page.locator("#fotky")
    expect(gallery).to_contain_text("Zatím bez fotek.")

    # Taking a photo on site: the file input offers the camera and the photo library.
    file_input = page.locator("input[name=fotky]")
    assert file_input.get_attribute("accept") == "image/*"
    assert file_input.get_attribute("multiple") is not None
    file_input.set_input_files(
        [
            {"name": "IMG_0001.JPG", "mimeType": "image/jpeg", "buffer": photo()},
            {"name": "IMG_0002.JPG", "mimeType": "image/jpeg", "buffer": photo()},
        ]
    )
    page.fill("#fotky input[name=popisek]", "Střecha před opravou")
    page.get_by_role("button", name="Nahrát fotky").click()

    expect(page.get_by_text("Fotky jsou přidané.")).to_be_visible()
    items = gallery.locator(".gallery li")
    expect(items).to_have_count(2)
    expect(items.first.locator("figcaption")).to_contain_text("Střecha před opravou")
    thumb = items.first.locator("img")
    expect(thumb).to_have_attribute("alt", "Střecha před opravou")
    thumb.scroll_into_view_if_needed()
    page.wait_for_function(
        "img => img.complete && img.naturalWidth === 400", arg=thumb.element_handle()
    )
    assert no_horizontal_scroll(page)

    # The thumbnail opens the full photo.
    thumb.click()
    expect(page).to_have_url(re.compile(r"/zakazky/Z\d{4}-\d{3}/fotky/F0001$"))
    size = page.evaluate("[document.images[0].naturalWidth, document.images[0].naturalHeight]")
    assert size == [1600, 1200]
    page.goto(job_url)

    # Change the caption of the second photo.
    second = page.locator("#fotky .gallery li").nth(1)
    second.get_by_text("Upravit").click()
    second.locator("input[name=popisek]").fill("Nové okapy")
    second.get_by_role("button", name="Uložit popisek").click()
    expect(page.get_by_text("Popisek je uložený.")).to_be_visible()
    expect(page.locator("#fotky .gallery li").nth(1)).to_contain_text("Nové okapy")

    # Delete it: a confirmation comes first; dismissing it keeps the photo.
    second = page.locator("#fotky .gallery li").nth(1)
    second.get_by_text("Upravit").click()
    messages: list[str] = []

    def dismiss(dialog) -> None:  # type: ignore[no-untyped-def]
        messages.append(dialog.message)
        dialog.dismiss()

    page.once("dialog", dismiss)
    second.get_by_role("button", name="Smazat fotku").click()
    expect(page.locator("#fotky .gallery li")).to_have_count(2)
    assert messages and "Opravdu smazat fotku „Nové okapy“" in messages[0]

    page.once("dialog", lambda dialog: dialog.accept())
    second.get_by_role("button", name="Smazat fotku").click()
    expect(page.get_by_text("Fotka je smazaná.")).to_be_visible()
    expect(page.locator("#fotky .gallery li")).to_have_count(1)
    expect(page.locator("#fotky")).not_to_contain_text("Nové okapy")


def test_job_payments_list(page: Page, demo_url: str) -> None:
    login(page, demo_url)

    # A paid invoice: income from the cash book.
    open_job(page, demo_url, "Oprava střechy")
    payments = page.locator("#platby")
    expect(payments.locator("tbody tr")).to_have_count(1)
    expect(payments).to_contain_text("+8 687,50 Kč")
    expect(payments).to_contain_text("Petr Novák")
    expect(payments.locator("dl dd").first).to_have_text("8 687,50 Kč")
    assert no_horizontal_scroll(page)

    # A paid received document: an expense; the link leads to the cash book entry.
    open_job(page, demo_url, "Rekonstrukce koupelny")
    payments = page.locator("#platby")
    expect(payments.locator("tbody tr")).to_have_count(1)
    expect(payments).to_contain_text("−1 500,00 Kč")
    expect(payments).to_contain_text("Díly Vzor s.r.o.")
    expect(payments.locator("dl dd").nth(1)).to_have_text("1 500,00 Kč")
    link = payments.locator("tbody a").first
    href = link.get_attribute("href") or ""
    assert re.fullmatch(r"/denik\?rok=\d{4}&mesic=\d{1,2}#D\d{4}-\d+", href), href
    link.click()
    expect(page.locator(f"tr[id='{href.split('#')[1]}']")).to_contain_text("1 500,00")
