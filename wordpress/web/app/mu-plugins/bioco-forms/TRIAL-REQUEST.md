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

Die Zeile mit der Formular-Verbindung (`bioco-form-controller`) nicht ausblenden, auch
nicht für einzelne Geräte: Sie enthält Sicherheitsprüfung und Statusmeldungen. Ist sie
beim Laden ausgeblendet, zeigt das Formular beides direkt davor an. Wird sie erst danach
ausgeblendet, etwa beim Drehen des Geräts, bleibt beides unsichtbar. Die Meldungstexte
im Modul nicht leeren, auch «Anfrage bereits gespeichert» nicht: Sonst erscheint dort
nur der allgemeine Text oder gar keiner.

## Verarbeitung

`POST /wp-json/bioco/v1/trial-request` prüft zuerst Turnstile, dann alle Felder.
Pflicht sind Name, E-Mail, Telefon, Depot, Startdatum (nicht in der Vergangenheit) und die
Datenschutz-Zustimmung; Bemerkungen sind freiwillig.

Die Anfrage wird vor dem Mailversand gespeichert, wie bei den
Mitgliedschaftsanmeldungen als private Option (`bioco_trial_request_…`). Die
Benachrichtigung geht an `BIOCO_FORMS_RECIPIENT`, sonst an `info@bioco.ch`.
Schlägt sie fehl, bleibt die Anfrage erhalten und gilt für die absendende Person
als eingegangen.

Doppelte Anfragen erkennt der Server auf zwei Wegen:

- **Gleicher Seitenaufruf:** Das Formular sendet bei jedem Versuch dieselbe Kennung.
  Unveränderte Angaben ergeben dieselbe Referenz. Geänderte Angaben werden nicht
  gespeichert, die erste Anfrage bleibt.
- **Neuer Seitenaufruf:** Stimmen E-Mail, Name, Telefon, Depot, Wunschstart und
  Bemerkungen mit einer Anfrage der letzten 24 Stunden überein, bleibt es bei dieser
  Anfrage und ihrer Referenz. Gross- und Kleinschreibung der E-Mail, Leerraum und
  Trennzeichen in der Telefonnummer zählen nicht. Nach 24 Stunden oder mit anderen
  Angaben entsteht eine neue Anfrage.

Ein zweites Mail gibt es in keinem dieser Fälle. Bei geänderten Angaben und bei
einer erkannten Doppelanfrage zeigt das Formular im Statusbereich die Meldung
«Anfrage bereits gespeichert» aus der Formular-Verbindung in Divi. Der Vergleich
nutzt einen geheimen Schlüssel der WordPress-Installation; der gespeicherte Wert lässt
keinen Rückschluss auf die Angaben zu. Eine Sperre in der Datenbank sorgt dafür, dass
auch gleichzeitige Anfragen nur einen Eintrag ergeben.

Zu jeder erkannten Doppelanfrage speichert der Server zusätzlich einen Kennungseintrag
unter demselben Optionsnamen. Er bindet die zweite Kennung an die erste Anfrage,
damit ein weiterer Versuch mit dieser Kennung keine neue Anfrage anlegt. Er enthält Referenz,
Zeitpunkt und einen Prüfwert, aber keine Angaben der Person, und fehlt deshalb in der Liste.

Weder Anfragen noch Kennungseinträge werden automatisch gelöscht. Wer eine Anfrage aus
der Datenbank löscht, löscht alle Optionen `bioco_trial_request_…` mit derselben
Referenz (`probeabo-…`). Bleibt ein Kennungseintrag zurück, erhält ein
erneuter Versuch mit dieser Kennung weiter die alte Referenz, obwohl die Anfrage fehlt.

Anders als die Mitgliedschaft hat das Formular keinen Testmodus: Auf Staging
sendet es über den dort eingerichteten Mailversand.

## Bearbeiten

Werkzeuge → **Probeabo-Anfragen** (Recht `manage_options`) listet die Anfragen
getrennt von den Mitgliedschaftsanmeldungen. Bei «Mail: fehlgeschlagen» oder
«Mail: offen» die Anfrage hier übernehmen; das Mail wird nicht erneut gesendet.
Datenbanksicherungen enthalten diese Personendaten.
