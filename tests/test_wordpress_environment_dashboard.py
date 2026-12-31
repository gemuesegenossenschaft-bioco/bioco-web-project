"""What the dashboard says about this site and its last release (#346).

Seam: the registered `wp_dashboard_setup` hook and the widget it adds. The release
marker is untrusted input. Its real fields come from the release commands. See tests/README.md.
"""
import re

import pytest

from test_wordpress_environment_badge import CONTRADICTION, LIVE, LOCAL, STAGING, php

COMMIT, OLDER, PACKAGE = "3f" * 20, "a1" * 20, "c" * 64
PRIVATE = {"validation_identity": "geheim-identity", "editorial_fingerprint": "geheim-fingerprint",
           "manifest": "geheim-manifest", "package_sha256": PACKAGE, "backup": "/home/geheim/backups/x.sql"}
STAGING_MARKER = {"commit": COMMIT, "previous": OLDER, "timestamp": "20261230T231500Z", "site": "https://staging.bioco.ch",
                  "validation": "trusted-ci", "verify": "passed", "smoke": "passed", "receipt": "/home/geheim/receipts/x.json",
                  "compatibility": {"wordpress": "7.0", "divi": "5.0", "plugins": [{"name": "geheim-plugin"}]}} | PRIVATE
PRODUCTION_MARKER = {"commit": COMMIT, "previous": OLDER, "staging_commit": COMMIT, "timestamp": "20260701T080000Z",
                     "review_evidence_sha256": "geheim-evidence", "verify": "passed", "smoke": "passed"} | PRIVATE
ROLLBACK_MARKER = {"commit": OLDER, "rolled_back_from": COMMIT, "timestamp": "20261231T100500Z", "verify": "passed",
                   "smoke": "passed", "manifest": "geheim-manifest", "editorial_fingerprint": "geheim-fingerprint",
                   "baseline_projection": {"source_commit": OLDER, "policy": "geheim-policy"}}
RESET = "Die Seite wurde auf einen früheren Stand zurückgesetzt."
HINT = "Nach einem abgebrochenen Release kann anderer Code installiert sein."
UNKNOWN = {"Letztes bestätigtes Release": "unbekannt", "Bestätigter Code-Stand": "unbekannt", "Prüfung": "unbekannt", "Kurztest der wichtigsten Seiten": "unbekannt"}


def dashboard(site, marker, can=("edit_pages",), damage=""):
    """The widgets of one dashboard request, as {title: HTML}. `marker=False` is a missing option."""
    return php(r'''
    define('ABSPATH', __DIR__); $scenario = json_decode($argv[1], true); $hooks = $widgets = [];
    ''' + damage + r'''
    set_error_handler(function ($level, $message) { throw new ErrorException($message); });
    function add_action($hook, $callback) { $GLOBALS['hooks'][$hook][] = $callback; }
    function wp_add_dashboard_widget($id, $title, $callback) { $GLOBALS['widgets'][$title] = $callback; }
    function current_user_can($capability) { return in_array($capability, $GLOBALS['scenario']['can'], true); }
    function get_option($name, $default = false) {
        if (in_array($name, ['home', 'siteurl'], true)) return $GLOBALS['scenario']['home'];
        if ($name !== 'bioco_release_marker') throw new Exception('Unexpected option ' . $name);
        return $GLOBALS['scenario']['marker'];
    }
    function wp_date($format, $timestamp) { return (new DateTime('@' . $timestamp))->setTimezone(new DateTimeZone('Europe/Zurich'))->format($format); }
    function wp_get_environment_type() { return $GLOBALS['scenario']['type']; }
    function home_url($path = '') { return $GLOBALS['scenario']['home'] . $path; }
    function is_user_logged_in() { return true; } function is_admin() { return true; }
    function get_current_screen() { return (object) ['base' => 'dashboard']; }
    function esc_html($text) { return htmlspecialchars($text, ENT_QUOTES); }
    function esc_attr($text) { return esc_html($text); } function esc_url($url) { return esc_html($url); }
    foreach (['environment', 'environment-badge', 'environment-dashboard'] as $file) require "wordpress/web/app/mu-plugins/bioco-core/includes/$file.php";
    foreach ($hooks['wp_dashboard_setup'] as $callback) $callback();
    echo json_encode((object) array_map(function ($callback) { ob_start(); $callback('', []); return ob_get_clean(); }, $widgets));
    ''', site | dict(marker=marker, can=list(can)))


def tile(site, marker):
    return dashboard(site, marker)["Stand der Seite"]


def rows(html):
    return {label: re.sub(r"<[^>]+>", "", value) for label, value in re.findall(r"<th[^>]*>(.*?)</th><td>(.*?)</td>", html)}


@pytest.mark.parametrize("site,marker,label,time", [
    (STAGING, STAGING_MARKER, "STAGING", "31.12.2026, 00:15 Uhr"),
    (LIVE, PRODUCTION_MARKER, "LIVE", "01.07.2026, 10:00 Uhr"),
], ids=["staging", "production"])
def test_release_is_shown_in_the_time_zone_of_the_site(site, marker, label, time):
    html = tile(site, marker)
    assert f"<strong>{label}</strong>" in html and RESET not in html and HINT in html
    assert rows(html) == {"Letztes bestätigtes Release": time, "Bestätigter Code-Stand": COMMIT[:7], "Prüfung": "bestanden", "Kurztest der wichtigsten Seiten": "bestanden"}
    assert re.findall(r'href="([^"]*)"', html) == ["https://github.com/gemuesegenossenschaft-bioco/bioco-web-project/commit/" + COMMIT]


def test_rollback_says_that_the_site_was_reset():
    html = tile(LIVE, ROLLBACK_MARKER)
    assert RESET in html
    assert rows(html) == {"Zurückgesetzt am": "31.12.2026, 11:05 Uhr", "Bestätigter Code-Stand": OLDER[:7],
                          "Prüfung": "bestanden", "Kurztest der wichtigsten Seiten": "bestanden"}


def test_next_release_after_a_rollback_removes_the_notice():
    assert RESET not in tile(LIVE, PRODUCTION_MARKER | {"previous": OLDER})


@pytest.mark.parametrize("value", ["", None, True, "abc", ["x"]])
def test_unreadable_rollback_field_claims_neither_a_rollback_nor_a_release(value):
    html = tile(LIVE, ROLLBACK_MARKER | {"rolled_back_from": value})
    assert RESET not in html
    assert rows(html) == {"Zeitpunkt": "31.12.2026, 11:05 Uhr", "Bestätigter Code-Stand": OLDER[:7], "Prüfung": "bestanden",
                          "Kurztest der wichtigsten Seiten": "bestanden", "Zurückgesetzt": "unbekannt"}


def test_old_production_marker_without_time():
    marker = {key: value for key, value in PRODUCTION_MARKER.items() if key != "timestamp"}
    assert rows(tile(LIVE, marker)) == {"Letztes bestätigtes Release": "unbekannt", "Bestätigter Code-Stand": COMMIT[:7],
                                        "Prüfung": "bestanden", "Kurztest der wichtigsten Seiten": "bestanden"}


@pytest.mark.parametrize("marker", [False, None, "", "kaputt", 7, [], ["x"], {"commit": None}])
def test_missing_or_damaged_marker_is_unknown(marker):
    html = tile(LIVE, marker)
    assert rows(html) == UNKNOWN and "href" not in html and "bestanden" not in html


ATTACK = '"><script>alert(1)</script>'


@pytest.mark.parametrize("field,label,values", [
    ("timestamp", "Letztes bestätigtes Release", [ATTACK, "20261399T000000Z", "20260230T000000Z", "2026-07-01", "20260701T080000Z\n", "\0", "20260701T080000Z\0", "20260701\x0008000Z", 1, ["x"], None]),
    ("commit", "Bestätigter Code-Stand", [ATTACK, COMMIT[:39], COMMIT + "0", COMMIT + "\n", COMMIT.upper(), "g" * 40, 1, ["x"], None]),
    ("verify", "Prüfung", [ATTACK, "failed", "PASSED", "passed ", True, 1, ["passed"], None]),
    ("smoke", "Kurztest der wichtigsten Seiten", [ATTACK, "skipped", True, ["passed"], None]),
])
def test_unexpected_value_is_unknown_and_never_printed(field, label, values):
    for value in values:
        html = tile(LIVE, PRODUCTION_MARKER | {field: value})
        assert rows(html)[label] == "unbekannt", value
        assert "<script" not in html and "alert" not in html and (field != "commit" or "href" not in html)


# Python cannot send invalid UTF-8 or objects through JSON, so PHP builds these.
@pytest.mark.parametrize("value", ["\"\\0\"", "\"20260701T080000Z\\0\"", "\"\\xff\\xfe\"", "str_repeat('9', 5000000)", "[[['x']]]",
                                   "new stdClass()", "unserialize('O:7:\"Missing\":0:{}')", "NAN", "PHP_INT_MAX"])
@pytest.mark.parametrize("field", ["timestamp", "commit", "verify", "smoke", "site", "rolled_back_from"])
def test_no_damaged_value_can_stop_the_dashboard(field, value):
    html = dashboard(LIVE, PRODUCTION_MARKER, damage=f"$scenario['marker']['{field}'] = {value};")["Stand der Seite"]
    assert "unbekannt" in rows(html).values() and html.endswith("</p>") and len(html) < 2000


@pytest.mark.parametrize("site_field", ["https://staging.bioco.ch", "", None, ["x"]])
def test_marker_of_another_site_proves_nothing_here(site_field):
    assert rows(tile(LIVE, STAGING_MARKER | {"site": site_field})) == UNKNOWN


@pytest.mark.parametrize("site", [STAGING, CONTRADICTION, LOCAL, dict(type="staging", home="https://bioco.ch")],
                         ids=["staging", "unclear", "local", "live-with-staging-type"])
@pytest.mark.parametrize("marker", [PRODUCTION_MARKER, ROLLBACK_MARKER, {"commit": COMMIT, "verify": "passed", "smoke": "passed"}],
                         ids=["release", "rollback", "old"])
def test_marker_without_a_site_counts_only_on_the_live_site(site, marker):
    """Production markers name no site. A database copy brings them to staging."""
    html = tile(site, marker)
    assert rows(html) == UNKNOWN and RESET not in html and "href" not in html


@pytest.mark.parametrize("marker_site", ["https://staging.bioco.ch", "https://bioco.ch"])
def test_unclear_environment_accepts_no_marker(marker_site):
    assert rows(tile(CONTRADICTION, STAGING_MARKER | {"site": marker_site})) == UNKNOWN


@pytest.mark.parametrize("site,marker", [(STAGING, STAGING_MARKER), (LIVE, PRODUCTION_MARKER), (LIVE, ROLLBACK_MARKER)],
                         ids=["staging", "production", "rollback"])
def test_private_fields_never_reach_the_page(site, marker):
    html = tile(site, marker)
    assert "geheim" not in html and PACKAGE not in html and "trusted-ci" not in html
    assert (OLDER if marker["commit"] == COMMIT else COMMIT)[:7] not in html


@pytest.mark.parametrize("can", [(), ("read",), ("read", "edit_posts")])
def test_people_who_cannot_edit_pages_get_no_tile(can):
    assert dashboard(LIVE, PRODUCTION_MARKER, can) == {}


@pytest.mark.parametrize("site,label", [(CONTRADICTION, "UMGEBUNG UNKLAR"), (LOCAL, "ENTWICKLUNG")], ids=["unclear", "local"])
def test_other_environments_use_the_words_of_the_badge(site, label):
    html = tile(site, False)
    assert f"<strong>{label}</strong>" in html and "LIVE" not in html
