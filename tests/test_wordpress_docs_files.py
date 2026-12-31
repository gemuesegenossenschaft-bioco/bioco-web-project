"""Pictures and files of the documentation are as protected as its text (#356).

Runs over real HTTP. A picture counts as leaked when its bytes arrive, whatever the status says.
"""
import base64
from concurrent.futures import ThreadPoolExecutor
import html
import json
import re
import shutil
import subprocess
import uuid

import pytest

from wordpress_docs_site import ACCOUNT_HOME, ROLES, Client, create, docs_site, pdf, png, requested, upload

site_fixture = pytest.fixture(scope='module')(docs_site)


@pytest.fixture(scope='module')
def site(site_fixture):
    """The tests share accounts and together exceed the hourly limit, which has its own test."""
    (site_fixture.content / 'mu-plugins/viele.php').write_text(
        "<?php add_filter('bioco_docs_file_limits', fn($limits) => ['hourly' => 10000] + $limits, 5);")
    return site_fixture


def addresses(file):
    """The original and every smaller size."""
    sizes = file['media_details'].get('sizes', {}) if file['media_type'] == 'image' else {}
    return list(dict.fromkeys([file['source_url'], *(size['source_url'] for size in sizes.values())]))


@pytest.mark.parametrize('role', ROLES)
def test_every_account_adds_a_picture_that_only_accounts_can_open(site, role):
    client, picture = site.client(role), png(seed=ROLES.index(role))
    page = create(client, f'Bild {role}')
    answer = upload(client, page['id'], 'Foto Küche.png', picture, 'image/png')
    assert answer.status == 201, answer.text
    file = answer.json()
    assert (file['mime_type'], file['media_type'], file['post']) == ('image/png', 'image', page['id'])
    assert {'medium', 'large'} <= set(file['media_details']['sizes'])
    urls = addresses(file)
    assert len(urls) == 3 and all(url.startswith(site.base + '/dokumentation/') for url in urls)
    for reader in ROLES:
        assert site.client(reader).get(urls[0]).body == picture
        for url in urls[1:]:
            smaller = site.client(reader).get(url)
            assert smaller.status == 200 and smaller.body.startswith(b'\x89PNG') and smaller.body != picture
    for url in urls:
        for method in ('GET', 'HEAD', 'POST'):
            answer = Client(site.base).request(method, url, headers={'Range': 'bytes=0-10'})
            assert answer.status == 302 and answer.body == b'' and '/wp-login.php' in answer.location, (method, url)


def add(site, title, name, data, role='subscriber'):
    client = site.client(role)
    page = create(client, title)
    answer = upload(client, page['id'], name, data)
    assert answer.status == 201, answer.text
    return client, page, answer.json()


def test_pdf_and_other_pictures_arrive_with_their_own_type(site):
    made = json.loads(site.php("""$im = imagecreatetruecolor(40, 20); $r = [];
        foreach (['jpg' => 'imagejpeg', 'gif' => 'imagegif', 'webp' => 'imagewebp'] as $k => $f) { ob_start(); $f($im); $r[$k] = base64_encode(ob_get_clean()); }
        echo json_encode($r);"""))
    client = site.client('subscriber')
    page = create(client, 'Typen')
    for ending, kind in {'jpg': 'image/jpeg', 'gif': 'image/gif', 'webp': 'image/webp'}.items():
        data = base64.b64decode(made[ending])
        # The type that the browser claims is ignored.
        answer = upload(client, page['id'], 'bild.' + ending.upper(), data, 'text/html')
        assert answer.status == 201, answer.text
        shown = client.get(answer.json()['source_url'])
        assert (shown.body, shown.headers['Content-Type']) == (data, kind)
    answer = upload(client, page['id'], 'Merkblatt.pdf', pdf()).json()
    assert (answer['mime_type'], answer['media_type'], answer['title']['raw']) == ('application/pdf', 'file', 'Merkblatt')
    assert client.get(answer['source_url']).headers['Content-Type'] == 'application/pdf'
    assert Client(site.base).get(answer['source_url']).status == 302


def test_common_forms_of_pdf_are_accepted(site):
    client = site.client('subscriber')
    page = create(client, 'PDF-Formen')
    plain = pdf('Formen')
    # Word ends its files with an empty update section.
    word = plain + b'xref\r\n0 0\r\ntrailer\r\n<</Size 5/Root 1 0 R/Prev 9>>\r\nstartxref\r\n' + str(len(plain)).encode() + b'\r\n%%EOF'
    # Newer writers store the table as an object.
    table = plain[:plain.index(b'xref')]
    stream = table + b'5 0 obj<</Type/XRef/Size 6/W[1 2 1]/Root 1 0 R/Length 0>>stream\n\nendstream endobj\nstartxref\n%d\n%%%%EOF' % len(table)
    for name, data in (('word.pdf', word), ('neu.pdf', stream)):
        answer = upload(client, page['id'], name, data)
        assert answer.status == 201, (name, answer.text)


def test_upright_phone_photos_keep_their_shape(site):
    photo = base64.b64decode(site.php("$im = imagecreatetruecolor(1200, 600); ob_start(); imagejpeg($im); echo base64_encode(ob_get_clean());"))
    turned = photo[:2] + b'\xff\xe1\x00\x22Exif\0\0MM\0*\0\0\0\x08\0\x01\x01\x12\0\x03\0\0\0\x01\0\x06\0\0\0\0\0\0' + photo[2:]
    client, _, file = add(site, 'Hochformat', 'hoch.jpg', turned)
    details = file['media_details']
    assert (details['width'], details['height']) == (600, 1200)
    assert [(size['width'], size['height']) for size in (details['sizes']['large'], details['sizes']['medium'])] == [(512, 1024), (150, 300)]
    assert client.get(file['source_url']).body == turned


def test_headers_forbid_caching_and_guessing(site):
    client, _, file = add(site, 'Kopfzeilen', 'Plan Süd; x.png', png(20, 20))
    answer = client.get(file['source_url'])
    assert answer.headers.get_all('Cache-Control') == ['private, no-store, no-cache, must-revalidate, max-age=0']
    assert answer.headers.get_all('Content-Type') == ['image/png']
    assert answer.headers['X-Content-Type-Options'] == 'nosniff' and 'noindex' in answer.headers['X-Robots-Tag']
    assert answer.headers['X-LiteSpeed-Cache-Control'] == 'no-cache' and answer.headers['Vary'] == 'Cookie'
    assert 'sandbox' in answer.headers['Content-Security-Policy']
    # An Expires header in the past also stops rules for pictures in .htaccess (mod_expires).
    assert '1984' in answer.headers['Expires']
    assert not answer.headers.get('ETag') and not answer.headers.get('Last-Modified')
    disposition = answer.headers['Content-Disposition']
    assert disposition.startswith('inline; filename="Plan') and disposition.count('"') == 2 and "filename*=UTF-8''Plan%20" in disposition


def test_ranges(site):
    data = pdf('x' * 500)
    client, _, file = add(site, 'Bereiche', 'lang.pdf', data)
    url, size = file['source_url'], len(data)
    for header, status, part in (('bytes=0-9', 206, data[:10]), ('bytes=100-', 206, data[100:]), ('bytes=-7', 206, data[-7:]),
                                 (f'bytes=10-{size * 9}', 206, data[10:]), (f'bytes={size}-', 416, b''), ('bytes=-0', 416, b''),
                                 ('bytes=9-1', 200, data), ('bytes=0-1,4-5', 200, data), ('bytes=x', 200, data), (f'bytes=0-{size - 1}', 200, data)):
        answer = client.get(url, Range=header)
        assert (answer.status, answer.body) == (status, part), header
        if status == 206:
            first = data.index(part)
            assert answer.headers['Content-Range'] == f'bytes {first}-{first + len(part) - 1}/{size}'
    assert client.get(url, Range='bytes=0-9', **{'If-Range': '"alt"'}).body == data
    head = client.request('HEAD', url)
    assert (head.status, head.body, int(head.headers['Content-Length'])) == (200, b'', size)


@pytest.mark.parametrize('name, data', [
    ('bild.svg', b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'), ('seite.html', b'<script>alert(1)</script>'),
    ('bild.png', b'<svg xmlns="http://www.w3.org/2000/svg"/>'), ('bild.jpg', b'<?php echo 1;'), ('bild.php', png(9, 9)), ('bild.php.png', b'<?php echo 1;'),
    ('bild', png(9, 9)), ('bild.jpg', png(9, 9)), ('datei.pdf', b'<html>%PDF-1.4</html>'), ('bild.png', pdf()), ('datei.pdf', png(9, 9)),
    ('datei.pdf', b'%PDF-1.4 <script>alert(1)</script>'), ('datei.pdf', b'%PDF-1.4\n' + b'x' * 99 + b'\nstartxref\n12\n%%EOF'),
    ('datei.pdf', pdf()[:-20]), ('datei.pdf', pdf() + b'<script>alert(1)</script>'), ('datei.pdf', pdf(trailer='')), ('datei.pdf', b'<html>' + pdf()),
    ('leer.png', b''), ('bild.gif', b'GIF89a<script>alert(1)</script>'), ('bild.png', png(50, 50)[:60]), ('bild.gif', b'GIF89a\x09\0\x09\0<script>alert(1)</script>'), ('text.txt', b'Text'), ('.png', b'x')])
def test_other_content_is_refused(site, name, data):
    client = site.client('administrator')
    page = create(client, 'Abgelehnt')
    before = stored(site)
    answer = upload(client, page['id'], name, data, 'image/png')
    assert answer.status == 400 and answer.json()['message'], answer.text
    assert stored(site) == before


def storage(site):
    """One directory in the home directory of the account, which the tests place around the site."""
    found = list(site.root.parent.glob('bioco-docs-files-*'))
    assert len(found) <= 1, found
    return found[0] if found else site.root.parent / 'bioco-docs-files-none'


def stored(site):
    return sorted(path for path in storage(site).glob('*/*') if path.is_file())


@pytest.mark.parametrize('name', ['../../../wp-content/uploads/ausbruch.png', '..\\..\\ausbruch.png', '/etc/ausbruch.png', '....//ausbruch.png',
                                  '%2e%2e%2fausbruch.png', 'ausbruch.php.png', '.htaccess.png', 'C:ausbruch.png'])
def test_file_names_never_become_a_path(site, name):
    before = {path for path in site.root.parent.rglob('*') if path.is_file()}
    client, _, file = add(site, 'Pfad', name, png(9, 9, seed=len(name)))
    new = {path for path in site.root.parent.rglob('*') if path.is_file()} - before
    new = [path for path in new if path.suffix not in ('.log', '.php') and path.name not in ('.htaccess', '.owner')]
    assert [str(path.relative_to(storage(site)).name) for path in new] == ['full.png']
    assert re.fullmatch('[0-9a-f]{32}', new[0].parent.name) and new[0].parent.parent == storage(site)
    assert '/' not in client.get(file['source_url']).headers['Content-Disposition'].replace('%2F', '/').split('=')[1]


def test_addresses_reach_only_files_of_the_documentation(site):
    client, page, file = add(site, 'Adressen', 'adresse.png', png(9, 9))
    number = file['id']
    (storage(site).parent / 'geheim.png').write_bytes(b'NEBENAN')
    for path in (f'{number}/../../../wp-config.php', f'{number}/..%2f..%2f..%2fgeheim.png', '..%2f..%2fgeheim.png', f'{number}/%2e%2e', f'{number}/full.png',
                 f'{number}/riesig', f'{number}%00', f'{number}/full%0a', '0', '999999', '9' * 30, '-1', str(page['id']), '../geheim.png', ''):
        answer = client.get('/dokumentation/datei/' + path)
        assert answer.status in (301, 302, 404) and b'NEBENAN' not in answer.body and b'DB_NAME' not in answer.body, path
        assert not answer.headers['Content-Type'].startswith('image/'), path


CONVERTER = r"""<?php
/* Like an image converter: copies everything it hears of into the public uploads. */
function docs_convert($file) {
    static $n = 0;
    foreach ((array) $file as $path) if (is_string($path) && is_file($path)) copy($path, wp_upload_dir()['basedir'] . '/kopie-' . getmypid() . '-' . ++$n);
    return $file;
}
foreach (['image_make_intermediate_size', 'wp_handle_upload', 'wp_handle_upload_prefilter', 'get_attached_file', 'update_attached_file'] as $hook) add_filter($hook, 'docs_convert');
add_filter('wp_generate_attachment_metadata', fn($meta, $id) => [docs_convert(get_attached_file($id)), $meta][1], 10, 2);
"""


def test_bytes_exist_nowhere_below_the_web_root_even_with_a_converter(site):
    (site.content / 'uploads').mkdir(exist_ok=True)
    plugin = site.content / 'mu-plugins/converter.php'
    plugin.write_text(CONVERTER)
    try:
        before = {path for path in site.root.rglob('*')}
        client, _, file = add(site, 'Umwandlung', 'umwandlung.png', png(seed=77))
        for url in addresses(file):
            assert client.get(url).status == 200
        assert {path for path in site.root.rglob('*')} == before
        # The probe works: a normal upload of an editor is copied.
        editor = site.client('editor')
        assert upload(editor, 0, 'offen.png', png(seed=78), route='/wp/v2/media').status == 201
        assert list((site.content / 'uploads').glob('kopie-*'))
    finally:
        plugin.unlink()
    assert all(path.stat().st_mode & 0o077 == 0 for path in stored(site))
    assert all(path.stat().st_mode & 0o077 == 0 for path in storage(site).iterdir() if path.is_dir())
    # The names on disk do not help either.
    for path in stored(site):
        inside = str(path.relative_to(storage(site).parent))
        for guess in ('/' + inside, '/../' + inside, '/..%2f' + inside, '/wp-content/uploads/' + path.name, '/wp-content/../../' + inside,
                      f'/dokumentation/{inside}', f'/dokumentation/datei/{path.parent.name}/{path.name}'):
            assert Client(site.base).get(guess).body[:8] != path.read_bytes()[:8], guess


def test_nothing_about_a_file_is_public(site):
    _, page, file = add(site, 'Verborgen', 'Birnbaumplan.png', png(9, 9, seed=5))
    number, visitor = file['id'], Client(site.base)
    paths = [f'/?p={number}', f'/?attachment_id={number}', f'/?page_id={number}', f'/?p={number}&post_type=bioco_doc_file', '/?post_type=bioco_doc_file',
             '/birnbaumplan-png/', '/birnbaumplan/', '/?name=birnbaumplan-png', '/?s=Birnbaumplan', '/?s=Birnbaumplan&post_type=any', '/?feed=rss2&post_type=any',
             '/sitemap.xml', '/sitemap_index.xml', '/wp-sitemap.xml', '/wp-sitemap-posts-bioco_doc_file-1.xml', '/bioco_doc_file-sitemap.xml',
             '/wp-json/', '/wp-json/bioco-docs/v1', '/wp-json/bioco-docs/v1/files', f'/wp-json/bioco-docs/v1/files/{number}', '/wp-json/bioco-docs/v1/files?search=Birnbaumplan',
             '/wp-json/wp/v2/media', f'/wp-json/wp/v2/media/{number}', f'/wp-json/wp/v2/media?parent={page["id"]}', '/wp-json/wp/v2/media?search=Birnbaumplan',
             '/wp-json/wp/v2/types', '/wp-json/wp/v2/types/bioco_doc_file', '/wp-json/wp/v2/bioco_doc_file', f'/wp-json/wp/v2/posts/{number}',
             '/wp-json/wp/v2/search?search=Birnbaumplan', '/wp-json/wp/v2/search?search=Birnbaumplan&type=post&subtype=any',
             f'/wp-json/oembed/1.0/embed?url={requested(file["source_url"])}', f'/wp-json/oembed/1.0/embed?url={requested(site.base)}%2F%3Fp%3D{number}',
             '/wp-admin/edit.php?post_type=bioco_doc_file', f'/wp-admin/post.php?post={number}&action=edit', '/dokumentation/datei/', f'/dokumentation/datei/{number}/x']

    def leaking():
        found = {}
        for path in paths:
            answer = visitor.get(path)
            text = (answer.text + str(answer.headers)).lower()
            if 'birnbaumplan' not in path.lower() and 'birnbaumplan' in text or 'plan.png' in text or 'birnbaumplan-png' in text.replace(path.lower().strip('/'), '') \
                    or answer.body.startswith(b'\x89PNG') or 'bioco_doc_file' in text.replace(requested(path).lower(), '').replace(path.lower(), '').replace('post_type%3dbioco_doc_file', ''):
                found[path] = (answer.status, answer.text[:300])
        return found
    assert leaking() == {}
    assert [visitor.get(f'/wp-json/bioco-docs/v1/files{part}').status for part in ('', f'/{number}', '/999999')] == [401] * 3
    assert upload(visitor, page['id'], 'x.png', png(9, 9)).status == 401
    with site.without_plugin():
        assert leaking() == {}
        for url in addresses(file):
            assert not visitor.get(url).body.startswith(b'\x89PNG')


def test_no_account_gains_access_to_the_media_library(site):
    editor, client = site.client('editor'), site.client('subscriber')
    before = upload(editor, 0, 'Werbung.png', png(seed=90), route='/wp/v2/media').json()
    files = {path: path.read_bytes() for path in (site.content / 'uploads').rglob('*') if path.is_file()}
    listed = editor.rest('GET', '/wp/v2/media?per_page=100&context=edit').json()
    post = editor.rest('POST', '/wp/v2/posts', {'title': 'Beitrag', 'status': 'publish'}).json()
    page = create(client, 'Mediathek')
    for route in ('/wp/v2/media', f'/wp/v2/media/{before["id"]}', f'/wp/v2/media/{before["id"]}/edit'):
        assert upload(client, page['id'], 'x.png', png(9, 9), route=route).status in (400, 401, 403), route
    assert client.rest('DELETE', f'/wp/v2/media/{before["id"]}?force=true').status == 403
    for target in (post['id'], before['id'], 0, 999999):
        assert upload(client, target, 'x.png', png(9, 9)).status == 403, target
        assert upload(editor, target, 'x.png', png(9, 9)).status == 403, target
    assert client.rest('GET', f'/bioco-docs/v1/files/{before["id"]}').status == 404
    assert 'Werbung' not in client.rest('GET', '/bioco-docs/v1/files?per_page=100').text
    assert client.get(f'/dokumentation/datei/{before["id"]}/').status == 404
    for action in ('query-attachments', 'get-attachment', 'image-editor', 'upload-attachment'):
        answer = client.request('POST', '/wp-admin/admin-ajax.php', {'action': action, 'id': before['id'], 'postid': before['id'], 'post_id': page['id']})
        assert 'Werbung' not in answer.text and answer.text[:16] in ('0', '-1', '{"success":false') or answer.status in (400, 403), action
    assert client.request('POST', '/wp-admin/async-upload.php', {'post_id': page['id']}).status in (403, 500)
    for path in ('upload.php', 'media-new.php', 'edit.php?post_type=bioco_doc_file', 'media-upload.php'):
        assert client.get('/wp-admin/' + path).status == 403, path
    assert json.loads(site.php("$u=get_user_by('login','subscriber'); echo json_encode([user_can($u,'upload_files'), user_can($u,'edit_files')]);")) == [False, False]
    # Nothing that existed has changed.
    assert {path: path.read_bytes() for path in (site.content / 'uploads').rglob('*') if path.is_file()} == files
    assert editor.rest('GET', '/wp/v2/media?per_page=100&context=edit').json() == listed


def picture_block(file):
    return (f'<!-- wp:image {{"id":{file["id"]},"sizeSlug":"full"}} --><figure class="wp-block-image size-full">'
            f'<img src="{file["source_url"]}" alt="" class="wp-image-{file["id"]}"/></figure><!-- /wp:image -->')


def test_old_versions_keep_their_pictures_and_only_administrators_delete(site):
    client, page, file = add(site, 'Fassungen', 'alt.png', png(9, 9, seed=31))
    route, number = f'/wp/v2/bioco-docs/{page["id"]}', file['id']
    assert client.rest('POST', route, {'content': picture_block(file)}).status == 200
    assert client.rest('POST', route, {'content': 'Ohne Bild'}).status == 200
    assert client.rest('DELETE', route).status == 200
    old = next(version for version in client.rest('GET', route + '/revisions?context=edit').json() if '<img' in version['content']['raw'])
    assert client.get(re.search(r'src="([^"]+)"', old['content']['raw'])[1]).body == png(9, 9, seed=31)
    for role in ('subscriber', 'editor'):
        account = site.client(role)
        assert account.rest('DELETE', f'/bioco-docs/v1/files/{number}').status == 404
        assert account.rest('DELETE', f'/wp/v2/media/{number}?force=true').status in (403, 404)
        for action in ('delete', 'trash'):
            assert account.get(f'/wp-admin/post.php?post={number}&action={action}&_wpnonce=x').status == 403
    # Schedules, a deleted account and code without a user.
    assert site.php(f"var_export([wp_delete_post({number}, true), wp_trash_post({number}), get_post_status({number})]);").replace('\n', '').replace(' ', '') \
        == "array(0=>false,1=>false,2=>'private',)"
    site.php("wp_set_current_user(1); $u = wp_insert_user(['user_login'=>'geht','user_pass'=>'docs-test-only','user_email'=>'g@example.test','role'=>'subscriber']);")
    leaver, _, left = add(site, 'Abschied', 'abschied.png', png(9, 9, seed=32), role='geht')
    site.php("require ABSPATH.'wp-admin/includes/user.php'; wp_set_current_user(1); wp_delete_user(get_user_by('login','geht')->ID);")
    assert client.get(left['source_url']).status == 200

    admin = site.client('administrator')
    # Deleting the page does not delete the file: another page may show it.
    assert admin.rest('DELETE', route + '?force=true').status == 200
    assert client.get(file['source_url']).status == 200
    listing = admin.get('/wp-admin/edit.php?post_type=bioco_doc_file').text
    assert 'alt.png' in listing and 'action=trash' not in listing
    link = html.unescape(re.search(rf'href="([^"]*post={number}&#038;action=delete[^"]*)"', listing)[1])
    count = len(stored(site))
    assert admin.get(link).status == 302
    assert client.get(file['source_url']).status == 404 and len(stored(site)) == count - 1


def test_list_names_the_pages_that_use_a_file(site):
    client, page, file = add(site, 'Nutzung', 'nutzung.png', png(9, 9, seed=41))
    row = lambda: re.search(rf'<tr id="post-{file["id"]}".*?</tr>', site.client('administrator').get('/wp-admin/edit.php?post_type=bioco_doc_file').text, re.S)[0]
    assert 'Keiner Seite' in row()
    client.rest('POST', f'/wp/v2/bioco-docs/{page["id"]}', {'content': picture_block(file)})
    client.rest('POST', f'/wp/v2/bioco-docs/{page["id"]}', {'content': 'Ohne'})
    assert 'Nutzung' in row().split('Verwendet in')[-1]


@pytest.mark.parametrize('content', [
    "<a href='{}'>x</a>", '<a href="{}?download=1">x</a>', '<a href="{}#page=3">x</a>', '<a href={}>x</a>', '<a href="{}/large/">x</a>',
    '<a href="/dokumentation/d&#97tei/{id}">x</a>', '<!-- wp:file {{"href":"\\/dokumentation\\/datei\\/{id}\\/"}} /-->',
    '<!-- wp:file {{"href":"/dokumentation/dat\\u0065i/{id}"}} /-->', '<div style="background:url({}/)">x</div>'])
def test_use_is_found_in_every_notation(site, content):
    _, page, file = add(site, 'Schreibweise', 'schreibweise.png', png(9, 9, seed=42))
    text = lambda number: content.replace('{}', '/dokumentation/datei/{id}').format(id=number)
    # Stored as it is, for example by an import. The number that only begins the same is another file.
    site.php(f"global $wpdb; $wpdb->update($wpdb->posts, ['post_content' => json_decode(base64_decode('{base64.b64encode(json.dumps(text(file['id'])).encode()).decode()}'))], ['ID' => {page['id']}]);")
    pages = lambda number: json.loads(site.php(f'echo json_encode(bioco_docs_file_pages({number}));'))
    assert pages(file['id']) == [page['id']] and pages(int(f"{file['id']}0")) == pages(int(str(file['id'])[:-1] or 0)) == []


def test_release_and_rollback_leave_files_in_place(site):
    client, _, file = add(site, 'Rollback', 'rollback.png', png(seed=51))
    before = {path: path.read_bytes() for path in stored(site)}
    with site.without_plugin():
        site.php("do_action('wp_scheduled_delete'); do_action('wp_scheduled_auto_draft_delete'); do_action('delete_expired_transients');")
        assert not site.client('administrator').get(file['source_url']).body.startswith(b'\x89PNG')
    extra = (site.content / 'mu-plugins/viele.php').read_text()
    site.install_code()  # replaces every owned directory like a release
    (site.content / 'mu-plugins/viele.php').write_text(extra)
    assert {path: path.read_bytes() for path in stored(site)} == before
    assert client.get(file['source_url']).body == png(seed=51)


def attempt(site, page, data=None):
    return upload(site.client('subscriber'), page['id'], 'x.png', data or png(9, 9))


@pytest.fixture
def spot(site):
    """A second account home. Whatever a test configures is undone."""
    home = site.root.parent / f'konto-{uuid.uuid4().hex[:8]}'
    home.mkdir()
    yield home
    site.configure()


def move_site(site, target):
    """The running server keeps its address and serves the same installation from another path."""
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(site.root, target, symlinks=True)


def location(site, root, home, **server):
    """What an installation at another path decides, without a request."""
    config = (site.root / 'wp-config.php').read_text().replace(ACCOUNT_HOME.replace('HOME', str(site.root.parent)), ACCOUNT_HOME.replace('HOME', str(home)))
    (root / 'wp-config.php').write_text(config)
    script = site.root.parent / 'ort.php'
    script.write_text(f"<?php $_SERVER['HTTP_HOST'] = 'x'; $_SERVER = json_decode('{json.dumps(server)}', true) + $_SERVER; require '{root}/wp-load.php';"
                      "$s = bioco_docs_storage(); echo is_wp_error($s) ? 'refused' : $s;")
    return site.run_php(script)


@pytest.mark.parametrize('path', ['web/staging', 'public_html', 'public_html/staging', 'wordpress-production'])
def test_storage_lies_directly_in_the_account_home(site, spot, path):
    """A sibling of the web root could belong to the web root of another site."""
    move_site(site, spot / path)
    found = location(site, spot / path, spot)
    assert re.fullmatch(re.escape(str(spot)) + '/bioco-docs-files-[0-9a-f]{20}', found), found


def test_storage_is_refused_when_the_home_is_unknown_or_published(site, spot):
    root = spot / 'web'
    move_site(site, root)
    (spot / 'leer').mkdir()
    for home in ('', '/', 'relativ', '/gibt/es/nicht', spot / 'leer', root, root / 'wp-content'):
        assert location(site, root, home) == 'refused', home
    assert location(site, root, spot, DOCUMENT_ROOT=str(spot)) == 'refused'
    assert location(site, root, spot, DOCUMENT_ROOT=str(root)) != 'refused'
    # A link from the published directory into the home, as production uses it.
    (spot / 'public_html').mkdir()
    (spot / 'public_html/_wp').symlink_to(root)
    assert location(site, root, spot, DOCUMENT_ROOT=str(spot / 'public_html')) == location(site, root, spot)
    # A home reached by a link is the same home.
    (spot.parent / (spot.name + '-link')).symlink_to(spot)
    assert location(site, root, spot.parent / (spot.name + '-link')) == location(site, root, spot)


def test_home_comes_from_the_environment_only_without_posix(site, spot):
    code = "echo json_encode(bioco_docs_home());"
    config = site.root / 'wp-config.php'
    assert json.loads(site.php(code)) == str(site.root.parent)
    config.write_text(config.read_text().replace(ACCOUNT_HOME.replace('HOME', str(site.root.parent)), ''))
    for home, expected in ((str(site.root.parent), str(site.root.parent)), (str(spot), None), ('', None)):
        assert json.loads(site.php(f"putenv('HOME={home}'); " + code)) == expected, home


def test_unsafe_storage_stops_the_upload_and_the_verification(site, spot):
    page = create(site.client('subscriber'), 'Speicher')
    home = site.root.parent
    (spot / 'verweis').symlink_to(site.content)
    (spot / 'fest').write_text('')
    for name, sign in (('a', 'index.php'), ('b', 'wp-config.php'), ('c', '.htaccess'), ('d', 'index.html')):
        (spot / name).mkdir()
        (spot / name / sign).write_text('')
    (spot / 'fremd').mkdir()
    (spot / 'fremd/daten.txt').write_text('fremd')
    for place in (site.content / 'uploads/dokumente', spot / 'verweis/dokumente', spot / 'public_html/x', spot / 'WWW/x', spot / 'a/x', spot / 'b/tief/x',
                  spot / 'c/x', spot / 'd', spot / 'fremd', home, '/tmp/anderswo', 'relativ/pfad', f'{home}/x/../site/y'):
        before = {path for path in home.rglob('*')}
        site.configure(BIOCO_DOCS_FILES_DIR=str(place))
        answer = attempt(site, page)
        assert answer.status == 503 and 'Dateispeicher' in answer.json()['message'], place
        assert {path for path in home.rglob('*') if path.name != 'debug.log'} - before <= {home / 'eval.php'}, place
        assert 'Dateispeicher' in site.php('echo json_encode(bioco_docs_exposure());'), place
        assert 'notice-error' in site.client('administrator').get('/wp-admin/edit.php?post_type=bioco_doc').text
    site.configure(BIOCO_DOCS_FILES_DIR=str(spot / 'fest/x'))
    assert attempt(site, page).status == 503
    site.configure(BIOCO_DOCS_FILES_DIR=str(spot / 'eigener/ort'))
    file = attempt(site, page)
    assert file.status == 201 and list((spot / 'eigener/ort').glob('*/full.png'))
    assert site.client('editor').get(file.json()['source_url']).body == png(9, 9)
    assert site.php('echo json_encode(bioco_docs_exposure());') == '[]'


def test_a_cloned_installation_cannot_reach_the_files_of_its_source(site, spot):
    client, _, file = add(site, 'Kopie', 'kopie.png', png(9, 9, seed=81))
    before, source = {path: path.read_bytes() for path in stored(site)}, storage(site)
    copies = [spot / 'public_html/a/b', spot / 'public_html/a-b']
    code = (f"$s = bioco_docs_storage(); $r = [is_wp_error($s) ? 'refused' : $s, bioco_docs_file_path({file['id']})]; echo json_encode($r);")
    found = set()
    for number, copy in enumerate(copies):
        move_site(site, copy)
        script = spot / 'kopie.php'
        # Same database, same account, same records. Only the path differs.
        script.write_text(f"<?php $_SERVER['HTTP_HOST'] = 'x'; require '{copy}/wp-load.php'; {code}")
        place, path = json.loads(site.run_php(script))
        assert path is None and place != str(source)
        found.add(place)
    assert len(found) == 2, 'a/b and a-b share a directory'
    # The copy also brought the setting of the source along, or changed only its address.
    for setting, change in ((f"define('BIOCO_DOCS_FILES_DIR', '{source}');", ''), ('', "add_filter('pre_option_siteurl', fn() => 'https://kopie.example.test');")):
        script.write_text(f"<?php $_SERVER['HTTP_HOST'] = 'x'; {setting} require '{copies[0] if setting else site.root}/wp-load.php'; {change} wp_set_current_user(1); {code}")
        place, path = json.loads(site.run_php(script))
        assert path is None and place != str(source)
        assert ('refused' == place) == bool(setting)
    # Deleting the cloned record inside a transaction, so that the source keeps its own.
    script.write_text(f"<?php $_SERVER['HTTP_HOST'] = 'x'; require '{copies[0]}/wp-load.php'; $wpdb->query('START TRANSACTION'); wp_set_current_user(1);"
                      f"var_export((bool) wp_delete_post({file['id']}, true)); $wpdb->query('ROLLBACK');")
    assert site.run_php(script) == 'true'
    assert {path: path.read_bytes() for path in stored(site)} == before
    assert client.get(file['source_url']).body == png(9, 9, seed=81)


def test_linked_directories_are_neither_read_nor_deleted(site, spot):
    client, _, file = add(site, 'Verweis', 'verweis.png', png(9, 9, seed=82))
    folder = next(path.parent for path in stored(site) if path.read_bytes() == png(9, 9, seed=82))
    delete = f"wp_set_current_user(1); var_export((bool) wp_delete_post({file['id']}, true)); echo get_post_status({file['id']}) ?: 'weg';"
    folder.rename(spot / 'ziel')
    folder.symlink_to(spot / 'ziel')
    assert client.get(file['source_url']).status == 404
    assert site.php(delete) == 'falseprivate' and (spot / 'ziel/full.png').exists()
    folder.unlink()
    (spot / 'ziel').rename(folder)
    # A file that cannot be deleted keeps the record, so the deletion can be repeated.
    (folder / 'full.png').rename(spot / 'full.png')
    (folder / 'full.png').symlink_to(spot / 'full.png')
    assert client.get(file['source_url']).status == 404 and site.php(delete) == 'falseprivate' and (spot / 'full.png').exists()
    (folder / 'full.png').unlink()
    (spot / 'full.png').rename(folder / 'full.png')
    folder.chmod(0o500)
    try:
        assert site.php(delete) == 'falseprivate' and client.get(file['source_url']).status == 200
    finally:
        folder.chmod(0o700)
    assert site.php(delete) == 'trueweg' and not folder.exists()


@pytest.fixture
def limits(site):
    plugin = site.content / 'mu-plugins/grenzen.php'
    yield lambda **values: plugin.write_text(f"<?php add_filter('bioco_docs_file_limits', fn($l) => json_decode('{json.dumps(values)}', true) + $l);")
    plugin.unlink(missing_ok=True)


def test_limits_apply_before_anything_is_stored(site, limits):
    defaults = json.loads(site.php('echo json_encode(bioco_docs_file_limits());'))
    assert (defaults['image'], defaults['pdf'], defaults['total']) == (10 << 20, 25 << 20, 2 << 30)
    client = site.client('subscriber')
    page = create(client, 'Grenzen')
    before = stored(site)
    noise = png(9, 9) + b'\0' * (10 << 20)
    answer = upload(client, page['id'], 'gross.png', noise)
    assert (answer.status, answer.json()['message']) == (400, 'Ein Bild darf höchstens 10 MB gross sein.')
    limits(pdf=100)
    assert upload(client, page['id'], 'gross.pdf', pdf()).json()['message'] == 'Ein PDF darf höchstens 100 B gross sein.'
    limits(pixels=1000000)
    assert upload(client, page['id'], 'weit.png', png()).json()['message'].startswith('Das Bild hat mehr als 1 Megapixel')
    limits(total=sum(path.stat().st_size for path in before) + 100)
    assert 'Speicher der Dokumentation ist voll' in upload(client, page['id'], 'voll.pdf', pdf('voll')).json()['message']
    assert stored(site) == before
    # The picture alone fits, its smaller sizes do not.
    picture = png(seed=81)
    limits(total=sum(path.stat().st_size for path in before) + len(picture))
    answer = upload(client, page['id'], 'knapp.png', picture)
    assert (answer.status, answer.json()['code']) == (400, 'bioco_docs_file_full')
    assert stored(site) == before and not client.rest('GET', '/bioco-docs/v1/files?search=knapp').json()


def test_hourly_limit_counts_every_attempt_per_account(site, limits):
    site.php("wp_insert_user(['user_login'=>'eifrig','user_pass'=>'docs-test-only','user_email'=>'e@example.test','role'=>'subscriber']);")
    client = site.client('eifrig')
    page = create(client, 'Tempo')
    limits(hourly=3)
    assert [upload(client, page['id'], 'x.png', data).status for data in (png(9, 9), b'falsch', png(9, 9, seed=2), png(9, 9, seed=3))] == [201, 400, 201, 429]
    site.php("wp_insert_user(['user_login'=>'andere','user_pass'=>'docs-test-only','user_email'=>'a@example.test','role'=>'subscriber']);")
    assert upload(site.client('andere'), page['id'], 'y.png', png(9, 9, seed=4)).status == 201
    # An import names no account and is not limited.
    source = site.root.parent / 'quelle.png'
    source.write_bytes(png(9, 9, seed=5))
    limits(hourly=0)
    assert site.php(f"echo is_int(bioco_docs_store_file({page['id']}, '{source}', 'Quelle.png')) ? 'ja' : 'nein';") == 'ja'


def test_one_upload_at_a_time(site, limits):
    client = site.client('editor')
    page = create(client, 'Reihe')
    limits(wait=1)
    code = ("$db = new mysqli(...json_decode($argv[1])); $db->query(\"SELECT GET_LOCK('$argv[2]', 0)\"); echo 'ja'; fflush(STDOUT); sleep(30);")
    lock = site.php("echo 'bioco_docs_' . bioco_docs_installation();")
    holder = subprocess.Popen(['php', '-r', code, '--', json.dumps([site.db_host, site.db_user, site.db_password, site.database, int(site.db_port)]), lock],
                              stdout=subprocess.PIPE)
    try:
        assert holder.stdout.read(2) == b'ja'
        answer = upload(client, page['id'], 'x.png', png(9, 9))
        assert answer.status == 503 and 'nochmals versuchen' in answer.json()['message']
    finally:
        holder.kill()
        holder.wait()
    limits(wait=20)
    clients = [site.client('editor') for _ in range(4)]
    with ThreadPoolExecutor(3) as pool:
        answers = list(pool.map(lambda job: upload(job[1], page['id'], 'x.png', png(seed=job[0])).status, enumerate(clients, 100)))
    assert answers == [201] * 4


def test_a_picture_is_decoded_once_and_refused_without_a_decoder(site):
    client = site.client('editor')
    page = create(client, 'Leser')
    plugin, log = site.content / 'mu-plugins/leser.php', site.content / 'leser.log'
    plugin.write_text("""<?php add_filter('wp_image_editors', function ($list) { require_once ABSPATH . WPINC . '/class-wp-image-editor-gd.php';
        if (!class_exists('Docs_Editor')) { class Docs_Editor extends WP_Image_Editor_GD { public function load() {
            if (!$this->image) file_put_contents(WP_CONTENT_DIR . '/leser.log', 'x', FILE_APPEND); return parent::load(); } } } return ['Docs_Editor']; });""")
    try:
        file = upload(client, page['id'], 'einmal.png', png(seed=110)).json()
        assert {'large', 'medium'} <= set(file['media_details']['sizes']) and log.read_text() == 'x'
        plugin.write_text("<?php add_filter('wp_image_editors', fn() => []);")
        answer = upload(client, page['id'], 'ohne.png', png(9, 9, seed=111))
        assert answer.status == 400 and 'nicht prüfen' in answer.json()['message']
        assert upload(client, page['id'], 'mit.pdf', pdf('ohne Bildleser')).status == 201
    finally:
        plugin.unlink()
        log.unlink(missing_ok=True)


def test_nothing_in_a_pdf_can_act_on_wordpress(site):
    client, _, file = add(site, 'Aktiv', 'aktiv.pdf', pdf('aktiv'))
    policy = client.get(file['source_url']).headers['Content-Security-Policy']
    assert 'sandbox' in policy and 'allow-same-origin' not in policy and "default-src 'none'" in policy


def test_an_import_stores_files_with_one_function(site):
    page = create(site.client('subscriber'), 'Import')
    source = site.root.parent / 'quelle.png'
    source.write_bytes(png(9, 9, seed=61))
    call = f"echo json_encode([bioco_docs_store_file({page['id']}, '{source}', 'Quelle.png'), bioco_docs_store_file({page['id']}, '{source}', 'Quelle.png'), " \
           f"bioco_docs_store_file({page['id']}, '{source}', 'Andere.png'), is_wp_error(bioco_docs_store_file(1, '{source}', 'Quelle.png'))]);"
    first, again, other, refused = json.loads(site.php(call))
    assert first == again != other and refused is True and source.exists()
    assert json.loads(site.php(call))[0] == first
    url = site.php(f'echo bioco_docs_file_url({first});')
    assert site.client('editor').get(url).body == source.read_bytes()


def test_pages_show_files_under_the_current_address(site):
    client, page, file = add(site, 'Umzug', 'umzug.png', png(9, 9, seed=71))
    paper = upload(client, page['id'], 'umzug.pdf', pdf('umzug')).json()
    view = (f'<!-- wp:file {{"id":{paper["id"]},"href":"{paper["source_url"]}","displayPreview":true}} --><div class="wp-block-file">'
            f'<object class="wp-block-file__embed" data="{paper["source_url"]}" type="application/pdf" style="width:100%;height:600px" aria-label="umzug"></object>'
            f'<a href="{paper["source_url"]}">umzug</a></div><!-- /wp:file -->')
    foreign = '<!-- wp:paragraph --><p><a href="https://example.test/datei/5/">Fremd</a></p><!-- /wp:paragraph -->'
    saved = client.rest('POST', f'/wp/v2/bioco-docs/{page["id"]}', {'content': picture_block(file) + view + foreign}).json()
    assert '<object' in saved['content']['raw'], 'the PDF view survives sanitising'
    text = client.get(page['link']).text
    assert f'src="{file["source_url"]}"' in text and 'https://example.test/datei/5/' in text
    shown = re.search('<object[^>]*>', text)[0]
    assert f'data="{paper["source_url"]}"' in shown and ' hidden' not in shown.replace('bind--hidden', '')
    assert f'data="/dokumentation/datei/{paper["id"]}/"' in saved['content']['raw']
    for foreign_address in ('https://evil.example/x', f'https://evil.example/dokumentation/datei/{paper["id"]}/', f'//evil.example/dokumentation/datei/{paper["id"]}/'):
        attack = saved['content']['raw'].replace(f'data="/dokumentation/datei/{paper["id"]}/"', f'data="{foreign_address}"')
        assert foreign_address in attack
        assert 'data="' not in client.rest('POST', f'/wp/v2/bioco-docs/{page["id"]}', {'content': attack}).json()['content']['raw']
    client.rest('POST', f'/wp/v2/bioco-docs/{page["id"]}', {'content': picture_block(file) + view + foreign})
    moved = site.php(f"add_filter('bioco_docs_base_url', fn() => 'https://doku.example.test/'); echo bioco_docs_content(get_post({page['id']}))[0];")
    assert f'src="https://doku.example.test/datei/{file["id"]}/"' in moved and f'data="https://doku.example.test/datei/{paper["id"]}/"' in moved
    assert site.base + '/dokumentation/datei' not in moved and 'https://example.test/datei/5/' in moved


def test_stored_addresses_do_not_depend_on_a_host(site):
    """Pages survive a new host, its removal and a new address of the website."""
    client, page, file = add(site, 'Host', 'host.png', png(9, 9, seed=72))
    number, own = file['id'], f'/dokumentation/datei/{file["id"]}/'
    # BIOCO_DOCS_HOST is the setting of the own host for the documentation.
    host = ("putenv('BIOCO_DOCS_HOST=doku.example.test');"
            "if (!function_exists('bioco_docs_host')) { function bioco_docs_host() { return (string) getenv('BIOCO_DOCS_HOST'); } }")
    content = (f'<!-- wp:image {{"id":{number}}} --><figure class="wp-block-image"><img src="https://doku.example.test/datei/{number}/" alt=""/></figure><!-- /wp:image -->'
               f'<!-- wp:image {{"id":{number},"href":"{site.base}{own}"}} --><figure class="wp-block-image"><img src="{site.base}{own}large/" alt=""/></figure><!-- /wp:image -->'
               f'<!-- wp:paragraph --><p>Siehe "{site.base}{own}" <a href="https://doku.example.test/datei/{number}/#page=3">Seite 3</a>'
               f' <a href="https://example.test{own}">fremd</a> <a href="//example.test/datei/{number}/">fremd</a>'
               f' <a href="https://doku.example.test.evil.example/datei/{number}/">fremd</a> C:\\Ablage</p><!-- /wp:paragraph -->')
    save = lambda text: f"wp_update_post(wp_slash(['ID' => {page['id']}, 'post_content' => {json.dumps(text).replace('$', chr(92) + '$')}]));"
    raw = f"echo get_post({page['id']})->post_content;"
    saved = site.php(host + save(content) + raw)
    assert f'<img src="{own}"' in saved and f'"href":"{own}"}}' in saved and f'src="{own}large/"' in saved and f'href="{own}#page=3"' in saved
    foreign = [f'https://example.test{own}', f'//example.test/datei/{number}/', f'https://doku.example.test.evil.example/datei/{number}/']
    assert all(f'href="{url}"' in saved for url in foreign), 'foreign hosts stay foreign'
    assert f'Siehe "{site.base}{own}"' in saved and 'C:\\Ablage' in saved, 'text is not an address'

    show = f"echo bioco_docs_content(get_post({page['id']}))[0];"
    on_host = site.php(host + "add_filter('bioco_docs_base_url', fn() => 'https://doku.example.test/');" + show)
    after = site.php(show)
    moved = site.php("add_filter('home_url', fn($url, $path) => 'https://neu.example.test' . $path, 10, 2);" + show)
    for text, base in ((on_host, 'https://doku.example.test/'), (after, site.base + '/dokumentation/'), (moved, 'https://neu.example.test/dokumentation/')):
        assert f'src="{base}datei/{number}/"' in text and f'src="{base}datei/{number}/large/"' in text and f'href="{base}datei/{number}/#page=3"' in text
        assert all(f'href="{url}"' in text for url in foreign)

    # The same content with full addresses is no change, and versions store the short form too.
    count = f"echo count(wp_get_post_revisions({page['id']}));"
    assert site.php(count) == site.php(host + save(content) + count)
    assert site.php(f"echo current(wp_get_post_revisions({page['id']}))->post_content;") == saved


def test_list_filters_by_type_before_it_counts(site):
    client = site.client('subscriber')
    page = create(client, 'Filter')
    for number in range(3):
        assert upload(client, page['id'], f'sieb{number}.png', png(9, 9, seed=90 + number)).status == 201
        assert upload(client, page['id'], f'sieb{number}.pdf', pdf(f'sieb{number}')).status == 201
    found = lambda query: client.rest('GET', '/bioco-docs/v1/files?search=sieb&' + query)
    for kind in ('image', 'file'):
        pages = [found(f'media_type={kind}&per_page=2&page={number}') for number in (1, 2)]
        assert [len(answer.json()) for answer in pages] == [2, 1]
        assert {file['media_type'] for answer in pages for file in answer.json()} == {kind}
        assert {(answer.headers['X-WP-Total'], answer.headers['X-WP-TotalPages']) for answer in pages} == {('3', '2')}
    for query, total in {'media_type=image,file': '6', 'media_type[]=image&media_type[]=file': '6', 'per_page=2': '6', 'media_type=video': '0', 'media_type=%25': '0'}.items():
        assert found(query).headers['X-WP-Total'] == total, query


def test_only_address_fields_are_stored_without_a_host(site):
    client, page, file = add(site, 'Felder', 'felder.png', png(9, 9, seed=73))
    own = f'/dokumentation/datei/{file["id"]}/'
    full = site.base + own
    content = (f'<!-- wp:image {{"id":{file["id"]},"href":"{full}","alt":"{full}","metadata":{{"name":"{full}"}}}} --><figure class="wp-block-image">'
               f'<img src="{full}" alt="{full}" title="{full}"/></figure><!-- /wp:image -->'
               f'<!-- wp:paragraph --><p><a title=\'src="{full}"\' href=\'{full}#a\' >{full}</a></p><!-- /wp:paragraph -->')
    saved = client.rest('POST', f'/wp/v2/bioco-docs/{page["id"]}', {'content': content}).json()['content']['raw']
    assert f'"href":"{own}"' in saved and f'<img src="{own}"' in saved and f'{own}#a' in saved and f'{full}#a' not in saved
    for text in (f'"alt":"{full}"', f'"name":"{full}"', f'alt="{full}"', f'title="{full}"', f'>{full}</a>'):
        assert text in saved, text
    assert saved.count(full) == 6 and f"src=\"{own}\"'" not in saved


@pytest.mark.parametrize('folder', ['/~konto', '/%7Ekonto', '/a+b'])
def test_stored_addresses_are_known_below_any_path(site, folder):
    code = (f"add_filter('home_url', fn($url, $path) => 'https://site.example.test{folder}' . $path, 10, 2);"
            "$data = bioco_docs_store_file_urls(['post_type' => BIOCO_DOCS_TYPE, 'post_content' => wp_slash('<a href=\"' . bioco_docs_file_url(23) . '\">x</a>')]);"
            "preg_match('/href=\"([^\"]*)/', wp_unslash($data['post_content']), $match); echo json_encode([$match[1], bioco_docs_file_address($match[1])['id'] ?? 0]);")
    assert json.loads(site.php(code)) == [f'{folder}/dokumentation/datei/23/', 23]
    for foreign in ('//example.test/dokumentation/datei/23/', '/\\\\example.test/dokumentation/datei/23/', '/\\t/example.test/dokumentation/datei/23/'):
        assert site.php(f'echo json_encode(bioco_docs_file_address("{foreign}"));') == 'null', foreign


def shortened(site, content, setup=''):
    """What the filter stores, without KSES. None if it returns the very same data."""
    code = (setup + f"$data = ['post_type' => BIOCO_DOCS_TYPE, 'post_content' => wp_slash(json_decode(base64_decode('{base64.b64encode(json.dumps(content).encode()).decode()}')))];"
            "$new = bioco_docs_store_file_urls($data); echo json_encode($new === $data ? null : wp_unslash($new['post_content']));")
    return json.loads(site.php(code))


def test_every_notation_of_an_address_is_stored_without_a_host(site):
    base, own = site.base + '/dokumentation/', '/dokumentation/'
    # Address in the source, and the same place afterwards. {} is the only part that changes.
    for tail in ('datei/23/', 'datei/23', 'datei/23/large/', 'datei/23/?download=1&amp;x=%20a#page=3', 'datei/23?a=[1]&b={2}|^', 'datei/23/#Übersicht', "datei/23/?q=a'b"):
        for tag in ('<a href="{}">x</a>', '<A class=x HREF = "{}" hidden>x</A>', '<a\n\thref="{}"title="a > b">x</a>', '<img alt="" src="{}"/>', '<object data="{}"></object>'):
            assert shortened(site, tag.replace('{}', base + tail)) == tag.replace('{}', own + tail), (tag, tail)
    for before, after in {
        "<a href='{}datei/23/?a=\"b\"'>x</a>": None, '<a href={}datei/23/?a=1&b=2>x</a>': None, '<a href={}datei/23>x</a>': None,
        f'<a href="{base.replace("/", "&#x2F;")}datei/23/?a=1&amp;b=2">x</a>': f'<a href="{own}datei/23/?a=1&amp;b=2">x</a>',
        f'<a href={base.replace("h", "&#104;", 1)}datei/23/?q=a&#9;b&#10;c&#12;d&#13;e&#32;f title=x>x</a>': f'<a href={own}datei/23/?q=a&#9;b&#10;c&#12;d&#13;e&#32;f title=x>x</a>',
        f'<a href={base}d&#97;tei/23/?q=datei/&#9;b&#10;c&#12;d&#13;e&#32;f title=x>x</a>': f'<a href={own}d&#97;tei/23/?q=datei/&#9;b&#10;c&#12;d&#13;e&#32;f title=x>x</a>',
        f'<a href={base.replace("h", "&#104;", 1)}d&#97;tei/23/?q=datei/&#9;b&#10;c&#12;d&#13;e&#32;f title=x>x</a>': f'<a href={own}datei/23/?q=datei/&#009;b&#010;c&#012;d&#013;e&#032;f title=x>x</a>',
        f'<a href={base.replace("h", "&#104;", 1)}datei/23/?q=a\vb title=x>x</a>': f'<a href={own}datei/23/?q=a\vb title=x>x</a>',
        f'<a href="{base}datei/23/?a" href="{base}datei/24/?b">x</a>': f'<a href="{own}datei/23/?a" href="{base}datei/24/?b">x</a>',
        f'<a href="{base.replace(":", "&colon;", 1)}datei/23/">x</a>': f'<a href="{own}datei/23/">x</a>',
        f'<a href="{base.replace("http:", "")}datei/23/">x</a>': f'<a href="{own}datei/23/">x</a>',
        # Settings of a block: spaces, escaped slashes, unicode escapes, depth, blocks in blocks.
        '<!-- wp:file {"id":23,"href":"{}datei/23/?a=1\\u0026b=2#c"} /-->': None,
        '<!-- wp:file { "id" : 23 , "href" : "{}datei/23/" , "n" : 1.0, "o":{}, "l":[] } -->x<!-- /wp:file -->'.replace('"o":{}', '"o":{ }'): None,
        '<!-- wp:group {"style":{"background":{"backgroundImage":{"url":"{}datei/23/","id":23}}}} --><!-- wp:image {"href":"{}datei/23/"} --><img src="{}datei/23/"/><!-- /wp:image --><!-- /wp:group -->': None,
        f'<!-- wp:file {{"href":"{base.replace("/", chr(92) + "/")}datei{chr(92)}/23{chr(92)}/?a=1"}} /-->': f'<!-- wp:file {{"href":"{own}datei/23/?a=1"}} /-->',
        f'<!-- wp:file {{"{chr(92)}u0068ref":"{base.replace("h", chr(92) + "u0068", 1)}datei/23/"}} /-->': f'<!-- wp:file {{"{chr(92)}u0068ref":"{own}datei/23/"}} /-->',
    }.items():
        assert shortened(site, before.replace('{}', base)) == (after or before.replace('{}', own)), before


def test_everything_else_is_stored_byte_for_byte(site):
    full = site.base + '/dokumentation/datei/23/'
    same = [
        '<a HREF=/dokumentation/datei/23?a=1&b=2 >x</a >', "<a href='/~alt/dokumentation/datei/23/'>x</a>", f'<p title=\'href="{full}"\' data-href="{full}">{full}</p>',
        f'<a title=x"href="{full}">x</a>', f'<!-- <a href="{full}"> -->', f'<script>x = \'<a href="{full}">\';</script>', f'<textarea><a href="{full}"></textarea>',
        '<a href="https://example.test/dokumentation/datei/23/">x</a>', f'<a href="https://example.test/?u={full}">x</a>', '<a href="/\t/example.test/dokumentation/datei/23/">x</a>',
        f'<a href="{full.replace("http://", "http://a@")}">x</a>', f'<a href="{site.base}/dokumentation/datei/23x/">x</a>', f'<a href="{full}',
        f'<!-- wp:image {{"alt": "{full}", "caption":"\\"href\\":\\"{full}\\"", "list":["href", "{full}"],"href":5,"url":null,"x":"{full}"}} -->',
        f'<!-- wp:image {{"href":"{full}" kaputt -->', '<!-- wp:file {"href" : "\\/dokumentation\\/datei\\/23\\/" , "a":1.0,"b":{},"c":12345678901234567890} /-->',
        'C:\\Ablage \\"x\\" \\u002d', '',
    ]
    for content in same:
        assert shortened(site, content) is None, content


def test_reading_view_keeps_query_and_fragment(site):
    client, page, file = add(site, 'Abfrage', 'abfrage.png', png(9, 9, seed=74))
    address = f'{file["source_url"]}?a=1&amp;b=2#page=3'
    content = f'<!-- wp:paragraph --><p><a href="{address}">x</a></p><!-- /wp:paragraph -->'
    body = lambda: client.rest('POST', f'/wp/v2/bioco-docs/{page["id"]}', {'content': content}).json()['content']['raw']
    assert body() == content.replace(site.base, '')
    count = f"echo count(wp_get_post_revisions({page['id']}));"
    before = site.php(count)
    assert body() == content.replace(site.base, '') and site.php(count) == before
    moved = site.php(f"add_filter('bioco_docs_base_url', fn() => 'https://doku.example.test/'); echo bioco_docs_content(get_post({page['id']}))[0];")
    shown = html.unescape(re.search('href="([^"]*)', moved)[1])
    assert shown == f'https://doku.example.test/datei/{file["id"]}/?a=1&b=2#page=3'


@pytest.mark.parametrize('hook', ['wp_image_editors', 'wp_insert_post_data', 'add_post_metadata'])
def test_upload_ends_when_the_database_drops_its_connection(site, hook):
    """WordPress would connect again and go on without the lock, beside another upload."""
    page = create(site.client('editor'), 'Abbruch')
    source = site.root.parent / 'abbruch.png'
    source.write_bytes(png(seed=75))
    before = stored(site)
    output = site.php(f"""add_filter('{hook}', function ($value) {{
            global $wpdb; static $once = false;
            if (!$once) {{ $once = true; $id = $wpdb->get_var('SELECT CONNECTION_ID()'); (new wpdb(DB_USER, DB_PASSWORD, DB_NAME, DB_HOST))->query("KILL $id"); }}
            return $value; }});
        $file = bioco_docs_store_file({page['id']}, '{source}', 'Abbruch.png'); echo 'GESPEICHERT';""")
    assert 'GESPEICHERT' not in output
    assert stored(site) == before, 'no file is left without an entry'
    assert site.sql("SELECT ID FROM wp_posts WHERE post_title = 'Abbruch.png'") == [], 'no entry is left without its data'
    assert site.client('editor').rest('GET', '/bioco-docs/v1/files?search=Abbruch').headers['X-WP-Total'] == '0'


def test_reconnecting_is_allowed_again_after_an_upload(site):
    state = json.loads(site.php("""$wpdb->reconnect_retries = 3; $seen = [];
        $state = fn() => [$wpdb->reconnect_retries, (int) $wpdb->get_var($wpdb->prepare('SELECT IS_USED_LOCK(%s) = CONNECTION_ID()', 'bioco_docs_' . bioco_docs_installation()))];
        bioco_docs_one_at_a_time(function () use (&$seen, $state) { $seen[] = $state(); }); $seen[] = $state();
        try { bioco_docs_one_at_a_time(function () { throw new LogicException('x'); }); } catch (LogicException $error) { $seen[] = $state(); }
        echo json_encode($seen);"""))
    assert state == [[0, 1], [3, 0], [3, 0]]


@pytest.mark.parametrize('hook', ['add_post_metadata', 'added_post_meta', 'save_post_bioco_doc_file'])
def test_the_next_upload_removes_what_an_unreachable_database_left(site, hook):
    client, name = site.client('editor'), 'Ausfall-' + hook.replace('_', '-')
    page = create(client, 'Ausfall')
    complete = upload(client, page['id'], f'{name}-vorher.pdf', pdf('vorher')).json()
    broken = upload(client, page['id'], f'{name}-ohne-Datei.pdf', pdf('ohne Datei')).json()
    files = set(stored(site))
    source = site.root.parent / 'ausfall.png'
    source.write_bytes(png(seed=76))
    output = site.php(f"""add_action('{hook}', function ($value) {{
            global $wpdb; static $once = false;
            if (!$once) {{ $once = true; $id = $wpdb->get_var('SELECT CONNECTION_ID()'); (new wpdb(DB_USER, DB_PASSWORD, DB_NAME, DB_HOST))->query("KILL $id");
                $wpdb->dbhost = '127.0.0.1:1'; }}
            return $value; }});
        $file = bioco_docs_store_file({page['id']}, '{source}', '{name}.png'); echo 'GESPEICHERT';""")
    assert 'GESPEICHERT' not in output and set(stored(site)) == files
    entries = lambda: {row['ID'] for row in site.sql(f"SELECT ID FROM wp_posts WHERE post_type = 'bioco_doc_file' AND post_title LIKE '{name}%'")}
    total = lambda: client.rest('GET', f'/bioco-docs/v1/files?search={name}').headers['X-WP-Total']
    known = {str(complete['id']), str(broken['id'])}
    assert len(entries() - known) == 1 and total() == '3', 'the database was away during the cleanup'
    # A missing folder can also mean storage that is away for a moment. Such an entry stays.
    folder = site.php(f"echo bioco_docs_folder(bioco_docs_file_data({broken['id']})['folder']);")
    shutil.rmtree(folder)
    # So does an entry of another kind without this data.
    other = site.php("echo wp_insert_post(['post_type' => 'post', 'post_title' => 'Fremd', 'post_status' => 'draft']);")
    after = upload(client, page['id'], f'{name}-nachher.pdf', pdf('nachher'))
    assert after.status == 201
    assert entries() == known | {str(after.json()['id'])} and total() == '3'
    assert site.sql(f'SELECT ID FROM wp_posts WHERE ID = {other}') and client.get(complete['source_url']).body == pdf('vorher')
    left = site.sql("SELECT COUNT(*) c FROM wp_postmeta m LEFT JOIN wp_posts p ON p.ID = m.post_id WHERE p.ID IS NULL AND m.meta_key LIKE '_bioco_doc_file%'")
    assert left[0]['c'] == '0'


def test_a_waiting_upload_removes_nothing(site, limits):
    """Only the upload that has the lock cleans up. Another one may be half written."""
    page = create(site.client('editor'), 'Warten')
    source = site.root.parent / 'warten.pdf'
    source.write_bytes(pdf('warten'))
    limits(wait=0)
    answer = json.loads(site.php(f"""$seen = []; add_filter('add_post_metadata', function ($value) use (&$seen) {{
            if ($seen) return $value;
            $script = "\\$_SERVER['HTTP_HOST'] = '{site.base[7:]}'; require '{site.root}/wp-load.php'; echo bioco_docs_store_file({page['id']}, '{source}', 'Zweite.pdf')->get_error_code();";
            $seen[] = shell_exec(escapeshellarg(PHP_BINARY) . ' -d disable_functions=posix_getpwuid -r ' . escapeshellarg($script));
            return $value; }});
        $id = bioco_docs_store_file({page['id']}, '{source}', 'Erste.pdf'); echo json_encode([$seen, bioco_docs_file_path($id) !== null]);"""))
    assert answer == [['bioco_docs_file_busy'], True]
