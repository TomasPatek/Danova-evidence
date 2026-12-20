# Fakturace: kontakty, zakázky a vydané faktury

## K čemu slouží

Návod popisuje každodenní práci s fakturami: založení odběratele (i přes ARES), zakázky
s fotkami a přehledem plateb, vystavení a oprava faktury s QR platbou, odeslání e-mailem, označení úhrady a storno.
Tržby z účtenek vystavených v MOJE eet popisuje samostatný návod [Účtenky EET](eet.md);
v *Příjmech* jsou pod fakturami.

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
3. *Stav práce* měňte podle průběhu: poptávka → rozpracováno → dokončeno.

Stav *vyfakturováno* a *uhrazeno* ručně nastavit nejde. Aplikace ho ukáže sama podle faktur
zakázky, v detailu zakázky jako *Fakturace* a v seznamu zakázek ve sloupci *Stav*.
Zakázka může mít faktur víc (třeba zálohu a doplatek): *uhrazeno* je, až když jsou zaplacené
všechny nestornované. Nová faktura k uhrazené zakázce ji vrátí na *vyfakturováno*.

Stav práce, který jste nastavili, faktury nikdy nepřepíšou. Rozpracovaná zakázka se zaplacenou
zálohou zůstane rozpracovaná a na *Přehledu* se počítá mezi *Rozběhnuté*. Když fakturu od
zakázky odeberete nebo ji stornujete, zakázka se vrátí na svůj stav práce. Filtr *rozpracováno*
v seznamu zakázek ukáže i rozpracované zakázky, které už fakturu mají.

Dokončená zakázka bez faktury se zobrazí na *Přehledu* jako upozornění (ne když ji zákazník
zaplatil na místě účtenkou EET). Upozornění dostanete
i u materiálu nakoupeného na zakázku až po její poslední faktuře.

Tržby z účtenek EET přiřazených k zakázce (které nejsou úhradou faktury) ukazuje detail
zakázky v části *Hospodaření* jako *Tržby z účtenek EET* a započítává je do rozdílu.

### 2a. Přidejte fotky k zakázce

Fotky se hodí na místě realizace: stav před opravou, skryté rozvody, hotová práce.

1. Otevřete detail zakázky. Část *Fotky* je hned pod názvem.
2. Klepněte na *Vyfotit nebo vybrat fotky* (na počítači *Vybrat soubory*). iPhone nabídne
   *Vyfotit*, *Knihovnu fotek* i *Vybrat soubor*. Najednou můžete vybrat až 20 fotek.
3. Volitelně vyplňte *Popisek*. Platí pro všechny fotky nahrané najednou.
4. Klepněte na *Nahrát fotky*.

Fotky se ukážou jako náhledy. Klepnutím na náhled otevřete fotku v plné velikosti, zpět se
vrátíte tlačítkem *Zpět*. Popisek změníte nebo fotku smažete po klepnutí na *Upravit* pod ní.
Smazání se musí potvrdit a nejde vrátit.

Aplikace přijme fotky JPEG, PNG a WebP do 20 MB. Každou otočí podle údajů z fotoaparátu,
zmenší na nejvýš 2000 bodů na delší straně a uloží jako JPEG. Poloha (GPS) a ostatní údaje
z fotoaparátu se neukládají. Fotky jsou ve složce `data/zakazky/<číslo zakázky>/` a seznam
v `data/zakazky-fotky.csv`. Noční záloha je obsahuje. Každé přidání, změna popisku a smazání
se zapíše do `audit.csv`.

### 2b. Zkontrolujte platby zakázky

V detailu zakázky je část *Platby*. Ukazuje všechny úhrady faktur, účtenek EET a přijatých
dokladů zakázky z peněžního deníku: částku, datum, číslo zápisu v deníku (odkaz vede přímo na zápis), hotovost
nebo banku, doklad a protistranu. Každá částečná úhrada je na vlastním řádku. Pod seznamem je
součet *Přijato* (úhrady faktur) a *Zaplaceno* (úhrady přijatých dokladů).

Seznam slouží jen ke kontrole. Úhradu zadáte u faktury (krok 5), u přijatého dokladu nebo
v peněžním deníku.

### 3. Vystavte fakturu

1. V detailu zakázky nebo kontaktu klikněte na *Vystavit fakturu* (nebo *Příjmy* → *Nová faktura*).
2. Zkontrolujte odběratele, zakázku a data. Splatnost se předvyplní podle nastavení.
   *Odběratel* nabízí jen kontakty typu *odběratel* nebo *obojí*. *Zakázka* nabízí jen
   neuhrazené zakázky vybraného odběratele; po změně odběratele se nabídka sama obnoví.
3. Vyplňte položky: popis, množství, jednotku a cenu za jednotku. Další řádek přidáte tlačítkem
   *Přidat řádek*, zbytečný odeberete tlačítkem *Odebrat řádek* (poslední řádek se jen vymaže).
   Prázdné řádky se ignorují. Slevu zadejte jako řádek se zápornou cenou.
4. Celková částka i součet každé položky se počítají průběžně. Položku s neplatným množstvím
   nebo cenou (třeba `12OO` s písmeny O) aplikace označí a pod součtem napíše, že je neúplný.
   Klikněte na *Vystavit fakturu*. Chyby ve formuláři se ukážou všechny najednou a čísla
   položek odpovídají řádkům, jak je vidíte (*Položka 1*, *Položka 2*…).

Číslo faktury přidělí aplikace (řada bez děr, např. `20260001`) a je zároveň variabilním
symbolem. Datum vystavení nesmí být dřív než u poslední faktury téhož roku ani v budoucnosti,
aby čísla šla popořadě. Smazat fakturu nejde, jen stornovat.

**Podobná faktura:** v detailu kterékoli faktury (i stornované) klikněte na *Vystavit podobnou*.
Otevře se nová faktura se stejným odběratelem, zakázkou (není-li už uhrazená), položkami
a poznámkou. Datum vystavení je dnešní, splatnost se stejným počtem dní jako u původní faktury
a číslo dostane nová faktura při vystavení. Vše před vystavením zkontrolujte.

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

1. V detailu faktury v části *Údaje* klikněte u řádku *Zakázka* na *Změnit*.
2. Vyberte zakázku stejného odběratele (nebo *bez zakázky*) a klikněte na *Změnit zakázku*.

Mění se jen přiřazení: číslo, částka, úhrada ani PDF faktury zůstávají, jak byly vystaveny.
Stav zakázky se přepočítá podle jejích faktur, u zakázky, ze které faktura odešla, také.

### 3c. Faktury vystavené v Air Bank

Fakturu vystavenou v internetovém bankovnictví Air Bank přepošlete na fakturační schránku
(nebo ji nahrajte ve *Výdajích*). Aplikace ji pozná podle vašeho IČO jako dodavatele a platby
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
4. Klikněte na *Odeslat*. Faktura dostane stav *odeslaná*.

**Bez odesílání z aplikace:** poslali jste PDF z vlastní pošty nebo fakturu předali osobně?
V detailu vystavené faktury (v části *Údaje*) zadejte datum odeslání a klikněte na
*Označit jako odeslanou*. Faktura dostane stejný stav *odeslaná* jako po odeslání e-mailem
a změna se zapíše do `audit.csv`. Jde to i v uzamčeném roce, stejně jako odeslání e-mailem.
Když odesílání e-mailů není nastavené, odkáže na toto tlačítko i stránka *Odeslat e-mailem*.

### 5. Označte úhradu

1. Až platba dorazí na účet, otevřete fakturu.
2. V části *Úhrada* zadejte datum, kdy peníze přišly, způsob úhrady a u platby na účet
   *Kód transakce* z notifikace banky. Klikněte na *Označit jako uhrazenou*. Úhrada se zapíše
   do peněžního deníku.
3. **Částečná úhrada:** v poli *Částka* je předvyplněno, kolik zbývá (u popisku pole je
   částka napsaná i slovy *celá faktura* nebo *zbývá*). Zapíšete-li menší
   částku, faktura zůstane neuhrazená a detail ukáže *Zaplaceno … z …, zbývá …* se všemi
   úhradami. Další platbu zapíšete stejně (*Zapsat úhradu*); s poslední se faktura uzavře.
   Seznam faktur u částečně uhrazené faktury ukazuje zbývající částku.
4. Omylem zadanou úhradu vrátíte tlačítkem *Zrušit úhradu* (zruší všechny úhrady faktury
   včetně plateb spárovaných z banky; aplikace se předtím zeptá a uvede zaplacenou částku).
   Jednu platbu z banky zrušíte v *Bance* tlačítkem *Zrušit spárování*.
   Odkaz *V deníku* u úhrady otevře měsíc v peněžním deníku a zvýrazní zápis úhrady.
   Platí-li zákazník fakturu na místě a vystavíte mu účtenku v MOJE eet, zapište úhradu
   přes účtenku (viz [Účtenky EET](eet.md)); číslo dokladu v deníku je pak číslo účtenky.
5. Úhrada s datem před začátkem evidence se do deníku nezapisuje, faktura je jen uhrazená;
   detail to u ní uvede.

### 6. Stornujte chybnou fakturu

1. V detailu neuhrazené faktury vyplňte v části *Storno* důvod a klikněte na *Stornovat fakturu*.
   Je-li na fakturu už něco zaplaceno (i částečně), nejdřív zrušte úhradu.
2. Faktura zůstane v evidenci i se svým číslem, jen je označená jako stornovaná a nemá QR platbu.
   PDF faktury vystavené v aplikaci se přegeneruje s nápisem *STORNOVÁNO*.
3. Vystavte novou, správnou fakturu.

## Jak ověřit, že to funguje

- V seznamu *Příjmy* je nová faktura se správnou částkou a stavem *vystavená*. V CSV je
  stav uložený bez diakritiky (`vystavena`, `odeslana`, `uhrazena`, `stornovana`).
- PDF obsahuje vaše údaje, údaje odběratele, položky, text „Nejsem plátce DPH.“ a QR kód.
- QR kód načtený v bankovní aplikaci ukáže správný účet, částku a variabilní symbol.
  Platbu neodesílejte, jde jen o kontrolu.
- V souboru `data/RRRR/faktury-vydane.csv` je řádek s fakturou
  (popis sloupců v [Formátu CSV](csv-format.md)).
- Po úhradě faktury k zakázce je v detailu zakázky *Fakturace: uhrazeno* a v části *Platby*
  řádek s úhradou. *Stav práce* zůstal, jak jste ho nastavili.
- Nahraná fotka je v detailu zakázky v části *Fotky* a po klepnutí se otevře celá.

## Časté problémy

- **Načíst z ARES hlásí, že je ARES nedostupný:** server nemá připojení k internetu nebo ARES
  právě nefunguje. Údaje vyplňte ručně a později použijte *Aktualizovat z ARES*.
- **„IČO nemá platný kontrolní součet“:** v IČO je překlep. IČO má vždy 8 číslic.
- **„Datum vystavení nesmí být dřív než u poslední faktury roku“:** faktury se číslují popořadě.
  Použijte datum stejné nebo pozdější než u poslední faktury.
- **Odeslat e-mailem ukazuje jen upozornění:** v `.env` chybí `SMTP_HOST` nebo `SMTP_USER`.
  Postup je v [konfiguraci](konfigurace.md#příklad-pošta-u-wedos). Do té doby pošlete PDF
  z vlastní pošty a fakturu označte tlačítkem *Označit jako odeslanou*.
- **„Položky faktury přišly neúplné“:** formulář dorazil poškozený (řádky nemají všechna pole,
  třeba po chybě rozšíření prohlížeče). Načtěte stránku znovu a položky zkontrolujte;
  aplikace takovou fakturu nevystaví, aby se položky nepomíchaly.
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
- **Zakázka chybí v nabídce u faktury:** patří jinému zákazníkovi, nebo ještě není vybraný
  odběratel, nebo je zakázka uhrazená. Fakturu lze přiřadit jen k zakázce jejího odběratele.
- **Odběratel chybí v nabídce:** kontakt je typu *dodavatel*. V detailu kontaktu změňte typ
  na *obojí*.
- **„Stav … nejde nastavit ručně“:** stav *vyfakturováno* a *uhrazeno* se řídí fakturami
  zakázky. Vystavte fakturu, nebo označte úhradu. Ručně nastavíte jen stav práce.
- **Zakázka ze starší verze ukazuje stav práce *dokončeno*, i když práce běží:** u zakázek,
  které už měly fakturu, si dřívější verze stav práce nepamatovaly. Nastavte ho v detailu
  zakázky a klikněte na *Uložit změny*; od té doby ho faktury nezmění.
- **Fotka se nenahrála, „formát HEIC“:** fotku z iPhonu nahrávejte přímo v aplikaci (Safari
  ji při nahrání převede na JPEG sám). Pokud jste soubor HEIC zkopírovali jinak, v iPhonu
  zvolte *Nastavení* → *Fotoaparát* → *Formáty* → *Nejkompatibilnější*, nebo fotku převeďte.
- **Fotka se nenahrála, „soubor je větší než 20 MB“:** jde o fotku ve velmi vysokém rozlišení
  (třeba ProRAW). Vyfoťte ji znovu v běžném režimu, nebo ji před nahráním zmenšete.
