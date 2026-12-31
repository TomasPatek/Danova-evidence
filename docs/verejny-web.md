# Přístup z internetu a přístupové klíče (passkey)

## K čemu slouží

Aplikace je určená pro lokální síť a pro většinu lidí je to nejbezpečnější volba. Tento návod
popisuje, jak ji provozovat na veřejné adrese s HTTPS a přihlašovat se přístupovým klíčem
(otisk, obličej nebo PIN zařízení) místo hesla. Jakmile je přidaný první klíč,
**přihlášení heslem se vypne**.

## Co je potřeba předem

- Aplikace nainstalovaná podle [návodu pro server](instalace-server.md).
- Doména, která míří na server, a platný certifikát.
- Nginx (nebo jiný reverzní proxy server) na stejném serveru.
- Zařízení a prohlížeč s podporou přístupových klíčů, nejlépe dvě zařízení.

## Postup

1. V `.env` nastavte (adresu a port podle sebe):

   ```sh
   PUBLIC_URL=https://ucty.example.cz
   COOKIE_SECURE=true
   APP_PORT=127.0.0.1:8000
   FORWARDED_ALLOW_IPS=*
   ```

   `127.0.0.1` je důležité: bez něj Docker otevře port do internetu mimo firewall serveru.
   `FORWARDED_ALLOW_IPS=*` je bezpečné jen s tímto nastavením portu a s konfigurací v kroku 2.
2. Do nginxu přidejte do bloku `server` s certifikátem pro danou adresu:

   ```nginx
   add_header Strict-Transport-Security "max-age=31536000" always;
   client_max_body_size 200m;

   location / {
       proxy_pass http://127.0.0.1:8000;
       proxy_http_version 1.1;
       proxy_set_header Host $host;
       # Přepsat, ne doplnit: jinak by si klient mohl adresu pro omezení pokusů vymyslet.
       proxy_set_header X-Forwarded-For $remote_addr;
       proxy_set_header X-Forwarded-Proto $scheme;
       proxy_read_timeout 120s;
   }
   ```

   Provoz na portu 80 přesměrujte na HTTPS.
3. Spusťte `docker compose up -d` a znovu načtěte konfiguraci nginxu.
4. Otevřete veřejnou adresu a přihlaste se heslem (při první instalaci projděte průvodce).
5. Hned potom v *Nastavení → Přístupové klíče (passkey)* vyplňte název zařízení a klepněte na
   *Přidat přístupový klíč*.
6. Přidejte i druhý klíč z jiného zařízení, ať se dostanete dovnitř i po ztrátě prvního.

## Jak ověřit, že to funguje

- Po odhlášení nabízí přihlašovací stránka jen tlačítko *Přihlásit přístupovým klíčem*
  a pole pro heslo chybí.
- Adresa `http://` přesměruje na `https://`.
- Z jiného počítače se nedá otevřít `http://<adresa-serveru>:8000`.

## Časté problémy

- **Ztratil jsem všechna zařízení s klíčem:** na serveru smažte `config/passkeys.json`. Hned
  poté se přihlásíte heslem a přidáte nový klíč.
- **„Přístupový klíč funguje jen na veřejné adrese aplikace“:** otevřeli jste aplikaci jinou
  adresou, než je `PUBLIC_URL`.
- **„Přihlášení vyžaduje přístupový klíč, ale v .env chybí PUBLIC_URL“:** doplňte ji zpět
  a spusťte `docker compose up -d`. Heslo se samo nezapne, aby ztráta nastavení neoslabila
  zabezpečení.
- **Po změně domény klíče nefungují:** klíč je vázaný na adresu. Smažte `config/passkeys.json`
  a přidejte klíče znovu.
- **Po přihlášení se hned objeví zase přihlašovací stránka:** `COOKIE_SECURE=true` vyžaduje
  HTTPS. Otevřete adresu s `https://`.
