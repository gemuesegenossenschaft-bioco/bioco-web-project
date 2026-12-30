"""Documentation access over real HTTP: who may read and write, and nobody else (#355)."""
import json
import re
from urllib.parse import parse_qs, quote, urlsplit

import pytest

from wordpress_docs_site import ROLES, Client, create, docs_site

site = pytest.fixture(scope='module')(docs_site)


@pytest.mark.parametrize('role', ROLES)
def test_every_account_creates_publishes_edits_and_reads_immediately(site, role):
    client = site.client(role)
    page = create(client, f'Anleitung {role}', section='Redaktion')
    path = urlsplit(page['link']).path
    assert path == f'/dokumentation/anleitung-{role}/'
    assert f'Anleitung {role}' in site.client('subscriber').get(path).text
    changed = site.client('subscriber').rest('POST', f'/wp/v2/bioco-docs/{page["id"]}', {'title': f'Neu {role}'})
    assert changed.status == 200, changed.text
    assert f'Neu {role}' in client.get(path).text


def test_anonymous_request_leads_to_login_and_back(site):
    page = create(site.client('subscriber'), 'Rückkehr')
    visitor = Client(site.base)
    response = visitor.get('/dokumentation/rueckkehr/' if 'rueckkehr' in page['link'] else urlsplit(page['link']).path)
    assert response.status == 302 and response.text == ''
    target = urlsplit(response.location)
    assert target.path == '/wp-login.php'
    back = parse_qs(target.query)['redirect_to'][0]
    assert back == page['link']
    assert visitor.login('subscriber', back).location == back
    assert 'Rückkehr' in visitor.get(back).text


def test_account_without_any_role_has_access_too(site):
    site.php("wp_insert_user(['user_login'=>'ohnerolle','user_pass'=>'docs-test-only','user_email'=>'o@example.test','role'=>'']);")
    client = site.client('ohnerolle')
    create(client, 'Ohne Rolle')
    assert 'Ohne Rolle' in client.get('/dokumentation/ohne-rolle/').text


def test_no_other_right_changes(site):
    """Compare every capability with and without the plugin, and probe the site as a subscriber."""
    code = ("$r=[]; foreach(['subscriber','contributor','author','editor','administrator'] as $n){"
            "$u=new WP_User(0); $r[$n]=array_keys(array_filter(get_role($n)->capabilities));} "
            "$u=get_user_by('login','subscriber'); $r['effective']=array_keys(array_filter(apply_filters('user_has_cap',$u->allcaps,[],['x',$u->ID],$u))); "
            "echo json_encode($r);")
    rights = json.loads(site.php(code))
    assert not [cap for role in rights if role != 'effective' for cap in rights[role] if 'bioco_doc' in cap], 'nothing stored in roles'
    assert {cap for cap in rights['effective'] if not cap.endswith('_bioco_docs')} == {'read', 'level_0', 'subscriber'}

    client = site.client('subscriber')
    editor = site.client('editor')
    post = editor.rest('POST', '/wp/v2/posts', {'title': 'Beitrag', 'status': 'publish'}).json()
    page = create(client, 'Hebel')
    for method, route, data in (
            ('POST', '/wp/v2/posts', {'title': 'x'}), ('POST', f'/wp/v2/posts/{post["id"]}', {'title': 'x'}),
            ('DELETE', f'/wp/v2/posts/{post["id"]}', None), ('POST', '/wp/v2/pages', {'title': 'x'}),
            ('POST', '/wp/v2/media', {}), ('GET', '/wp/v2/users?context=edit', None), ('GET', '/wp/v2/plugins', None),
            ('GET', '/wp/v2/settings', None), ('POST', '/wp/v2/blocks', {'title': 'x', 'content': 'x'}),
            ('GET', f'/wp/v2/block-renderer/core/latest-posts?context=edit&post_id={page["id"]}', None)):
        assert client.rest(method, route, data).status in (400, 401, 403), route
    for path in ('edit.php', 'post-new.php', 'upload.php', 'users.php', 'plugins.php', 'options-general.php', 'edit.php?post_type=page',
                 f'post.php?post={post["id"]}&action=edit'):
        assert client.get('/wp-admin/' + path).status == 403, path
    assert client.rest('POST', f'/wp/v2/bioco-docs/{page["id"]}', {'type': 'post'}).json()['type'] == 'bioco_doc'


def test_foreign_metadata_stays_closed(site):
    client = site.client('subscriber')
    page = create(client, 'Metadaten')
    result = site.php(
        "wp_set_current_user(get_user_by('login','subscriber')->ID);"
        f"echo json_encode([current_user_can('add_post_meta',{page['id']},'fremd'), current_user_can('edit_post_meta',{page['id']},'_bioco_doc_section'),"
        f"current_user_can('edit_post_meta',{page['id']},'_wp_page_template')]);")
    assert result == '[false,true,false]'
    # The editor sends every registered field, also those of other plugins, with each save.
    meta = client.rest('GET', f'/wp/v2/bioco-docs/{page["id"]}?context=edit').json()['meta']
    assert 'footnotes' in meta
    assert client.rest('POST', f'/wp/v2/bioco-docs/{page["id"]}', {'meta': meta}).status == 200


def test_html_of_accounts_without_unfiltered_html_is_sanitised(site):
    attack = ('<!-- wp:html --><script>alert(1)</script><img src="x" onerror="alert(2)"><a href="javascript:alert(3)">x</a>'
              '<iframe src="https://evil.example"></iframe><!-- /wp:html -->')
    client = site.client('subscriber')
    create(client, 'Angriff <script>alert(4)</script>', attack, section='<img src=x onerror=alert(5)>')
    listing = client.get('/dokumentation/').text
    path = next(part for part in listing.split('"') if '/dokumentation/angriff' in part)
    for text in (client.get(path).text, listing, client.get('/dokumentation/?suche=%22%3E%3Cscript%3Ealert(6)').text):
        article = text.split('</style>')[1]
        assert '<script' not in article and 'onerror="' not in article and 'javascript:' not in article and '<iframe' not in article
        assert '<img src=x' not in article


def test_blocks_outside_the_list_render_nothing(site):
    client = site.client('subscriber')
    text = '<!-- wp:group --><div class="wp-block-group"><!-- wp:latest-posts /--><!-- wp:paragraph --><p>Innen</p><!-- /wp:paragraph --></div><!-- /wp:group -->' \
           '<!-- wp:latest-posts /--><!-- wp:shortcode -->[gallery]<!-- /wp:shortcode --><!-- wp:heading --><h2>Bleibt</h2><!-- /wp:heading -->'
    create(client, 'Blöcke', text)
    page = client.get('/dokumentation/?suche=Bleibt').text
    path = next(part for part in page.split('"') if '/dokumentation/bl' in part)
    html = client.get(path).text
    assert '<h2 id="bleibt" class="wp-block-heading">Bleibt</h2>' in html and '<p>Innen</p>' in html.replace(' class="wp-block-paragraph"', '') and 'wp-block-latest-posts' not in html and '[gallery]' not in html


PROBE = r"""<?php
/* Writes down every execution of a block, a shortcode or an embed. */
function docs_probe($kind) {
    file_put_contents(WP_CONTENT_DIR . '/probe.log', $kind . "\n", FILE_APPEND);
    return 'PROBE-' . $kind;
}
add_action('init', function () {
    register_block_type('probe/run', ['render_callback' => fn() => docs_probe('block')]);
    add_shortcode('probe', fn() => docs_probe('shortcode'));
});
add_filter('pre_oembed_result', fn($result) => $result ?? docs_probe('embed'), PHP_INT_MAX);
// Handlers and cached HTML answer before the filter above is asked.
wp_embed_register_handler('probe', '#https://probe\.test/#', fn() => docs_probe('handler'));
add_filter('embed_oembed_html', fn($html, $url) => str_contains($url, 'cached.test') ? docs_probe('cached') : $html, 10, 2);
"""
ACTIVE = ('<!-- wp:probe/run /--><!-- wp:group --><div class="wp-block-group"><!-- wp:probe/run /--></div><!-- /wp:group -->'
          '<!-- wp:paragraph --><p>Vorher [probe] nachher</p><!-- /wp:paragraph -->\n\nhttps://www.youtube.com/watch?v=dQw4w9WgXcQ\n\nhttps://probe.test/1\n\n'
          '<!-- wp:paragraph --><p>https://probe.test/2</p><!-- /wp:paragraph -->\n\n[embed]https://probe.test/3[/embed]\n\nhttps://cached.test/1\n\n')
EVERYTHING = {'block', 'shortcode', 'embed', 'handler', 'cached'}


def store_embed(site, post_id):
    """Makes this the only HTML that WordPress has cached for a page."""
    site.sql(f"DELETE FROM wp_postmeta WHERE post_id = {post_id} AND meta_key LIKE '_oembed_%'")
    site.php(f"$id = {post_id}; $key = md5('https://cached.test/1' . serialize(wp_embed_defaults('https://cached.test/1')));"
             "update_post_meta($id, '_oembed_' . $key, '<b>alt</b>'); update_post_meta($id, '_oembed_time_' . $key, time());")


@pytest.fixture
def executed(site):
    """Returns what ran since the last call."""
    probe, log = site.content / 'mu-plugins/probe.php', site.content / 'probe.log'
    probe.write_text(PROBE)

    def take():
        lines = set(log.read_text().split()) if log.exists() else set()
        log.unlink(missing_ok=True)
        return lines
    take()
    yield take
    probe.unlink()


def test_rest_answers_never_execute_blocks_shortcodes_or_embeds(site, executed):
    control = site.client('administrator').rest('POST', '/wp/v2/posts', {'title': 'Kontrolle', 'content': ACTIVE, 'status': 'publish'})
    assert 'PROBE-' in control.json()['content']['rendered'] and executed() >= {'block', 'shortcode', 'embed', 'handler'}
    # Otherwise the public feed would run it in later tests.
    site.sql(f"DELETE FROM wp_posts WHERE ID = {control.json()['id']}")

    author = site.client('subscriber')
    page = create(author, 'Aktiv', ACTIVE)
    assert executed() == set() and page['content']['raw'] == ACTIVE
    route = f'/wp/v2/bioco-docs/{page["id"]}'
    for role in ('subscriber', 'administrator'):
        client = site.client(role)
        answers = [client.rest('POST', route, {'content': ACTIVE + role}), client.rest('POST', route + '/autosaves', {'content': ACTIVE + role + ' auto'})]
        version, autosave = (client.rest('GET', f'{route}/{kind}').json()[0]['id'] for kind in ('revisions', 'autosaves'))
        for path in (route, '/wp/v2/bioco-docs', route + '/revisions', f'{route}/revisions/{version}', route + '/autosaves', f'{route}/autosaves/{autosave}'):
            for query in ('', '?context=edit', '?_fields=id,content.rendered', '?_fields=content,excerpt', '?_embed=1&excerpt_length=9'):
                answers.append(client.rest('GET', path + query))
                if query == '?context=edit' and path != '/wp/v2/bioco-docs':
                    data = answers[-1].json()
                    assert 'wp:probe/run' in (data[0] if isinstance(data, list) else data)['content']['raw'], path
        assert executed() == set(), role
        for answer in answers:
            assert answer.status == 200 and 'PROBE-' not in answer.text and '"rendered":"<' not in answer.text, answer.text[:500]


def test_no_other_path_executes_blocks_shortcodes_or_embeds(site, executed):
    author = site.client('subscriber')
    page, untitled = create(author, 'Aktive Pfade', ACTIVE), create(author, '', ACTIVE)
    draft = create(author, 'Aktiver Entwurf', ACTIVE, status='draft')
    for number in (page['id'], untitled['id'], draft['id']):
        store_embed(site, number)
    author.rest('POST', f'/wp/v2/bioco-docs/{page["id"]}/autosaves', {'content': ACTIVE + ' auto'})
    version = author.rest('GET', f'/wp/v2/bioco-docs/{page["id"]}/revisions').json()[0]['id']
    for role in ('subscriber', 'administrator'):
        client = site.client(role)
        paths = ['/dokumentation/', '/dokumentation/?suche=Vorher', urlsplit(page['link']).path,
                 '/wp-admin/edit.php?post_type=bioco_doc', '/wp-admin/edit.php?post_type=bioco_doc&mode=excerpt',
                 f'/wp-admin/post.php?post={page["id"]}&action=edit', f'/wp-admin/revision.php?revision={version}',
                 '/?feed=rss2&post_type=any', '/?s=Vorher&post_type=any', f'/?p={version}&preview=true']
        for number in (page['id'], untitled['id'], draft['id']):
            url = quote(f'{site.base}/?p={number}', safe='')
            paths += [f'/?p={number}', f'/?p={number}&preview=true', f'/?p={number}&feed=rss2', f'/?p={number}&embed=true',
                      f'/dokumentation/?seite={number}', f'/dokumentation/?seite={number}&preview=true', f'/wp-json/oembed/1.0/embed?url={url}']
        for path in paths:
            response = client.get(path)
            assert response.status < 500 and executed() == set(), (role, path)
            assert 'PROBE-' not in response.text, (role, path)
        for context in ('view', 'edit'):
            client.rest('GET', f'/wp/v2/block-renderer/probe/run?context={context}&post_id={page["id"]}')
            assert executed() == set(), role
        for action in ('parse-embed', 'parse-media-shortcode'):
            client.request('POST', '/wp-admin/admin-ajax.php', {'action': action, 'post_ID': page['id'], 'type': 'embed',
                                                                 'shortcode': '[embed]https://www.youtube.com/watch?v=dQw4w9WgXcQ[/embed]'})
            assert executed() == set(), (role, action)


def test_code_of_other_plugins_cannot_execute_the_text(site, executed):
    """SEO plugins and page builders render the current post with these functions."""
    page = create(site.client('subscriber'), 'Fremder Aufruf', ACTIVE)
    store_embed(site, page['id'])
    code = ("wp_set_current_user(1); $GLOBALS['post'] = get_post(%d); setup_postdata($GLOBALS['post']); $text = $GLOBALS['post']->post_content;"
            "echo do_shortcode($text), do_blocks($text), apply_filters('the_content', $text), get_the_excerpt($GLOBALS['post']), $GLOBALS['wp_embed']->run_shortcode($text);")
    text = site.php(code % page['id'])
    assert 'PROBE-' not in text and executed() == set()
    assert 'https&#58;//probe.test/1' in text, 'the address stays readable'


@pytest.mark.parametrize('content', [ACTIVE, '<!-- wp:probe/run /-->', '[[probe]]', 'https://probe.test/1'])
def test_excerpt_of_a_page_that_is_not_the_current_one_executes_nothing(site, executed, content):
    page = create(site.client('subscriber'), 'Auszug', content)
    store_embed(site, page['id'])
    other = site.client('editor').rest('POST', '/wp/v2/posts', {'title': 'Andere', 'status': 'draft'}).json()
    for current in ('null', f"get_post({other['id']})"):
        text = site.php(f"wp_set_current_user(1); $GLOBALS['post'] = {current}; echo get_the_excerpt({page['id']});")
        assert text and 'PROBE-' not in text and executed() == set(), current


def test_embed_cache_skips_the_documentation_and_keeps_posts(site, executed):
    """This path names the page only in WP_Embed::$post_ID, not as the current post."""
    author, editor = site.client('subscriber'), site.client('editor')
    page = create(author, 'Einbettung', ACTIVE)
    post = editor.rest('POST', '/wp/v2/posts', {'title': 'Einbettung', 'content': ACTIVE, 'status': 'draft'}).json()
    executed()
    for post_id, expected in ((page['id'], set()), (post['id'], {'embed', 'handler'})):
        for client in (author, editor):
            store_embed(site, post_id)
            assert client.get(f'/wp-admin/admin-ajax.php?action=oembed-cache&post={post_id}').status == 200
            assert executed() - {'cached'} == expected, post_id
        store_embed(site, post_id)
        site.php(f"$GLOBALS['wp_embed']->cache_oembed({post_id});")
        assert executed() - {'cached'} == expected, post_id
    cached = "SELECT COUNT(*) AS n FROM wp_postmeta WHERE meta_key LIKE '_oembed_%%' AND post_id = %d"
    assert int(site.sql(cached % page['id'])[0]['n']) == 2, 'only the two rows of this test'
    assert int(site.sql(cached % post['id'])[0]['n']) > 2


def test_posts_and_pages_render_exactly_as_without_the_plugin(site, executed):
    editor = site.client('administrator')
    items = [editor.rest('POST', f'/wp/v2/{kind}', {'title': f'Gleich {kind}', 'content': ACTIVE, 'status': 'publish'}).json() for kind in ('posts', 'pages')]

    def rendered():
        result = []
        for item, kind in zip(items, ('posts', 'pages')):
            store_embed(site, item['id'])
            executed()
            view = site.client().get(urlsplit(item['link']).path)
            assert view.status == 200 and executed() == EVERYTHING, kind
            store_embed(site, item['id'])
            answer = site.client().rest('GET', f'/wp/v2/{kind}/{item["id"]}?_fields=content,excerpt').json()
            assert executed() == EVERYTHING, kind
            result.append((re.findall('PROBE-[a-z]+', view.text), answer, site.php(f"echo get_the_excerpt({item['id']});")))
            executed()
        return result
    with_plugin = rendered()
    with site.without_plugin():
        assert rendered() == with_plugin
    for item in items:
        site.sql(f"DELETE FROM wp_posts WHERE ID = {item['id']}")


def test_reading_view_has_sections_search_contents_and_edit_link(site):
    client = site.client('subscriber')
    text = ''.join(f'<!-- wp:heading --><h2>{name}</h2><!-- /wp:heading -->' for name in ('Ablauf', 'Ablauf', 'Kontakt'))
    second = create(client, 'Zuletzt', text, section='Anbau', order=2)
    create(client, 'Zuerst', section='Anbau', order=1)
    create(client, 'Veraltet', section='Anbau', archived='2026-11-05')
    html = client.get('/dokumentation/zuletzt/').text
    nav = html.split('<nav id="seiten"')[1]
    assert nav.index('>Zuerst<') < nav.index('>Zuletzt<') < nav.index('<summary>Archiv') < nav.index('>Veraltet<')
    assert 'aria-current="page">Zuletzt<' in nav
    assert f'/wp-admin/post.php?post={second["id"]}&#038;action=edit' in html
    assert [f'href="#{anchor}"' in html and f'id="{anchor}"' in html for anchor in ('ablauf', 'ablauf-2', 'kontakt')] == [True] * 3
    assert 'Archiviert am 05.11.2026' in client.get('/dokumentation/veraltet/').text
    found = client.get('/dokumentation/?suche=zuerst').text.split('<nav id="seiten"')[0]
    assert 'Zuerst' in found and 'Zuletzt' not in found
    assert client.get('/dokumentation/gibtesnicht/').status == 404


def test_runtime_verification_reports_a_page_stored_as_public(site):
    page = create(site.client('subscriber'), 'Prüfung')
    code = ("require_once WPMU_PLUGIN_DIR.'/bioco-import/includes/report.php'; require_once WPMU_PLUGIN_DIR.'/bioco-import/includes/verify.php';"
            "$r=[]; bioco_import_run_runtime_verify([], $r); echo json_encode([$r, bioco_import_report_has_failures($r)]);")
    assert json.loads(site.php(code)) == [[], False]
    site.sql(f"UPDATE wp_posts SET post_status = 'publish' WHERE ID = {page['id']}")
    rows, failed = json.loads(site.php(code))
    assert failed and '1 Dokumentationsseite(n)' in json.dumps(rows, ensure_ascii=False)
    site.sql(f"UPDATE wp_posts SET post_status = 'private' WHERE ID = {page['id']}")
