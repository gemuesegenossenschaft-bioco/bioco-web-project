# Probeabo-Anfrage (#234)

Besuchende senden eine unverbindliche Anfrage. Das Team prüft Verfügbarkeit und
Start und bestätigt beides von Hand. Preise, Dauer, Pflichten und das Ende eines
Probeabos sind nicht Teil dieses Formulars.

## Auf einer Seite einsetzen

Startlayout einmalig in die Divi Library aufnehmen, zuerst als Vorschau:

```sh
wp bioco trial-request-layout --user=ADMINISTRATOR_LOGIN
wp bioco trial-request-layout --apply --user=ADMINISTRATOR_LOGIN
```

Der Befehl legt nur den Library-Eintrag «BIOCO Probeabo-Anfrage» an. Er ändert
keine Seite und überschreibt kein bestehendes Layout. Danach im Divi Builder
über «Add Layout» → «Saved Layouts» das Layout wählen und «Replace Existing
Content» ausschalten, sonst ersetzt es den Seiteninhalt. Titel, Texte, Beschriftungen, Reihenfolge,
Gestaltung und Meldungen sind gewöhnliche Divi-Inhalte.

Das Depot-Feld zeigt die Namen der veröffentlichten, öffentlichen Depot-Einträge
aus WordPress in deren Reihenfolge. «Bestätigte Auswahlwerte» im Modul haben hier
keine Wirkung. Ohne Depot-Einträge bleibt das öffentliche Formular gesperrt.

## Verarbeitung

`POST /wp-json/bioco/v1/trial-request` prüft zuerst Turnstile, dann alle Felder.
Pflicht sind Name, E-Mail, Telefon, Depot, Startdatum (nicht in der Vergangenheit) und die
Datenschutz-Zustimmung; Bemerkungen sind freiwillig.

Die Anfrage wird vor dem Mailversand gespeichert, wie bei den
Mitgliedschaftsanmeldungen als private Option (`bioco_trial_request_…`). Die
Benachrichtigung geht an `BIOCO_FORMS_RECIPIENT`, sonst an `info@bioco.ch`.
Schlägt sie fehl, bleibt die Anfrage erhalten und gilt für die absendende Person
als eingegangen. Eine Wiederholung mit denselben Daten erzeugt weder einen zweiten
Eintrag noch ein zweites Mail. Das gilt im selben Browser-Tab auch nach einem
Neuladen, solange die Seite keine Bestätigung und keinen Konflikt gemeldet hat.
Ändert jemand nach einer verlorenen Antwort die Angaben und sendet erneut, bleibt
die erste Anfrage gespeichert. Das Formular zeigt dann die Meldung «Anfrage
bereits gespeichert» aus der Formular-Verbindung in Divi.

Anders als die Mitgliedschaft hat das Formular keinen Testmodus: Auf Staging
sendet es über den dort eingerichteten Mailversand.

## Bearbeiten

Werkzeuge → **Probeabo-Anfragen** (Recht `manage_options`) listet die Anfragen
getrennt von den Mitgliedschaftsanmeldungen. Bei «Mail: fehlgeschlagen» oder
«Mail: offen» die Anfrage hier übernehmen; das Mail wird nicht erneut gesendet.
Datenbanksicherungen enthalten diese Personendaten.
