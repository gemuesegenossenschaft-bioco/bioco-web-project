"""No title or text of the documentation reaches an anonymous request (#355).

Every probe runs over real HTTP. The control post is public and carries its own
word, so a probe that finds nothing anywhere would be noticed.
"""
from concurrent.futures import ThreadPoolExecutor
import json

import pytest

from wordpress_docs_site import Client, create, docs_site, requested

SECRET = 'quittenbaum'  # second word of every title, in the text and in the section
CONTROL = 'apfelbaum'
WORDS = {SECRET, 'geheimtext', *('geheim' + status for status in ('publish', 'draft', 'pending', 'future', 'trash'))}
TEXT = f'<!-- wp:paragraph --><p>Geheimtext {SECRET}</p><!-- /wp:paragraph -->'
site_fixture = pytest.fixture(scope='module')(docs_site)


@pytest.fixture(scope='module')
def site(site_fixture):
    site = site_fixture
    author = site.client('subscriber')
    ids = {}
    for status in ('publish', 'draft', 'pending', 'future', 'trash'):
        page = create(author, f'Geheim{status} {SECRET}', TEXT, status='publish' if status in ('trash', 'future') else status,
                      section=f'Bereich {SECRET}')
        ids[status] = page['id']
    author.rest('POST', f'/wp/v2/bioco-docs/{ids["future"]}', {'date': '2099-01-01T00:00:00', 'status': 'future'})
    author.rest('DELETE', f'/wp/v2/bioco-docs/{ids["trash"]}')
    author.rest('POST', f'/wp/v2/bioco-docs/{ids["publish"]}', {'content': TEXT + ' zweite Fassung'})
    autosave = author.rest('POST', f'/wp/v2/bioco-docs/{ids["publish"]}/autosaves', {'content': TEXT + ' Zwischenstand'})
    assert autosave.status == 200, autosave.text
    ids['autosave'] = autosave.json()['id']
    ids['version'] = author.rest('GET', f'/wp/v2/bioco-docs/{ids["publish"]}/revisions').json()[-1]['id']
    editor = site.client('editor')
    for number in (1, 2):
        control = editor.rest('POST', '/wp/v2/posts', {'title': f'Offen{number} {CONTROL}', 'content': CONTROL, 'status': 'publish'})
        assert control.status == 201, control.text
    site.ids, site.control = ids, control.json()
    return site


def leaks(response, path=''):
    """Words of the documentation in the answer that the request did not contain itself."""
    answer = (response.text + str(response.headers)).lower()
    return [word for word in WORDS if word in answer and word not in path.lower()]


def anonymous(site):
    return Client(site.base)


def probes(site):
    base, ids = requested(site.base), site.ids
    paths = [
        '/', '/feed/', '/feed/atom/', '/comments/feed/', '/?feed=rss2&post_type=bioco_doc', '/?feed=rss2&post_type=any',
        f'/?s={SECRET}', f'/?s={SECRET}&post_type=bioco_doc', f'/?s={SECRET}&post_type=any', f'/?s={SECRET}&feed=rss2',
        f'/?s={SECRET}&post_status=private',
        '/?post_type=bioco_doc', '/?bioco_doc=geheimpublish', '/?post_type=bioco_doc&name=geheimpublish-' + SECRET,
        # Slug-guess and canonical redirects would answer with the full address.
        '/geheimpublish/', '/geheimpublish-quitten/', '/bioco_doc/geheimpublish/', '/?name=geheimpublish', '/?pagename=geheimpublish',
        '/sitemap.xml', '/wp-sitemap.xml', '/wp-sitemap-posts-bioco_doc-1.xml', '/wp-sitemap-posts-post-1.xml',
        '/wp-sitemap-users-1.xml', '/sitemap_index.xml', '/bioco_doc-sitemap.xml', '/post-sitemap.xml',
        '/author/subscriber/', '/?author=2', '/?author=2&post_type=any',
        f'/wp-json/wp/v2/search?search={SECRET}', f'/wp-json/wp/v2/search?search={SECRET}&type=post&subtype=any',
        f'/wp-json/wp/v2/posts?search={SECRET}', f'/wp-json/wp/v2/pages?search={SECRET}',
        '/wp-json/wp/v2/bioco-docs', f'/wp-json/wp/v2/bioco-docs?search={SECRET}', '/wp-json/wp/v2/bioco-docs?status=private',
        '/wp-json/wp/v2/bioco-docs?_embed=1&context=embed', '/wp-json/wp/v2/BIOCO-DOCS', '/?rest_route=/wp/v2/bioco-docs',
        '/wp-json/wp/v2/types', '/wp-json/wp/v2/types/bioco_doc', '/wp-json/wp/v2/taxonomies?type=bioco_doc',
        f'/wp-json/oembed/1.0/embed?url={base}%2Fdokumentation%2Fgeheimpublish-{SECRET[:3]}%2F',
        '/wp-admin/edit.php?post_type=bioco_doc', '/wp-json/', '/wp-json/wp/v2/',
        '/dokumentation', '/dokumentation/', '/dokumentation/geheimpublish/', '/dokumentation/feed/',
        '/dokumentation/?suche=geheim', '/dokumentation/?feed=rss2', '/dokumentation/%2e%2e/dokumentation/',
    ]
    for post_id in ids.values():
        paths += [
            f'/?p={post_id}', f'/?p={post_id}&post_type=bioco_doc', f'/?page_id={post_id}', f'/?p={post_id}&preview=true',
            f'/?p={post_id}&preview=true&preview_id={post_id}&preview_nonce=0', f'/?p={post_id}&feed=rss2',
            f'/?p={post_id}&embed=true', f'/?attachment_id={post_id}', f'/dokumentation/?seite={post_id}',
            f'/wp-json/wp/v2/bioco-docs/{post_id}', f'/wp-json/wp/v2/bioco-docs/{post_id}?context=embed&password=x',
            f'/wp-json/wp/v2/bioco-docs/{post_id}/revisions', f'/wp-json/wp/v2/bioco-docs/{post_id}/autosaves',
            f'/wp-json/wp/v2/bioco-docs/{ids["publish"]}/revisions/{post_id}',
            f'/wp-json/wp/v2/bioco-docs/{ids["publish"]}/autosaves/{post_id}',
            f'/wp-json/wp/v2/posts/{post_id}', f'/wp-json/wp/v2/pages/{post_id}',
            f'/wp-json/oembed/1.0/embed?url={base}%2F%3Fp%3D{post_id}', f'/wp-json/oembed/1.0/embed?format=xml&url={base}%2F%3Fp%3D{post_id}',
            f'/wp-admin/post.php?post={post_id}&action=edit', f'/wp-admin/revision.php?revision={post_id}',
        ]
    return paths


def leaking_probes(site):
    paths = probes(site)
    with ThreadPoolExecutor(3) as pool:
        answers = pool.map(lambda path: leaks(anonymous(site).get(path), path), paths)
        return {path: words for path, words in zip(paths, answers) if words}


def test_no_anonymous_get_request_returns_a_title_or_text(site):
    assert leaking_probes(site) == {}


def test_the_probes_would_find_public_content(site):
    visitor = anonymous(site)
    control, base = site.control['id'], requested(site.base)
    for path in ('/feed/', f'/?s={CONTROL}', f'/wp-json/wp/v2/search?search={CONTROL}', f'/wp-json/wp/v2/posts/{control}',
                 f'/wp-json/oembed/1.0/embed?url={base}%2F%3Fp%3D{control}', '/?feed=rss2&post_type=any'):
        assert CONTROL in visitor.get(path).text.lower(), path
    assert CONTROL in str(visitor.get('/offen2-apfel/').location), 'slug guess'
    assert CONTROL in str(visitor.get(f'/?p={control}').location), 'canonical'
    assert any(CONTROL in visitor.get(path).text for path in ('/wp-sitemap-posts-post-1.xml', '/post-sitemap.xml'))


def test_anonymous_writes_and_batches_are_refused(site):
    visitor, page = anonymous(site), site.ids['publish']
    json_type = {'Content-Type': 'application/json'}
    for method, route, data in (
            ('POST', '/wp/v2/bioco-docs', {'title': 'x', 'status': 'publish'}), ('POST', f'/wp/v2/bioco-docs/{page}', {'title': 'x'}),
            ('PUT', f'/wp/v2/bioco-docs/{page}', {'title': 'x'}), ('DELETE', f'/wp/v2/bioco-docs/{page}', {}),
            ('POST', f'/wp/v2/bioco-docs/{page}/autosaves', {'title': 'x'})):
        response = visitor.request(method, '/wp-json' + route, headers=json_type, body=json.dumps(data).encode())
        assert response.status == 401 and not leaks(response), route
    batch = visitor.request('POST', '/wp-json/batch/v1', headers=json_type, body=json.dumps({'requests': [
        {'method': 'POST', 'path': f'/wp/v2/bioco-docs/{page}', 'body': {'title': 'x'}}]}).encode())
    assert batch.status == 207 and batch.json()['responses'][0]['status'] == 401 and not leaks(batch)
    comment = visitor.request('POST', '/wp-comments-post.php', {'comment_post_ID': page, 'comment': 'x', 'author': 'x', 'email': 'x@example.test'})
    assert not leaks(comment)
    override = visitor.request('POST', f'/wp-json/wp/v2/bioco-docs/{page}', headers={**json_type, 'X-HTTP-Method-Override': 'GET'}, body=b'{}')
    assert override.status == 401 and not leaks(override)


def test_the_type_is_not_listed_and_existing_pages_look_like_missing_ones(site):
    visitor = anonymous(site)
    assert 'bioco_doc' not in visitor.get('/wp-json/wp/v2/types').json()
    assert 'post' in visitor.get('/wp-json/wp/v2/types').json()
    known, unknown = (visitor.get(f'/wp-json/wp/v2/bioco-docs/{number}') for number in (site.ids['publish'], 999999))
    assert (known.status, known.text) == (unknown.status, unknown.text) == (401, known.text)
    pages = [visitor.get(f'/dokumentation/{slug}/') for slug in ('geheimpublish-' + SECRET, 'gibt-es-nichtx-' + SECRET)]
    assert [page.status for page in pages] == [302, 302] and [page.text for page in pages] == ['', '']
    assert pages[0].location.replace('geheimpublish', '') == pages[1].location.replace('gibt-es-nichtx', '')


@pytest.mark.parametrize('role', [None, 'subscriber'])
def test_responses_are_never_cached_publicly_or_indexed(site, role):
    client = site.client(role)
    for path in ('/dokumentation/', f'/dokumentation/geheimpublish-{SECRET}/', '/dokumentation/fehlt/', '/dokumentation/?suche=x'):
        headers = client.get(path).headers
        assert headers.get_all('Cache-Control') == ['private, no-store, no-cache, must-revalidate, max-age=0'], path
        assert 'noindex' in headers['X-Robots-Tag'], path
        assert not headers.get('ETag') and not headers.get('Last-Modified'), path
    rest = client.get('/wp-json/wp/v2/bioco-docs')
    assert 'no-store' in rest.headers.get('Cache-Control', '') and 'noindex' in rest.headers['X-Robots-Tag']


def test_public_views_stay_free_of_the_documentation_for_accounts_too(site):
    """A shared page cache could otherwise store what one account sees."""
    client = site.client('subscriber')
    for path in ('/', '/feed/', f'/?s={SECRET}xyz', '/?feed=rss2&post_type=any', '/wp-sitemap.xml', '/geheimpublish/'):
        response = client.get(path)
        assert 'geheimpublish' not in (response.text + str(response.location or '')).lower().replace('/geheimpublish/', ''), path


def test_login_never_leads_to_a_foreign_address(site):
    visitor = anonymous(site)
    for path in ('/dokumentation//evil.example/', '/dokumentation/?seite=https://evil.example', '//evil.example/dokumentation/',
                 '/dokumentation/?redirect_to=https://evil.example', '/dokumentation/%0d%0aX-Test:1/'):
        response = visitor.get(site.base + path)
        assert response.headers.get('X-Test') is None
        if response.location:
            assert response.location.startswith(site.base + '/'), path
            assert 'redirect_to=' + requested(site.base + '/dokumentation/') in response.location or 'wp-login' not in response.location


def test_pages_stay_private_when_a_rollback_removes_the_plugin(site):
    plugin = site.content / 'mu-plugins/bioco-docs'
    away = site.root.parent / 'bioco-docs'
    plugin.rename(away)
    try:
        assert leaking_probes(site) == {}
    finally:
        away.rename(plugin)
    assert site.client('subscriber').get(f'/dokumentation/geheimpublish-{SECRET}/').status == 200
