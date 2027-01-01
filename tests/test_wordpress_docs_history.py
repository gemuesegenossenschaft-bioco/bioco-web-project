"""Versions, restore, trash and permanent deletion of the documentation (#355)."""
import json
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
        '_bioco_doc_section': 'Redaktion', '_bioco_doc_order': 3, '_bioco_doc_archived': '', '_bioco_doc_successor': ''}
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
    # The stored page has no such time. Add one to reach the second line of defence.
    site.sql(f"INSERT INTO wp_postmeta (post_id, meta_key, meta_value) VALUES ({page['id']}, '_wp_trash_meta_time', '1')")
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


def stored(site, page):
    """Page, versions and their metadata as stored, independent of any plugin."""
    return site.sql(
        f"SELECT p.ID, p.post_type, p.post_status, p.post_title, p.post_content, m.meta_key, m.meta_value FROM wp_posts p "
        f"LEFT JOIN wp_postmeta m ON m.post_id = p.ID AND m.meta_key LIKE '_bioco_doc%' "
        f"WHERE p.ID = {page['id']} OR p.post_parent = {page['id']} ORDER BY p.ID, m.meta_id")


@pytest.mark.parametrize('status', ['publish', 'draft'])
def test_trash_survives_the_cleanup_after_a_rollback_without_the_plugin(site, status):
    client = site.client('subscriber')
    page = create(client, f'Rollback {status}', status=status, section='Redaktion')
    update(client, page, title=f'Rollback {status} 2')
    before = client.rest('GET', f'{ROUTE}/{page["id"]}?context=edit').json()['status']
    post = site.client('editor').rest('POST', '/wp/v2/posts', {'title': 'normaler Beitrag', 'status': 'publish'}).json()
    client.rest('DELETE', f'{ROUTE}/{page["id"]}')
    site.client('editor').rest('DELETE', f'/wp/v2/posts/{post["id"]}')
    trashed = stored(site, page)
    assert {row['post_status'] for row in trashed} == {'trash', 'inherit'}
    with site.without_plugin():
        site.sql("UPDATE wp_postmeta SET meta_value = '1' WHERE meta_key = '_wp_trash_meta_time'")
        site.php("do_action('wp_scheduled_delete'); do_action('wp_scheduled_auto_draft_delete');")
        assert site.sql(f'SELECT ID FROM wp_posts WHERE ID = {post["id"]}') == [], 'the schedule did run'
        assert stored(site, page) == trashed
    site.php(f"wp_set_current_user({user_id(site, 'subscriber')}); wp_untrash_post({page['id']});")
    current = client.rest('GET', f'{ROUTE}/{page["id"]}?context=edit').json()
    assert (current['status'], current['title']['raw']) == (before, f'Rollback {status} 2')
    assert current['meta']['_bioco_doc_section'] == 'Redaktion'


def test_text_is_never_stored_as_an_automatic_draft(site):
    """WordPress deletes automatic drafts after seven days, with or without this plugin."""
    code = ("wp_set_current_user(%d); $id = wp_insert_post(['post_type'=>'bioco_doc','post_status'=>'auto-draft','post_title'=>'Automatisch','post_content'=>%s]);"
            "echo $id;")
    user = user_id(site, 'subscriber')
    empty, text = int(site.php(code % (user, "''"))), int(site.php(code % (user, "'Wichtig'")))
    site.sql(f"UPDATE wp_posts SET post_date = '2020-01-01 00:00:00' WHERE ID IN ({empty}, {text})")
    with site.without_plugin():
        site.php("do_action('wp_scheduled_auto_draft_delete');")
        assert site.sql(f'SELECT ID, post_status FROM wp_posts WHERE ID IN ({empty}, {text})') == [{'ID': str(text), 'post_status': 'draft'}]


def test_versions_survive_the_deletion_of_an_account_after_a_rollback(site):
    """WordPress deletes the versions of an account with it. Only the plugin could stop that."""
    site.php("wp_insert_user(['user_login'=>'geht','user_pass'=>'docs-test-only','user_email'=>'geht@example.test',"
             "'display_name'=>'Gerda Geht','role'=>'subscriber']);")
    client, person = site.client('geht'), user_id(site, 'geht')
    page = create(client, 'Überdauert')
    update(client, page, title='Überdauert auch')
    before = stored(site, page)
    with site.without_plugin():
        site.php(f"require ABSPATH.'wp-admin/includes/user.php'; wp_delete_user({person});")
        assert stored(site, page) == before
    reader = site.client('subscriber')
    assert [entry['author'] for entry in versions(reader, page)] == [person, person]
    assert 'Gerda Geht' in reader.get(f'/wp-admin/revision.php?revision={versions(reader, page)[0]["id"]}').text


def test_restore_in_the_same_second_adds_a_version_and_changes_none(site):
    """Only metadata differs, so WordPress itself saves no version on restore. The editor stores all fields."""
    result = json.loads(site.php(f"""
        wp_set_current_user({user_id(site, 'subscriber')});
        // One fixed second for every save.
        add_filter('wp_insert_post_data', function ($data) {{
            return array_merge($data, array_fill_keys(['post_date', 'post_date_gmt', 'post_modified', 'post_modified_gmt'], '2026-12-30 12:00:00'));
        }}, PHP_INT_MAX);
        $id = wp_insert_post(['post_type' => 'bioco_doc', 'post_status' => 'publish', 'post_title' => 'Sekunde', 'post_content' => 'Text',
            'meta_input' => ['_bioco_doc_section' => 'Eins', '_bioco_doc_order' => 1, '_bioco_doc_archived' => '']]);
        wp_update_post(['ID' => $id, 'meta_input' => ['_bioco_doc_section' => 'Zwei', '_bioco_doc_order' => 2]]);
        $all = function () use ($id) {{
            wp_cache_flush();
            return array_map(fn($v) => [$v->ID, $v->post_title, $v->post_content, get_metadata('post', $v->ID)],
                array_values(wp_get_post_revisions($id, ['order' => 'ASC'])));
        }};
        $before = $all();
        wp_restore_post_revision($before[0][0]);
        echo json_encode([$before, $all(), get_post_meta($id, '_bioco_doc_section', true)]);"""))
    before, after, section = result
    assert [entry[3]['_bioco_doc_section'] for entry in before] == [['Eins'], ['Zwei']]
    assert section == 'Eins'
    assert after[:2] == before, 'existing versions stay as they are'
    assert [entry[3]['_bioco_doc_section'] for entry in after[2:]] == [['Eins']], 'the restore is one new version'
    assert after[2][3]['_bioco_doc_order'] == ['1']


def test_restore_after_a_save_in_the_same_request_completes_only_its_own_version(site):
    result = json.loads(site.php(f"""
        wp_set_current_user({user_id(site, 'subscriber')});
        $id = wp_insert_post(['post_type' => 'bioco_doc', 'post_status' => 'publish', 'post_title' => 'A', 'post_content' => 'A',
            'meta_input' => ['_bioco_doc_section' => 'Eins']]);
        $first = array_key_first(wp_get_post_revisions($id));
        wp_update_post(['ID' => $id, 'post_content' => 'B', 'meta_input' => ['_bioco_doc_section' => 'Zwei']]);
        wp_restore_post_revision($first);
        wp_restore_post_revision($first);
        echo json_encode(array_map(fn($v) => [$v->post_content, get_metadata('post', $v->ID, '_bioco_doc_section')],
            array_values(wp_get_post_revisions($id, ['order' => 'ASC']))));"""))
    assert result == [['A', ['Eins']], ['B', ['Zwei']], ['A', ['Eins']], ['A', ['Eins']]]


CODE = '<!-- wp:code --><pre class="wp-block-code"><code>wenn:%sdann</code></pre><!-- /wp:code -->'


def classic_save(client, page, title, content):
    """The form of the classic editor. Browsers send line ends as CRLF."""
    screen = client.get(f'/wp-admin/post.php?post={page["id"]}&action=edit').text
    nonce = re.search(r'name="_wpnonce" value="(\w+)"', screen)[1]
    response = client.request('POST', '/wp-admin/post.php', {
        'action': 'editpost', 'post_ID': page['id'], 'post_type': 'bioco_doc', '_wpnonce': nonce, 'post_title': title,
        'content': content.replace('\n', '\r\n'), 'post_status': 'private', 'visibility': 'private', 'original_post_status': 'private'})
    assert response.status == 302 and 'message=' in response.location, response.text[:500]


def rest_save(client, page, title, content):
    update(client, page, title=title, content=content)


@pytest.mark.parametrize('save', [rest_save, classic_save])
def test_a_change_of_whitespace_alone_is_a_version(site, save):
    """WordPress collapses whitespace before it compares versions."""
    client, editor = site.client('subscriber'), site.client('editor')
    page = create(client, 'Einzug', CODE % '\n  ', section='Redaktion')
    known = [entry['id'] for entry in versions(client, page)]
    for title, space in (('Einzug', '\n    '), ('Einzug', '\n\t'), ('Einzug', '\n\n\t'), ('Einzug  x', '\n\n\t'), ('Einzug x', '\n\n\t')):
        for attempt in ('changed', 'unchanged'):
            save(editor, page, title, CODE % space)
            history = versions(client, page)
            new = [entry for entry in history if entry['id'] not in known]
            assert len(new) == (attempt == 'changed'), (attempt, title, space)
            if new:
                assert new[0] == history[0] and new[0]['author'] == user_id(site, 'editor') and new[0]['modified_gmt']
                raw = editor.rest('GET', f'{ROUTE}/{page["id"]}/revisions/{new[0]["id"]}?context=edit').json()
                assert raw['content']['raw'].replace('\r\n', '\n') == CODE % space and raw['title']['raw'] == title
                known.append(new[0]['id'])


def test_only_crlf_counts_as_the_same_line_end(site):
    client = site.client('subscriber')
    page = create(client, 'Zeilenende', 'eins\nzwei')
    for content, expected in (('eins\r\nzwei', 1), ('eins\rzwei', 2), ('eins\rzwei', 2), ('eins\nzwei', 3)):
        update(client, page, content=content)
        assert len(versions(client, page)) == expected, repr(content)


def test_a_save_without_change_adds_no_version_even_if_fields_were_never_set(site):
    client = site.client('subscriber')
    page = create(client, 'Ohne Felder')
    content = client.rest('GET', f'{ROUTE}/{page["id"]}?context=edit').json()['content']['raw']
    update(client, page, title='Ohne Felder', content=content)
    update(client, page, meta={'_bioco_doc_section': '', '_bioco_doc_order': 0, '_bioco_doc_archived': ''})
    assert len(versions(client, page)) == 1
    update(client, page, meta={'_bioco_doc_order': 1})
    assert len(versions(client, page)) == 2


def test_comparison_shows_changed_whitespace(site):
    client = site.client('subscriber')
    page = create(client, 'Vergleich Einzug', CODE % '\n  ')
    update(client, page, content=CODE % '\n      ')
    update(client, page, content=(CODE % '\n\t').replace('wenn', 'falls'))
    first, second, third = versions(client, page)[::-1]
    rows = lambda a, b: {row['id']: row['diff'] for row in json.loads(site.php(
        f"require ABSPATH.'wp-admin/includes/revision.php'; echo json_encode(wp_get_revision_ui_diff({page['id']}, {a['id']}, {b['id']}));"))}
    diff = rows(first, second)
    assert 'post_title' in diff and '<ins>    </ins>' in diff['post_content'] and 'diff-addedline' in diff['post_content']
    diff = rows(second, third)
    assert '\t' in diff['post_content'] and 'falls' in diff['post_content']
    assert 'post_content' not in rows(first, first)


def test_autosaved_draft_becomes_a_version_before_someone_overwrites_it(site):
    """WordPress writes automatic saves of an own draft into the page itself, without a version."""
    author, editor = site.client('subscriber'), site.client('editor')
    page = create(author, 'Entwurf', 'eins', status='draft')
    for text in ('zw', 'zwei'):
        author.rest('POST', f'{ROUTE}/{page["id"]}/autosaves', {'content': text})
    assert editor.rest('GET', f'{ROUTE}/{page["id"]}?context=edit').json()['content']['raw'] == 'zwei'
    update(editor, page, content='drei')
    history = editor.rest('GET', f'{ROUTE}/{page["id"]}/revisions?context=edit').json()
    people = {name: user_id(site, name) for name in ('subscriber', 'editor')}
    assert [(entry['content']['raw'], entry['author']) for entry in history] == [
        ('drei', people['editor']), ('zwei', people['subscriber']), ('eins', people['subscriber'])]
    assert 'Name subscriber' in editor.get(f'/wp-admin/revision.php?revision={history[1]["id"]}').text


def test_versions_are_ordered_by_utc_when_the_clock_goes_back(site):
    """00:30 UTC is 02:30 in Zurich, 01:15 UTC is 02:15 again."""
    client = site.client('editor')
    page = create(client, 'Zeitumstellung', '<!-- wp:paragraph --><p>eins</p><!-- /wp:paragraph -->')['id']
    client.rest('POST', f'{ROUTE}/{page}', {'content': '<!-- wp:paragraph --><p>zwei</p><!-- /wp:paragraph -->'})
    first, second = [int(row['ID']) for row in site.sql(f"SELECT ID FROM wp_posts WHERE post_parent = {page} AND post_type = 'revision' ORDER BY ID")]
    for number, local, gmt in ((first, '02:30', '00:30'), (second, '02:15', '01:15')):
        site.sql(f"UPDATE wp_posts SET post_date = '2025-10-26 {local}:00', post_modified = '2025-10-26 {local}:00', "
                 f"post_date_gmt = '2025-10-26 {gmt}:00', post_modified_gmt = '2025-10-26 {gmt}:00' WHERE ID = {number}")
    assert json.loads(site.php(f"""echo json_encode([bioco_docs_latest_version({page})->ID, array_keys(wp_get_post_revisions({page})),
        array_keys(wp_get_post_revisions({page}, ['order' => 'ASC'])), wp_get_latest_revision_id_and_total_count({page})['latest_id']]);""")) \
        == [second, [second, first], [first, second], second]
    assert [row['id'] for row in client.rest('GET', f'{ROUTE}/{page}/revisions').json()] == [second, first]


def test_page_is_never_its_own_successor(site):
    client = site.client('editor')
    page = create(client, 'Selbst', archived='2026-01-01')
    refused = client.rest('POST', f'{ROUTE}/{page["id"]}', {'meta': {'_bioco_doc_successor': 'selbst'}})
    assert refused.status == 400 and 'Nachfolgeseite' in refused.json()['message']
    assert client.rest('POST', f'{ROUTE}/{page["id"]}', {'slug': 'anders', 'meta': {'_bioco_doc_successor': 'anders'}}).status == 400
    assert client.rest('POST', f'{ROUTE}/{page["id"]}', {'title': 'Selbst 2', 'meta': {'_bioco_doc_successor': 'spaeter'}}).status == 200


def test_archived_successor_is_not_called_current(site):
    client = site.client('editor')
    create(client, 'Nachfolgerin')
    create(client, 'Vorher', archived='2026-01-01', successor='nachfolgerin')
    assert 'Aktuell ist: <a' in client.get('/dokumentation/vorher/').text
    page = json.loads(site.php("echo json_encode(bioco_docs_find('nachfolgerin')->ID);"))
    client.rest('POST', f'{ROUTE}/{page}', {'meta': {'_bioco_doc_archived': '2026-02-01'}})
    text = client.get('/dokumentation/vorher/').text
    assert 'Aktuell ist' not in text and 'ebenfalls archiviert: <a' in text and '>Nachfolgerin</a>' in text
