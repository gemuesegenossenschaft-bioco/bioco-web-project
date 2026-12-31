"""Invented documentation source for the import tests (#357). Nothing here is real content."""
import json
import os
from pathlib import Path
import subprocess
import sys

TOOL = Path(__file__).resolve().parents[1] / 'wordpress/scripts/build-docs-bundle.py'
ADA = ('Ada Beispiel', 'ada@example.test')
# The same name and address as an administrator of the test site. Must never be matched to it.
NAMESAKE = ('administrator', 'administrator@example.test')

# Long enough that Git still recognises the page after the move.
SAME = '\n' + ''.join(f'Beet {number} bekommt jeden Morgen Wasser.\n\n' for number in range(1, 9))
FIRST = '# Giessplan\n\nErste Fassung.\n' + SAME
SECOND = '# Giessplan\n\nZweite Fassung, siehe [Start](index.md).\n' + SAME
THIRD = '# Giessplan neu\n\nDritte Fassung, siehe [Start](../index.md) und [Regeln](regeln.md#die-regel).\n' + SAME
RULES = '''# Regeln

Einleitung mit **fett**, *kursiv*, `code < 3` und [aussen](https://example.test/?a=1&b=2).

!!! warning "Vorsicht"
    Nicht zu viel giessen.

    - auch nicht im Regen

## Die Regel

| Beet | Menge |
|:-----|------:|
| Rüebli \\| Karotten | 10 |

- [x] erledigt
- [ ] offen
    1. verschachtelt

Weiter:

3. Drei

    ```bash
    echo "a  b" && ls
      eingerückt
    ```

4. Vier

> Ein Zitat

---

```
<script>alert(1)</script>
```
'''

MAPPING = '''
source = "beispiel"
site_url = "https://alt.example.test/"

[[pages]]
key = "start"
path = "index.md"
title = "Start"
slug = "start"
section = "Redaktion"
order = 1

[[pages]]
key = "giessplan"
path = "garten/giessplan.md"
title = "Giessplan (alt)"
slug = "giessplan"
section = "Garten"
order = 2
archived = "2026-12-30"
successor = "regeln"

[[pages]]
key = "regeln"
path = "garten/regeln.md"
title = "Regeln"
slug = "regeln"
section = "Garten"
order = 3
'''


class Source:
    """A Git checkout in the layout of an MkDocs project."""

    def __init__(self, directory):
        self.root = Path(directory) / 'quelle'
        self.mapping = Path(directory) / 'mapping.toml'
        self.bundle = Path(directory) / 'paket.json'
        self.root.mkdir()
        self.mapping.write_text(MAPPING)
        self.git('init', '-q', '-b', 'main')

    def git(self, *args, **env):
        return subprocess.run(['git', *args], cwd=self.root, env=os.environ | env, check=True,
                              text=True, capture_output=True).stdout.strip()

    def write(self, path, text):
        file = self.root / 'docs' / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text)

    def commit(self, date, author=ADA):
        self.git('add', '-A')
        env = {'GIT_AUTHOR_NAME': author[0], 'GIT_AUTHOR_EMAIL': author[1], 'GIT_AUTHOR_DATE': date,
               'GIT_COMMITTER_NAME': 'x', 'GIT_COMMITTER_EMAIL': 'x@example.test', 'GIT_COMMITTER_DATE': date}
        self.git('commit', '-q', '-m', 'Nachricht von geheim@example.test', **env)
        return self.git('rev-parse', 'HEAD')

    def history(self):
        """Three versions of one page, moved and renamed with the last one."""
        self.write('index.md', '# Start\n\nZum [Plan](plan.md).\n')
        self.write('plan.md', FIRST)
        commits = [self.commit('2025-10-23T09:00:00+02:00')]
        self.write('plan.md', SECOND)
        commits.append(self.commit('2025-11-28T10:00:00+01:00', NAMESAKE))
        (self.root / 'docs/garten').mkdir()
        self.git('mv', 'docs/plan.md', 'docs/garten/giessplan.md')
        self.write('garten/giessplan.md', THIRD)
        self.write('garten/regeln.md', RULES)
        self.write('index.md', '# Start\n\nZum [Plan](garten/giessplan.md) und [Nichts](fehlt.md).\n')
        commits.append(self.commit('2026-01-30T08:00:00+01:00'))
        return commits

    def run(self, *extra):
        return subprocess.run([sys.executable, str(TOOL), '--source', str(self.root), '--mapping', str(self.mapping),
                               '--output', str(self.bundle), *extra], text=True, capture_output=True)

    def build(self, *extra):
        result = self.run(*extra)
        assert result.returncode == 0, result.stdout + result.stderr
        self.report = result.stdout
        return json.loads(self.bundle.read_text())
