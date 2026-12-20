"""Reading receipts issued in MOJE eet (EET 2.0) from their PDF text layer."""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import pytest

from app.ingest.eet import (
    NO_POK,
    invoice_numbers_in,
    is_eet_receipt_text,
    parse_item,
    parse_receipt,
    read_receipt,
)
from app.ingest.pdftext import pdf_text
from scripts.make_eet_fixtures import SAMPLES, receipt_pdf

FIXTURES = Path(__file__).parents[1] / "fixtures" / "eet"
OTHER = Path(__file__).parents[1] / "fixtures" / "doklady"
OWN_ICO = "99999994"
D = Decimal

TEXT = """Jana Vzorová
Ukázková 12
IČO: 99999994, EIČ: CZ99999994
Číslo dokladu EJ100200_00007/2027
Datum a čas 01.03.2027 08:15:00
Evidenční jedn. č. 100200
Pokladna MOJE EET
Položka Kč/MJ Počet Cena Kč
{items}
Celková cena {total} Kč
POK: 5f0c3a1e-7b2d-4e8f-9a61-0c2d3e4f5a6b-01
Nejsem plátcem DPH."""


@pytest.mark.parametrize("name", sorted(SAMPLES))
def test_golden_files(name: str) -> None:
    data = (FIXTURES / name).read_bytes()
    receipt = read_receipt(data, OWN_ICO)
    assert receipt is not None
    golden = json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))
    assert receipt.as_json() == golden


def test_fixture_text_layer_round_trips() -> None:
    """The committed PDFs are what the generator makes, line by line like MOJE eet."""
    for name, sample in SAMPLES.items():
        committed = pdf_text((FIXTURES / name).read_bytes())
        assert committed == pdf_text(receipt_pdf(sample)), name
        lines = committed.split("\n")
        assert f"Číslo dokladu {sample.cislo}" in lines
        assert "Pokladna MOJE EET" in lines
        assert f"Celková cena {sample.celkem} Kč" in lines


def test_values_of_cash_receipt() -> None:
    receipt = read_receipt((FIXTURES / "uctenka-hotove.pdf").read_bytes(), OWN_ICO)
    assert receipt is not None
    assert receipt.cislo == "EJ100200_00001/2027"
    assert receipt.datum is not None and receipt.datum.isoformat() == "2027-01-15"
    assert receipt.cas == "10:05:00"
    assert receipt.evidencni_jednotka == "100200"
    assert receipt.pokladna == "MOJE EET"
    assert receipt.castka == D("850.00")
    assert receipt.pok == "5f0c3a1e-7b2d-4e8f-9a61-0c2d3e4f5a6b-01"
    assert receipt.items_text() == "Oprava pračky: 1 × 850,00 Kč = 850,00 Kč"
    assert receipt.warnings == []


def test_storno_and_missing_pok() -> None:
    storno = read_receipt((FIXTURES / "uctenka-storno.pdf").read_bytes(), OWN_ICO)
    assert storno is not None and storno.castka == D("-850.00")
    assert storno.polozky[0].pocet == D("-1")
    no_pok = read_receipt((FIXTURES / "uctenka-bez-pok.pdf").read_bytes(), OWN_ICO)
    assert no_pok is not None and no_pok.pok == ""
    assert no_pok.warnings == [NO_POK]


def test_someone_elses_receipt_is_an_ordinary_document() -> None:
    data = (FIXTURES / "uctenka-hotove.pdf").read_bytes()
    assert read_receipt(data, "00006947") is None
    assert read_receipt(data, "") is None


@pytest.mark.parametrize(
    "name", ["faktura-radky.pdf", "faktura-sloupce.pdf", "vydana-airbank.pdf", "sken.pdf"]
)
def test_other_documents_are_not_receipts(name: str) -> None:
    assert read_receipt((OTHER / name).read_bytes(), OWN_ICO) is None


def test_not_a_pdf() -> None:
    assert read_receipt(b"\x89PNG\r\n\x1a\nxx", OWN_ICO) is None
    assert read_receipt(b"%PDF-1.7 broken", OWN_ICO) is None


def test_detection_tolerates_case_and_spacing() -> None:
    text = TEXT.format(items="Oprava 100,00 1 100,00", total="100,00")
    assert is_eet_receipt_text(text.replace("Pokladna MOJE EET", "Pokladna:  Moje  eet"))
    assert not is_eet_receipt_text(text.replace("Pokladna MOJE EET", "Pokladna 1"))
    assert not is_eet_receipt_text(text.replace("EJ100200_00007/2027", "2027-0007"))


@pytest.mark.parametrize(
    ("line", "name", "unit", "qty", "price"),
    [
        ("Oprava test 1,00 1 1,00", "Oprava test", "1.00", "1", "1.00"),
        ("Kotel 12 345,00 1 12 345,00", "Kotel", "12345.00", "1", "12345.00"),
        ("Kabel 2 500,00 1 500,00", "Kabel 2", "500.00", "1", "500.00"),
        ("Kabel 2 500,00 1 2 500,00", "Kabel", "2500.00", "1", "2500.00"),
        ("Kabel CYKY 3x1,5 24,50 2,5 61,25", "Kabel CYKY 3x1,5", "24.50", "2.5", "61.25"),
        ("Žárovka 60 W 1 000,00 2 2 000,00", "Žárovka 60 W", "1000.00", "2", "2000.00"),
        ("Vratka −100,00 1 −100,00", "Vratka", "-100.00", "1", "-100.00"),
        ("Oprava 850,00 -1 -850,00", "Oprava", "850.00", "-1", "-850.00"),
        ("Hodina práce 450,50 1,5 675,75", "Hodina práce", "450.50", "1.5", "675.75"),
    ],
)
def test_item_lines(line: str, name: str, unit: str, qty: str, price: str) -> None:
    item = parse_item(line)
    assert item is not None
    assert (item.nazev, item.cena_mj, item.pocet, item.cena) == (name, D(unit), D(qty), D(price))


def test_item_line_without_numbers() -> None:
    assert parse_item("Děkuji za nákup") is None


def test_multiple_items_wrapped_name_and_thousands() -> None:
    items = "\n".join(
        [
            "Výměna topného tělesa 2000 W 1 250,00 1 1 250,00",
            "Velmi dlouhý název položky, který se",
            "zalomil na druhý řádek 100,00 2 200,00",
        ]
    )
    receipt = parse_receipt(TEXT.format(items=items, total="1 450,00"))
    assert receipt is not None
    assert [i.nazev for i in receipt.polozky] == [
        "Výměna topného tělesa 2000 W",
        "Velmi dlouhý název položky, který se zalomil na druhý řádek",
    ]
    assert receipt.castka == D("1450.00")
    assert receipt.warnings == []


def test_total_mismatch_and_unreadable_parts_are_warned() -> None:
    receipt = parse_receipt(TEXT.format(items="Oprava 100,00 1 100,00", total="150,00"))
    assert receipt is not None
    assert "Součet položek nesedí s celkovou cenou účtenky." in receipt.warnings
    broken = parse_receipt(
        TEXT.format(items="Oprava 100,00 1 100,00", total="sto")
        .replace("Datum a čas 01.03.2027 08:15:00", "Datum a čas ?")
        .replace("POK: 5f0c3a1e-7b2d-4e8f-9a61-0c2d3e4f5a6b-01", "")
    )
    assert broken is not None
    assert broken.datum is None and broken.castka is None
    assert broken.warnings == [
        "Datum účtenky se nepodařilo přečíst.",
        "Celkovou cenu účtenky se nepodařilo přečíst.",
        NO_POK,
    ]


def test_invoice_numbers_in_items() -> None:
    items = "Faktura 20270012: 1 × 1 500,00 Kč = 1 500,00 Kč"
    assert invoice_numbers_in(items, ["20270012", "20270001", "2027001"]) == ["20270012"]
    assert invoice_numbers_in("Faktura 202700123", ["20270012"]) == []
