# Von Staging nach Produktion

Code geht über [staging.bioco.ch](https://staging.bioco.ch) nach [bioco.ch](https://bioco.ch). Inhalte nicht: Texte, Bilder und Layouts werden direkt auf bioco.ch gepflegt. Ein Release kopiert keine Inhalte von Staging, und was du auf Staging änderst, erscheint nie auf bioco.ch ([ADR 0001](../adr/0001-wordpress-release-code-only-vs-seed-import.md)).

## Staging

Ein Push auf `wordpress`, also auch ein Merge, startet den [Workflow für Staging](../../.github/workflows/deploy-wordpress-staging.yml), wenn er eine Datei unter `wordpress/`, `tests/` oder `cms/content-seed/`, den Workflow selbst oder `.github/workflows/requirements-ci.txt` ändert.

- Befehl: [`scripts/release-wordpress-staging.sh`](../scripts/release-wordpress-staging.sh). Ohne `--apply` ist es ein Probelauf.
- Anleitung: [README](../README.md#deploy-to-staging), [Runbook](../RUNBOOK-SOFTACULOUS.md), [ADR 0009](../adr/0009-staging-package-lease.md).
- Der Release braucht den bisher akzeptierten Staging-Stand (`STAGING_ACCEPTED_BASELINE`). Diesen Wert führt heute niemand automatisch nach ([#320](https://github.com/gemuesegenossenschaft-bioco/bioco-web-project/issues/320)).

## Produktion

Produktion hat einen eigenen Befehl, [`scripts/release-wordpress-production.py`](../scripts/release-wordpress-production.py) ([ADR 0006](../adr/0006-production-code-promotion.md)). Ohne `--apply` ist es ein Probelauf. Er verlangt unter anderem einen erfolgreichen Staging-Release desselben Commits und eine private Review-Datei zum gemergten Pull Request.

Dazu gibt es den [Workflow `Promote WordPress production`](../../.github/workflows/deploy-wordpress-production.yml). Er ist noch nie gelaufen, und seine GitHub-Umgebung hat noch keine Secrets. Über GitHub lässt sich Produktion deshalb heute nicht aktualisieren ([#344](https://github.com/gemuesegenossenschaft-bioco/bioco-web-project/issues/344)).

## Während eines Releases nicht speichern

Beide Befehle vergleichen vor und nach dem Release einen Fingerabdruck der redaktionellen Daten. Speichert jemand in dieser Zeit Inhalte auf der betroffenen Seite, bricht der Release ab. Der neue Code kann dann schon installiert sein, der Release-Marker wird aber nicht gesetzt. Vor dem nächsten Versuch muss jemand den Stand prüfen.

## Geplant, noch nicht vorhanden

- [#340](https://github.com/gemuesegenossenschaft-bioco/bioco-web-project/issues/340): Staging und Produktion in WordPress kennzeichnen
- [#341](https://github.com/gemuesegenossenschaft-bioco/bioco-web-project/issues/341): Mails auf Staging abfangen
- [#343](https://github.com/gemuesegenossenschaft-bioco/bioco-web-project/issues/343): Produktion installiert das auf Staging geprüfte Paket
- [#344](https://github.com/gemuesegenossenschaft-bioco/bioco-web-project/issues/344): GitHub-Umgebung für Produktion einrichten
- [#345](https://github.com/gemuesegenossenschaft-bioco/bioco-web-project/issues/345): Nach jedem Staging-Release eine Freigabe anbieten
- [#346](https://github.com/gemuesegenossenschaft-bioco/bioco-web-project/issues/346): Stand der Seite im Dashboard anzeigen
- [#320](https://github.com/gemuesegenossenschaft-bioco/bioco-web-project/issues/320): Staging-Baseline automatisch nachführen
- [#349](https://github.com/gemuesegenossenschaft-bioco/bioco-web-project/issues/349): Abgebrochenes Produktions-Release automatisch zurücksetzen
- [#350](https://github.com/gemuesegenossenschaft-bioco/bioco-web-project/issues/350): Inhalte von bioco.ch auf Knopfdruck nach Staging kopieren
