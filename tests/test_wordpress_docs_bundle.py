"""The local tool that turns a Markdown checkout into one import bundle (#357). See tests/README.md."""
from pathlib import Path
import re

import pytest

from docs_import_source import Source

TOP = 'seitenanfang'


@pytest.fixture
def source(tmp_path):
    return Source(tmp_path)


def pages(bundle):
    return {page['slug']: page for page in bundle['pages']}


def convert(source, markdown):
    """Blocks of one plain page."""
    source.write('neu.md', markdown)
    source.mapping.write_text('source = "x"\n[[pages]]\nkey = "neu"\npath = "neu.md"\ntitle = "Neu"\nslug = "neu"\nsection = "Redaktion"\n')
    source.commit('2026-01-01T00:00:00+01:00')
    return source.build()['pages'][0]['content']


def test_every_commit_is_a_version_across_a_rename(source):
    commits = source.history()
    page = pages(source.build())['giessplan']
    assert [entry['commit'] for entry in page['versions']] == commits
    assert [entry['author'] for entry in page['versions']] == ['Ada Beispiel', 'administrator', 'Ada Beispiel']
    assert [entry['date'] for entry in page['versions']] == [
        '2025-10-23T09:00:00+02:00', '2025-11-28T10:00:00+01:00', '2026-01-30T08:00:00+01:00']
    assert [entry['title'] for entry in page['versions']] == ['Giessplan', 'Giessplan', 'Giessplan neu']
    assert [re.search(r'(\w+) Fassung', entry['content'])[1] for entry in page['versions']] == ['Erste', 'Zweite', 'Dritte']
    assert page['content'] == page['versions'][-1]['content']
    assert page['old_paths'] == ['/garten/giessplan/', '/plan/']
    assert (page['title'], page['section'], page['order'], page['archived'], page['successor']) == (
        'Giessplan (alt)', 'Garten', 2, '2026-12-30', 'regeln')


def test_no_email_address_reaches_bundle_or_report(source):
    source.history()
    source.write('index.md', '# Start\n\nNeu\n')
    source.commit('2026-02-01T00:00:00+01:00', ('jemand@example.test', 'jemand@example.test'))
    source.build()
    assert '@' not in source.bundle.read_text() + source.report


def test_links_follow_pages_also_in_versions_from_before_the_rename(source):
    source.history()
    found = pages(source.build())
    start, plan = found['start']['versions'], found['giessplan']['versions']
    assert '<a href="bioco-doc:giessplan">Plan</a>' in start[0]['content']
    assert '<a href="bioco-doc:start">Start</a>' in plan[1]['content']
    assert '<a href="bioco-doc:regeln#die-regel">Regeln</a>' in plan[2]['content']
    assert found['start']['unresolved'] == ['fehlt.md']
    assert 'und Nichts.' in found['start']['content'], 'text stays, the dead link does not'
    assert 'fehlt.md' in source.report


def test_missing_anchor_is_reported(source):
    source.history()
    source.write('index.md', '# Start\n\n[Regeln](garten/regeln.md#gibt-es-nicht)\n')
    source.commit('2026-02-01T00:00:00+01:00')
    assert pages(source.build())['start']['unresolved'] == ['garten/regeln.md#gibt-es-nicht']


def test_markdown_becomes_core_blocks(source):
    source.history()
    content = pages(source.build())['regeln']['content']
    assert set(re.findall(r'<!-- wp:([a-z/-]+)', content)) == {
        'paragraph', 'group', 'list', 'list-item', 'heading', 'table', 'code', 'quote', 'separator'}
    assert '<strong>fett</strong>, <em>kursiv</em>, <code>code &lt; 3</code>' in content
    assert '<a href="https://example.test/?a=1&amp;b=2">aussen</a>' in content
    assert 'class="wp-block-group hinweis hinweis-warning"' in content and '<strong>Vorsicht</strong>' in content
    assert '<h2 class="wp-block-heading" id="die-regel">Die Regel</h2>' in content
    assert '<td>Rüebli | Karotten</td><td class="has-text-align-right" data-align="right">10</td>' in content
    assert '<li>☑ erledigt</li>' in content and '<li>☐ offen<!-- wp:list' in content
    assert '<ol start="3" class="wp-block-list">' in content
    assert '<code>echo "a  b" &amp;&amp; ls\n  eingerückt</code>' in content
    assert '<code>&lt;script&gt;alert(1)&lt;/script&gt;</code>' in content
    assert '<h1' not in content, 'the first heading is the title of the page'


def test_raw_html_is_text_and_unsafe_addresses_lose_the_link(source):
    content = convert(source, '# Neu\n\n<div onclick="x()">Block</div>\n\nZeile<br>zwei <img src=x onerror=alert(1)> '
                              '[a](javascript:alert(1)) <!-- wp:html -->x<!-- /wp:html -->\n\n<script>alert(1)</script>\n')
    assert set(re.findall(r'<(\w+)', content)) == {'p', 'br'}
    assert set(re.findall(r'<!-- /?wp:([\w/-]+)', content)) == {'paragraph'}
    assert '&lt;script&gt;alert(1)&lt;/script&gt;' in content
    assert 'javascript' not in content


def test_images_are_marked_and_listed(source):
    source.write('bild.png', 'x')
    content = convert(source, '# Neu\n\nText ![Ein Beet](bild.png) danach\n\n* ![Weg](weg%20da.png)\n')
    page = source.build()['pages'][0]
    assert page['images'] == [{'path': 'bild.png', 'alt': 'Ein Beet', 'found': True},
                              {'path': 'weg da.png', 'alt': 'Weg', 'found': False}]
    assert '<!-- wp:bioco/import-image {"path":"bild.png","alt":"Ein Beet"} /-->' in content
    assert '<p>Text danach</p>' in content
    assert 'bild.png' in source.report
    source.write('neu.md', '# Neu\n\n![Alt](alt.png)\n')
    source.commit('2026-01-01T00:00:00+01:00')
    source.write('neu.md', '# Neu\n\nOhne Bild\n')
    source.commit('2026-01-02T00:00:00+01:00')
    assert source.build()['pages'][0]['images'] == [] and '3 Bilder nur in älteren Fassungen' in source.report


def test_plain_markdown_without_git_history(source):
    source.history()
    (source.root / '.git').rename(source.root.parent / 'weg')
    source.write('neu/anleitung.md', '---\ntags: [a]\n---\n# Anleitung\n\nSiehe [Regeln](../garten/regeln.md) und [Archiv](../frueher.md).\n')
    source.mapping.write_text('source = "neu"\n[[pages]]\nkey = "neu"\npath = "neu/anleitung.md"\ntitle = "Anleitung"\nslug = "anleitung"\n'
                              'section = "Redaktion"\n[links]\n"frueher.md" = "alter-plan"\n')
    page = source.build('--without-history')['pages'][0]
    assert page['versions'] == [] and page['old_paths'] == []
    assert 'bioco-doc:alter-plan' in page['content'] and page['unresolved'] == ['../garten/regeln.md']
    assert 'tags' not in page['content']


def refused(source, *words, options=()):
    result = source.run(*options)
    assert result.returncode != 0 and not source.bundle.exists() and 'Traceback' not in result.stderr
    assert all(word in result.stderr for word in words), result.stderr


def test_directory_without_git_needs_the_option(source):
    source.history()
    (source.root / '.git').rename(source.root.parent / 'weg')
    refused(source, '--without-history')
    assert all(page['versions'] == [] for page in source.build('--without-history')['pages'])
    assert 'Ohne Git-Verlauf' in source.report


@pytest.mark.parametrize('kind', ['file', 'dangling link', 'empty directory', 'head', 'parent'])
def test_git_metadata_that_git_cannot_open_stops(source, kind):
    source.history()
    git = source.root / '.git'
    git.rename(source.root.parent / 'weg')
    message = ''  # the words depend on the version of Git
    if kind == 'file':  # a copied worktree
        git.write_text('gitdir: /nirgends/.git/worktrees/kopie\n')
    elif kind == 'dangling link':
        git.symlink_to('/nirgends')
    elif kind == 'empty directory':
        git.mkdir()
    elif kind == 'head':  # the branch is lost, and with it all commits
        (source.root.parent / 'weg').rename(git)
        (git / 'refs/heads/main').unlink()
        message = 'HEAD'
    else:
        (source.root.parent / '.git').write_text('gitdir: /nirgends\n')
    refused(source, 'Git: fatal', message)
    refused(source, '.git', options=['--without-history'])


def test_git_that_refuses_or_is_missing_stops(source, monkeypatch, tmp_path):
    source.history()
    # The machine may trust every directory.
    monkeypatch.setenv('GIT_CONFIG_NOSYSTEM', '1')
    monkeypatch.setenv('GIT_CONFIG_GLOBAL', '/dev/null')
    monkeypatch.setenv('GIT_TEST_ASSUME_DIFFERENT_OWNER', '1')
    refused(source, 'dubious ownership')
    monkeypatch.delenv('GIT_TEST_ASSUME_DIFFERENT_OWNER')
    monkeypatch.setenv('PATH', str(tmp_path))
    refused(source, "'git'")


def test_directory_inside_a_clone_stops(source):
    source.history()
    source.root = source.root / 'docs'
    source.mapping.write_text(source.mapping.read_text().replace('source = "beispiel"', 'source = "beispiel"\ndocs_dir = "."'))
    refused(source, 'oberste')


def test_environment_and_settings_do_not_change_the_history(source, monkeypatch, tmp_path):
    commits = source.history()
    source.git('config', 'diff.renameLimit', '1')
    for name in ('a.md', 'b.md'):
        source.write(name, edited(name * 9))
    source.commit('2026-02-01T00:00:00+01:00')
    for name in ('a.md', 'b.md'):
        source.git('mv', 'docs/' + name, 'docs/garten/' + name)
        source.write('garten/' + name, edited(name * 9) + 'Ergänzt.\n')
    source.commit('2026-02-02T00:00:00+01:00')
    (tmp_path / 'anders').mkdir()
    other = Source(tmp_path / 'anders')
    other.write('index.md', '# Fremd\n')
    other.write('garten/giessplan.md', '# Fremd\n')
    other.write('garten/regeln.md', '# Fremd\n')
    other.commit('2026-01-01T00:00:00+01:00')
    monkeypatch.setenv('GIT_DIR', str(other.root / '.git'))
    assert [entry['commit'] for entry in pages(source.build())['giessplan']['versions']] == commits
    monkeypatch.delenv('GIT_DIR')
    source.mapping.write_text(source.mapping.read_text().replace('"garten/regeln.md"', '"garten/a.md"'))
    assert len(pages(source.build())['regeln']['versions']) == 2


def move_without_commit(source):
    (source.root / 'docs/index.md').rename(source.root / 'docs/neu.md')
    source.mapping.write_text(source.mapping.read_text().replace('path = "index.md"', 'path = "neu.md"\nformer = "index.md"'))
    return 'docs/index.md', 'docs/neu.md'


def staged(source):
    source.write('index.md', '# Anders\n')
    source.git('add', '-A')
    source.write('index.md', '# Start\n\nZum [Plan](garten/giessplan.md) und [Nichts](fehlt.md).\n')
    return 'docs/index.md',


def untracked(source):
    source.write('garten/Grüne Beete.md', '# Neu\n')
    source.git('config', 'status.showUntrackedFiles', 'no')
    return 'docs/garten/Grüne Beete.md',


def ignored_page(source):
    (source.root / '.git/info').mkdir(exist_ok=True)
    (source.root / '.git/info/exclude').write_text('neu.md\n')
    source.write('neu.md', '# Neu\n')
    source.mapping.write_text(source.mapping.read_text().replace('path = "index.md"', 'path = "neu.md"'))
    return 'neu.md', 'nicht committet'


def only_ignored(source):
    """The last commit is empty, so nothing at all has a history."""
    source.git('rm', '-rq', 'docs')
    source.commit('2026-02-01T00:00:00+01:00')
    return ignored_page(source)


def hidden(flag):
    def change(source):
        source.git('update-index', flag, 'docs/garten/regeln.md')
        source.write('garten/regeln.md', '# Anders\n')
        return 'docs/garten/regeln.md',
    return change


def submodule(source):
    source.git('update-index', '--add', '--cacheinfo', '160000,' + source.git('rev-parse', 'HEAD') + ',docs/fremd')
    source.git('commit', '-qm', 'x', **{f'GIT_{who}_{what}': 'x@example.test' for who in ('AUTHOR', 'COMMITTER') for what in ('NAME', 'EMAIL')})
    (source.root / 'docs/fremd').mkdir()
    return 'docs/fremd', 'Submodul'


@pytest.mark.parametrize('change', [
    move_without_commit,
    lambda source: source.write('index.md', '# Anders\n') or ('docs/index.md',),
    staged,
    lambda source: (source.root / 'docs/index.md').unlink() or ('docs/index.md',),
    untracked, ignored_page, only_ignored, hidden('--assume-unchanged'), hidden('--skip-worktree'), submodule,
], ids=['moved', 'modified', 'staged', 'deleted', 'untracked', 'ignored page', 'only ignored', 'assume-unchanged', 'skip-worktree', 'submodule'])
def test_source_that_differs_from_its_last_commit_stops(source, change):
    source.history()
    refused(source, *change(source))


def test_ignored_files_that_are_no_pages_do_not_matter(source):
    source.history()
    (source.root / '.git/info').mkdir(exist_ok=True)
    (source.root / '.git/info/exclude').write_text('*.log\nentwurf.md\n')
    source.build()
    before = source.bundle.read_bytes(), source.report
    source.write('bau.log', 'x')
    source.write('entwurf.md', '# Entwurf\n')
    source.build()
    assert (source.bundle.read_bytes(), source.report) == before


@pytest.mark.parametrize('old, new, reason', [
    ('slug = "regeln"', 'slug = "start"', 'start'),
    ('slug = "regeln"', 'slug = "Mit Raum"', 'Mit Raum'),
    ('path = "garten/regeln.md"', 'path = "../../mapping.toml"', 'mapping.toml'),
    ('path = "garten/regeln.md"', 'path = "garten/keine.md"', 'keine.md'),
    ('archived = "2026-12-30"', 'archived = "2026-02-31"', '2026-02-31'),
    ('order = 3', 'reihenfolge = 3', 'reihenfolge'),
    ('order = 3', 'order = 3\nmerges = {}', 'unbekannte Angabe merges'),
    ('key = "regeln"', 'key = "start"', 'start'),
    ('key = "regeln"\n', '', 'key'),
    ('source = "beispiel"', 'source = "beispiel"\ndocs_dir = ".."', 'docs_dir'),
    ('source = "beispiel"', 'source = "beispiel"\ndocs_dir = "/etc"', 'docs_dir'),
    ('slug = "regeln"', 'slug = "' + 'a' * 201 + '"', '200'),
    ('title = "Regeln"', 'title = "' + 'a' * 201 + '"', '200'),
    ('successor = "regeln"', 'successor = "giessplan"', 'Nachfolgeseite'),
])
def test_wrong_mapping_stops_with_a_reason(source, old, new, reason):
    source.history()
    source.mapping.write_text(source.mapping.read_text().replace(old, new))
    result = source.run()
    assert result.returncode != 0 and reason in result.stderr and 'Traceback' not in result.stderr


def test_rename_that_git_misses_continues_by_mapping_and_is_named_without_it(source):
    source.history()
    (source.root / 'docs/index.md').unlink()
    source.write('willkommen.md', '# Willkommen\n\nGanz neu geschrieben.\n')
    source.commit('2026-02-01T00:00:00+01:00')
    source.mapping.write_text(source.mapping.read_text().replace('path = "index.md"', 'path = "willkommen.md"'))
    assert len(pages(source.build())['start']['versions']) == 1
    assert 'index.md' in source.report
    source.mapping.write_text(source.mapping.read_text().replace('path = "willkommen.md"', 'path = "willkommen.md"\nformer = "index.md"'))
    found = pages(source.build())
    assert [entry['title'] for entry in found['start']['versions']] == ['Start', 'Start', 'Willkommen']
    assert found['start']['old_paths'] == ['/willkommen/', '/']
    assert 'index.md' not in source.report
    assert 'bioco-doc:start' in found['giessplan']['content'], 'links to the former path still lead there'


def test_tabs_become_titled_parts(source):
    content = convert(source, '# Neu\n\n=== "Schritt 1"\n\n    Text\n\n    - Punkt\n\n=== "Schritt 2"\n\n    Ende\n')
    order = ['<strong>Schritt 1</strong>', '<p>Text</p>', '<li>Punkt</li>', '<strong>Schritt 2</strong>', '<p>Ende</p>']
    assert [content.index(part) for part in order] == sorted(content.index(part) for part in order)
    assert 'wp:code' not in content


def test_list_directly_below_a_sentence_is_a_list(source):
    content = convert(source, '# Neu\n\nZiel:\n* eins\n* zwei\n  weiter\n\nSchritte:\n1. drei\n\nIm Jahr\n2025. Ende\n\n```\nText\n- bleibt\n```\n')
    assert content.count('<ul') == content.count('<ol') == 1 and content.count('<li>') == 3
    assert '<p>Ziel:</p>' in content and '<li>zwei weiter</li>' in content and 'Text\n- bleibt' in content


def test_files_without_mapping_are_named(source):
    source.history()
    source.write('vergessen.md', '# Vergessen\n')
    source.commit('2026-02-01T00:00:00+01:00')
    source.build()
    assert 'vergessen.md' in source.report


def test_bundle_is_private_and_never_written_into_this_repository(source):
    source.history()
    source.build()
    assert source.bundle.stat().st_mode & 0o077 == 0
    inside = Path(__file__).with_name('paket-test.json')
    source.bundle = inside
    try:
        assert source.run().returncode != 0 and not inside.exists()
    finally:
        inside.unlink(missing_ok=True)


def test_key_stays_when_the_file_moves(source):
    source.history()
    before = pages(source.build())['regeln']['key']
    source.git('mv', 'docs/garten/regeln.md', 'docs/hausordnung.md')
    source.commit('2026-02-01T00:00:00+01:00')
    source.mapping.write_text(source.mapping.read_text().replace('garten/regeln.md', 'hausordnung.md'))
    page = pages(source.build())['regeln']
    assert page['key'] == before == 'regeln' and page['old_paths'] == ['/hausordnung/', '/garten/regeln/']


@pytest.mark.parametrize('git', [True, False])
@pytest.mark.parametrize('kind', ['file', 'directory', 'docs'])
def test_symbolic_links_never_lead_out_of_the_source(source, tmp_path, kind, git):
    secret = tmp_path / 'geheim'
    secret.mkdir()
    (secret / 'neu.md').write_text('# Geheim\n\nPasswort\n')
    docs = source.root / 'docs'
    path = 'neu.md'
    if kind == 'docs':
        docs.symlink_to(secret)
    else:
        docs.mkdir()
        (docs / 'neu.md' if kind == 'file' else docs / 'unter').symlink_to(secret / 'neu.md' if kind == 'file' else secret)
        path = 'neu.md' if kind == 'file' else 'unter/neu.md'
    source.mapping.write_text(f'source = "x"\n[[pages]]\nkey = "neu"\npath = "{path}"\ntitle = "Neu"\nslug = "neu"\nsection = "R"\n')
    if git:
        source.commit('2026-01-01T00:00:00+01:00')
    else:
        (source.root / '.git').rename(tmp_path / 'weg')
    result = source.run(*[] if git else ['--without-history'])
    assert result.returncode != 0 and ('Symbolische' in result.stderr or 'nicht gefunden: ' + path in result.stderr) and 'Traceback' not in result.stderr
    assert not source.bundle.exists()


def merge(source, date, *args):
    env = {f'GIT_{who}_{what}': value for who in ('AUTHOR', 'COMMITTER')
           for what, value in {'NAME': 'Ada Beispiel', 'EMAIL': 'a@example.test', 'DATE': date}.items()}
    source.git('merge', '-q', '--no-ff', '-m', 'merge', *args, **env)


def edited(text):
    return f'# Plan\n\n{text}\n\n' + ''.join(f'Beet {number} bekommt Wasser.\n\n' for number in range(1, 9))


def texts_of(page):
    return [re.search('<p>(.*?)</p>', entry['content'])[1] for entry in page['versions']]


def test_page_that_replaces_another_in_one_commit_keeps_its_own_history(source):
    source.history()
    path, later = 'garten/giessplan.md', 'garten/plan-neu.md'
    source.write(path, edited('Eins'))
    source.write(later, '# Kompost\n\n' + 'Fremder Text über Laub und Erde.\n' * 30)
    source.commit('2026-02-01T00:00:00+01:00')
    source.git('mv', '-f', 'docs/' + path, 'docs/' + later)
    source.commit('2026-02-02T00:00:00+01:00')
    source.mapping.write_text(source.mapping.read_text().replace(f'"{path}"', f'"{later}"'))
    assert texts_of(pages(source.build())['giessplan'])[3:] == ['Eins', 'Eins']


def test_former_page_may_be_gone_before_its_successor_appears(source):
    source.history()
    source.git('rm', '-q', 'docs/garten/regeln.md')
    source.commit('2026-02-01T00:00:00+01:00')
    source.write('hausordnung.md', '# Hausordnung\n\nGanz neu\n')
    source.commit('2026-02-02T00:00:00+01:00')
    mapping = source.mapping.read_text().replace('path = "garten/regeln.md"', 'path = "hausordnung.md"\nformer = "garten/regeln.md"')
    source.mapping.write_text(mapping)
    page = pages(source.build())['regeln']
    assert len(page['versions']) == 2 and 'Ganz neu' in page['versions'][1]['content'] and '/garten/regeln/' in page['old_paths']
    source.mapping.write_text(mapping.replace('former = "garten/regeln.md"', 'former = "garten/regel.md"'))
    result = source.run()
    assert result.returncode != 0 and 'former' in result.stderr and 'Traceback' not in result.stderr


def branch(source, name, path, text, day):
    source.git('checkout', '-q', '-b', name, 'main')
    source.write(path, text)
    source.commit(f'2026-02-{day:02}T00:00:00+01:00')
    source.git('checkout', '-q', 'main')


@pytest.mark.parametrize('paths', [['garten/giessplan.md'], ['../werkzeug.txt'], ['garten/giessplan.md', 'garten/regeln.md']],
                         ids=['page', 'other file only', 'octopus'])
def test_history_with_a_merge_is_refused(source, paths):
    source.history()
    for number, path in enumerate(paths, 1):
        branch(source, f'zweig{number}', path, edited(f'Zweig {number}'), number)
    if '..' not in paths[0]:
        source.write('index.md', '# Start\n\nNeu\n')
        source.commit('2026-02-10T00:00:00+01:00')
    merge(source, '2026-02-20T00:00:00+01:00', *[f'zweig{number}' for number, _ in enumerate(paths, 1)])
    commit = source.git('rev-parse', 'HEAD')
    assert len(source.git('rev-list', '--parents', '-n1', 'HEAD').split()) == len(paths) + 2
    # The merge stays in the history, also when every page changes afterwards.
    source.write('garten/giessplan.md', edited('Danach'))
    source.commit('2026-02-21T00:00:00+01:00')
    result = source.run()
    assert result.returncode != 0 and commit in result.stderr and 'linear' in result.stderr
    assert 'Traceback' not in result.stderr and not source.bundle.exists()


def test_merge_on_another_branch_does_not_matter(source):
    source.history()
    branch(source, 'zweig', 'garten/giessplan.md', edited('Zweig'), 1)
    source.git('checkout', '-q', '-b', 'fertig')
    merge(source, '2026-02-20T00:00:00+01:00', 'zweig')
    source.git('checkout', '-q', 'main')
    assert len(pages(source.build())['giessplan']['versions']) == 3


@pytest.mark.parametrize('kind', ['replace', 'grafts', 'shallow'])
def test_clone_that_hides_commits_is_refused(source, kind):
    commits = source.history()
    branch(source, 'zweig', 'garten/giessplan.md', edited('Zweig'), 1)
    merge(source, '2026-02-20T00:00:00+01:00', 'zweig')
    head = source.git('rev-parse', 'HEAD')
    if kind == 'replace':
        source.git('replace', '--graft', head, commits[-1])
    elif kind == 'grafts':
        (source.root / '.git/info').mkdir(exist_ok=True)
        (source.root / '.git/info/grafts').write_text(f'{head} {commits[-1]}\n')
    else:
        (source.root / '.git/shallow').write_text(head + '\n')
    assert source.git('rev-list', '--merges', 'HEAD') == '', 'the merge is hidden'
    result = source.run()
    assert result.returncode != 0 and 'klonen' in result.stderr and not source.bundle.exists()


def test_unrelated_page_that_was_at_the_later_path_is_no_version(source):
    source.history()
    path, later = 'garten/giessplan.md', 'garten/plan-neu.md'
    source.write(path, edited('Eins'))
    source.write(later, '# Kompost\n\nFremder Text\n')
    source.commit('2026-02-01T00:00:00+01:00')
    source.git('rm', '-q', 'docs/' + later)
    source.commit('2026-02-02T00:00:00+01:00')
    source.git('mv', 'docs/' + path, 'docs/' + later)
    source.commit('2026-02-03T00:00:00+01:00')
    source.mapping.write_text(source.mapping.read_text().replace(f'"{path}"', f'"{later}"'))
    assert texts_of(pages(source.build())['giessplan'])[3:] == ['Eins', 'Eins']


def test_history_of_a_page_begins_when_it_was_added_again(source):
    source.history()
    source.git('rm', '-q', 'docs/garten/giessplan.md')
    source.commit('2026-02-01T00:00:00+01:00')
    source.write('garten/giessplan.md', edited('Wieder da'))
    # An older date must not change the order.
    commits = [source.commit('2026-01-02T00:00:00+01:00')]
    source.write('garten/giessplan.md', edited('Danach'))
    commits.append(source.commit('2026-01-01T00:00:00+01:00'))
    page = pages(source.build())['giessplan']
    assert texts_of(page) == ['Wieder da', 'Danach'] and [entry['commit'] for entry in page['versions']] == commits


@pytest.mark.parametrize('pages_entry', ['[pages]\npath = "index.md"\n', 'pages = "index.md"\n', 'pages = ["index.md"]\n'])
def test_wrongly_typed_pages_stop_with_a_reason(source, pages_entry):
    source.write('index.md', '# Start\n')
    source.mapping.write_text('source = "beispiel"\n' + pages_entry)
    result = source.run()
    assert result.returncode != 0 and '[[pages]]' in result.stderr and 'Traceback' not in result.stderr


@pytest.mark.parametrize('text', ['# ' + 'a' * 201 + '\n\nText\n', '# Start\n\n' + 'a' * 1_048_600 + '\n'], ids=['title', 'text'])
def test_old_version_beyond_the_limits_of_the_import_stops_with_its_commit(source, text):
    source.history()
    source.write('index.md', text)
    commit = source.commit('2026-02-01T00:00:00+01:00')
    source.write('index.md', '# Start\n\nKurz\n')
    source.commit('2026-02-02T00:00:00+01:00')
    result = source.run()
    assert result.returncode != 0 and 'index.md' in result.stderr and commit[:7] in result.stderr and not source.bundle.exists()


@pytest.mark.parametrize('length, works', [(198, True), (199, False)])
def test_former_address_beyond_the_limit_of_the_import_stops(source, length, works):
    source.history()
    source.git('mv', 'docs/index.md', f'docs/{"a" * length}.md')
    source.commit('2026-02-01T00:00:00+01:00')
    source.git('mv', f'docs/{"a" * length}.md', 'docs/index.md')
    source.commit('2026-02-02T00:00:00+01:00')
    if works:
        assert f'/{"a" * length}/' in pages(source.build())['start']['old_paths']
    else:
        refused(source, 'index.md', f'/{"a" * length}/', '200')


def test_section_with_the_anchor_of_a_title_stays_reachable(source):
    source.history()  # the title was "Start" until now
    source.write('index.md', '# Neu\n\n[Abschnitt](#start) [Titel](#neu)\n\n## Start\n\nText\n')
    source.write('garten/regeln.md', '# Regeln\n\n[Dort](../index.md#start) [Oben](../index.md#neu)\n')
    source.commit('2026-02-01T00:00:00+01:00')
    built = pages(source.build())
    assert 'href="#start">Abschnitt' in built['start']['content'] and f'href="#{TOP}">Titel' in built['start']['content']
    assert 'href="bioco-doc:start#start">Dort' in built['regeln']['content'] and f'href="bioco-doc:start#{TOP}">Oben' in built['regeln']['content']
    assert convert(source, '# A\n\n## Inhalt\n').count(f'id="{TOP}"') == 0


def test_links_to_the_title_lead_to_the_top_of_the_page(source):
    source.history()
    source.write('index.md', '# Start\n\n[Oben](#start) [Regeln](garten/regeln.md#regeln) [Punkt](garten/regeln.md#die-regel)\n')
    source.commit('2026-02-01T00:00:00+01:00')
    page = pages(source.build())['start']
    assert '<a href="#seitenanfang">Oben</a>' in page['content'] and '<a href="bioco-doc:regeln#seitenanfang">Regeln</a>' in page['content']
    assert 'bioco-doc:regeln#die-regel' in page['content'] and page['unresolved'] == []
    assert page['content'] == page['versions'][-1]['content']


def test_absolute_links_to_the_old_site_lead_to_the_new_page(source):
    source.history()
    source.write('index.md', '# Start\n\n[Neu](https://alt.example.test/garten/regeln/#die-regel) [Früher](http://alt.example.test/plan/) '
                             '[Weg](https://alt.example.test/weg/) <https://alt.example.test/garten/regeln/>\n')
    source.commit('2026-02-01T00:00:00+01:00')
    page = pages(source.build())['start']
    assert '"bioco-doc:regeln#die-regel">Neu<' in page['content'] and '"bioco-doc:giessplan">Früher<' in page['content']
    assert '"bioco-doc:regeln">https' in page['content']
    assert page['unresolved'] == ['https://alt.example.test/weg/']


def test_spaces_in_code_and_between_words_stay(source):
    content = convert(source, '# Neu\n\nText `a  b`  Ende\n\n- **eins** *zwei* `drei`\n- vier\n  fünf\n- **sechs** [sieben](#x)\n    - acht\n')
    assert '<p>Text <code>a  b</code> Ende</p>' in content
    assert '<li><strong>eins</strong> <em>zwei</em> <code>drei</code></li>' in content
    assert '<li>vier fünf</li>' in content and '<strong>sechs</strong> <a href="#x">sieben</a><!-- wp:list' in content


def test_code_block_directly_below_a_sentence_is_a_block(source):
    content = convert(source, '# Neu\n\nBeispiel:\n```json\n{\n  "a": 1\n}\n```\n\nIm `Text\numbrochen`\n')
    assert '<p>Beispiel:</p>' in content and '<code>{\n  "a": 1\n}</code></pre>' in content
    assert '<code>Text umbrochen</code>' in content
