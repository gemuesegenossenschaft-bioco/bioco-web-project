"""Import (#357), protected files (#356) and the own host (#358) in one WordPress.

Runs as soon as the code of all three is here. Until then it is skipped as a whole.
"""
import re
from urllib.parse import urlsplit

import pytest

import wordpress_docs_site as docs
from wordpress_docs_hosts import SESSION, two_hosts

PLUGIN = docs.WORDPRESS / 'web/app/mu-plugins/bioco-docs/includes'
COMPLETE = all((PLUGIN / name).is_file() for name in ('files.php', 'import.php'))
# Each test, not the module: pytest reports a run without any test as a failure.
pytestmark = pytest.mark.skipif(not COMPLETE, reason='Needs the files of #356 and the import of #357')
if COMPLETE:
    from docs_import_source import Source
    from test_wordpress_docs_import import apply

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
    (site.entry / 'config.php').unlink()
    try:
        reader = site.client('subscriber')
        assert reader.docs(picture.removeprefix('/dokumentation')).status == 503
        assert f'src="{site.base}{picture}"' in reader.get('/dokumentation/regeln/').text
        assert reader.get(picture).body == docs.png()
    finally:
        site.open_entry()
