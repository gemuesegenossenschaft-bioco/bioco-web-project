# Von Staging nach Produktion

Code geht über [staging.bioco.ch](https://staging.bioco.ch) nach [bioco.ch](https://bioco.ch). Inhalte nicht: Texte, Bilder und Layouts werden direkt auf bioco.ch gepflegt. Ein Release kopiert keine Inhalte von Staging, und was du auf Staging änderst, erscheint nie auf bioco.ch ([ADR 0001](../adr/0001-wordpress-release-code-only-vs-seed-import.md)).

## Staging

Ein Push auf `wordpress`, also auch ein Merge, startet den [Workflow für Staging](../../.github/workflows/deploy-wordpress-staging.yml), wenn er eine Datei unter `wordpress/`, `tests/` oder `cms/content-seed/`, den Workflow selbst oder `.github/workflows/requirements-ci.txt` ändert.

- Von Hand in GitHub: Der Workflow lässt sich auf dem Branch `wordpress` starten. Er installiert die Spitze des Branches und verlangt den akzeptierten Staging-Stand als vollständige Commit-ID und die GitHub-Run-ID eines erfolgreichen Paket-Laufs für genau diese Spitze.
- Lokal: [`scripts/release-wordpress-staging.sh`](../scripts/release-wordpress-staging.sh) mit `--commit` und `--expected-baseline`. Ohne `--package-run-id` baut der Befehl das Paket selbst. Ohne `--apply` ist es ein Probelauf.
- Anleitung: [README](../README.md#deploy-to-staging), [Runbook](../RUNBOOK-SOFTACULOUS.md), [ADR 0009](../adr/0009-staging-package-lease.md).
- Der automatische Release liest den akzeptierten Staging-Stand aus der GitHub-Variable `STAGING_ACCEPTED_BASELINE`. Sie muss nach jedem erfolgreichen Staging-Release von Hand nachgeführt werden ([#320](https://github.com/gemuesegenossenschaft-bioco/bioco-web-project/issues/320)).

### Wenn der Schritt `cache-flush` scheitert

Der Schritt leert den WordPress-Cache und ruft danach über HTTP eine kurzlebige Sonde auf, die den OPcache des Webservers für den eigenen Code erneuert. Scheitert der Aufruf, steht im Log `http-status` und mit `response` die Art der Antwort:

| `response` | Bedeutung |
| --- | --- |
| `empty`, `html`, `not-json` | Leere Antwort, HTML-Seite oder anderer Text statt JSON |
| `ok-missing`, `invalidated-missing` | JSON, aber ohne `ok: true` oder ohne Anzahl der erneuerten Dateien |
| `probe-json` | Gültige Antwort der Sonde, aber nicht mit Status 200 |
| `timeout` | Keine vollständige Antwort innert 30 Sekunden |
| `transport-error` | Verbindung gescheitert, mit dem Exit-Code von curl |

Hat der Server geantwortet, folgt die Herkunft der Antwort: bei HTML der Seitentitel (`title=none`, wenn in den ersten 64 KiB keiner im Kopf der Seite steht), dazu die Header `server`, `content-type`, `x-litespeed-cache` und `x-litespeed-cache-control`, soweit vorhanden. Die Werte stammen aus der Antwort, sind gekürzt und entschärft. So lässt sich zum Beispiel eine Bot-Prüfung des Hostings erkennen.

Token, Pfad der Sonde, Cookies und der übrige Inhalt der Antwort stehen nie im Log. Eine Grenze bleibt: Wiederholt die Antwort einen Cookie-Wert mit weniger als 4 Zeichen im Titel oder in einem dieser Header, wird er nicht ersetzt.

Nach einem Fehler, der von selbst vergehen kann, folgt nach 10 Sekunden genau ein neuer Versuch mit neuer Sonde und neuem Token. Dazu zählen Zeitüberschreitung, Verbindungsabbruch, Status 5xx und eine unbrauchbare Antwort mit Status 200. Umleitungen, Status 4xx und Zertifikatsfehler brechen sofort ab. Dasselbe gilt, wenn sich eine Sonde nicht nachweislich entfernen lässt.

Bricht der Schritt ab, ist Staging in diesem Zustand:

- Der neue Code ist schon installiert. Der Webserver kann noch alten Bytecode ausführen.
- Das Datenbank-Backup dieses Laufs liegt auf dem Server. Inhalte werden nicht zurückgesetzt.
- Der Schritt `editor-routing-guard` kann `.htaccess` schon geändert haben. Dann liegt die vorherige Fassung neben dem Datenbank-Backup, mit der Endung `.sql.htaccess`.
- Wurde der Lauf hart beendet, zum Beispiel nach verlorener Sperre, kann eine Sonde liegen bleiben. Ihr Token läuft nach 5 Minuten ab. Ein späterer Lauf, der `cache-flush` erreicht, löscht vor dem eigenen Aufruf alle Sonden, die älter als 5 Minuten sind. Jüngere lässt er liegen, denn sie können zu einem laufenden Release gehören.
- Der Release-Marker nennt weiterhin den bisherigen Stand. `wp bioco verify --runtime` und der Smoke-Test sind nicht gelaufen.

Der nächste Lauf vergleicht Marker und installierte Dateien mit dem akzeptierten Stand:

- Hat der Release keinen ausgelieferten Code geändert (`"owned_changed": []` im Log), stimmen die Dateien noch überein. Dann genügt es, den Release desselben Commits zu wiederholen; er durchläuft alle Schritte neu. So war es bei den drei Abbrüchen vom 30. und 31. Dezember 2026.
- Hat er ausgelieferten Code geändert, bricht jeder weitere Lauf vor der Installation ab: `Staging marker or installed bytes differ from the accepted baseline.` Ist der neue Code vollständig installiert, lässt sich der Release [fortsetzen](#einen-abgebrochenen-staging-release-fortsetzen).

### Einen abgebrochenen Staging-Release fortsetzen

`--resume-installed` nennt den Commit, dessen Code nach dem Abbruch vollständig installiert ist. Danach läuft der ganze Release der aktuellen Spitze von `wordpress`, mit allen Schritten und Prüfungen. Die Spitze darf derselbe oder ein neuerer Commit sein.

Lokal, zuerst als Probelauf:

```bash
wordpress/scripts/release-wordpress-staging.sh \
  --commit=<SPITZE-VON-WORDPRESS> \
  --expected-baseline=<COMMIT-IM-STAGING-MARKER> \
  --package-run-id=<PAKET-LAUF-DER-SPITZE> \
  --resume-installed=<INSTALLIERTER-COMMIT>
```

Das ist der Probelauf, er schreibt nichts. Mit angehängtem `--apply` führt derselbe Befehl den Release aus.

Oder in GitHub. Dieser Aufruf schreibt sofort, einen Probelauf gibt es dort nicht:

```bash
gh workflow run deploy-wordpress-staging.yml --ref wordpress \
  -f expected_baseline=<COMMIT-IM-STAGING-MARKER> \
  -f package_run_id=<PAKET-LAUF-DER-SPITZE> \
  -f resume_installed=<INSTALLIERTER-COMMIT>
```

Alle Commits als vollständige ID angeben. Der Befehl bricht vor dem ersten Schreibzugriff ab, wenn eine Bedingung nicht stimmt:

| Meldung | Bedeutung |
| --- | --- |
| `The commit to resume must come after the accepted baseline …` | Der Commit liegt nicht zwischen akzeptiertem Stand und Spitze |
| `Cannot resume: the staging marker does not name the accepted baseline.` | Der Marker nennt einen anderen Stand, zum Beispiel weil ein Release inzwischen gelungen ist |
| `Installed staging code is not exactly the commit to resume …` | Der Code ist nur teilweise installiert oder unbekannt |
| `No receipt of an unsuccessful staging attempt …` | Kein privater Beleg auf dem Server zeigt einen passenden gescheiterten Versuch |

Bei den letzten beiden Meldungen muss jemand den Stand prüfen. Einen Befehl, der auf Staging den bisherigen Code wiederherstellt, gibt es noch nicht ([#284](https://github.com/gemuesegenossenschaft-bioco/bioco-web-project/issues/284)).

Der Marker wird erst geschrieben, wenn alle Prüfungen bestanden sind; als vorheriger Stand steht darin weiterhin der akzeptierte. Scheitert der Lauf vorher, ist eine weitere Fortsetzung möglich. Scheitert nur noch der Abschlussbeleg, nennt der Marker schon den neuen Commit und es gibt nichts fortzusetzen: Dann denselben Commit mit unveränderter `--expected-baseline` ohne `--resume-installed` nochmals starten; der Lauf prüft den installierten Stand, ohne neu zu installieren. War die Spitze neuer und ist ihr Code schon installiert, nennt `--resume-installed` dann diesen neueren Commit. Der Push-Lauf setzt nie von selbst fort. Redaktionelle Inhalte bleiben unberührt; in der Datenbank schreibt die Fortsetzung nur den Release-Marker.

## Produktion

Produktion hat einen eigenen Befehl, [`scripts/release-wordpress-production.py`](../scripts/release-wordpress-production.py) ([ADR 0006](../adr/0006-production-code-promotion.md)). Er verlangt `--commit`, `--expected-baseline` und mit `--review-evidence` eine private Review-Datei zum gemergten Pull Request, dazu einen erfolgreichen Staging-Release desselben Commits und mit `--package-run-id` die GitHub-Run-ID des Paket-Laufs. Enthält der akzeptierte Git-Stand geschützte Dokumente, braucht es zusätzlich `--containment-evidence`. Der Nachweis muss belegen, dass die öffentlichen Kopien auf dem Server entfernt wurden ([ADR 0008](../adr/0008-contained-document-baseline.md)). Ohne `--apply` ist es ein Probelauf.

- **Paket:** Produktion installiert das CI-Paket, das auf Staging lief. Der Befehl lädt es herunter, prüft es wie Staging und vergleicht die Prüfsumme mit dem Staging-Marker. Fehlt das Paket, ist es abgelaufen oder weicht die Prüfsumme ab, bricht er vor dem ersten Schreibzugriff ab. GitHub bewahrt Pakete 30 Tage auf.
- **Marker:** Nach dem Release stehen in WordPress unter anderem Commit, Zeitpunkt, Paket-Prüfsumme und Validierungs-ID.
- **Automatischer Rollback:** Scheitert der Release, nachdem die Installation begonnen hat, stellt derselbe Lauf den vorherigen Code wieder her ([Einzelheiten](#wenn-ein-produktions-release-scheitert)). Die Freigabe eines Releases schliesst diesen Rollback auf die gezeigte Baseline ein. Die Vorschau nennt sie als `automatic_rollback_to`.
- **Rollback von Hand:** Er braucht eine eigene Freigabe. `--rollback` stellt den akzeptierten Code aus Git wieder her. Dafür braucht es kein Paket, `--package-run-id` entfällt. Ein eigenes Plugin, das dieser Stand noch nicht enthält, wird dabei entfernt ([ADR 0011](../adr/0011-internal-documentation.md)). Auch hier schreibt erst `--apply`.

Dazu gibt es den [Workflow `Promote WordPress production`](../../.github/workflows/deploy-wordpress-production.yml). Er wird von Hand auf dem Branch `wordpress` gestartet und kann `--containment-evidence` nicht übergeben. Er ist noch nie gelaufen, und seine GitHub-Umgebung hat noch keine Secrets. Über GitHub lässt sich Produktion deshalb heute nicht aktualisieren ([#344](https://github.com/gemuesegenossenschaft-bioco/bioco-web-project/issues/344)).

## Stand der Seite in WordPress

Staging ist auf der Login-Seite, in der Admin-Leiste und im Divi-Builder gekennzeichnet ([#340](https://github.com/gemuesegenossenschaft-bioco/bioco-web-project/issues/340)). Auf bioco.ch erscheinen Kennzeichnung und Kachel erst nach dem nächsten Produktions-Release.

Das Dashboard zeigt allen, die Seiten bearbeiten dürfen, die Kachel «Stand der Seite» mit Umgebung, Zeitpunkt, Commit, Prüfung und Smoke-Test («Kurztest der wichtigsten Seiten»). Sie liest den Marker des letzten erfolgreichen Releases oder Rollbacks. Was der Marker nicht belegt, heisst dort «unbekannt». Bricht ein Release ab, bevor er den Marker aktualisiert, bleibt der frühere Marker stehen. Die Kachel zeigt dann weiter den früheren Stand, auch wenn schon neuer Code installiert ist.

## Während eines Releases nicht speichern

Beide Befehle vergleichen vor und nach der Installation einen Fingerabdruck ausgewählter redaktioneller Daten. Erkennen sie eine Änderung, gilt der Release als gescheitert. Die gespeicherte Änderung bleibt erhalten.

- **Produktion:** Der Lauf stellt den vorherigen Code wieder her. Wer auch während des Rollbacks speichert, hält ihn nicht auf.
- **Kurz vor dem Ende:** Wer in Produktion zwischen dem letzten Vergleich und dem Schreiben des Markers speichert, löst keinen Rollback aus. Das ist gewollt: Die Änderung bleibt erhalten, und der neue Code ist geprüft.
- **Staging:** Der bisherige Release-Marker bleibt stehen, der neue Code kann aber schon installiert sein. Vor dem nächsten Versuch muss jemand den Stand prüfen.

Der Vergleich erfasst nicht alle Daten und nicht den ganzen Ablauf. Eine Änderung kann also auch unbemerkt bleiben.

## Wenn ein Produktions-Release scheitert

Der Lauf endet immer rot, auch nach einem gelungenen Rollback. Die letzten Zeilen nennen den Fehler, das Ergebnis des Rollbacks, den installierten Code, den Release-Marker und den nächsten Schritt.

- **Rollback abgeschlossen:** Der vorherige Code läuft wieder. Cache, Laufzeitprüfung und Smoke-Test sind bestanden. Der Marker nennt wieder den vorherigen Commit, dazu in `rolled_back_from` den gescheiterten und in `timestamp` den Zeitpunkt. Von diesem Stand aus ist ein neuer Release möglich.
- **Rollback gescheitert:** bioco.ch sofort prüfen. Scheiterte nur eine Prüfung, holt `--rollback --apply` mit eigener Freigabe Cache, Laufzeitprüfung und Smoke-Test nach. Installierten Code und Marker nennt die Meldung. Stimmt der Code nicht, braucht es einen Rollback von Hand mit eigener Freigabe.
- **Sperre verloren:** Der Lauf schreibt nichts mehr und meldet nur den Stand. Zuerst klären, ob ein anderer Release läuft. Eine unterbrochene Übertragung kann auf dem Server noch eine Datei fertig schreiben. Der nächste Lauf vergleicht darum zuerst alle installierten Dateien.
- **Fremde Dateien im eigenen Code:** Der Lauf löscht sie nicht. Der Rollback scheitert und nennt sie. Zuerst klären, woher sie stammen, und sie ausserhalb des eigenen Codes beiseitelegen ([ADR 0011](../adr/0011-internal-documentation.md#release)). Erst danach mit eigener Freigabe von Hand zurücksetzen. Nur Reste einer abgebrochenen Übertragung eigener Dateien räumt er selbst weg.

Der Rollback ändert nur eigenen Code und den Release-Marker. Texte, Anmeldungen und Bestellungen bleiben unberührt, eine Datenbank-Sicherung spielt er nie ein. Ist er nicht möglich, bricht der Befehl schon vor dem ersten Schreibzugriff ab.

Ein Abbruch von Hand löst denselben Rollback aus, mit Ctrl-C, SIGTERM oder beim Schliessen des Terminals. Weitere solche Signale halten ihn nicht auf. Grenze: Bricht jemand den Workflow in GitHub ab oder läuft seine Zeit ab, beendet GitHub den Befehl nach rund 10 Sekunden. Das reicht für einen Rollback meist nicht. Dasselbe gilt für `kill -9` oder einen Absturz des Rechners. Danach kann gemischter Code installiert sein, und es braucht den Rollback von Hand. Einen laufenden Produktions-Release darum nicht abbrechen.

## Geplant, noch nicht vorhanden

- [#341](https://github.com/gemuesegenossenschaft-bioco/bioco-web-project/issues/341): Mails auf Staging abfangen
- [#344](https://github.com/gemuesegenossenschaft-bioco/bioco-web-project/issues/344): GitHub-Umgebung für Produktion einrichten
- [#345](https://github.com/gemuesegenossenschaft-bioco/bioco-web-project/issues/345): Nach einem Staging-Release mit geändertem ausgeliefertem Code eine Freigabe anbieten
- [#320](https://github.com/gemuesegenossenschaft-bioco/bioco-web-project/issues/320): Staging-Baseline automatisch nachführen
- [#350](https://github.com/gemuesegenossenschaft-bioco/bioco-web-project/issues/350): Inhalte von bioco.ch auf Knopfdruck nach Staging kopieren
