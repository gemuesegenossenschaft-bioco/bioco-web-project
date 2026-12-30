# bioco.ch Webprojekt

Website der Gemüsegenossenschaft biocò. Solidarische Landwirtschaft in der Region Baden, Brugg und Gebenstorf.

Die Website läuft mit WordPress und Divi 5. Dieses Repository enthält den eigenen Code, die Startinhalte, die Tests und die Release-Skripte. WordPress selbst, Divi, weitere Plugins, die Datenbank und hochgeladene Medien liegen auf dem Server.

| Umgebung | Adresse |
| --- | --- |
| Produktion | https://bioco.ch |
| Staging | https://staging.bioco.ch |
| Anmeldung | https://bioco.ch/wp-admin/ |

## Verzeichnisse

| Pfad | Inhalt |
| --- | --- |
| `wordpress/web/app/mu-plugins/` | Eigene Plugins: Blöcke, Inhaltstypen, Formulare, Import |
| `wordpress/web/app/themes/bioco-divi/` | Aktives Child-Theme für Divi |
| `wordpress/web/app/themes/bioco/` | Block-Theme als Rückfalloption |
| `wordpress/content-seed/` | Startinhalte für den ausdrücklichen Import |
| `cms/content-seed/` | Identische Kopie der Startinhalte, von Release und Tests geprüft |
| `wordpress/scripts/` | Release-, Prüf- und Generator-Skripte |
| `wordpress/adr/` | Architekturentscheide |
| `tests/` | Automatisierte Tests |
| `skills/` | Arbeitsanleitungen für Coding-Agents |

## Inhalte bearbeiten

Texte, Bilder und Layouts werden in WordPress und Divi bearbeitet. Ein normales Code-Release überschreibt keine redaktionellen Inhalte. Der Import der Startinhalte ist ein eigener Vorgang.

## Entwicklung und Tests

Pull Requests gehen auf den Branch `wordpress`. Die vollständige Testsuite braucht Python 3.12, PHP 8.2 mit `ext-dom`, Node.js 22, Chromium für Playwright und Apache:

```bash
python3 -m pip install --require-hashes -r .github/workflows/requirements-ci.txt
python3 -m playwright install chromium
python3 -m pytest tests -q
```

Einrichtung und Architektur: [wordpress/README.md](wordpress/README.md). Testübersicht: [tests/README.md](tests/README.md). Prüfungen vor dem Merge: [wordpress/docs/pr-merge-gate.md](wordpress/docs/pr-merge-gate.md).

## Releases

- Staging: `wordpress/scripts/release-wordpress-staging.sh`, beschrieben im [Runbook](wordpress/RUNBOOK-SOFTACULOUS.md). Ohne `--apply` ist es ein Probelauf.
- Produktion: Workflow `Promote WordPress production`, beschrieben in [ADR 0006](wordpress/adr/0006-production-code-promotion.md).

Zugangsdaten gehören nicht in dieses öffentliche Repository.

## Früheres System

Bis zum 9. Oktober 2026 lief die Website mit Next.js und ProcessWire. Der letzte Commit mit diesem Code ist `7751d55817c9d02d76a0d0a32ddc6add9c77c832`. So lässt er sich in einem separaten Verzeichnis wiederherstellen:

```bash
git worktree add --detach ../bioco-altsystem 7751d55817c9d02d76a0d0a32ddc6add9c77c832
```

Für den Betrieb braucht es zusätzlich Datenbank, Medien und Zugangsdaten. Sie sind nicht Teil dieser Anleitung.
