# Fakturace: kontakty, zakázky a vydané faktury

## K čemu slouží

Návod popisuje každodenní práci s fakturami: založení odběratele (i přes ARES), zakázky,
vystavení a oprava faktury s QR platbou, odeslání e-mailem, označení úhrady a storno.

![Detail faktury](img/faktura-detail.png)

## Co je potřeba předem

- Dokončený průvodce prvním spuštěním: údaje o firmě, bankovní účet a číselná řada.
- Pro odeslání e-mailem vyplněné řádky `SMTP_…` v `.env` (viz [konfigurace](konfigurace.md)).
  Bez nich si fakturu stáhnete jako PDF a pošlete ji z vlastní pošty.

## Postup

### 1. Založte odběratele

1. Otevřete *Kontakty* → *Nový kontakt*.
2. U firmy nebo živnostníka zadejte IČO a klikněte na *Načíst z ARES*. Název, adresa a DIČ
   se vyplní samy. U soukromé osoby nechte IČO prázdné a vyplňte jméno a adresu ručně.
3. Doplňte e-mail, na který chodí faktury.
4. Klikněte na *Uložit kontakt*, nebo rovnou *Uložit a založit zakázku* či *Uložit a vystavit fakturu*.

Uložený kontakt funguje i bez internetu. Údaje z ARES aktualizujete tlačítkem
*Aktualizovat z ARES* v detailu kontaktu. Dva kontakty se stejným IČO aplikace nedovolí
uložit ani při úpravě kontaktu; nabídne odkaz na ten, který už máte.

### 2. Založte zakázku (nepovinné)

1. *Zakázky* → *Nová zakázka*, vyberte zákazníka a vyplňte název.
2. Adresa realizace se předvyplní podle adresy zákazníka.
3. Stav měňte podle průběhu: poptávka → rozpracováno → dokončeno.

Na stav *vyfakturováno* a *uhrazeno* přepne zakázku aplikace sama podle jejích faktur.
Zakázka může mít faktur víc (třeba zálohu a doplatek): *uhrazeno* je, až když jsou zaplacené
všechny nestornované. Nová faktura k uhrazené zakázce ji vrátí na *vyfakturováno*.
Dokončená zakázka bez faktury se zobrazí na *Přehledu* jako upozornění.

### 3. Vystavte fakturu

1. V detailu zakázky nebo kontaktu klikněte na *Vystavit fakturu* (nebo *Faktury* → *Nová faktura*).
2. Zkontrolujte odběratele, zakázku a data. Splatnost se předvyplní podle nastavení.
3. Vyplňte položky: popis, množství, jednotku a cenu za jednotku. Další řádek přidáte tlačítkem
   *Přidat řádek*, prázdné řádky se ignorují. Slevu zadejte jako řádek se zápornou cenou.
4. Celková částka se počítá průběžně. Klikněte na *Vystavit fakturu*.

Číslo faktury přidělí aplikace (řada bez děr, např. `20260001`) a je zároveň variabilním
symbolem. Datum vystavení nesmí být dřív než u poslední faktury téhož roku ani v budoucnosti,
aby čísla šla popořadě. Smazat fakturu nejde, jen stornovat.

Formulář nové faktury se odešle jen jednou: když se vrátíte tlačítkem *Zpět* a odešlete ho
znovu (nebo na tlačítko kliknete dvakrát), druhá faktura se nevystaví a otevře se ta první.

### 3a. Opravte vystavenou fakturu

1. V detailu faktury klikněte na *Upravit*. Tlačítko je jen u neuhrazené a nestornované faktury.
2. Pokud jste fakturu už odeslali, aplikace nejdřív zobrazí upozornění, že odběratel má
   původní verzi. Pokračujte tlačítkem *Přesto upravit*.
3. Opravte údaje a klikněte na *Uložit změny*. Číslo faktury zůstane stejné, PDF se vytvoří znovu.
4. Odeslanou fakturu pošlete odběrateli znovu (*Odeslat e-mailem*) a upozorněte ho na opravu.

Datum vystavení musí zůstat ve stejném roce a mezi daty předchozí a následující faktury.
Každá změna se zapíše do `audit.csv` i s původní hodnotou.

### 3b. Přiřaďte fakturu k zakázce dodatečně

Funguje u každé nestornované faktury, i u uhrazené a převzaté z Air Bank. Zápisy úhrad
v peněžním deníku se přesunou na novou zakázku spolu s fakturou.

1. V detailu faktury v části *Údaje* vyberte v poli *Zakázka* zakázku stejného odběratele
   (nebo *bez zakázky*).
2. Klikněte na *Změnit zakázku*.

Mění se jen přiřazení: číslo, částka, úhrada ani PDF faktury zůstávají, jak byly vystaveny.
Stav zakázky se přepočítá podle jejích faktur, u zakázky, ze které faktura odešla, také.

### 3c. Faktury vystavené v Air Bank

Fakturu vystavenou v internetovém bankovnictví Air Bank přepošlete na fakturační schránku
(nebo ji nahrajte v *Doklady*). Aplikace ji pozná podle vašeho IČO jako dodavatele a platby
na váš účet a ve frontě *Ke kontrole* ji označí jako *vaše faktura*.

1. Otevřete ji, zkontrolujte číslo, odběratele (vyberte existující kontakt, nebo se založí nový),
   data, částku a popis.
2. Stojí-li na faktuře, že je už zaplacená (*Zaplaceno*, *Forma úhrady: hotově*), je v části
   *Úhrada* zaškrtnuté *Už je zaplaceno* s datem a způsobem úhrady. Zkontrolujte je, nebo
   zaškrtnutí zrušte.
3. Klikněte na *Převzít do vydaných faktur*. Faktura bude mezi vydanými pod svým číslem
   a s původním PDF z Air Bank. Zaplacená se převezme jako uhrazená a příjem se zapíše do
   deníku. Pokud už na účet dorazila platba se stejným VS, rovnou se spáruje.

Air Bank i aplikace mají jednu společnou číselnou řadu: další faktura vystavená v aplikaci
dostane číslo po nejvyšší převzaté. Převzatou fakturu v aplikaci neupravujete; opravte ji
v Air Bank a převezměte znovu (původní nejdřív stornujte).

### 4. Pošlete fakturu odběrateli

1. V detailu faktury klikněte na *PDF* a zkontrolujte ji.
2. Klikněte na *Odeslat e-mailem*. Adresa, předmět a text se předvyplní; můžete je upravit.
3. Pokud odběratel používá účetní program, zaškrtněte *Přiložit i ISDOC*.
4. Klikněte na *Odeslat*. Faktura dostane stav *odeslana*.

### 5. Označte úhradu

1. Až platba dorazí na účet, otevřete fakturu.
2. V části *Úhrada* zadejte datum, kdy peníze přišly, způsob úhrady a u platby na účet
   *Kód transakce* z notifikace banky. Klikněte na *Označit jako uhrazenou*. Úhrada se zapíše
   do peněžního deníku.
3. **Částečná úhrada:** v poli *Částka* je předvyplněno, kolik zbývá. Zapíšete-li menší
   částku, faktura zůstane neuhrazená a detail ukáže *Zaplaceno … z …, zbývá …* se všemi
   úhradami. Další platbu zapíšete stejně (*Zapsat úhradu*); s poslední se faktura uzavře.
   Seznam faktur u částečně uhrazené faktury ukazuje zbývající částku.
4. Omylem zadanou úhradu vrátíte tlačítkem *Zrušit úhradu* (zruší všechny úhrady faktury;
   jednu platbu z banky zrušíte v *Bance* tlačítkem *Zrušit spárování*).
5. Úhrada s datem před začátkem evidence se do deníku nezapisuje, faktura je jen uhrazená;
   detail to u ní uvede.

### 6. Stornujte chybnou fakturu

1. V detailu neuhrazené faktury vyplňte v části *Storno* důvod a klikněte na *Stornovat fakturu*.
   Je-li na fakturu už něco zaplaceno (i částečně), nejdřív zrušte úhradu.
2. Faktura zůstane v evidenci i se svým číslem, jen je označená jako stornovaná a nemá QR platbu.
   PDF faktury vystavené v aplikaci se přegeneruje s nápisem *STORNOVÁNO*.
3. Vystavte novou, správnou fakturu.

## Jak ověřit, že to funguje

- V seznamu *Faktury* je nová faktura se správnou částkou.
- PDF obsahuje vaše údaje, údaje odběratele, položky, text „Nejsem plátce DPH.“ a QR kód.
- QR kód načtený v bankovní aplikaci ukáže správný účet, částku a variabilní symbol.
  Platbu neodesílejte, jde jen o kontrolu.
- V souboru `data/RRRR/faktury-vydane.csv` je řádek s fakturou
  (popis sloupců v [Formátu CSV](csv-format.md)).

## Časté problémy

- **Načíst z ARES hlásí, že je ARES nedostupný:** server nemá připojení k internetu nebo ARES
  právě nefunguje. Údaje vyplňte ručně a později použijte *Aktualizovat z ARES*.
- **„IČO nemá platný kontrolní součet“:** v IČO je překlep. IČO má vždy 8 číslic.
- **„Datum vystavení nesmí být dřív než u poslední faktury roku“:** faktury se číslují popořadě.
  Použijte datum stejné nebo pozdější než u poslední faktury.
- **Odeslat e-mailem ukazuje jen upozornění:** v `.env` chybí `SMTP_HOST` nebo `SMTP_USER`.
  Postup je v [konfiguraci](konfigurace.md#příklad-pošta-u-wedos).
- **QR kód na faktuře chybí:** v nastavení chybí bankovní účet (IBAN), faktura je stornovaná
  nebo uhrazená, nebo je částka k úhradě vyšší než 9 999 999,99 Kč. To je nejvyšší částka,
  kterou standard QR Platba dovoluje. V detailu faktury i v PDF je pak místo QR kódu
  vysvětlení a odběratel zaplatí převodem podle čísla účtu a variabilního symbolu.
- **„… je vyšší než nejvyšší povolená částka 99 999 999,99 Kč“:** cena položky nebo celá
  faktura má o nulu (nebo víc) navíc. Částky nad tuto mez aplikace bere jako překlep.
  Částky s více než dvěma desetinnými místy (`1 234,567`) také odmítne, nezaokrouhlí je.
- **Fakturu jsem vystavil omylem:** stornujte ji. Smazat ji nejde, řada čísel musí zůstat bez děr.
- **U faktury chybí tlačítko Upravit:** faktura je uhrazená nebo stornovaná. U uhrazené nejdřív
  použijte *Zrušit úhradu*. Jen zakázku změníte i bez toho (krok 3b).
- **Zakázka chybí v nabídce u faktury:** patří jinému zákazníkovi. Fakturu lze přiřadit jen
  k zakázce jejího odběratele.
