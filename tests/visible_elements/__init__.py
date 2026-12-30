"""Record of who owns each visible element (#307).

`violations()` is the interface. It observes the owned WordPress code, compares
the registrations with `owners.json` and returns one message per problem. An
empty list means that every element has one owner.

How it observes: `recorder.php` runs the code once per request state in `STATES`
and executes every registered callback. `call_sites.php` lists the registration
calls in the source. A call that no state reached is a violation, so a
registration cannot hide behind a condition that the states lack.

Owner classes in `owners.json`:

- `divi`: a Divi module whose visible parts editors change in Divi.
- `record`: values or a selection taken from a WordPress record. Needs `reason`.
- `exception`: visible output that code still owns, with issue and date.
- `not_visible`: adds nothing that a visitor of a public page can see.

Exceptions may only disappear. `exceptions-frozen.json` names the only elements
that may ever be exceptions and never changes; `EXCEPTIONS_DIGEST` seals it.
After resolving an exception, lower `EXCEPTION_LIMIT`. An element that leaves
the list as `record` or `not_visible` needs a `reason` for the reviewer.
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
from pathlib import Path


HERE = Path(__file__).parent
ROOT = HERE.parents[1]
WORDPRESS = ROOT / "wordpress"
REQUIRED_TESTS = ROOT / ".github/workflows/wordpress-required-tests.json"
RECORD_PATH = "tests/visible_elements/owners.json"
FROZEN = HERE / "exceptions-frozen.json"

EXCEPTION_LIMIT = 73
EXCEPTIONS_DIGEST = "300176121c388ef31fcc1e364fd2fd54e6097ccb442b9cf190ff418302623e2d"
OWNERS = ("divi", "record", "exception", "not_visible")
# Callbacks on these hooks print for the administration only.
ADMIN_HOOK = re.compile(r"hook:(admin_|manage_|enqueue_block_editor_assets:|divi_visual_builder_)")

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
}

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
        *_unreached(observed, call_sites),
        *_entries(record["elements"]),
        *_exceptions(record["elements"]),
        *_guards(record["guard_tests"], required_modules),
    ]


def _observe(wordpress: Path) -> tuple[list[dict], list[dict]]:
    # PHP sees only this copy. One short root also keeps open_basedir fast.
    with tempfile.TemporaryDirectory(prefix="bioco-") as temporary:
        root = Path(temporary).resolve()
        for directory in ("web/app/mu-plugins", "web/app/themes/bioco-divi", "deploy"):
            shutil.copytree(wordpress / directory, root / directory)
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
        asked = json.dumps(_asked_functions(root))
        results = _run({"Quelltext": [root / "call_sites.php", root]} | {
            name: [root / "recorder.php", root, incomplete if state.get("incomplete") else installed,
                   json.dumps(state), asked]
            for name, state in STATES.items()
        }, root)
    call_sites = results.pop("Quelltext")
    return _merge(results.values()), call_sites


def _asked_functions(root: Path) -> list[str]:
    """Foreign functions behind function_exists(). The real site has them."""
    code = "\n".join(path.read_text(encoding="utf-8") for path in (root / "web").rglob("*.php"))
    asked = re.findall(r"function_exists\(\s*['\"]\\*(\w+)", code)
    owned = {name.lower() for name in re.findall(r"function\s+&?\s*(\w+)\s*\(", code)}
    return sorted(name for name in set(asked) if name.lower() not in owned)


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


def _merge(states) -> list[dict]:
    """One element per registration, whichever states it appeared in."""
    merged = {}
    for element in (element for state in states for element in state):
        key = (element["id"], element["source"], tuple(element["site"]), element.get("fingerprint"))
        known = merged.setdefault(key, dict(element))
        known["printed"] |= element["printed"]
        known["completed"] |= element["completed"]
    number = Counter()
    elements = sorted(merged.values(), key=lambda item: (item["id"], item["site"][0], item["site"][1]))
    for element in elements:
        # A second registration of the same name is a second emitter.
        number[element["id"]] += 1
        if number[element["id"]] > 1:
            element["id"] += f"#{number[element['id']]}"
    return elements


def _ownership(observed: list[dict], entries: list[dict]) -> list[str]:
    recorded = {entry["id"]: entry for entry in entries}
    found = []
    for element in observed:
        entry = recorded.pop(element["id"], None)
        location = f"{element['source']}:{element['line']}"
        if entry is None:
            hint = f' (fingerprint "{element["fingerprint"]}")' if "fingerprint" in element else ""
            found.append(f"{element['id']} ({location}) hat keinen Eigentümer in {RECORD_PATH}{hint}. "
                         "Sichtbare Elemente als Divi-Modul bauen, sonst Eigentümer eintragen.")
            continue
        if (entry["kind"], entry["source"]) != (element["kind"], element["source"]):
            found.append(f"{element['id']} steht in {location}, eingetragen ist {entry['kind']} in {entry['source']}.")
        if entry.get("fingerprint") != element.get("fingerprint"):
            found.append(f"{element['id']} ({location}) wurde geändert. Eigentümer prüfen, dann "
                         f"fingerprint auf {element.get('fingerprint')} setzen.")
        if entry["owner"] == "not_visible" and not ADMIN_HOOK.match(element["id"]):
            if element["printed"]:
                found.append(f"{element['id']} ({location}) gibt Markup aus, eingetragen ist not_visible.")
            elif not element["completed"]:
                found.append(f"{element['id']} ({location}) brach in jedem Zustand ab. not_visible ist nicht "
                             "prüfbar; recorder.php ergänzen.")
    found += [f"{entry['id']} ({entry['source']}) gibt es nicht mehr. Eintrag aus {RECORD_PATH} entfernen."
              for entry in recorded.values()]
    return found


def _unreached(observed: list[dict], call_sites: list[dict]) -> list[str]:
    reached = {tuple(element["site"]) for element in observed}
    sites = Counter((site["file"], site["line"], site["function"]) for site in call_sites)
    found = [f"{function} in {file}:{line} wurde in keinem Zustand beobachtet. Registrierung ohne Bedingung "
             "ausführen oder Zustand bzw. Ersatzfunktion in tests/visible_elements ergänzen."
             for file, line, function in sites if (file, line, function) not in reached]
    found += [f"{function} steht {count}-mal in {file}:{line}. Je Zeile ist nur ein Aufruf prüfbar."
              for (file, line, function), count in sites.items() if count > 1]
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


def _exceptions(entries: list[dict]) -> list[str]:
    frozen = json.loads(FROZEN.read_text(encoding="utf-8"))["ids"]
    found = []
    if hashlib.sha256("\n".join(frozen).encode()).hexdigest() != EXCEPTIONS_DIGEST:
        found.append(f"{FROZEN.name} wurde geändert. Die Liste ist eingefroren.")
    exceptions = [entry["id"] for entry in entries if entry["owner"] == "exception"]
    found += [f"{name}: neue Ausnahme. Die Ausnahmeliste darf nur schrumpfen."
              for name in exceptions if name not in frozen]
    found += [f"{entry['id']}: war Ausnahme und ist jetzt not_visible. Begründung (reason) fehlt."
              for entry in entries
              if entry["id"] in frozen and entry["owner"] == "not_visible" and not _reason(entry)]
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
