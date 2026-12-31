"""The documentation on its own host with the accounts of the main site (#358).

Two hostnames, TLS, real HTTP. `Browser` keeps cookies per host. Every refusal is checked
beside the same request that succeeds.
"""
from concurrent.futures import ThreadPoolExecutor
import json
import re
from urllib.parse import parse_qs, quote, urlencode, urlsplit

import pytest

from wordpress_docs_hosts import DOCS, MAIN, SESSION, STATE, Browser, two_hosts
from wordpress_docs_site import PASSWORD, ROLES, create, unavailable

site = pytest.fixture(scope='module')(two_hosts)
TEXT = '<!-- wp:paragraph --><p>Streng intern</p><!-- /wp:paragraph -->'


@pytest.fixture(scope='module')
def pages(site):
    author = site.client('subscriber')
    pages = {slug: create(author, slug.capitalize(), TEXT, section='Redaktion') for slug in ('giessplan', 'strategie', 'seoplan')}
    # As the import (#357) stores them: one row for each former address.
    for path in ('/seo/strategie/', '/plan/', '/garten/größe/'):
        site.php(f"add_post_meta({pages['strategie']['id']}, '_bioco_doc_old_path', '{path}');")
    return pages


def refused(response):
    """No session came out of it and nothing internal is in the answer."""
    assert response.status == 400 and not response.location, (response.status, response.location)
    assert SESSION not in str(response.headers) and 'Streng intern' not in response.text
    assert 'Anmeldung' in response.text and 'no-store' in response.headers['Cache-Control']
    return True


# --- Login handoff ---------------------------------------------------------------------

@pytest.mark.parametrize('role', ROLES)
def test_login_on_the_main_site_leads_to_the_requested_page(site, pages, role):
    browser = site.client()
    ask, way = browser.follow(browser.docs('/giessplan/'))
    assert ask.status == 200 and 'user_pass' in ask.text and urlsplit(way[-1]).netloc.startswith(MAIN + ':')
    after_login = browser.login(role, parse_qs(urlsplit(way[-1]).query)['redirect_to'][0])
    page, way = browser.follow(after_login)
    assert way[-1] == site.docs + '/giessplan/' and page.status == 200 and 'Streng intern' in page.text
    assert 'code=' not in way[-1] and browser.cookie(STATE) is None
    # The next page needs no detour.
    assert browser.docs('/strategie/').status == 200


def test_existing_login_continues_without_a_password(site, pages):
    browser = site.client('subscriber')
    page, way = browser.follow(browser.docs('/?suche=streng'))
    assert not any('wp-login' in address for address in way)
    assert len(way) == 3 and way[-1] == site.docs + '/?suche=streng' and 'Treffer für «streng»: 3' in page.text


def test_cookies_belong_to_the_docs_host_alone(site, pages):
    browser = site.client('administrator')
    headers = [browser.docs('/').headers, browser.get(browser.code_address()).headers]
    cookies = [value for header in headers for value in header.get_all('Set-Cookie') or []]
    assert {value.split('=')[0] for value in cookies} == {SESSION, STATE}
    for value in cookies:
        attributes = {part.strip().lower() for part in value.split(';')[1:]}
        assert {'secure', 'httponly', 'samesite=lax', 'path=/'} <= attributes
        assert not any(part.startswith('domain') for part in attributes)
    assert browser.cookie(SESSION).domain.startswith(DOCS)


def test_the_docs_cookie_is_no_login_on_the_main_site(site, pages):
    browser = site.client('administrator')
    browser.open_docs()
    value = browser.cookie(SESSION).value
    hashes = {cookie.name: cookie.value for cookie in browser.jar if cookie.name.startswith('wordpress_')}
    logged_in = next(name for name in hashes if name.startswith('wordpress_logged_in_'))
    names = [SESSION, logged_in, logged_in.replace('logged_in', 'sec')]
    stranger = site.client()
    cookie = '; '.join(f'{name}={value}' for name in names)
    assert stranger.get('/wp-admin/', Cookie=cookie).status == 302
    assert stranger.get('/dokumentation/datei/1/', Cookie=cookie).status == 302
    assert stranger.get('/wp-json/wp/v2/users/me', Cookie=cookie).status == 401
    # The other way round the login of WordPress is no session of the documentation.
    main = '; '.join(f'{name}={value}' for name, value in hashes.items())
    assert stranger.docs('/giessplan/', Cookie=main).status == 302
    assert stranger.docs('/giessplan/', Cookie=f'{SESSION}={value}').status == 200


def test_a_code_works_once(site, pages):
    browser = site.client('subscriber')
    address = browser.code_address('/giessplan/')
    state = f'{STATE}={browser.cookie(STATE).value}'
    first = browser.get(address)
    assert first.status == 302 and first.location == site.docs + '/giessplan/'
    assert refused(site.client().get(address, Cookie=state))
    # In the browser that is signed in already, the back button does no harm.
    assert browser.get(address).location == site.docs + '/'


@pytest.mark.parametrize('engine', ['MyISAM', 'InnoDB'])
def test_parallel_redemption_gives_one_session(site, pages, engine):
    site.sql(f'ALTER TABLE wp_usermeta ENGINE={engine}')
    browser = site.client('subscriber')
    # A request that has read the code waits before it takes it, so others read it as well.
    pause, log = site.content / 'mu-plugins/pause.php', site.root.parent / 'read.log'
    pause.write_text("<?php add_filter('query', function ($query) { if (preg_match('/^DELETE .*umeta_id/', $query)) {"
                     f" file_put_contents('{log}', 'x', FILE_APPEND); usleep(500000); }} return $query; }});")
    try:
        overlaps = 0
        for _ in range(10):
            log.write_text('')
            address = browser.code_address()
            state = f'{STATE}={browser.cookie(STATE).value}'
            with ThreadPoolExecutor(3) as pool:
                answers = list(pool.map(lambda _: site.client().get(address, Cookie=state), range(3)))
            assert sorted(answer.status for answer in answers) == [302, 400, 400]
            assert sum(SESSION + '=' in str(answer.headers) for answer in answers) == 1
            # The test server may put two requests in one queue. Those did not compete.
            overlaps += len(log.read_text()) > 1
            if overlaps == 2:
                return
        raise AssertionError('No two requests read the same code')
    finally:
        pause.unlink()


def test_a_code_expires_after_a_minute_and_is_removed(site, pages):
    browser = site.client('subscriber')
    address = browser.code_address()
    row = site.sql("SELECT umeta_id id, meta_value v, UNIX_TIMESTAMP() now FROM wp_usermeta WHERE meta_key LIKE 'bioco\\_docs\\_code\\_%'")[-1]
    expires, rest = row['v'].split('|', 1)
    assert 50 <= int(expires) - int(row['now']) <= 60
    site.sql(f"UPDATE wp_usermeta SET meta_value = CONCAT(UNIX_TIMESTAMP() - 1, SUBSTRING(meta_value, 11)) WHERE umeta_id = {row['id']}")
    assert refused(browser.get(address))
    # An expired code that nobody hands in disappears with the next login.
    browser.code_address()
    site.sql("UPDATE wp_usermeta SET meta_value = CONCAT(UNIX_TIMESTAMP() - 1, SUBSTRING(meta_value, 11)) WHERE meta_key LIKE 'bioco\\_docs\\_code\\_%'")
    browser.code_address()
    assert len(site.sql("SELECT 1 FROM wp_usermeta WHERE meta_key LIKE 'bioco\\_docs\\_code\\_%'")) == 1


def test_the_code_is_stored_hashed(site, pages):
    code = parse_qs(urlsplit(site.client('subscriber').code_address()).query)['code'][0]
    assert re.fullmatch('[a-f0-9]{64}', code)
    rows = json.dumps(site.sql('SELECT meta_key, meta_value FROM wp_usermeta') + site.sql('SELECT option_name, option_value FROM wp_options'))
    assert code not in rows and 'bioco_docs_code_' in rows


def test_a_code_is_bound_to_the_browser_that_asked(site, pages):
    attacker, victim = site.client('editor'), site.client()
    address = attacker.code_address('/giessplan/')
    assert refused(victim.get(address))  # no state at all
    victim.docs('/')
    address = attacker.code_address('/giessplan/')
    assert refused(victim.get(address))  # a state of its own
    assert victim.cookie(SESSION) is None
    assert refused(attacker.get(address))  # the attempt has used it up


def test_a_foreign_code_does_not_replace_a_session(site, pages):
    victim = site.client('subscriber')
    victim.open_docs()
    before = victim.cookie(SESSION).value
    answer = victim.get(site.client('editor').code_address('/giessplan/'))
    assert answer.location == site.docs + '/' and victim.cookie(SESSION).value == before


def test_two_tabs_may_sign_in_at_the_same_time(site, pages):
    browser = site.client('subscriber')
    first, second = browser.code_address('/giessplan/'), browser.code_address('/strategie/')
    assert browser.get(second).location == site.docs + '/strategie/'
    assert browser.get(first).location.startswith(site.docs + '/')
    assert browser.docs('/giessplan/').status == 200


@pytest.mark.parametrize('target', [
    'https://evil.example/', '//evil.example/', '/\\evil.example', '\\\\evil.example', '/%5cevil.example\r\nX-Test: 1', '@evil.example/',
    '.evil.example/', ':443@evil.example/', 'javascript:alert(1)', '', '/\t/evil.example', '/ä', '/' + 'a' * 5000])
def test_targets_stay_on_the_docs_host(site, pages, target):
    browser = site.client('subscriber')
    ask = browser.docs('/')
    query = parse_qs(urlsplit(ask.location).query)
    issued = browser.get('/dokumentation/konto/anmelden/?' + urlencode({'zustand': query['zustand'][0], 'ziel': target}))
    assert issued.location.startswith(site.docs + '/konto/anmelden/?code=')
    answer = browser.get(issued.location)
    assert answer.location == site.docs + '/' and answer.headers.get('X-Test') is None


def test_a_target_that_names_another_host_as_path_stays_a_path(site, pages):
    browser = site.client('subscriber')
    for path in ('//evil.example/', '/https://evil.example/', '/%2f%2fevil.example/', '/giessplan/%0d%0aX-Test:1'):
        _, way = browser.follow(Browser(site).docs(path))
        response, way = browser.follow(browser.docs(path))
        assert response.status == 404 and response.headers.get('X-Test') is None
        assert all(address.startswith((site.docs + '/', site.base + '/')) for address in way), way


def test_a_request_without_a_valid_state_gets_no_code(site, pages):
    browser = site.client('subscriber')
    for state in ('', 'x', 'A' * 64, 'a' * 63):
        assert refused(browser.get('/dokumentation/konto/anmelden/?' + urlencode({'zustand': state, 'ziel': '/'})))
    assert refused(browser.get('/dokumentation/konto/anmelden/?zustand[]=x&ziel[]=y'))
    for code in ('', 'x', "' OR 1=1 --", '%', 'a' * 64):
        assert refused(browser.docs('/konto/anmelden/?' + urlencode({'code': code})))
    assert refused(browser.docs('/konto/anmelden/?code[]=x'))


def test_the_code_stays_out_of_referrers_and_caches(site, pages):
    browser = site.client('subscriber')
    ask = browser.docs('/')
    issued = browser.get(ask.location)
    redeemed = browser.get(issued.location)
    for response in (ask, issued, redeemed):
        assert response.status == 302 and response.text == ''
        assert response.headers.get_all('Referrer-Policy') == ['no-referrer'] and 'no-store' in response.headers['Cache-Control']
    assert parse_qs(urlsplit(issued.location).query)['code'][0] not in redeemed.location


def test_blocked_cookies_end_in_a_message_and_not_in_a_loop(site, pages):
    signed_in = site.client('subscriber')
    main = '; '.join(f'{cookie.name}={cookie.value}' for cookie in signed_in.jar)
    ask = site.client().docs('/giessplan/')
    issued = site.client().get(ask.location, Cookie=main)
    end = site.client().get(issued.location)
    assert refused(end) and 'Cookies' in end.text and f'href="{site.docs}/"' in end.text


# --- End of the session ----------------------------------------------------------------

def test_logout_on_the_main_site_ends_both(site, pages):
    browser = site.client('subscriber')
    browser.open_docs()
    held = f'{SESSION}={browser.cookie(SESSION).value}'
    confirm = browser.get('/wp-login.php?action=logout').text
    browser.get(re.search(r'href="([^"]*action=logout[^"]*)"', confirm)[1].replace('&amp;', '&'))
    assert browser.docs('/giessplan/').status == 302
    assert site.client().docs('/giessplan/', Cookie=held).status == 302


def test_logout_on_the_docs_host_ends_both(site, pages):
    browser, other = site.client('subscriber'), site.client('subscriber')
    browser.open_docs(), other.open_docs()
    main = '; '.join(f'{cookie.name}={cookie.value}' for cookie in browser.jar if cookie.name.startswith('wordpress'))
    assert browser.get('/wp-admin/profile.php').status == 200
    answer = browser.log_out_of_docs()
    assert answer.status == 302 and answer.location.startswith(site.base + '/wp-login.php')
    assert browser.cookie(SESSION) is None
    assert browser.get('/wp-admin/profile.php').status == 302
    assert site.client().get('/wp-admin/profile.php', Cookie=main).status == 302
    # Another device of the same person stays signed in.
    assert other.docs('/').status == 200
    back = browser.login('subscriber', parse_qs(urlsplit(answer.location).query)['redirect_to'][0])
    assert browser.follow(back)[1][-1] == site.docs + '/'


def test_foreign_pages_cannot_log_out(site, pages):
    browser = site.client('subscriber')
    browser.open_docs()
    other = site.client('subscriber')
    foreign = re.search(r'name="token" value="([a-f0-9]{64})"', other.open_docs().text)[1]
    for data in ({}, {'token': 'x'}, {'token': foreign}, {'token[]': 'x'}):
        assert browser.request('POST', site.docs + '/konto/abmelden/', data).status == 403
    assert browser.docs('/konto/abmelden/').status == 404
    assert browser.docs('/').status == 200 and browser.get('/wp-admin/profile.php').status == 200


def test_every_end_of_the_main_session_ends_the_documentation(site, pages):
    site.php("wp_insert_user(['user_login'=>'wechsel','user_pass'=>'docs-test-only','user_email'=>'w@example.test','role'=>'subscriber']);")
    user = "$user = get_user_by('login', 'wechsel');"
    for end in ('WP_Session_Tokens::get_instance($user->ID)->destroy_all();',  # log out everywhere
                "$all = get_user_meta($user->ID, 'session_tokens', true); foreach ($all as &$one) $one['expiration'] = time() - 1;"
                "update_user_meta($user->ID, 'session_tokens', $all);",
                f"wp_set_password('{PASSWORD}', $user->ID);",  # same words, new hash
                "require_once ABSPATH . 'wp-admin/includes/user.php'; wp_delete_user($user->ID);"):
        browser, waiting = site.client('wechsel'), site.client('wechsel')
        browser.open_docs()
        address = waiting.code_address()
        assert browser.docs('/').status == 200
        site.php(user + end)
        assert browser.docs('/').status == 302, end
        assert refused(waiting.get(address)), end


def test_a_changed_cookie_is_worthless(site, pages):
    browser = site.client('subscriber')
    browser.open_docs()
    user, token, mac = browser.cookie(SESSION).value.split('.')
    admin = site.sql("SELECT ID FROM wp_users WHERE user_login = 'administrator'")[0]['ID']
    for value in (f'{admin}.{token}.{mac}', f'{user}.{token}x.{mac}', f'{user}.{token}.{"0" * 64}', f'{user}.{token}', '', 'x' * 5000):
        assert site.client().docs('/', Cookie=f'{SESSION}={value}').status == 302, value[:50]


# --- What the docs host serves ---------------------------------------------------------

def site_paths(pages):
    number = pages['giessplan']['id']
    return ['/wp-login.php', '/wp-login.php?action=lostpassword', '/wp-admin/', '/wp-admin', '/wp-admin/index.php', '/wp-admin/admin-ajax.php',
            '/wp-admin/admin-ajax.php?action=rest-nonce', '/wp-admin/admin-post.php', '/wp-json/', '/wp-json/wp/v2/posts',
            f'/wp-json/wp/v2/bioco-docs/{number}', '/xmlrpc.php', '/wp-cron.php', '/wp-signup.php', '/wp-activate.php',
            '/wp-trackback.php', '/wp-links-opml.php', '/wp-mail.php', '/index.php/wp-json/', '/sitemap.xml', '/wp-sitemap.xml', '/sitemap_index.xml',
            '/favicon.ico', '/wp-content/uploads/x.php', '/uploads/x.pdf', '/.env', '/WP-JSON/', '/wp-login.php/giessplan/', '/%77p-json/']


@pytest.mark.parametrize('role', [None, 'administrator'])
def test_nothing_else_of_the_site_answers(site, pages, role):
    browser = site.client(role)
    if role:
        browser.open_docs()
    for path in site_paths(pages):
        for method in ('GET', 'POST'):
            answer = browser.request(method, site.docs + path, {} if method == 'POST' else None)
            assert answer.status == 404 and answer.text == 'Nicht gefunden.' and not answer.location, (method, path, answer.status)
            assert 'noindex' in answer.headers['X-Robots-Tag'] and 'no-store' in answer.headers['Cache-Control']
    # A script of its own whose address does not show that it is one.
    (site.root / 'anwendung').mkdir(exist_ok=True)
    (site.root / 'anwendung/index.php').write_text("<?php require dirname(__DIR__) . '/wp-load.php'; echo 'Anwendung';")
    assert browser.get('/anwendung/').text == 'Anwendung' and browser.docs('/anwendung/').text == 'Nicht gefunden.'
    # This one refuses GET by itself, before it loads WordPress.
    assert browser.docs('/wp-comments-post.php').status == 405
    assert browser.request('POST', site.docs + '/wp-comments-post.php', {'comment_post_ID': 1}).status == 404
    # The same paths do answer on the main site.
    assert browser.get('/wp-json/').status == 200 and browser.get('/wp-login.php').status == 200


def test_what_never_reaches_wordpress_is_up_to_the_host_rule(site, pages):
    """Documents the limit. test_wordpress_production_routing.py checks the rule that closes it."""
    visitor = site.client()
    assert visitor.docs('/wp-includes/css/dashicons.css').status == 200
    assert visitor.docs('/wp-admin/load-styles.php?c=0&load=common').status == 200
    for path in ('/wp-includes/css/dashicons.css', '/wp-admin/load-styles.php?c=0&load=common'):
        # With the rule the web server hands the unchanged address to index.php.
        assert visitor.docs('/index.php' + path).status == 404


def test_other_routes_of_the_site_do_not_answer(site, pages):
    editor = site.client('editor')
    post = editor.rest('POST', '/wp/v2/posts', {'title': 'Offener Beitrag', 'content': 'Öffentlich', 'status': 'publish'}).json()
    assert 'Offener Beitrag' in editor.get('/offener-beitrag/').text
    editor.open_docs()
    for path in ('/offener-beitrag/', '/feed/', '/comments/feed/', '/author/editor/', '/dokumentation/', '/dokumentation/giessplan/', '/seoplan/x/'):
        assert editor.docs(path).status == 404, path
    # Arguments of WordPress and other plugins have no effect.
    overview = re.sub('[a-f0-9]{64}', '', editor.docs('/').text)
    for query in (f'p={post["id"]}', 's=Offener', 'feed=rss2', 'rest_route=/wp/v2/posts', 'preview=true', 'page_id=2', 'author=1', 'robots=1',
                  'sitemap=1', 'bioco_unsubscribe=1&token=x', 'et_fb=1', 'wc-ajax=x', 'doing_wp_cron=1', 'customize_changeset_uuid=x'):
        assert re.sub('[a-f0-9]{64}', '', editor.docs('/?' + query).text) == overview, query
    for method in ('POST', 'PUT', 'DELETE', 'OPTIONS'):
        assert editor.request(method, site.docs + '/giessplan/', {}).status == 405


def test_the_docs_host_is_closed_to_search_engines(site, pages):
    visitor = site.client()
    robots = visitor.docs('/robots.txt')
    assert robots.status == 200 and robots.text == 'User-agent: *\nDisallow: /\n' and robots.headers['Content-Type'].startswith('text/plain')
    reader = site.client('subscriber')
    page = reader.open_docs('/giessplan/')
    for answer in (page, visitor.docs('/giessplan/'), visitor.docs('/konto/anmelden/?code=x'), reader.docs('/fehlt/'), visitor.docs('/wp-admin/')):
        assert answer.headers['X-Robots-Tag'] == 'noindex, nofollow, noarchive'
        assert answer.headers.get_all('Cache-Control') == ['private, no-store, no-cache, must-revalidate, max-age=0']
        assert not answer.headers.get('Link') and not answer.headers.get('X-Pingback')
    assert 'canonical' not in page.text and 'og:' not in page.text
    assert 'Disallow: /\n' not in visitor.get('/robots.txt').text


def test_editing_stays_on_the_main_site(site, pages):
    html = site.client('subscriber').open_docs('/giessplan/').text
    assert f'{site.base}/wp-admin/post.php?post={pages["giessplan"]["id"]}' in html.replace('&#038;', '&')
    assert f'{site.base}/wp-admin/post-new.php?post_type=bioco_doc' in html and f'{site.base}/wp-admin/revision.php' in html
    links = re.findall(r'(?:href|action)="([^"#]+)"', html)
    assert all(link.startswith((site.docs + '/', site.base + '/wp-admin/')) for link in links), links


def test_the_main_site_sends_readers_to_the_docs_host(site, pages):
    for browser in (site.client(), site.client('subscriber')):
        for path, target in (('/dokumentation', '/'), ('/dokumentation/', '/'), ('/dokumentation/giessplan/', '/giessplan/'), ('/dokumentation/fehlt', '/fehlt/'),
                             ('/dokumentation/?suche=a+b%26c', '/?suche=a+b%26c'), ('/dokumentation/?seite=7&x=y', '/?seite=7'),
                             ('/dokumentation/seo/strategie/', '/seo/strategie/'), ('/dokumentation//evil.example/', '/evil.example/')):
            answer = browser.get(path)
            assert (answer.status, answer.location) == (302, site.docs + target), path
    assert pages['giessplan']['link'] == site.base + '/dokumentation/giessplan/'


def test_the_rest_of_the_main_site_is_untouched(site, pages):
    """Compare every answer with the same site without the setting."""
    paths = ['/', '/feed/', '/robots.txt', '/wp-sitemap.xml', '/fehlt/', '/konto/anmelden/', '/konto/abmelden/', '/giessplan/', '/seo/strategie/',
             '/wp-json/wp/v2/bioco-docs', '/wp-admin/', '/wp-login.php']

    def answers():
        visitor = site.client()
        found = {path: visitor.get(path) for path in paths}
        return {path: (answer.status, answer.location, re.sub(r'nonce[^,;]*|[a-f0-9]{10}|\d{2}:\d{2}:\d{2}', '', answer.text)) for path, answer in found.items()}

    configured = answers()
    try:
        site.set_docs_host(None)
        assert answers() == configured
    finally:
        site.set_docs_host(urlsplit(site.docs).netloc)


def test_host_header_tricks(site, pages):
    port = urlsplit(site.docs).port
    visitor = site.client()
    for host in (DOCS.upper() + f':{port}', DOCS + f'.:{port}'):
        assert visitor.get('/wp-login.php', Host=host).status == 404, host
        assert visitor.get('/giessplan/', Host=host).location.startswith(site.base + '/dokumentation/konto/anmelden/')
    for host in ('evil.example', f'evil{DOCS}:{port}', f'{DOCS}.evil.example:{port}', f'{MAIN}:{port}'):
        answer = visitor.get('/dokumentation/giessplan/', Host=host)
        assert answer.location == site.docs + '/giessplan/' and 'evil' not in answer.location, host
        assert visitor.get('/dokumentation/konto/anmelden/?zustand=' + 'a' * 64, Host=host).location.startswith(site.base + '/wp-login.php')
    # Forwarded names are not trusted.
    answer = visitor.get('/wp-login.php', **{'X-Forwarded-Host': DOCS, 'X-Host': DOCS, 'Forwarded': 'host=' + DOCS})
    assert answer.status == 200
    answer = visitor.docs('/', **{'X-Forwarded-Host': 'evil.example'})
    assert answer.location.startswith(site.base + '/')


def test_plain_http_only_leads_to_https(site, pages):
    from wordpress_docs_site import Client
    plain = Client(f'http://127.0.0.1:{site.port}')
    answer = plain.get('/giessplan/?suche=x', Host=DOCS)
    assert (answer.status, answer.location) == (302, site.docs + '/giessplan/?suche=x') and not answer.headers.get('Set-Cookie')


# --- Former addresses ------------------------------------------------------------------

def test_former_addresses_lead_to_the_new_page_after_login(site, pages):
    browser = site.client('subscriber')
    page, way = browser.follow(browser.docs('/seo/strategie/'))
    assert page.status == 200 and way[-1] == site.docs + '/strategie/'
    for path in ('/seo/strategie', '/seo/strategie/index.html', '/plan', '/plan/', '/garten/gr%C3%B6%C3%9Fe/', '//plan//'):
        answer = browser.docs(path)
        assert (answer.status, answer.location) == (302, site.docs + '/strategie/'), path
    assert browser.docs('/index.html').location == site.docs + '/'
    assert browser.docs('/giessplan/index.html').location == site.docs + '/giessplan/'
    assert browser.docs('/giessplan').status == 200
    for path in ('/seo/', '/seo/fehlt/', '/seo/strategie/mehr/', '/seo/plan/'):
        assert browser.docs(path).status == 404, path


def test_former_addresses_of_removed_pages_lead_nowhere(site, pages):
    author = site.client('subscriber')
    old = create(author, 'Weg')
    site.php(f"add_post_meta({old['id']}, '_bioco_doc_old_path', '/alt/weg/');")
    author.open_docs()
    assert author.docs('/alt/weg/').location == site.docs + '/weg/'
    author.rest('DELETE', f'/wp/v2/bioco-docs/{old["id"]}')
    assert author.docs('/alt/weg/').status == 404


def test_anonymous_visitors_cannot_tell_which_address_exists(site, pages):
    def answer(path):
        response = site.client().docs(path)
        query = parse_qs(urlsplit(response.location).query)
        assert query.pop('zustand') and query.pop('ziel') == [path]
        headers = [name for name, _ in response.headers.items() if name != 'Date']
        return response.status, response.text, query, urlsplit(response.location).path, headers

    assert answer('/seo/strategie/') == answer('/seo/gibtesnicht/') == answer('/giessplan/') == answer('/fehlt/')


# --- Configuration ---------------------------------------------------------------------

def test_without_the_setting_everything_stays_under_the_path(site, pages):
    netloc = urlsplit(site.docs).netloc
    try:
        for value in (None, '', ' ', 'docs', 'https://' + netloc, netloc + '/x', 'docs .example', 'user@docs.example', urlsplit(site.base).netloc, 'www.' + MAIN,
                      'docs.example:99999', '-docs.example', 'docs.example\nx', True, 5):
            site.set_docs_host(value)
            assert site.client().get('/dokumentation/giessplan/').location.startswith(site.base + '/wp-login.php'), value
        browser = site.client('subscriber')
        page = browser.get('/dokumentation/giessplan/')
        assert page.status == 200 and 'Streng intern' in page.text and 'wp-login.php?action=logout' in page.text and DOCS not in page.text
        assert browser.get('/dokumentation/seo/strategie').location == site.base + '/dokumentation/strategie/'
        assert browser.get('/dokumentation/konto/anmelden/').status == 404
        # The last value was wrong. Only the administration hears of it.
        assert 'BIOCO_DOCS_HOST' in site.client('administrator').get('/wp-admin/').text
        assert 'BIOCO_DOCS_HOST' not in browser.get('/wp-admin/profile.php').text
    finally:
        site.set_docs_host(netloc)
    assert 'BIOCO_DOCS_HOST' not in site.client('administrator').get('/wp-admin/').text


# --- Chromium --------------------------------------------------------------------------

def test_in_chromium(site, pages):
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        unavailable('Playwright with Chromium is required')
    with sync_playwright() as runtime:
        browser = runtime.chromium.launch(args=[f'--host-resolver-rules=MAP {MAIN} 127.0.0.1, MAP {DOCS} 127.0.0.1'])
        context = browser.new_context(ignore_https_errors=True)
        page = context.new_page()
        page.set_default_timeout(30_000)
        seen = []
        page.on('request', lambda request: seen.append((request.url, request.headers.get('referer', ''))))
        page.goto(site.docs + '/seo/strategie/')
        page.fill('#user_login', 'subscriber')
        page.fill('#user_pass', PASSWORD)
        page.click('#wp-submit')
        page.wait_for_url(site.docs + '/strategie/')
        assert 'Streng intern' in page.locator('article').inner_text()
        assert not [entry for entry in seen if 'code=' in entry[1]], 'code in a referrer'
        assert page.evaluate('document.cookie') == ''
        by_host = {cookie['name']: cookie for cookie in context.cookies() if cookie['name'].startswith('__Host-')}
        assert set(by_host) == {SESSION} and by_host[SESSION]['domain'] == DOCS
        assert not [cookie for cookie in context.cookies() if cookie['domain'].startswith('.')]

        page.get_by_role('link', name='Bearbeiten').click()
        page.wait_for_function("window.wp?.data?.select('core/editor')?.getCurrentPostId()")
        assert page.url.startswith(site.base + '/wp-admin/post.php')
        page.goto(site.docs + '/giessplan/')
        page.set_viewport_size({'width': 360, 'height': 740})
        assert page.evaluate('document.documentElement.scrollWidth') <= 360
        page.get_by_role('button', name='Abmelden').click()
        page.wait_for_url(site.base + '/wp-login.php*')
        page.goto(site.docs + '/giessplan/')
        assert page.locator('#user_pass').is_visible()

        # A code of another account, sent as a link.
        page.goto(site.client('editor').code_address())
        assert 'Anmeldung' in page.locator('h1').inner_text() and page.url.startswith(site.docs)
        assert not [cookie for cookie in context.cookies() if cookie['name'] == SESSION]
        browser.close()
