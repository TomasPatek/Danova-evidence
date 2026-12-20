# Formát CSV souborů

> Tento soubor je generovaný z kódu (`python -m app.storage.docs`). Neupravujte ho ručně.

## K čemu slouží

CSV soubory ve složce `/data` jsou hlavní úložiště aplikace, ne export. Tento popis
vám umožní pracovat s daty i bez aplikace: otevřít je v Excelu nebo Numbers,
zkontrolovat je nebo z nich něco spočítat.

## Co je potřeba předem

- Přístup ke složce `data` (na serveru nebo ze zálohy).
- Program na tabulky: Microsoft Excel, Apple Numbers nebo LibreOffice Calc.

## Postup

1. Než soubor upravíte ručně, zastavte aplikaci (`docker compose stop`) nebo pracujte s kopií.
2. Soubor otevřete dvojklikem. Český Excel ho načte bez průvodce importem.
3. Po ruční úpravě uložte soubor zase jako CSV (UTF-8, oddělovač středník).
4. Aplikaci spusťte. Při chybě ve formátu vypíše soubor, řádek a sloupec.

## Společná pravidla

- Kódování UTF-8 s BOM, oddělovač `;`, první řádek je hlavička, konce řádků CRLF.
- Text se středníkem, uvozovkami nebo novým řádkem je v uvozovkách podle RFC 4180.
- Datum `RRRR-MM-DD`, částky s desetinnou čárkou a bez oddělovače tisíců (`1234,50`).
- Prázdná buňka znamená „nevyplněno“.
- Každý záznam má neměnné `id`; vazby mezi soubory jdou přes `id`.
- Text začínající znakem `=`, `+`, `-`, `@`, tabulátorem nebo apostrofem je uložen
  s apostrofem navíc na začátku (`'=…`). Tabulkový program ho pak nespustí jako vzorec.
  Aplikace apostrof při čtení odstraní.
- Soubory s rokem v cestě leží ve složce roku, např. `2026/denik.csv`.
- Každou změnu zapisuje aplikace do `audit.csv`.

## Ověření

Otevřete soubor v Excelu. Diakritika je správně, každý sloupec je ve vlastní buňce
a částky jsou zarovnané doprava (Excel je bere jako čísla).

## Časté problémy

- **Excel zobrazí vše v jednom sloupci:** soubor byl uložen s čárkou jako oddělovačem.
  Uložte ho znovu jako „CSV (oddělený středníkem)“.
- **Rozbitá diakritika:** soubor byl uložen v jiném kódování než UTF-8.
- **Aplikace hlásí neznámý sloupec:** v hlavičce je sloupec, který aplikace nezná.
  Přejmenujte ho zpět nebo odstraňte.

## Soubory

### `kontakty.csv`

Odběratelé a dodavatelé. Faktury, zakázky a doklady na ně odkazují přes `id`.

| Sloupec | Typ | Popis |
| --- | --- | --- |
| `id` | text | Neměnný identifikátor, např. `K0001`. |
| `typ` | text | `odběratel`, `dodavatel` nebo `obojí`. |
| `ico` | text | IČO (8 číslic), u soukromé osoby prázdné. |
| `dic` | text | DIČ, např. `CZ12345678`. |
| `nazev` | text | Název firmy nebo jméno a příjmení. |
| `ulice` | text | Ulice a číslo. |
| `mesto` | text | Obec. |
| `psc` | text | PSČ. |
| `email` | text | E-mail pro zasílání faktur. |
| `telefon` | text | Telefon. |
| `poznamka` | text | Volná poznámka. |
| `ares_aktualizovano` | datum (`RRRR-MM-DD`) | Kdy byly údaje naposledy načteny z ARES; prázdné, pokud byly zadány ručně. |

### `zakazky.csv`

Zakázky. Faktury, doklady a platby se k nim připojují přes `zakazka_id`.

| Sloupec | Typ | Popis |
| --- | --- | --- |
| `id` | text | Neměnný identifikátor `ZRRRR-NNN`, např. `Z2026-001`. |
| `kontakt_id` | text | Zákazník, odkaz na `kontakty.csv`. |
| `nazev` | text | Krátký název zakázky. |
| `adresa_realizace` | text | Kde se zakázka provádí. |
| `stav` | text | Celkový stav: `poptávka`, `rozpracováno`, `dokončeno`, `vyfakturováno` nebo `uhrazeno`. Bez nestornované faktury je stejný jako `stav_prace`; s fakturou ho aplikace nastaví na `vyfakturováno`, a když jsou všechny nestornované faktury zaplacené, na `uhrazeno`. |
| `datum_zalozeni` | datum (`RRRR-MM-DD`) | Kdy byla zakázka založena. |
| `datum_dokonceni` | datum (`RRRR-MM-DD`) | Kdy byla dokončena; prázdné, dokud běží. |
| `poznamka` | text | Volná poznámka. |
| `stav_prace` | text | Stav práce, jak ho nastavil uživatel: `poptávka`, `rozpracováno` nebo `dokončeno`. Faktury ho nemění. Prázdné u zakázek ze starších verzí: pak platí `stav`, a pokud je to `vyfakturováno` nebo `uhrazeno`, bere se zakázka jako `dokončeno`. |

### `zakazky-fotky.csv`

Fotky k zakázkám. Soubory jsou ve složce `zakazky/<id zakázky>/` vedle tohoto souboru: `<id>.jpg` (zmenšená fotka bez údajů EXIF, tedy i bez polohy) a `<id>-nahled.jpg` (náhled do galerie).

| Sloupec | Typ | Popis |
| --- | --- | --- |
| `id` | text | Neměnný identifikátor `FNNNN`, např. `F0001`. |
| `zakazka_id` | text | Zakázka, odkaz na `zakazky.csv`. |
| `soubor` | text | Cesta k fotce v `/data`, např. `zakazky/Z2026-001/F0001.jpg`. |
| `popisek` | text | Popisek fotky; může být prázdný. |
| `pridano` | datum a čas (`RRRR-MM-DDTHH:MM:SS+01:00`) | Kdy byla fotka nahrána. |
| `puvodni_nazev` | text | Název souboru z telefonu nebo počítače. |

### `RRRR/faktury-vydane.csv`

Vydané faktury roku. Vystavená faktura se nemaže, jen se stornuje. Položky jsou v `faktury-vydane-polozky.csv`.

| Sloupec | Typ | Popis |
| --- | --- | --- |
| `cislo` | text | Číslo faktury `RRRRNNNN`, řada bez děr. Je i variabilním symbolem. |
| `kontakt_id` | text | Odběratel, odkaz na `kontakty.csv`. |
| `zakazka_id` | text | Zakázka, odkaz na `zakazky.csv`; může být prázdné. |
| `datum_vystaveni` | datum (`RRRR-MM-DD`) | Datum vystavení. |
| `datum_splatnosti` | datum (`RRRR-MM-DD`) | Datum splatnosti. |
| `vs` | text | Variabilní symbol (stejný jako číslo faktury). |
| `castka` | částka (`1234,50`) | Celková částka k úhradě. |
| `mena` | text | Měna, zatím vždy `CZK`. |
| `stav` | text | `vystavena`, `odeslana`, `uhrazena` nebo `stornovana`. |
| `datum_odeslani` | datum (`RRRR-MM-DD`) | Kdy byla faktura odeslána e-mailem. |
| `datum_uhrady` | datum (`RRRR-MM-DD`) | Kdy byla faktura uhrazena. |
| `duvod_storna` | text | Důvod storna; vyplněno jen u stornované faktury. |
| `soubor_pdf` | text | PDF faktury, cesta v rámci složky roku. |
| `poznamka` | text | Poznámka vytištěná na faktuře. |
| `zdroj` | text | Kde faktura vznikla: prázdné = v aplikaci, jinak např. `Air Bank` (převzatá faktura, PDF je originál a aplikace ho nemění). |

### `RRRR/faktury-vydane-polozky.csv`

Položky vydaných faktur. Součet `celkem` položek je `castka` faktury.

| Sloupec | Typ | Popis |
| --- | --- | --- |
| `id` | text | Identifikátor položky `cislo-poradi`, např. `20260001-1`. |
| `faktura_cislo` | text | Číslo faktury, odkaz na `faktury-vydane.csv`. |
| `poradi` | celé číslo | Pořadí položky na faktuře, od 1. |
| `popis` | text | Text položky. |
| `mnozstvi` | číslo (`1,5`) | Množství. |
| `jednotka` | text | Jednotka, např. `ks`, `hod`, `m²`. |
| `cena_jednotkova` | částka (`1234,50`) | Cena za jednotku. |
| `celkem` | částka (`1234,50`) | Množství × cena za jednotku, zaokrouhleno na haléře. |

### `RRRR/doklady-prijate.csv`

Přijaté doklady (faktury a účtenky od dodavatelů). Soubory leží ve složce `doklady/` roku a jmenují se podle `id`. Výdaj se do deníku zapíše při úhradě.

| Sloupec | Typ | Popis |
| --- | --- | --- |
| `id` | text | Neměnný identifikátor `PDRRRR-NNN`, např. `PD2027-001`. |
| `typ` | text | `faktura`, `účtenka` nebo `jiný`; `vydaná faktura` = vaše faktura vystavená jinde (Air Bank), čeká na převzetí do vydaných faktur. |
| `kontakt_id` | text | Dodavatel, odkaz na `kontakty.csv` (po potvrzení). |
| `dodavatel_ico` | text | IČO dodavatele, jak bylo na dokladu. |
| `dodavatel_nazev` | text | Název dodavatele, jak byl na dokladu. |
| `cislo_dodavatele` | text | Číslo dokladu u dodavatele. |
| `datum_vystaveni` | datum (`RRRR-MM-DD`) | Datum vystavení. |
| `datum_splatnosti` | datum (`RRRR-MM-DD`) | Datum splatnosti. |
| `castka` | částka (`1234,50`) | Celková částka včetně DPH (neplátce DPH ji uplatní celou). |
| `mena` | text | Měna, zatím jen `CZK`. |
| `vs` | text | Variabilní symbol pro úhradu. |
| `ucet` | text | Účet dodavatele (číslo/kód banky nebo IBAN). |
| `popis` | text | Co bylo nakoupeno. |
| `kategorie` | celé číslo | Sloupec výdajů ET 328 (15–23). |
| `zakazka_id` | text | Zakázka, na kterou byl nákup; prázdné = režie. |
| `soubor` | text | Soubor dokladu, cesta v rámci složky roku. |
| `zdroj` | text | `e-mail`, `foto`, `upload` nebo `ručně`. |
| `stav` | text | `ke kontrole`, `potvrzen` nebo `uhrazen`. |
| `datum_uhrady` | datum (`RRRR-MM-DD`) | Kdy byl doklad zaplacen. |
| `zpusob_uhrady` | text | `převod`, `hotovost`, `karta` nebo `QR na místě`. |
| `navazuje_na` | text | Doklad patří ke stejné platbě jako uvedený doklad (stejný účet dodavatele a VS, např. konečná faktura k zaplacené záloze); výdaj se do deníku zapisuje jen jednou, u uvedeného dokladu. |
| `samostatny` | `ano` / `ne` | Uživatel potvrdil, že doklad je samostatná platba; automaticky se nepropojí. |
| `nejista_pole` | text | Pole, která aplikace přečetla nejistě (oddělená čárkou); po kontrole prázdné. |
| `poznamka` | text | Volná poznámka. |
| `otisk` | text | SHA-256 otisk souboru dokladu, podle kterého se pozná stejný soubor nahraný znovu. U starších dokladů může být prázdný; aplikace ho pak spočítá ze souboru, až ho potřebuje. |
| `neni_duplicita` | `ano` / `ne` | Uživatel potvrdil, že doklad není duplicitou dříve nahraného dokladu. |
| `interni_cislo` | text | Interní číslo `VRRRR-NNNN` ze souvislé řady roku, např. `V2027-0001`. Přidělí se při potvrzení dokladu (rok podle složky dokladu) a už se nemění; doklad, který čeká na kontrolu, ho ještě nemá. |

### `RRRR/uctenky.csv`

Účtenky EET vystavené v aplikaci MOJE eet a převzaté do evidence (rok podle data účtenky). PDF leží ve složce `uctenky/` roku a jmenuje se podle `id`. Zákonnou evidenci tržby provedla MOJE eet; tady je jen záznam a vazba na peněžní deník.

| Sloupec | Typ | Popis |
| --- | --- | --- |
| `id` | text | Neměnný identifikátor `URRRR-NNNN`, např. `U2027-0001`. |
| `cislo` | text | Číslo účtenky z MOJE eet, např. `EJ100200_00001/2027`. |
| `evidencni_jednotka` | text | Číslo evidenční jednotky z účtenky. |
| `pokladna` | text | Pokladna z účtenky, např. `MOJE EET`. |
| `datum` | datum (`RRRR-MM-DD`) | Datum z účtenky (místní čas). |
| `cas` | text | Čas z účtenky `HH:MM:SS`. |
| `castka` | částka (`1234,50`) | Celková cena z účtenky; u storna záporná. |
| `polozky` | text | Položky účtenky, každá na vlastním řádku: `název: počet × cena za MJ = cena`. |
| `pok` | text | Potvrzovací kód POK z účtenky; prázdné = účtenka bez POK. |
| `soubor` | text | PDF účtenky, cesta v rámci složky roku. |
| `zdroj` | text | `e-mail` nebo `upload`. |
| `otisk` | text | SHA-256 otisk PDF, podle kterého se pozná stejný soubor. |
| `stav` | text | `ke kontrole`, `čeká na platbu` (QR nebo karta, čeká na platbu v bance), `uhrazena` (je v peněžním deníku) nebo `k faktuře` (QR nebo karta, platí fakturu; úhrada se páruje u faktury). |
| `zpusob_uhrady` | text | `hotovost` nebo `QR nebo karta` (po kontrole). |
| `datum_uhrady` | datum (`RRRR-MM-DD`) | Datum zápisu úhrady do deníku. |
| `zakazka_id` | text | Zakázka, ke které tržba patří; prázdné = bez zakázky. |
| `kontakt_id` | text | Odběratel, odkaz na `kontakty.csv` (nepovinné). |
| `faktura` | text | Vydaná faktura, kterou účtenka platí (nepovinné). |
| `denik_id` | text | Zápisy v deníku vytvořené z účtenky (oddělené čárkou). |
| `poznamka` | text | Volná poznámka. |

### `RRRR/denik.csv`

Peněžní deník roku. Každý řádek je jeden pohyb peněz v pokladně nebo na účtu, s datem skutečné úhrady. Sloupec `kategorie` je číslo sloupce tiskopisu ET 328.

| Sloupec | Typ | Popis |
| --- | --- | --- |
| `id` | text | Neměnný identifikátor `DRRRR-NNNN`. |
| `datum_uhrady` | datum (`RRRR-MM-DD`) | Datum skutečné úhrady (ne datum vystavení). |
| `cislo_dokladu` | text | Číslo dokladu ve sloupci *b* ET 328: u účtu kód transakce z notifikace banky, bez něj číslo faktury nebo přijatého dokladu, u hotovosti příjmový `PPD1/27…` nebo výdajový `VPD1/27…` pokladní doklad (číslo/dvojčíslí roku), u tržby z účtenky EET v hotovosti číslo účtenky (`EJ…`), u bankovního pohybu bez dokladu `B1…`. |
| `doklad_id` | text | Vazba na vydanou fakturu, přijatý doklad nebo účtenku EET (`U…`). |
| `popis` | text | Text zápisu (sloupec *c* ET 328). |
| `smer` | text | `příjem` nebo `výdaj` (z pohledu pokladny nebo účtu). |
| `castka` | částka (`1234,50`) | Částka, vždy kladná. |
| `ucet` | text | `hotovost` (sloupce 1–3) nebo `banka` (sloupce 4–5). |
| `zpusob_uhrady` | text | `převod`, `hotovost`, `karta` nebo `QR na místě` (pro případné EET). |
| `kategorie` | celé číslo | Sloupec ET 328: příjmy 9–13, výdaje 15–23, převod mezi pokladnou a účtem 6 nebo 7. |
| `danove_uznatelny` | `ano` / `ne` | `ano`, pokud zápis ovlivňuje základ daně (sloupce 9, 10 a 15–19). |
| `zakazka_id` | text | Zakázka, ke které zápis patří; prázdné = režie. |
| `poznamka` | text | Volná poznámka. |
| `priloha` | text | Fotka nebo sken dokladu k zápisu (hlavně pokladní doklad), např. `pokladna/D2027-0004.jpg` ve složce roku; jinak prázdné. |

### `RRRR/banka.csv`

Pohyby na podnikatelském účtu z notifikací a výpisů banky. Stejná transakce z obou zdrojů se sloučí podle kódu transakce. Spárovaný pohyb má zápis v deníku.

| Sloupec | Typ | Popis |
| --- | --- | --- |
| `id` | text | Neměnný identifikátor `BPRRRR-NNNN`. |
| `datum` | datum (`RRRR-MM-DD`) | Datum zaúčtování v bance. |
| `smer` | text | `příjem` nebo `výdaj`. |
| `castka` | částka (`1234,50`) | Částka, vždy kladná. |
| `protiucet` | text | Účet protistrany (číslo/kód banky). |
| `protiucet_nazev` | text | Název protistrany, jak ho uvádí banka. |
| `vs` | text | Variabilní symbol. |
| `ks` | text | Konstantní symbol. |
| `ss` | text | Specifický symbol. |
| `zprava` | text | Zpráva pro příjemce. |
| `popis` | text | Typ pohybu podle banky, např. `Platba Cvakem`. |
| `kod_transakce` | text | Kód transakce v bance; slouží ke sloučení duplicit. |
| `zdroj` | text | `notifikace`, `výpis` nebo `notifikace, výpis`. |
| `parovani` | text | Spárovaná faktura nebo přijatý doklad; u jiného zápisu prázdné. |
| `stav` | text | `nespárováno`, `spárováno` nebo `ignorováno`. |
| `denik_id` | text | Zápisy v deníku vytvořené z pohybu (oddělené čárkou). |
| `poznamka` | text | Volná poznámka, u ignorovaného pohybu důvod. |

### `zustatky.csv`

Zůstatky podnikatelského účtu, jak je banka oznámila e-mailem (obvykle ke konci měsíce). Slouží ke kontrole, že pohyby v bance i peněžní deník dávají stejný zůstatek; ten se počítá vždy znovu, ukládá se jen údaj banky.

| Sloupec | Typ | Popis |
| --- | --- | --- |
| `id` | text | Den zůstatku `RRRR-MM-DD`; jedna zpráva na den. |
| `datum` | datum (`RRRR-MM-DD`) | Den, ke kterému (na jeho konci) zůstatek platí. |
| `ucet` | text | Účet, číslo/kód banky. |
| `zustatek` | částka (`1234,50`) | Zůstatek podle banky (dostupný zůstatek). |
| `prijato` | datum a čas (`RRRR-MM-DDTHH:MM:SS+01:00`) | Kdy aplikace zprávu zpracovala. |

### `majetek.csv`

Karty hmotného majetku nad 80 000 Kč. Odpisy se počítají podle odpisové skupiny a způsobu a do základu daně se připočítávají v ročním přehledu.

| Sloupec | Typ | Popis |
| --- | --- | --- |
| `id` | text | Neměnný identifikátor `M0001`. |
| `nazev` | text | Název majetku. |
| `datum_porizeni` | datum (`RRRR-MM-DD`) | Datum pořízení a uvedení do užívání. |
| `vstupni_cena` | částka (`1234,50`) | Vstupní cena včetně DPH (neplátce). |
| `odpisova_skupina` | celé číslo | Odpisová skupina 1–6 (§ 30 ZDP). |
| `zpusob_odpisu` | text | `rovnoměrný` (§ 31) nebo `zrychlený` (§ 32). |
| `datum_vyrazeni` | datum (`RRRR-MM-DD`) | Datum vyřazení (prodej, likvidace); jinak prázdné. |
| `zpusob_vyrazeni` | text | `prodej` nebo `likvidace`: zůstatková cena je v roce vyřazení výdajem (§ 24 odst. 2 písm. b) ZDP); `jiný` (dar, škoda, osobní spotřeba): zůstatková cena se automaticky neuplatní. Prázdné u nevyřazeného majetku (u staršího záznamu s datem vyřazení se bere jako `jiný`). |
| `doklad_id` | text | Přijatý doklad o pořízení, např. `PD2027-005`. |
| `preruseno` | text | Roky, ve kterých se neodpisuje, oddělené čárkou. |
| `poznamka` | text | Volná poznámka. |

### `audit.csv`

Záznam všech změn v datových souborech. Každý změněný sloupec má vlastní řádek. Soubor se jen doplňuje, nikdy se z něj nemaže.

| Sloupec | Typ | Popis |
| --- | --- | --- |
| `cas` | datum a čas (`RRRR-MM-DDTHH:MM:SS+01:00`) | Kdy ke změně došlo (místní čas s časovou zónou). |
| `soubor` | text | Cesta k souboru v `/data`, např. `2026/denik.csv`. |
| `zaznam_id` | text | Hodnota `id` změněného záznamu. |
| `akce` | text | `vytvoření`, `změna` nebo `smazání`. |
| `pole` | text | Název změněného sloupce. |
| `stara_hodnota` | text | Hodnota před změnou, tak jak byla v CSV. |
| `nova_hodnota` | text | Hodnota po změně, tak jak je v CSV. |
