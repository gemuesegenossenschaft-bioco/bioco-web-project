# Von Staging nach Produktion

Code geht über [staging.bioco.ch](https://staging.bioco.ch) nach [bioco.ch](https://bioco.ch). Inhalte nicht: Texte, Bilder und Layouts werden direkt auf bioco.ch gepflegt. Ein Release kopiert keine Inhalte von Staging, und was du auf Staging änderst, erscheint nie auf bioco.ch ([ADR 0001](../adr/0001-wordpress-release-code-only-vs-seed-import.md)).

## Staging

Ein Push auf `wordpress`, also auch ein Merge, startet den [Workflow für Staging](../../.github/workflows/deploy-wordpress-staging.yml), wenn er eine Datei unter `wordpress/`, `tests/` oder `cms/content-seed/`, den Workflow selbst oder `.github/workflows/requirements-ci.txt` ändert.

- Von Hand in GitHub: Der Workflow lässt sich auf dem Branch `wordpress` starten. Er installiert die Spitze des Branches und verlangt den akzeptierten Staging-Stand als vollständige Commit-ID und die GitHub-Run-ID eines erfolgreichen Paket-Laufs für genau diese Spitze.
- Lokal: [`scripts/release-wordpress-staging.sh`](../scripts/release-wordpress-staging.sh) mit `--commit` und `--expected-baseline`. Ohne `--package-run-id` baut der Befehl das Paket selbst. Ohne `--apply` ist es ein Probelauf.
- Anleitung: [README](../README.md#deploy-to-staging), [Runbook](../RUNBOOK-SOFTACULOUS.md), [ADR 0009](../adr/0009-staging-package-lease.md).
- Der automatische Release liest den akzeptierten Staging-Stand aus der GitHub-Variable `STAGING_ACCEPTED_BASELINE`. Sie muss nach jedem erfolgreichen Staging-Release von Hand nachgeführt werden ([#320](https://github.com/gemuesegenossenschaft-bioco/bioco-web-project/issues/320)).

## Produktion

Produktion hat einen eigenen Befehl, [`scripts/release-wordpress-production.py`](../scripts/release-wordpress-production.py) ([ADR 0006](../adr/0006-production-code-promotion.md)). Er verlangt `--commit`, `--expected-baseline` und mit `--review-evidence` eine private Review-Datei zum gemergten Pull Request, dazu einen erfolgreichen Staging-Release desselben Commits und mit `--package-run-id` die GitHub-Run-ID des Paket-Laufs. Enthält der akzeptierte Git-Stand geschützte Dokumente, braucht es zusätzlich `--containment-evidence`. Der Nachweis muss belegen, dass die öffentlichen Kopien auf dem Server entfernt wurden ([ADR 0008](../adr/0008-contained-document-baseline.md)). Ohne `--apply` ist es ein Probelauf.

- **Paket:** Produktion installiert das CI-Paket, das auf Staging lief. Der Befehl lädt es herunter, prüft es wie Staging und vergleicht die Prüfsumme mit dem Staging-Marker. Fehlt das Paket, ist es abgelaufen oder weicht die Prüfsumme ab, bricht er vor dem ersten Schreibzugriff ab. GitHub bewahrt Pakete 30 Tage auf.
- **Marker:** Nach dem Release stehen in WordPress unter anderem Commit, Zeitpunkt, Paket-Prüfsumme und Validierungs-ID.
- **Rollback:** `--rollback` stellt den akzeptierten Code aus Git wieder her. Dafür braucht es kein Paket, `--package-run-id` entfällt. Ein eigenes Plugin, das dieser Stand noch nicht enthält, wird dabei entfernt ([ADR 0011](../adr/0011-internal-documentation.md)). Auch hier schreibt erst `--apply`.

Dazu gibt es den [Workflow `Promote WordPress production`](../../.github/workflows/deploy-wordpress-production.yml). Er wird von Hand auf dem Branch `wordpress` gestartet und kann `--containment-evidence` nicht übergeben. Er ist noch nie gelaufen, und seine GitHub-Umgebung hat noch keine Secrets. Über GitHub lässt sich Produktion deshalb heute nicht aktualisieren ([#344](https://github.com/gemuesegenossenschaft-bioco/bioco-web-project/issues/344)).

## Stand der Seite in WordPress

Das Dashboard zeigt allen, die Seiten bearbeiten dürfen, die Kachel «Stand der Seite» mit Umgebung, Zeitpunkt, Commit, Prüfung und Smoke-Test («Kurztest der wichtigsten Seiten»). Sie liest den Marker des letzten erfolgreichen Releases oder Rollbacks. Was der Marker nicht belegt, heisst dort «unbekannt». Bricht ein Release ab, bleibt der Marker stehen. Die Kachel zeigt dann weiter den früheren Stand, auch wenn schon neuer Code installiert ist.

## Während eines Releases nicht speichern

Beide Befehle vergleichen vor und nach der Installation einen Fingerabdruck ausgewählter redaktioneller Daten. Erkennen sie eine Änderung, gilt der Release als gescheitert: Der bisherige Release-Marker bleibt stehen, der neue Code kann aber schon installiert sein. Vor dem nächsten Versuch muss jemand den Stand prüfen.

Der Vergleich erfasst nicht alle Daten und nicht den ganzen Ablauf. Eine Änderung kann also auch unbemerkt bleiben.

## Geplant, noch nicht vorhanden

- [#340](https://github.com/gemuesegenossenschaft-bioco/bioco-web-project/issues/340): Staging und Produktion in WordPress kennzeichnen
- [#341](https://github.com/gemuesegenossenschaft-bioco/bioco-web-project/issues/341): Mails auf Staging abfangen
- [#344](https://github.com/gemuesegenossenschaft-bioco/bioco-web-project/issues/344): GitHub-Umgebung für Produktion einrichten
- [#345](https://github.com/gemuesegenossenschaft-bioco/bioco-web-project/issues/345): Nach einem Staging-Release mit geändertem ausgeliefertem Code eine Freigabe anbieten
- [#320](https://github.com/gemuesegenossenschaft-bioco/bioco-web-project/issues/320): Staging-Baseline automatisch nachführen
- [#349](https://github.com/gemuesegenossenschaft-bioco/bioco-web-project/issues/349): Abgebrochenes Produktions-Release automatisch zurücksetzen
- [#350](https://github.com/gemuesegenossenschaft-bioco/bioco-web-project/issues/350): Inhalte von bioco.ch auf Knopfdruck nach Staging kopieren
