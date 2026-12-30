"""Record of who owns each visible element (#307).

`violations()` is the interface. It observes the owned WordPress code, compares
the registrations with `owners.json` and returns one message per problem. An
empty list means that every element has one owner.

How it observes: `recorder.php` runs the code once per request state in `STATES`
and executes every registered callback. `call_sites.php` lists the registration
calls in the source. A call that no state reached is a violation, so a
registration cannot hide behind a condition that the states lack. A call whose
element depends on a variable needs an entry in `dynamic_sites` that names its
data source, and must register exactly that set. Helpers that take the element
as a parameter are refused, because their unobserved callers would go unnoticed.

Owner classes in `owners.json`:

- `divi`: a Divi module whose visible parts editors change in Divi.
- `record`: values or a selection taken from a WordPress record. Needs `reason`.
- `exception`: visible output that code still owns, with issue and date.
- `not_visible`: adds nothing that a visitor of a public page can see.

Exceptions may only disappear. `exceptions-frozen.json` names the only elements
that may ever be exceptions and never changes; `EXCEPTIONS_DIGEST` seals it.
After resolving an exception, lower `EXCEPTION_LIMIT`. An element that leaves
the list but stays in the code needs an entry in `reclassified`. `history.py`
compares both lists with the base branch.
"""
import functools
import hashlib
import json
import os
import re
import resource
import shutil
import subprocess
import tempfile
import time
from collections import Counter
from datetime import date
from itertools import zip_longest
from pathlib import Path


HERE = Path(__file__).parent
ROOT = HERE.parents[1]
WORDPRESS = ROOT / "wordpress"
REQUIRED_TESTS = ROOT / ".github/workflows/wordpress-required-tests.json"
RECORD_PATH = "tests/visible_elements/owners.json"
HELP = "tests/README.md, Abschnitt «Ownership of visible elements»"
FROZEN = HERE / "exceptions-frozen.json"

EXCEPTION_LIMIT = 73
EXCEPTIONS_DIGEST = "300176121c388ef31fcc1e364fd2fd54e6097ccb442b9cf190ff418302623e2d"
OWNERS = ("divi", "record", "exception", "not_visible")
# Modules that show nothing themselves and therefore need no content field.
DIVI_WITHOUT_CONTENT = {
    "divi-module:bioco-divi/doi-controller":
        "Renders only a hidden form. The visible states around it are ordinary Divi rows.",
}
# Callbacks on these hooks print for the administration or its login page only or return a path.
ADMIN_HOOK = re.compile(r"hook:(admin_|login_enqueue_scripts:|login_header:|manage_|enqueue_block_editor_assets:|divi_visual_builder_|acf/settings/)")

_PAGE = {"singular": True, "type": "page"}
STATES = {
    "Seite, anonym": _PAGE,
    "Seite, angemeldet": {**_PAGE, "user": True},
    "Beitrag": {"singular": True, "type": "post"},
    "Event": {"singular": True, "type": "event"},
    "Gruppe": {"singular": True, "type": "bioco_group"},
    "Archiv": {"archive": True, "type": "post"},
    "Suche": {"search": True, "type": "page"},
    "404": {"missing": True},
    "Verwaltung": {**_PAGE, "user": True, "admin": True},
    "Verwaltung, AJAX": {**_PAGE, "user": True, "admin": True, "ajax": True},
    "REST": {**_PAGE, "user": True, "rest": True},
    "Divi-Editor": {**_PAGE, "user": True, "builder": True},
    "Unvollständiger Deploy": {**_PAGE, "incomplete": True},
    # Unset options are on and unknown is_, has_, in_, did_ and doing_ questions say yes.
    "Seite, alles aktiv": {**_PAGE, "active": True},
}

OWNED_CODE = ("web/app/mu-plugins", "web/app/themes/bioco-divi", "deploy")
TIMEOUT = 30
# recorder.php replaces each of these with a function that stops the check.
_FORBIDDEN_FUNCTIONS = (
    "file_put_contents fopen tempnam tmpfile touch mkdir rmdir rename unlink copy link symlink chmod chown chgrp "
    "move_uploaded_file exec shell_exec system passthru proc_open popen pcntl_exec pcntl_fork mail dl "
    "curl_init curl_exec curl_multi_exec fsockopen pfsockopen stream_socket_client stream_socket_server "
    "socket_create gethostbyname dns_get_record ftp_connect ftp_ssl_connect mysqli_connect mysqli_init"
).split()
_FORBIDDEN_CLASSES = "SplFileObject SplTempFileObject PDO SQLite3 mysqli SoapClient ZipArchive Phar PharData".split()


def load_record() -> dict:
    return json.loads((HERE / "owners.json").read_text(encoding="utf-8"))


def violations(wordpress: Path = WORDPRESS, record: dict | None = None,
               required_modules: list[str] | None = None) -> list[str]:
    """Compare code, record and required tests. Raises if the code cannot be observed."""
    record = load_record() if record is None else record
    if required_modules is None:
        required_modules = json.loads(REQUIRED_TESTS.read_text(encoding="utf-8"))["required_modules"]
    observed, call_sites = _observe_real() if wordpress == WORDPRESS else _observe(wordpress)
    return [
        *_ownership(observed, record["elements"]),
        *_divi_modules(wordpress, observed, record["elements"]),
        *_call_sites(wordpress, observed, call_sites, record),
        *_entries(record["elements"]),
        *_exceptions(record["elements"], record["reclassified"]),
        *_guards(record["guard_tests"], required_modules),
    ]


def _observe(wordpress: Path) -> tuple[list[dict], list[dict]]:
    # A copy, so that nothing can touch the original. One short root also keeps open_basedir fast.
    with tempfile.TemporaryDirectory(prefix="bioco-") as temporary:
        root = Path(temporary).resolve()
        _copy_owned_code(wordpress, root)
        for script in HERE.glob("*.php"):
            shutil.copy(script, root)
        # The deployed loader looks for the plugins beside itself.
        installed, incomplete = root / "installed", root / "incomplete"
        for directory in (installed, incomplete):
            directory.mkdir()
            shutil.copy(root / "deploy/bioco-mu-loader.php", directory)
            for plugin in (root / "web/app/mu-plugins").iterdir():
                if plugin.is_dir() and not (directory == incomplete and plugin.name == "bioco-import"):
                    (directory / plugin.name).symlink_to(plugin)
        foreign = json.dumps(_foreign_functions(root))
        results = _run({"Quelltext": [root / "call_sites.php", root]} | {
            name: [root / "recorder.php", root, incomplete if state.get("incomplete") else installed,
                   json.dumps(state), foreign]
            for name, state in STATES.items()
        }, root)
    call_sites = results.pop("Quelltext")
    return _merge(results), call_sites


def _copy_owned_code(wordpress: Path, target: Path) -> None:
    """copytree() would follow a link and copy, for example, a private file into view of PHP."""
    owned = [wordpress.resolve() / directory for directory in OWNED_CODE]
    for directory in owned:
        paths = (Path(folder, name) for folder, folders, files in os.walk(directory) for name in folders + files)
        for link in [directory, *(path for path in paths if path.is_symlink())]:
            destination = link.resolve()
            if not any(destination.is_relative_to(allowed) for allowed in owned):
                raise RuntimeError(f"{link} verweist auf {destination}, ausserhalb des eigenen Codes.")
    for directory, source in zip(OWNED_CODE, owned):
        shutil.copytree(source, target / directory)


def _foreign_functions(root: Path) -> list[str]:
    """Names that owned code calls or asks for without declaring them. The real site has them.

    Defining them beforehand spares recorder.php most repeated calls. Words from
    comments and strings may slip in and do no harm.
    """
    code = "\n".join(path.read_text(encoding="utf-8") for path in (root / "web").rglob("*.php"))
    named = re.findall(r"function_exists\(\s*['\"]\\*(\w+)", code) + re.findall(r"(?<![\w$>:])([A-Za-z_]\w*)\s*\(", code)
    owned = {name.lower() for name in re.findall(r"function\s+&?\s*(\w+)\s*\(", code)}
    return sorted(name for name in set(named) if name.lower() not in owned)


_observe_real = functools.lru_cache(maxsize=1)(lambda: _observe(WORDPRESS))


def _run(commands: dict[str, list], root: Path) -> dict:
    """Run PHP without network, processes, mail or file writes. No threads, so preexec_fn is safe."""
    php = ["php", "-d", "disable_functions=" + ",".join(_FORBIDDEN_FUNCTIONS),
           "-d", "disable_classes=" + ",".join(_FORBIDDEN_CLASSES), "-d", "allow_url_fopen=0",
           "-d", f"open_basedir={root}"]
    environment = {name: os.environ[name] for name in ("PATH", "LD_LIBRARY_PATH", "PHPRC", "PHP_INI_SCAN_DIR") if name in os.environ}
    processes = {}
    try:
        for name, arguments in commands.items():
            processes[name] = subprocess.Popen(
                [*php, *map(str, arguments)], cwd=root, env=environment, text=True, encoding="utf-8",
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                # Whatever still reaches a file cannot write a byte to it.
                preexec_fn=lambda: resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0)))
        results = {}
        deadline = time.monotonic() + TIMEOUT
        for name, process in processes.items():
            try:
                output, errors = process.communicate(timeout=max(0.1, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                raise RuntimeError(f"Beobachtung ({name}) nach {TIMEOUT} s abgebrochen.") from None
            if process.returncode:
                raise RuntimeError(f"Registrierungen nicht lesbar ({name}, Status {process.returncode}): {errors or output}")
            results[name] = json.loads(output)
        return results
    finally:
        for process in processes.values():
            process.kill()
            process.communicate()


def _merge(states: dict[str, list[dict]]) -> list[dict]:
    """One element per registration, with the states in which it appeared."""
    merged = {}
    for state in STATES:
        for element in states[state]:
            key = (element["id"], element["source"], tuple(element["site"]), element.get("fingerprint"))
            known = merged.setdefault(key, {**element, "name": element["id"], "states": set()})
            known["visible"] |= element["visible"]
            # One flag per set of arguments. Each set must finish in some state.
            known["completed"] = [a or b for a, b in zip_longest(known["completed"], element["completed"], fillvalue=False)]
            known["states"].add(state)
    number = Counter()
    elements = sorted(merged.values(), key=lambda item: (item["id"], item["site"], item.get("fingerprint", "")))
    for element in elements:
        # A second registration of the same name is a second emitter.
        number[element["id"]] += 1
        if number[element["id"]] > 1:
            element["id"] += f"#{number[element['id']]}"
    return elements


def _how_to_record(element: dict) -> str:
    """What to do about an element without an owner. Depends on its kind."""
    if element["kind"] == "divi-module":
        advice = 'Mit "owner": "divi" eintragen; braucht mindestens ein Inhaltsfeld in module.json.'
    elif element["kind"] != "hook":
        advice = ('Als Divi-Modul bauen. "owner": "record" mit "reason" gilt nur für die Auswahl '
                  "oder Werte eines WordPress-Datensatzes.")
        if element["kind"] == "template":
            advice += " Eine Hilfsdatei darf auf oberster Ebene nur Funktionen, Klassen und Konstanten deklarieren."
    elif ADMIN_HOOK.match(element["id"]):
        advice = 'Verwaltungs-Hook: "owner": "not_visible" eintragen.'
    elif element["visible"]:
        advice = ('Der Callback verändert die öffentliche Seite. Inhalt in ein Divi-Modul verlegen; '
                  '"owner": "record" mit "reason" gilt nur für Werte aus einem WordPress-Datensatz.')
    else:
        advice = '"owner": "not_visible" eintragen, oder "record" mit "reason" für Werte aus einem WordPress-Datensatz.'
    fingerprint = f' "fingerprint": "{element["fingerprint"]}".' if "fingerprint" in element else ""
    return f"{advice}{fingerprint} Datei: {RECORD_PATH}. Hilfe: {HELP}."


def _ownership(observed: list[dict], entries: list[dict]) -> list[str]:
    recorded = {entry["id"]: entry for entry in entries}
    found = []
    for element in observed:
        entry = recorded.pop(element["id"], None)
        location = f"{element['source']}:{element['line']}"
        if entry is None:
            found.append(f"{element['id']} ({location}) hat keinen Eigentümer. {_how_to_record(element)}")
            continue
        if (entry["kind"], entry["source"]) != (element["kind"], element["source"]):
            found.append(f"{element['id']} steht in {location}, eingetragen ist {entry['kind']} in {entry['source']}.")
        if entry.get("fingerprint") != element.get("fingerprint"):
            found.append(f"{element['id']} ({location}) wurde geändert. Eigentümer prüfen, dann in {RECORD_PATH} "
                         f"fingerprint auf {element.get('fingerprint')} setzen.")
        if entry["owner"] == "not_visible" and not ADMIN_HOOK.match(element["id"]):
            if element["visible"]:
                found.append(f"{element['id']} ({location}) gibt Text aus oder verändert ihn, eingetragen ist not_visible.")
            elif not all(element["completed"]):
                found.append(f"{element['id']} ({location}) bricht mit Probewerten in jedem Zustand ab. not_visible ist nicht "
                             "prüfbar; recorder.php ergänzen.")
    found += [f"{entry['id']} ({entry['source']}) gibt es nicht mehr. Eintrag aus {RECORD_PATH} entfernen."
              for entry in recorded.values()]
    return found


def _divi_modules(wordpress: Path, observed: list[dict], entries: list[dict]) -> list[str]:
    """`divi` claims that editors own the content, so the module must offer a content field."""
    owners = {entry["id"]: entry["owner"] for entry in entries}
    found = []
    for element in observed:
        if element["kind"] != "divi-module" or owners.get(element["id"]) != "divi" or element["id"] in DIVI_WITHOUT_CONTENT:
            continue
        attributes = json.loads((wordpress / "web/app" / element["source"]).read_text(encoding="utf-8")).get("attributes", {})
        items = [attribute.get("settings", {}).get("innerContent", {}).get("item", {})
                 for name, attribute in attributes.items() if name != "module"]
        if not any(item.get("groupSlug") == "contentFields" and item.get("render") and item.get("component") for item in items):
            found.append(f"{element['id']} ({element['source']}) ist als divi eingetragen, bietet im Editor aber "
                         f"kein Inhaltsfeld (attributes.*.settings.innerContent). Hilfe: {HELP}.")
    return found


def _call_sites(wordpress: Path, observed: list[dict], call_sites: list[dict], record: dict) -> list[str]:
    """Every call must be accounted for, not only the calls that happened to run."""
    at_site = {}
    for element in observed:
        at_site.setdefault(tuple(element["site"]), []).append(element)
    reviewed = {(site["file"], site["function"], site["target"]): site for site in record["dynamic_sites"]}
    opaque = Counter({(site["file"], site["function"]): site["calls"] for site in record["opaque_calls"] if _reason(site)})
    found = []
    for site in call_sites:
        position = (site["file"], site["line"], site["function"])
        call = f"{site['function']} in {site['file']}:{site['line']}"
        if site["type"] == "opaque":
            if opaque[position[::2]] > 0:
                opaque[position[::2]] -= 1
            else:
                found.append(f"{call} ist nicht nachvollziehbar: Welche Funktion läuft, steht nicht im Quelltext. "
                             f"Funktion direkt nennen. Hilfe: {HELP}.")
        elif site["type"] == "static":
            if position not in at_site:
                found.append(f"{call} wurde in keinem Zustand beobachtet. Registrierung ohne Bedingung "
                             "ausführen oder Zustand bzw. Ersatzfunktion in tests/visible_elements ergänzen.")
        else:
            entry = reviewed.pop((site["file"], site["function"], site["target"]), None)
            found += [f"{call} ist nicht nachvollziehbar: {problem} Hilfe: {HELP}."
                      for problem in _dynamic_site(wordpress, site, at_site.get(position, []), entry)]
    counts = Counter((site["file"], site["line"], site["function"]) for site in call_sites if site["type"] != "opaque")
    found += [f"{function} steht {count}-mal in {file}:{line}. Je Zeile ist nur ein Aufruf prüfbar."
              for (file, line, function), count in counts.items() if count > 1]
    found += [f"{function} in {file} gibt es nicht mehr. Eintrag aus dynamic_sites entfernen." for file, function, _ in reviewed]
    found += [f"{function} in {file} gibt es nicht mehr. Eintrag aus opaque_calls entfernen."
              for (file, function), left in opaque.items() if left > 0]
    return found


def _dynamic_site(wordpress: Path, site: dict, observed: list[dict], entry: dict | None) -> list[str]:
    """A call whose element depends on a variable must register exactly its known set."""
    if site["helper"]:
        return ["Name oder Callback hängt von Parametern ab, weitere Aufrufer blieben unbemerkt. Direkt registrieren."]
    if entry is None or not _reason(entry):
        return ["Name oder Callback kann mehr als einen Wert haben. Direkt registrieren oder mit Datenquelle und "
                f"reason unter dynamic_sites in {RECORD_PATH} eintragen (fingerprint {site['fingerprint']})."]
    if entry["fingerprint"] != site["fingerprint"]:
        return [f"Der umgebende Code wurde geändert. Datenquelle prüfen, dann fingerprint auf {site['fingerprint']} setzen."]
    expected = set(entry.get("elements", []))
    if "data" in entry:
        kind = "divi-module" if site["function"] == "register_module" else "block"
        expected |= {f"{kind}:{json.loads(path.read_text(encoding='utf-8'))['name']}"
                     for path in (wordpress / "web/app").glob(entry["data"])}
    problems = []
    if not observed:
        problems.append("Der Aufruf wurde in keinem Zustand beobachtet.")
    for state in STATES:
        names = {element["name"] for element in observed if state in element["states"]}
        if names and names != expected:
            problems.append(f"Zustand {state!r} registriert andere Elemente als die Datenquelle: "
                            f"{', '.join(sorted(names ^ expected))}.")
            break
    return problems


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
        if owner == "record" and not _reason(entry):
            found.append(f"{name}: Eigentümer 'record' braucht eine Begründung (reason).")
        if owner != "exception":
            if "issue" in entry or "since" in entry:
                found.append(f"{name}: issue und since gehören nur zu Ausnahmen.")
            continue
        if not re.fullmatch(r"#[1-9][0-9]*", entry.get("issue") or ""):
            found.append(f"{name}: Ausnahme ohne Issue-Verweis (#Nummer).")
        try:
            date.fromisoformat(entry.get("since") or "")
        except ValueError:
            found.append(f"{name}: Ausnahme ohne gültiges Datum (JJJJ-MM-TT).")
    return found


def _reason(entry: dict) -> str:
    return (entry.get("reason") or "").strip()


def _exceptions(entries: list[dict], reclassified: list[dict]) -> list[str]:
    frozen = json.loads(FROZEN.read_text(encoding="utf-8"))["ids"]
    found = []
    if hashlib.sha256("\n".join(frozen).encode()).hexdigest() != EXCEPTIONS_DIGEST:
        found.append(f"{FROZEN.name} wurde geändert. Die Liste ist eingefroren.")
    owners = {entry["id"]: entry["owner"] for entry in entries}
    exceptions = [name for name, owner in owners.items() if owner == "exception"]
    found += [f"{name}: neue Ausnahme. Die Ausnahmeliste darf nur schrumpfen."
              for name in exceptions if name not in frozen]
    moved = {name: owner for name, owner in owners.items() if name in frozen and owner != "exception"}
    explained = {item["id"]: item["to"] for item in reclassified
                 if _reason(item) and re.fullmatch(r"#[1-9][0-9]*", item.get("issue") or "")}
    found += [f"{name}: war Ausnahme und ist jetzt {owner}. In {RECORD_PATH} unter reclassified mit id, to, reason "
              f"und issue begründen. Hilfe: {HELP}." for name, owner in moved.items() if explained.get(name) != owner]
    found += [f"{item['id']}: überholter Eintrag unter reclassified." for item in reclassified if item["id"] not in moved]
    if len(exceptions) > EXCEPTION_LIMIT:
        found.append(f"{len(exceptions)} Ausnahmen, Obergrenze {EXCEPTION_LIMIT}. Die Ausnahmeliste darf nur schrumpfen.")
    elif len(exceptions) < EXCEPTION_LIMIT:
        found.append(f"{len(exceptions)} Ausnahmen, Obergrenze {EXCEPTION_LIMIT}. EXCEPTION_LIMIT auf {len(exceptions)} senken.")
    return found


def _guards(guards: list[str], required_modules: list[str]) -> list[str]:
    if not guards:
        return [f"{RECORD_PATH}: guard_tests ist leer."]
    return [f"{guard} fehlt in der Pflichtliste {REQUIRED_TESTS.relative_to(ROOT)}."
            for guard in guards if guard not in required_modules]
