# Changelog

Všechny podstatné změny projektu. Formát vychází z [Keep a Changelog](https://keepachangelog.com/cs/1.1.0/),
verze se řídí [sémantickým verzováním](https://semver.org/lang/cs/). Nová hlavní verze označuje
velkou změnu chování nebo dat. Vždy jí je změna formátu CSV, která vyžaduje ruční migraci dat;
postup pak popisují poznámky k vydání.

## [Nevydáno]

### Přidáno

- Přihlášení přístupovým klíčem (passkey) pro provoz na veřejné adrese (`PUBLIC_URL`).
  Po přidání prvního klíče se přihlášení heslem vypne. Návod
  [Přístup z internetu](docs/verejny-web.md).

## [2.0.0] - 2026-12-20

Velké vydání: přejmenované menu (*Příjmy* a *Výdaje*), účtenky EET z MOJE eet, interní číslování
přijatých dokladů, fotky a platby u zakázek a opravy z druhého kola kontroly aplikace.

**Upozornění k aktualizaci:** data není potřeba ručně převádět. Nové sloupce a soubory se jen
přidávají a interní čísla `V…` dostanou potvrzené doklady automaticky při prvním spuštění.
Jakmile ale verze 2.0.0 data uloží, verze 1.x je už nenačte: návrat na 1.x je možný jen
obnovou zálohy pořízené před aktualizací. Po aktualizaci zkontrolujte u rozpracovaných zakázek
*stav práce* (zakázky, které už měly fakturu, ukazují *dokončeno*).

### Přidáno

- Kontrola nových verzí: aplikace se jednou denně zeptá GitHubu na poslední vydanou verzi
  a když je novější, ukáže upozornění na *Přehledu* a v *Nastavení → Verze aplikace*
  s odkazem na seznam změn a návod k aktualizaci. Sama se neaktualizuje a neposílá žádná data
  z evidence. Tlačítko *Zkontrolovat teď*; vypnutí `KONTROLA_AKTUALIZACI=false` v `.env`.
- Účtenky EET z aplikace MOJE eet: PDF účtenky přeposlané e-mailem do schránky aplikace nebo
  nahrané v *Příjmech* (i omylem ve *Výdajích*) aplikace pozná podle pokladny MOJE EET, čísla
  účtenky a vašeho IČO a zařadí je do *Příjmy → Účtenky EET → Ke kontrole*. Stejnou účtenku
  (stejný POK, číslo nebo soubor) neuloží dvakrát. Nový soubor `uctenky.csv`, návod
  [Účtenky EET](docs/eet.md).
- Kontrola účtenky s náhledem: *Hotově* zapíše příjem do pokladny s číslem účtenky v deníku;
  *QR kódem nebo kartou* počká na platbu v *Bance* a spáruje se podle částky do 7 dní. Účtenka
  může být i úhradou vydané faktury, celou nebo částečnou; faktura, jejíž číslo je
  v položkách, se předvybere. Storno účtenky se zatím zapisuje ručně v deníku.
- Tržby z účtenek v detailu zakázky a počet účtenek ke kontrole na *Přehledu*.
- Detail faktury ukazuje, kolik je zaplaceno a kolik zbývá, se všemi úhradami v deníku. Úhradu
  jde zadat i částečnou (pole *Částka*). Zbývající částku ukazuje i seznam faktur, úvodní
  stránka počítá v neuhrazených jen zbytek a zakázka v *uhrazeno* i částečné úhrady.
- Vaše faktura z Air Bank, na které stojí, že je už zaplacená (např. hotově), se převezme jako
  uhrazená a příjem se zapíše do deníku. Při převzetí jde úhradu zaškrtnout nebo vypnout.
- Fotky u zakázky: v detailu zakázky jde vyfotit nebo vybrat více fotek najednou, přidat
  popisek, otevřít fotku a smazat ji. Fotky se zmenší a uloží bez polohy a dalších údajů
  z fotoaparátu; jsou součástí zálohy. Nový soubor `zakazky-fotky.csv`.
- Detail zakázky ukazuje platby: všechny úhrady jejích faktur a přijatých dokladů z peněžního
  deníku (každá částečná úhrada zvlášť) se součty přijato a zaplaceno.
- Přijaté doklady mají interní číslo `V2027-0001` ze souvislé řady roku. Přidělí se při
  potvrzení, takže zahozené nahrávky nenechají mezeru, a u platby z účtu bez kódu transakce
  je číslem dokladu v deníku. Doklady potvrzené dřív se očíslují při spuštění této verze
  v pořadí čísel `PD`; uzamčené roky zůstanou beze změny. Nový sloupec `interni_cislo`.
- Formulář faktury: tlačítko *Odebrat řádek*, číslo a mezisoučet u každé položky. Položka
  s neplatnou cenou se označí a součet upozorní, že je neúplný.
- Tlačítko *Vystavit podobnou* v detailu faktury: nová faktura předvyplněná podle zvolené,
  i stornované.
- Tlačítko *Označit jako odeslanou* pro faktury poslané z vlastní pošty nebo předané osobně.
- Duplicitní přijatý doklad (stejný soubor, nebo stejný dodavatel a číslo dokladu) zůstane ve
  frontě *Ke kontrole* s upozorněním a odkazem na původní doklad. Potvrdit ho jde jen se
  zaškrtnutím *Není duplicita*. Dřív se stejný soubor tiše propojil k platbě původního dokladu.
  Nové sloupce `otisk` a `neni_duplicita`.
- Před uložením výdaje z pokladny, převodu z pokladny nebo hotově placeného dokladu aplikace
  upozorní, když by pokladna šla do minusu, a nabídne *Přesto uložit*.
- U úhrady faktury je vidět, jaká částka se zapíše (celá faktura nebo zbývá).
- Před smazáním kontaktu, dokladu nebo zápisu v deníku, zrušením úhrady, zrušením spárování
  platby a uzamčením roku se aplikace zeptá a uvede, čeho se akce týká.

### Změněno

- Vlastní účtenka z MOJE eet se už nenabízí k převzetí jako vydaná faktura. Stránka *Pošta*
  ukazuje počet převzatých a přeskočených účtenek.
- Menu: sekce *Faktury* se jmenuje *Příjmy* a *Doklady* se jmenují *Výdaje*. Adresy stránek
  zůstaly stejné.
- Zakázka má vlastní *stav práce* (poptávka, rozpracováno, dokončeno), který faktury nemění.
  Stav *vyfakturováno* a *uhrazeno* nastavuje aplikace sama podle faktur a ručně ho zvolit
  nejde. Nový sloupec `stav_prace` v `zakazky.csv`.
- Na telefonu se seznamy faktur, dokladů a peněžního deníku zobrazují jako karty; stav
  a částka jsou vidět bez posouvání do strany.
- Úpravy v Nastavení se po uložení vrátí do Nastavení místo dalšího kroku průvodce.
- V průvodci prvním spuštěním jde kliknout na hotové kroky a vrátit se tlačítkem *Zpět*.
  Dokončit ho jde jen s vyplněnou firmou a bankovním účtem; do té doby ostatní stránky
  vracejí na chybějící krok.
- Menu zvýrazní aktuální sekci; stavy faktur se zobrazují s diakritikou.
- V detailu faktury je zakázka jen jednou, změna je pod odkazem *Změnit*. Ve formuláři faktury
  se jako odběratelé nabízejí jen odběratelé a zakázky jen zvoleného odběratele.
- Odkaz *V deníku* u úhrady otevře správný měsíc a zvýrazní zápis.
- Tlačítko *Vyfotit účtenku* na Přehledu rovnou otevře fotoaparát.
- Najednou jde nahrát nejvýš 50 dokladů nebo notifikací banky; soubory navíc aplikace vypíše
  jménem, nezahodí je potichu.
- Nejvyšší částka dokladu, položky, platby a zápisu je 99 999 999,99 Kč; částky s více než
  dvěma desetinnými místy aplikace odmítne, nezaokrouhlí je.
- Po 10 špatných kódech pro první spuštění jsou další pokusy na 15 minut zablokované.

### Opraveno

- Zrušení spárování jednoho bankovního pohybu smazalo z deníku všechny úhrady faktury, i ostatní
  částečné platby; druhý pohyb pak ukazoval na neexistující zápis a jeho zrušení končilo chybou.
  Teď zmizí jen zápis z rušeného pohybu a stav faktury se přepočítá podle toho, co zbylo.
- Smazání zápisu v deníku nebo zrušení úhrady faktury či dokladu nechávalo bankovní pohyb
  spárovaný s neexistujícím zápisem. Pohyb se teď vrátí mezi nespárované; u upraveného
  uhrazeného dokladu se spáruje s novým zápisem.
- Přijatý doklad šlo uhradit dvakrát (dvojklik, souběh s bankou) a výdaj byl v deníku dvakrát.
  Úhrady dokladu i faktury se teď zapisují jedna po druhé, ani dva požadavky v tutéž chvíli
  nezapíšou platbu dvakrát.
- Jeden zápis úhrady dokladu šlo spárovat se dvěma pohyby v bance (např. ze staré stránky).
- Úprava nebo propojení uhrazeného dokladu z uzamčeného roku smazala jeho výdaj v deníku a pak
  skončila chybou uzamčeného roku. Uzamčení se teď kontroluje předem.
- Částečně uhrazenou fakturu šlo stornovat (příjem zůstal v deníku) a zrušením úhrady se
  stornovaná faktura vracela mezi vystavené. Obojí je teď odmítnuto.
- Storno faktury přegeneruje její PDF s nápisem *STORNOVÁNO* a bez QR platby.
- Změna zakázky u uhrazené faktury nechávala příjem v deníku u původní zakázky (roční přehled
  zakázek). Zápisy úhrad se teď přesunou s fakturou, také při úpravě částečně uhrazené faktury.
- Částku částečně uhrazené faktury šlo snížit pod zaplacenou část a faktura pak nešla uzavřít.
  Nižší částka je odmítnuta, částka rovná zaplacenému fakturu rovnou označí jako uhrazenou.
- QR platba je na zbývající částku a u uhrazené faktury chybí.
- Smazání jedné strany převodu mezi pokladnou a účtem nechalo druhou stranu a kontrola deníku
  nic nehlásila. Smaže se teď celý převod a kontrola porovnává sloupce 6 a 7. Ruční zápis už
  nejde uložit do sloupců 6/7 ani s neexistující zakázkou.
- Majetek šlo měnit i po uzamčení roku a tím měnit odpisy za rok, za který je podané přiznání.
- Při prodeji nebo likvidaci majetku se neuplatnila zbylá zůstatková cena. U vyřazení se teď
  volí způsob (prodej, likvidace, jinak) a zůstatková cena je výdajem roku vyřazení. Nový sloupec
  `zpusob_vyrazeni` v `majetek.csv` (starší soubory fungují beze změny).
- Pohledávky k 31. 12. v ročním přehledu ukazují, co zbývalo uhradit (bez úhrad z ledna), a
  navazující přijatý doklad se už nepočítá jako druhý závazek (ani v přehledu na úvodní stránce).
- Zakázka počítá do nákladů i výdaje zapsané k zakázce přímo v deníku.
- Obrovské číslo ve formuláři faktury a změněný formát číselné řady končily chybou serveru.
- Zpráva v QR platbě mohla s hvězdičkami přesáhnout 60 znaků.
- Výpadek spojení se schránkou při stahování pošty už nekončí chybou serveru: stav stahování se
  vždy uloží a chyba se zobrazí na stránce Pošta.
- Doklad z e-mailu se už nezaloží dvakrát, když se zprávu nepodaří přesunout do složky
  Zpracováno; přesun se zkusí znovu při dalším stahování.
- Neznámé a skryté e-maily se po čase znovu neobjevují: aplikace si pamatuje všechny zprávy,
  které ve schránce zůstávají.
- Notifikace a zůstatky Air Bank se přečtou i s nezlomitelnými mezerami v částce a se
  znaménkem mínus „−“.
- Vlastní účet se už nenabízí jako účet dodavatele, ani když je v nastavení zapsaný s předčíslím
  z nul, s mezerami nebo jako IBAN.
- Smazaný kontakt už nikdy nepředá své číslo novému kontaktu; kontakt s přijatými doklady nejde
  smazat a šablona dodavatele na smazaný kontakt zapomene.
- Uložení kontaktu už nepřepíše typ, který mezitím změnila pošta (odběratel → obojí).
- Obnova ze zálohy odmítne přepsat existující data bez volby `--prepsat`; s ní se současná data
  přesunou do složky `.pred-obnovou-…` a obnovené složky odpovídají záloze přesně.
- Mezipaměť zálohy je v `data/.cache` (nezálohuje se) a po restartu kontejneru se nestahuje znovu.
- Nečekaná odpověď z ARES už nezpůsobí chybu stránky, aplikace ohlásí, že ARES je nedostupný.
- Chybný `BACKUP_TIME` nebo port v `.env` a chyba ve `firma.toml` se ohlásí srozumitelně česky
  i s řádkem; dřív aplikace spadla nebo hlásila chybu 500 na každé stránce. `BACKUP_TIME`
  může být i celá hodina (`3`), jako dřív.
- Smazání jednoho ze dvou stejných převodů ve stejný den mohlo smazat polovinu každého z nich.
- Obnova na čistém stroji odmítala pokračovat kvůli souboru `.secret_key`, který si příkaz
  obnovy sám vytvořil.
- Změna zakázky u faktury z uzamčeného roku přesunula zápisy úhrad v deníku a pak skončila
  chybou. Teď nezmění nic.
- Úhradu stornované faktury (z dat před touto verzí) jde zrušit tlačítkem v detailu faktury.
- Částky ve zprávách a v návrzích párování banky jsou v českém formátu (1 000,00).
- Nesmyslný rok v adrese (`?rok=9999`, číslo dokladu z jiného tisíciletí) nebo v datu ve
  formuláři končil chybou serveru, u začátku evidence i zacyklením. Teď stránka hlásí, že
  neexistuje, a formulář datum odmítne. Začátek evidence musí být mezi rokem 2000 a koncem
  příštího roku a v uzamčeném roce ho ani počáteční stavy změnit nejde.
- Úhrada před začátkem evidence se do deníku nezapisuje (správně); detail faktury i dokladu to
  teď říká, místo aby úhrada v deníku tiše chyběla.
- Potvrzení dokladu nebo převzetí faktury z Air Bank do uzamčeného roku už nezaloží kontakt,
  fakturu ani PDF a pak neskončí chybou: uzamčení se kontroluje předem.
- Tisk peněžního deníku ve sloupcích ET 328 se vejde na šířku A4 se všemi 23 sloupci; dřív
  tisk sloupce 14–23 usekl.
- Čísla smazaných dokladů (`PD…`) a zápisů v deníku (`D…`) se znovu nepřidělují; staré odkazy
  (bankovní pohyb, šablona) tak nemůžou ukázat na jiný záznam.
- Karta majetku založená z dokladu má datum pořízení z dokladu, ne dnešní.
- Opětovné odeslání formuláře nové faktury (tlačítko Zpět a znovu Vystavit, dvojklik)
  nevystaví druhou fakturu, ale otevře tu už vystavenou. Datum vystavení nesmí být
  v budoucnosti.
- Zápis do uzamčeného roku už nekončí chybovou stránkou; formulář zůstane vyplněný a hláška
  je nad ním. Odmítnutá fotka účtenky (např. HEIC nebo uzamčený rok) teď ukáže důvod.
- Roční přehled na telefonu už nepřetéká stránku do strany a smazat zápis v deníku jde
  i na telefonu.
- Zpět v prohlížeči po chybě v průvodci nevede na dotaz na opětovné odeslání formuláře. Po
  chybě zůstane v nadpisu kontaktu jeho název a vyplněný důvod storna i údaje úhrady.
- Přiřazení nebo odebrání faktury už nepřepíše stav zakázky nastavený ručně. Přehled
  *Rozběhnuté* počítá i rozpracovanou zakázku se zálohovou fakturou.
- Formulář faktury ukáže všechny chyby najednou a čísluje položky tak, jak jsou vidět.
  Poškozený formulář s neúplnými položkami se odmítne místo tichého zahození řádků.
- Chybná adresa nebo parametr (např. `/prehledy/abc.pdf`, `?strana=abc`) ukáže běžnou stránku
  s chybou místo technického výpisu. Předmět e-mailu se zalomením řádku, nesmyslné hodnoty
  v kroku *Číselná řada* ani neplatné datum z ARES u nového kontaktu už nezpůsobí chybu 500.
- Uzamknout jde jen rok, za který aplikace vede záznamy; nevznikají prázdné složky roků.
- Faktura nad 9 999 999,99 Kč vysvětlí v detailu i v PDF, proč nemá QR platbu.
- U přijatých dokladů se kontroluje splatnost proti vystavení, variabilní symbol (jen číslice,
  nejvýš 10) a číslo účtu dodavatele.
- Oprava názvu dodavatele na dokladu už nezakládá nový kontakt. Úprava kontaktu nedovolí IČO,
  které už má jiný kontakt, a *Načíst z ARES* v detailu kontaktu nehlásí shodu se sebou samým.
- Zápis v deníku z dokladu neuvádí dodavatele dvakrát.
- Karta majetku: navázaný doklad musí existovat a datum vyřazení nesmí být v budoucnosti.
- Vlastní fakturu z fronty nejde potvrdit jako výdaj.
- Čísla, id a roky přijímají jen běžné číslice 0–9. Řídicí znaky (např. NUL) se do CSV
  neukládají.

## [1.5.0] - 2026-12-14

### Přidáno

- Změna zakázky u vydané faktury přímo v jejím detailu (část *Údaje*), i u uhrazené faktury
  a faktury převzaté z Air Bank, které upravit nejdou. Mění se jen přiřazení, číslo, částka
  ani PDF faktury ne; stav původní i nové zakázky se přepočítá.

### Opraveno

- Nová (nebo převzatá) faktura k už uhrazené zakázce nechávala zakázku ve stavu *uhrazeno*,
  přestože měla nezaplacenou fakturu. Teď se vrátí na *vyfakturováno*.

## [1.4.1] - 2026-12-11

### Opraveno

- Zakázka počítala do přímých nákladů i doklad navazující na jinou platbu (konečnou fakturu
  s odpočtem zaplacené zálohy), takže materiál byl v nákladech dvakrát. Navazující doklad se
  teď v seznamu nákladů jen ukáže s poznámkou a nepočítá se; nepočítá se ani do upozornění
  na materiál nakoupený po poslední faktuře. U zaplacených dokladů se počítá skutečně
  zaplacená částka z peněžního deníku (např. hotovost zaokrouhlená na celé koruny).

## [1.4.0] - 2026-12-02

### Přidáno

- Měsíční kontrola zůstatku účtu: e-mail Air Bank „Váš dostupný zůstatek na účtu …“
  (k poslednímu dni měsíce) se zpracuje stejně jako notifikace (jen s platným podpisem DKIM)
  a nástěnka ukáže, jestli zůstatek banky sedí s pohyby v Bance i s peněžním deníkem.
  Při rozdílu řekne, kde je: chybějící pohyb, nebo zápis navíc či chybějící zápis v deníku.
  Zůstatek aplikace se počítá vždy znovu, takže po opravě upozornění zmizí. Zprávu lze
  nahrát i ručně jako `.eml` v Bance. Nový soubor `zustatky.csv`.

## [1.3.0] - 2026-12-02

### Přidáno

- Více dokladů k jedné platbě: přijatý doklad se stejným účtem dodavatele a variabilním
  symbolem jako dřívější doklad (do 120 dnů) se s ním automaticky propojí, typicky konečná
  faktura s odpočtem zálohy k zaplacené zálohové faktuře. Navazující doklad nezapisuje
  vlastní výdaj, přebírá stav úhrady prvního dokladu a banka ho při párování přeskakuje,
  takže výdaj je v deníku jen jednou. Propojit jde i ručně v detailu dokladu, tlačítkem
  „Není to stejná platba“ se doklad vrátí do fronty a znovu se automaticky nepropojí.
  Nové sloupce `navazuje_na` a `samostatny` v `doklady-prijate.csv` (starší soubory se
  načtou beze změny).

### Opraveno

- Párování platby s dokladem podle účtu nyní pozná stejný účet zapsaný jednou jako
  `číslo/kód banky` a jednou jako IBAN.

## [1.2.2] - 2026-11-20

### Bezpečnost

- Notifikace Air Bank stažené z pošty se zpracují jen s platným podpisem DKIM domény
  `airbank.cz`. Dřív stačila adresa odesílatele, takže podvržený e-mail mohl označit fakturu
  jako uhrazenou a zapsat do deníku příjem. Zpráva bez platného podpisu zůstane ve schránce
  jako neznámý e-mail; při výpadku DNS se zkusí znovu při dalším stahování.
- PDF z pošty nebo z nahrávání už nemůže vyčerpat paměť serveru: stránky se pro čtení QR
  kódu, OCR a náhled vykreslují nejvýš do 25 milionů pixelů.

## [1.2.1] - 2026-11-15

### Opraveno

- Platba kartou se spáruje s přijatým dokladem i tehdy, když kód transakce už byl zadaný při
  jeho úhradě. Doklad zaplacený s kódem až po přijetí notifikace banky se spáruje hned.

## [1.2.0] - 2026-11-15

### Přidáno

- Varování na Přehledu (a na stránce Pošta), když přijde e-mail, ve kterém se nenašla faktura
  ani notifikace banky. Každé jde potvrdit tlačítkem „Beru na vědomí“, zpráva zůstává ve
  schránce.

### Opraveno

- PDF faktura v e-mailu se načte i tehdy, když ji poštovní program vloží do textu nebo zanoří
  do přeposlané zprávy (např. přeposlání z Apple Mailu). Vložené obrázky se nehledají.

## [1.1.0] - 2026-11-08

### Přidáno

- Fotka nebo PDF dokladu u zápisu v pokladně: při úhradě faktury, u nového zápisu a dodatečně
  v deníku. Soubory jsou v `data/RRRR/pokladna/`, `denik.csv` má nový sloupec `priloha`
  (starší soubory se načtou beze změny).
- Ruční oprava čísla pokladního dokladu (PPD/VPD) u zápisu v pokladně, např. podle
  papírového dokladu. Automatické číslování naváže na nejvyšší použité číslo.

### Změněno

- CI a sestavení vydání používají nové verze akcí GitHubu (Node 24).

### Opraveno

- Pokladna už neukazuje záporný zůstatek jen proto, že výdaj (např. vklad na účet) byl zadán
  dřív než příjem téhož dne. V rámci jednoho dne jdou v deníku příjmy před výdaji.
- Kontrola dokumentace CSV v CI už nepotřebuje knihovnu zbar.
- Faktury vydané v Air Bank a zaplacené v hotovosti: správná částka (pevné mezery v částkách
  jako `1 150,00`) a popis plnění u textu „Zaplaceno:“.

## [1.0.0] - 2026-11-08

První veřejné vydání. Aplikace pokrývá běžný rok OSVČ, která není plátcem DPH: fakturaci,
přijaté doklady, peněžní deník ve sloupcích ET 328, banku a párování plateb, majetek,
roční přehledy a zálohování.

Daňová pravidla (kategorie, odpisy, vyměřovací základy) mají odkazy na zákon č. 586/1992 Sb.
a jsou označená k ověření s daňovým poradcem. Načítání měsíčního výpisu Air Bank a položek
faktur s více řádky z Air Bank přibude v další verzi.

### Přidáno

- Fáze 4, dokončení:
  - Evidence majetku (`majetek.csv`) s rovnoměrnými (§ 31) a zrychlenými (§ 32) odpisy,
    přerušením a polovičním odpisem v roce vyřazení; pravidla v `app/tax/depreciation.py`.
  - Roční přehled: příjmy, výdaje, odpisy, dílčí základ daně, orientační vyměřovací základy
    ČSSZ a ZP, pohledávky a závazky k 31. 12., majetek, zakázky; export do PDF a Markdownu.
  - Uzamčení roku proti změnám (úhrady faktur a dokladů z uzamčeného roku dál možné),
    zápis do auditního logu.
  - OCR skenů a fotek (Tesseract, čeština), focení účtenek z mobilu, otočení fotek podle EXIF.
  - Ikona na ploše iPhonu (manifest, ikony), stránka pro uzamčení a zálohu v nastavení.
  - Noční šifrovaná záloha (restic, cloud přes rclone nebo složka) s retencí, stránka
    *Záloha*, obnova `python -m app.backup obnovit` ověřená testem.
  - Návody `docs/rocni-prehled.md`, `docs/mobil.md`, přepracovaný `docs/zalohovani.md`.
- Fáze 3, automatizace:
  - Stahování pošty přes IMAP každých 15 minut (APScheduler v aplikaci) a tlačítkem;
    zpracované zprávy se přesouvají do složky *Zpracováno*, ostatní zůstávají a čtou se jen jednou.
  - Parser notifikací Air Bank (`app/banks/airbank`) včetně plateb kartou, výměnné parsery bank (`docs/banky.md`).
  - Bankovní pohyby (`RRRR/banka.csv`), sloučení duplicit podle kódu transakce.
  - Párování: automaticky podle VS a částky, návrhy (částečná úhrada, přeplatek, shoda částky
    nebo účtu, platba kartou k už zaplacenému dokladu), zápis jiných pohybů, převody, zrušení.
  - Částečné úhrady vydaných faktur.
  - Doklady z příloh e-mailů jdou do fronty Ke kontrole.
  - Faktury vystavené v Air Bank se poznají (vaše IČO jako dodavatel, platba na váš účet)
    a převezmou do vydaných faktur pod svým číslem a s původním PDF; aplikace pokračuje
    ve stejné číselné řadě. Nový sloupec `zdroj` ve `faktury-vydane.csv`.
  - Ruční nahrání notifikací `.eml`; stránky *Banka* a *Pošta*; návod `docs/banka.md`.
  - Anonymizované vzorky notifikací v `tests/fixtures/airbank`, test proti GreenMail v CI.
- Fáze 2, evidence:
  - Peněžní deník (`RRRR/denik.csv`) ve sloupcích tiskopisu ET 328: pokladna a účet se
    zůstatky, pokladní doklady číslované `PPD1/27` a `VPD1/27`, u pohybů na účtu kód transakce
    z notifikace banky jako číslo dokladu, průběžné položky pro převody, kontrolní součty, tabulka ET 328 k tisku,
    orientační rozdíl příjmů a výdajů. Kategorie a daňová uznatelnost jsou v `app/tax`
    s odkazy na zákon č. 586/1992 Sb.
  - Začátek evidence a počáteční stavy pokladny a účtu v průvodci a v nastavení.
  - Úhrada vydané faktury se zapíše do deníku (převodem, hotově, kartou, QR na místě).
  - Přijaté doklady (`RRRR/doklady-prijate.csv`, soubory v `RRRR/doklady/`): nahrání PDF,
    fotky nebo ISDOC, čtení ISDOC (i jako přílohy PDF), QR platby a textové vrstvy PDF,
    šablony dodavatelů (`sablony-dodavatelu.json`), fronta Ke kontrole s náhledem a
    zvýrazněním nejistých polí, ověření dodavatele v ARES, návrh zakázky, ruční zadání,
    úhrada a její zrušení.
  - Zakázky: přímé náklady z přijatých dokladů, rozdíl, upozornění na materiál nakoupený
    po poslední faktuře.
  - Smyšlené vzorky dokladů s očekávanými výsledky (`tests/fixtures/doklady`) a skript
    `scripts/make_ingest_fixtures.py`.
  - Návody `docs/doklady.md` a `docs/denik.md`.
- Fáze 1, fakturace:
  - Kontakty (`kontakty.csv`): odběratelé a dodavatelé, načtení a aktualizace údajů z ARES,
    kontrola IČO a duplicit, vyhledávání.
  - Zakázky (`zakazky.csv`, čísla `ZRRRR-NNN`): stavy od poptávky po úhradu, přehled
    fakturace, upozornění na dokončenou zakázku bez faktury. Stav *vyfakturováno*
    a *uhrazeno* nastavuje aplikace podle faktur.
  - Vydané faktury (`RRRR/faktury-vydane.csv` a `RRRR/faktury-vydane-polozky.csv`): číselná
    řada bez děr i při souběžném vystavení, číslo je zároveň variabilní symbol, položky
    s průběžným součtem, storno s důvodem místo smazání, ruční označení úhrady.
  - Úprava vystavené faktury, dokud není uhrazená ani stornovaná; číslo zůstává, PDF se vytvoří
    znovu. U již odeslané faktury se před úpravou zobrazí upozornění.
  - PDF faktury (WeasyPrint) s logem, barvami, údajem o zápisu v rejstříku a textem
    „Nejsem plátce DPH.“; vlastní šablona `config/branding/faktura.html`.
  - QR platba (SPAYD) na faktuře i v aplikaci.
  - Export ISDOC 6.0.2, ověřený v testech proti oficiálnímu XSD.
  - Odeslání faktury e-mailem přes SMTP s PDF a volitelně ISDOC v příloze; příklad nastavení
    pro WEDOS v `docs/konfigurace.md`.
  - Přehled: neuhrazené faktury a faktury po splatnosti, fakturace za rok, zakázky bez faktury.
  - Návod `docs/fakturace.md`.
- Fáze 0, kostra aplikace:
  - FastAPI aplikace se šablonami Jinja2 a HTMX, světlý i tmavý režim, použitelná na mobilu.
  - Přihlášení jedním uživatelem (heslo Argon2, session cookie HttpOnly/Secure/SameSite=Strict),
    omezení počtu neúspěšných pokusů, ochrana CSRF, bezpečnostní hlavičky.
  - Průvodce prvním spuštěním: heslo s jednorázovým kódem z logu, firemní údaje z ARES,
    bankovní účet s výpočtem IBAN, přehled nastavení pošty, logo a barvy, číselná řada faktur.
  - Vrstva CSV úložiště: UTF-8 s BOM, středník, atomický zápis, zámky souborů, ochrana proti
    vzorcům v Excelu, auditní log `audit.csv`.
  - Peněžní částky výhradně v Decimal se zaokrouhlením na haléře na jednom místě.
  - Klient ARES za rozhraním, validace IČO a českých čísel účtů.
  - Branding mimo repozitář (`/config/branding`), neutrální výchozí vzhled.
  - Dockerfile (neprivilegovaný uživatel, read-only kořenový souborový systém), docker-compose
    pro provoz jen v lokální síti, testovací docker-compose s Mailpit a GreenMail.
  - CI: ruff, mypy, pytest s kontrolou pokrytí, Playwright E2E (desktop a iPhone), gitleaks,
    build image a smoke test `docker compose up`. Workflow pro vydání do ghcr.io.
  - Pre-commit hook odmítající soubory z `data/`, `config/` a `.env`.
  - Dokumentace: instalace, konfigurace, zálohování, aktualizace, formát CSV (generovaný z kódu),
    CONTRIBUTING, SECURITY, šablony issues a pull requestů.

[Nevydáno]: https://github.com/TomasPatek/Danova-evidence/compare/v2.0.0...HEAD
[2.0.0]: https://github.com/TomasPatek/Danova-evidence/compare/v1.5.0...v2.0.0
[1.5.0]: https://github.com/TomasPatek/Danova-evidence/compare/v1.4.1...v1.5.0
[1.4.1]: https://github.com/TomasPatek/Danova-evidence/compare/v1.4.0...v1.4.1
[1.4.0]: https://github.com/TomasPatek/Danova-evidence/compare/v1.3.0...v1.4.0
[1.3.0]: https://github.com/TomasPatek/Danova-evidence/compare/v1.2.2...v1.3.0
[1.2.2]: https://github.com/TomasPatek/Danova-evidence/compare/v1.2.1...v1.2.2
[1.2.1]: https://github.com/TomasPatek/Danova-evidence/compare/v1.2.0...v1.2.1
[1.2.0]: https://github.com/TomasPatek/Danova-evidence/compare/v1.1.0...v1.2.0
[1.1.0]: https://github.com/TomasPatek/Danova-evidence/compare/v1.0.0...v1.1.0
[1.0.0]: https://github.com/TomasPatek/Danova-evidence/releases/tag/v1.0.0
