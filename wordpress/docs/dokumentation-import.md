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
merges = { "<Commit>" = [1] } # nur wenn das Werkzeug danach fragt, siehe unten

[links]                       # Ziele, die nicht in dieser Zuordnung stehen
"regeln.md" = "regeln"
```

Führt ein Merge Seiten ohne gemeinsamen Ursprung zusammen, etwa weil zwei Zweige am gleichen Pfad
je eine eigene Seite angelegt haben, bricht das Werkzeug ab und nennt den Commit und seine Vorgänger.
`merges` legt dann fest, welche Vorgänger zu dieser Seite gehören: `[1]` nur der erste, `[1, 2]` beide.

Titel, Adresse, Bereich und Schlüssel haben höchstens 200 Zeichen. Symbolische Links liest das
Werkzeug nicht.

Seiten ohne Commit und Verzeichnisse ohne Git ergeben Seiten ohne Verlauf. So kommen auch neue
Anleitungen in die Dokumentation.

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
