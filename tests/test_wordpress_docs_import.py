"""Import of Markdown pages with their Git history into a real WordPress (#357). See tests/README.md."""
from contextlib import nullcontext
from html import unescape
import json
import re
import subprocess
import threading
import time
import uuid

import pytest

from docs_import_source import Source
from wordpress_docs_site import PASSWORD, Client, create, docs_site, png, unavailable, upload as upload_file

site = pytest.fixture(scope='module')(docs_site)
SCREEN = '/wp-admin/edit.php?post_type=bioco_doc&page=bioco-docs-import'
ROUTE = '/wp/v2/bioco-docs'


@pytest.fixture
def source(tmp_path):
    """Every test imports its own pages, so all of them share one site."""
    source = Source(tmp_path)
    source.tag = 't' + uuid.uuid4().hex[:6]
    source.commits = source.history()
    mapping = source.mapping.read_text().replace('"beispiel"', f'"{source.tag}"')
    mapping = re.sub(r'(slug|successor) = "(\w+)"', rf'\1 = "{source.tag}-\2"', mapping)
    source.mapping.write_text(mapping)
    source.build()
    return source


def upload(client, content, nonce=None):
    if isinstance(content, dict):
        content = json.dumps(content)
    nonce = nonce or field(client.get(SCREEN).text, '_wpnonce')
    boundary = 'x' + uuid.uuid4().hex
    parts = [f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'
             for name, value in {'_wpnonce': nonce, 'schritt': 'vorschau'}.items()]
    parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="paket"; filename="p.json"\r\n'
                 f'Content-Type: application/json\r\n\r\n{content}\r\n--{boundary}--\r\n')
    return client.request('POST', SCREEN, headers={'Content-Type': 'multipart/form-data; boundary=' + boundary},
                          body=''.join(parts).encode())


def field(html, name):
    match = re.search(rf'name="{name}" value="([^"]*)"', html)
    assert match, html[-3000:]
    return unescape(match[1])


def rows(html):
    """Table of preview or result: address -> action and all text of the row."""
    found = {}
    for row in re.findall(r'<tr data-seite="([^"]+)" data-aktion="([^"]+)">(.*?)</tr>', html, re.S):
        found[row[0].split('-', 1)[1]] = (row[1], ' '.join(unescape(re.sub(r'<[^>]+>', ' ', row[2])).split()))
    return found


def preview(client, bundle):
    response = upload(client, bundle)
    assert response.status == 302, response.text[:3000]
    return client.get(SCREEN).text


def actions(html):
    return {slug: action for slug, (action, _) in rows(html).items()}


def apply(client, bundle):
    html = preview(client, bundle)
    response = client.request('POST', SCREEN, {
        'schritt': 'import', 'pruefsumme': field(html, 'pruefsumme'), '_wpnonce': re.findall(r'name="_wpnonce" value="(\w+)"', html)[0]})
    assert response.status == 302, response.text[:3000]
    return client.get(SCREEN).text


def page_id(site, source, slug):
    found = site.sql(f"SELECT ID FROM wp_posts WHERE post_type = 'bioco_doc' AND post_name = '{source.tag}-{slug}'")
    assert len(found) == 1
    return int(found[0]['ID'])


def versions(site, page):
    """Oldest first, as WordPress orders them."""
    return json.loads(site.php(f"""echo json_encode(array_values(array_map(fn($r) => [
        'id' => $r->ID, 'title' => $r->post_title, 'content' => $r->post_content, 'date' => $r->post_date_gmt,
        'meta' => array_map(fn($v) => $v[0], get_metadata('post', $r->ID)), 'author' => $r->post_author,
    ], wp_get_post_revisions({page}, ['order' => 'ASC']))));"""))


def everything(site, source):
    """All pages and versions of one source without numbers and times, to compare two runs."""
    return json.loads(site.php(f"""global $wpdb; $out = [];
        $ids = $wpdb->get_col("SELECT post_id FROM wp_postmeta JOIN wp_posts ON ID = post_id WHERE meta_key = '_bioco_doc_source' AND meta_value LIKE '{source.tag}:%' AND post_status <> 'auto-draft' ORDER BY meta_value");
        foreach ($ids as $id) {{
            $p = get_post($id); $one = [$p->post_title, $p->post_content, $p->post_name, $p->post_status];
            $meta = get_post_meta($id); ksort($meta); foreach ($meta as $k => $v) if ($k[0] === '_') {{ sort($v); $one[$k] = $v; }}
            foreach (wp_get_post_revisions($id, ['order' => 'ASC']) as $r) {{
                $meta = get_metadata('post', $r->ID); ksort($meta);
                $one['versions'][] = [$r->post_title, $r->post_content, $r->post_author, $meta];
            }}
            $out[] = $one;
        }}
        echo json_encode($out);"""))


def test_preview_is_the_default_and_writes_nothing(site, source):
    admin = site.client('administrator')
    before = site.sql('SELECT COUNT(*) n FROM wp_posts')
    html = preview(admin, source.build())
    found = rows(html)
    assert {slug: row[0] for slug, row in found.items()} == {'start': 'neu', 'giessplan': 'neu', 'regeln': 'neu'}
    assert '3 Fassungen' in found['giessplan'][1] and 'fehlt.md' in found['start'][1]
    assert site.sql('SELECT COUNT(*) n FROM wp_posts') == before
    assert not (site.content / 'uploads').exists() or not list((site.content / 'uploads').rglob('*.json'))


def test_git_versions_carry_date_author_and_commit_in_order(site, source):
    admin = site.client('administrator')
    html = apply(admin, source.build())
    assert actions(html) == {'start': 'neu', 'giessplan': 'neu', 'regeln': 'neu'}
    page = page_id(site, source, 'giessplan')
    history = versions(site, page)
    assert [entry['title'] for entry in history] == ['Giessplan', 'Giessplan', 'Giessplan neu', 'Giessplan (alt)']
    assert [entry['date'] for entry in history[:3]] == ['2025-10-23 07:00:00', '2025-11-28 09:00:00', '2026-01-30 07:00:00']
    assert [entry['author'] for entry in history] == ['0'] * 4
    assert [entry['meta'].get('_bioco_doc_version_user') for entry in history[:3]] == ['0', '0', '0'], 'never matched to an account'

    reader = site.client('subscriber')
    data = revision_data(reader, history[1]['id'])
    assert [entry['author']['name'] for entry in data] == [
        f'Ada Beispiel (Git {source.commits[0][:7]})', f'administrator (Git {source.commits[1][:7]})',
        f'Ada Beispiel (Git {source.commits[2][:7]})', 'administrator']
    assert all(entry['author']['id'] == 0 for entry in data[:3])
    assert 'October 23, 2025' in data[0]['date'] or 'Oct 23, 2025' in data[0]['date']
    shown = reader.get(f'/wp-admin/revision.php?from={history[0]["id"]}&to={history[1]["id"]}').text
    assert source.commits[1] in shown and 'Zweite' in shown

    # The rest of the page: one mapped to its present title, one unchanged since Git.
    rules = versions(site, page_id(site, source, 'regeln'))
    assert len(rules) == 1, 'no extra version if the last one from Git is the page'
    view = reader.get(f'/dokumentation/{source.tag}-regeln/').text
    assert 'Geändert am 30.01.2026' in view and 'von Ada Beispiel' in view


def revision_data(client, version):
    text = client.get(f'/wp-admin/revision.php?revision={version}').text
    return json.JSONDecoder().raw_decode(text[text.index('_wpRevisionsSettings = ') + 23:])[0]['revisionData']


def test_reading_view_shows_blocks_links_and_archive_notice(site, source):
    apply(site.client('administrator'), source.build())
    reader = site.client('subscriber')
    rules = reader.get(f'/dokumentation/{source.tag}-regeln/').text
    assert rules.count('id="seitenanfang"') == 1 and '<main id="seitenanfang">' in rules, 'links to a title lead here'
    article = rules.split('<article>')[1].split('</article>')[0]
    assert '<script' not in article and '&lt;script&gt;' in article
    assert 'hinweis hinweis-warning' in article and '☑ erledigt' in article and 'id="die-regel"' in article
    archived = reader.get(f'/dokumentation/{source.tag}-giessplan/').text
    notice = re.search(r'<p class="notice">(.*?)</p>', archived, re.S)[1]
    assert 'Archiviert am 30.12.2026' in notice and 'veraltet' in notice
    assert f'<a href="{site.base}/dokumentation/{source.tag}-regeln/">Regeln</a>' in notice
    assert f'href="{site.base}/dokumentation/{source.tag}-regeln/#die-regel"' in archived.split('<article>')[1]
    assert 'bioco-doc:' not in archived


def test_restore_of_a_git_version_is_one_new_version(site, source):
    apply(site.client('administrator'), source.build())
    page = page_id(site, source, 'giessplan')
    before = versions(site, page)
    editor = site.client('editor')
    link = next(entry['restoreUrl'] for entry in revision_data(editor, before[0]['id']) if entry['id'] == before[0]['id'])
    assert editor.get(link).status == 302
    after = versions(site, page)
    assert after[:len(before)] == before and len(after) == len(before) + 1
    assert 'Erste' in after[-1]['content'] and after[-1]['meta']['_bioco_doc_version_author'] == 'Name editor'
    assert '_bioco_doc_version_commit' not in after[-1]['meta'], 'the restored version is not from Git'


def test_repeating_creates_nothing_new(site, source):
    admin = site.client('administrator')
    apply(admin, source.build())
    before, count = everything(site, source), site.sql('SELECT COUNT(*) n, MAX(ID) m FROM wp_posts')
    html = apply_or_nothing(admin, source.build())
    assert set(actions(html).values()) == {'unverändert'}
    assert everything(site, source) == before and site.sql('SELECT COUNT(*) n, MAX(ID) m FROM wp_posts') == count


def apply_or_nothing(admin, bundle):
    html = preview(admin, bundle)
    assert 'name="schritt" value="import"' not in html, 'nothing to import, so no button'
    return html


def test_new_commits_and_mapping_changes_are_added(site, source):
    admin = site.client('administrator')
    apply(admin, source.build())
    page = page_id(site, source, 'giessplan')
    before = versions(site, page)
    source.write('garten/giessplan.md', '# Giessplan neu\n\nVierte Fassung.\n')
    # Older than the import itself. Order and shown date must both be right.
    commit = source.commit('2026-02-10T08:00:00+01:00')
    source.mapping.write_text(source.mapping.read_text().replace('order = 3', 'order = 30'))
    html = apply(admin, source.build())
    assert actions(html) == {'start': 'unverändert', 'giessplan': 'aktualisiert', 'regeln': 'aktualisiert'}
    after = versions(site, page)
    assert after[:len(before)] == before, 'older versions stay as they are'
    assert [entry['meta'].get('_bioco_doc_version_commit') for entry in after[len(before):]] == [commit, None]
    shown = [entry for entry in revision_data(admin, after[-1]['id']) if entry['id'] == after[-2]['id']][0]
    assert 'February 10, 2026' in shown['date'] or 'Feb 10, 2026' in shown['date']
    assert 'Vierte' in site.client('subscriber').get(f'/dokumentation/{source.tag}-giessplan/').text


def test_versions_older_than_the_last_import_keep_their_order(site, source):
    admin = site.client('administrator')
    apply(admin, source.build())
    for number, date in enumerate(('2026-02-10', '2026-02-12', '2026-02-11')):
        source.write('garten/giessplan.md', f'# Neu\n\nNachtrag {number}.\n')
        source.commit(date + 'T08:00:00+01:00')
    apply(admin, source.build())
    found = versions(site, page_id(site, source, 'giessplan'))
    assert [version['meta'].get('_bioco_doc_version_git', '-').split(':')[0] for version in found] == ['0', '1', '2', '-', '3', '4', '5', '-']
    dates = [version['date'] for version in found]
    assert dates == sorted(set(dates))


def test_newer_bundle_after_an_interruption_ends_with_the_present_text(site, source):
    admin = site.client('administrator')
    apply(admin, source.build())
    next_edition(source)
    assert interrupted(site, source, 4) == 'UNTERBROCHEN'
    source.write('garten/giessplan.md', '# Neu\n\nNoch neuer.\n')
    source.commit('2026-02-11T08:00:00+01:00')
    apply(admin, source.build())
    found = versions(site, page_id(site, source, 'giessplan'))
    dates = [version['date'] for version in found]
    assert dates == sorted(set(dates)) and found[-1]['meta']['_bioco_doc_archived'] == '2026-12-30'
    assert [version['meta'].get('_bioco_doc_version_git', '-').split(':')[0] for version in found][-3:] == ['3', '4', '-']


def test_squashed_last_commit_is_still_the_same_history(site, source):
    admin = site.client('administrator')
    bundle = source.build()
    apply(admin, bundle)
    for page in bundle['pages']:
        page['versions'][-1]['commit'] = 'f' * 40
    assert set(actions(preview(admin, bundle)).values()) == {'unverändert'}


def test_rewritten_history_is_a_conflict(site, source):
    admin = site.client('administrator')
    bundle = source.build()
    apply(admin, bundle)
    bundle['pages'][1]['versions'][0]['hash'] = '0' * 64
    found = rows(preview(admin, bundle))['giessplan']
    assert found[0] == 'konflikt' and 'Git-Verlauf' in found[1]


@pytest.mark.parametrize('change', ['text', 'section', 'trash', 'slug'])
def test_page_changed_in_wordpress_is_a_conflict_and_stays(site, source, change):
    admin, editor = site.client('administrator'), site.client('editor')
    apply(admin, source.build())
    page = page_id(site, source, 'giessplan')
    if change == 'trash':
        assert editor.rest('DELETE', f'{ROUTE}/{page}').status == 200
    else:
        data = {'text': {'content': '<!-- wp:paragraph --><p>Von Hand</p><!-- /wp:paragraph -->'},
                'section': {'meta': {'_bioco_doc_section': 'Anders'}}, 'slug': {'slug': source.tag + '-anders'}}[change]
        assert editor.rest('POST', f'{ROUTE}/{page}', data).status == 200
    before = versions(site, page), site.sql(f'SELECT * FROM wp_posts WHERE ID = {page}')
    source.write('garten/giessplan.md', '# Neu\n\nAus Git.\n')
    source.write('garten/regeln.md', '# Regeln\n\nNeue Regeln.\n')
    source.commit('2026-12-31T08:00:00+01:00')
    html = apply(admin, source.build())
    assert actions(html) == {'start': 'unverändert', 'giessplan': 'konflikt', 'regeln': 'aktualisiert'}
    assert (versions(site, page), site.sql(f'SELECT * FROM wp_posts WHERE ID = {page}')) == before


def test_address_used_by_another_page_is_a_conflict(site, source):
    other = create(site.client('editor'), f'{source.tag} regeln')
    html = preview(site.client('administrator'), source.build())
    assert rows(html)['regeln'][0] == 'konflikt' and f'{source.tag} regeln' in rows(html)['regeln'][1]
    apply(site.client('administrator'), source.build())
    assert 'Text' in site.client('editor').rest('GET', f'{ROUTE}/{other["id"]}?context=edit').json()['content']['raw']


def test_plain_page_without_history_and_its_next_edition(site, source):
    admin = site.client('administrator')
    apply(admin, source.build())
    (source.root / '.git').rename(source.root.parent / 'weg')
    source.write('neu/pflanzen.md', '# Pflanzen\n\nErster Text, siehe [Plan](../alt.md) und [Weg](../weg.md).\n')
    source.mapping.write_text(f'source = "{source.tag}-neu"\n[[pages]]\nkey = "pflanzen"\npath = "neu/pflanzen.md"\ntitle = "Pflanzen"\nslug = "{source.tag}-pflanzen"\n'
                              f'section = "Garten"\n[links]\n"alt.md" = "{source.tag}-regeln"\n"weg.md" = "{source.tag}-gibt-es-nicht"\n')
    html = preview(admin, source.build('--without-history'))
    assert f'{source.tag}-gibt-es-nicht' in rows(html)['pflanzen'][1] and f'{source.tag}-regeln' not in rows(html)['pflanzen'][1]
    apply(admin, source.build('--without-history'))
    page = page_id(site, source, 'pflanzen')
    assert [entry['meta']['_bioco_doc_version_author'] for entry in versions(site, page)] == ['administrator']
    source.write('neu/pflanzen.md', '# Pflanzen\n\nZweiter Text.\n')
    assert actions(apply(admin, source.build('--without-history'))) == {'pflanzen': 'aktualisiert'}
    assert ['Zweiter' in entry['content'] for entry in versions(site, page)] == [False, True]


def test_old_addresses_are_kept_for_redirects(site, source):
    apply(site.client('administrator'), source.build())
    page = page_id(site, source, 'giessplan')
    found = site.sql(f"SELECT meta_value v FROM wp_postmeta WHERE post_id = {page} AND meta_key = '_bioco_doc_old_path' ORDER BY meta_value")
    assert [row['v'] for row in found] == ['/garten/giessplan/', '/plan/']
    denied = site.client('editor').rest('POST', f'{ROUTE}/{page}', {'meta': {'_bioco_doc_old_path': '/boese/', '_bioco_doc_source': 'x'}})
    assert denied.status in (200, 403)
    assert len(site.sql(f"SELECT 1 FROM wp_postmeta WHERE post_id = {page} AND meta_value IN ('/boese/', 'x')")) == 0


@pytest.mark.parametrize('role', [None, 'subscriber', 'editor'])
def test_only_administrators_reach_the_import(site, source, role):
    admin, client = site.client('administrator'), site.client(role)
    html = preview(admin, source.build())
    count = site.sql('SELECT COUNT(*) n FROM wp_posts')
    assert client.get(SCREEN).status in (302, 403)
    if role:
        assert 'bioco-docs-import' not in client.get('/wp-admin/edit.php?post_type=bioco_doc').text
    assert upload(client, source.build(), nonce=field(html, '_wpnonce')).status in (302, 403)
    data = {'schritt': 'import', 'pruefsumme': field(html, 'pruefsumme'), '_wpnonce': field(html, '_wpnonce')}
    response = client.request('POST', SCREEN, data)
    assert response.status == 403 or 'wp-login.php' in response.location
    assert site.sql('SELECT COUNT(*) n FROM wp_posts') == count


def test_import_needs_its_nonce_and_the_bundle_that_was_shown(site, source):
    admin = site.client('administrator')
    html = preview(admin, source.build())
    count = site.sql('SELECT COUNT(*) n FROM wp_posts')
    good = {'schritt': 'import', 'pruefsumme': field(html, 'pruefsumme'), '_wpnonce': field(html, '_wpnonce')}
    assert admin.request('POST', SCREEN, good | {'_wpnonce': 'falsch'}).status == 403
    assert upload(admin, source.build(), nonce='falsch').status == 403
    # Another tab has replaced the bundle since.
    source.write('garten/regeln.md', '# Regeln\n\nAnders.\n')
    source.commit('2026-12-31T08:00:00+01:00')
    preview(admin, source.build())
    assert admin.request('POST', SCREEN, good).status in (302, 403)
    assert site.sql('SELECT COUNT(*) n FROM wp_posts') == count


def stored_bundles(site):
    return int(site.sql("SELECT COUNT(*) n FROM wp_options WHERE option_name LIKE '\\_transient\\_bioco\\_docs\\_import%'")[0]['n'])


def test_bundle_is_removed_after_import_and_on_request(site, source):
    admin = site.client('administrator')
    apply(admin, source.build())
    assert stored_bundles(site) == 0
    html = preview(admin, source.build())
    assert stored_bundles(site) == 1
    assert admin.request('POST', SCREEN, {'schritt': 'verwerfen', '_wpnonce': field(html, '_wpnonce'), 'pruefsumme': field(html, 'pruefsumme')}).status == 302
    assert stored_bundles(site) == 0


def test_import_removes_only_its_own_bundle(site, source, tmp_path):
    """While it runs, another tab uploads the next bundle."""
    admin = site.client('administrator')
    html = preview(admin, source.build())
    other = json.dumps(source.build() | {'x': 1})
    (tmp_path / 'b.json').write_text(other)
    hook = site.content / 'mu-plugins/zz-tab.php'
    hook.write_text(f"""<?php add_filter('wp_insert_post_data', function ($n) {{ static $once = false;
        if (!$once && isset($_POST['pruefsumme'])) {{ $once = true;
            // As the other request does it, without the cache of this one.
            $json = file_get_contents('{tmp_path}/b.json'); $name = '_transient_bioco_docs_import_' . get_current_user_id();
            $GLOBALS['wpdb']->update('wp_options', ['option_value' => serialize(['sum' => hash('sha256', $json), 'data' => base64_encode(gzcompress($json))])], ['option_name' => $name]);
        }} return $n; }});""")
    try:
        data = {'pruefsumme': field(html, 'pruefsumme'), '_wpnonce': re.findall(r'name="_wpnonce" value="(\w+)"', html)[0]}
        assert admin.request('POST', SCREEN, data | {'schritt': 'import'}).status == 302
    finally:
        hook.unlink()
    shown = admin.get(SCREEN).text
    assert '3 neu' in shown and stored_bundles(site) == 1, re.findall('notice.*', shown)
    assert 'bioco_docs_import_expire' in site.sql("SELECT option_value v FROM wp_options WHERE option_name = 'cron'")[0]['v']
    html = admin.get(SCREEN).text
    assert field(html, 'pruefsumme') != data['pruefsumme']
    # The page of the first tab discards only what it shows.
    assert admin.request('POST', SCREEN, data | {'schritt': 'verwerfen'}).status == 302 and stored_bundles(site) == 1
    assert admin.request('POST', SCREEN, data | {'schritt': 'verwerfen', 'pruefsumme': field(html, 'pruefsumme')}).status == 302 and stored_bundles(site) == 0


def test_upload_while_another_tab_discards_is_kept(site, source):
    admin, other = site.client('administrator'), site.client('administrator')
    html = preview(admin, source.build())
    data = {'pruefsumme': field(html, 'pruefsumme'), '_wpnonce': re.findall(r'name="_wpnonce" value="(\w+)"', html)[0], 'schritt': 'verwerfen'}
    marker = site.root.parent / 'prueft'
    hook = site.content / 'mu-plugins/zz-pause.php'
    # After the check and before the deletion.
    hook.write_text(f"""<?php add_action('delete_transient_bioco_docs_import_1', function () {{
        if (($_POST['schritt'] ?? '') === 'verwerfen') {{ touch('{marker}'); sleep(3); }} }});""")
    try:
        discard = threading.Thread(target=admin.request, args=('POST', SCREEN, data))
        discard.start()
        while not marker.exists():
            time.sleep(0.05)
        upload(other, source.build() | {'x': 1})
        discard.join()
    finally:
        hook.unlink()
    assert stored_bundles(site) == 1 and field(admin.get(SCREEN).text, 'pruefsumme') != data['pruefsumme']
    assert 'bioco_docs_import_expire' in site.sql("SELECT option_value v FROM wp_options WHERE option_name = 'cron'")[0]['v']


def test_upload_and_discard_wait_for_a_running_import_and_say_so(site, source, tmp_path):
    admin = site.client('administrator')
    html = preview(admin, source.build())
    data = {'pruefsumme': field(html, 'pruefsumme'), '_wpnonce': re.findall(r'name="_wpnonce" value="(\w+)"', html)[0], 'schritt': 'verwerfen'}
    running = Background(site, tmp_path, 'bioco_docs_lock(); $pause(0);').wait()
    try:
        admin.request('POST', SCREEN, data)
        discarded = admin.get(SCREEN).text
        uploaded = preview(admin, source.build() | {'x': 1})
    finally:
        running.finish()
    assert 'Bitte später nochmals verwerfen.' in discarded and 'Bitte später nochmals hochladen.' in uploaded
    assert field(discarded, 'pruefsumme') == field(uploaded, 'pruefsumme') == data['pruefsumme']
    admin.request('POST', SCREEN, data)
    assert stored_bundles(site) == 0


def confirm(html, step='import'):
    return {'schritt': step, 'pruefsumme': field(html, 'pruefsumme'), '_wpnonce': re.findall(r'name="_wpnonce" value="(\w+)"', html)[0]}


@pytest.mark.parametrize('meanwhile', ['imported', 'replaced', 'discarded'])
def test_waiting_import_does_not_use_a_bundle_that_is_gone(site, source, tmp_path, meanwhile):
    admin = site.client('administrator')
    if meanwhile != 'discarded':
        apply(admin, source.build())
        source.mapping.write_text(source.mapping.read_text().replace('order = 2', 'order = 20'))
    data = confirm(preview(admin, source.build()))
    source.mapping.write_text(source.mapping.read_text().replace('order = 20', 'order = 30'))
    source.build()
    # The other tab has the lock, and the older request already waits for it.
    code = {'imported': 'bioco_docs_import_store(null); bioco_docs_import_apply($bundle);',
            'replaced': f"bioco_docs_import_store(file_get_contents('{source.bundle}'));", 'discarded': 'bioco_docs_import_store(null);'}[meanwhile]
    other = Background(site, tmp_path, IMPORT % json.dumps(str(source.bundle)) + 'bioco_docs_lock(); $pause(0);' + code).wait()
    older = threading.Thread(target=admin.request, args=('POST', SCREEN, data))
    older.start()
    time.sleep(1.5)
    assert older.is_alive()
    assert other.finish() == ''
    older.join()
    after = everything(site, source)
    html = admin.get(SCREEN).text
    assert 'Es wurde nichts importiert. Bitte eine neue Vorschau erstellen.' in html and 'Import abgeschlossen' not in html
    assert everything(site, source) == after
    if meanwhile == 'discarded':
        assert after == [] and stored_bundles(site) == 0
        return
    page = page_id(site, source, 'giessplan')
    assert versions(site, page)[-1]['meta']['_bioco_doc_order'] == {'imported': '30', 'replaced': '2'}[meanwhile]
    if meanwhile == 'replaced':
        assert field(html, 'pruefsumme') != data['pruefsumme']
        admin.request('POST', SCREEN, confirm(html))
        assert versions(site, page)[-1]['meta']['_bioco_doc_order'] == '30'


@pytest.mark.parametrize('end', ['success', 'refusal', 'error', 'fatal'])
def test_lock_is_kept_for_the_whole_import_and_released_at_its_end(site, source, end):
    admin = site.client('administrator')
    data = confirm(preview(admin, source.build()))
    if end == 'refusal':
        data['pruefsumme'] = '0' * 64
    log = site.root.parent / f'sperre-{uuid.uuid4().hex}'
    hook = site.content / 'mu-plugins/zz-lock.php'
    failure = {'error': "throw new RuntimeException('Absicht');", 'fatal': "throw new Error('Absicht');"}.get(end, '')
    # Asked on the same connection: it would lose the lock at the end of the request anyway.
    hook.write_text("""<?php
        function zz_lock($when) { global $wpdb; file_put_contents('%s', $when . ' '
            . $wpdb->get_var("SELECT IF(IS_USED_LOCK('" . bioco_docs_lock_name() . "') = CONNECTION_ID(), 'held', 'free')")
            . ($wpdb->reconnect_retries ? ' reconnects' : ' stays') . "\\n", FILE_APPEND); }
        if (($_POST['schritt'] ?? '') === 'import') {
            add_filter('pre_transient_bioco_docs_import_1', function ($value) { zz_lock('read'); return $value; });
            add_action('delete_transient_bioco_docs_import_1', function () { zz_lock('remove'); });
            add_filter('query', function ($sql) {
                if (str_contains($sql, 'BINARY m.meta_value')) { %s }
                return $sql;
            });
            add_action('shutdown', function () { zz_lock('end'); });
        }""" % (log, failure))
    try:
        response = admin.request('POST', SCREEN, data)
    finally:
        hook.unlink()
    seen = log.read_text().splitlines()
    assert seen[0] == 'read held stays' and seen[-1] == 'end free reconnects'
    assert ('remove held stays' in seen) == (end == 'success') and stored_bundles(site) == (end != 'success')
    assert response.status == (500 if end == 'fatal' else 302)
    assert len(everything(site, source)) == (3 if end == 'success' else 0)
    if end == 'error':
        assert 'Absicht' in admin.get(SCREEN).text
    if end == 'fatal':
        errors = site.root.parent / 'debug.log'
        assert 'Absicht' in errors.read_text()
        errors.unlink()


@pytest.mark.parametrize('git', [False, True])
def test_newer_settings_after_an_interruption_become_their_own_version(site, source, git):
    """The interrupted import had finished its last version, only its note was still open."""
    admin = site.client('administrator')
    apply(admin, source.build())
    page = page_id(site, source, 'giessplan')
    before = versions(site, page)
    if git:
        next_edition(source)
    else:
        source.mapping.write_text(source.mapping.read_text().replace('order = 2', 'order = 20'))
        source.build()
    assert site.php(IMPORT % json.dumps(str(source.bundle)) + """
        add_filter('query', function ($sql) {
            if (preg_match('/^UPDATE `wp_postmeta`.*_bioco_doc_import/s', $sql) && !str_contains($sql, 'pending')) { echo 'UNTERBROCHEN'; exit; }
            return $sql;
        });
        bioco_docs_import_apply($bundle);""") == 'UNTERBROCHEN'
    middle = versions(site, page)
    assert len(middle) == len(before) + 1 + git and middle[-1]['meta']['_bioco_doc_order'] == '20'
    source.mapping.write_text(source.mapping.read_text().replace('order = 20', 'order = 30'))
    assert actions(apply(admin, source.build()))['giessplan'] == 'aktualisiert'
    after = versions(site, page)
    assert after[:-1] == middle and after[-1]['meta']['_bioco_doc_order'] == '30'
    assert len({entry['date'] for entry in after}) == len(after) and unfinished_rows(site, page) == []
    everything_before = rows_of(site, [page])
    assert actions(apply(admin, source.build()))['giessplan'] == 'unverändert' and rows_of(site, [page]) == everything_before


def test_form_names_the_limit_that_applies(site):
    for size, shown in (('64M', '10 MB'), ('4M', '4 MB')):
        assert f'höchstens {shown}' in site.php(f"""add_filter('upload_size_limit', fn() => wp_convert_hr_to_bytes('{size}')); require_once ABSPATH . 'wp-admin/includes/template.php'; bioco_docs_import_form();""").replace('\u00a0', ' ').replace('&nbsp;', ' ')


def changed(bundle, **values):
    bundle['pages'][0] |= values
    return bundle


@pytest.mark.parametrize('break_it', [
    lambda b: 'kein json', lambda b: {}, lambda b: b | {'format': 2}, lambda b: b | {'pages': 'x'},
    lambda b: changed(b, slug='../boese'), lambda b: changed(b, slug=b['pages'][1]['slug']), lambda b: changed(b, title=[]),
    lambda b: changed(b, archived='gestern'), lambda b: changed(b, content='<p>ohne Block</p>'),
    lambda b: changed(b, content='<!-- wp:html --><b>x</b><!-- /wp:html -->'),
    lambda b: changed(b, content='<!-- wp:latest-posts /-->'),
    lambda b: changed(b, content='<!-- wp:group --><div class="wp-block-group"><!-- wp:shortcode -->[x]<!-- /wp:shortcode --></div><!-- /wp:group -->'),
    lambda b: changed(b, versions=[{'date': 'x'}]),
    lambda b: changed(b, slug='a' * 201), lambda b: changed(b, section='a' * 201), lambda b: changed(b, title='a' * 201),
    lambda b: changed(b, key='a' * 201), lambda b: changed(b, old_paths=['/' + 'a' * 201]), lambda b: changed(b, old_paths=['/a/'] * 101),
    lambda b: changed(b, unresolved=['x'] * 1001), lambda b: changed(b, content='<!-- wp:paragraph --><p>' + 'a' * 1_100_000 + '</p><!-- /wp:paragraph -->'),
    lambda b: b | {'pages': [b['pages'][0] | {'slug': f's{n}', 'key': f's{n}'} for n in range(201)]},
    lambda b: changed(b, versions=b['pages'][1]['versions'][:1] * 501), lambda b: changed(b, key=b['pages'][1]['key']),
    lambda b: changed(b, successor=b['pages'][0]['slug']),
])
def test_unusable_bundles_are_refused_with_a_reason(site, source, break_it):
    admin = site.client('administrator')
    assert upload(admin, break_it(source.build())).status == 302
    html = admin.get(SCREEN).text
    assert 'notice-error' in html and rows(html) == {} and stored_bundles(site) == 0
    assert 'notice-error' not in admin.get(SCREEN).text


def test_dangerous_markup_in_a_bundle_is_removed(site, source):
    bad = ('<!-- wp:paragraph --><p onclick="alert(1)">Gut <script>alert(2)</script><a href="javascript:alert(3)">x</a>'
           '<img src=x onerror="alert(4)"><iframe src="https://example.test"></iframe></p><!-- /wp:paragraph -->')
    bundle = source.build()
    bundle['pages'][1]['versions'][0]['content'] = bad
    bundle['pages'][1]['versions'][0]['author'] = '<img src=x onerror=alert(5)>Eva'
    apply(site.client('administrator'), changed(bundle, content=bad, title='<b>Titel</b> & mehr'))
    page = page_id(site, source, 'start')
    stored = site.sql(f'SELECT post_content c, post_title t FROM wp_posts WHERE ID = {page}')[0]
    assert 'Gut' in stored['c'] and not re.search(r'onclick|<script|javascript:|onerror|<iframe', stored['c'])
    old = versions(site, page_id(site, source, 'giessplan'))[0]
    assert not re.search(r'onclick|<script|javascript:|onerror', old['content'] + old['meta']['_bioco_doc_version_author'])
    assert '<h1>&lt;b&gt;Titel&lt;/b&gt; &amp; mehr</h1>' in site.client('editor').get(f'/dokumentation/{source.tag}-start/').text


IMPORT = '''
$admin = get_user_by('login', 'administrator'); wp_set_current_user($admin->ID);
$bundle = bioco_docs_import_read(file_get_contents(%s));
if (is_wp_error($bundle)) exit($bundle->get_error_message());
'''


def interrupted(site, source, writes):
    """Ends the process right before a database write, like a time limit or a lost server."""
    return site.php(IMPORT % json.dumps(str(source.bundle)) + '''
        add_filter('query', function ($sql) {
            static $left = %d;
            if (preg_match('/^\\s*(INSERT|UPDATE|DELETE|REPLACE)/i', $sql) && $left-- <= 0) { echo 'UNTERBROCHEN'; exit; }
            return $sql;
        });
        echo json_encode(array_column(bioco_docs_import_apply($bundle), 'action'));''' % writes)


@pytest.mark.parametrize('kind', ['neu', 'aktualisiert'])
def test_interruption_at_every_write_can_be_repeated(site, source, kind, tmp_path_factory):
    """Compares each interrupted and repeated run with one that ran through."""
    def prepare(tag):
        source.mapping.write_text(re.sub(r't[0-9a-f]{6}', tag, source.mapping.read_text()))
        source.tag = tag
        source.build()

    def normal(state):
        # Times of the import itself differ from run to run.
        return json.dumps(state).replace(source.tag, 'TAG')

    source.mapping.write_text('\n[['.join(source.mapping.read_text().split('\n[[')[:1] + source.mapping.read_text().split('\n[[')[2:3]))
    first = source.bundle.read_text()
    if kind == 'aktualisiert':
        old_mapping = source.mapping.read_text()
        old_head = source.git('rev-parse', 'HEAD')
        source.write('garten/giessplan.md', '# Giessplan vier\n\nVierte Fassung.\n')
        source.commit('2026-02-10T08:00:00+01:00')
        source.write('garten/giessplan.md', '# Giessplan vier\n\nFünfte Fassung.\n')
        source.commit('2026-02-11T08:00:00+01:00')
        new_head = source.git('rev-parse', 'HEAD')

    def begin(number):
        prepare(f't{number + (0x100000 if kind == "neu" else 0x200000):06x}')
        if kind == 'aktualisiert':
            source.git('reset', '-q', '--hard', old_head)
            source.build()
            assert json.loads(interrupted(site, source, 10**6)) == ['neu']
            source.git('reset', '-q', '--hard', new_head)
            source.mapping.write_text(source.mapping.read_text().replace('order = 2', 'order = 20'))
            source.build()

    begin(0)
    assert json.loads(interrupted(site, source, 10**6)) == [kind]
    expected = normal(everything(site, source))
    source.mapping.write_text(source.mapping.read_text().replace('order = 20', 'order = 2'))
    number = 0
    while True:
        number += 1
        begin(number)
        done = interrupted(site, source, number - 1) != 'UNTERBROCHEN'
        if not done:
            left = rows_for(site, source)
            assert left['public'] == 0
            if kind == 'neu' and left['private']:
                assert left['versions'] == 4, 'a new page appears only when its history is complete'
            interrupted(site, source, 10**6)
        assert normal(everything(site, source)) == expected, f'after write {number}'
        leftovers = site.sql("SELECT COUNT(*) n FROM wp_posts r LEFT JOIN wp_posts p ON p.ID = r.post_parent WHERE r.post_type = 'revision' AND p.ID IS NULL")
        assert leftovers[0]['n'] == '0'
        source.mapping.write_text(source.mapping.read_text().replace('order = 20', 'order = 2'))
        if done:
            break
    assert number > 20 and first


def rows_for(site, source):
    return json.loads(site.php(f"""global $wpdb; echo json_encode($wpdb->get_row("SELECT
        COALESCE(SUM(p.post_status IN ('publish','future')), 0) + 0 public, COALESCE(SUM(p.post_status = 'private'), 0) + 0 private,
        (SELECT COUNT(*) FROM wp_posts r JOIN wp_posts q ON q.ID = r.post_parent WHERE r.post_type = 'revision' AND q.post_name = '{source.tag}-giessplan') + 0 versions
        FROM wp_posts p WHERE p.post_name = '{source.tag}-giessplan'"), JSON_NUMERIC_CHECK);"""))


def test_second_import_at_the_same_time_is_refused(site, source):
    assert 'läuft gerade' in site.php(IMPORT % json.dumps(str(source.bundle)) + '''
        $other = new mysqli('%s', DB_USER, DB_PASSWORD, DB_NAME, %s);
        $other->query("SELECT GET_LOCK('bioco_docs_" . md5(DB_NAME . $wpdb->prefix) . "', 0)")->fetch_all();
        try { bioco_docs_import_apply($bundle); } catch (RuntimeException $error) { echo $error->getMessage(); }''' % (site.db_host, site.db_port))
    assert everything(site, source) == []


def test_images_are_named_in_preview_and_page(site, source):
    source.write('garten/regeln.md', '# Regeln\n\n![Ein Beet](bild.png)\n')
    source.commit('2026-02-01T08:00:00+01:00')
    source.write('index.md', '# Start\n\n![Tor](tor.png)\n')
    source.commit('2026-02-01T08:00:00+01:00')
    source.write('index.md', '# Start\n\nOhne\n')
    source.commit('2026-02-02T08:00:00+01:00')
    admin = site.client('administrator')
    found = rows(preview(admin, source.build()))
    assert 'Bild nicht übernommen: bild.png' in found['regeln'][1] and '1 Bilder in älteren Fassungen' in found['start'][1]
    apply(admin, source.build())
    assert 'Bild nicht übernommen: Ein Beet (bild.png)' in admin.get(f'/dokumentation/{source.tag}-regeln/').text


def test_file_added_to_an_imported_page_survives_the_next_import(site, source):
    admin, editor = site.client('administrator'), site.client('editor')
    apply(admin, source.build())
    page, picture = page_id(site, source, 'regeln'), png(seed=7)
    file = upload_file(editor, page, 'beet.png', picture, 'image/png').json()
    block = '<!-- wp:image --><figure class="wp-block-image"><img src="%s" alt=""/></figure><!-- /wp:image -->' % file['source_url']
    for content in (block, '<!-- wp:paragraph --><p>Ohne Bild</p><!-- /wp:paragraph -->'):
        assert editor.rest('POST', f'{ROUTE}/{page}', {'content': content}).status == 200
    source.write('index.md', f'# Start\n\nZum [Bild]({file["source_url"]}).\n')
    source.commit('2026-02-01T08:00:00+01:00')
    before = rows_of(site, [page])
    for expected in ('aktualisiert', 'unverändert'):
        assert actions(preview(admin, source.build())) == {'start': expected, 'giessplan': 'unverändert', 'regeln': 'konflikt'}
        apply(admin, source.build())
        assert rows_of(site, [page]) == before
    # An older version still shows the picture, and the imported link has no host, as after a save.
    old = [version for version in versions(site, page) if 'wp:image' in version['content']]
    assert len(old) == 1 and re.search('src="(.*?)"', old[0]['content'])[1] == f'/dokumentation/datei/{file["id"]}/'
    assert editor.get(file['source_url']).body == picture and Client(site.base).get(file['source_url']).status == 302
    assert f'href="/dokumentation/datei/{file["id"]}/"' in site.php(f"echo get_post({page_id(site, source, 'start')})->post_content;")
    assert site.sql("SELECT COUNT(*) n FROM wp_posts WHERE post_type = 'bioco_doc_file'") == [{'n': '1'}]


@pytest.mark.parametrize('kind', ['lost', 'altered'])
def test_failed_writes_never_count_as_done(site, source, kind):
    """One write fails or stores something else and all later ones work, for each write of a new page and of an update."""
    source.mapping.write_text(source.mapping.read_text().replace('successor = "' + source.tag + '-regeln"', ''))
    old = source.build()
    source.write('garten/giessplan.md', '# Giessplan vier\n\nVierte Fassung.\n')
    source.commit('2026-02-10T08:00:00+01:00')
    source.mapping.write_text(source.mapping.read_text().replace('order = 2', 'order = 20'))
    new = source.build()
    source.bundle.write_text(json.dumps([old, new]))
    wrong = json.loads(site.php("""
        wp_set_current_user(get_user_by('login', 'administrator')->ID);
        [$old, $new] = json_decode(file_get_contents('%s'), true);
        $read = function ($bundle, $tag) {
            $page = $bundle['pages'][1]; $page['slug'] = $tag;
            return bioco_docs_import_read(json_encode(['source' => $tag, 'pages' => [$page]] + $bundle));
        };
        $left = -1;
        add_filter('query', function ($sql) use (&$left) {
            if (!preg_match('/^\\s*(INSERT|UPDATE|DELETE|REPLACE)/i', $sql) || $left-- !== 0) return $sql;
            return '%s' === 'lost' ? '' : preg_replace(['/( \\d\\d:\\d\\d):\\d\\d\\'/', '/Fassung/'], ['$1:59\\'', 'Text'], $sql);
        });
        $state = function ($tag) use ($wpdb) {
            $ids = $wpdb->get_col("SELECT ID FROM wp_posts WHERE post_type = 'bioco_doc' AND post_status <> 'auto-draft' AND post_name = '$tag'");
            wp_cache_flush(); $out = [count($ids)];
            foreach ($ids as $id) foreach (array_merge([get_post($id)], wp_get_post_revisions($id, ['order' => 'ASC'])) as $p) {
                $meta = get_metadata('post', $p->ID); ksort($meta); foreach ($meta as &$v) sort($v);
                $out[] = [$p->post_title, $p->post_content, $p->post_status, $p->post_type === 'revision' && $p->post_date_gmt !== ($meta['_bioco_doc_version_date'][0] ?? '') ? '' : $p->post_date_gmt, $meta];
            }
            return str_replace($tag, 'TAG', preg_replace('/s:\\d+:/', 's:', json_encode($out)));
        };
        $wrong = []; $wpdb->suppress_errors(true);
        foreach (['neu' => [], 'aktualisiert' => [$old]] as $kind => $before) {
            $expected = null;
            for ($n = -1; $n < 200; $n++) {
                $tag = "%s-$kind[0]" . ($n + 1); $left = -1;
                foreach ($before as $bundle) bioco_docs_import_apply($read($bundle, $tag));
                $left = $n; $first = bioco_docs_import_apply($read($new, $tag))[0]['action'];
                $done = $left >= 0; $left = -1;
                if ($n < 0) { $expected = $state($tag); continue; }
                if ($first !== 'fehler' && $state($tag) !== $expected) $wrong[] = "$kind $n: reported $first";
                $again = bioco_docs_import_apply($read($new, $tag))[0]['action'];
                if ($state($tag) !== $expected) $wrong[] = "$kind $n: $first, then $again, still different";
                if ($done) break;
            }
            if ($n < 20) $wrong[] = "$kind only $n writes";
        }
        echo json_encode($wrong);
    """ % (source.bundle, kind, source.tag)))
    assert wrong == []


def test_cleanup_of_wordpress_keeps_a_running_import(site, source):
    """Its oldest commit is from last year, but the page was created just now."""
    source.mapping.write_text('\n[['.join(source.mapping.read_text().split('\n[[')[:1] + source.mapping.read_text().split('\n[[')[2:3]))
    source.build()
    assert interrupted(site, source, 40) == 'UNTERBROCHEN'
    clean = "require_once ABSPATH . 'wp-admin/includes/post.php'; wp_delete_auto_drafts();"
    count = f"SELECT COUNT(*) n FROM wp_posts p JOIN wp_postmeta m ON m.post_id = p.ID AND m.meta_value = '{source.tag}:giessplan' WHERE p.post_status = 'auto-draft'"
    site.php(clean)
    with site.without_plugin():
        site.php(clean)
    assert site.sql(count)[0]['n'] == '1'
    # After a week nobody continues it. WordPress may remove it, with its versions.
    site.sql("UPDATE wp_posts SET post_date = '2026-01-01 00:00:00' WHERE post_status = 'auto-draft'")
    site.php(clean)
    assert site.sql(count)[0]['n'] == '0'
    assert json.loads(interrupted(site, source, 10**6)) == ['neu']
    page = site.sql(f"SELECT post_date_gmt d FROM wp_posts WHERE ID = {page_id(site, source, 'giessplan')}")
    assert page[0]['d'] == '2025-10-23 07:00:00'


class Background:
    """A second request that stops at a given point until it may go on."""

    PAUSE = """$pause = function ($value) { static $once = false;
        if (!$once) { $once = true; touch('%s.ready'); for ($i = 0; $i < 1200 && !file_exists('%s.go'); $i++) { usleep(50000); clearstatcache(); } }
        return $value; };"""

    def __init__(self, site, directory, code):
        self.base = directory / uuid.uuid4().hex
        script = self.base.with_suffix('.php')
        script.write_text(f"<?php $_SERVER['HTTP_HOST'] = '127.0.0.1:{site.port}'; require '{site.root}/wp-load.php';\n"
                          + self.PAUSE % (self.base, self.base) + code)
        self.process = subprocess.Popen(['php', str(script)], cwd=site.root, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)

    def wait(self):
        deadline = time.monotonic() + 20
        while not self.base.with_suffix('.ready').exists():
            assert self.process.poll() is None and time.monotonic() < deadline, self.process.communicate()[0] if self.process.poll() is not None else 'timeout'
            time.sleep(0.05)
        return self

    def finish(self):
        self.base.with_suffix('.go').touch()
        return self.process.communicate(timeout=60)[0]


def import_code(source, prefix=''):
    return IMPORT % json.dumps(str(source.bundle)) + prefix + "echo json_encode(array_column(bioco_docs_import_apply($bundle), 'action'));"


def next_edition(source):
    source.write('garten/giessplan.md', '# Neu\n\nAus Git.\n')
    source.commit('2026-02-10T08:00:00+01:00')
    source.mapping.write_text(source.mapping.read_text().replace('order = 2', 'order = 20'))
    source.build()


@pytest.mark.parametrize('write', [0, 1, 2, 5, 12])
def test_save_during_an_import_waits_and_is_kept(site, source, tmp_path, write):
    apply(site.client('administrator'), source.build())
    page = page_id(site, source, 'giessplan')
    next_edition(source)
    running = Background(site, tmp_path, import_code(source, f"""
        add_filter('query', function ($sql) use ($pause) {{ static $n = 0;
            if (preg_match('/^\\s*(INSERT|UPDATE|DELETE)/i', $sql) && $n++ === {write}) $pause(0); return $sql; }});""")).wait()
    editor, answers = site.client('editor'), []
    save = threading.Thread(target=lambda: answers.append(editor.rest('POST', f'{ROUTE}/{page}', {'meta': {'_bioco_doc_section': 'Von Hand'}})))
    save.start()
    time.sleep(1.5)
    assert answers == [], 'the save waits'
    assert json.loads(running.finish())[1] == 'aktualisiert'
    save.join()
    assert answers[0].status == 200, answers[0].text
    now = editor.rest('GET', f'{ROUTE}/{page}?context=edit').json()
    assert now['meta']['_bioco_doc_section'] == 'Von Hand' and 'Aus Git' in now['content']['raw']
    last = versions(site, page)[-1]
    assert last['meta']['_bioco_doc_section'] == 'Von Hand' and last['meta']['_bioco_doc_version_author'] == 'Name editor'


@pytest.mark.parametrize('hook', ['update_post_metadata', 'wp_after_insert_post'])
def test_import_during_a_save_waits_and_sees_the_whole_change(site, source, tmp_path, hook):
    apply(site.client('administrator'), source.build())
    page = page_id(site, source, 'giessplan')
    next_edition(source)
    save = Background(site, tmp_path, f"""wp_set_current_user(get_user_by('login', 'editor')->ID);
        add_filter('{hook}', $pause);
        $request = new WP_REST_Request('POST', '{ROUTE}/{page}');
        $request->set_body_params(['title' => 'Von Hand', 'meta' => ['_bioco_doc_section' => 'Von Hand']]);
        echo rest_do_request($request)->get_status();""").wait()
    running = Background(site, tmp_path, import_code(source))
    time.sleep(1.5)
    assert running.process.poll() is None, 'the import waits'
    assert save.finish() == '200'
    assert json.loads(running.finish())[1] == 'konflikt'
    now = site.client('editor').rest('GET', f'{ROUTE}/{page}?context=edit').json()
    assert (now['title']['raw'], now['meta']['_bioco_doc_section'], now['meta']['_bioco_doc_order']) == ('Von Hand', 'Von Hand', 2)


def test_save_based_on_the_state_before_an_import_is_refused(site, source, tmp_path):
    """Quick edit and similar read the whole page first and write all of it back."""
    apply(site.client('administrator'), source.build())
    page = page_id(site, source, 'giessplan')
    next_edition(source)
    save = Background(site, tmp_path, f"""wp_set_current_user(get_user_by('login', 'editor')->ID);
        add_filter('content_save_pre', $pause);
        wp_update_post(['ID' => {page}, 'post_title' => 'Alt']); echo 'GESPEICHERT';""").wait()
    assert json.loads(site.php(import_code(source)))[1] == 'aktualisiert'
    before = versions(site, page)
    output = save.finish()
    assert 'GESPEICHERT' not in output and 'inzwischen geändert' in output
    assert versions(site, page) == before
    assert 'Aus Git' in site.client('editor').get(f'/dokumentation/{source.tag}-giessplan/').text


def test_address_is_never_given_twice(site, source, tmp_path):
    """A new page has chosen its address and is not saved yet when the import wants the same one."""
    save = Background(site, tmp_path, f"""wp_set_current_user(get_user_by('login', 'editor')->ID);
        add_filter('wp_unique_post_slug', $pause);
        echo wp_insert_post(['post_type' => 'bioco_doc', 'post_status' => 'private', 'post_title' => 'x', 'post_name' => '{source.tag}-regeln', 'post_content' => 'Von Hand']);""").wait()
    running = Background(site, tmp_path, import_code(source))
    time.sleep(1.5)
    number = int(save.finish())
    assert json.loads(running.finish()) == ['neu', 'neu', 'konflikt']
    assert page_id(site, source, 'regeln') == number


def holder(site):
    """Connection that has the lock, or None."""
    name = f"CONCAT('bioco_docs_', MD5('{site.database}wp_'))"
    return site.sql(f'SELECT IS_USED_LOCK({name}) c')[0]['c']


def rows_of(site, pages):
    """Pages, versions and all metadata as stored, except who looked at a page last."""
    ids = ','.join(map(str, pages))
    posts = site.sql(f'SELECT * FROM wp_posts WHERE ID IN ({ids}) OR post_parent IN ({ids}) ORDER BY ID')
    return posts, site.sql(f"SELECT * FROM wp_postmeta WHERE post_id IN ({','.join(row['ID'] for row in posts)})"
                           " AND meta_key NOT IN ('_edit_lock', '_edit_last') ORDER BY meta_id")


def admin_link(client, status, name, page=0):
    listing = unescape(client.get(f'/wp-admin/edit.php?post_type=bioco_doc&post_status={status}').text)
    if page:
        return '/wp-admin/' + re.search(rf'post\.php\?post={page}&action={name}&_wpnonce=\w+', listing)[0]
    return field(listing, '_wpnonce')


@pytest.mark.parametrize('step', ['trash', 'untrash'])
def test_trash_and_restore_that_time_out_change_nothing(site, tmp_path, step):
    client = site.client('editor')
    pages = [create(client, f'{step} {number}', section='Garten')['id'] for number in range(5)]
    if step == 'untrash':
        for page in pages:
            assert client.rest('DELETE', f'{ROUTE}/{page}').status == 200
    status = {'trash': 'private', 'untrash': 'trash'}[step]
    single, nonce = admin_link(client, status, step, pages[0]), admin_link(client, status, step)
    bulk = f'/wp-admin/edit.php?post_type=bioco_doc&post_status={status}&action={step}&_wpnonce={nonce}&post[]={pages[1]}&post[]={pages[2]}'
    rest = ('DELETE', f'{ROUTE}/{pages[3]}') if step == 'trash' else ('POST', f'{ROUTE}/{pages[3]}', {'status': 'private'})
    requests = [lambda: client.get(single), lambda: client.get(bulk), lambda: client.rest(*rest),
                lambda: site.php(f"wp_set_current_user(get_user_by('login', 'editor')->ID); wp_{step}_post({pages[4]});")]
    before = rows_of(site, pages)
    other = Background(site, tmp_path, 'bioco_docs_lock(); $pause(0);').wait()
    answers = {}
    waiting = [threading.Thread(target=lambda number=number, request=request: answers.update({number: request()}))
               for number, request in enumerate(requests)]
    try:
        for thread in waiting:
            thread.start()
        for thread in waiting:
            thread.join()
        assert rows_of(site, pages) == before
        assert answers[2].status == 409 and answers[0].status >= 400
    finally:
        other.finish()
    for request in requests:
        request()
    after = {row['ID']: (row['post_status'], row['post_name']) for row in rows_of(site, pages)[0] if row['post_type'] == 'bioco_doc'}
    for number, page in enumerate(pages):
        assert after[str(page)] == (('trash', f'trash-{number}__trashed') if step == 'trash' else ('private', f'untrash-{number}'))


@pytest.mark.parametrize('write', [1, 5, 12])
def test_import_ends_when_the_database_drops_its_connection(site, source, tmp_path, write):
    """WordPress would connect again and repeat the write, but the lock is gone with the old connection."""
    apply(site.client('administrator'), source.build())
    page = page_id(site, source, 'giessplan')
    next_edition(source)
    running = Background(site, tmp_path, import_code(source, f"""
        add_filter('query', function ($sql) use ($pause) {{ static $n = 0;
            if (preg_match('/^\\s*(INSERT|UPDATE|DELETE)/i', $sql) && $n++ === {write}) $pause(0); return $sql; }});""")).wait()
    site.sql(f'KILL {holder(site)}')
    save = site.client('editor').rest('POST', f'{ROUTE}/{page}', {'title': 'Von Hand', 'meta': {'_bioco_doc_section': 'Von Hand'}})
    assert save.status == 200, save.text
    before = rows_of(site, [page])
    assert 'aktualisiert' not in running.finish()
    assert rows_of(site, [page]) == before
    assert actions(preview(site.client('administrator'), json.loads(source.bundle.read_text())))['giessplan'] == 'konflikt'


def test_reconnecting_is_allowed_again_after_the_lock(site, source):
    state = json.loads(site.php(IMPORT % json.dumps(str(source.bundle)) + """
        $state = fn() => [$wpdb->reconnect_retries, (int) $wpdb->get_var("SELECT IS_USED_LOCK('" . bioco_docs_lock_name() . "') = CONNECTION_ID()")];
        $wpdb->reconnect_retries = 3; $seen = [];
        bioco_docs_import_apply($bundle); $seen['import'] = $state();
        $fail = function () { throw new LogicException('x'); };
        add_filter('wp_bioco_doc_revisions_to_keep', $fail); add_filter('wp_insert_post_empty_content', $fail);
        $bundle[0]['source'] .= '-neu'; $bundle[0]['slug'] .= '-neu'; $bundle[0]['state']['slug'] .= '-neu';
        try { bioco_docs_import_apply($bundle); } catch (LogicException $error) { $seen['fehler'] = $state(); }
        remove_filter('wp_insert_post_empty_content', $fail); remove_filter('wp_bioco_doc_revisions_to_keep', $fail);
        bioco_docs_lock(); bioco_docs_lock(); $seen['gesperrt'] = $state();
        bioco_docs_import_apply($bundle); $seen['darin'] = $state();
        bioco_docs_lock(null); $seen['frei'] = $state();
        bioco_docs_lock(null); $seen['nochmals'] = $state();
        echo json_encode($seen);"""))
    assert state == {'import': [3, 0], 'fehler': [3, 0], 'gesperrt': [0, 1], 'darin': [0, 1], 'frei': [3, 0], 'nochmals': [3, 0]}


@pytest.mark.parametrize('hook', ['pre_post_update', 'update_post_metadata'])
def test_save_ends_when_the_database_drops_its_connection(site, source, tmp_path, hook):
    apply(site.client('administrator'), source.build())
    page = page_id(site, source, 'giessplan')
    next_edition(source)
    save = Background(site, tmp_path, f"""wp_set_current_user(get_user_by('login', 'editor')->ID);
        add_filter('{hook}', $pause);
        $request = new WP_REST_Request('POST', '{ROUTE}/{page}');
        $request->set_body_params(['status' => 'private', 'meta' => ['_bioco_doc_section' => 'Von Hand']]);
        echo rest_do_request($request)->get_status();""").wait()
    site.sql(f'KILL {holder(site)}')
    site.php(import_code(source))
    before = rows_of(site, [page])
    assert '200' not in save.finish()
    assert rows_of(site, [page]) == before


@pytest.mark.parametrize('change', [
    # A plugin that changes what WordPress saves, and a database that stores something else.
    "add_filter('wp_insert_post_data', fn($data) => $data['post_type'] === 'revision' ? ['post_content' => $data['post_content'] . 'FREMD'] + $data : $data);",
    "add_filter('query', fn($sql) => preg_match('/^INSERT INTO `?wp_posts`?.*revision/s', $sql) ? str_replace('Fassung', 'FREMD', $sql) : $sql);",
    "add_filter('query', fn($sql) => preg_match('/^INSERT INTO `?wp_posts`?.*revision/s', $sql) ? str_replace('2025-11-28 09:00:00', '2025-11-28 09:00:01', $sql) : $sql);",
])
def test_altered_version_never_counts_as_complete(site, source, change):
    first = json.loads(site.php(import_code(source, change)))[1]
    found = site.sql(f"""SELECT r.post_content c, r.post_date_gmt d FROM wp_posts r JOIN wp_posts p ON p.ID = r.post_parent
        WHERE r.post_type = 'revision' AND r.post_status = 'inherit' AND p.post_name LIKE '{source.tag}-%'""")
    assert not [row for row in found if 'FREMD' in row['c'] or row['d'].endswith(':01')]
    again = json.loads(site.php(import_code(source)))[1]
    assert (first, again) in [('neu', 'unverändert'), ('fehler', 'neu')]
    stored = versions(site, page_id(site, source, 'giessplan'))
    assert [version['date'] for version in stored][:3] == ['2025-10-23 07:00:00', '2025-11-28 09:00:00', '2026-01-30 07:00:00']
    assert len(stored) == 4 and 'FREMD' not in json.dumps(stored)


def test_moved_file_stays_the_same_page(site, source):
    admin = site.client('administrator')
    apply(admin, source.build())
    page, count = page_id(site, source, 'regeln'), len(everything(site, source))
    source.git('mv', 'docs/garten/regeln.md', 'docs/hausordnung.md')
    source.commit('2026-02-01T08:00:00+01:00')
    source.mapping.write_text(source.mapping.read_text().replace('garten/regeln.md', 'hausordnung.md'))
    assert actions(apply(admin, source.build()))['regeln'] == 'aktualisiert'
    assert page_id(site, source, 'regeln') == page and len(everything(site, source)) == count
    found = site.sql(f"SELECT meta_value v FROM wp_postmeta WHERE post_id = {page} AND meta_key = '_bioco_doc_old_path' ORDER BY meta_id")
    assert [row['v'] for row in found] == ['/garten/regeln/', '/hausordnung/']


def test_successor_is_named_until_a_later_import_brings_it(site, source):
    admin = site.client('administrator')
    source.mapping.write_text(source.mapping.read_text().replace(f'successor = "{source.tag}-regeln"', f'successor = "{source.tag}-plan-neu"'))
    html = preview(admin, source.build())
    assert f'Nachfolgeseite fehlt noch: {source.tag}-plan-neu' in rows(html)['giessplan'][1]
    apply(admin, source.build())
    archived = f'/dokumentation/{source.tag}-giessplan/'
    assert 'Aktuell ist' not in admin.get(archived).text
    source.write('neu.md', '# Neuer Plan\n\nText\n')
    source.commit('2026-02-01T00:00:00+01:00')
    source.mapping.write_text(f'source = "{source.tag}-neu"\n[[pages]]\nkey = "plan"\npath = "neu.md"\ntitle = "Neuer Plan"\nslug = "{source.tag}-plan-neu"\nsection = "Garten"\n')
    apply(admin, source.build())
    assert f'<a href="{site.base}/dokumentation/{source.tag}-plan-neu/">Neuer Plan</a>' in admin.get(archived).text


def test_archived_page_without_successor_is_named(site, source):
    source.mapping.write_text(source.mapping.read_text().replace(f'successor = "{source.tag}-regeln"', ''))
    assert 'Archivseite ohne Nachfolgeseite' in rows(preview(site.client('administrator'), source.build()))['giessplan'][1]


def test_abandoned_bundle_is_removed_by_the_schedule(site, source):
    admin = site.client('administrator')
    preview(admin, source.build())
    event = json.loads(site.php("foreach (_get_cron_array() as $time => $hooks) if (isset($hooks['bioco_docs_import_expire'])) echo json_encode($time - time());"))
    assert 3000 < event <= 3700
    # Also if nobody ever reads the expired value again.
    site.php("""foreach (_get_cron_array() as $time => $hooks) foreach ($hooks['bioco_docs_import_expire'] ?? [] as $event)
        do_action_ref_array('bioco_docs_import_expire', $event['args']);""")
    assert stored_bundles(site) == 0
    apply(admin, source.build())
    assert 'bioco_docs_import_expire' not in site.sql("SELECT option_value v FROM wp_options WHERE option_name = 'cron'")[0]['v']


def test_export_of_the_documentation_is_for_administrators(site, source):
    apply(site.client('administrator'), source.build())
    site.php("get_user_by('login', 'editor')->add_cap('export');")
    try:
        for query in ('content=all', 'content=bioco_doc'):
            text = site.client('editor').get('/wp-admin/export.php?download=true&' + query).text
            assert '_bioco_doc_old_path' not in text and source.tag not in text
        assert '_bioco_doc_old_path' in site.client('administrator').get('/wp-admin/export.php?download=true&content=all').text
    finally:
        site.php("get_user_by('login', 'editor')->remove_cap('export');")


def test_edit_between_interruption_and_repetition_is_kept(site, source):
    admin = site.client('administrator')
    apply(admin, source.build())
    page = page_id(site, source, 'giessplan')
    source.write('garten/giessplan.md', '# Neu\n\nAus Git.\n')
    source.commit('2026-12-31T08:00:00+01:00')
    source.build()
    assert interrupted(site, source, 4) == 'UNTERBROCHEN'
    assert site.client('editor').rest('POST', f'{ROUTE}/{page}', {'content': '<!-- wp:paragraph --><p>Von Hand</p><!-- /wp:paragraph -->'}).status == 200
    assert actions(preview(admin, source.build()))['giessplan'] == 'konflikt'
    assert 'Von Hand' in admin.get(f'/dokumentation/{source.tag}-giessplan/').text


def test_edit_that_returns_to_the_old_value_is_a_conflict(site, source):
    admin, editor = site.client('administrator'), site.client('editor')
    apply(admin, source.build())
    page = page_id(site, source, 'giessplan')
    old = editor.rest('GET', f'{ROUTE}/{page}?context=edit').json()['content']['raw']
    next_edition(source)
    assert interrupted(site, source, 4) == 'UNTERBROCHEN'
    assert editor.rest('POST', f'{ROUTE}/{page}', {'content': old}).status == 200
    before = rows_of(site, [page])
    assert actions(apply(admin, source.build()))['giessplan'] == 'konflikt' and rows_of(site, [page]) == before
    # The same without an interruption: twice changed is not unchanged.
    page = page_id(site, source, 'regeln')
    for section in ('Anders', 'Garten'):
        assert editor.rest('POST', f'{ROUTE}/{page}', {'meta': {'_bioco_doc_section': section}}).status == 200
    assert actions(preview(admin, source.build()))['regeln'] == 'konflikt'


@pytest.mark.parametrize('kind', ['neu', 'aktualisiert'])
def test_incomplete_version_is_never_offered(site, source, kind):
    if kind == 'aktualisiert':
        apply(site.client('administrator'), source.build())
        next_edition(source)
    found = 0
    for writes in range(6, 60, 3):
        interrupted(site, source, writes)
        offered = json.loads(site.php(f"""$out = [];
            foreach ($wpdb->get_col("SELECT p.ID FROM wp_posts p JOIN wp_postmeta m ON m.post_id = p.ID AND m.meta_key = '_bioco_doc_source' WHERE m.meta_value LIKE '{source.tag}:%'") as $id)
                foreach (wp_get_post_revisions($id) as $r) $out[] = array_keys(get_metadata('post', $r->ID));
            echo json_encode($out);"""))
        found += len(offered)
        for keys in offered:
            assert {'_bioco_doc_section', '_bioco_doc_order', '_bioco_doc_archived', '_bioco_doc_successor', '_bioco_doc_version_status'} <= set(keys)
    assert found


def unfinished(site, source, slug='giessplan'):
    """Interrupts an update right after the row of the first new version, and returns page and row."""
    apply(site.client('administrator'), source.build())
    page = page_id(site, source, slug)
    known = {row['ID'] for row in rows_of(site, [page])[0]}
    next_edition(source)
    site.php(IMPORT % json.dumps(str(source.bundle)) + """
        add_filter('query', function ($sql) {
            static $last = false;
            if ($last && preg_match('/^\\s*(INSERT|UPDATE)/i', $sql)) { echo 'UNTERBROCHEN'; exit; }
            $last = $last || preg_match('/^\\s*INSERT INTO `?wp_posts/i', $sql);
            return $sql;
        });
        bioco_docs_import_apply($bundle);""")
    left = [row for row in rows_of(site, [page])[0] if row['ID'] not in known]
    assert len(left) == 1 and 'Aus Git' in left[0]['post_content']
    return page, int(left[0]['ID'])


@pytest.mark.parametrize('plugin', [True, False])
def test_unfinished_version_cannot_be_reached_or_restored(site, source, plugin):
    page, row = unfinished(site, source)
    admin = site.client('administrator')
    with nullcontext() if plugin else site.without_plugin():
        for route in (f'{ROUTE}/{row}', f'{ROUTE}/{page}/revisions/{row}', f'{ROUTE}/{page}/autosaves/{row}', f'/wp/v2/posts/{row}',
                      f'/wp/v2/posts/{page}/revisions/{row}', f'/wp/v2/pages/{row}'):
            response = admin.rest('GET', route + '?context=edit')
            assert response.status >= 400 and 'Aus Git' not in response.text, route
        for address in (f'/?p={row}', f'/?p={row}&preview=true', f'/?page_id={row}', f'/?p={row}&post_type=any',
                        f'/wp-admin/post.php?post={row}&action=edit', f'/wp-admin/revision.php?revision={row}'):
            assert 'Aus Git' not in admin.get(address).text, address
        # The page itself already has the new text and may be found, but not this row.
        for route in ('/wp/v2/search?search=Aus+Git&per_page=100', f'{ROUTE}/{page}/revisions?per_page=100'):
            response = admin.rest('GET', route)
            assert response.status >= 400 or row not in [found['id'] for found in response.json()], route
        assert f'<wp:post_id>{row}<' not in admin.get('/wp-admin/export.php?download=true&content=all').text
        assert f'post-{row}"' not in admin.get('/wp-admin/edit.php?post_type=bioco_doc&post_status=trash').text
        result = json.loads(site.php(f"""wp_set_current_user(1); $wpdb->update($wpdb->posts, ['post_content' => 'Bleibt'], ['ID' => {page}]); clean_post_cache({page});
            $row = {row}; echo json_encode([(bool) wp_restore_post_revision({row}), (bool) wp_get_post_revision($row), isset(wp_get_post_revisions({page}, ['post_status' => 'any'])[{row}]),
                in_array({row}, get_posts(['post_type' => 'any', 'post_status' => 'any', 'numberposts' => -1, 'fields' => 'ids']), true),
                get_post_field('post_content', {page})]);"""))
    assert result == [False, False, False, False, 'Bleibt']


def test_unfinished_version_is_completed_or_replaced_by_the_next_import(site, source):
    page, row = unfinished(site, source)
    admin = site.client('administrator')
    assert actions(apply(admin, source.build()))['giessplan'] == 'aktualisiert'
    done = site.sql(f'SELECT post_type, post_status FROM wp_posts WHERE ID = {row}')
    assert done == [{'post_type': 'revision', 'post_status': 'inherit'}] and unfinished_rows(site, page) == []
    # The next bundle no longer has the version whose row was left behind.
    source.write('garten/giessplan.md', '# Neu\n\nAus Git, die nächste.\n')
    source.commit('2026-02-12T08:00:00+01:00')
    source.build()
    left = site.php(f"""$left = $wpdb->get_row("SELECT * FROM wp_posts WHERE ID = {row}", ARRAY_A); unset($left['ID']);
        $wpdb->insert('wp_posts', ['post_type' => bioco_docs_version_row({page}, ['title' => '', 'content' => '', 'gmt' => '2026-01-01 00:00:00'])['post_type'], 'post_status' => 'auto-draft', 'post_content' => 'Rest'] + $left); $id = $wpdb->insert_id;
        add_metadata('post', $id, '_bioco_doc_order', '1'); echo $id;""")
    apply(admin, source.build())
    assert unfinished_rows(site, page) == [] and site.sql(f'SELECT ID FROM wp_posts WHERE ID = {left}') == []
    assert site.sql(f'SELECT meta_id FROM wp_postmeta WHERE post_id = {left}') == []


def unfinished_rows(site, page):
    return site.sql(f"SELECT ID FROM wp_posts WHERE post_parent = {page} AND (post_type <> 'revision' OR post_status <> 'inherit')")


def test_deleting_a_page_leaves_no_unfinished_version(site, source):
    page, row = unfinished(site, source)
    client = site.client('administrator')
    assert client.rest('DELETE', f'{ROUTE}/{page}?force=true').status == 200
    assert site.sql(f'SELECT ID, post_type FROM wp_posts WHERE ID IN ({page}, {row}) OR post_parent = {page}') == []
    assert site.sql(f'SELECT meta_key FROM wp_postmeta WHERE post_id IN ({page}, {row})') == []


@pytest.mark.parametrize('plugin', [True, False])
def test_cleanup_removes_unfinished_versions_only(site, source, plugin):
    page, row = unfinished(site, source)
    before = versions(site, page)
    with nullcontext() if plugin else site.without_plugin():
        site.php(f"""$wpdb->update($wpdb->posts, ['post_date' => '2025-01-01 00:00:00'], ['ID' => {row}]); clean_post_cache({row});
            require_once ABSPATH . 'wp-admin/includes/post.php'; wp_delete_auto_drafts();""")
    assert site.sql(f'SELECT ID FROM wp_posts WHERE ID = {row}') == [] and versions(site, page) == before


def test_cleanup_waits_for_a_running_import(site, source):
    page, row = unfinished(site, source)
    result = site.php(f"""$other = mysqli_connect('127.0.0.1', DB_USER, DB_PASSWORD, DB_NAME, (int) explode(':', DB_HOST)[1]); $other->query("SELECT GET_LOCK('" . bioco_docs_lock_name() . "', 5)");
        echo json_encode([(bool) wp_delete_post({row}, true)]);""")
    assert result == '[false]' and len(site.sql(f'SELECT ID FROM wp_posts WHERE ID = {row}')) == 1


@pytest.mark.parametrize('sets', ["`post_status` = 'inherit'", "`post_type` = 'revision'"])
def test_version_that_is_not_finished_as_told_stays_unfinished(site, source, sets):
    """The database drops one half of the last step, or stores another text with it."""
    apply(site.client('administrator'), source.build())
    page = page_id(site, source, 'giessplan')
    before = versions(site, page)
    next_edition(source)
    result = site.php(IMPORT % json.dumps(str(source.bundle)) + """
        add_filter('query', fn($sql) => preg_match('/^UPDATE `wp_posts` SET .*`post_status` = .inherit./s', $sql) ? str_replace("%s", "`post_excerpt` = ''", $sql) : $sql);
        echo json_encode(array_column(bioco_docs_import_apply($bundle), 'action'));""" % sets)
    assert 'fehler' in result and versions(site, page) == before
    assert site.sql(f"SELECT ID FROM wp_posts WHERE post_parent = {page} AND post_type = 'revision' AND post_status <> 'inherit'") == []
    assert actions(apply(site.client('administrator'), source.build()))['giessplan'] == 'aktualisiert' and unfinished_rows(site, page) == []


def test_command_line_previews_by_default_and_needs_an_administrator(site, source, tmp_path):
    def command(flags, user='administrator', after=''):
        return site.php('''
            class WP_CLI {
                static function log($text) { echo $text, "\\n"; }
                static function success($text) { echo 'Success: ', $text, "\\n"; }
                static function error($text) { echo 'Error: ', $text, "\\n"; exit; }
            }
            if ('%s') wp_set_current_user(get_user_by('login', '%s')->ID);
            bioco_docs_import_command(['%s'], json_decode('%s', true)); %s
        ''' % (user, user, source.bundle, json.dumps(flags), after))

    assert '3 neu' in command({}) and everything(site, source) == []
    assert 'Error' in command({'apply': True}, 'editor') and 'Error' in command({'apply': True}, '')
    assert everything(site, source) == []
    other = Background(site, tmp_path, 'bioco_docs_lock(); $pause(0);').wait()
    try:
        assert 'Error: Ein anderer Import läuft gerade.' in command({'apply': True})
    finally:
        other.finish()
    assert everything(site, source) == []
    free = "global $wpdb; echo 'free ', $wpdb->get_var(\"SELECT IS_FREE_LOCK('\" . bioco_docs_lock_name() . \"')\");"
    assert re.search('Success.*\nfree 1$', command({'apply': True}, after=free)) and len(everything(site, source)) == 3
    assert '3 unverändert' in command({'apply': True})
    source.bundle.write_text(' ' * 10_500_000 + '{}')
    assert 'gross' in command({})


# --- Chromium ---------------------------------------------------------------

@pytest.fixture
def page(site):
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        unavailable('Playwright with Chromium is required')
    with sync_playwright() as runtime:
        browser = runtime.chromium.launch()
        page = browser.new_page(viewport={'width': 1400, 'height': 1000})
        page.set_default_timeout(30_000)
        page.errors = []
        page.on('pageerror', lambda error: page.errors.append(str(error)))
        yield page
        browser.close()


def login(page, site, user, target):
    page.goto(site.base + '/wp-login.php')
    page.fill('#user_login', user)
    page.fill('#user_pass', PASSWORD)
    page.click('#wp-submit')
    page.wait_for_load_state()
    page.goto(site.base + target)


def invalid_blocks(page):
    """Opens nothing: reads the block editor that is on screen."""
    page.wait_for_function("window.wp?.data?.select('core/block-editor')?.getBlocks().length > 0")
    return page.evaluate("""() => { const bad = []; const walk = (blocks) => blocks.forEach((block) => {
        if (!block.isValid || block.name === 'core/missing' || block.name === 'core/freeform') bad.push(block.name + ': ' + block.originalContent);
        walk(block.innerBlocks); }); walk(wp.data.select('core/block-editor').getBlocks()); return bad; }""")


def test_administrator_imports_and_the_blocks_are_editable(site, source, page):
    site.sql("DELETE FROM wp_options WHERE option_name LIKE '%bioco\\_docs\\_import%'")  # previews of other tests
    login(page, site, 'administrator', '/wp-admin/edit.php?post_type=bioco_doc')
    page.locator('#menu-posts-bioco_doc').get_by_role('link', name='Import', exact=True).click()
    page.set_input_files('input[type=file]', str(source.bundle))
    page.get_by_role('button', name='Vorschau anzeigen').click()
    page.get_by_role('button', name='3 Seiten importieren').click()
    page.wait_for_selector('.notice-success')
    number = page_id(site, source, 'regeln')

    page.goto(f'{site.base}/wp-admin/post.php?post={number}&action=edit')
    assert invalid_blocks(page) == []
    page.evaluate("wp.data.dispatch('core/preferences').set('core/edit-post', 'welcomeGuide', false)")
    # The editor writes back what the import stored: every kind of block keeps its content.
    before = site.sql(f'SELECT post_content c FROM wp_posts WHERE ID = {number}')[0]['c']
    page.evaluate("""() => { wp.data.dispatch('core/block-editor').insertBlocks(
        wp.blocks.createBlock('core/paragraph', { content: 'Aus dem Editor' })); return wp.data.dispatch('core/editor').savePost(); }""")
    page.goto(f'{site.base}/dokumentation/{source.tag}-regeln/')
    text = page.locator('article').inner_text()
    for part in ('Vorsicht', 'auch nicht im Regen', 'Rüebli | Karotten', '☑ erledigt', 'verschachtelt', 'echo "a  b" && ls\n  eingerückt', 'Ein Zitat', 'Aus dem Editor'):
        assert part in text, part
    after = site.sql(f'SELECT post_content c FROM wp_posts WHERE ID = {number}')[0]['c']
    strip = lambda html: ' '.join(unescape(re.sub(r'<[^>]+>', ' ', html)).split())
    assert strip(after) == strip(before) + ' Aus dem Editor'

    page.goto(f'{site.base}/wp-admin/revision.php?revision={versions(site, page_id(site, source, "giessplan"))[1]["id"]}')
    page.wait_for_selector('.revisions-diff .diff')
    assert 'Git-Commit' in page.locator('.revisions-diff').inner_text()
    assert f'Git {source.commits[1][:7]}' in page.locator('.revisions-meta').inner_text()
    assert page.errors == []
