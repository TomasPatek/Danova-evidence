# Účtenky EET z aplikace MOJE eet

## K čemu slouží

Od 1. 1. 2027 se tržby placené osobně (hotově, kartou nebo QR kódem na místě) evidují
v EET 2.0. Leden 2027 je podle zákona č. 180/2026 Sb. zkušební měsíc bez sankcí.
Účtenku vystavíte v bezplatné státní aplikaci **MOJE eet**; zákonnou evidenci tržby
provede MOJE eet. Tato aplikace EET sama neprovádí a s finanční správou nekomunikuje:
jen převezme PDF účtenky do evidence a zapíše tržbu do peněžního deníku.

Návod popisuje, jak účtenku dostat do aplikace, jak ji zkontrolovat a co se pak stane
v deníku a v bance.

![Kontrola účtenky](img/uctenka-detail.png)

## Co je potřeba předem

- Účet v MOJE eet a v něm vaše provozovna a pokladna (*Pokladna MOJE EET*).
- V aplikaci dokončený průvodce: vaše IČO v *Nastavení → Údaje o firmě* (podle něj aplikace
  pozná, že účtenka je vaše) a nastavený začátek peněžního deníku.
- Pro posílání účtenek e-mailem nastavené stahování pošty (viz [Banka a pošta](banka.md)).

## Postup

### 1. Vystavte účtenku v MOJE eet

1. V MOJE eet vystavte účtenku jako obvykle (položky, cena).
2. Platí-li zákazník fakturu, kterou jste mu vystavili v této aplikaci, napište do názvu
   položky číslo faktury, např. `Faktura 20270012`. Aplikace pak úhradu faktury nabídne sama.
3. Účtenku si stáhněte jako PDF, nebo ji z MOJE eet pošlete e-mailem.

### 2. Dostaňte účtenku do aplikace

Vyberte jednu z cest:

- **E-mailem:** pošlete nebo přepošlete PDF účtenky do schránky aplikace (té, odkud se stahují
  notifikace banky). Do 15 minut se objeví v *Příjmy → Účtenky EET → Ke kontrole*.
- **Nahráním:** v *Příjmy* dole v části *Účtenky EET* vyberte PDF (i více najednou)
  a klikněte na *Nahrát účtenky*.

Účtenku poznává aplikace podle textu *Pokladna MOJE EET*, čísla účtenky (`EJ…_…/rok`)
a vašeho IČO. Nahrajete-li ji omylem ve *Výdajích*, pozná ji také a pošle ji do Příjmů.
Účtenka od někoho jiného (váš nákup) je obyčejný přijatý doklad ve *Výdajích*.

Stejnou účtenku aplikace neuloží dvakrát: pozná ji podle POK, čísla účtenky nebo stejného
souboru. Při nahrání vypíše *účtenka … už v evidenci je* s odkazem na tu původní; z e-mailu
ji přeskočí a na stránce *Banka → Pošta* ji započítá mezi přeskočené.

### 3. Zkontrolujte účtenku

Otevřete *Příjmy → Účtenky EET → Ke kontrole* (počet čekajících je i na *Přehledu*).
Vlevo je náhled účtenky, vpravo údaje: číslo, datum a čas, položky, celková cena a POK.

1. **Jak zákazník platil:** *Hotově* (předvybráno) nebo *QR kódem nebo kartou*. Účtenka
   způsob platby neuvádí, proto ho vyberete vy.
2. **Úhrada faktury:** je-li číslo nezaplacené faktury v položkách, je faktura předvybraná.
   Jinou fakturu vyberete ze seznamu, nebo nechte *není úhradou faktury*. Částka účtenky může
   být celý zbytek faktury i jen její část (částečná úhrada).
3. **Zakázka a odběratel** (nepovinné): tržba se započítá do zakázky. U úhrady faktury se
   zakázka a odběratel převezmou z faktury.
4. Klikněte na *Potvrdit*. Aplikace otevře další účtenku ve frontě.

Chybně nahranou účtenku smažete tlačítkem *Smazat účtenku* (aplikace se zeptá). V MOJE eet
účtenka zůstane.

### 4. Co se stane po potvrzení

| Volba | Peněžní deník | Stav účtenky |
| --- | --- | --- |
| Hotově | příjem do pokladny (sloupec 9) s datem účtenky, číslo dokladu = číslo účtenky | uhrazena |
| Hotově + faktura | úhrada faktury v hotovosti, číslo dokladu = číslo účtenky; druhý příjem nevznikne | uhrazena |
| QR kódem nebo kartou | zatím nic | čeká na platbu |
| QR kódem nebo kartou + faktura | zatím nic, platba se páruje u faktury | k faktuře |

Číslo účtenky (`EJ…`) nahrazuje u těchto zápisů příjmový pokladní doklad `PPD…`; řada PPD
ostatních zápisů tím není dotčena. POK je v poznámce zápisu.

### 5. Platba QR kódem nebo kartou

Účtenka s volbou *QR kódem nebo kartou* čeká, až peníze dorazí na účet. Když přijde
příchozí platba se **stejnou částkou nejvýš 7 dní po datu účtenky**, nabídne ji *Banka*
ke spárování (*Účtenka EJ…*). Platba QR kódem z MOJE eet nemá variabilní symbol, proto se
spáruje **sama jen tehdy**, když je účtenka jediným návrhem a žádná faktura stejnou částkou
nesedí. Jinak vyberte účtenku v *Bance* a klikněte na *Spárovat*.

Spárováním vznikne příjem na účtu s kódem transakce jako číslem dokladu a účtenka je
*uhrazena*. *Zrušit spárování* v *Bance* zápis odstraní a účtenka znovu čeká na platbu.

Platí-li účtenka QR kódem nebo kartou fakturu, spárujte platbu v *Bance* s **fakturou**.
Účtenka na fakturu jen odkazuje a ukazuje její stav, tržba se nezapíše dvakrát.

### 6. Oprava potvrzené účtenky

V detailu účtenky klikněte na *Vrátit ke kontrole*: zápis v deníku (nebo jen tato úhrada
faktury) zmizí a účtenku potvrdíte znovu. U účtenky spárované v Bance nejdřív zrušte
spárování v *Bance*.

## Jak ověřit, že to funguje

- V *Příjmy* je v části *Účtenky EET* účtenka se stavem *uhrazena* (nebo *čeká na platbu*).
- V *Deníku* je příjem s číslem účtenky `EJ…`, které odkazuje zpět na účtenku.
- V detailu zakázky je řádek *Tržby z účtenek EET* a platba *Účtenka EJ…*.
- Tržby se promítnou do tabulky ET 328 a do ročního přehledu (sloupec 9), protože ty se
  počítají z deníku.
- V datové složce je řádek v `RRRR/uctenky.csv` a PDF v `RRRR/uctenky/` (záloha je obsahuje,
  zálohuje se celá datová složka).

## Časté problémy

- **„Není to účtenka z MOJE eet s vaším IČO“:** PDF neobsahuje text *Pokladna MOJE EET*
  a číslo účtenky, nebo je na něm jiné IČO, než máte v nastavení. Fotka nebo sken účtenky
  se nepozná (nemá text); nahrajte PDF z MOJE eet.
- **Storno (záporná částka):** aplikace storno účtenku zatím nezapisuje. Zůstane ve frontě
  s upozorněním. Vrácení peněz zapište ručně v *Deníku* (např. výdaj z pokladny) a storno
  účtenku pak smažte.
- **Účtenka bez POK:** MOJE eet tržbu nejspíš nezaevidovala (výpadek spojení). Ověřte stav
  v MOJE eet. Do deníku účtenku zapsat můžete, v seznamu je označená *bez POK*.
- **Datum kolem půlnoci:** aplikace bere datum a čas z účtenky (místní čas), ne čas
  odeslání e-mailu. Platba kartou nebo QR kódem může v bance dorazit i další den; párování
  s tím počítá (až 7 dní).
- **Karta se zúčtovává hromadně:** když banka připíše jednu platbu za víc účtenek (nebo bez
  poplatku), částka nesedí a aplikace ji nenabídne. Pohyb zapište v *Bance* přes *Zapsat
  jinak* a účtenky nechte čekat; automatické zpracování hromadných plateb zatím neumí.
- **Účtenka z doby před začátkem evidence:** nejde potvrdit, patří do původní evidence.
  Smažte ji.
- **Uzamčený rok:** účtenku uzamčeného roku nejde potvrdit ani smazat. Platbu kartou ke
  konci roku ale v lednu spárovat jde.
