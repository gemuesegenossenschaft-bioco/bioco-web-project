# Converter for Media liefert die Bilder aus

Betrifft #300 und #233. Ersetzt die Plugin-Wahl aus [ADR 0005](0005-image-delivery.md).

## Entscheid

Das auf Produktion installierte Plugin «Converter for Media» (`webp-converter-for-media`) bleibt. Composer hält 6.7.7 exakt fest, die neueste stabile Version vom 30. Dezember 2026. Installiert ist auf Produktion und Staging weiterhin 6.7.0 (siehe [Plugin-Update](#plugin-update)). Einstellungen bleiben in der Admin-Oberfläche des Plugins, der eigene Code schreibt keine Bild-URLs im Theme um.

Regeln für den Betrieb:

- Ziel ist der Modus «per .htaccess»: Seiten enthalten die normale Upload-URL, Apache wählt anhand des `Accept`-Headers WebP oder Original.
- Produktion bleibt auf «Pass Thru», bis das Routing angepasst ist (siehe unten).
- `bioco-core/includes/image-delivery.php` hält im Modus «Pass Thru» die Kopfdaten und die Sitemap von Rank Math vom Plugin fern (siehe [Metadaten](#metadaten-im-modus-pass-thru)). In anderen Modi greift der Code nicht ein.
- Releases übertragen keine Plugins. Composer bestimmt nur, was ein Neuaufbau installiert. Eine neue Plugin-Version braucht deshalb zwei Schritte: Update auf dem Server und Anpassung in `wordpress/composer.json` samt Lockdatei.

## Warum Produktion «Pass Thru» braucht

Das Plugin legt seine Rewrite-Regeln in `wp-content/uploads/.htaccess` ab. Auf Produktion leitet das Root-Routing jeden Aufruf von `/wp-content/…` mit dem Flag `[END]` nach `/_bioco_wp/…`. `[END]` beendet die Rewrite-Verarbeitung, auch in tieferen Verzeichnissen. Die Regeln des Plugins laufen nie. Im Nachbau meldete das Plugin dazu `rewrites_not_executed`. Je nach Serverantwort auf seine Testdatei kann es auch `rewrites_not_working` sein.

Nachgestellt mit Apache 2.4.58, WordPress 7.2, Rank Math 1.0.285 und dem Plugin 6.7.0, gespeichert über das Admin-Formular:

| Layout | Modus | mit WebP-`Accept` | ohne |
| --- | --- | --- | --- |
| Staging (WordPress im Document Root) | .htaccess | WebP | JPEG |
| Produktion, heutiges Routing | .htaccess | JPEG | JPEG |
| Produktion, angepasstes Routing und zwei Experten-Einstellungen | .htaccess | WebP | JPEG |

Der Labortest lief nicht auf dem Hosting (lsapi). Der Nachweis auf Staging steht aus. `tests/test_wordpress_editor_routing_http.py` hält die ersten beiden Zeilen fest.

## Metadaten im Modus «Pass Thru»

«Pass Thru» ersetzt alle Upload-URLs im fertigen HTML, also nach jedem Rank-Math-Filter. Darum enthielten `og:image`, `twitter:image`, JSON-LD und Sitemap Pass-Thru-Adressen. Das Plugin hat keinen Filter, der einen Teil einer Seite ausnimmt.

Der Code greift deshalb vor dem Plugin ein und sucht keine URLs:

- **Kopfdaten:** Die Ausgabe von `rank_math/head` wird beiseitegelegt. Im HTML steht an ihrer Stelle eine Marke, bis das Plugin fertig ist. Ein Ausgabepuffer, der den des Plugins umschliesst, setzt danach das unveränderte Original ein.
- **Sitemap:** Sobald Rank Math eine Sitemap ausgibt, liefert der Plugin-Filter `webpc_dir_name` kein Verzeichnis. Das Plugin gibt die Sitemap dann unverändert aus.

Metadaten, die nicht über `rank_math/head` laufen, schreibt das Plugin weiterhin um. Eine Pass-Thru-Adresse, die schon im Seiteninhalt gespeichert ist, korrigiert der Code nicht. Ein solches Bild steht im Inhalt von `/mitmachen`; dort das Bild neu auswählen.

## Umstellung auf Staging

Voraussetzung: kein laufender Staging-Release.

1. Zustand sichern: `wp option get webpc_settings --format=json` in eine private Datei schreiben, dazu Kopien von `wp-content/.htaccess`, `wp-content/uploads/.htaccess` und `wp-content/uploads-webpc/.htaccess`.
2. *Einstellungen → Converter for Media → Erweiterte Einstellungen* öffnen.
3. *Liste unterstützter Dateierweiterungen*: `.webp` abwählen. «Pass Thru» liefert sonst für hochgeladene WebP-Dateien eine leere Antwort.
4. *Lademodus für Bilder*: «per .htaccess» wählen, *Änderungen speichern*.
5. Das Plugin darf keinen Fehler `rewrites_not_executed` oder `rewrites_not_working` anzeigen.
6. Prüfen:

   ```sh
   U=https://staging.bioco.ch/wp-content/uploads/2026/08/gemeinsamsolidarischfrisch.1600x0.jpg
   curl -s -o /dev/null -H 'Accept: image/webp,*/*' -w '%{http_code} %{content_type}\n' "$U"  # 200 image/webp
   curl -s -o /dev/null -H 'Accept: */*' -w '%{http_code} %{content_type}\n' "$U"             # 200 image/jpeg
   curl -fsS -o /tmp/start.html -w '%{http_code} %{content_type}\n' https://staging.bioco.ch/   # 200 text/html
   grep -c '<img' /tmp/start.html                                                              # grösser als 0
   grep -c webpc-passthru /tmp/start.html                                                      # 0
   ```

Einstellungen über die Admin-Oberfläche speichern, nicht über WP-CLI: Das Plugin leitet die Pfade der Regeln aus dem Document Root der Webanfrage ab.

## Umstellung auf Produktion

Erst nach dem Nachweis auf Staging und dem separaten Routing-Change. Die Reihenfolge ist zwingend.

1. Zustand sichern wie auf Staging, zusätzlich die Root-`.htaccess`.
2. Routing-Change: In `generate-production-routing.py` vor der allgemeinen `wp-content`-Regel `RewriteRule ^(wp-content/uploads/.+\.(?:jpe?g|png|gif))$ /_bioco_wp/$1 [NC,L]` ergänzen, prüfen und ausrollen. Für sich allein ändert das die Auslieferung nicht. Die Regel deckt alle Quellformate des Plugins ausser `.webp` ab, also auch `.gif`, falls es später aktiviert wird.
3. `/wp-admin/options-general.php?page=webpc_admin_page&action=expert` öffnen. Der Reiter *Experten-Einstellungen* erscheint nur über diese Adresse. `htaccess_rewrite_root` auf `ABSPATH` und `htaccess_rewrite_output` auf `/` setzen, *Änderungen speichern*. Ohne diese Werte zeigen die Regeln auf Serverpfade statt auf URLs.
4. *Erweiterte Einstellungen*: `.webp` abwählen, Lademodus «per .htaccess», *Änderungen speichern*.
5. Prüfen wie auf Staging, mit `https://bioco.ch`. Zusätzlich muss `/_bioco_wp/wp-content/uploads/…` weiterhin 403 liefern.

## Rollback

1. *Erweiterte Einstellungen → Lademodus für Bilder*: «Pass Thru» wählen, *Änderungen speichern*.
2. Das Plugin legt `wp-content/webpc-passthru.php` neu an. Die Datei braucht die Rechte `644`. Mit `664` verweigert lsapi die Ausführung, und alle Bilder liefern 404.
3. Eine Seite mit Bildern neu laden und ein Bild prüfen.
4. Falls nötig, die Experten-Werte leeren und die gesicherte Root-`.htaccess` zurückspielen.

Originale bleiben bei jedem Schritt unverändert. Die WebP-Kopien liegen getrennt in `wp-content/uploads-webpc/`.

## Plugin-Update

6.7.0 enthält Sicherheitslücken, die 6.7.3 und 6.7.6 schliessen (CVE-2026-135006, CVE-2026-159877, CVE-2026-159878). Das Update auf 6.7.7 ist ein eigener Schritt und braucht die Freigabe der Projektleitung. Zuerst auf Staging, dann auf Produktion, nie während eines Releases: Der Release bricht ab, wenn sich eine Plugin-Version ändert.

1. Datenbank, `wp-content/plugins/webp-converter-for-media` und `wp-content/uploads-webpc` sichern, dazu `wp option get webpc_settings --format=json`.
2. Update:

   ```sh
   wp plugin update webp-converter-for-media --version=6.7.7
   ```

   Alternativ in der Admin-Oberfläche unter *Plugins*. Dort wird die neueste Version installiert; weicht sie von 6.7.7 ab, Composer nachziehen.
3. *Einstellungen → Converter for Media* einmal öffnen. Das Plugin erneuert dabei die Dateien des gewählten Lademodus. Es darf keinen Fehler anzeigen.
4. Auslieferung je nach Lademodus prüfen:
   - «Pass Thru»: `stat -c %a wp-content/webpc-passthru.php` muss `644` ergeben, sonst `chmod 644` ausführen. Danach muss ein Bild der Startseite über seine Pass-Thru-URL laden.
   - «per .htaccess»: Die Datei `webpc-passthru.php` fehlt, das ist richtig. Dieselbe Upload-URL liefert mit `Accept: image/webp,*/*` den Typ `image/webp` und mit `Accept: */*` das Original.
5. Ein Testbild hochladen und `og:image` der Startseite prüfen: Es muss die normale Upload-URL enthalten.

Ab 6.7.3 wandelt das Plugin Bilder in Verzeichnissen mit einer Sperre per `.htaccess` nicht mehr um und löscht deren alte WebP-Kopien. Originale bleiben erhalten.

Rollback: `wp plugin install webp-converter-for-media --version=6.7.0 --force`, danach die Schritte 3 bis 5. Der Wechsel selbst ändert weder Einstellungen noch vorhandene WebP-Kopien. Kopien, die das Plugin seit dem Update gelöscht hat, bringt er nicht zurück. Dafür braucht es eine Sicherung von `wp-content/uploads-webpc` oder eine neue Massenoptimierung. Der Rollback bringt die Sicherheitslücken zurück und ist nur eine Übergangslösung.

Der Pass-Thru-Code ist in 6.7.0 und 6.7.7 identisch. `image-delivery.php` lief im Nachbau mit beiden Versionen.

## Bilder hochladen

Fotos normal als JPEG oder PNG in die Mediathek laden. Das Plugin legt die WebP-Kopien selbst an und behält das Original. Schlägt die Umwandlung fehl, zeigt die Website das Original. Wiederholen lässt sie sich unter *Einstellungen → Converter for Media* mit *Starte die Massenoptimierung*.

## Offen

- Plugin-Update auf Staging und Produktion, siehe oben.
- Budgets pro Bildverwendung, kontrollierte Verarbeitung des Bestands und Qualitätsprüfung bleiben in #233.
- `bioco_image_delivery_use_core_responsive_sizes()` greift nur mit «Modern Image Formats» und bleibt vorerst ohne Wirkung.
