"""Which environment is this, and who sees the badge (#340).

Seams: `bioco_environment()` for the decision, the registered WordPress hooks for
the output and the badge script in Chromium. See tests/README.md.
"""
import colorsys
import json
import shutil
import subprocess
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).parents[1]
PLUGINS = ROOT / "wordpress/web/app/mu-plugins"
CORE = PLUGINS / "bioco-core"


def php(code, scenario):
    result = subprocess.run(["php", "-r", code, json.dumps(scenario)], cwd=ROOT, capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
    return json.loads(result.stdout)


def environment(type_, home, **addresses):
    return php(r'''
    define('ABSPATH', __DIR__); $scenario = json_decode($argv[1], true);
    function wp_get_environment_type() { return $GLOBALS['scenario']['type']; }
    function home_url($path) { return $GLOBALS['scenario']['home'] . $path; }
    function get_option($name) { return $GLOBALS['scenario'][$name === 'home' ? 'option' : $name]; }
    if ($scenario['constant']) define('WP_HOME', $scenario['constant']);
    if ($scenario['request']) $_SERVER['HTTP_HOST'] = $scenario['request'];
    require 'wordpress/web/app/mu-plugins/bioco-core/includes/environment.php';
    echo json_encode([bioco_environment(), bioco_environment_is_declared_staging(), bioco_environment_is_declared_production()]);
    ''', dict(type=type_, home=home, option=home, siteurl=home, constant="", request="") | addresses)


@pytest.mark.parametrize("type_,home,expected", [
    ("production", "https://bioco.ch", "production"),
    ("production", "https://BIOCO.ch", "production"),
    ("staging", "https://staging.bioco.ch", "staging"),
    ("local", "http://localhost:8080", "other"),
    ("development", "https://bioco.test", "other"),
    # Type and host contradict each other.
    ("production", "https://staging.bioco.ch", "unclear"),
    ("staging", "https://bioco.ch", "unclear"),
    ("local", "https://bioco.ch", "unclear"),
    ("development", "https://staging.bioco.ch", "unclear"),
    # WordPress says "production" when nothing is configured.
    ("production", "http://localhost:8080", "unclear"),
    ("production", "https://www.bioco.ch", "unclear"),
    ("production", "https://bioco.ch.example.test", "unclear"),
    ("staging", "https://example.test", "unclear"),
    ("production", "", "unclear"),
])
def test_type_and_host_together_decide_the_environment(type_, home, expected):
    assert environment(type_, home)[0] == expected


@pytest.mark.parametrize("address", [
    dict(request="staging.bioco.ch"), dict(request="staging.bioco.ch:443"), dict(request="://"),
    dict(option="https://staging.bioco.ch"), dict(siteurl="https://staging.bioco.ch"),
    dict(constant="https://staging.bioco.ch"),
], ids=lambda address: "-".join(address))
def test_one_other_hostname_is_enough_to_deny_live(address):
    """A filter on home_url() must not turn staging into LIVE. Matomo keeps its own condition."""
    assert environment("production", "https://bioco.ch", **address) == ["unclear", False, True]


@pytest.mark.parametrize("type_,home,request_host,expected", [
    ("production", "https://bioco.ch", "bioco.ch", "production"),
    ("production", "https://bioco.ch", "BIOCO.ch:443", "production"),
    ("staging", "https://staging.bioco.ch", "staging.bioco.ch", "staging"),
    ("staging", "https://staging.bioco.ch", "bioco.ch", "unclear"),
    ("local", "http://localhost:8080", "127.0.0.1:8080", "other"),
    ("local", "http://localhost:8080", "bioco.ch", "unclear"),
])
def test_request_host_must_agree(type_, home, request_host, expected):
    assert environment(type_, home, request=request_host)[0] == expected


@pytest.mark.parametrize("type_,home,expected", [
    ("staging", "https://staging.bioco.ch", True),
    ("staging", "https://bioco.ch", True),
    ("staging", "http://localhost", True),
    ("production", "https://staging.bioco.ch", False),
    ("local", "https://staging.bioco.ch", False),
])
def test_staging_release_steps_follow_the_declared_type_alone(type_, home, expected):
    assert environment(type_, home)[1] is expected


@pytest.mark.parametrize("type_,module,allowed", [
    ("staging", True, True), ("production", True, False), ("local", True, False), ("development", True, False),
    ("staging", False, False)])
def test_editor_routing_guard_runs_only_on_declared_staging(type_, module, allowed):
    outcome = php(r'''
    define('ABSPATH', __DIR__); $scenario = json_decode($argv[1], true); $installed = false; $messages = [];
    function wp_get_environment_type() { return $GLOBALS['scenario']['type']; }
    function wp_json_encode($value) { return json_encode($value); }
    function bioco_import_install_editor_guard(...$args) { $GLOBALS['installed'] = true; return []; }
    class WP_CLI {
        static function success($text) { $GLOBALS['messages'][] = 'ok'; }
        static function error($text) { $GLOBALS['messages'][] = $text; }
    }
    if ($scenario['module']) require 'wordpress/web/app/mu-plugins/bioco-core/includes/environment.php';
    require 'wordpress/web/app/mu-plugins/bioco-import/includes/cli.php';
    (new Bioco_Import_CLI_Command())->editor_routing_guard([], ['backup' => '/private/backup']);
    echo json_encode(compact('installed', 'messages'));
    ''', dict(type=type_, module=module))
    assert outcome == dict(installed=allowed, messages=[
        "ok" if allowed else "Editor routing guard is a staging release step."])


# --- Incomplete deploy: wp-admin stays reachable ----------------------------

@pytest.mark.parametrize("missing", [["bioco-core/includes/environment.php"], ["bioco-core"], ["bioco-core", "bioco-import"]],
                         ids=["module", "core", "core-and-import"])
def test_missing_module_is_reported_in_wp_admin_and_production_features_stay_off(tmp_path, missing):
    result = load_plugins(tmp_path, missing)
    assert "bioco-core/includes/environment.php" in result["notices"]
    assert result["turnstile"]["configured"] is False and result["turnstile"]["secret"] == ""
    assert result["scripts"] == [] and result["badge"] == result["dashboard"] == 0


def test_missing_badge_file_is_reported_and_leaves_the_environment_module_working(tmp_path):
    result = load_plugins(tmp_path, ["bioco-core/includes/environment-badge.php"])
    assert "bioco-core/includes/environment-badge.php" in result["notices"]
    assert "environment.php" not in result["notices"]
    assert result["badge"] == result["dashboard"] == 0 and result["turnstile"]["configured"] is True


def test_missing_dashboard_file_is_reported_and_leaves_the_badge_working(tmp_path):
    result = load_plugins(tmp_path, ["bioco-core/includes/environment-dashboard.php"])
    assert "bioco-core/includes/environment-dashboard.php" in result["notices"]
    assert (result["badge"], result["dashboard"]) == (1, 0)


def test_complete_deploy_reports_nothing_and_registers_the_badge_once(tmp_path):
    result = load_plugins(tmp_path, [])
    assert (result["notices"], result["badge"], result["dashboard"]) == ("", 1, 1)
    assert result["assets"] == BADGE_ASSETS


def test_badge_does_not_need_the_main_file_of_bioco_core(tmp_path):
    """The loader loads the badge before bioco-core.php. Login and wp-admin run without it."""
    result = load_plugins(tmp_path, ["bioco-core/bioco-core.php"])
    assert "bioco-core/bioco-core.php" in result["notices"] and result["badge"] == 1
    assert result["assets"] == BADGE_ASSETS and "LIVE" in result["login"]


CORE_URL = "https://bioco.ch/mu-plugins/bioco-core/assets/"
BADGE_ASSETS = {
    "login_enqueue_scripts": [[CORE_URL + "bioco-environment.css", True]],
    "admin_enqueue_scripts": [[CORE_URL + "bioco-environment.css", True], [CORE_URL + "bioco-environment.js", True]],
}


def load_plugins(tmp_path, missing):
    """Load the deployed tree through the real loader, without the missing files."""
    installed = tmp_path / "mu-plugins"
    shutil.copytree(PLUGINS, installed)
    shutil.copy(ROOT / "wordpress/deploy/bioco-mu-loader.php", installed)
    for name in missing:
        path = installed / name
        shutil.rmtree(path) if path.is_dir() else path.unlink()
    return php(r'''
    define('ABSPATH', '/'); $scenario = json_decode($argv[1], true); $hooks = $scripts = [];
    putenv('BIOCO_MATOMO_URL=https://matomo.example.test'); putenv('BIOCO_MATOMO_SITE_ID=1');
    putenv('NEXT_PUBLIC_TURNSTILE_SITE_KEY'); putenv('TURNSTILE_SECRET_KEY');
    function add_action($hook, $callback) { $GLOBALS['hooks'][$hook][] = $callback; }
    function add_filter() {} function current_user_can() { return true; } function __($text) { return $text; }
    function get_option($name, $default = false) { return $default; }
    function esc_html($text) { return htmlspecialchars($text, ENT_QUOTES); }
    function wp_get_environment_type() { return $GLOBALS['type']; }
    function home_url($path = '') { return 'https://bioco.ch' . $path; }
    function wp_enqueue_script($handle, $url = '', $dependencies = [], $version = '') { $GLOBALS['scripts'][] = $handle; $GLOBALS['urls'][] = [$url, ctype_digit($version)]; }
    function wp_enqueue_style(...$args) { wp_enqueue_script(...$args); }
    function wp_add_inline_script() {} function wp_json_encode(...$args) { return json_encode(...$args); }
    function is_user_logged_in() { return true; } function is_admin() { return true; } function get_current_screen() { return null; }
    function esc_attr($text) { return esc_html($text); } function esc_url($url) { return $url; }
    function plugin_dir_url($file) { return 'https://bioco.ch' . substr(dirname($file), strlen(dirname($GLOBALS['scenario']['loader'], 2))) . '/'; }
    $type = 'staging';
    require $scenario['loader'];
    ob_start(); foreach ($hooks['admin_notices'] as $callback) $callback(); $notices = ob_get_clean();
    $turnstile = bioco_forms_turnstile_config();
    $type = 'production'; if (function_exists('bioco_core_enqueue_matomo')) bioco_core_enqueue_matomo();
    $matomo = $scripts; $assets = [];
    $run = function ($hook) {
        $GLOBALS['urls'] = []; ob_start();
        foreach ($GLOBALS['hooks'][$hook] ?? [] as $callback) if (is_string($callback) && str_starts_with($callback, 'bioco_environment')) $callback();
        return ob_get_clean();
    };
    foreach (['login_enqueue_scripts', 'admin_enqueue_scripts'] as $hook) { $run($hook); $assets[$hook] = $urls; }
    $login = $run('login_header'); $scripts = $matomo;
    echo json_encode(compact('notices', 'turnstile', 'scripts', 'assets', 'login') + ['badge' => count($hooks['admin_bar_menu'] ?? []), 'dashboard' => count($hooks['wp_dashboard_setup'] ?? [])]);
    ''', dict(loader=str(installed / "bioco-mu-loader.php")))


# --- Output through the registered WordPress hooks --------------------------

HOOKS = r'''
define('ABSPATH', __DIR__); $scenario = json_decode($argv[1], true); $hooks = $styles = $scripts = $inline = [];
$_GET = $scenario['query']; $_SERVER['REQUEST_URI'] = $scenario['request'];
function add_action($hook, $callback, $priority = 10, $args = 1) { $GLOBALS['hooks'][$hook][] = $callback; }
function run_hook($hook, ...$args) { ob_start(); foreach ($GLOBALS['hooks'][$hook] ?? [] as $callback) $callback(...$args); return ob_get_clean(); }
function wp_get_environment_type() { return $GLOBALS['scenario']['type']; }
function get_option($name) { return $GLOBALS['scenario']['home']; }
function admin_url($path) { return $GLOBALS['scenario']['home'] . '/wp-admin/' . $path; }
function add_query_arg($args, $url) { return $url . '?' . implode('&', array_map(fn($k, $v) => "$k=$v", array_keys($args), $args)); }
function wp_create_nonce($action) { return hash('crc32b', $action); }
function wp_verify_nonce($nonce, $action) { return $nonce === wp_create_nonce($action); }
function wp_unslash($value) { return stripslashes($value); }
function nocache_headers() {}
function wp_remote_head($url, $args) { $GLOBALS['asked'][] = [$url, $args]; return $GLOBALS['scenario']['answer']; }
function wp_remote_retrieve_response_code($response) { return $response; }
final class Redirected extends Exception {}
function wp_redirect($url) { $GLOBALS['redirect'] = $url; throw new Redirected(); }
function home_url($path = '') { return $GLOBALS['scenario']['home'] . $path; }
function is_user_logged_in() { return $GLOBALS['scenario']['logged_in']; }
function current_user_can($capability) { return $GLOBALS['scenario']['editor']; }
function is_admin() { return $GLOBALS['scenario']['screen'] !== null; }
function is_admin_bar_showing() { return $GLOBALS['scenario']['bar']; }
function get_current_screen() { return (object) ['base' => $GLOBALS['scenario']['screen']]; }
function is_singular() { return $GLOBALS['scenario']['view'] === 'singular'; }
function is_404() { return $GLOBALS['scenario']['view'] === '404'; }
function is_search() { return $GLOBALS['scenario']['view'] === 'search'; }
function get_post() { return (object) ['ID' => 7]; }
function get_queried_object_id() { return 7; }
function is_post_publicly_viewable($post) { return $GLOBALS['scenario']['public']; }
function get_permalink($post) { return $GLOBALS['scenario']['permalink']; }
function esc_html($text) { return htmlspecialchars($text, ENT_QUOTES); }
function esc_attr($text) { return htmlspecialchars($text, ENT_QUOTES); }
function esc_url($url) { return htmlspecialchars($url, ENT_QUOTES); }
function esc_url_raw($url) { return $url; }
function wp_json_encode(...$args) { return json_encode(...$args); }
function plugin_dir_url($file) { return 'https://example.test/bioco-core/'; }
function wp_enqueue_style($handle) { $GLOBALS['styles'][] = $handle; }
function wp_enqueue_script($handle) { $GLOBALS['scripts'][] = $handle; }
function wp_add_inline_script($handle, $code, $position) { $GLOBALS['inline'][] = $code; }
final class WP_Admin_Bar { public array $nodes = []; public function add_node($node) { $this->nodes[] = $node; } }
require 'wordpress/web/app/mu-plugins/bioco-core/includes/environment.php';
require 'wordpress/web/app/mu-plugins/bioco-core/includes/environment-badge.php';
if ($scenario['click']) {
    $asked = []; $redirect = '';
    try { run_hook('admin_post_bioco_environment_live'); } catch (Redirected $done) {}
    exit(json_encode(compact('asked', 'redirect')));
}
$login = $front = '';
if ($scenario['login']) $login = run_hook('login_enqueue_scripts') . run_hook('login_header');
else {
    $front = run_hook(is_admin() ? 'admin_enqueue_scripts' : 'wp_enqueue_scripts');
    foreach (['wp_head', 'wp_body_open', 'wp_footer'] as $hook) $front .= run_hook($hook);
}
$bar = new WP_Admin_Bar();
if (!$scenario['login']) run_hook('admin_bar_menu', $bar);
echo json_encode(['login' => $login, 'front' => $front, 'nodes' => $bar->nodes] + compact('styles', 'scripts', 'inline'));
'''
STAGING = dict(type="staging", home="https://staging.bioco.ch")
LIVE = dict(type="production", home="https://bioco.ch")
CONTRADICTION = dict(type="production", home="https://staging.bioco.ch")
LOCAL = dict(type="local", home="http://localhost:8080")


def request(site, **changes):
    scenario = dict(logged_in=True, editor=True, bar=True, screen=None, view="singular", public=True, query={},
                    request="/abos/", permalink=site["home"] + "/abos/", login=False, click=False, answer=200)
    return php(HOOKS, scenario | site | changes)


def shown(result):
    """All text and links that this request hands to the browser."""
    return result["login"] + result["front"] + json.dumps([result["nodes"], result["inline"]], ensure_ascii=False)


@pytest.mark.parametrize("site,label,hint", [
    (STAGING, "STAGING", "Inhalte werden nicht auf bioco.ch übernommen."),
    (LIVE, "LIVE", "Änderungen sind sofort öffentlich."),
    (CONTRADICTION, "UMGEBUNG UNKLAR", "Umgebungstyp und Adresse passen nicht zusammen."),
    (LOCAL, "ENTWICKLUNG", "Weder staging.bioco.ch noch bioco.ch."),
], ids=["staging", "live", "unclear", "local"])
@pytest.mark.parametrize("place", ["login", "wp-admin", "frontend"])
def test_every_place_names_the_environment_and_its_consequence(site, label, hint, place):
    result = request(site, **dict(login=dict(login=True, logged_in=False), frontend={}).get(place, dict(screen="dashboard")))
    output = result["login"] if place == "login" else json.dumps(result["nodes"], ensure_ascii=False)
    assert label in output and (hint in output or place == "login" and site is STAGING)
    for other in {"STAGING", "LIVE", "UMGEBUNG UNKLAR", "ENTWICKLUNG"} - {label}:
        assert other not in output
    assert result["styles"] == ["bioco-environment"]


NOTICE = ("Inhalte auf Staging sind Testinhalte. Sie gelangen nie auf bioco.ch und können durch eine Kopie von "
          "bioco.ch überschrieben werden. Neue Seiten und grössere Änderungen als Entwurf auf bioco.ch vorbereiten.")


def test_staging_explains_itself_on_the_login_page_and_in_the_opened_menu_but_not_in_the_badge():
    assert NOTICE in request(STAGING, login=True, logged_in=False)["login"]
    result = request(STAGING)
    top, *menu = result["nodes"]
    assert NOTICE in [node["title"] for node in menu]
    assert "Testinhalte" not in top["title"] and "Testinhalte" not in result["inline"][0]
    assert "Testinhalte" not in shown(request(LIVE)) + shown(request(LIVE, login=True, logged_in=False))


@pytest.mark.parametrize("site", [STAGING, LIVE, CONTRADICTION, LOCAL])
@pytest.mark.parametrize("query", [{}, {"et_fb": "1"}])
def test_anonymous_visitors_get_nothing_outside_the_login_page(site, query):
    # bar=True: a plugin may force the admin bar on for everyone.
    result = request(site, logged_in=False, editor=False, bar=True, query=query)
    assert result == dict(login="", front="", nodes=[], styles=[], scripts=[], inline=[])


def test_members_without_admin_bar_get_nothing():
    assert request(STAGING, editor=False, bar=False, query={"et_fb": "1"})["scripts"] == []


def test_builder_gets_the_badge_even_if_the_admin_bar_is_off():
    result = request(STAGING, bar=False, query={"et_fb": "1"})
    assert result["scripts"] == ["bioco-environment"] and "STAGING" in result["inline"][0]
    # Only the script may add it: printed markup could end up beside the edited page twice.
    assert result["front"] == ""


@pytest.mark.parametrize("changes,url", [
    (dict(), "https://bioco.ch/abos/"),
    (dict(permalink="https://staging.bioco.ch/"), "https://bioco.ch/"),
    (dict(screen="post"), "https://bioco.ch/abos/"),
    (dict(query={"et_fb": "1"}, request="/abos/?et_fb=1"), "https://bioco.ch/abos/"),
    (dict(view="archive", request="/events/?token=geheim"), "https://bioco.ch/events/"),
    (dict(view="archive", request="//example.test/x"), "https://bioco.ch/"),
    # No such page on bioco.ch: home page.
    (dict(public=False), "https://bioco.ch/"),
    (dict(screen="post", public=False), "https://bioco.ch/"),
    (dict(screen="dashboard"), "https://bioco.ch/"),
    (dict(view="404", request="/fehlt/"), "https://bioco.ch/"),
    (dict(view="search", request="/suche/"), "https://bioco.ch/"),
    (dict(login=True, logged_in=False, request="/wp-login.php"), "https://bioco.ch/"),
])
def test_staging_links_to_the_same_page_or_the_home_page(changes, url):
    result = request(STAGING, **changes)
    assert "geheim" not in shown(result)
    if changes.get("login"):
        assert f'href="{url}"' in result["login"]
        return
    [link] = links(result)
    assert json.loads(result["inline"][0].split("=", 1)[1].rstrip(";"))["url"] == link
    if url == "https://bioco.ch/":
        assert link == url
        return
    # Another page is only looked up on click.
    assert link.startswith("https://staging.bioco.ch/wp-admin/admin-post.php?")
    assert "https://bioco.ch" + parse_qs(urlsplit(link).query)["path"][0] == url


def links(result):
    return [node["href"] for node in result["nodes"] if node.get("href", "#") != "#"]


def click(site=STAGING, permalink="/abos/", change=None, **changes):
    """Follow the link that the badge offers, with the query changed on the way."""
    [link] = links(request(STAGING, permalink=STAGING["home"] + permalink))
    query = {name: values[0] for name, values in parse_qs(urlsplit(link).query).items()} | (change or {})
    return request(site, click=True, query=query, **changes)


def test_click_opens_the_same_page_if_bioco_ch_has_it():
    result = click(permalink="/%c3%bcber-uns/")
    assert result["redirect"] == "https://bioco.ch/%c3%bcber-uns/"
    [[url, options]] = result["asked"]
    assert url == result["redirect"] and options["redirection"] == 0 and 0 < options["timeout"] <= 5


@pytest.mark.parametrize("answer", [404, 301, 500, ""], ids=["missing", "moved", "error", "timeout"])
def test_click_opens_the_home_page_if_bioco_ch_does_not_have_the_page(answer):
    assert click(answer=answer)["redirect"] == "https://bioco.ch/"


@pytest.mark.parametrize("changes", [
    dict(change={"_wpnonce": "falsch"}), dict(change={"_wpnonce": ""}), dict(change={"path": "/anders/"}),
    dict(change={"path": "https://example.test/"}), dict(logged_in=False), dict(site=LIVE), dict(site=CONTRADICTION),
], ids=["nonce", "no-nonce", "path", "url", "anonymous", "live", "unclear"])
def test_foreign_click_goes_home_without_asking_bioco_ch(changes):
    assert click(**changes) == dict(asked=[], redirect="https://bioco.ch/")


@pytest.mark.parametrize("path", ["//example.test/", "/\\example.test/", "@example.test/", ".example.test/", "/a\r\nX: y", "/a?b=c", ""])
def test_signed_link_still_cannot_leave_bioco_ch(path):
    nonce = php("echo json_encode(hash('crc32b', 'bioco_environment_live' . json_decode($argv[1])));", path)
    # WordPress adds slashes to request data.
    result = request(STAGING, click=True, query={"path": path.replace("\\", "\\\\"), "_wpnonce": nonce})
    assert result == dict(asked=[], redirect="https://bioco.ch/")


def test_menu_can_announce_that_it_is_open():
    """WordPress updates aria-expanded on the first link of the item only."""
    top = request(STAGING)["nodes"][0]
    assert top["href"] == "#" and top["meta"]["onclick"] == "return false;"


@pytest.mark.parametrize("site", [LIVE, CONTRADICTION, LOCAL])
def test_only_staging_links_to_bioco_ch(site):
    assert links(request(site)) == []
    assert "href" not in request(site, login=True, logged_in=False)["login"]


def test_output_reveals_no_configuration_and_cannot_break_out_of_the_script():
    result = request(dict(type="production", home="https://intern.example.test"), request="/</script>")
    assert "intern.example.test" not in shown(result) and "</script>" not in shown(result)


# --- Script and stylesheet in Chromium -------------------------------------

BAR = '<div id="wpadminbar"><ul><li id="wp-admin-bar-bioco-environment" class="bioco-environment--staging"><div class="ab-item"><strong>STAGING</strong></div></li></ul></div>'


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as playwright:
        chromium = playwright.chromium.launch()
        yield chromium
        chromium.close()


def open_page(browser, address, documents, width=1440):
    """Serve documents by URL. Each one gets the real stylesheet, inline data and script."""
    data = request(STAGING, query={"et_fb": "1"})["inline"][0]
    tail = f"<script>{data}</script><script>{(CORE / 'assets/bioco-environment.js').read_text()}</script>"
    head = f"<!doctype html><meta name=viewport content='width=device-width'><style>{(CORE / 'assets/bioco-environment.css').read_text()}</style>"

    def answer(route):
        body = documents.get(route.request.url.removeprefix("https://staging.bioco.ch"))
        route.fulfill(content_type="text/html; charset=utf-8", body=head + (body or "") + tail)

    page = browser.new_page(viewport=dict(width=width, height=800))
    page.route("**/*", answer)
    page.goto("https://staging.bioco.ch" + address)
    return page


def badges(page):
    """Visible badges in all windows together."""
    return [text for frame in page.frames for text in frame.locator(
        ".bioco-environment--floating, #wp-admin-bar-bioco-environment").evaluate_all(
            """all => all.filter(e => {
                const box = e.getBoundingClientRect(), hit = document.elementFromPoint(box.x + box.width / 2, box.y + box.height / 2);
                return e.checkVisibility({checkOpacity: true, checkVisibilityCSS: true}) && box.bottom > 0 && e.contains(hit);
            }).map(e => e.id || 'floating')""")]


def wait_for_badges(page, expected):
    """The frames settle after the outer window has loaded."""
    for _ in range(30):
        if badges(page) == expected:
            break
        page.wait_for_timeout(100)
    page.wait_for_timeout(100)
    assert badges(page) == expected


BUILDER, PREVIEW = "/abos/?et_fb=1", "/abos/?et_fb=1&app_window=1"
FRAME = f'<iframe src="{PREVIEW}"></iframe>'


@pytest.mark.parametrize("outer,preview,expected", [
    (BAR + FRAME, BAR, "wp-admin-bar-bioco-environment"),
    (BAR + FRAME, "", "wp-admin-bar-bioco-environment"),
    # Theme Builder: administration around the builder frame.
    ("<style>iframe{position:fixed;top:60px}</style>" + BAR + FRAME, BAR, "wp-admin-bar-bioco-environment"),
    ("<style>iframe{position:fixed;inset:0;width:100%;height:100%;z-index:9}</style>" + BAR + FRAME, BAR, "floating"),
    (FRAME, BAR, "floating"),
    ("<style>#wpadminbar{display:none}</style>" + BAR + FRAME, BAR, "floating"),
    ("<style>#wpadminbar{visibility:hidden}</style>" + BAR + FRAME, BAR, "floating"),
    ("<style>#wpadminbar{opacity:0}</style>" + BAR + FRAME, BAR, "floating"),
    ("<style>#wpadminbar{position:fixed;transform:translateY(-200%)}</style>" + BAR + FRAME, BAR, "floating"),
], ids=["bar-in-both", "bar-outside", "frame-below-bar", "frame-over-bar", "bar-only-in-preview", "display-none",
        "visibility-hidden", "transparent", "moved-out"])
@pytest.mark.parametrize("width", [1440, 390])
@pytest.mark.parametrize("address", [BUILDER, "/wp-admin/admin.php"], ids=["builder", "wp-admin"])
def test_builder_shows_exactly_one_badge(browser, address, outer, preview, expected, width):
    page = open_page(browser, address, {address: outer, PREVIEW: preview + "<main>Seite</main>"}, width)
    wait_for_badges(page, [expected])
    assert page.frames[1].locator("body").inner_text().strip() == "Seite"
    page.close()


@pytest.mark.parametrize("hide", ["display:none", "visibility:hidden"])
def test_badge_follows_the_admin_bar_when_an_editor_hides_and_shows_it(browser, hide):
    page = open_page(browser, "/wp-admin/post.php", {"/wp-admin/post.php": BAR})
    assert badges(page) == ["wp-admin-bar-bioco-environment"]
    page.evaluate("style => document.getElementById('wpadminbar').style.cssText = style", hide)
    page.locator(".bioco-environment--floating").wait_for(state="visible")
    page.evaluate("document.getElementById('wpadminbar').style.cssText = ''")
    page.locator(".bioco-environment--floating").wait_for(state="hidden")
    assert badges(page) == ["wp-admin-bar-bioco-environment"]
    page.close()


@pytest.mark.parametrize("place,floating", [
    ("position:fixed;top:100vh", True), ("position:fixed;left:100vw;top:0", True), ("position:fixed;right:100vw;top:0", True),
    # Partly visible, with the middle of the badge outside: still the bar.
    ("position:fixed;top:0;left:-150px", False), ("position:fixed;top:calc(100vh - 8px);left:0", False),
    # Phones: the bar scrolls away with the page.
    ("position:absolute;top:-60px", False),
], ids=["below", "right", "left", "partly-left", "partly-below", "scrolled-away"])
def test_only_a_bar_outside_the_viewport_is_replaced(browser, place, floating):
    page = open_page(browser, "/wp-admin/", {"/wp-admin/": f"<!--bar--><style>#wpadminbar{{{place};width:250px;height:40px}}"
                     "#wpadminbar *{margin:0;padding:0;width:100%;height:100%}</style>" + BAR})
    assert page.locator(".bioco-environment--floating").is_visible() is floating
    page.close()


def test_dialog_over_the_admin_bar_does_not_add_a_second_badge(browser):
    page = open_page(browser, "/wp-admin/", {"/wp-admin/": BAR + '<div style="position:fixed;inset:0;z-index:9;background:#0008"></div>'})
    assert not page.locator(".bioco-environment--floating").is_visible()
    page.close()


def test_other_frames_in_the_administration_stay_unchanged(browser):
    page = open_page(browser, "/wp-admin/", {"/wp-admin/": BAR + '<iframe src="/wp-admin/media-upload.php"></iframe>'})
    assert badges(page) == ["wp-admin-bar-bioco-environment"]
    page.close()


@pytest.mark.parametrize("width,expected", [
    (390, "wp-admin-bar-bioco-environment"), (361, "floating"), (360, "floating"), (320, "floating")])
def test_crowded_admin_bar_keeps_every_wordpress_item_in_one_row(browser, width, expected):
    names = ["menu-toggle", "wp-logo", "site-name", "command-palette", "new-content"]
    items = "".join(f'<li id="wp-admin-bar-{name}"></li>' for name in names)
    toolbar = (
        "<style>body{margin:0}#wpadminbar{position:fixed;inset:0 0 auto;height:46px}#wpadminbar ul{margin:0;padding:0;list-style:none}"
        "#wpadminbar li{float:left;width:52px;height:46px}#wpadminbar #wp-admin-bar-bioco-environment{width:80px}</style>"
        f'<div id="wpadminbar"><div id="wp-toolbar" class="quicklinks"><ul><li id="wp-admin-bar-bioco-environment"><div class="ab-item">'
        f'<strong>UNKLAR</strong></div></li>{items}</ul><ul style="float:right"><li id="wp-admin-bar-my-account" style="width:48px"></li></ul></div></div>')
    page = open_page(browser, "/wp-admin/", {"/wp-admin/": toolbar}, width)
    wait_for_badges(page, [expected])
    boxes = page.locator("#wpadminbar li:not(#wp-admin-bar-bioco-environment)").evaluate_all(
        "all => all.map(e => e.getBoundingClientRect()).map(box => [box.top, box.width > 0])")
    assert boxes == [[0, True]] * 6
    page.set_viewport_size(dict(width=1000, height=800))
    wait_for_badges(page, ["wp-admin-bar-bioco-environment"])
    page.close()


def test_floating_badge_is_text_and_fits_a_phone(browser):
    page = open_page(browser, BUILDER, {BUILDER: ""}, 320)
    badge = page.locator(".bioco-environment--floating")
    assert badge.inner_text().split() == (
        "STAGING Inhalte werden nicht auf bioco.ch übernommen. Diese Seite auf bioco.ch öffnen".split())
    link = badge.locator("a")
    assert "path=%2Fabos%2F" in link.get_attribute("href") and link.get_attribute("rel") == "noopener"
    box = badge.bounding_box()
    assert box["x"] >= 0 and box["x"] + box["width"] <= 320 and box["y"] + box["height"] <= 800
    page.evaluate("document.querySelector('.bioco-environment--floating').remove();"
                  "window.biocoEnvironment.label = '<img src=x>'")
    page.add_script_tag(path=str(CORE / "assets/bioco-environment.js"))
    assert badge.locator("img").count() == 0 and "<img src=x>" in badge.inner_text()
    page.close()


def test_every_environment_has_its_own_colour_with_aa_contrast(browser):
    def luminance(rgb):
        channels = [value / 255 for value in rgb]
        linear = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
        return sum(weight * c for weight, c in zip((0.2126, 0.7152, 0.0722), linear))

    page = browser.new_page()
    seen = {}
    for site in (STAGING, LIVE, CONTRADICTION, LOCAL):
        node = request(site)["nodes"][0]
        bar = (f'<div id="wpadminbar"><li id="wp-admin-bar-bioco-environment" class="{node["meta"]["class"]}">'
               f'<div class="ab-item" tabindex="0">{node["title"]}</div></li></div>')
        page.set_content(request(site, login=True, logged_in=False)["login"] + bar)
        # The admin bar recolours its items on hover and focus.
        page.add_style_tag(content="#wpadminbar .ab-item:hover, #wpadminbar .ab-item * { color: #72aee6; background: #2c3338 }"
                                   "#wpadminbar .ab-item:focus { outline: 1.5px solid #72aee6 }")
        page.add_style_tag(path=str(CORE / "assets/bioco-environment.css"))
        page.locator(".ab-item").hover()
        for selector, box in [(".bioco-environment strong", ".bioco-environment"), (".ab-item strong", ".ab-item")]:
            text, background = (page.locator(target).evaluate(
                f"e => getComputedStyle(e).{name}.match(/\\d+/g).slice(0, 3).map(Number)")
                for target, name in ((selector, "color"), (box, "backgroundColor")))
            light, dark = sorted((luminance(text), luminance(background)), reverse=True)
            assert (light + 0.05) / (dark + 0.05) >= 4.5, (site, selector, text, background)
            seen.setdefault(selector, []).append(tuple(background))
        page.locator(".ab-item").focus()
        ring = page.locator(".ab-item").evaluate("e => getComputedStyle(e).outlineColor.match(/\\d+/g).slice(0, 3).map(Number)")
        assert ring == text, site
    for colours in seen.values():
        assert len(set(colours)) == 4
        staging, live, unclear, _ = [colorsys.rgb_to_hsv(*(value / 255 for value in rgb))[0] * 360 for rgb in colours]
        assert 20 <= staging <= 40 and 100 <= live <= 160 and 250 <= unclear <= 300  # Orange, green, purple.
    page.close()
