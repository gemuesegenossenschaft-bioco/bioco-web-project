# Dokumentation unter docs.bioco.ch

Für die Umstellung ([#361](https://github.com/gemuesegenossenschaft-bioco/bioco-web-project/issues/361)). Entscheide und Grenzen: [ADR 0013](../adr/0013-documentation-host-login.md).

Ohne die Einstellung `BIOCO_DOCS_HOST` liegt die Dokumentation unter `/dokumentation/`. So ist es auf Staging.

## Vorher prüfen

- Der Code ist in Produktion, Inhalte und Dateien sind übernommen und unter `/dokumentation/` geprüft. Dort leiten auch die alten Adressen schon weiter, zum Beispiel `/dokumentation/seo/strategie/`.
- `WP_HOME` und `WP_SITEURL` sind feste Werte und hängen nicht vom aufgerufenen Host ab. `COOKIE_DOMAIN` ist nicht gesetzt.
- Alter DNS-Wert und TTL sind notiert, die TTL ist gesenkt.

## Reihenfolge

1. **Domain:** docs.bioco.ch im cPanel anlegen, mit demselben Webverzeichnis und derselben PHP-Version wie bioco.ch. Der DNS-Eintrag bleibt vorerst.
2. **Zertifikat:** Es muss vor dem DNS-Wechsel installiert sein. Die automatische Ausstellung prüft in der Regel über HTTP und klappt erst danach. Vorher geht es mit einer Prüfung über einen TXT-Eintrag beim DNS-Anbieter.
3. **Host-Regel:** Den Block erzeugen und in der `.htaccess` des Webverzeichnisses direkt nach `RewriteEngine On` einfügen, vor alle anderen Regeln. Vorher eine Kopie der Datei anlegen.

   ```sh
   python3 wordpress/scripts/generate-production-routing.py --docs-host docs.bioco.ch --docs-host-only
   ```

   `--docs-front` nennt die `index.php` von WordPress aus Sicht des Webverzeichnisses. Vorgabe ist die Aufteilung von Produktion.
4. **Einstellung:** `define('BIOCO_DOCS_HOST', 'docs.bioco.ch');` in `wp-config.php`, oberhalb von `wp-settings.php`. Ab jetzt leitet `bioco.ch/dokumentation/` auf docs.bioco.ch, also bis zum DNS-Wechsel auf die alte Seite. Schritte 4 bis 6 deshalb direkt nacheinander.
5. **Prüfen vor dem DNS-Wechsel**, mit `curl --resolve docs.bioco.ch:443:<IP-Adresse des Servers>`:

   | Adresse | Erwartet ohne Anmeldung |
   | --- | --- |
   | `/` und `/seo/strategie/` | 302 nach `https://bioco.ch/dokumentation/konto/anmelden/` |
   | `/wp-login.php`, `/wp-json/`, `/wp-includes/css/dashicons.css`, `/wp-admin/load-styles.php` | 404 |
   | `/robots.txt` | `Disallow: /` |

   Die beiden letzten Adressen der zweiten Zeile zeigen, ob die Host-Regel wirkt. bioco.ch, Login und Formulare kurz gegenprüfen.
6. **DNS-Eintrag** wechseln.
7. **Prüfen im Browser:** Anmelden, alte Adresse mit und ohne Schrägstrich, Bild, Bearbeiten, Abmelden auf beiden Seiten, privates Fenster.

## Zurück

- DNS-Eintrag zurückstellen und die Zeile in `wp-config.php` entfernen. Die Dokumentation liegt sofort wieder unter `/dokumentation/`. Gespeicherte Seiten ändern sich dabei nicht.
- Danach den Block der Host-Regel und die Domain entfernen, nicht vorher: Ohne die Einstellung zeigt docs.bioco.ch die Website.
