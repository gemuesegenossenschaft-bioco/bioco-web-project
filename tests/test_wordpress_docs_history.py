"""Versions, restore, trash and permanent deletion of the documentation (#355)."""
import re

import pytest

from wordpress_docs_site import create, docs_site

site = pytest.fixture(scope='module')(docs_site)
ROUTE = '/wp/v2/bioco-docs'


def update(client, page, **data):
    response = client.rest('POST', f'{ROUTE}/{page["id"]}', data)
    assert response.status == 200, response.text
    return response.json()


def versions(client, page):
    """Newest first."""
    result = []
    for number in range(1, 10):
        response = client.rest('GET', f'{ROUTE}/{page["id"]}/revisions?per_page=100&page={number}')
        if response.status == 400:
            break
        result += response.json()
        if len(response.json()) < 100:
            break
    return result


def user_id(site, login):
    return int(site.sql(f"SELECT ID FROM wp_users WHERE user_login = '{login}'")[0]['ID'])


def restore(client, version):
    screen = client.get(f'/wp-admin/revision.php?revision={version["id"]}')
    assert screen.status == 200, screen.location
    link = re.search(rf'revision\.php\?revision={version["id"]}&action=restore&_wpnonce=\w+', screen.text.replace('\\/', '/').replace('\\u0026', '&'))
    assert link, 'no restore link'
    response = client.get('/wp-admin/' + link[0])
    assert response.status == 302 and 'message=5' in response.location, response.text[:500]


def test_every_save_is_a_version_with_person_and_date_beyond_the_site_limit(site):
    """The site runs with WP_POST_REVISIONS = 2."""
    clients = {role: site.client(role) for role in ('subscriber', 'editor')}
    page = create(clients['subscriber'], 'Version 0')
    for number in range(1, 13):
        update(clients['editor' if number % 2 else 'subscriber'], page, title=f'Version {number}')
    history = versions(clients['subscriber'], page)
    assert [entry['title']['rendered'] for entry in history] == [f'Version {number}' for number in range(12, -1, -1)]
    people = [user_id(site, 'subscriber'), user_id(site, 'editor')]
    assert [entry['author'] for entry in history] == [people[number % 2] for number in range(12, -1, -1)]
    assert all(entry['modified_gmt'] for entry in history)
    post = clients['editor'].rest('POST', '/wp/v2/posts', {'title': 'a', 'status': 'publish'}).json()
    for title in 'bcdef':
        clients['editor'].rest('POST', f'/wp/v2/posts/{post["id"]}', {'title': title})
    assert len(clients['editor'].rest('GET', f'/wp/v2/posts/{post["id"]}/revisions').json()) == 2, 'limit elsewhere is unchanged'


def test_section_order_and_archive_are_versioned_and_restored(site):
    client = site.client('subscriber')
    page = create(client, 'Alt', '<!-- wp:paragraph --><p>Erste</p><!-- /wp:paragraph -->', section='Redaktion', order=3)
    update(client, page, meta={'_bioco_doc_section': 'Administration'})
    update(client, page, title='Neu', content='<!-- wp:paragraph --><p>Zweite</p><!-- /wp:paragraph -->',
           meta={'_bioco_doc_order': 9, '_bioco_doc_archived': '2026-12-30'})
    first, second = versions(client, page)[::-1][:2]
    assert (first['meta']['_bioco_doc_section'], first['meta']['_bioco_doc_order']) == ('Redaktion', 3)
    assert second['meta']['_bioco_doc_section'] == 'Administration', 'metadata alone makes a version'

    editor = site.client('editor')
    restore(editor, first)
    current = client.rest('GET', f'{ROUTE}/{page["id"]}?context=edit').json()
    assert (current['title']['raw'], 'Erste' in current['content']['raw']) == ('Alt', True)
    assert {key: value for key, value in current['meta'].items() if key.startswith('_bioco_doc')} == {
        '_bioco_doc_section': 'Redaktion', '_bioco_doc_order': 3, '_bioco_doc_archived': ''}
    history = versions(client, page)
    assert len(history) == 4, 'restoring is one new version'
    assert history[0]['author'] == user_id(site, 'editor')
    assert history[0]['meta'] == current['meta'], 'the new version describes the restored state'

    restore(client, second)
    assert versions(client, page)[0]['meta']['_bioco_doc_section'] == 'Administration', 'only metadata differed'
    assert len(versions(client, page)) == 5


def test_comparison_shows_metadata_and_the_person(site):
    client = site.client('subscriber')
    page = create(client, 'Vergleich', section='Redaktion')
    update(client, page, meta={'_bioco_doc_section': 'Administration'})
    new, old = versions(client, page)
    screen = client.get(f'/wp-admin/revision.php?from={old["id"]}&to={new["id"]}')
    assert screen.status == 200
    text = screen.text.encode().decode('unicode_escape', 'ignore')
    assert '"name":"Bereich"' in text and 'Redaktion' in text and 'Administration' in text
    assert 'Name subscriber' in text


def test_versions_keep_the_name_after_the_account_is_deleted(site):
    site.php("wp_insert_user(['user_login'=>'weg','user_pass'=>'docs-test-only','user_email'=>'weg@example.test',"
             "'display_name'=>'Vera Weg','role'=>'subscriber']);")
    client = site.client('weg')
    page = create(client, 'Bleibt')
    update(client, page, title='Bleibt auch')
    admin = user_id(site, 'administrator')
    site.php(f"require ABSPATH.'wp-admin/includes/user.php'; wp_set_current_user({admin}); wp_delete_user({user_id(site, 'weg')});")
    reader = site.client('subscriber')
    assert len(versions(reader, page)) == 2
    assert 'von Vera Weg' in reader.get('/dokumentation/bleibt/').text
    assert 'Vera Weg' in reader.get(f'/wp-admin/revision.php?revision={versions(reader, page)[0]["id"]}').text


@pytest.mark.parametrize('role', ['subscriber', 'editor'])
def test_everyone_uses_the_trash_but_only_administrators_delete_forever(site, role):
    client, admin = site.client(role), site.client('administrator')
    page = create(client, f'Papierkorb {role}')
    route = f'{ROUTE}/{page["id"]}'
    before = len(versions(client, page))
    assert client.rest('DELETE', route).status == 200
    assert client.get(f'/dokumentation/papierkorb-{role}/').status == 404
    assert client.rest('DELETE', route + '?force=true').status == 403
    assert client.rest('DELETE', route).status in (410, 500)

    listing = client.get('/wp-admin/edit.php?post_type=bioco_doc&post_status=trash')
    assert f'Papierkorb {role}' in listing.text
    assert f'post={page["id"]}&#038;action=delete' not in listing.text and f'post={page["id"]}&amp;action=delete' not in listing.text
    admin_listing = admin.get('/wp-admin/edit.php?post_type=bioco_doc&post_status=trash').text.replace('&#038;', '&').replace('&amp;', '&')
    assert f'post={page["id"]}&action=delete' in admin_listing
    # The form of the list table still offers its bulk nonce. Use it directly.
    nonce = re.search(r'name="_wpnonce" value="(\w+)"', listing.text)[1]
    for query in (f'action=delete&post[]={page["id"]}', 'delete_all=1&post_status=trash'):
        client.get(f'/wp-admin/edit.php?post_type=bioco_doc&_wpnonce={nonce}&{query}')
        assert client.rest('GET', route + '?context=edit').json()['status'] == 'trash', query

    link = re.search(rf'post\.php\?post={page["id"]}&action=untrash&_wpnonce=\w+', listing.text.replace('&#038;', '&').replace('&amp;', '&'))
    assert client.get('/wp-admin/' + link[0]).status == 302
    assert client.get(f'/dokumentation/papierkorb-{role}/').status == 200, 'visible again at the same address'
    history = versions(client, page)
    assert len(history) == before + 2, 'trash and restore are part of the history'

    client.rest('DELETE', route)
    assert admin.rest('DELETE', route + '?force=true').status == 200
    assert site.sql(f'SELECT ID FROM wp_posts WHERE ID = {page["id"]} OR post_parent = {page["id"]}') == []


def test_schedule_never_empties_the_documentation_trash(site):
    client = site.client('subscriber')
    page = create(client, 'Alt im Papierkorb')
    update(client, page, title='Alt im Papierkorb 2')
    post = site.client('editor').rest('POST', '/wp/v2/posts', {'title': 'normaler Beitrag', 'status': 'publish'}).json()
    client.rest('DELETE', f'{ROUTE}/{page["id"]}')
    site.client('editor').rest('DELETE', f'/wp/v2/posts/{post["id"]}')
    count = len(versions(client, page))
    site.sql("UPDATE wp_postmeta SET meta_value = '1' WHERE meta_key = '_wp_trash_meta_time'")
    admin = user_id(site, 'administrator')
    for user in (0, admin):
        site.php(f"wp_set_current_user({user}); do_action('wp_scheduled_delete');")
    assert site.sql(f'SELECT ID FROM wp_posts WHERE ID = {post["id"]}') == [], 'the schedule did run'
    assert len(versions(client, page)) == count
    assert client.rest('GET', f'{ROUTE}/{page["id"]}?context=edit').json()['status'] == 'trash'


@pytest.mark.parametrize('role', ['subscriber', 'administrator'])
def test_a_single_version_cannot_be_removed(site, role):
    client = site.client(role)
    page = create(client, f'Lückenlos {role}')
    update(client, page, title='Zweite')
    history = versions(client, page)
    client.rest('DELETE', f'{ROUTE}/{page["id"]}/revisions/{history[-1]["id"]}?force=true')
    site.php(f"wp_set_current_user({user_id(site, role)}); wp_trash_post({history[-1]['id']}); wp_delete_post_revision({history[-1]['id']});")
    assert [entry['id'] for entry in versions(client, page)] == [entry['id'] for entry in history]


def test_drafts_stay_out_of_the_navigation_until_published(site):
    client = site.client('subscriber')
    page = create(client, 'Halbfertig', status='draft')
    assert 'Halbfertig' not in client.get('/dokumentation/').text
    preview = client.get(f'/dokumentation/?seite={page["id"]}')
    assert preview.status == 200 and 'Entwurf' in preview.text
    update(client, page, status='publish')
    assert 'Halbfertig' in client.get('/dokumentation/').text
    assert client.get(f'/dokumentation/?seite={page["id"]}').location == site.base + '/dokumentation/halbfertig/'


def test_versions_are_kept_even_if_the_site_switches_them_off(site):
    site.configure(WP_POST_REVISIONS=False)
    try:
        client = site.client('subscriber')
        page = create(client, 'Ohne Grenze 1')
        update(client, page, title='Ohne Grenze 2')
        assert len(versions(client, page)) == 2
    finally:
        site.configure()
