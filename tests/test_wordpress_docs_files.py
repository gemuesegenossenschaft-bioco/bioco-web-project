"""Pictures and files of the documentation are as protected as its text (#356).

Runs over real HTTP. A picture counts as leaked when its bytes arrive, whatever the status says.
"""
import base64
import html
import json
import re

import pytest

from wordpress_docs_site import ROLES, Client, create, docs_site, pdf, png, requested, upload

site = pytest.fixture(scope='module')(docs_site)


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
    ('leer.png', b''), ('bild.gif', b'GIF89a<script>alert(1)</script>'), ('bild.png', png(50, 50)[:60]), ('bild.gif', b'GIF89a\x09\0\x09\0<script>alert(1)</script>'), ('text.txt', b'Text'), ('.png', b'x')])
def test_other_content_is_refused(site, name, data):
    client = site.client('administrator')
    page = create(client, 'Abgelehnt')
    before = stored(site)
    answer = upload(client, page['id'], name, data, 'image/png')
    assert answer.status == 400 and answer.json()['message'], answer.text
    assert stored(site) == before


def storage(site):
    return site.root.parent / 'bioco-docs-files/site'


def stored(site):
    return sorted(path for path in storage(site).rglob('*') if path.is_file())


@pytest.mark.parametrize('name', ['../../../wp-content/uploads/ausbruch.png', '..\\..\\ausbruch.png', '/etc/ausbruch.png', '....//ausbruch.png',
                                  '%2e%2e%2fausbruch.png', 'ausbruch.php.png', '.htaccess.png', 'C:ausbruch.png'])
def test_file_names_never_become_a_path(site, name):
    before = {path for path in site.root.parent.rglob('*') if path.is_file()}
    client, _, file = add(site, 'Pfad', name, png(9, 9, seed=len(name)))
    new = {path for path in site.root.parent.rglob('*') if path.is_file()} - before
    new = [path for path in new if path.suffix not in ('.log', '.php') and path.name != '.htaccess']
    assert [str(path.relative_to(storage(site)).name) for path in new] == ['full.png']
    assert re.fullmatch('[0-9a-f]{32}', new[0].parent.name) and new[0].parent.parent == storage(site)
    assert '/' not in client.get(file['source_url']).headers['Content-Disposition'].replace('%2F', '/').split('=')[1]


def test_addresses_reach_only_files_of_the_documentation(site):
    client, page, file = add(site, 'Adressen', 'adresse.png', png(9, 9))
    number = file['id']
    (storage(site).parent / 'geheim.png').write_bytes(b'NEBENAN')
    for path in (f'{number}/../../../wp-config.php', f'{number}/..%2f..%2f..%2fgeheim.png', '..%2f..%2fgeheim.png', f'{number}/%2e%2e', f'{number}/full.png',
                 f'{number}/riesig', f'{number}%00', f'{number}/full%0a', '0', '999999', '9' * 30, '-1', str(page['id']), '../bioco-docs-files/geheim.png', ''):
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
    assert all(path.stat().st_mode & 0o077 == 0 for path in stored(site) if path.name != '.htaccess')
    assert all(path.stat().st_mode & 0o077 == 0 for path in storage(site).iterdir() if path.is_dir())
    # The names on disk do not help either.
    for path in stored(site):
        inside = str(path.relative_to(storage(site).parent.parent))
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


def test_release_and_rollback_leave_files_in_place(site):
    client, _, file = add(site, 'Rollback', 'rollback.png', png(seed=51))
    before = {path: path.read_bytes() for path in stored(site)}
    with site.without_plugin():
        site.php("do_action('wp_scheduled_delete'); do_action('wp_scheduled_auto_draft_delete'); do_action('delete_expired_transients');")
        assert not site.client('administrator').get(file['source_url']).body.startswith(b'\x89PNG')
    site.install_code()  # replaces every owned directory like a release
    assert {path: path.read_bytes() for path in stored(site)} == before
    assert client.get(file['source_url']).body == png(seed=51)


def test_unsafe_or_missing_storage_stops_the_upload_and_says_why(site):
    client = site.client('subscriber')
    page = create(client, 'Speicher')
    outside = site.root.parent
    (outside / 'verweis').symlink_to(site.content)
    (outside / 'datei').write_text('')
    try:
        for place, public in ((site.content / 'uploads/dokumente', True), (outside / 'verweis/dokumente', True), (outside / 'public_html/x', True),
                              ('relativ/pfad', False), (f'{outside}/x/../site/y', False), (outside / 'datei/x', False)):
            before = {path for path in outside.rglob('*')}
            site.configure(BIOCO_DOCS_FILES_DIR=str(place))
            answer = upload(client, page['id'], 'x.png', png(9, 9))
            assert answer.status == 503 and answer.json()['message'], place
            assert {path for path in outside.rglob('*') if path.name != 'debug.log'} - before == set(), place
            exposed = site.php('echo json_encode(bioco_docs_exposure());')
            assert ('Dateispeicher' in exposed) == public, place
            assert 'notice-error' in site.client('administrator').get('/wp-admin/edit.php?post_type=bioco_doc').text or place == outside / 'datei/x'
        site.configure(BIOCO_DOCS_FILES_DIR=str(outside / 'eigener/ort'))
        file = upload(client, page['id'], 'x.png', png(9, 9))
        assert file.status == 201 and list((outside / 'eigener/ort').glob('*/full.png'))
        assert client.get(file.json()['source_url']).body == png(9, 9)
    finally:
        site.configure()
    assert site.php('echo json_encode(bioco_docs_exposure());') == '[]'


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
    attack = saved['content']['raw'].replace(f'data="{paper["source_url"]}"', 'data="https://evil.example/x"')
    assert 'evil.example' not in client.rest('POST', f'/wp/v2/bioco-docs/{page["id"]}', {'content': attack}).json()['content']['raw']
    client.rest('POST', f'/wp/v2/bioco-docs/{page["id"]}', {'content': picture_block(file) + view + foreign})
    moved = site.php(f"add_filter('bioco_docs_base_url', fn() => 'https://doku.example.test/'); echo bioco_docs_content(get_post({page['id']}))[0];")
    assert f'src="https://doku.example.test/datei/{file["id"]}/"' in moved and f'data="https://doku.example.test/datei/{paper["id"]}/"' in moved
    assert site.base + '/dokumentation/datei' not in moved and 'https://example.test/datei/5/' in moved
