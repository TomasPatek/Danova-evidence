# Daňová evidence

Self-hosted webová aplikace pro daňovou evidenci OSVČ, která není plátcem DPH. Data ukládá do CSV, takže je přečtete i bez ní.

[![CI](https://github.com/TomasPatek/Danova-evidence/actions/workflows/ci.yml/badge.svg)](https://github.com/TomasPatek/Danova-evidence/actions/workflows/ci.yml)
[![Licence: MIT](https://img.shields.io/badge/licence-MIT-blue.svg)](LICENSE.md)
[![Poslední verze](https://img.shields.io/github/v/release/TomasPatek/Danova-evidence?include_prereleases&label=verze)](https://github.com/TomasPatek/Danova-evidence/releases)

![Hlavní obrazovka](docs/img/prehled.png)

## Co aplikace umí

- Přihlášení jedním uživatelem, průvodce prvním spuštěním, vlastní logo a barvy.
- Data v CSV souborech, které otevřete v Excelu nebo Numbers.
- Záznam každé změny do auditního logu.
- Kontakty s načtením údajů z ARES.
- Vydané faktury s PDF, QR platbou a ISDOC, odeslání e-mailem, číselná řada bez děr, storno.
- Zakázky s přehledem fakturace, přímých nákladů a rozdílu; upozornění na dokončené zakázky bez faktury a na nepřeúčtovaný materiál.
- Peněžní deník ve sloupcích tiskopisu ET 328 s kontrolními součty a zůstatky pokladny a účtu.
- Přijaté doklady: nahrání PDF, fotky nebo ISDOC, automatické čtení (ISDOC, QR platba, text PDF), fronta Ke kontrole, šablony dodavatelů.
- Stahování pošty každých 15 minut: notifikace Air Bank se párují s fakturami a doklady a zapisují do deníku, doklady z příloh jdou do fronty Ke kontrole. Načítání měsíčního výpisu přibude.
- Focení účtenek z mobilu a rozpoznání textu (OCR) ze skenů a fotek.
- Účtenky EET vystavené ve státní aplikaci MOJE eet: převzetí z e-mailu nebo nahráním,
  zápis tržby do deníku, úhrada faktury a párování platby QR kódem nebo kartou.
- Majetek s rovnoměrnými i zrychlenými odpisy, roční přehled s podklady k přiznání a přehledům pro ČSSZ a zdravotní pojišťovnu, export do PDF a Markdownu.
- Uzamčení uzavřeného roku proti změnám.
- Noční šifrovaná záloha do cloudu nebo do složky (restic, rclone) a obnova jedním příkazem.
- Ikona na ploše iPhonu.

## Co aplikace neumí

- DPH a kontrolní hlášení (je pro neplátce DPH).
- Evidenci tržeb (EET) sama neprovádí; účtenky vystavené v MOJE eet jen převezme do evidence.
- Podvojné účetnictví a mzdy.
- Zabezpečit provoz na internetu bez další přípravy. Výchozí je lokální síť; pro veřejnou
  adresu je potřeba HTTPS a přístupový klíč, viz [Přístup z internetu](docs/verejny-web.md).

## Rychlý start

1. Stáhněte repozitář (`git clone` nebo ZIP) a vytvořte v něm složky `data` a `config`.
2. Zkopírujte `.env.example` na `.env` a vyplňte `SECRET_KEY`.
3. Spusťte `docker compose up -d --build` a otevřete `http://<adresa-serveru>:8000`. Průvodce vás provede nastavením.

Podrobně: [instalace na server](docs/instalace-server.md) nebo [na vlastní počítač](docs/instalace-lokalne.md).

## Dokumentace

- [Instalace na server s Linuxem](docs/instalace-server.md)
- [Instalace na Windows a macOS](docs/instalace-lokalne.md)
- [Fakturace: kontakty, zakázky a faktury](docs/fakturace.md)
- [Účtenky EET z MOJE eet](docs/eet.md)
- [Přijaté doklady](docs/doklady.md)
- [Peněžní deník](docs/denik.md)
- [Banka a pošta: párování plateb](docs/banka.md)
- [Majetek, roční přehled a uzamčení roku](docs/rocni-prehled.md)
- [Aplikace v mobilu](docs/mobil.md)
- [Jak přidat parser další banky](docs/banky.md)
- [Konfigurace](docs/konfigurace.md)
- [Přístup z internetu a přístupové klíče](docs/verejny-web.md)
- [Zálohování a obnova](docs/zalohovani.md)
- [Aktualizace](docs/aktualizace.md)
- [Formát CSV souborů](docs/csv-format.md)
- [Jak přispět do projektu](CONTRIBUTING.md)

## Upozornění

Software je poskytován bez záruky. Nenahrazuje daňového poradce. Za správnost a úplnost evidence odpovídá uživatel.

## Komerční podpora

Instalaci, úpravy na míru a roční podporu nabízí [topalux.cz](https://topalux.cz).

## Licence

[MIT](LICENSE.md)
