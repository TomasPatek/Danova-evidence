# Aktualizace

## K čemu slouží

Návod převede aplikaci na novou verzi. Data zůstávají ve složkách `data` a `config`,
aktualizuje se jen program (Docker image).

## Co je potřeba předem

- Běžící aplikace nainstalovaná podle [instalace na server](instalace-server.md)
  nebo [na vlastní počítač](instalace-lokalne.md).
- Čerstvá záloha podle [zálohování](zalohovani.md).

## Postup

O nové verzi vás aplikace informuje sama: jednou denně se zeptá GitHubu na poslední vydanou
verzi. Když je novější než ta, která běží, ukáže na *Přehledu* i v *Nastavení → Verze
aplikace* upozornění *Je k dispozici nová verze* s odkazy *Co je nového* a *Jak aktualizovat*
(tento návod). Kontrolu spustíte i hned tlačítkem *Zkontrolovat teď* v *Nastavení*. Aplikace
se sama neaktualizuje a na GitHub neposílá žádná data z evidence, jen dotaz na číslo verze.
Kontrolu vypnete v `.env` řádkem `KONTROLA_AKTUALIZACI=false`
(viz [konfigurace](konfigurace.md)).

1. Přečtěte si [CHANGELOG](../CHANGELOG.md) nebo poznámky k vydání na
   [stránce Releases](https://github.com/TomasPatek/Danova-evidence/releases).
   Nová **hlavní** verze (např. z 1.x na 2.0) přináší velké změny. Pokud je potřeba ručně
   převést data, poznámky k vydání popíšou postup.
2. Udělejte zálohu podle [zálohování](zalohovani.md).
3. Přejděte do složky aplikace a stáhněte novou verzi.

   Server s Linuxem (instalace přes `git clone`):

   ```sh
   cd ~/danova-evidence
   git pull
   ```

   Windows a macOS (instalace ze ZIPu): stáhněte a rozbalte ZIP stejně jako v kroku 1
   [instalace na vlastní počítač](instalace-lokalne.md), jen místo přejmenování složky
   zkopírujte její obsah přes stávající složku `danova-evidence`. Složky `data`, `config`
   a soubor `.env` v ZIPu nejsou, takže se nepřepíšou.

4. Sestavte a spusťte novou verzi:

   ```sh
   docker compose up -d --build
   ```

   Pokud používáte hotový image (`APP_IMAGE` v `.env`, viz [instalace](instalace-server.md#varianta-hotový-image-místo-sestavení)),
   přepište v `APP_IMAGE` číslo verze na novou a místo sestavení spusťte:

   ```sh
   docker compose pull
   docker compose up -d
   ```

5. Smažte staré image, které už nejsou potřeba:

   ```sh
   docker image prune -f
   ```

### Migrace dat

Zatím žádná verze ruční migraci nevyžaduje. Až bude potřeba, poznámky k vydání popíšou přesný
postup.

**Z 1.x na 2.0:** data se převedou sama při prvním spuštění (nové sloupce, interní čísla `V…`
přijatých dokladů). Verze 1.x pak už data nenačte, proto se na ni vrátíte jen obnovou zálohy
pořízené před aktualizací (viz [zálohování](zalohovani.md)).

## Jak ověřit, že to funguje

V patičce aplikace je číslo nové verze a `docker compose ps` ukazuje stav `healthy`.
Upozornění na novou verzi zmizí nejpozději po další kontrole; hned po kliknutí na
*Zkontrolovat teď* v *Nastavení*.

## Časté problémy

- **`git pull` hlásí konflikt:** ručně jste upravili soubor z repozitáře (např.
  `docker-compose.yml`). Vlastní nastavení patří do `.env`. Změny zahodíte příkazem
  `git checkout -- docker-compose.yml` a `git pull` zopakujete.
- **V Nastavení je „GitHub teď neodpovídá nebo není dostupný internet“:** server se nedostal
  na `api.github.com` (výpadek internetu, firewall). Aplikace to zkusí znovu za den;
  poslední známá verze zůstane zobrazená. Nové verze najdete i ručně na
  [stránce Releases](https://github.com/TomasPatek/Danova-evidence/releases).
- **Po aktualizaci aplikace nenaběhne:** podívejte se do `docker compose logs app`.
  Pro návrat ke staré verzi spusťte `git checkout v<stará verze>` (např. `git checkout v0.1.0`)
  a `docker compose up -d --build`.
