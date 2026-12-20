# Banka a pošta: notifikace, párování plateb

## K čemu slouží

Aplikace každých 15 minut stáhne poštu ze schránky pro fakturaci. Notifikace Air Bank
o pohybu na účtu převede na bankovní pohyby a spáruje je s fakturami a doklady. Faktury
a účtenky v přílohách zařadí do fronty *Ke kontrole*. Spárovaná platba se zapíše do
peněžního deníku s kódem transakce jako číslem dokladu.

![Banka](img/banka.png)

## Co je potřeba předem

- Vyplněné řádky `IMAP_…` v `.env` (viz [konfigurace](konfigurace.md#příklad-pošta-u-wedos))
  a restart aplikace (`docker compose up -d`).
- V internetovém bankovnictví Air Bank zapnuté e-mailové notifikace o pohybech na
  podnikatelském účtu (*Účty a karty → Možnosti → Info o dění na účtu*) s doručením na tuto schránku.
- Číslo podnikatelského účtu v *Nastavení → Bankovní účet*. Notifikace k jinému účtu aplikace nezpracuje.
- Nastavený začátek peněžního deníku.

## Postup

1. Stahování běží samo. Stránka *Banka → Pošta* ukazuje poslední běh a tlačítko *Stáhnout teď*.
2. Zprávy se třídí takto:
   - **notifikace banky** → bankovní pohyb v *Bance*, přesun do složky *Zpracováno*.
     Aplikace ověří elektronický podpis banky (DKIM). Zpráva, která se za banku jen vydává,
     se nezpracuje a zůstane ve schránce jako neznámý e-mail,
   - **zpráva s PDF, fotkou nebo ISDOC** → doklad ve *Výdaje → Ke kontrole*, přesun do *Zpracováno*;
     vaše účtenka z MOJE eet jde do *Příjmy → Účtenky EET* a účtenka, která už v evidenci je,
     se přeskočí (viz [Účtenky EET](eet.md)),
   - **ostatní** zůstanou ve schránce k ručnímu posouzení (aplikace je čte jen jednou).
3. Platba se **spáruje sama**, když sedí variabilní symbol i částka (příchozí s vydanou fakturou,
   odchozí s potvrzeným přijatým dokladem). Příchozí platba za účtenku EET placenou QR kódem
   nebo kartou (bez VS) se spáruje sama jen tehdy, když je účtenka se stejnou částkou
   (nejvýš 7 dní po účtence) jediným návrhem a žádná faktura nesedí.
4. Ostatní pohyby čekají v *Bance* v části *Ke spárování*:
   - **Návrhy:** stejný VS s jinou částkou (částečná úhrada, přeplatek), shodná částka,
     u odchozí platby shodný účet dodavatele, u platby kartou doklad už zaplacený kartou,
     u příchozí platby účtenka EET, která čeká na platbu QR kódem nebo kartou.
     Vyberte správný a klikněte na *Spárovat*.
   - **Zapsat jinak:** pohyb bez dokladu (pojistné, poplatek, úrok) zapíšete do deníku
     s kategorií, vklad hotovosti nebo výběr do pokladny jako převod. Kdyby vklad hotovosti
     poslal pokladnu do minusu, aplikace ho nejdřív nezapíše a upozorní (*Pokladna by k … byla
     v minusu o …*); chybí-li zapsaná tržba, doplňte ji, jinak klikněte na *Přesto uložit*.
   - **Nezapisovat:** jen pro duplicitu nebo omyl, s uvedeným důvodem.
5. Částečná úhrada nechá fakturu otevřenou, doplatek se spáruje sám. U přeplatku se do deníku
   zapíše skutečně přijatá částka.
6. Chybné spárování vrátíte tlačítkem *Zrušit spárování*; zmizí jen zápis v deníku vzniklý
   z tohoto pohybu, ostatní (částečné) úhrady faktury zůstanou. Když naopak smažete zápis
   v deníku nebo zrušíte úhradu faktury či dokladu, spárovaný pohyb se vrátí mezi nespárované.

Notifikace uložené jako `.eml` můžete nahrát i ručně v *Bance → Nahrát notifikace ručně*,
třeba za dobu před nastavením pošty, najednou nejvýš 50 souborů (ty navíc aplikace vypíše
jménem a nenahraje). Stejná transakce se nikdy neuloží dvakrát. U ručně
nahraných souborů se podpis banky neověřuje, nahrávejte jen notifikace, které znáte.

## Jak ověřit, že to funguje

- Po zaplacení faktury odběratelem je do 15 minut faktura *uhrazena*, v deníku je příjem
  s kódem transakce a zakázka je *uhrazeno*.
- Na *Přehledu* se zobrazí *Platby ke spárování*, pokud nějaká čeká.
- Ve schránce přibývají zprávy ve složce *Zpracováno*.

## Časté problémy

- **„Stahování pošty není nastavené“:** chybí `IMAP_HOST`, `IMAP_USER` nebo `IMAP_PASSWORD`.
- **„Připojení ke schránce selhalo“:** zkontrolujte server, port (993) a heslo. U WEDOS je
  server `wesX-imap.wedos.net`.
- **„Pohyb patří k jinému účtu“:** v nastavení je jiné číslo účtu, než ke kterému chodí notifikace.
- **Notifikace banky je mezi neznámými e-maily:** nemá platný podpis banky. Buď ji
  neposlala banka (podvržená zpráva, nic s ní nedělejte), nebo ji cestou změnil přeposílací
  server. Skutečnou platbu ověřte v internetovém bankovnictví.
- **„Nepodařilo se ověřit podpis banky (DNS neodpovídá)“:** server se nedostal k DNS.
  Zpráva zůstane ve schránce a zpracuje se při dalším stahování.
- **Platba se nespárovala sama:** odběratel zadal jiný VS nebo částku. Spárujte ji z návrhu.
- **Měsíční výpis:** zatím se jen nechává ve schránce. Jeho načítání (sloučení s notifikacemi
  podle kódu transakce) přibude, až bude k dispozici vzor výpisu.
