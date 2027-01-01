"""Protected files (#356) on the own host of the documentation (#358), and its one way out for every response."""
from contextlib import contextmanager
import html
import re
from urllib.parse import urlsplit

import pytest

from test_wordpress_docs_domain import closed
from test_wordpress_docs_history import restore
from wordpress_docs_hosts import DOCS, MAIN, SESSION, STATE, two_hosts
from wordpress_docs_site import PASSWORD, Client, create, pdf, png, unavailable, upload

site = pytest.fixture(scope='module')(two_hosts)
SECURITY = ('Cache-Control', 'Content-Security-Policy', 'X-Robots-Tag', 'X-Content-Type-Options', 'X-Frame-Options', 'X-LiteSpeed-Cache-Control',
            'Vary', 'Referrer-Policy', 'Cross-Origin-Resource-Policy', 'Content-Disposition', 'Content-Type', 'Content-Length', 'Accept-Ranges', 'Expires')


@pytest.fixture(scope='module')
def files(site):
    """A page with a large picture and a PDF. Paths on the own host."""
    author = site.client('subscriber')
    page = create(author, 'Mit Dateien')
    picture = upload(author, page['id'], 'beet.png', png(1600, 900)).json()
    paper = upload(author, page['id'], 'plan.pdf', pdf()).json()
    content = (f'<!-- wp:image --><figure class="wp-block-image"><img src="{picture["source_url"]}" alt="Beet"/></figure><!-- /wp:image -->'
               f'<!-- wp:image --><figure class="wp-block-image"><img src="{picture["source_url"]}large/" alt=""/></figure><!-- /wp:image -->'
               f'<!-- wp:file --><div class="wp-block-file"><object class="wp-block-file__embed" data="{paper["source_url"]}" type="application/pdf"></object>'
               f'<a href="{paper["source_url"]}#page=1">Plan</a></div><!-- /wp:file -->')
    assert author.rest('POST', f'/wp/v2/bioco-docs/{page["id"]}', {'content': content}).status == 200
    assert site.base not in author.rest('GET', f'/wp/v2/bioco-docs/{page["id"]}?context=edit').json()['content']['raw']
    path = lambda file: urlsplit(file['source_url']).path.removeprefix('/dokumentation')
    return {'page': page, 'content': content, 'picture': path(picture), 'pdf': path(paper)}


def paths(files):
    return [files['picture'], files['picture'] + 'large/', files['picture'] + 'medium/', files['pdf']]


def test_pages_name_files_on_the_host_of_the_reader(site, files):
    reader = site.client('subscriber')
    for text, base in ((reader.open_docs('/mit-dateien/').text, site.docs), (reader.get('/dokumentation/mit-dateien/').text, site.base + '/dokumentation')):
        for attribute in (f'src="{base}{files["picture"]}"', f'src="{base}{files["picture"]}large/"', f'data="{base}{files["pdf"]}"', f'href="{base}{files["pdf"]}#page=1"'):
            assert attribute in text, attribute


def test_every_size_arrives_with_the_same_protection_as_on_the_main_site(site, files):
    reader = site.client('administrator')
    reader.open_docs()
    sizes = set()
    for path in paths(files):
        answer, main = reader.docs(path), reader.get('/dokumentation' + path)
        assert answer.status == main.status == 200 and answer.body == main.body and answer.body, path
        for name in SECURITY:
            assert answer.headers.get_all(name) == main.headers.get_all(name) and answer.headers.get(name), (path, name)
        assert answer.headers['Cache-Control'].startswith('private, no-store') and 'sandbox' in answer.headers['Content-Security-Policy']
        assert not answer.headers.get('ETag') and not answer.headers.get('Last-Modified') and not answer.headers.get('Set-Cookie')
        assert int(answer.headers['Content-Length']) == len(answer.body)
        sizes.add(len(answer.body))
    assert len(sizes) == 4 and reader.docs(files['picture']).body == png(1600, 900) and reader.docs(files['pdf']).body == pdf()
    assert 'allow-same-origin' not in reader.docs(files['pdf']).headers['Content-Security-Policy']


def test_ranges(site, files):
    reader = site.client('subscriber')
    reader.open_docs()
    for path, whole in ((files['picture'], png(1600, 900)), (files['pdf'], pdf())):
        for wanted, part in (('0-3', whole[:4]), ('5-', whole[5:]), ('-7', whole[-7:])):
            answer = reader.docs(path, Range='bytes=' + wanted)
            first = whole.index(part) if wanted != '-7' else len(whole) - 7
            assert (answer.status, answer.body) == (206, part), (path, wanted)
            assert answer.headers['Content-Range'] == f'bytes {first}-{first + len(part) - 1}/{len(whole)}'
            assert 'no-store' in answer.headers['Cache-Control'] and 'sandbox' in answer.headers['Content-Security-Policy']
        beyond = reader.docs(path, Range='bytes=99999999-')
        assert beyond.status == 416 and beyond.headers['Content-Range'] == f'bytes */{len(whole)}'
        head = reader.request('HEAD', site.docs + path)
        assert head.status == 200 and head.body == b'' and int(head.headers['Content-Length']) == len(whole)


def test_no_file_without_the_login_of_the_own_host(site, files):
    member = site.client('administrator')  # logged in on the main site only
    reader = site.client('subscriber')
    reader.open_docs()
    session = f'{SESSION}={reader.cookie(SESSION).value}'
    unknown = site.client().docs('/datei/999999/')
    for path in paths(files):
        main = '; '.join(f'{cookie.name}={cookie.value}' for cookie in member.jar if cookie.name.startswith('wordpress_'))
        forged = '; '.join(f'{cookie.name}={reader.cookie(SESSION).value}' for cookie in member.jar if cookie.name.startswith('wordpress_'))
        for headers in ({}, {'Cookie': main}, {'Range': 'bytes=0-3'}, {'Cookie': SESSION + '=1.a.' + 'a' * 64}):
            for method in ('GET', 'HEAD'):
                answer = site.client().request(method, site.docs + path, headers=headers)
                assert answer.status == unknown.status == 302 and answer.body == b'' and not answer.headers.get('Content-Disposition'), (path, headers)
                assert answer.location.startswith(site.base + '/dokumentation/konto/anmelden/') and 'no-store' in answer.headers['Cache-Control']
        assert site.client().docs(path, Cookie=session).status == 200
        assert site.client().get('/dokumentation' + path, Cookie=main).status == 200
        for cookie in (session, forged):
            assert site.client().get('/dokumentation' + path, Cookie=cookie).status == 302
        answer, way = member.follow(member.docs(path))
        assert answer.status == 200 and way[-1] == site.docs + path
        member.log_out_of_docs()
        assert member.docs(path).status == 302 and member.get('/dokumentation' + path).status == 302
        member.login('administrator')


def test_old_versions_show_their_files_and_come_back(site, files):
    editor = site.client('editor')
    route = f'/wp/v2/bioco-docs/{files["page"]["id"]}'
    editor.open_docs('/mit-dateien/')
    assert editor.rest('POST', route, {'content': 'Ohne Bild'}).status == 200
    page = editor.docs('/mit-dateien/').text
    assert 'Ohne Bild' in page and files['picture'] not in page
    # The link to the versions leads from the own host to the main site.
    versions = html.unescape(re.search(r'href="([^"]*revision\.php[^"]*)"', page)[1])
    assert versions.startswith(site.base + '/wp-admin/') and editor.get(versions).status == 200
    old = next(version for version in editor.rest('GET', route + '/revisions?context=edit').json() if '<img' in version['content']['raw'])
    stored = re.search(r'src="([^"]+)"', old['content']['raw'])[1]
    assert stored == '/dokumentation' + files['picture'] and editor.get(stored).status == 200
    restore(editor, old)
    page = editor.docs('/mit-dateien/').text
    assert f'src="{site.docs}{files["picture"]}"' in page and editor.docs(files['picture']).body == png(1600, 900)


def test_a_closed_host_sends_no_file_and_the_main_site_still_does(site, files):
    reader = site.client('subscriber')
    reader.open_docs()
    ending = site.root / 'wp-content/mu-plugins/ende.php'

    def closed():
        for path in paths(files):
            answer = reader.docs(path, Range='bytes=0-3')
            assert answer.status == 503 and 'Diese Adresse ist zurzeit geschlossen.' in answer.text and 'no-store' in answer.headers['Cache-Control']
            assert not answer.headers.get('Content-Disposition') and not answer.headers.get('Content-Range')

    site.config.unlink()
    try:
        closed()
        assert reader.get('/dokumentation' + files['picture']).body == png(1600, 900)
        assert f'src="{site.base}/dokumentation{files["picture"]}"' in reader.get('/dokumentation/mit-dateien/').text
    finally:
        site.open_entry()
    ending.write_text("<?php add_action('init', function () { echo 'Fremd'; exit; });")
    try:
        closed()
    finally:
        ending.unlink()
    assert reader.docs(files['picture']).status == 200


def test_the_browser_shows_the_picture(site, files):
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        unavailable('Playwright with Chromium is required')
    with sync_playwright() as runtime:
        browser = runtime.chromium.launch(args=[f'--host-resolver-rules=MAP {MAIN} 127.0.0.1, MAP {DOCS} 127.0.0.1'])
        page = browser.new_context(ignore_https_errors=True).new_page()
        page.goto(site.docs + files['picture'])  # the address of the file itself, before the login
        page.fill('#user_login', 'subscriber')
        page.fill('#user_pass', PASSWORD)
        page.click('#wp-submit')
        page.wait_for_url(site.docs + files['picture'])
        page.goto(site.docs + '/mit-dateien/')
        widths = page.evaluate("[...document.querySelectorAll('article img')].map(image => image.naturalWidth)")
        assert widths == [1600, 1024]
        browser.close()


@contextmanager
def foreign_code(site, code, hook):
    """Code of another plugin, while it loads or at a hook before the documentation answers."""
    plugin = site.content / 'mu-plugins/fremd.php'
    plugin.write_text('<?php ' + (code if hook == 'load' else f"add_action('{hook}', function () {{ {code} }});"))
    try:
        yield
    finally:
        plugin.unlink()


def every_answer(site, files):
    """One request for each kind of answer, each in a browser of its own."""
    site.php(f"update_post_meta({files['page']['id']}, '_bioco_doc_old_path', '/alt/pfad/');")
    def browser():
        reader = site.client('subscriber')
        reader.open_docs()
        return reader
    readers = {name: browser() for name in ('page', 'file', 'range', 'beyond', 'former', 'missing', 'logout')}
    new = site.client('subscriber')
    code = new.code('/mit-dateien/')
    token = re.search(r'name="token" value="([a-f0-9]{64})"', readers['logout'].docs('/').text)[1]
    plain = Client(f'http://127.0.0.1:{site.docs_port}')
    return {
        'page': lambda: readers['page'].docs('/mit-dateien/'),
        'file': lambda: readers['file'].docs(files['picture']),
        'range': lambda: readers['range'].docs(files['picture'], Range='bytes=0-3'),
        'beyond': lambda: readers['beyond'].docs(files['picture'], Range='bytes=99999999-'),
        'former': lambda: readers['former'].docs('/alt/pfad/'),
        'missing': lambda: readers['missing'].docs('/gibt-es-nicht/'),
        'logout': lambda: readers['logout'].request('POST', site.docs + '/konto/abmelden/', {'token': token}),
        'handover': lambda: new.redeem(code),
        'login': lambda: site.client().docs('/mit-dateien/'),
        'no handover': lambda: site.client().redeem('a' * 64),
        'foreign path': lambda: site.client().docs('/wp-login.php'),
        'robots': lambda: site.client().docs('/robots.txt'),
        'method': lambda: site.client().request('PUT', site.docs + '/'),
        'https': lambda: plain.get('/mit-dateien/', Host=DOCS),
    }, readers, new


QUEUED = """header('HTTP/1.1 418 Fremd'); setcookie('fremd', '1'); setcookie('__Host-bioco-docs', 'fremd', ['path' => '/', 'secure' => true]); header('X-Fremd: 1');
    header('Location: https://bioco.test/fremd'); header('Cache-Control: public, max-age=600'); header('Content-Range: bytes 0-1/2'); header('Last-Modified: Thu, 01 Jan 2026 00:00:00 GMT'); echo 'Fremd';"""


@pytest.mark.parametrize('hook', ['load', 'init', 'wp_loaded'])
def test_headers_of_others_never_leave_with_an_answer(site, files, hook):
    requests, _, _ = every_answer(site, files)
    with foreign_code(site, QUEUED, hook):
        answers = {name: send() for name, send in requests.items()}
        assert site.client().get('/').headers['X-Fremd'] == '1', 'the main site keeps them'
    assert {name: answer.status for name, answer in answers.items()} == {
        'page': 200, 'file': 200, 'range': 206, 'beyond': 416, 'former': 302, 'missing': 404, 'logout': 302, 'handover': 302, 'login': 302,
        'no handover': 400, 'foreign path': 404, 'robots': 200, 'method': 405, 'https': 302}
    locations = {name: answer.location for name, answer in answers.items() if answer.location}
    assert locations.pop('login').startswith(site.base + '/dokumentation/konto/anmelden/?') and locations.pop('logout').startswith(site.base + '/wp-login.php?')
    page = site.docs + '/mit-dateien/'
    assert locations == {'former': page, 'handover': page, 'https': page + '?sicher=1'}
    for name, answer in answers.items():
        assert answer.headers.get('X-Fremd') is None and not answer.headers.get('Last-Modified') and b'Fremd' not in answer.body, name
        assert 'public' not in answer.headers['Cache-Control'] and 'no-store' in answer.headers['Cache-Control'], name
        assert bool(answer.headers.get('Content-Range')) == (name in ('range', 'beyond')), name
        cookies = [cookie.split('=')[0] for cookie in answer.headers.get_all('Set-Cookie') or []]
        own = {'handover': 2, 'login': 1, 'logout': 1}.get(name, 0)
        assert len(cookies) == own and all(cookie == SESSION or cookie.startswith(STATE) for cookie in cookies), (name, cookies)
    assert answers['file'].body == png(1600, 900) and answers['range'].body == png(1600, 900)[:4]


@pytest.mark.parametrize('hook', ['load', 'init', 'wp_loaded'])
@pytest.mark.parametrize('end', ['', 'exit;'], ids=['continue', 'exit'])
def test_headers_sent_too_early_close_the_host(site, files, hook, end):
    requests, readers, new = every_answer(site, files)
    # What the gate answers itself comes before these hooks.
    early = {'foreign path', 'robots', 'method', 'https'} if hook != 'load' else set()
    with foreign_code(site, QUEUED + ' flush(); ' + end, hook):
        for name, send in requests.items():
            answer = send()
            if name in early:
                assert answer.status != 503, name
                continue
            assert closed(answer) and answer.headers.get('X-Fremd') is None, name
            assert answer.text.count('<html') == 1 and answer.text.endswith('geschlossen.</p></html>') and 'Fremd' not in answer.text, name
            assert not answer.headers.get('Content-Range') and not answer.headers.get('Content-Disposition'), name
    # Nothing has happened behind the closed page.
    assert readers['logout'].docs('/mit-dateien/').status == 200
    assert new.cookie(SESSION) is None and new.open_docs('/mit-dateien/').status == 200
