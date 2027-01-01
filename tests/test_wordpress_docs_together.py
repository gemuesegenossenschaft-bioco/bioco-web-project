"""Import (#357), protected files (#356) and the own host (#358) in one WordPress."""
import html
import re
import threading
import time
from urllib.parse import urlsplit

import pytest

from docs_import_source import Source
from test_wordpress_docs_history import restore
from test_wordpress_docs_import import SCREEN, apply, field, upload as upload_bundle
import wordpress_docs_site as docs
from wordpress_docs_hosts import SESSION, two_hosts

site = pytest.fixture(scope='module')(two_hosts)


@pytest.fixture(scope='module')
def picture(site, tmp_path_factory):
    """Imported pages, one of them with a picture that an account added in WordPress."""
    source = Source(tmp_path_factory.mktemp('quelle'))
    source.history()
    apply(site.client('administrator'), source.build())
    author = site.client('subscriber')
    page = author.rest('GET', '/wp/v2/bioco-docs?slug=regeln').json()[0]
    file = docs.upload(author, page['id'], 'beet.png', docs.png()).json()
    assert file['source_url'].startswith(site.base + '/dokumentation/datei/'), file
    block = f'<!-- wp:image --><figure class="wp-block-image"><img src="{file["source_url"]}" alt="Beet"/></figure><!-- /wp:image -->'
    raw = author.rest('GET', f'/wp/v2/bioco-docs/{page["id"]}?context=edit').json()['content']['raw']
    assert author.rest('POST', f'/wp/v2/bioco-docs/{page["id"]}', {'content': raw + block}).status == 200
    return urlsplit(file['source_url']).path


def test_an_imported_old_address_opens_the_page_with_its_picture(site, picture):
    reader = site.client('subscriber')
    page, way = reader.follow(reader.docs('/garten/regeln/'))
    assert page.status == 200 and way[-1] == site.docs + '/regeln/' and 'Einleitung mit' in page.text
    address = re.search(r'<img[^>]* src="([^"]+)"', page.text)[1]
    assert address == site.docs + picture.removeprefix('/dokumentation')
    answer = reader.get(address)
    assert answer.status == 200 and answer.body == docs.png() and answer.headers['Content-Type'] == 'image/png'
    assert 'no-store' in answer.headers['Cache-Control'] and 'noindex' in answer.headers['X-Robots-Tag']
    assert reader.get(address, Range='bytes=1-3').body == b'PNG'


def test_imported_links_stay_on_the_host_of_the_reader(site, picture):
    reader = site.client('subscriber')
    assert f'href="{site.docs}/giessplan/"' in reader.open_docs('/start/').text
    assert f'href="{site.base}/dokumentation/giessplan/"' in reader.get('/dokumentation/start/').text


def test_no_cookie_opens_a_file_on_the_other_host(site, picture):
    reader, stranger = site.client('administrator'), site.client()
    reader.open_docs()
    session = reader.cookie(SESSION).value
    main = {cookie.name: cookie.value for cookie in reader.jar if cookie.name.startswith('wordpress_')}
    forged = '; '.join(f'{name}={session}' for name in [SESSION, *main])
    genuine = '; '.join(f'{name}={value}' for name, value in main.items())
    on_docs = picture.removeprefix('/dokumentation')
    assert stranger.get(picture, Cookie=genuine).body == docs.png()
    assert stranger.docs(on_docs, Cookie=f'{SESSION}={session}').body == docs.png()
    for answer in (stranger.get(picture), stranger.get(picture, Cookie=forged), stranger.docs(on_docs), stranger.docs(on_docs, Cookie=genuine)):
        assert answer.status == 302 and b'PNG' not in answer.body


def test_a_file_opens_after_the_login_and_closes_with_the_logout(site, picture):
    reader = site.client('subscriber')
    on_docs = picture.removeprefix('/dokumentation')
    answer, _ = reader.follow(reader.docs(on_docs))
    assert answer.body == docs.png()
    reader.log_out_of_docs()
    assert reader.docs(on_docs).status == 302 and reader.get(picture).status == 302


def test_the_main_site_shows_files_while_the_docs_host_is_closed(site, picture):
    site.config.unlink()
    try:
        reader = site.client('subscriber')
        assert reader.docs(picture.removeprefix('/dokumentation')).status == 503
        assert f'src="{site.base}{picture}"' in reader.get('/dokumentation/regeln/').text
        assert reader.get(picture).body == docs.png()
    finally:
        site.open_entry()


def test_archived_pages_and_all_former_addresses_open_on_the_own_host(site, picture):
    reader = site.client('subscriber')
    page, way = reader.follow(reader.docs('/plan/'))
    assert page.status == 200 and way[-1] == site.docs + '/giessplan/'
    assert 'Archiviert am' in page.text and f'href="{site.docs}/regeln/"' in page.text.split('Archiviert am')[1].split('</p>')[0]
    for former, slug in {'/garten/giessplan/': 'giessplan', '/garten/giessplan': 'giessplan', '/garten/regeln/index.html': 'regeln'}.items():
        assert reader.docs(former).location == f'{site.docs}/{slug}/', former


def test_imported_versions_open_from_the_own_host_and_come_back(site, picture):
    editor = site.client('editor')
    page = editor.rest('GET', '/wp/v2/bioco-docs?slug=giessplan').json()[0]
    link = html.unescape(re.search(r'href="([^"]*revision\.php[^"]*)"', editor.open_docs('/giessplan/').text)[1])
    screen = editor.get(link)
    assert link.startswith(site.base + '/wp-admin/') and screen.status == 200 and '(Git ' in screen.text
    versions = editor.rest('GET', f'/wp/v2/bioco-docs/{page["id"]}/revisions?context=edit&per_page=100').json()
    first = next(version for version in versions if 'Erste Fassung' in version['content']['raw'])
    last = versions[0]
    restore(editor, first)
    text = editor.docs('/giessplan/').text
    assert 'Erste Fassung' in text and 'Dritte Fassung' not in text
    restore(editor, last)
    assert 'Dritte Fassung' in editor.docs('/giessplan/').text


def test_the_import_cannot_be_reached_on_the_own_host(site, picture, tmp_path):
    admin = site.client('administrator')
    admin.open_docs()
    nonce = field(admin.get(SCREEN).text, '_wpnonce')
    state = lambda: site.sql("SELECT COUNT(*) AS n, MAX(ID) AS last FROM wp_posts") + site.sql("SELECT option_name FROM wp_options WHERE option_name LIKE '%bioco_docs_import%'")
    before = state()
    source = Source(tmp_path)
    source.history()
    admin.base = site.docs  # the same account, form and nonce at the other address
    for answer in (upload_bundle(admin, source.build(), nonce), admin.get(SCREEN), admin.request('POST', SCREEN, {'schritt': 'import', '_wpnonce': nonce}),
                   admin.get('/wp-admin/admin-post.php'), admin.get('/wp-admin/admin-ajax.php?action=heartbeat'), admin.get('/wp-cron.php?doing_wp_cron'),
                   admin.request('DELETE', '/wp-json/wp/v2/bioco-docs/1')):
        assert (answer.status, answer.text) == (404, 'Nicht gefunden.')
    page = admin.get('/?post_type=bioco_doc&page=bioco-docs-import&schritt=import')
    assert page.status == 200 and 'bioco-docs-import' not in page.text and 'name="paket"' not in page.text
    admin.base = site.base
    assert state() == before and 'name="paket"' in admin.get(SCREEN).text


def test_rows_of_an_interrupted_import_never_show_on_the_own_host(site, picture):
    reader = site.client('administrator')
    page = reader.rest('GET', '/wp/v2/bioco-docs?slug=regeln').json()[0]['id']
    version, draft = map(int, site.php(f"""
        $row = bioco_docs_version_row({page}, ['title' => 'Halbfertig', 'content' => 'Halbfertig', 'gmt' => '2026-01-01 00:00:00']);
        $rest = ['to_ping' => '', 'pinged' => '', 'post_content_filtered' => ''];
        $wpdb->insert($wpdb->posts, $row + $rest); echo $wpdb->insert_id, ' ';
        $wpdb->insert($wpdb->posts, ['post_type' => 'bioco_doc', 'post_name' => 'halbfertig', 'post_parent' => 0] + $row + $rest); $id = $wpdb->insert_id;
        add_post_meta($id, BIOCO_DOCS_OLD_PATH, '/halb/'); echo $id;""").split())
    try:
        reader.open_docs()
        for path in ('/halbfertig/', '/halb/', f'/{page}-revision-v1/', f'/{version}/', f'/{draft}/', f'/datei/{version}/', f'/datei/{draft}/'):
            assert reader.docs(path).status == 404, path
        for path in ('/', '/regeln/', f'/?p={version}', f'/?p={draft}&preview=true', f'/?post_type=bioco_doc_unfinished&p={version}'):
            assert reader.docs(path).status == 200 and 'Halbfertig' not in reader.docs(path).text, path
        found = reader.docs('/?suche=Halbfertig').text
        assert 'Halbfertig' not in found.replace('value="Halbfertig"', '').replace('«Halbfertig»', ''), found
    finally:
        site.sql(f'DELETE FROM wp_posts WHERE ID IN ({version}, {draft})')
        site.sql(f'DELETE FROM wp_postmeta WHERE post_id = {draft}')


def test_a_running_import_does_not_hold_up_the_own_host(site, picture):
    """Reading, login and logout need no lock, and no request there can take it."""
    held, done = site.root.parent / 'held', site.root.parent / 'done'
    thread = threading.Thread(target=site.php, args=(f"if (bioco_docs_lock()) touch('{held}'); for ($i = 0; $i < 300 && !file_exists('{done}'); $i++) {{ usleep(100000); clearstatcache(); }}",))
    thread.start()
    try:
        deadline = time.monotonic() + 20
        while not held.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        assert held.exists()
        reader = site.client('subscriber')
        start = time.monotonic()
        assert 'Die Regel' in reader.open_docs('/regeln/').text and reader.docs(picture.removeprefix('/dokumentation')).status == 200
        assert reader.log_out_of_docs().status == 302 and reader.docs('/regeln/').status == 302
        assert time.monotonic() - start < 8, 'the lock is waited for 10 seconds'
    finally:
        done.touch()
        thread.join()
