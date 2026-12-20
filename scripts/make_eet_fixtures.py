"""Generate fictional EET receipts (účtenky) like the ones the MOJE eet web app issues.

The layout and the order of the text follow a real MOJE eet receipt; every value is
made up: the seller is the demo company Jana Vzorová (IČO 99999994), the POK codes are
random-looking UUIDs. Run ``python scripts/make_eet_fixtures.py`` and review the golden
files (``*.json``) it writes into ``tests/fixtures/eet`` before committing.

``receipt_pdf`` is also used by the demo data (``scripts/demo.py``) and the E2E tests.
"""

from __future__ import annotations

import html
import json
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

OUT = ROOT / "tests" / "fixtures" / "eet"

SELLER = (
    "Jana Vzorová",
    "Ukázková 12",
    "Horní Dolní 543 21",
    "IČO: 99999994, EIČ: CZ99999994",
    "Vzorová – opravy spotřebičů",
    "fakturace@example.cz",
    "tel.: +420 600 000 000",
)

STYLE = """
@page { size: 148mm 210mm; margin: 12mm 10mm; }
body { font-family: 'DejaVu Sans'; font-size: 9pt; color: #111; }
.head { text-align: center; line-height: 1.35; margin-bottom: 4mm; }
.head .name { font-size: 12pt; }
table { width: 100%; border-collapse: collapse; }
td, th { padding: 1.2mm 0; text-align: left; font-weight: normal; }
.r { text-align: right; }
.facts { border-top: 0.6mm solid #111; border-bottom: 0.3mm solid #111; }
.items th { font-weight: bold; border-bottom: 0.2mm dotted #777; }
.items td { border-bottom: 0.2mm dotted #777; }
.total td { font-size: 11pt; font-weight: bold; border-bottom: 0.3mm solid #111; }
.foot { text-align: center; margin-top: 5mm; line-height: 1.4; }
"""


@dataclass
class Item:
    nazev: str
    cena_mj: str  # as printed, e.g. "1 250,00"
    pocet: str  # e.g. "1" or "2,5"
    cena: str


@dataclass
class Receipt:
    cislo: str
    cas: datetime
    jednotka: str
    items: list[Item]
    celkem: str
    pok: str = ""
    notes: list[str] = field(
        default_factory=lambda: ["Nejsem plátcem DPH.", "Děkuji za využití mých služeb."]
    )


def receipt_html(r: Receipt) -> str:
    e = html.escape
    head = "<br>".join(
        f'<span class="name">{e(line)}</span>' if i == 0 else e(line)
        for i, line in enumerate(SELLER)
    )
    rows = "".join(
        f"<tr><td>{e(i.nazev)}</td><td class=r>{e(i.cena_mj)}</td>"
        f"<td class=r>{e(i.pocet)}</td><td class=r>{e(i.cena)}</td></tr>"
        for i in r.items
    )
    pok = f"<p>POK: {e(r.pok)}</p>" if r.pok else ""
    notes = "<br>".join(e(n) for n in r.notes)
    return f"""<style>{STYLE}</style>
<div class="head">{head}</div>
<table class="facts">
<tr><td>Číslo dokladu</td><td class=r>{e(r.cislo)}</td></tr>
<tr><td>Datum a čas</td><td class=r>{r.cas:%d.%m.%Y %H:%M:%S}</td></tr>
<tr><td>Evidenční jedn. č.</td><td class=r>{e(r.jednotka)}</td></tr>
<tr><td>Pokladna</td><td class=r>MOJE EET</td></tr>
</table>
<table class="items">
<tr><th>Položka</th><th class=r>Kč/MJ</th><th class=r>Počet</th><th class=r>Cena Kč</th></tr>
{rows}
</table>
<table class="total"><tr><td>Celková cena</td><td class=r>{e(r.celkem)} Kč</td></tr></table>
<div class="foot">{pok}<p>{notes}</p><p><b>QR platba</b></p></div>
"""


def receipt_pdf(r: Receipt) -> bytes:
    from weasyprint import HTML  # only here: the module is imported by the demo data too

    return HTML(string=receipt_html(r)).write_pdf()  # type: ignore[no-any-return]


SAMPLES: dict[str, Receipt] = {
    "uctenka-hotove.pdf": Receipt(
        cislo="EJ100200_00001/2027",
        cas=datetime(2027, 1, 15, 10, 5, 0),
        jednotka="100200",
        items=[Item("Oprava pračky", "850,00", "1", "850,00")],
        celkem="850,00",
        pok="5f0c3a1e-7b2d-4e8f-9a61-0c2d3e4f5a6b-01",
    ),
    "uctenka-polozky.pdf": Receipt(
        cislo="EJ100200_00002/2027",
        cas=datetime(2027, 1, 18, 16, 42, 7),
        jednotka="100200",
        items=[
            Item("Výměna topného tělesa 2000 W", "1 250,00", "1", "1 250,00"),
            Item("Kabel CYKY 3x1,5", "24,50", "2,5", "61,25"),
            Item("Práce technika", "450,00", "2", "900,00"),
        ],
        celkem="2 211,25",
        pok="9e8d7c6b-5a49-4382-a716-0f1e2d3c4b5a-02",
    ),
    "uctenka-faktura.pdf": Receipt(
        cislo="EJ100200_00003/2027",
        cas=datetime(2027, 2, 3, 9, 0, 41),
        jednotka="100200",
        items=[Item("Faktura 20270003", "1 500,00", "1", "1 500,00")],
        celkem="1 500,00",
        pok="1a2b3c4d-5e6f-4a7b-8c9d-0e1f2a3b4c5d-03",
    ),
    "uctenka-storno.pdf": Receipt(
        cislo="EJ100200_00004/2027",
        cas=datetime(2027, 1, 15, 10, 31, 12),
        jednotka="100200",
        items=[Item("Oprava pračky", "850,00", "-1", "-850,00")],
        celkem="-850,00",
        pok="7c6b5a49-3827-4615-a4b3-c2d1e0f9a8b7-04",
    ),
    "uctenka-bez-pok.pdf": Receipt(
        cislo="EJ100200_00005/2027",
        cas=datetime(2027, 2, 10, 23, 58, 3),
        jednotka="100200",
        items=[Item("Výjezd technika", "300,00", "1", "300,00")],
        celkem="300,00",
    ),
}


def main() -> None:
    from app.ingest.eet import read_receipt

    OUT.mkdir(parents=True, exist_ok=True)
    for name, receipt in SAMPLES.items():
        data = receipt_pdf(receipt)
        (OUT / name).write_bytes(data)
        parsed = read_receipt(data, "99999994")
        if parsed is None:
            raise SystemExit(f"{name}: not read as a receipt")
        (OUT / f"{name}.json").write_text(
            json.dumps(parsed.as_json(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        print(name, parsed.cislo, parsed.castka, parsed.warnings)


if __name__ == "__main__":
    main()


__all__ = ["SAMPLES", "Item", "Receipt", "receipt_html", "receipt_pdf"]
