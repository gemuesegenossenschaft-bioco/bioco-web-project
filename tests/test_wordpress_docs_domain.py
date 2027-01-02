"""The documentation on its own host with the accounts of the main site (#358).

Two hostnames with a document root each, TLS, real HTTP. `Browser` keeps cookies per host.
Every refusal is checked beside the same request that succeeds.
"""
from concurrent.futures import ThreadPoolExecutor
import json
import re
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest

from wordpress_docs_hosts import DOCS, MAIN, SESSION, STATE, Browser, handover, two_hosts
from wordpress_docs_site import PASSWORD, ROLES, Client, create, unavailable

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
    assert SESSION + '=' not in str(response.headers) and 'Streng intern' not in response.text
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
    assert not any('code' in address for address in way) and not browser.states()
    # The next page needs no detour.
    assert browser.docs('/strategie/').status == 200


def test_existing_login_continues_without_a_password(site, pages):
    browser = site.client('subscriber')
    page, way = browser.follow(browser.docs('/?suche=streng'))
    assert not any('wp-login' in address for address in way)
    assert len(way) == 3 and way[-1] == site.docs + '/?suche=streng' and 'Treffer für «streng»: 3' in page.text


def test_cookies_belong_to_the_docs_host_alone(site, pages):
    browser = site.client('administrator')
    headers = [browser.docs('/').headers, browser.redeem(browser.code()).headers]
    cookies = [value for header in headers for value in header.get_all('Set-Cookie') or []]
    names = {value.split('=')[0] for value in cookies}
    assert SESSION in names and all(name == SESSION or re.fullmatch(STATE + '[a-f0-9]{16}', name) for name in names)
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
    assert stranger.get('/dokumentation/giessplan/', Cookie=cookie).status == 302
    assert stranger.get('/dokumentation/giessplan/', Cookie='; '.join(f'{name}={hashes[name]}' for name in hashes)).status == 200
    assert stranger.get('/wp-json/wp/v2/users/me', Cookie=cookie).status == 401
    # The other way round the login of WordPress is no session of the documentation.
    main = '; '.join(f'{name}={value}' for name, value in hashes.items())
    assert stranger.docs('/giessplan/', Cookie=main).status == 302
    assert stranger.docs('/giessplan/', Cookie=f'{SESSION}={value}').status == 200


def test_a_code_works_once(site, pages):
    browser = site.client('subscriber')
    code = browser.code('/giessplan/')
    state = '; '.join(browser.states())
    first = browser.redeem(code)
    assert first.status == 302 and first.location == site.docs + '/giessplan/'
    assert refused(site.client().redeem(code, Cookie=state))
    # In the browser that is signed in already, the back button does no harm.
    assert browser.redeem(code).location == site.docs + '/'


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
            code = browser.code()
            state = '; '.join(browser.states())
            with ThreadPoolExecutor(3) as pool:
                answers = list(pool.map(lambda _: site.client().redeem(code, Cookie=state), range(3)))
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
    code = browser.code()
    row = site.sql("SELECT umeta_id id, meta_value v, UNIX_TIMESTAMP() now FROM wp_usermeta WHERE meta_key LIKE 'bioco\\_docs\\_code\\_%'")[-1]
    expires, rest = row['v'].split('|', 1)
    assert 50 <= int(expires) - int(row['now']) <= 60
    site.sql(f"UPDATE wp_usermeta SET meta_value = CONCAT(UNIX_TIMESTAMP() - 1, SUBSTRING(meta_value, 11)) WHERE umeta_id = {row['id']}")
    assert refused(browser.redeem(code))
    # An expired code that nobody hands in disappears with the next login.
    browser.code()
    site.sql("UPDATE wp_usermeta SET meta_value = CONCAT(UNIX_TIMESTAMP() - 1, SUBSTRING(meta_value, 11)) WHERE meta_key LIKE 'bioco\\_docs\\_code\\_%'")
    browser.code()
    assert len(site.sql("SELECT 1 FROM wp_usermeta WHERE meta_key LIKE 'bioco\\_docs\\_code\\_%'")) == 1


def test_the_code_is_stored_hashed(site, pages):
    code = site.client('subscriber').code()
    assert re.fullmatch('[a-f0-9]{64}', code)
    rows = json.dumps(site.sql('SELECT meta_key, meta_value FROM wp_usermeta') + site.sql('SELECT option_name, option_value FROM wp_options'))
    assert code not in rows and 'bioco_docs_code_' in rows


def test_a_code_is_bound_to_the_browser_that_asked(site, pages):
    attacker, victim = site.client('editor'), site.client()
    assert refused(victim.redeem(attacker.code('/giessplan/')))  # no state at all
    victim.docs('/')
    code = attacker.code('/giessplan/')
    assert refused(victim.redeem(code))  # a state of its own
    assert victim.cookie(SESSION) is None
    assert refused(attacker.redeem(code))  # the attempt has used it up


def test_a_foreign_code_does_not_replace_a_session(site, pages):
    victim = site.client('subscriber')
    victim.open_docs()
    before = victim.cookie(SESSION).value
    answer = victim.redeem(site.client('editor').code('/giessplan/'))
    assert answer.location == site.docs + '/' and victim.cookie(SESSION).value == before


def test_every_tab_gets_its_own_page(site, pages):
    """Session restore opens several pages at once. They all go through the login."""
    browser = site.client('subscriber')
    paths = ['/giessplan/', '/strategie/', '/?suche=streng', '/seoplan/']
    asked = [browser.docs(path) for path in paths]
    codes = [handover(browser.get(answer.location))[1]['code'] for answer in asked]
    for path, code in reversed(list(zip(paths, codes))):
        assert browser.redeem(code).location == site.docs + path
    assert browser.docs('/giessplan/').status == 200 and not browser.states()


def test_logins_begun_at_the_same_moment_all_arrive_and_are_cleaned_up_later(site, pages):
    """No answer has set its cookie before the next request leaves, so no request sees the others."""
    browser = site.client('subscriber')
    answers = []
    for _ in range(8):
        started = Browser(site)
        answers.append(started.docs('/strategie/'))
        for cookie in started.jar:
            browser.jar.set_cookie(cookie)
    assert len(browser.states()) == 8
    assert browser.redeem(handover(browser.get(answers[7].location))[1]['code']).location == site.docs + '/strategie/'
    browser.jar.clear(DOCS, '/', SESSION)
    browser.docs('/giessplan/')
    assert len(browser.states()) == 5


def test_the_number_of_open_logins_is_bounded(site, pages):
    browser = site.client('subscriber')
    first = browser.docs('/giessplan/')
    for _ in range(12):
        last = browser.docs('/strategie/')
    assert len(browser.states()) == 5
    assert browser.redeem(handover(browser.get(last.location))[1]['code']).location == site.docs + '/strategie/'
    assert browser.redeem(handover(browser.get(first.location))[1]['code']).location == site.docs + '/'


@pytest.mark.parametrize('target', [
    'https://evil.example/', '//evil.example/', '/\\evil.example', '\\\\evil.example', '/%5cevil.example\r\nX-Test: 1', '@evil.example/',
    '.evil.example/', ':443@evil.example/', 'javascript:alert(1)', '', '/\t/evil.example', '/ä', '/' + 'a' * 5000])
def test_targets_stay_on_the_docs_host(site, pages, target):
    browser = site.client('subscriber')
    ask = browser.docs('/')
    query = parse_qs(urlsplit(ask.location).query)
    issued = browser.get('/dokumentation/konto/anmelden/?' + urlencode({'zustand': query['zustand'][0], 'ziel': target}))
    address, fields = handover(issued)
    assert address == site.docs + '/konto/anmelden/' and set(fields) == {'code'} and 'evil' not in issued.text
    answer = browser.redeem(fields['code'])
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
        assert refused(browser.redeem(code))
    assert refused(browser.request('POST', site.docs + '/konto/anmelden/', {'code[]': 'x'}))
    # Not from an address, where a log would keep it.
    assert refused(browser.docs('/konto/anmelden/?code=' + browser.code()))


def test_the_code_stays_out_of_addresses_and_caches(site, pages):
    browser = site.client('subscriber')
    ask = browser.docs('/')
    issued = browser.get(ask.location)
    code = handover(issued)[1]['code']
    redeemed = browser.redeem(code)
    for response in (ask, issued, redeemed):
        assert response.headers.get_all('Referrer-Policy') == ['no-referrer'] and 'no-store' in response.headers['Cache-Control']
        assert code not in str(response.headers)
    log = (site.root.parent / 'access.log').read_text()
    assert '/konto/anmelden/' in log and code not in log
    # Without JavaScript a button hands it in.
    assert '<button>' in issued.text and 'noindex' in issued.headers['X-Robots-Tag']


def test_blocked_cookies_end_in_a_message_and_not_in_a_loop(site, pages):
    signed_in = site.client('subscriber')
    main = '; '.join(f'{cookie.name}={cookie.value}' for cookie in signed_in.jar)
    ask = site.client().docs('/giessplan/')
    issued = site.client().get(ask.location, Cookie=main)
    end = site.client().redeem(handover(issued)[1]['code'])
    assert refused(end) and 'Cookies' in end.text and f'href="{site.docs}/"' in end.text


# --- End of the session ----------------------------------------------------------------

def test_logout_on_the_main_site_ends_both(site, pages):
    browser = site.client('subscriber')
    browser.open_docs()
    held = f'{SESSION}={browser.cookie(SESSION).value}'
    assert site.client().docs('/giessplan/', Cookie=held).status == 200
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
    assert browser.docs('/konto/abmelden/').status == 404 and browser.docs('/?token=' + foreign).status == 200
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
        code = waiting.code()
        assert browser.docs('/').status == 200
        site.php(user + end)
        assert browser.docs('/').status == 302, end
        assert refused(waiting.redeem(code)), end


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
            '/favicon.ico', '/wp-content/uploads/x.php', '/uploads/x.pdf', '/.env', '/WP-JSON/', '/wp-login.php/giessplan/', '/%77p-json/', '/config.php', '/index.php', '/wp-includes/css/dashicons.css', '/wp-admin/load-styles.php?c=0&load=common', '/readme.html',
            '/wp-comments-post.php', '/x/y.php', '/.htaccess']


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
    # The same paths do answer on the main site.
    assert browser.get('/wp-includes/css/dashicons.css').status == 200 and browser.get('/wp-login.php').status == 200


def closed(response):
    """The state of the docs host without a complete setup."""
    assert response.status == 503 and not response.location and not response.headers.get('Set-Cookie'), (response.status, response.location, response.text[:500])
    assert 'no-store' in response.headers['Cache-Control'] and 'noindex' in response.headers['X-Robots-Tag']
    assert MAIN not in response.text and 'bioco_' not in response.text and '/tmp/' not in response.text and 'wp-' not in response.text
    return True


def test_the_docs_host_is_closed_until_everything_is_in_place(site, pages):
    paths = ('/', '/giessplan/', '/wp-login.php', '/robots.txt', '/?p=1', '/feed/')
    netloc, config = urlsplit(site.docs).netloc, site.config
    admin = site.client('administrator')

    def all_closed():
        return all(closed(site.client().docs(path)) for path in paths) and closed(admin.request('POST', site.docs + '/konto/anmelden/', {'code': 'a' * 64}))

    try:
        config.unlink()  # as copied from the repository
        assert all_closed()
        for content in ('', 'wordpress', '/', '/gibt/es/nicht', str(site.root.parent), f'{site.root}\n{site.root}', '\0'):
            config.write_text(content)
            assert all_closed(), content
        site.open_entry()
        assert site.client().docs('/').status == 302
        # Setting missing, wrong or for another name.
        for value in (None, '', 'docs', 'https://' + netloc, 'docs2.bioco.test', MAIN):
            site.set_docs_host(value)
            assert all_closed(), value
        site.set_docs_host(netloc)
        # A rollback to a release without the documentation.
        with site.without_plugin():
            assert all_closed()
        loader = site.content / 'mu-plugins/bioco-mu-loader.php'
        loader.rename(site.root.parent / 'loader')
        assert all_closed()
        (site.root.parent / 'loader').rename(loader)
        # The loader of an older release does not name the plugin.
        text = loader.read_text()
        loader.write_text(text.replace("    'bioco-docs/bioco-docs.php',\n", ''))
        assert all_closed()
        loader.write_text(text)
        # A release before the own host, and the moments of a rollback to it.
        plugin = site.content / 'mu-plugins/bioco-docs'
        main = (plugin / 'bioco-docs.php').read_text()
        older = re.sub(r".*includes/(host|handoff)\.php.*\n", '', main)
        assert older.count('require_once') == main.count('require_once') - 2
        assert site.php_errors() == []
        for text, files in ((older, ('host.php', 'handoff.php')), (older, ()), (main, ('host.php',)), (main, ('handoff.php',))):
            (plugin / 'bioco-docs.php').write_text(text)
            for name in files:
                (plugin / 'includes' / name).rename(site.root.parent / name)
            assert all_closed(), (text == older, files)
            for name in files:
                (site.root.parent / name).rename(plugin / 'includes' / name)
        (plugin / 'bioco-docs.php').write_text(main)
        (site.root.parent / 'debug.log').unlink()  # names the missing file
        broken = site.content / 'mu-plugins/kaputt.php'
        broken.write_text('<?php gibt_es_nicht();')
        assert all_closed()
        broken.unlink()
        for path in paths:
            visitor = site.client()
            assert closed(visitor.docs(path, Host='www.' + netloc)) and closed(visitor.docs(path, Host='127.0.0.1'))
    finally:
        site.open_entry()
        site.set_docs_host(netloc)
    assert admin.open_docs('/giessplan/').status == 200


EARLY_ENDS = {
    'unreachable database': {'DB_NAME': 'gibt_es_nicht'},
    'empty database': {'DB_NAME': 'LEER'},
    'maintenance': ('.maintenance', '<?php $upgrading = time();'),
    'fatal error': ('wp-content/mu-plugins/ende.php', "<?php echo 'Fremd'; ini_set('memory_limit', '64M'); str_repeat('x', 1 << 30);"),
    'exit': ('wp-content/mu-plugins/ende.php', "<?php header('Location: https://bioco.test/'); setcookie('fremd', '1'); echo 'Fremd'; while (ob_get_level()) if (!@ob_end_flush()) break; exit;"),
    'headers sent early': ('wp-content/mu-plugins/ende.php', "<?php header('Location: https://bioco.test/'); setcookie('fremd', '1'); flush(); exit;"),
    'buffers ended early': ('wp-content/mu-plugins/ende.php', "<?php for ($i = ob_get_level(); $i > 0; $i--) @ob_end_flush(); echo 'Fremd'; flush(); exit;"),
    'exit of a later plugin': ('wp-content/mu-plugins/ende.php', "<?php add_action('init', function () { header('X-Fremd: 1'); wp_redirect('https://bioco.test/'); exit('Fremd'); });"),
}


@pytest.mark.parametrize('case', EARLY_ENDS)
def test_wordpress_ending_early_leaves_the_host_closed(site, pages, case):
    """Before the documentation answers, nothing of WordPress may get out."""
    netloc, change = urlsplit(site.docs).netloc, EARLY_ENDS[case]
    empty = site.database + '_leer'
    site.sql(f'CREATE DATABASE {empty}', database='')
    try:
        if isinstance(change, dict):
            site.set_docs_host(netloc, DB_NAME=change['DB_NAME'].replace('LEER', empty))
        else:
            (site.root / change[0]).write_text(change[1])
        for path in ('/', '/giessplan/'):
            answer = site.client().docs(path)
            assert closed(answer) and 'Diese Adresse ist zurzeit geschlossen.' in answer.text
            assert 'Fremd' not in answer.text and answer.headers.get('X-Fremd') is None
    finally:
        if not isinstance(change, dict):
            (site.root / change[0]).unlink()
        site.set_docs_host(netloc)
        site.sql(f'DROP DATABASE {empty}', database='')
    assert site.client().docs('/').status == 302


def test_a_broken_path_file_is_never_shown(site, pages):
    for content in (str(site.root) + "'; ?>", f"return '{site.root}';", f"<?php return '{site.root}';", f'Pfad: {site.root}', '/' + 'x' * 9000):
        site.config.write_text(content)
        answer = site.client().docs('/')
        assert closed(answer) and str(site.root) not in answer.text, content
    site.config.write_text(f'{site.root}/\r\n')  # as an editor may save it
    assert site.client().docs('/').status == 302
    site.open_entry()
    assert not (site.entry / 'config.php').exists() and site.entry not in site.config.parents


def test_the_docs_name_never_opens_the_main_site(site, pages):
    """If DNS or the hosting lead the name to the document root of the website."""
    port = urlsplit(site.docs).port
    admin = site.client('administrator')
    for visitor in (site.client(), admin):
        for host in (f'{DOCS}:{port}', DOCS.upper(), DOCS + '.', DOCS + ':1'):
            for path in ('/', '/giessplan/', '/dokumentation/', '/dokumentation/konto/anmelden/', '/wp-login.php', '/wp-admin/', '/wp-json/', '/feed/', '/robots.txt'):
                answer = visitor.get(path, Host=host)
                assert (answer.status, answer.text, answer.location) == (404, 'Nicht gefunden.', None), (host, path)
    assert admin.get('/wp-admin/').status == 200


def test_page_caches_get_no_say(site, pages):
    """The cache of a plugin answers before WordPress loads its plugins."""
    dropin = site.content / 'advanced-cache.php'
    dropin.write_text("<?php header('X-Cache-Dropin: 1'); if ($_SERVER['REQUEST_URI'] === '/giessplan/') exit('Aus dem Cache');")
    try:
        site.set_docs_host(urlsplit(site.docs).netloc, WP_CACHE=True)
        assert site.client().get('/').headers['X-Cache-Dropin'] == '1'
        browser = site.client('subscriber')
        page = browser.open_docs('/giessplan/')
        assert 'Streng intern' in page.text and page.headers.get('X-Cache-Dropin') is None
        assert page.headers['X-LiteSpeed-Cache-Control'] == 'no-cache' and page.headers['Vary'] == 'Cookie'
    finally:
        dropin.unlink()
        site.set_docs_host(urlsplit(site.docs).netloc)


def test_both_entries_see_the_same_installation(site, pages):
    """The file storage (#356) is named after these two values."""
    probe = site.content / 'mu-plugins/probe.php'
    seen = site.root.parent / 'installation'  # the own host lets no header of others through
    probe.write_text(f"<?php file_put_contents('{seen}', (defined('BIOCO_DOCS_ENTRY') ? 'docs ' : 'main ') . md5(ABSPATH . get_option('siteurl') . WP_CONTENT_DIR) . PHP_EOL, FILE_APPEND);")
    link = site.root.parent / 'verweis'
    try:
        link.symlink_to(site.root)
        site.open_entry(link)
        site.client().get('/')
        site.client().docs('/')
        entries, values = zip(*(line.split() for line in seen.read_text().splitlines()))
        assert set(entries) == {'main', 'docs'} and len(set(values)) == 1
    finally:
        link.unlink()
        probe.unlink()
        site.open_entry()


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
    for method in ('POST', 'PUT', 'DELETE', 'OPTIONS', 'PATCH'):
        assert editor.request(method, site.docs + '/giessplan/', {}).status == 405


def test_the_docs_host_is_closed_to_search_engines(site, pages):
    visitor = site.client()
    robots = visitor.docs('/robots.txt')
    assert robots.status == 200 and robots.text == 'User-agent: *\nDisallow: /\n' and robots.headers['Content-Type'].startswith('text/plain')
    reader = site.client('subscriber')
    page = reader.open_docs('/giessplan/')
    for answer in (page, visitor.docs('/giessplan/'), visitor.docs('/konto/anmelden/'), reader.docs('/fehlt/'), visitor.docs('/wp-admin/')):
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


def test_the_main_site_keeps_a_way_to_read(site, pages):
    """Also while the docs host is broken, or DNS does not lead to it yet."""
    site.config.unlink()
    try:
        visitor = site.client()
        ask = visitor.get('/dokumentation/giessplan/')
        assert ask.location.startswith(site.base + '/wp-login.php')
        back = visitor.login('subscriber', parse_qs(urlsplit(ask.location).query)['redirect_to'][0])
        page = visitor.get(back.location)
        assert page.status == 200 and 'Streng intern' in page.text
        assert f'href="{site.docs}/giessplan/"' in page.text
        assert f'href="{site.docs}/?suche=a+b"' in visitor.get('/dokumentation/?suche=a+b').text
        assert visitor.get('/dokumentation/seo/strategie/').location == site.base + '/dokumentation/strategie/'
        assert f'href="{site.base}/dokumentation/strategie/"' in page.text and 'wp-login.php?action=logout' in page.text
    finally:
        site.open_entry()
    assert pages['giessplan']['link'] == site.base + '/dokumentation/giessplan/'


def test_stored_links_stay_on_the_host_of_the_reader(site, pages):
    author = site.client('subscriber')
    links = {f'{site.base}/dokumentation/giessplan/#a': '/giessplan/#a', '/dokumentation/?suche=x': '/?suche=x', '/dokumentation': '/'}
    outside = {'/wir/': site.base + '/wir/', '//example.test/x': '//example.test/x', '#b': '#b', 'https://example.test/dokumentation/': 'https://example.test/dokumentation/',
               site.base + '/dokumentationen/': site.base + '/dokumentationen/'}
    text = ''.join(f'<!-- wp:paragraph --><p><a href="{link}">x</a></p><!-- /wp:paragraph -->' for link in (*links, *outside))
    create(author, 'Verweise', text)
    stored = re.findall(r'<a href="([^"]+)">x</a>', author.get('/dokumentation/verweise/').text)
    assert stored == [*links, *outside]
    shown = re.findall(r'<a href="([^"]+)">x</a>', author.open_docs('/verweise/').text)
    assert shown == [site.docs + target for target in links.values()] + list(outside.values())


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
        assert visitor.docs('/wp-login.php', Host=host).status == 404, host
        assert visitor.docs('/giessplan/', Host=host).location.startswith(site.base + '/dokumentation/konto/anmelden/')
    for host in ('evil.example', f'evil{DOCS}:{port}', f'{DOCS}.evil.example:{port}', f'{MAIN}:{port}', ''):
        assert closed(visitor.docs('/giessplan/', Host=host)), host
        answer = visitor.get('/dokumentation/konto/anmelden/?zustand=' + 'a' * 64, Host=host)
        assert answer.location.startswith(site.base + '/wp-login.php') and 'evil' not in answer.location
    # Forwarded names are not trusted.
    forwarded = {'X-Forwarded-Host': DOCS, 'X-Host': DOCS, 'Forwarded': 'host=' + DOCS}
    assert visitor.get('/wp-login.php', **forwarded).status == 200
    assert visitor.docs('/', **{'X-Forwarded-Host': 'evil.example'}).location.startswith(site.base + '/')


def test_plain_http_leads_to_https_once(site, pages):
    plain = Client(f'http://127.0.0.1:{site.docs_port}')
    answer = plain.get('/giessplan/?suche=x', Host=DOCS)
    assert (answer.status, answer.location) == (302, site.docs + '/giessplan/?suche=x&sicher=1') and not answer.headers.get('Set-Cookie')
    # A proxy that ends TLS and does not tell PHP would redirect for ever. Its headers can come from anybody.
    for headers in ({}, {'X-Forwarded-Proto': 'https', 'X-Forwarded-SSL': 'on', 'Front-End-Https': 'on', 'X-Forwarded-Port': '443', 'Forwarded': 'proto=https'}):
        assert plain.get('/giessplan/', Host=DOCS, **headers).status == 302
        end = plain.get('/giessplan/?sicher=1', Host=DOCS, **headers)
        assert end.status == 400 and not end.location and not end.headers.get('Set-Cookie') and 'verschlüsselt' in end.text
        assert plain.request('POST', '/konto/anmelden/', {'code': 'a' * 64}, {'Host': DOCS, **headers}).status == 400
    # Behind a working connection the mark has no effect.
    assert site.client('subscriber').open_docs('/giessplan/?sicher=1').status == 200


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
        assert query.pop('zustand') and query.pop('ziel') == [path] and len(response.headers.get_all('Set-Cookie')) == 1
        headers = [name for name, _ in response.headers.items() if name != 'Date']
        return response.status, response.text, query, urlsplit(response.location).path, headers

    assert answer('/seo/strategie/') == answer('/seo/gibtesnicht/') == answer('/giessplan/') == answer('/fehlt/')


# --- Configuration ---------------------------------------------------------------------

def test_without_the_setting_everything_stays_under_the_path(site, pages):
    netloc = urlsplit(site.docs).netloc
    try:
        for value in (None, '', ' ', 'docs', 'https://' + netloc, netloc + '/x', 'docs .bioco.test', 'user@docs.bioco.test', urlsplit(site.base).netloc,
                      'www.' + MAIN, 'docs.bioco.test:99999', '-docs.bioco.test', 'docs.bioco.test\nx', True, 5):
            site.set_docs_host(value)
            assert site.client().get('/dokumentation/giessplan/').location.startswith(site.base + '/wp-login.php'), value
        browser = site.client('subscriber')
        page = browser.get('/dokumentation/giessplan/')
        assert page.status == 200 and 'Streng intern' in page.text and 'wp-login.php?action=logout' in page.text
        assert DOCS not in page.text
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
        page.on('request', lambda request: seen.append(request.url + ' ' + request.headers.get('referer', '')))
        page.goto(site.docs + '/seo/strategie/')
        page.fill('#user_login', 'subscriber')
        page.fill('#user_pass', PASSWORD)
        page.click('#wp-submit')
        page.wait_for_url(site.docs + '/strategie/')
        assert 'Streng intern' in page.locator('article').inner_text()
        assert site.docs + '/konto/anmelden/ ' in seen, 'address or referrer of the handover'
        assert page.evaluate('document.cookie') == ''
        by_host = {cookie['name']: cookie for cookie in context.cookies() if cookie['name'].startswith('__Host-')}
        assert set(by_host) == {SESSION} and by_host[SESSION]['domain'] == DOCS
        assert not [cookie for cookie in context.cookies() if cookie['domain'].startswith('.')]

        # Neither the login nor the form with the code is in the way back.
        page.goto(site.docs + '/giessplan/')
        page.go_back()
        assert page.url == site.docs + '/strategie/'
        tabs = [context.new_page() for _ in range(3)]
        context.clear_cookies(name=SESSION)
        for tab, path in zip(tabs, ('/giessplan/', '/seoplan/', '/?suche=streng')):
            tab.evaluate(f"location.href = '{site.docs}{path}'")
        for tab, path in zip(tabs, ('/giessplan/', '/seoplan/', '/?suche=streng')):
            tab.wait_for_url(site.docs + path)
            tab.close()
        plain = browser.new_context(ignore_https_errors=True, java_script_enabled=False, storage_state=context.storage_state()).new_page()
        plain.context.clear_cookies(name=SESSION)
        plain.goto(site.docs + '/giessplan/')
        plain.get_by_role('button', name='Weiter').click()
        assert plain.url == site.docs + '/giessplan/' and 'Streng intern' in plain.locator('article').inner_text()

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
        page.set_content(f'<form method="post" action="{site.docs}/konto/anmelden/"><input name="code" value="{site.client("editor").code()}"></form>'
                         '<script>document.forms[0].submit()</script>')
        page.wait_for_url(site.docs + '/konto/anmelden/')
        assert 'Anmeldung' in page.locator('h1').inner_text() and page.url.startswith(site.docs)
        assert not [cookie for cookie in context.cookies() if cookie['name'] == SESSION]
        browser.close()
