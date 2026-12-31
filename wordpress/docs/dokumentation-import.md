# Dokumentation importieren

Übernimmt Markdown-Seiten in die Dokumentation unter `/dokumentation/`, mit Git-Verlauf oder
ohne. Entscheide und Grenzen: [ADR 0012](../adr/0012-documentation-import.md).

Texte, Zuordnung und Paket gehören nicht in dieses öffentliche Repository.

## 1. Paket bauen

Einmalig in einer Python-Umgebung: `pip install Markdown pymdown-extensions`

```bash
python3 wordpress/scripts/build-docs-bundle.py \
  --source <Verzeichnis der Quelle> --mapping <Zuordnung.toml> --output <Paket.json>
```

Das Werkzeug schreibt nur das Paket. Es nennt Links ohne Ziel, Bilder, nicht zugeordnete Seiten
und frühere Seiten, die in keinem Verlauf vorkommen.

Die Zuordnung:

```toml
source = "anleitungen"        # Name der Quelle, danach nicht mehr ändern
docs_dir = "docs"             # Verzeichnis der Seiten in der Quelle
site_url = "https://docs.example.org/"  # freiwillig: volle Links dorthin führen zur neuen Seite

[[pages]]
key = "giessplan"             # Identität der Seite, nach dem ersten Import nie mehr ändern
path = "garten/giessplan.md"  # heutiger Pfad, darf sich ändern
title = "Giessplan"
slug = "giessplan"            # Adresse /dokumentation/giessplan/
section = "Garten"
order = 10                    # ab hier freiwillig
archived = "2026-12-30"
successor = "giessplan-neu"   # Adresse der Nachfolgeseite
former = "plan.md"            # früherer Pfad, falls Git die Umbenennung nicht erkennt
old_paths = ["/giessen/"]     # weitere alte Adressen

[links]                       # Ziele, die nicht in dieser Zuordnung stehen
"regeln.md" = "regeln"
```

Der Git-Verlauf muss linear sein. Enthält er einen Merge-Commit, bricht das Werkzeug ab und nennt
ihn. Auch unvollständige Klone (shallow) und ersetzte Commits lehnt es ab.

Titel, Adresse, Bereich und Schlüssel haben höchstens 200 Zeichen. Symbolische Links liest das
Werkzeug nicht.

`--source` ist das oberste Verzeichnis des Klons. Kann Git ihn nicht öffnen, bricht das Werkzeug mit
der Meldung von Git ab. Es liest nur, was committet ist: Bei geänderten, neuen oder gelöschten Dateien
ohne Commit und bei Submodulen bricht es ab. Ignorierte Dateien zählen nicht, ausser als Seite der Zuordnung.

Neue Anleitungen aus einem Ordner ohne Git kommen mit `--without-history` in die Dokumentation, ohne
frühere Fassungen.

Unterstützt sind Überschriften, Listen, Checklisten, Tabellen, Codeblöcke, Zitate, Trennlinien,
Hinweisboxen (`!!! warning "Titel"`), Register (`=== "Titel"`) und relative Links. HTML im
Markdown erscheint als Text, ausser `<br>`. Die erste Überschrift wird zum Titel der Fassung.

## 2. Importieren

**Im Browser:** als Administrator «Dokumentation > Import» öffnen, Paket wählen, Vorschau prüfen,
dann importieren. Nach dem Import wird das Paket entfernt, ohne Import nach rund einer Stunde.
Erlaubt sind 200 Seiten und 10 MB, oder weniger, wenn der Server eine kleinere Grenze hat. Wer während des Imports speichert, wartet kurz.

**Mit WP-CLI:** zuerst ohne `--apply` für die Vorschau. Die Datei ausserhalb des
Web-Verzeichnisses ablegen und danach löschen.

```bash
wp bioco docs-import <Paket.json>
wp bioco docs-import <Paket.json> --apply --user=<Administrator>
```

| Aktion | Bedeutung |
|---|---|
| Neu | Die Seite wird mit allen Fassungen angelegt. |
| Aktualisieren | Neue Fassungen oder geänderte Angaben kommen dazu. |
| Unverändert | Nichts zu tun. |
| Konflikt | Die Seite bleibt, wie sie ist. Der Grund steht daneben. |

Nach einem Abbruch dasselbe Paket nochmals importieren. Begonnene Seiten werden abgeschlossen.
