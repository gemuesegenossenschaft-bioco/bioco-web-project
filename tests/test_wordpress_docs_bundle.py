"""The local tool that turns a Markdown checkout into one import bundle (#357)."""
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
    assert source.build()['pages'][0]['images'] == [] and '1 Bilder nur in älteren Fassungen' in source.report


def test_plain_markdown_without_git_history(source):
    source.history()
    source.write('neu/anleitung.md', '---\ntags: [a]\n---\n# Anleitung\n\nSiehe [Regeln](../garten/regeln.md) und [Archiv](../frueher.md).\n')
    source.mapping.write_text('source = "neu"\n[[pages]]\nkey = "neu"\npath = "neu/anleitung.md"\ntitle = "Anleitung"\nslug = "anleitung"\n'
                              'section = "Redaktion"\n[links]\n"frueher.md" = "alter-plan"\n')
    page = source.build()['pages'][0]
    assert page['versions'] == [] and page['old_paths'] == []
    assert 'bioco-doc:alter-plan' in page['content'] and page['unresolved'] == ['../garten/regeln.md']
    assert 'tags' not in page['content']


def test_directory_without_git(tmp_path):
    source = Source(tmp_path)
    (source.root / '.git').rename(tmp_path / 'weg')
    assert '<p>Text</p>' in convert(source, '# Neu\n\nText\n')


def test_uncommitted_change_of_a_page_with_history_stops(source):
    source.history()
    source.write('index.md', '# Anders\n')
    result = source.run()
    assert result.returncode != 0 and 'index.md' in result.stderr and not source.bundle.exists()


@pytest.mark.parametrize('old, new, reason', [
    ('slug = "regeln"', 'slug = "start"', 'start'),
    ('slug = "regeln"', 'slug = "Mit Raum"', 'Mit Raum'),
    ('path = "garten/regeln.md"', 'path = "../../mapping.toml"', 'mapping.toml'),
    ('path = "garten/regeln.md"', 'path = "garten/keine.md"', 'keine.md'),
    ('archived = "2026-12-30"', 'archived = "2026-02-31"', '2026-02-31'),
    ('order = 3', 'reihenfolge = 3', 'reihenfolge'),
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
    result = source.run()
    assert result.returncode != 0 and ('Symbolische' in result.stderr or 'nicht gefunden: ' + path in result.stderr) and 'Traceback' not in result.stderr
    assert not source.bundle.exists()


def test_merge_with_its_own_text_is_a_version_in_defined_order(source):
    source.history()
    path = 'garten/giessplan.md'
    source.git('checkout', '-q', '-b', 'zweig')
    source.write(path, '# Plan\n\nVom Zweig\n')
    source.commit('2026-02-01T00:00:00+01:00')
    source.git('checkout', '-q', 'main')
    source.write(path, '# Plan\n\nVom Hauptzweig\n')
    source.commit('2026-02-02T00:00:00+01:00')
    env = {f'GIT_{who}_{what}': value for who in ('AUTHOR', 'COMMITTER')
           for what, value in {'NAME': 'Ada Beispiel', 'EMAIL': 'a@example.test', 'DATE': '2026-02-03T00:00:00+01:00'}.items()}
    source.git('merge', '-q', '--no-ff', '-s', 'ours', '--no-commit', 'zweig', **env)
    source.write(path, '# Plan\n\nBeides vereint\n')
    source.git('commit', '-qam', 'merge', **env)
    source.write(path, '# Plan\n\nDanach\n')
    source.commit('2026-02-04T00:00:00+01:00')
    texts = [re.search('<p>(.*?)</p>', entry['content'])[1] for entry in pages(source.build())['giessplan']['versions']]
    assert texts[3:] == ['Vom Zweig', 'Vom Hauptzweig', 'Beides vereint', 'Danach']


@pytest.mark.parametrize('after', [[], ['Danach']])
def test_merge_that_takes_the_older_side_ends_the_history_with_the_live_text(source, after):
    """In date order the text of the side that lost comes last. The merge brings the other one back."""
    source.history()
    path = 'garten/giessplan.md'
    source.git('checkout', '-q', '-b', 'zweig')
    source.git('checkout', '-q', 'main')
    source.write(path, '# Plan\n\nVom Hauptzweig\n')
    source.commit('2026-02-01T00:00:00+01:00')
    source.git('checkout', '-q', 'zweig')
    source.write(path, '# Plan\n\nVom Zweig\n')
    source.commit('2026-02-02T00:00:00+01:00')
    source.git('checkout', '-q', 'main')
    env = {f'GIT_{who}_{what}': value for who in ('AUTHOR', 'COMMITTER')
           for what, value in {'NAME': 'Ada Beispiel', 'EMAIL': 'a@example.test', 'DATE': '2026-02-03T00:00:00+01:00'}.items()}
    source.git('merge', '-q', '--no-ff', '-s', 'ours', '-m', 'merge', 'zweig', **env)
    merge = source.git('rev-parse', 'HEAD')
    for text in after:
        source.write(path, f'# Plan\n\n{text}\n')
        source.commit('2026-02-04T00:00:00+01:00')
    built = pages(source.build())
    texts = [re.search('<p>(.*?)</p>', entry['content'])[1] for entry in built['giessplan']['versions']]
    assert texts[3:] == ['Vom Hauptzweig', 'Vom Zweig', 'Vom Hauptzweig', *after]
    assert built['giessplan']['versions'][5]['commit'] == merge
    assert built['giessplan']['content'] == built['giessplan']['versions'][-1]['content']
    # Pages that the merge did not touch get no version from it.
    assert [len(built[slug]['versions']) for slug in ('start', 'regeln')] == [2, 1]


def merge(source, date, *args):
    env = {f'GIT_{who}_{what}': value for who in ('AUTHOR', 'COMMITTER')
           for what, value in {'NAME': 'Ada Beispiel', 'EMAIL': 'a@example.test', 'DATE': date}.items()}
    source.git('merge', '-q', '--no-ff', '-m', 'merge', *args, **env)


def edited(text):
    return f'# Plan\n\n{text}\n\n' + ''.join(f'Beet {number} bekommt Wasser.\n\n' for number in range(1, 9))


def texts_of(page):
    return [re.search('<p>(.*?)</p>', entry['content'])[1] for entry in page['versions']]


@pytest.mark.parametrize('side', ['2026-02-02', '2026-02-20'])
def test_unrelated_page_at_the_later_path_is_no_version(source, side):
    """Another page once lived where this one was moved to, on a branch before or beside the move."""
    source.history()
    path, later = 'garten/giessplan.md', 'garten/plan-neu.md'
    source.write(path, edited('Eins'))
    source.commit('2026-02-01T00:00:00+01:00')
    source.git('checkout', '-q', '-b', 'zweig')
    source.write(later, '# Kompost\n\nFremder Text\n')
    source.commit(side + 'T00:00:00+01:00')
    if side == '2026-02-20':
        source.git('rm', '-q', 'docs/' + later)
        source.commit('2026-02-21T00:00:00+01:00')
    source.git('checkout', '-q', 'main')
    source.write(path, edited('Zwei'))
    source.commit('2026-02-03T00:00:00+01:00')
    if side == '2026-02-02':
        merge(source, '2026-02-04T00:00:00+01:00', 'zweig')
        source.git('rm', '-q', 'docs/' + later)
        source.commit('2026-02-05T00:00:00+01:00')
    source.git('mv', 'docs/' + path, 'docs/' + later)
    source.commit('2026-02-06T00:00:00+01:00')
    if side == '2026-02-20':
        merge(source, '2026-02-22T00:00:00+01:00', 'zweig')
    source.mapping.write_text(source.mapping.read_text().replace(f'"{path}"', f'"{later}"'))
    page = pages(source.build())['giessplan']
    assert texts_of(page)[3:] == ['Eins', 'Zwei', 'Zwei'] and 'Fremder Text' not in str(page)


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


def test_merge_of_two_different_pages_stops_with_the_commit(source):
    source.history()
    source.write('garten/a.md', edited('Eins'))
    source.write('garten/b.md', '# Kompost\n\n' + 'Fremder Text über Laub und Erde.\n' * 30)
    both = source.commit('2026-02-01T00:00:00+01:00')
    source.git('checkout', '-q', '-b', 'zweig')
    source.git('mv', 'docs/garten/b.md', 'docs/garten/c.md')
    source.git('rm', '-q', 'docs/garten/a.md')
    source.commit('2026-02-02T00:00:00+01:00')
    source.git('checkout', '-q', 'main')
    source.git('mv', 'docs/garten/a.md', 'docs/garten/c.md')
    source.commit('2026-02-03T00:00:00+01:00')
    merge(source, '2026-02-04T00:00:00+01:00', '-s', 'ours', 'zweig')
    source.mapping.write_text(source.mapping.read_text().replace('"garten/giessplan.md"', '"garten/c.md"'))
    commit = source.git('rev-parse', 'HEAD')
    result = source.run()
    assert result.returncode != 0 and commit in result.stderr and 'Ursprung' in result.stderr and not source.bundle.exists()
    mapping = source.mapping.read_text()
    # Even if the mapping names both: one commit cannot hold two earlier versions of a page.
    source.mapping.write_text(mapping.replace('title = "Giessplan (alt)"', f'title = "Giessplan (alt)"\nmerges = {{ "{commit}" = [1, 2] }}'))
    result = source.run()
    assert result.returncode != 0 and both in result.stderr and 'zwei Seiten' in result.stderr
    source.mapping.write_text(mapping.replace('title = "Giessplan (alt)"', f'title = "Giessplan (alt)"\nmerges = {{ "{commit}" = [1] }}'))
    assert texts_of(pages(source.build())['giessplan']) == ['Eins', 'Eins']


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


def test_page_edited_on_one_branch_and_moved_on_the_other_keeps_all_versions(source):
    source.history()
    path, later = 'garten/giessplan.md', 'garten/plan-neu.md'
    source.write(path, edited('Eins'))
    source.commit('2026-02-01T00:00:00+01:00')
    source.git('checkout', '-q', '-b', 'zweig')
    source.git('mv', 'docs/' + path, 'docs/' + later)
    source.commit('2026-02-02T00:00:00+01:00')
    source.git('checkout', '-q', 'main')
    source.write(path, edited('Zwei'))
    source.commit('2026-02-03T00:00:00+01:00')
    merge(source, '2026-02-04T00:00:00+01:00', 'zweig')
    source.mapping.write_text(source.mapping.read_text().replace(f'"{path}"', f'"{later}"'))
    assert texts_of(pages(source.build())['giessplan'])[3:] == ['Eins', 'Eins', 'Zwei', 'Zwei']


# Two pages that were added independently at the same path, and what the merge may make of it.
BRANCHES = ('zweig', 'zweig2')
GUIDE = 'garten/anleitung.md'


def commits_on(source, branch, day, *steps):
    """One commit per step on a branch. A step maps paths to texts, None removes the file."""
    source.git('checkout', '-q', branch)
    for step in steps:
        for path, text in step.items():
            source.git('rm', '-q', 'docs/' + path) if text is None else source.write(path, text)
        source.commit(f'2026-02-{day:02}T00:00:00+01:00')
        day += 1


def merge_as(source, text, *branches, path=GUIDE, gone=None):
    """Merges without help of Git: afterwards the page has exactly this text."""
    source.git('checkout', '-q', 'main')
    merge(source, '2026-02-20T00:00:00+01:00', '-s', 'ours', '--no-commit', *branches)
    source.write(path, text)
    if gone:
        (source.root / 'docs' / gone).unlink()
    source.git('add', '-A')
    env = {f'GIT_{who}_{what}': value for who in ('AUTHOR', 'COMMITTER')
           for what, value in {'NAME': 'Ada Beispiel', 'EMAIL': 'a@example.test', 'DATE': '2026-02-20T00:00:00+01:00'}.items()}
    source.git('commit', '-q', '--allow-empty', '-m', 'merge', **env)
    return source.git('rev-parse', 'HEAD')


def map_guide(source, extra='', path=GUIDE):
    source.mapping.write_text(f'source = "x"\n[[pages]]\nkey = "a"\npath = "{path}"\ntitle = "A"\nslug = "a"\nsection = "Garten"\n{extra}')


OURS, THEIRS = edited('Giessen eins'), '# Kompost\n\nLaub eins\n\n' + 'Fremder Text über Laub und Erde.\n\n' * 9


def two_guides(source, side=(THEIRS, THEIRS.replace('Laub eins', 'Laub zwei'))):
    source.history()
    for branch in BRANCHES:
        source.git('branch', branch)
    commits_on(source, 'main', 1, {GUIDE: OURS}, {GUIDE: edited('Giessen zwei')})
    commits_on(source, 'zweig', 5, *({GUIDE: text} for text in side))


@pytest.mark.parametrize('kept, choice, texts', [
    (edited('Giessen zwei'), '[1]', ['Giessen eins', 'Giessen zwei']),
    (THEIRS.replace('Laub eins', 'Laub zwei'), '[2]', ['Laub eins', 'Laub zwei']),
    (edited('Giessen und Laub'), '[1]', ['Giessen eins', 'Giessen zwei', 'Giessen und Laub']),
    (edited('Giessen und Laub'), '[1, 2]', ['Giessen eins', 'Giessen zwei', 'Laub eins', 'Laub zwei', 'Giessen und Laub']),
], ids=['main kept', 'other side kept', 'mixed', 'mixed, both named'])
def test_pages_added_independently_are_never_mixed_without_the_mapping(source, kept, choice, texts):
    two_guides(source)
    commit = merge_as(source, kept, 'zweig')
    map_guide(source)
    result = source.run()
    assert result.returncode != 0 and not source.bundle.exists() and 'Traceback' not in result.stderr
    assert commit in result.stderr and 'merges' in result.stderr
    map_guide(source, f'merges = {{ "{commit}" = {choice} }}\n')
    assert texts_of(source.build()['pages'][0]) == texts


def test_ambiguous_merge_below_another_one_stops_too(source):
    two_guides(source)
    commit = merge_as(source, edited('Giessen zwei'), 'zweig')
    commits_on(source, 'zweig', 21, {GUIDE: THEIRS.replace('Laub eins', 'Laub drei')})
    source.git('checkout', '-q', 'main')
    merge(source, '2026-02-22T00:00:00+01:00', '-s', 'ours', 'zweig')
    map_guide(source)
    result = source.run()
    assert result.returncode != 0 and commit in result.stderr


@pytest.mark.parametrize('related', [True, False])
def test_merge_of_three_branches_needs_one_origin_for_all(source, related):
    source.history()
    if related:
        commits_on(source, 'main', 1, {GUIDE: OURS})
    for branch in BRANCHES:
        source.git('branch', branch)
    if not related:
        commits_on(source, 'main', 1, {GUIDE: OURS})
        # The first two share their origin, the third is another page.
        source.git('branch', '-f', 'zweig')
    commits_on(source, 'zweig', 5, {GUIDE: edited('Giessen zwei')})
    commits_on(source, 'zweig2', 6, {GUIDE: edited('Giessen drei') if related else THEIRS})
    commits_on(source, 'main', 7, {GUIDE: edited('Giessen vier')})
    commit = merge_as(source, edited('Giessen vier'), *BRANCHES)
    map_guide(source)
    if related:
        assert texts_of(source.build()['pages'][0]) == ['Giessen eins', 'Giessen zwei', 'Giessen drei', 'Giessen vier']
        return
    result = source.run()
    assert result.returncode != 0 and commit in result.stderr
    map_guide(source, f'merges = {{ "{commit}" = [1, 2] }}\n')
    assert texts_of(source.build()['pages'][0]) == ['Giessen eins', 'Giessen zwei', 'Giessen vier']


def test_same_page_added_on_both_branches_has_one_origin(source):
    """A cherry-pick: other commit, same file."""
    two_guides(source, (OURS, edited('Giessen drei')))
    merge_as(source, edited('Giessen vier'), 'zweig')
    map_guide(source)
    assert texts_of(source.build()['pages'][0]) == ['Giessen eins', 'Giessen zwei', 'Giessen eins', 'Giessen drei', 'Giessen vier']


def test_empty_file_proves_no_common_origin(source):
    source.history()
    source.git('branch', 'zweig')
    commits_on(source, 'main', 1, {GUIDE: ''}, {GUIDE: OURS})
    commits_on(source, 'zweig', 5, {GUIDE: ''}, {GUIDE: THEIRS})
    commit = merge_as(source, OURS, 'zweig')
    map_guide(source)
    assert commit in source.run().stderr


def test_move_that_the_merge_hides_keeps_the_versions_of_both_sides(source):
    """One side moves and rewrites the page. Compared with the other side alone, Git sees no move."""
    source.history()
    later = 'garten/neu.md'
    commits_on(source, 'main', 1, {GUIDE: OURS})
    source.git('checkout', '-q', '-b', 'zweig')
    source.git('mv', 'docs/' + GUIDE, 'docs/' + later)
    source.commit('2026-02-05T00:00:00+01:00')
    commits_on(source, 'zweig', 6, {later: THEIRS})
    commits_on(source, 'main', 7, {GUIDE: edited('Giessen zwei')})
    merge_as(source, THEIRS, 'zweig', path=later, gone=GUIDE)
    map_guide(source, path=later)
    assert texts_of(source.build()['pages'][0]) == ['Giessen eins', 'Giessen eins', 'Laub eins', 'Giessen zwei', 'Laub eins']


@pytest.mark.parametrize('value', ['"x"', '{ abc = [1] }', '{ "COMMIT" = [3] }', '{ "COMMIT" = [] }', '{ "COMMIT" = [true] }', '{ "COMMIT" = [1, 1] }', '{ "OTHER" = [1] }'])
def test_wrong_choice_of_parents_stops_with_a_reason(source, value):
    two_guides(source)
    other = source.git('rev-parse', 'zweig')
    commit = merge_as(source, OURS, 'zweig')
    map_guide(source, 'merges = ' + value.replace('COMMIT', commit).replace('OTHER', other) + '\n')
    result = source.run()
    assert result.returncode != 0 and 'merges' in result.stderr and 'Traceback' not in result.stderr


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


def test_section_with_the_anchor_of_a_title_stays_reachable(source):
    source.history()  # the title was "Start" until now
    source.write('index.md', '# Neu\n\n[Abschnitt](#start) [Titel](#neu)\n\n## Start\n\nText\n')
    source.write('garten/regeln.md', '# Regeln\n\n[Dort](../index.md#start) [Oben](../index.md#neu)\n')
    source.commit('2026-02-01T00:00:00+01:00')
    built = pages(source.build())
    assert 'href="#start">Abschnitt' in built['start']['content'] and f'href="#{TOP}">Titel' in built['start']['content']
    assert 'href="bioco-doc:start#start">Dort' in built['regeln']['content'] and f'href="bioco-doc:start#{TOP}">Oben' in built['regeln']['content']
    template = (Path(__file__).resolve().parents[1] / 'wordpress/web/app/mu-plugins/bioco-docs/template.php').read_text()
    assert f'<main id="{TOP}">' in template and convert(source, '# A\n\n## Inhalt\n').count(f'id="{TOP}"') == 0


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
