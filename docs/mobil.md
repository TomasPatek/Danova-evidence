# Aplikace v mobilu

## K čemu slouží

Aplikaci můžete mít na ploše iPhonu jako ikonu, fotit účtenky přímo do fronty *Ke kontrole*
a na místě realizace zakládat zakázky a přidávat k nim fotky.

## Co je potřeba předem

- iPhone ve stejné Wi-Fi jako server (aplikace je dostupná jen v lokální síti).
- Adresa aplikace, např. `http://192.168.1.52:8000`.

## Postup

1. V Safari otevřete adresu aplikace a přihlaste se.
2. Klepněte na *Sdílet* (čtvereček se šipkou) → *Přidat na plochu* → *Přidat*.
3. Aplikace se od teď otevírá z ikony *Evidence* přes celou obrazovku.
4. Účtenku vyfotíte na *Přehledu* nebo v *Dokladech* tlačítkem *Vyfotit účtenku*; obojí rovnou
   otevře fotoaparát. Po vyfocení se sama nahraje, přečte (QR kód, u fotky bez QR rozpoznání
   textu) a otevře se ke kontrole. Když ji aplikace odmítne (např. formát HEIC nebo uzamčený
   rok), otevřou se *Doklady* s důvodem nahoře.
5. Seznamy faktur, dokladů a peněžního deníku jsou na telefonu karty: číslo a stav nahoře,
   částka vpravo dole. Zápis v deníku smažete odkazem *Smazat* na jeho kartě.
6. Novou zakázku založíte na *Přehledu* tlačítkem *Nová zakázka*. Vyberte zákazníka, vyplňte
   název a klepněte na *Založit zakázku*.
7. Fotky k zakázce přidáte v jejím detailu v části *Fotky*: klepněte na *Vyfotit nebo vybrat
   fotky*, zvolte *Vyfotit* nebo *Knihovnu fotek* (i víc fotek najednou), případně napište
   popisek a klepněte na *Nahrát fotky*. Podrobnosti jsou ve [Fakturaci](fakturace.md#2a-přidejte-fotky-k-zakázce).

Aplikace běží přes `http` jen v lokální síti, proto nemá offline režim: bez spojení se
serverem se neotevře. Data jsou vždy jen na vašem serveru.

## Jak ověřit, že to funguje

Po vyfocení účtenky se otevře formulář s náhledem fotky a předvyplněnými údaji; zvýrazněná
pole zkontrolujte.

Po nahrání fotek k zakázce se v části *Fotky* objeví jejich náhledy s popiskem a datem.

## Časté problémy

- **Ikona otevírá prázdnou stránku:** telefon není v domácí Wi-Fi.
- **Po vyfocení se nic nestalo:** stránka ještě nahrává (tlačítko je zašedlé); počkejte.
  Formát HEIC aplikace nepřijímá: v iPhonu zvolte *Nastavení → Fotoaparát → Formáty →
  Nejkompatibilnější*.
- **Fotka k zakázce hlásí „formát HEIC“:** nahrávejte ji přímo v aplikaci, Safari ji převede
  na JPEG sám. Jinak v iPhonu zvolte *Nastavení* → *Fotoaparát* → *Formáty* →
  *Nejkompatibilnější*.
- **Z fotky se nic nepřečetlo:** foťte zblízka, rovně a na tmavém podkladu; údaje případně
  doplňte ručně.
