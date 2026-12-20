# Přijaté doklady

## K čemu slouží

Návod popisuje evidenci nákupů: nahrání faktury nebo účtenky od dodavatele, kontrolu
přečtených údajů ve frontě *Ke kontrole*, přiřazení k zakázce a zápis úhrady do peněžního
deníku.

## Co je potřeba předem

- Nastavený začátek evidence a počáteční stavy (*Nastavení → Peněžní deník*). Bez nich se
  úhrady do deníku nezapisují.
- Doklad jako PDF, fotka (JPEG, PNG) nebo ISDOC. Doklad v cizí měně zatím přepočtěte na Kč.

## Postup

1. Otevřete *Výdaje* a v části *Nahrát doklady* vyberte jeden nebo více souborů
   (najednou nejvýš 50). Klikněte na *Nahrát a přečíst*.
2. Aplikace doklad přečte, a to v tomto pořadí:
   1. ISDOC (samostatný soubor nebo příloha uvnitř PDF): údaje se převezmou přesně.
   2. QR platba: účet, částka, variabilní symbol, splatnost.
   3. Text v PDF: IČO, DIČ, číslo dokladu, data, částka, účet, platba kartou.
   4. Šablona dodavatele: kategorie, popis a způsob úhrady z minule potvrzeného dokladu
      téhož dodavatele.

   Vše probíhá jen na vašem serveru, doklad se nikam neposílá.
3. Otevře se formulář: vlevo náhled dokladu, vpravo přečtené údaje. Pole, která aplikace
   přečetla nejistě nebo nenašla, jsou zvýrazněná a označená *zkontrolujte*.
4. Zkontrolujte dodavatele. Tlačítkem *Ověřit v ARES* doplníte název podle IČO.
   Doklad zůstane u kontaktu, ke kterému už patří, i když název na dokladu opravíte
   (kontakt se tím nepřejmenuje). K jinému dodavateli ho přesune jen jiné IČO; nový kontakt
   vznikne, jen když žádný existující nesedí.
5. Vyberte kategorii (sloupec ET 328, náhradní díly patří do *15 – materiál*) a zakázku.
   Aplikace zakázku navrhne podle adresy v dokladu, nebo nabídne jedinou rozpracovanou.
   Nákup bez zakázky je režie.
6. Pokud je doklad zaplacený (kartou, online, hotově), nechte zaškrtnuté *Už je zaplaceno*
   a zkontrolujte datum úhrady. U platby z účtu doplňte *Kód transakce* z notifikace banky,
   stane se číslem dokladu v deníku. Klikněte na *Potvrdit*. Otevře se další doklad ve frontě.
7. Nezaplacený doklad zaplaťte později: v detailu dokladu zadejte datum a způsob úhrady
   a klikněte na *Označit jako zaplacený*.

Doklad bez souboru (třeba papírovou účtenku) zadáte tlačítkem *Zadat ručně*.

**Interní číslo dokladu:** potvrzený doklad dostane interní číslo `V2027-0001`, `V2027-0002`…
z vaší vlastní souvislé řady. Faktury i účtenky mají jednu společnou řadu a každý rok začíná
od 1. Rok je ten, kdy doklad přišel do aplikace (nahrání nebo ruční zadání), i když je
vystavený o pár dní dřív. Číslo se přidělí v pořadí potvrzení, takže smazaná nebo zahozená
nahrávka v řadě mezeru nenechá. Přidělené číslo se už nemění a doklad s ním nejde smazat.
Interní číslo je v seznamu i v detailu dokladu; vedle něj zůstává technické číslo nahrávky
`PD2027-001`, podle kterého se doklad otevírá a jmenuje se jeho soubor. Doklady potvrzené
ve starších verzích aplikace dostaly interní číslo při spuštění verze, která ho zavedla,
v pořadí čísel `PD`; uzamčené roky zůstaly beze změny.

**Platba z pokladny do minusu:** placení hotově (*Už je zaplaceno* nebo *Označit jako
zaplacený* se způsobem *hotovost*) aplikace před uložením porovná se stavem pokladny. Kdyby
pokladna k datu úhrady nebo později klesla pod nulu, nic neuloží a ukáže upozornění, např.
*Pokladna by k 5. 3. 2026 byla v minusu o 450,00 Kč. Chybí příjem nebo vklad?* Nejčastěji
chybí zapsaná tržba nebo výběr z účtu do pokladny; zapište ho v *Peněžním deníku*. Je-li vše
správně, klikněte na *Přesto uložit*.

**Duplicitní doklad:** aplikace pozná doklad, který už v evidenci je, a to podle
stejného souboru (i z e-mailu) nebo podle stejného dodavatele a čísla dokladu. Takový doklad
vždy čeká ve frontě *Ke kontrole* s upozorněním *Možná duplicita* a odkazem na původní doklad;
k platbě původního dokladu se sám nepřipojí.

1. Otevřete původní doklad z odkazu a porovnejte je.
2. Jde-li o stejný doklad (přišel dvakrát), smažte ho tlačítkem *Smazat*.
3. Jde-li o jiný doklad (třeba další účtenka se stejným číslem), zaškrtněte *Není duplicita*
   a klikněte na *Potvrdit*. Bez zaškrtnutí ho aplikace nepotvrdí.

Starší doklady (nahrané dřív, než aplikace začala otisk souboru ukládat) se porovnávají také;
otisk se jim spočítá ze souboru, jen když má nový soubor stejnou velikost.

Vaše vlastní faktura vystavená jinde (v Air Bank) se ve frontě označí jako *vaše faktura*
a místo potvrzení výdaje ji převezmete do vydaných faktur (viz [Fakturace](fakturace.md#3c-faktury-vystavené-v-air-bank)).

Vaše vlastní účtenka z MOJE eet (s vaším IČO) se ve *Výdajích* nezařadí: aplikace ji pozná,
pošle ji do *Příjmy → Účtenky EET* a vypíše odkaz na ni (viz [Účtenky EET](eet.md)).

Po potvrzení si aplikace zapamatuje pro dodavatele kategorii, popis a způsob úhrady
(soubor `sablony-dodavatelu.json`). Další doklad od něj už bude předvyplněný.

## Jak ověřit, že to funguje

- Potvrzený doklad má stav *potvrzen* nebo *uhrazen* a v *Peněžním deníku* je u uhrazeného
  výdaj s kódem transakce (bez něj s interním číslem `V2027-0001`), u hotovosti s číslem `VPD1/27`…
- V detailu zakázky je doklad v části *Náklady* a promítne se do *Rozdílu*.
- Doklad má v seznamu interní číslo `V…` a čísla jdou v roce popořadě bez mezer.
- Soubor dokladu leží v `data/RRRR/doklady/` a jmenuje se podle čísla nahrávky `PD…`.

## Časté problémy

- **„Nepodporovaný typ souboru“:** nahrávat lze jen PDF, JPEG, PNG a ISDOC. Typ se pozná
  podle obsahu, ne podle přípony. Fotku z iPhonu ve formátu HEIC uložte jako JPEG.
- **Ze skenu se přečetlo málo:** sken nebo fotku čte OCR, které je méně spolehlivé než text
  v PDF; všechny takto přečtené údaje jsou označené ke kontrole. Foťte zblízka, rovně a ostře,
  chybějící údaje doplňte ručně.
- **Přečtená částka je bez DPH:** jako neplátce DPH zadávejte vždy částku včetně DPH.
- **Upozornění na částku nad 80 000 Kč:** hmotný majetek nad 80 000 Kč se neuplatní najednou,
  ale odpisy (sloupec 20 a karta v *Majetku*, viz [roční přehled](rocni-prehled.md)).
- **Část souborů se nenahrála:** najednou jde nahrát nejvýš 50 souborů. Ty navíc aplikace
  vypíše jménem a nenahraje; nahrajte je v další dávce.
- **„Částka může mít nejvýš dvě desetinná místa“:** v částce je překlep (např. `1 234,567`).
  Aplikace ji nezaokrouhlí sama, opravte ji. Nejvyšší částka dokladu je 99 999 999,99 Kč.
- **„Variabilní symbol může obsahovat jen číslice“:** VS má nejvýš 10 číslic, bez písmen
  a mezer. Pokud dodavatel VS neuvádí, nechte pole prázdné.
- **„Účet dodavatele zadejte ve tvaru …“:** účet zadejte jako `předčíslí-číslo/kód banky`
  (např. `19-2000145399/0800`) nebo jako IBAN. Číslo s překlepem neprojde kontrolním součtem.
- **„Datum splatnosti nesmí být dřív než datum vystavení“:** jedno z dat je přečtené špatně,
  opravte ho podle dokladu.
- **Chybně nahraný doklad:** dokud čeká na kontrolu, smažete ho tlačítkem *Smazat* pod
  formulářem (aplikace se zeptá, smazání nejde vrátit).
  Potvrzený doklad už smazat nejde, jen opravit.
- **„Doklad už má interní číslo V… a řada musí zůstat bez mezer“:** doklad byl potvrzený
  a pak vrácený do fronty (zrušené propojení k platbě). Číslo z řady se už nevrací, proto
  doklad opravte a znovu potvrďte.
- **„Doklad vypadá jako duplicita dokladu PD…“:** viz *Duplicitní doklad* výše. Zaškrtněte
  *Není duplicita*, nebo doklad smažte.
