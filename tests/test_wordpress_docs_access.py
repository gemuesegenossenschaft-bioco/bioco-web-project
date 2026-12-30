"""Documentation access over real HTTP: who may read and write, and nobody else (#355)."""
import json
from urllib.parse import parse_qs, urlsplit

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
