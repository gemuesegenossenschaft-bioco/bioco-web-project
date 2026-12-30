"""Record of who owns each visible element (#307).

`violations()` is the interface. It runs the owned WordPress code against
`recorder.php`, compares the registrations with `owners.json` and returns one
message per problem. An empty list means that every element has one owner.

Owner classes in `owners.json`:

- `divi`: a Divi module whose visible parts editors change in Divi.
- `record`: values or a selection taken from a WordPress record.
- `exception`: visible output that code still owns, with issue and date.
- `not_visible`: adds nothing that a visitor of a public page can see.

Exceptions may only disappear. After resolving one, lower `EXCEPTION_LIMIT`.
Raising the limit or moving the date is a deliberate decision for a review.
"""
import json
import re
import subprocess
from collections import Counter
from datetime import date
from pathlib import Path


HERE = Path(__file__).parent
ROOT = HERE.parents[1]
WORDPRESS = ROOT / "wordpress"
REQUIRED_TESTS = ROOT / ".github/workflows/wordpress-required-tests.json"

EXCEPTION_LIMIT = 71
EXCEPTIONS_FROZEN_ON = "2026-12-30"

OWNERS = ("divi", "record", "exception", "not_visible")
RECORD_PATH = "tests/visible_elements/owners.json"


def load_record() -> dict:
    return json.loads((HERE / "owners.json").read_text(encoding="utf-8"))


def violations(wordpress: Path = WORDPRESS, record: dict | None = None,
               required_modules: list[str] | None = None) -> list[str]:
    """Compare code, record and required tests. Raises if the code cannot be observed."""
    record = load_record() if record is None else record
    if required_modules is None:
        required_modules = json.loads(REQUIRED_TESTS.read_text(encoding="utf-8"))["required_modules"]
    return [
        *_ownership(_observe(wordpress), record["elements"]),
        *_entries(record["elements"]),
        *_exception_limit(record["elements"]),
        *_guards(record["guard_tests"], required_modules),
    ]


def _observe(wordpress: Path) -> list[dict]:
    result = subprocess.run(["php", str(HERE / "recorder.php"), str(wordpress)],
                            capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError("Registrierungen nicht lesbar. Fehlt in recorder.php ein Ersatz für eine "
                           f"WordPress-Funktion?\n{result.stderr or result.stdout}")
    return json.loads(result.stdout)


def _ownership(observed: list[dict], entries: list[dict]) -> list[str]:
    recorded = {entry["id"]: entry for entry in entries}
    found = []
    for element in observed:
        entry = recorded.pop(element["id"], None)
        location = f"{element['source']}:{element['line']}"
        if entry is None:
            found.append(f"{element['id']} ({location}) hat keinen Eigentümer in {RECORD_PATH}. "
                         "Sichtbare Elemente als Divi-Modul bauen, sonst Eigentümer eintragen.")
        elif (entry["kind"], entry["source"]) != (element["kind"], element["source"]):
            found.append(f"{element['id']} steht in {location}, eingetragen ist {entry['kind']} in {entry['source']}.")
    found += [f"{entry['id']} ({entry['source']}) gibt es nicht mehr. Eintrag aus {RECORD_PATH} entfernen."
              for entry in recorded.values()]
    return found


def _entries(entries: list[dict]) -> list[str]:
    ids = [entry["id"] for entry in entries]
    found = [f"{name} ist mehrfach eingetragen." for name, count in Counter(ids).items() if count > 1]
    if ids != sorted(ids):
        found.append(f"{RECORD_PATH} muss nach id sortiert sein.")
    for entry in entries:
        name, kind, owner = entry["id"], entry["kind"], entry["owner"]
        if (owner not in OWNERS or (owner == "divi" and kind != "divi-module")
                or (owner == "not_visible" and kind != "hook")):
            found.append(f"{name}: Eigentümer {owner!r} passt nicht zu {kind}.")
        if owner != "exception":
            if "issue" in entry or "since" in entry:
                found.append(f"{name}: issue und since gehören nur zu Ausnahmen.")
            continue
        if not re.fullmatch(r"#[1-9][0-9]*", entry.get("issue") or ""):
            found.append(f"{name}: Ausnahme ohne Issue-Verweis (#Nummer).")
        try:
            since = date.fromisoformat(entry.get("since") or "")
        except ValueError:
            found.append(f"{name}: Ausnahme ohne gültiges Datum (JJJJ-MM-TT).")
            continue
        if since > date.fromisoformat(EXCEPTIONS_FROZEN_ON):
            found.append(f"{name}: neue Ausnahme nach dem Stichtag {EXCEPTIONS_FROZEN_ON}. "
                         "Die Ausnahmeliste darf nur schrumpfen.")
    return found


def _exception_limit(entries: list[dict]) -> list[str]:
    count = sum(entry["owner"] == "exception" for entry in entries)
    if count > EXCEPTION_LIMIT:
        return [f"{count} Ausnahmen, Obergrenze {EXCEPTION_LIMIT}. Die Ausnahmeliste darf nur schrumpfen."]
    if count < EXCEPTION_LIMIT:
        return [f"{count} Ausnahmen, Obergrenze {EXCEPTION_LIMIT}. EXCEPTION_LIMIT auf {count} senken."]
    return []


def _guards(guards: list[str], required_modules: list[str]) -> list[str]:
    if not guards:
        return [f"{RECORD_PATH}: guard_tests ist leer."]
    return [f"{guard} fehlt in der Pflichtliste {REQUIRED_TESTS.relative_to(ROOT)}."
            for guard in guards if guard not in required_modules]
