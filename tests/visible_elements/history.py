"""Compare the exception lists with the base branch (#307).

The limit and the digest in `visible_elements` travel with the change they
judge. The base branch does not, so an exception cannot return by editing both.

`regressions()` is the interface. It raises `NoBase` when git cannot name a
base, because "nothing to compare" must not look like "nothing found".
"""
import json
import subprocess
from pathlib import Path


OWNERS = "tests/visible_elements/owners.json"
FROZEN = "tests/visible_elements/exceptions-frozen.json"
DEFAULT_BRANCH = "wordpress"


class NoBase(Exception):
    """No base commit is available, for example in a shallow clone."""


def regressions(root: Path, base_ref: str | None = None) -> list[str]:
    """`base_ref` is GITHUB_BASE_REF in a pull request, otherwise empty."""
    candidate = {path: json.loads((root / path).read_text(encoding="utf-8")) for path in (OWNERS, FROZEN)}
    found = []
    for base in _bases(root, base_ref):
        previous = {path: _show(root, base, path) for path in (OWNERS, FROZEN)}
        if None in previous.values():
            if any(previous.values()):
                raise NoBase(f"{base[:12]} enthält nur eine der beiden Listen.")
            continue  # The base predates the guard.
        found += _compare(previous, candidate)
    return list(dict.fromkeys(found))


def _compare(previous: dict, candidate: dict) -> list[str]:
    before, after = ({entry["id"]: entry["owner"] for entry in lists[OWNERS]["elements"]} for lists in (previous, candidate))
    explained = {(item["id"], item["to"]) for item in candidate[OWNERS]["reclassified"]
                 if item.get("reason") and item.get("issue")}
    gained = sorted(set(candidate[FROZEN]["ids"]) - set(previous[FROZEN]["ids"]))
    returned = [name for name, owner in after.items() if owner == "exception" and before.get(name) != "exception"]
    moved = [(name, owner) for name, owner in after.items() if before.get(name) == "exception" != owner]
    return [
        *(f"{name}: neu in der eingefrorenen Liste. Der Basis-Branch kennt den Eintrag nicht." for name in gained),
        *(f"{name}: Ausnahme, die im Basis-Branch keine ist. Die Ausnahmeliste darf nur schrumpfen." for name in returned),
        *(f"{name}: im Basis-Branch Ausnahme, jetzt {owner}, aber nicht unter reclassified begründet."
          for name, owner in moved if (name, owner) not in explained),
    ]


def _bases(root: Path, base_ref: str | None) -> list[str]:
    if base_ref and _commit(root, "HEAD^2"):
        # Actions tests the merge of the pull request into its base.
        return [_commit(root, "HEAD^1")]
    branch = f"origin/{base_ref or DEFAULT_BRANCH}"
    if not _commit(root, branch):
        raise NoBase(f"{branch} fehlt. git fetch origin {base_ref or DEFAULT_BRANCH}.")
    base = _git(root, "merge-base", "HEAD", branch)
    if not base:
        raise NoBase(f"HEAD und {branch} haben keinen gemeinsamen Vorfahren (unvollständiger Klon?).")
    if base != _commit(root, "HEAD"):
        return [base]
    # On the branch itself: uncommitted changes and the last commit.
    parent = _commit(root, "HEAD^1")
    if not parent:
        raise NoBase("Der Vorgänger von HEAD fehlt (unvollständiger Klon?).")
    return [base, parent]


def _show(root: Path, commit: str, path: str) -> dict | None:
    listed = _git(root, "ls-tree", "--name-only", commit, "--", path)
    if listed is None:
        raise NoBase(f"{commit[:12]} ist nicht lesbar.")
    return json.loads(_git(root, "show", f"{commit}:{path}")) if listed else None


def _commit(root: Path, name: str) -> str | None:
    return _git(root, "rev-parse", "--verify", "--quiet", name + "^{commit}")


def _git(root: Path, *arguments: str) -> str | None:
    result = subprocess.run(["git", "-C", str(root), *arguments], capture_output=True, text=True, encoding="utf-8")
    return result.stdout.strip() if result.returncode == 0 else None
