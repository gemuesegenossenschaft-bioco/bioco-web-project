# Dokumentation unter docs.bioco.ch

Für die Umstellung ([#361](https://github.com/gemuesegenossenschaft-bioco/bioco-web-project/issues/361)). Entscheide und Grenzen: [ADR 0013](../adr/0013-documentation-host-login.md).

Unter `bioco.ch/dokumentation/` bleibt die Dokumentation mit der gewohnten Anmeldung immer lesbar, vor, während und nach der Umstellung. Die Website und ihre `.htaccess` ändern sich nicht.

## Was im Verzeichnis von docs.bioco.ch liegt

| Datei | Herkunft |
| --- | --- |
| `index.php` | unverändert aus `wordpress/deploy/docs-host/` |
| `.htaccess` | aus `wordpress/deploy/docs-host/`. Einen Block, den cPanel für die PHP-Version einträgt, stehen lassen |
| `config.php` | von Hand auf dem Server, nicht im Repository: `<?php return '/absoluter/pfad/zu/wordpress';` |

Der Pfad ist das Verzeichnis mit `wp-load.php`. Ohne `config.php` antwortet die Adresse mit 503. Ein Code-Release kopiert diese Dateien nicht: Ändert sich die Vorlage, neu kopieren.

## Vorher prüfen

- Der Code ist in Produktion, Inhalte und Dateien sind übernommen und unter `/dokumentation/` geprüft.
- `WP_HOME` und `WP_SITEURL` sind feste Werte und hängen nicht vom aufgerufenen Host ab. `COOKIE_DOMAIN` ist nicht gesetzt.
- Alter DNS-Wert und TTL sind notiert, die TTL ist gesenkt.

## Reihenfolge

1. **Verzeichnis, geschlossen:** docs.bioco.ch im cPanel mit einem **eigenen** Verzeichnis ausserhalb von `public_html` anlegen, nie mit dem Verzeichnis der Website. Gleiches cPanel-Konto und gleiche PHP-Version wie bioco.ch. `index.php` und `.htaccess` hineinkopieren und andere Dateien daraus entfernen, ausser `.well-known`. Der DNS-Eintrag bleibt vorerst.
2. **Zertifikat** für docs.bioco.ch installieren. Die automatische Ausstellung prüft in der Regel über HTTP und klappt erst nach dem DNS-Wechsel. Vorher geht es mit einer Prüfung über einen TXT-Eintrag beim DNS-Anbieter. Danach prüfen, ob das Zertifikat gültig und die Adresse noch geschlossen ist:

   ```sh
   curl -i --resolve docs.bioco.ch:443:<IP-Adresse des Servers> https://docs.bioco.ch/
   ```

   Erwartet: kein Zertifikatsfehler, Status 503, `Cache-Control: private, no-store` und `X-Robots-Tag: noindex`.
3. **Einstellung:** `define('BIOCO_DOCS_HOST', 'docs.bioco.ch');` in `wp-config.php`, oberhalb von `wp-settings.php`. Dann `config.php` anlegen. Unter `bioco.ch/dokumentation/` erscheint jetzt der Link «Auf docs.bioco.ch öffnen». Bis zum DNS-Wechsel führt er auf die alte Seite, Schritte 3 bis 5 deshalb am selben Tag.
4. **Ganze Prüfung vor dem DNS-Wechsel:** Auf dem eigenen Rechner in der Hosts-Datei `<IP-Adresse des Servers> docs.bioco.ch` eintragen und im Browser prüfen, ohne Zertifikatswarnung:

   | Schritt | Erwartet |
   | --- | --- |
   | Privates Fenster, `/seo/strategie/` | Anmeldung auf bioco.ch, danach die Seite «Strategie» |
   | Zwei Seiten in zwei Tabs, dann anmelden | Beide Tabs landen auf ihrer Seite |
   | Seite mit Bild, Datei öffnen | Bild sichtbar, Datei öffnet |
   | Adresse der Datei in einem neuen privaten Fenster | Anmeldung, keine Datei |
   | «Bearbeiten» | Editor auf bioco.ch |
   | «Abmelden» auf docs.bioco.ch, danach auf bioco.ch | Jedes Mal beide Seiten abgemeldet |
   | `/wp-login.php`, `/wp-json/`, `/config.php`, `/wp-includes/css/dashicons.css` | 404 |
   | `http://docs.bioco.ch/` | Führt auf https. Kommt «Keine sichere Verbindung», meldet der Server HTTPS nicht an PHP: nicht umstellen |
   | `/robots.txt` | `Disallow: /` |

   Dieselbe Seite mit zwei Konten hintereinander aufrufen und abgemeldet nochmals: Kein Cache darf eine Seite ausliefern. Danach bioco.ch, Login und Formulare kurz gegenprüfen.
5. **DNS-Eintrag** wechseln und den Eintrag in der Hosts-Datei entfernen.
6. **Nach dem Wechsel** die Tabelle nochmals durchgehen, auch auf einem Gerät ohne Hosts-Eintrag, und die automatische Erneuerung des Zertifikats im cPanel prüfen.

## Zurück

1. `config.php` entfernen oder umbenennen. docs.bioco.ch antwortet sofort mit 503, die Dokumentation bleibt unter `bioco.ch/dokumentation/` lesbar.
2. Die Zeile `BIOCO_DOCS_HOST` aus `wp-config.php` entfernen. Der Link verschwindet. Gespeicherte Seiten ändern sich nicht.
3. Den DNS-Eintrag auf den alten Wert stellen.
4. Verzeichnis und Domain geschlossen stehen lassen, bis die TTL abgelaufen ist. Bis dahin kommen noch Anfragen an, die sonst eine andere Site des Servers beantworten könnte.
