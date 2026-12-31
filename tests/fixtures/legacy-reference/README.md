# Referenzdateien aus dem früheren System

Unveränderte Kopien zweier Dateien des entfernten Next.js-Systems. Sie werden
nicht ausgeführt oder ausgeliefert. Die Tests lesen daraus nur die Vergleichswerte
für bestehendes WordPress-Verhalten.

Herkunft: Commit `f1e270b9bc0519f4a1b167678bb0283f3014622a`, der letzte
gemeinsame Stand von `main` und `wordpress` mit dem alten System (#312).

| Datei | Ursprünglicher Pfad | Git-Blob | Verwendet von |
| --- | --- | --- | --- |
| `next.config.js` | `frontend/next.config.js` | `0eadf3f8f399dc901f6d221d21e9ef8a385e0925` | `test_wordpress_content_routes.py`: 14 dauerhafte Weiterleitungen |
| `Saisonkalender.tsx` | `frontend/components/Saisonkalender.tsx` | `93bfa07105a0cf90f610e68f008ad2f9bec5960a` | `test_wordpress_catalog.py`: Gemüsenamen und Erntemonate |

Beide Dateien nicht bearbeiten. Ändert sich das WordPress-Verhalten bewusst,
den jeweiligen Test anpassen.
