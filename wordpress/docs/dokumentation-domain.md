# Dokumentation unter docs.bioco.ch

Für die Umstellung ([#361](https://github.com/gemuesegenossenschaft-bioco/bioco-web-project/issues/361)). Entscheide und Grenzen: [ADR 0013](../adr/0013-documentation-host-login.md).

Unter `bioco.ch/dokumentation/` bleibt die Dokumentation mit der gewohnten Anmeldung immer lesbar, vor, während und nach der Umstellung. Die Website und ihre `.htaccess` ändern sich nicht.

## Was auf dem Server liegt

| Datei | Ort | Inhalt |
| --- | --- | --- |
| `index.php` | Verzeichnis von docs.bioco.ch | unverändert aus `wordpress/deploy/docs-host/` |
| `.htaccess` | Verzeichnis von docs.bioco.ch | aus `wordpress/deploy/docs-host/`. Einen Block, den cPanel für die PHP-Version einträgt, stehen lassen |
| `bioco-docs-wordpress.txt` | **eine Ebene darüber**, neben dem Verzeichnis | von Hand: nur der absolute Pfad zu WordPress, eine Zeile, sonst nichts |

Der Pfad ist das Verzeichnis mit `wp-load.php`. Die Textdatei lässt sich im Dateimanager des cPanel anlegen und ist über keine Adresse erreichbar. Fehlt sie oder steht etwas anderes darin, antwortet docs.bioco.ch mit 503. Ein Code-Release kopiert diese Dateien nicht: Ändert sich die Vorlage, neu kopieren.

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

   Dann prüfen, dass der Name **nur** in das eigene Verzeichnis führt. Die Caches von bioco.ch bleiben dabei eingeschaltet, denn ein Cache im Verzeichnis der Website antwortet, bevor WordPress den Namen abweisen kann:

   - Im cPanel unter «Domains» steht bei docs.bioco.ch das eigene Verzeichnis.
   - Die Startseite und eine weitere Seite auf bioco.ch zweimal abgemeldet öffnen, damit sie im Cache liegen. Dieselben Pfade mit dem Befehl oben für docs.bioco.ch abrufen, dazu ein Bild unter `/wp-content/uploads/` und `/wp-login.php`, jeweils mit `https` und mit `http` (`--resolve docs.bioco.ch:80:…`).
   - Erwartet ist jedes Mal 503 mit «Diese Adresse ist zurzeit geschlossen.» und ohne `X-LiteSpeed-Cache: hit`. Eine Weiterleitung des Hostings von `http` auf `https://docs.bioco.ch/` ist in Ordnung. Alles andere heisst: Der Name führt zur Website, nicht weitermachen.
3. **Einstellung:** `define('BIOCO_DOCS_HOST', 'docs.bioco.ch');` in `wp-config.php`, oberhalb von `wp-settings.php`. Dann `bioco-docs-wordpress.txt` anlegen. Unter `bioco.ch/dokumentation/` erscheint jetzt der Link «Auf docs.bioco.ch öffnen». Bis zum DNS-Wechsel führt er auf die alte Seite, Schritte 3 bis 5 deshalb am selben Tag.
4. **Ganze Prüfung vor dem DNS-Wechsel:** Auf dem eigenen Rechner in der Hosts-Datei `<IP-Adresse des Servers> docs.bioco.ch` eintragen und im Browser prüfen, ohne Zertifikatswarnung:

   | Schritt | Erwartet |
   | --- | --- |
   | Privates Fenster, `/seo/strategie/` | Anmeldung auf bioco.ch, danach die Seite «Strategie» |
   | Dabei die Entwicklerwerkzeuge offen, Reiter «Konsole» | Keine Meldung zu `Content-Security-Policy`. Siehe unten |
   | Zwei Seiten in zwei Tabs, dann anmelden | Beide Tabs landen auf ihrer Seite |
   | Seite mit Bild, Datei öffnen | Bild sichtbar, Datei öffnet |
   | Adresse der Datei in einem anderen Browser oder Browserprofil ohne Anmeldung | Anmeldung, keine Datei |
   | «Bearbeiten» | Editor auf bioco.ch |
   | «Abmelden» auf docs.bioco.ch, danach auf bioco.ch | Jedes Mal beide Seiten abgemeldet |
   | `/wp-login.php`, `/wp-json/`, `/bioco-docs-wordpress.txt`, `/wp-includes/css/dashicons.css` | 404 |
   | `http://docs.bioco.ch/` | Führt auf https. Kommt «Keine sichere Verbindung», meldet der Server HTTPS nicht an PHP: nicht umstellen |
   | `/robots.txt` | `Disallow: /` |

   Die Anmeldung schickt ein Formular von bioco.ch an docs.bioco.ch. Das muss mit den Headern erlaubt sein, die das Hosting wirklich sendet. Im Reiter «Netzwerk» bei `/dokumentation/konto/anmelden/` nachsehen, ob es einen Header `Content-Security-Policy` gibt:

   - Enthält er `form-action`, muss dort `https://docs.bioco.ch` stehen. Sonst blockiert der Browser das Formular, auch mit dem Knopf «Weiter»: nicht umstellen, zuerst den Header anpassen.
   - Verbietet er nur Skripte in der Seite, bleibt die Seite «Weiter zur Dokumentation» stehen. Der Knopf «Weiter» muss dann zur gewünschten Seite führen.

   Dieselbe Seite mit zwei Konten hintereinander aufrufen und abgemeldet nochmals: Kein Cache darf eine Seite ausliefern. Danach bioco.ch, Login und Formulare kurz gegenprüfen.
5. **DNS-Eintrag** wechseln und den Eintrag in der Hosts-Datei entfernen.
6. **Nach dem Wechsel** die Tabelle nochmals durchgehen, auch auf einem Gerät ohne Hosts-Eintrag, und die automatische Erneuerung des Zertifikats im cPanel prüfen.

## Zurück

1. `bioco-docs-wordpress.txt` entfernen oder umbenennen. docs.bioco.ch antwortet sofort mit 503, die Dokumentation bleibt unter `bioco.ch/dokumentation/` lesbar.
2. Die Zeile `BIOCO_DOCS_HOST` aus `wp-config.php` entfernen. Der Link verschwindet. Gespeicherte Seiten ändern sich nicht.
3. Den DNS-Eintrag auf den alten Wert stellen.
4. Verzeichnis und Domain geschlossen stehen lassen, bis die TTL abgelaufen ist. Bis dahin kommen noch Anfragen an, die sonst eine andere Site des Servers beantworten könnte.

Setzt ein Produktions-Release den Code auf einen Stand ohne docs.bioco.ch zurück, von Hand oder automatisch, antwortet die Adresse von selbst mit 503. Ist der neuere Code wieder installiert, öffnet sie wieder.
