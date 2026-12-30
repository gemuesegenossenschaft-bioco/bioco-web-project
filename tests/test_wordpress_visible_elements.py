"""Every visible element has one recorded owner (#307).

Seam: `visible_elements.violations`. The first test judges the real tree. The
others apply one controlled violation to a temporary copy of the tree or to a
copy of the record, and require the matching complaint.
`check-required-tests.py` requires every test in this file by name.
"""
import copy
import functools
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

import visible_elements
from visible_elements import history, load_record, violations


THIS_TEST = f"tests/{Path(__file__).name}"
CORE = "web/app/mu-plugins/bioco-core"
THEME = "web/app/themes/bioco-divi"
REAL = visible_elements.WORDPRESS


@pytest.fixture
def tree(tmp_path):
    """Copy of the owned code. Controlled violations never touch the real tree."""
    root = tmp_path / "wordpress"
    for directory in ("web/app/mu-plugins", THEME, "deploy"):
        shutil.copytree(REAL / directory, root / directory)
    return root


@pytest.fixture
def one_state(monkeypatch):
    """For planted code that behaves the same in every state. Saves 13 PHP processes."""
    monkeypatch.setattr(visible_elements, "STATES", {"Seite, anonym": visible_elements.STATES["Seite, anonym"]})


@pytest.fixture
def observed_once(monkeypatch):
    """For cases that judge one unchanged tree against two records."""
    monkeypatch.setattr(visible_elements, "_observe", functools.lru_cache(visible_elements._observe))


@pytest.fixture
def record():
    return copy.deepcopy(load_record())


PROMO = {"id": "shortcode:bioco_promo", "kind": "shortcode", "source": "themes/bioco-divi/functions.php",
         "owner": "exception", "issue": "#214", "since": "2026-12-30"}


def _append(path: Path, code: str) -> int:
    """Append PHP and return the line on which it starts."""
    text = path.read_text().rstrip("\n") + "\n"
    path.write_text(text + code + "\n")
    return text.count("\n") + 1


def _replace(path: Path, old: str, new: str) -> int:
    """Replace one occurrence and return the line on which the new text starts."""
    text = path.read_text()
    assert text.count(old) == 1, old
    path.write_text(text.replace(old, new))
    return text[:text.index(old)].count("\n") + 1


def _move(element_id, owner):
    return {"id": element_id, "to": owner, "reason": "Für die Prüfung begründet.", "issue": "#307"}


def _entry(record, element_id):
    return next(entry for entry in record["elements"] if entry["id"] == element_id)


def test_every_visible_element_has_one_recorded_owner():
    assert violations() == []


def test_unchanged_copy_is_clean_so_the_cases_below_fail_for_their_own_reason(tree):
    assert violations(tree) == []


# --- New registrations -----------------------------------------------------

def test_new_shortcode_fails_with_name_and_location(tree, one_state):
    path = tree / CORE / "includes/design-system.php"
    line = _append(path, "add_action('init', function () { add_shortcode('bioco_promo', fn() => '<h2>Neu</h2>'); });")
    found = violations(tree)
    assert any("shortcode:bioco_promo" in text and f"includes/design-system.php:{line}" in text for text in found), found


@pytest.mark.parametrize("callback,name", [
    ("'bioco_append_section'", "bioco_append_section"),
    ("static fn($html) => $html . '<section>Neu</section>'", "closure("),
], ids=["named", "closure"])
def test_new_content_filter_fails_with_name_and_location(tree, callback, name):
    sources = [f"{CORE}/includes/record-layout-runtime.php", f"{THEME}/functions.php"]
    lines = [_append(tree / source, f"add_filter('the_content', {callback}, 50);") for source in sources]
    found = violations(tree)
    assert len(found) == 2, found
    for source, line in zip(sources, lines):
        location = f"{source.removeprefix('web/app/')}:{line}"
        assert any(f"hook:the_content:{name}" in text and location in text for text in found), found


def test_content_filter_registered_during_the_request_fails(tree, one_state):
    _append(tree / THEME / "functions.php",
            "add_action('wp', function () { add_filter('the_content', 'bioco_late_section'); });")
    assert any("hook:the_content:bioco_late_section" in text for text in violations(tree))


def test_second_closure_on_a_recorded_hook_fails(tree):
    _append(tree / CORE / "includes/consent.php", "add_action('wp_enqueue_scripts', function () { echo 'Neu'; });")
    found = violations(tree)
    assert len(found) == 1 and "consent.php)#2" in found[0], found


def test_new_acf_block_without_divi_module_fails_with_name_and_location(tree):
    block = tree / CORE / "blocks/promo"
    block.mkdir()
    (block / "block.json").write_text(json.dumps({"name": "bioco/promo", "acf": {"renderTemplate": "render.php"}}))
    (block / "render.php").write_text("<h2>Neu</h2>")
    found = violations(tree)
    assert len(found) == 1, found
    assert "block:bioco/promo" in found[0] and "bioco-core/blocks/promo/block.json" in found[0]


def test_new_acf_block_registered_in_php_fails(tree, one_state):
    _append(tree / CORE / "includes/helpers.php",
            "add_action('acf/init', function () { acf_register_block_type(['name' => 'promo']); });")
    assert any("block:acf/promo" in text for text in violations(tree))


def test_new_divi_module_and_template_file_fail(tree, one_state):
    module = tree / CORE / "native-modules/promo"
    module.mkdir()
    (module / "module.json").write_text('{"name": "bioco-divi/promo"}')
    _append(tree / THEME / "functions.php",
            "add_action('init', fn() => ET\\Builder\\Packages\\ModuleLibrary\\ModuleRegistration::register_module("
            "__DIR__ . '/../../mu-plugins/bioco-core/native-modules/promo'));")
    (tree / THEME / "page.php").write_text("<h1>Neu</h1>")
    found = "\n".join(violations(tree))
    assert "divi-module:bioco-divi/promo" in found
    assert "template:bioco-divi/page.php" in found


# Files that WordPress could load as a template without showing anything.
HELPER = """<?php
declare(strict_types=1);
/** Hilfsfunktionen. */
namespace Bioco\\Theme;
use WP_Post;
if (!defined('ABSPATH')) { exit; }
const LIMIT = 3;
define('BIOCO_THEME_LIMIT', 3);
function title(WP_Post $post): string { return '<h2>' . $post->post_title . '</h2>'; }
#[\\AllowDynamicProperties]
final class Helper { public function show(): void { echo '<b>x</b>'; } }
interface Shows {}
?>
"""


def test_theme_file_that_only_declares_is_not_a_template(tree):
    (tree / THEME / "inc").mkdir()
    (tree / THEME / "inc/helpers.php").write_text(HELPER)
    (tree / THEME / "guard.php").write_text("<?php\ndefined('ABSPATH') || exit;\nfunction bioco_helper() {}\n")
    assert violations(tree) == []


def test_theme_file_with_output_or_top_level_calls_is_a_template(tree, one_state):
    cases = {
        "html": "?><p>Neu</p>", "text": "?>\nNeu", "echo": "echo 'Neu';", "short_echo": "?><?= title() ?>",
        "call": "bioco_helper();", "method": "Helper::show();", "assignment": "$x = bioco_helper();",
        "include": "require 'other.php';", "condition": "if (BIOCO_X) { bioco_helper(); }",
        "guard": "if (!defined('ABSPATH')) { echo 'Neu'; }", "define": "define('X', bioco_helper());",
        "constant": "const X = new Helper();", "return": "return bioco_helper();",
        "closure": "(function () { echo 'Neu'; })();", "exit": "exit('Neu');",
    }
    for name, code in cases.items():
        (tree / THEME / f"case-{name}.php").write_text(f"<?php\nfunction bioco_{name}() {{}}\n{code}\n")
    (tree / THEME / "case-page.html").write_text("<p>Neu</p>")
    found = "\n".join(violations(tree))
    missed = [name for name in [*(f"{name}.php" for name in cases), "page.html"]
              if f"template:bioco-divi/case-{name} (" not in found]
    assert missed == [], found
    assert "nur Funktionen, Klassen und Konstanten" in found


def test_plugin_added_to_the_deployed_loader_is_observed(tree, one_state):
    plugin = tree / "web/app/mu-plugins/bioco-promo"
    plugin.mkdir()
    (plugin / "bioco-promo.php").write_text("<?php add_shortcode('bioco_promo', fn() => 'Neu');")
    loader = tree / "deploy/bioco-mu-loader.php"
    text = loader.read_text()
    loader.write_text(text.replace("    'bioco-import/bioco-import.php',",
                                   "    'bioco-import/bioco-import.php',\n    'bioco-promo/bioco-promo.php',"))
    assert any("shortcode:bioco_promo" in text for text in violations(tree))


def test_unknown_registration_function_fails_with_location(tree, one_state):
    line = _append(tree / THEME / "functions.php", "add_action('init', fn() => register_widget('Bioco_Promo'));")
    found = violations(tree)
    assert any(f"register_widget in themes/bioco-divi/functions.php:{line}" in text for text in found), found


def test_output_while_loading_stops_the_check(tree, one_state):
    _append(tree / THEME / "functions.php", "echo '<p>Neu</p>';")
    with pytest.raises(RuntimeError, match="prints while it is being loaded"):
        violations(tree)


# --- Registrations behind a request state ----------------------------------

BODY = "if ($id && $enabled) echo '<main id=\"bioco-main-content\">';"


def test_filter_added_inside_an_existing_divi_callback_fails(tree, one_state):
    line = _replace(tree / CORE / "includes/design-system.php", BODY,
                    f"add_filter('the_content', fn($html) => $html . '<h2>Neu</h2>'); {BODY}")
    found = violations(tree)
    assert any("hook:the_content:closure(" in text and f"design-system.php:{line}" in text for text in found), found


def test_filter_added_inside_any_new_callback_fails(tree, one_state):
    hooks = ["get_header", "render_block_data", "et_theme_builder_template_before_header",
             "divi_module_wrapper_render", "some_hook_nobody_knows"]
    for hook in hooks:
        _append(tree / THEME / "functions.php",
                f"add_action('{hook}', function () {{ add_filter('the_content', 'nested_{hook}'); }});")
    found = "\n".join(violations(tree))
    assert [hook for hook in hooks if f"hook:the_content:nested_{hook} (" not in found] == []


def test_filter_added_while_a_shortcode_renders_fails(tree):
    _replace(tree / CORE / "includes/utility-queries.php", "        global $wp_query;\n        if (!is_search()",
             "        global $wp_query;\n        add_filter('the_content', 'bioco_nested_section');\n        if (!is_search()")
    assert any("hook:the_content:bioco_nested_section" in text for text in violations(tree))


def test_shortcode_behind_a_request_state_fails_by_name(tree):
    conditions = [
        "function_exists('et_setup_theme')", "is_user_logged_in()", "current_user_can('edit_posts')", "is_admin()",
        "defined('REST_REQUEST') && REST_REQUEST", "et_core_is_fb_enabled()", "is_singular('event')",
        "get_post_type() === 'bioco_group'", "is_search()", "is_404()", "is_archive()", "wp_doing_ajax()",
    ]
    for number, condition in enumerate(conditions):
        _append(tree / THEME / "functions.php",
                f"add_action('wp', function () {{ if ({condition}) add_shortcode('promo_{number}', fn() => 'Neu'); }});")
    found = "\n".join(violations(tree))
    missed = [condition for number, condition in enumerate(conditions) if f"shortcode:promo_{number} (" not in found]
    assert missed == [], found


def test_registration_call_that_no_state_reaches_fails_with_location(tree):
    unobserved, opaque = "wurde in keinem Zustand beobachtet", "ist nicht nachvollziehbar"
    calls = [
        ("if (getenv('BIOCO_PROMO')) add_shortcode('bioco_promo', fn() => 'Neu');", "add_shortcode", unobserved),
        ("function bioco_never() { \\add_filter('the_content', 'x'); }", "add_filter", unobserved),
        ("if (!function_exists('et_setup_theme')) register_block_type(__DIR__);", "register_block_type", unobserved),
        ("call_user_func('add_shortcode', 'bioco_promo', fn() => 'Neu');", "Zeichenkette 'add_shortcode'", opaque),
        ("$GLOBALS['x'] = fn() => $wp_filter['the_content'];", "$wp_filter", opaque),
    ]
    lines = [_append(tree / THEME / "functions.php", code) for code, *_ in calls]
    found = "\n".join(violations(tree))
    for (code, function, reason), line in zip(calls, lines):
        assert f"{function} in themes/bioco-divi/functions.php:{line} {reason}" in found, code


def test_second_call_on_the_same_line_cannot_hide(tree, one_state):
    line = _append(tree / THEME / "functions.php",
                   "add_filter('body_class', '__return_empty_array'); if (getenv('X')) add_filter('the_content', 'x');")
    assert any(f"2-mal in themes/bioco-divi/functions.php:{line}" in text for text in violations(tree))


# --- Calls that one observation cannot account for --------------------------

def test_second_caller_of_a_registration_helper_fails(tree, record, observed_once):
    """The first caller makes the call inside the helper look observed."""
    line = _append(tree / THEME / "functions.php", """
function bioco_register($tag, $html) { add_shortcode($tag, fn() => $html); }
bioco_register('bioco_known', 'Bekannt');
add_action('init', function () { if (getenv('BIOCO_PROMO')) bioco_register('bioco_promo', 'Neu'); });""") + 1
    record["elements"] = sorted(record["elements"] + [PROMO | {"id": "shortcode:bioco_known"}], key=lambda item: item["id"])
    found = [text for text in violations(tree, record) if text.startswith("add_shortcode in ")]
    assert len(found) == 1 and f"add_shortcode in themes/bioco-divi/functions.php:{line} ist nicht nachvollziehbar" in found[0], found
    # Nobody can wave a helper through.
    site = next(site for site in visible_elements._observe(tree)[1] if site["type"] == "dynamic" and site["line"] == line)
    record["dynamic_sites"].append({**{key: site[key] for key in ("file", "function", "target", "fingerprint")},
                                    "elements": ["shortcode:bioco_known"], "reason": "Angeblich geprüft."})
    assert found[0] in violations(tree, record)


def test_registration_that_depends_on_a_variable_fails_with_location(tree, one_state):
    calls = [
        ("foreach (['promo_a'] as $tag) add_shortcode($tag, '__return_true');", "add_shortcode"),
        ("$hook = 'the_content'; add_filter($hook, 'bioco_x');", "add_filter"),
        ("$html = 'Neu'; add_shortcode('promo_b', function () use ($html) { return $html; });", "add_shortcode"),
        ("$html = 'Neu'; add_shortcode('promo_c', fn() => $html);", "add_shortcode"),
        ("add_filter('the_content', getenv('X') ?: 'bioco_y');", "add_filter"),
        ("$b = ['name' => getenv('X') ?: 'promo']; acf_register_block_type($b);", "acf_register_block_type"),
        ("$add = add_shortcode(...);", "add_shortcode"),
        # A method of the same name must not excuse the global function.
        ("class Bioco_Promo { function add_filter() {} } $x = 'x'; add_filter($x, 'x');", "add_filter"),
    ]
    lines = [_append(tree / THEME / "functions.php", code) for code, _ in calls]
    found = "\n".join(violations(tree))
    missed = [code for (code, function), line in zip(calls, lines)
              if f"{function} in themes/bioco-divi/functions.php:{line} ist nicht nachvollziehbar" not in found]
    assert missed == [], found


def test_call_with_more_than_one_possible_callback_or_name_fails(tree, one_state):
    """Only one of the values runs here, so the call would look accounted for."""
    calls = [
        "$cb = 'bioco_known'; if (isset($_GET['promo'])) $cb = 'bioco_new'; add_filter('the_title', $cb);",
        "if (isset($_GET['promo'])) $cb = 'bioco_new'; else $cb = 'bioco_known'; add_filter('the_title', $cb);",
        "$cb = 'bioco_known'; $cb = $_GET['promo'] ?? $cb; add_filter('the_title', $cb);",
        "$cb = isset($_GET['promo']) ? 'bioco_new' : 'bioco_known'; add_filter('the_title', $cb);",
        "$cb = 'bioco_known'; [$cb] = [$_GET['promo'] ?? $cb]; add_filter('the_title', $cb);",
        "$cb = 'bioco_known'; foreach ($_GET as $cb); add_filter('the_title', $cb);",
        "$cb = 'bioco_known'; bioco_swap($cb); add_filter('the_title', $cb);",
        "$cb = 'bioco_known'; $other =& $cb; add_filter('the_title', $cb);",
        "$cb = 'bioco_known'; extract($_GET); add_filter('the_title', $cb);",
        "$cb = 'bioco_known'; $$x = 'bioco_new'; add_filter('the_title', $cb);",
        "$cb = 'bioco_known'; global $cb; add_filter('the_title', $cb);",
        "$cb = 'bioco_known'; (function () use ($cb) { add_filter('the_title', $cb); })();",
        "add_filter('the_title', isset($_GET['promo']) ? 'bioco_new' : 'bioco_known');",
        "add_filter('the_title', PROMO ? 'bioco_new' : 'bioco_known');",
        "add_filter('the_title', $_GET['promo'] ?? 'bioco_known');",
        "add_filter('the_title', match (true) { isset($_GET['promo']) => 'bioco_new', default => 'bioco_known' });",
        "$class = 'Known'; add_filter('the_title', [$class, 'title']);",
        "$method = 'known'; add_filter('the_title', ['Known', $method]);",
        "add_filter('the_title', ['Known', PROMO ? 'new' : 'known']);",
        "add_filter('the_title', [PROMO ? 'Fresh' : 'Known', 'known']);",
        "add_filter('the_title', PROMO);",
        "$hook = 'bioco_hook'; if (isset($_GET['promo'])) $hook = 'the_title'; add_filter($hook, 'bioco_known');",
        "add_filter(PROMO ? 'the_title' : 'bioco_hook', 'bioco_known');",
        "add_shortcode($_GET['promo'] ?? 'bioco_known', '__return_true');",
        "add_shortcode(match (true) { default => 'bioco_known' }, '__return_true');",
        "add_shortcode('bioco_known', PROMO ? 'bioco_new' : 'bioco_known');",
        "register_block_type(PROMO ? 'bioco/new' : 'bioco/known');",
        "acf_register_block_type(PROMO ? ['name' => 'new'] : ['name' => 'known']);",
        "acf_register_block_type(['name' => 'known', ...$_GET]);",
        "acf_register_block_type(['name' => 'known', PROMO => 'new']);",
        "add_filter(callback: PROMO ? 'bioco_new' : 'bioco_known', hook_name: 'the_title');",
        "add_filter(...['the_title', 'bioco_known']);",
    ]
    header = "function bioco_known($x = '') { return $x; } function bioco_swap(&$x) {} const PROMO = false;"
    _append(tree / THEME / "functions.php", header)
    lines = [_append(tree / THEME / "functions.php", f"function bioco_case_{number}() {{ {code} }}")
             for number, code in enumerate(calls)]
    # Parameters are chosen by the caller, defaults and types notwithstanding.
    lines += [_append(tree / THEME / "functions.php", code) for code in (
        "function bioco_parameter($cb = 'bioco_known') { add_filter('the_title', $cb); }",
        "function bioco_typed(callable $cb) { add_filter('the_title', $cb); }",
        "class Bioco_Late { static function go() { add_filter('the_title', [static::class, 'known']); } }",
        "$cb = 'bioco_known'; add_filter('the_title', $cb); // Any included file can change a global.",
    )]
    found = "\n".join(violations(tree))
    assert [line for line in lines if f"functions.php:{line} ist nicht nachvollziehbar" not in found] == [], found


def test_callback_reassigned_behind_a_condition_fails(tree, record, observed_once):
    line = _append(tree / THEME / "functions.php", """
function bioco_same($title) { return $title; }
function bioco_other($title) { return $title . ' Neu'; }
add_action('init', function () {
    $cb = 'bioco_same';
    if (isset($_GET['promo'])) $cb = 'bioco_other';
    add_filter('the_title', $cb);
});""") + 6
    assert _record_as_not_visible(record, violations(tree)) == 2
    found = violations(tree, record)
    assert len(found) == 1 and f"functions.php:{line} ist nicht nachvollziehbar" in found[0], found


def test_callback_with_one_possible_value_is_accepted(tree, record, observed_once):
    _append(tree / THEME / "functions.php", """
final class Bioco_Same { public static function title($title) { return $title; } }
add_action('init', function () {
    $cb = static fn($title) => $title;
    add_filter('the_title', $cb, 5);
    remove_filter('the_title', $cb, 5);
    add_filter('the_title', [Bioco_Same::class, 'title']);
    add_filter('the_title', ['Bioco_Same', 'title'], 12);
});""")
    # The same method in two calls is two registrations.
    assert _record_as_not_visible(record, violations(tree)) == 4
    assert violations(tree, record) == []


def test_named_arguments_are_recorded_and_checked(tree, record, observed_once):
    path = tree / THEME / "functions.php"
    for code in (
        "add_filter(hook_name: 'the_title', callback: '__return_empty_string');",
        "add_action(callback: 'bioco_quiet', accepted_args: 0, priority: 5, hook_name: 'wp_footer');",
        "add_shortcode(callback: fn() => 'Neu', tag: 'promo');",
        "register_block_type(args: [], block_type: 'bioco/promo');",
        "register_block_type_from_metadata(args: [], file_or_folder: 'bioco/promo_two');",
        "acf_register_block_type(block: ['title' => 'Neu', 'name' => 'promo']);",
        "add_action('wp', fn() => is_singular(post_types: 'event') && get_option(option: 'x', default_value: 1)"
        " && home_url(path: '/', scheme: 'https') && esc_html(text: 'x') && wp_json_encode(value: 1, depth: 2));",
    ):
        _append(path, code)
    observed = {element["id"]: element for element in visible_elements._observe(tree)[0]}
    new = {"hook:the_title:__return_empty_string", "hook:wp_footer:bioco_quiet", "shortcode:promo",
           "block:bioco/promo", "block:bioco/promo_two", "block:acf/promo"}
    assert new <= observed.keys()
    assert all(observed["hook:wp:closure(themes/bioco-divi/functions.php)"]["completed"])
    found = violations(tree)
    # Nothing but missing owners: the scanner matches every call to its element.
    assert len(found) == len(new) + 1 and all("hat keinen Eigentümer" in text for text in found), found


def test_other_named_arguments_cannot_replace_the_name_or_callback(tree, one_state):
    """`priority` and unknown names must neither excuse nor accuse the call."""
    switch = "$hook = isset($_GET['promo']) ? 'the_title' : 'the_content'; "
    choice = "$cb = isset($_GET['promo']) ? 'bioco_new' : 'bioco_same'; "
    dynamic = [
        switch + "add_filter(hook_name: $hook, callback: 'bioco_same', priority: 5);",
        switch + "add_filter(priority: 5, hook_name: $hook, callback: 'bioco_same');",
        switch + "add_filter($hook, 'bioco_same', priority: 5);",
        switch + "add_filter($hook, callback: 'bioco_same', accepted_args: 1);",
        switch + "add_filter($hook, 'bioco_same', unknown: 'the_title');",
        switch + "add_filter(hook_name: $hook, callback: 'bioco_same', list: 'the_title');",
        choice + "add_filter('the_title', callback: $cb, priority: 5);",
        choice + "add_filter(callback: $cb, hook_name: 'the_title', unknown: 'bioco_same');",
        switch + "add_shortcode(tag: $hook, callback: 'bioco_same', unknown: 'promo');",
        switch + "register_block_type(block_type: $hook, unknown: 'bioco/promo');",
        switch + "add_shortcode('promo', fn() => $hook . (function ($hook) { return $hook; })(1));",
    ]
    static = [
        "$priority = getenv('X') ?: 5; add_filter(hook_name: 'the_title', callback: 'bioco_a', priority: $priority);",
        "$priority = getenv('X') ?: 5; add_filter('the_title', 'bioco_b', priority: $priority);",
        "$count = getenv('X') ?: 1; add_filter('the_title', callback: 'bioco_c', accepted_args: $count);",
        "$args = ['title' => getenv('X')]; register_block_type(args: $args, block_type: 'bioco/promo');",
    ]
    # No conditions: these calls run, so each needs an owner and nothing else.
    lines = [_append(tree / THEME / "functions.php", f"add_action('init', function () {{ {code} }});") for code in static + dynamic]
    # PHP itself rejects an unknown name. The scanner must still read the rest.
    unknown = _append(tree / THEME / "functions.php",
                      "function bioco_never() { add_filter('the_title', 'bioco_d', unknown: getenv('X')); }")
    found = violations(tree)
    untraceable = {line for line in lines if any(f"functions.php:{line} ist nicht nachvollziehbar" in text for text in found)}
    assert untraceable == set(lines[len(static):]), found
    for line, name in zip(lines, ("hook:the_title:bioco_a", "hook:the_title:bioco_b", "hook:the_title:bioco_c", "block:bioco/promo")):
        assert any(text.startswith(f"{name} (themes/bioco-divi/functions.php:{line}) hat keinen Eigentümer") for text in found), found
    assert any(f"functions.php:{unknown} wurde in keinem Zustand beobachtet" in text for text in found), found


def test_function_name_that_cannot_be_read_fails_with_location(tree, one_state):
    calls = [
        "function promo_1($f) { $f('promo', fn() => 'Neu'); }",
        "function promo_2() { $f = 'add_' . 'shortcode'; $f('promo', fn() => 'Neu'); }",
        "function promo_3() { $f = 'add_' . strtolower('SHORTCODE'); $f('promo', fn() => 'Neu'); }",
        "function promo_4() { foreach (promo_list() as $f) $f('promo'); }",
        "function promo_5($f) { call_user_func($f, 'promo', fn() => 'Neu'); }",
        "function promo_6($f) { call_user_func_array($f, ['promo', fn() => 'Neu']); }",
        "function promo_7() { ('add_' . 'shortcode')('promo', fn() => 'Neu'); }",
        "function promo_8($f) { [$f, 'x'](); }",
        "function promo_9($o, $m) { $o->$m('promo'); }",
        "function promo_10($m) { Promo::$m('promo'); }",
        "function promo_11() { eval($_GET['x'] ?? ''); }",
        "function promo_12() { $x = \"add_shortcode('promo', 'x');\"; }",
        "function promo_13() { array_map('ET\\\\ModuleRegistration::register_module', []); }",
        "function promo_14() { array_map('\\\\add_shortcode', ['promo'], ['x']); }",
        "function promo_15() { create_function('', 'x'); }",
        "function promo_16() { $GLOBALS['shortcode_tags']['promo'] = 'x'; }",
        "function promo_17() { WP_Block_Type_Registry::get_instance()->register('bioco/promo'); }",
        "function promo_18($x) { $f = fn() => 1; if ($x) $f = $x; $f('promo'); }",
        "use function add_shortcode as promo_19;",
        "function promo_20($f = 'trim') { $f('promo'); }",
        "function promo_21($f) { $f ??= 'trim'; $f('promo'); }",
        "function promo_22() { $f = 'trim'; global $f; $f('promo'); }",
        "function promo_23($x) { $f = 'trim'; [$f] = $x; $f('promo'); }",
        "function promo_24($x) { $f = 'trim'; ['f' => $f] = $x; $f('promo'); }",
    ]
    lines = [_append(tree / THEME / "functions.php", code) for code in calls]
    found = "\n".join(violations(tree))
    missed = [code for code, line in zip(calls, lines)
              if f" in themes/bioco-divi/functions.php:{line} ist nicht nachvollziehbar" not in found]
    assert missed == [], found


def test_registry_class_is_found_in_any_spelling(tree, one_state):
    """PHP ignores case in class names, but not in variable names."""
    calls = [
        "wp_block_type_registry::get_instance()->register('bioco/promo');",
        "\\WP_BLOCK_TYPE_REGISTRY::get_instance()->register('bioco/promo');",
        "call_user_func(['wp_block_type_registry', 'get_instance'])->register('bioco/promo');",
        "call_user_func(['\\\\Wp_Block_Type_Registry', 'get_instance'])->register('bioco/promo');",
        "$x = new wp_hook();",
    ]
    lines = [_append(tree / THEME / "functions.php", f"if (isset($_GET['promo'])) {{ {code} }}") for code in calls]
    allowed = _append(tree / THEME / "functions.php", "$WP_FILTER = $_GET['SHORTCODE_TAGS'] ?? '';")
    found = "\n".join(violations(tree))
    missed = [code for code, line in zip(calls, lines) if f"functions.php:{line} ist nicht nachvollziehbar" not in found]
    assert missed == [], found
    assert f"functions.php:{allowed} " not in found


@pytest.mark.parametrize("declaration", [
    "final class Promo_Tool { public function register_widget() {} }",
    "if (!function_exists('register_widget')) { function register_widget() {} }",
    "function bioco_declares() { function register_widget() {} }",
    # Without braces PHP allows a declaration only between a colon and an end keyword.
    "if (false): function register_widget() {} endif;",
    "if (true): elseif (false): function register_widget() {} endif;",
    "if (true): else: function register_widget() {} endif;",
    "if (false): if (true): endif; function register_widget() {} endif;",
    "while (false): function register_widget() {} endwhile;",
    "for (; false;): function register_widget() {} endfor;",
    "foreach ([] as $x): function register_widget() {} endforeach;",
    "switch (1): case 2: function register_widget() {} endswitch;",
    "if (false): declare(ticks=1): function register_widget() {} enddeclare; endif;",
    "declare(ticks=1): function register_widget() {} enddeclare;",
], ids=["method", "conditional", "nested", "if", "elseif", "else", "after-inner-if", "while", "for", "foreach", "switch",
        "declare-in-if", "declare"])
def test_other_declaration_does_not_excuse_an_unknown_registration(tree, one_state, declaration):
    path = tree / THEME / "functions.php"
    _append(path, declaration)
    line = _append(path, "if (isset($_GET['promo'])) register_widget('Promo_Widget');")
    found = violations(tree)
    assert any(f"register_widget in themes/bioco-divi/functions.php:{line} wurde in keinem" in text for text in found), found


@pytest.mark.parametrize("code", [
    "namespace Promo; function register_widget() {}", "namespace Promo { function register_widget() {} }",
], ids=["statement", "block"])
def test_namespaced_function_does_not_excuse_an_unknown_registration(tree, one_state, code):
    (tree / THEME / "tool.php").write_text(f"<?php\n{code}\n")
    line = _append(tree / THEME / "functions.php", "if (isset($_GET['promo'])) register_widget('Promo_Widget');")
    assert any(f"register_widget in themes/bioco-divi/functions.php:{line} " in text for text in violations(tree))


def test_owned_function_with_a_registration_like_name_is_accepted(tree):
    _append(tree / THEME / "functions.php", """
if (true): $x = 1; endif;
if (true) { $x = 2; }
#[Deprecated]
function add_bioco_note() {}
if (isset($_GET['promo'])) add_bioco_note();""")
    assert violations(tree) == []


def test_php_in_a_file_with_another_extension_fails(tree, one_state):
    (tree / THEME / "promo.inc").write_text("<?php add_shortcode('promo', fn() => 'Neu');")
    assert any("themes/bioco-divi/promo.inc" in text for text in violations(tree))


def test_ordinary_local_closures_and_callable_parameters_are_accepted(tree):
    _append(tree / THEME / "functions.php", """
function bioco_local(array $rows, callable $check, ?Closure $other = null) {
    $wrap = static fn($text) => '<b>' . $text . '</b>';
    $name = 'trim';
    return array_map(static function ($row) use ($wrap, $check, $name) { return $check($row) ? $wrap($name($row)) : ''; }, $rows);
}""")
    assert violations(tree) == []


def test_loop_must_register_exactly_its_data_source(tree):
    """A new module without registration, and a registration without data."""
    module = tree / CORE / "native-modules/promo"
    module.mkdir()
    (module / "module.json").write_text('{"name": "bioco-divi/promo"}')
    found = violations(tree)
    assert len(found) == 1 and "register_module" in found[0] and "divi-module:bioco-divi/promo" in found[0], found


def test_changed_code_around_a_loop_needs_a_new_review(tree):
    _replace(tree / CORE / "includes/design-system.php", "foreach (['header', 'footer'] as $slot) {",
             "foreach (getenv('X') ? ['header', 'footer', 'body'] : ['header', 'footer'] as $slot) {")
    found = violations(tree)
    assert len(found) == 2 and all("umgebende Code wurde geändert" in text for text in found), found


def test_fingerprint_covers_the_head_of_a_loop_without_braces(tree):
    """Otherwise its data source could change without a new review."""
    path = tree / THEME / "functions.php"
    code = "foreach (['a'] as $tag): $x = 1; add_shortcode($tag, '__return_true'); endforeach;"

    def fingerprint():
        sites = visible_elements._observe(tree)[1]
        return next(site["fingerprint"] for site in sites if site["file"].endswith("functions.php") and site["type"] == "dynamic")

    _append(path, code)
    before = fingerprint()
    _replace(path, "foreach (['a'] as", "foreach (getenv('X') ? ['b'] : ['a'] as")
    assert fingerprint() != before


def test_reviewed_sites_need_a_reason_and_must_exist(record):
    record["dynamic_sites"][0]["reason"] = record["opaque_calls"][0]["reason"] = ""
    record["dynamic_sites"].append({"file": "x.php", "function": "add_filter", "target": "$x", "reason": "x"})
    record["opaque_calls"].append({"file": "y.php", "function": "$y()", "calls": 1, "reason": "y"})
    found = violations(record=record)
    assert len(found) == 4 and sum("nicht nachvollziehbar" in text for text in found) == 2, found
    assert sum("gibt es nicht mehr" in text for text in found) == 2, found


# --- Side effects of the observed code --------------------------------------


@pytest.mark.parametrize("code,expected", [
    ("file_put_contents('{target}', 'x');", "file_put_contents"),
    ("try {{ fopen('{target}', 'w'); }} catch (Throwable $e) {{}}", "fopen"),
    ("add_action('wp', function () {{ copy(__FILE__, '{target}'); }});", "copy"),
    ("(new SplFileObject('{target}', 'w'))->fwrite('x');", "SplFileObject"),
    ("shell_exec('touch {target}');", "shell_exec"),
    ("fsockopen('127.0.0.1', 9);", "fsockopen"),
    ("mail('a@example.test', 'x', 'x');", "mail"),
    ("add_action('wp', fn() => wp_mail('a@example.test', 'x', 'x'));", "wp_mail"),
    ("add_action('wp', fn() => wp_remote_get('https://example.test'));", "wp_remote_get"),
    ("add_action('wp', function () {{ exit; }});", "ended the process"),
], ids=["file_put_contents", "fopen", "copy", "SplFileObject", "shell_exec", "fsockopen", "mail", "wp_mail",
        "wp_remote_get", "exit"])
def test_side_effect_stops_the_check(tree, tmp_path, one_state, code, expected):
    target = tmp_path / "written"
    _append(tree / THEME / "functions.php", code.format(target=target))
    with pytest.raises(RuntimeError, match=expected):
        violations(tree)
    assert not target.exists()


def test_link_out_of_the_owned_code_stops_the_check(tree, tmp_path, one_state):
    """Copying would otherwise place the target within reach of PHP."""
    (tmp_path / "private").mkdir()
    secret = tmp_path / "private/secret.php"
    secret.write_text("<?php // geheim")
    link = tree / THEME / "secret.php"
    for target in (secret, secret.parent, Path("../../../../.env")):
        link.symlink_to(target)
        with pytest.raises(RuntimeError, match=r"secret\.php verweist auf .*ausserhalb"):
            violations(tree)
        link.unlink()
    link.symlink_to("functions.php")
    assert any("template:bioco-divi/secret.php" in text for text in violations(tree))


def test_observation_is_repeatable_and_free_of_temporary_paths(tree, one_state):
    first, second = visible_elements._observe(tree), visible_elements._observe(tree)
    assert first == second
    assert str(Path(visible_elements.tempfile.gettempdir())) not in str(first)


def test_endless_code_is_stopped(tree, one_state, monkeypatch):
    monkeypatch.setattr(visible_elements, "TIMEOUT", 0.5)
    _append(tree / THEME / "functions.php", "while (true);")
    with pytest.raises(RuntimeError, match="abgebrochen"):
        violations(tree)


# --- The record itself -----------------------------------------------------

def test_removed_element_leaves_a_stale_entry_that_fails(tree):
    shutil.rmtree(tree / CORE / "blocks/banner")
    found = violations(tree)
    assert len(found) == 1 and "block:bioco/banner" in found[0] and "gibt es nicht mehr" in found[0], found


def test_entry_naming_the_wrong_file_fails(record):
    _entry(record, "block:bioco/hero")["source"] = "mu-plugins/bioco-core/elsewhere.php"
    found = violations(record=record)
    assert len(found) == 1 and "block:bioco/hero" in found[0] and "elsewhere.php" in found[0], found


@pytest.mark.parametrize("issue", [None, "", "#", "später", "214"],
                         ids=["missing", "empty", "no-number", "word", "no-hash"])
def test_exception_without_issue_reference_fails(record, issue):
    entry = _entry(record, "block:bioco/hero")
    if issue is None:
        del entry["issue"]
    else:
        entry["issue"] = issue
    found = violations(record=record)
    assert len(found) == 1 and "block:bioco/hero" in found[0] and "Issue-Verweis" in found[0], found


@pytest.mark.parametrize("since", [None, "bald", "2026-13-01"], ids=["missing", "word", "month-13"])
def test_exception_without_valid_date_fails(record, since):
    _entry(record, "block:bioco/hero")["since"] = since
    found = violations(record=record)
    assert len(found) == 1 and "block:bioco/hero" in found[0] and "Datum" in found[0], found


def test_new_exception_fails_even_with_issue_and_date(tree, record):
    _append(tree / THEME / "functions.php", "add_shortcode('bioco_promo', fn() => 'Neu');")
    record["elements"] = sorted(record["elements"] + [PROMO], key=lambda item: item["id"])
    found = violations(tree, record)
    assert any("shortcode:bioco_promo: neue Ausnahme" in text for text in found), found


def test_swapping_an_old_exception_for_a_new_one_fails(tree, record):
    """The count stays the same; the identity does not."""
    _append(tree / THEME / "functions.php", "add_shortcode('bioco_promo', fn() => 'Neu');")
    header = _entry(record, "template:bioco-divi/header.php")
    header.update(owner="record", reason="Angeblich ein Datensatz.")
    del header["issue"], header["since"]
    record["reclassified"] = [_move("template:bioco-divi/header.php", "record")]
    record["elements"] = sorted(record["elements"] + [PROMO], key=lambda item: item["id"])
    found = violations(tree, record)
    assert len(found) == 1 and "shortcode:bioco_promo: neue Ausnahme" in found[0], found


def test_extending_the_frozen_list_fails(monkeypatch, tmp_path):
    frozen = json.loads(visible_elements.FROZEN.read_text())
    frozen["ids"].append("shortcode:bioco_promo")
    copied = tmp_path / "exceptions-frozen.json"
    copied.write_text(json.dumps(frozen))
    monkeypatch.setattr(visible_elements, "FROZEN", copied)
    found = violations()
    assert len(found) == 1 and "eingefroren" in found[0], found


@pytest.mark.parametrize("element,owner", [
    ("template:bioco-divi/header.php", "record"),
    (f"hook:wp_enqueue_scripts:closure({CORE.removeprefix('web/app/')}/includes/consent.php)", "not_visible"),
], ids=["record", "not_visible"])
def test_reclassified_exception_needs_a_reason_and_an_issue(record, monkeypatch, element, owner):
    monkeypatch.setattr(visible_elements, "EXCEPTION_LIMIT", visible_elements.EXCEPTION_LIMIT - 1)
    entry = _entry(record, element)
    entry.update(owner=owner, reason="Eine Begründung am Element allein genügt nicht.")
    del entry["issue"], entry["since"]
    for incomplete in (None, {"reason": " "}, {"issue": "später"}, {"to": "exception"}):
        record["reclassified"] = [] if incomplete is None else [_move(element, owner) | incomplete]
        found = violations(record=record)
        assert len(found) == 1 and element in found[0] and "reclassified" in found[0], found
    record["reclassified"] = [_move(element, owner)]
    assert violations(record=record) == []


def test_outdated_reclassification_fails(record):
    record["reclassified"] = [_move("block:bioco/hero", "record")]
    found = violations(record=record)
    assert len(found) == 1 and "block:bioco/hero" in found[0] and "überholt" in found[0], found


def test_resolved_exception_must_lower_the_limit(record):
    entry = _entry(record, "divi-module:bioco-divi/gallery")
    entry["owner"] = "divi"
    del entry["issue"], entry["since"]
    record["reclassified"] = [_move("divi-module:bioco-divi/gallery", "divi")]
    found = violations(record=record)
    assert len(found) == 1 and "Obergrenze" in found[0] and "senken" in found[0], found


@pytest.mark.parametrize("element,owner", [
    ("block:bioco/hero", "divi"), ("shortcode:bioco_utility_query", "divi"),
    ("block:bioco/hero", "not_visible"), ("template:bioco-divi/header.php", "not_visible"),
    ("block:bioco/hero", "egal"),
], ids=["block-divi", "shortcode-divi", "block-not_visible", "template-not_visible", "unknown"])
def test_owner_class_must_fit_the_kind(record, element, owner):
    _entry(record, element)["owner"] = owner
    assert any(element in text and "Eigentümer" in text for text in violations(record=record))


def _record_as_not_visible(record, found):
    """Give every new hook the wrong owner."""
    new = [text for text in found if "hat keinen Eigentümer" in text]
    record["elements"] = sorted(record["elements"] + [{
        "id": text.split(" (")[0], "kind": "hook", "source": "themes/bioco-divi/functions.php", "owner": "not_visible",
        **({"fingerprint": text.split('"fingerprint": "')[1][:12]} if '"fingerprint"' in text else {}),
    } for text in new], key=lambda item: item["id"])
    return len(new)


# Each of these changes the page. None may be recorded as `not_visible`.
VISIBLE_CALLBACKS = [
    "add_action('wp_footer', function ($unused = 1) { echo '<h2>Neu</h2>'; });",
    "add_action('wp_footer', function () { echo 'Visible probe'; });",
    "add_action('wp_body_open', function () { if (get_option('promo')) echo 'Neu'; });",
    "add_action('get_header', function () { if (is_singular('event')) echo '<h2>Neu</h2>'; });",
    "add_action('get_footer', function () { if (is_404()) wp_die('<h2>Neu</h2>'); });",
    "add_action('unknown_hook', function () { if (is_unknown_plugin_active()) echo 'Neu'; });",
    "add_filter('the_title', function ($title) { return $title . '<b>Neu</b>'; });",
    "add_filter('the_title', function () { return 'Visible probe'; });",
    "add_filter('the_title', function ($title, $id) { return $id === 1 && in_the_loop() ? 'Neu' : $title; }, 10, 2);",
    "add_filter('the_title', function () { return ''; });",
    "add_filter('the_title', 'strrev');",
    "add_filter('the_excerpt', function ($text) { return $text . ' Neu'; });",
    "add_filter('widget_text', function ($text) { return str_replace('Sicht', 'Neu', $text); });",
    "add_filter('nav_menu_item_title', function ($title, $item) { return $item->object === 'page' ? 'Neu' : $title; }, 10, 2);",
    "add_filter('wp_nav_menu_items', function ($items) { return $items . '<li>Neu</li>'; });",
    "add_filter('wp_nav_menu_objects', function ($items) { $items[0]->title = 'Neu'; return $items; });",
    "add_filter('render_block_core/paragraph', function ($html) { return $html . 'Neu'; });",
    "add_filter('unknown_text', function ($text) { return $text . ' Neu'; });",
]


def test_callback_that_changes_the_page_cannot_be_not_visible(tree, record, observed_once):
    lines = [_append(tree / THEME / "functions.php", code) for code in VISIBLE_CALLBACKS]
    assert _record_as_not_visible(record, violations(tree)) == len(VISIBLE_CALLBACKS)
    found = "\n".join(violations(tree, record))
    missed = [code for code, line in zip(VISIBLE_CALLBACKS, lines)
              if f"functions.php:{line}) gibt Text aus oder verändert ihn" not in found]
    assert missed == [], found


def test_callback_that_leaves_the_page_alone_can_be_not_visible(tree, record, observed_once):
    harmless = [
        "add_action('wp_footer', function () { wp_enqueue_script('bioco-x'); echo \"\\n\"; });",
        "add_filter('the_title', function ($title) { return $title; });",
        "add_filter('the_content', function ($html) { return is_404() ? trim($html) : $html; });",
        "add_filter('body_class', function ($classes) { $classes[] = 'neu'; return $classes; });",
    ]
    for code in harmless:
        _append(tree / THEME / "functions.php", code)
    assert _record_as_not_visible(record, violations(tree)) == len(harmless)
    assert violations(tree, record) == []


def test_static_method_named_in_a_string_is_observed(tree, record, observed_once):
    path = tree / THEME / "functions.php"
    _append(path, """
final class Bioco_Promo {
    public static function title($title) { return $title . ' Neu'; }
    public static function same($title) { return $title; }
    public static function footer($unused = 1) { echo 'Neu'; }
}""")
    visible = [_append(path, "add_filter('the_title', 'Bioco_Promo::title');"),
               _append(path, "add_action('wp_footer', 'Bioco_Promo::footer');")]
    _append(path, "add_filter('the_title', '\\\\Bioco_Promo::same');")
    missing = _append(path, "add_action('wp_login', 'Bioco_Missing::login');")
    assert _record_as_not_visible(record, violations(tree)) == 4
    found = violations(tree, record)
    assert len(found) == 3, found
    for line in visible:
        assert any(f"functions.php:{line}) gibt Text aus" in text for text in found), found
    assert any(f"functions.php:{missing}) bricht" in text for text in found), found


def test_callback_that_shows_something_only_once_is_visible(tree, record, observed_once):
    """The recorder learns about some WordPress functions while a callback runs, then repeats the call."""
    callbacks = [
        "add_action('wp_footer', function () { static $sent; if (!$sent) { $sent = true; echo 'Neu'; } get_bloginfo('name'); });",
        "add_action('wp_footer', function () { static $sent; if (!$sent) { $sent = true; echo 'Neu'; } "
        "$f = 'get_unknown_info'; $f('name'); });",
        "add_filter('the_title', function ($title) { static $sent; if ($sent) return $title; $sent = true; "
        "return $title . get_bloginfo('name') . ' Neu'; });",
    ]
    lines = [_append(tree / THEME / "functions.php", code) for code in callbacks]
    assert _record_as_not_visible(record, violations(tree)) == len(callbacks)
    found = "\n".join(violations(tree, record))
    assert [code for code, line in zip(callbacks, lines) if f"functions.php:{line}) gibt Text aus" not in found] == [], found


def test_callback_that_fails_for_one_kind_of_input_is_not_proven(tree, record, observed_once):
    _append(tree / THEME / "functions.php",
            "add_filter('bloginfo', function ($text, $show) { if ($show === 'name') throw new Exception(); return $text; }, 10, 2);")
    assert _record_as_not_visible(record, violations(tree)) == 1
    found = violations(tree, record)
    assert len(found) == 1 and "hook:bloginfo" in found[0] and "nicht prüfbar" in found[0], found


def test_changed_closure_needs_a_new_review(tree):
    _replace(tree / CORE / "includes/design-system.php", BODY, BODY + " echo '<h2>Neu</h2>';")
    found = violations(tree)
    assert len(found) == 1 and "wurde geändert" in found[0] and "template_before_body" in found[0], found


def test_reformatted_closure_keeps_its_fingerprint(tree):
    _replace(tree / CORE / "includes/design-system.php", BODY, "\n        " + BODY + " // Kommentar\n")
    assert violations(tree) == []


def test_changed_space_inside_a_string_changes_the_fingerprint(tree):
    _replace(tree / CORE / "includes/design-system.php", BODY, BODY.replace("<main id", "<main  id"))
    found = violations(tree)
    assert len(found) == 1 and "wurde geändert" in found[0], found


def test_divi_owner_needs_a_content_field_in_the_editor(tree, record):
    module = tree / CORE / "form-composition/form-value/module.json"
    metadata = json.loads(module.read_text())
    metadata["attributes"] = {"module": metadata["attributes"]["module"]}
    module.write_text(json.dumps(metadata))
    found = violations(tree)
    assert len(found) == 1 and "divi-module:bioco-divi/form-value" in found[0] and "Inhaltsfeld" in found[0], found


def test_message_names_the_owner_that_fits_the_kind(tree, one_state):
    module = tree / CORE / "native-modules/promo"
    module.mkdir()
    (module / "module.json").write_text('{"name": "bioco-divi/promo"}')
    path = tree / THEME / "functions.php"
    _append(path, "ET\\Builder\\Packages\\ModuleLibrary\\ModuleRegistration::register_module("
                  "__DIR__ . '/../../mu-plugins/bioco-core/native-modules/promo');")
    _append(path, "add_shortcode('promo', fn() => 'Neu');")
    _append(path, "add_action('admin_footer', 'promo_admin');")
    _append(path, "add_action('wp_footer', function () { echo 'Neu'; });")
    _append(path, "add_action('wp_login', 'promo_login');")
    expected = {
        "divi-module:bioco-divi/promo": 'Mit "owner": "divi" eintragen',
        "shortcode:promo": "Als Divi-Modul bauen",
        "hook:admin_footer:promo_admin": "Verwaltungs-Hook",
        "hook:wp_footer:closure(themes/bioco-divi/functions.php)": "Inhalt in ein Divi-Modul verlegen",
        "hook:wp_login:promo_login": '"owner": "not_visible" eintragen, oder "record"',
    }
    found = {text.split(" (")[0]: text for text in violations(tree) if "hat keinen Eigentümer" in text}
    assert found.keys() == expected.keys()
    for name, advice in expected.items():
        assert advice in found[name] and "tests/visible_elements/owners.json" in found[name], found[name]
        assert "tests/README.md" in found[name], found[name]


def test_an_element_cannot_have_two_owners(record):
    record["elements"].append(dict(_entry(record, "block:bioco/hero"), owner="record"))
    assert any("block:bioco/hero" in text and "mehrfach" in text for text in violations(record=record))


def test_record_stays_sorted_for_review(record):
    record["elements"].reverse()
    assert any("sortiert" in text for text in violations(record=record))


# --- Comparison with the base branch ---------------------------------------

def test_exceptions_only_shrink_against_the_base_branch():
    base_ref = os.environ.get("GITHUB_BASE_REF")
    try:
        found = history.regressions(visible_elements.ROOT, base_ref)
    except history.NoBase as error:
        if base_ref:
            pytest.fail(f"Kein Vergleich mit dem Basis-Branch möglich: {error}")
        # check-required-tests.py rejects this skip.
        pytest.skip(f"Kein Vergleich mit dem Basis-Branch möglich: {error}")
    assert found == []


class Repository:
    """A clone whose origin/wordpress holds one exception and one retired exception."""

    def __init__(self, root):
        self.root = root
        self.lists = {history.FROZEN: {"ids": ["a", "b"]},
                      history.OWNERS: {"reclassified": [], "elements": [{"id": "a", "owner": "exception"}]}}
        self.git("init", "-q", "-b", "work")
        self.commit("start")
        self.commit("base")
        self.git("update-ref", "refs/remotes/origin/wordpress", "HEAD")

    def git(self, *arguments):
        identity = ["-c", "user.name=Test", "-c", "user.email=test@example.test", "-c", "commit.gpgsign=false"]
        subprocess.run(["git", "-C", str(self.root), *identity, *arguments], check=True, capture_output=True)

    def write(self):
        for path, content in self.lists.items():
            (self.root / path).parent.mkdir(parents=True, exist_ok=True)
            (self.root / path).write_text(json.dumps(content))

    def commit(self, message):
        self.write()
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", message)


@pytest.fixture
def repository(tmp_path):
    root = tmp_path / "repository"
    root.mkdir()
    return Repository(root)


def _gain(lists):
    lists[history.FROZEN]["ids"].append("c")


def _return(lists):
    lists[history.OWNERS]["elements"].append({"id": "b", "owner": "exception"})


def _relabel(lists):
    lists[history.OWNERS]["elements"][0]["owner"] = "record"


@pytest.mark.parametrize("change,expected", [
    (_gain, "c: neu in der eingefrorenen Liste"), (_return, "b: Ausnahme, die im Basis-Branch keine ist"),
    (_relabel, "a: im Basis-Branch Ausnahme, jetzt record"),
], ids=["frozen-list-grows", "retired-exception-returns", "exception-relabelled"])
def test_growth_against_the_base_branch_fails(repository, change, expected):
    change(repository.lists)
    repository.write()
    uncommitted = history.regressions(repository.root)
    repository.commit("change")
    assert len(uncommitted) == 1 and expected in uncommitted[0], uncommitted
    assert history.regressions(repository.root) == uncommitted
    # After the merge the previous commit is the base.
    repository.git("update-ref", "refs/remotes/origin/wordpress", "HEAD")
    assert history.regressions(repository.root) == uncommitted


def test_removed_or_explained_exception_passes_against_the_base_branch(repository):
    _relabel(repository.lists)
    repository.lists[history.OWNERS]["reclassified"] = [_move("a", "record")]
    repository.commit("explained")
    assert history.regressions(repository.root) == []
    repository.lists[history.OWNERS] = {"reclassified": [], "elements": []}
    repository.commit("removed")
    assert history.regressions(repository.root) == []


def test_pull_request_is_compared_with_the_base_it_merges_into(repository):
    """Actions checks out only the merge commit and its parents, without origin/wordpress."""
    repository.git("checkout", "-q", "-b", "pull")
    _return(repository.lists)
    repository.commit("change")
    repository.git("checkout", "-q", "work")
    repository.git("commit", "-q", "--allow-empty", "-m", "base moved")
    repository.git("merge", "-q", "--no-ff", "-m", "merge", "pull")
    shallow = repository.root.parent / "shallow"
    for depth in (2, 1):
        subprocess.run(["git", "clone", "-q", "--depth", str(depth), f"file://{repository.root}", str(shallow)],
                       check=True, capture_output=True)
        if depth == 2:
            found = history.regressions(shallow, "wordpress")
            assert len(found) == 1 and "b: Ausnahme" in found[0], found
            shutil.rmtree(shallow)
    with pytest.raises(history.NoBase, match="origin/wordpress fehlt"):
        history.regressions(shallow, "wordpress")


def test_missing_base_is_reported_and_a_base_without_the_guard_is_not(repository):
    repository.git("update-ref", "-d", "refs/remotes/origin/wordpress")
    with pytest.raises(history.NoBase, match="git fetch"):
        history.regressions(repository.root)
    repository.git("rm", "-rq", "tests")
    repository.git("commit", "-q", "-m", "before the guard")
    repository.git("update-ref", "refs/remotes/origin/wordpress", "HEAD")
    repository.commit("introduction")
    assert history.regressions(repository.root) == []


# --- Required tests --------------------------------------------------------

def test_record_names_this_guard():
    assert THIS_TEST in load_record()["guard_tests"]


def test_guard_missing_from_the_required_list_fails():
    found = violations(required_modules=["tests/test_wordpress_pr_gates.py"])
    assert len(found) == 1 and THIS_TEST in found[0] and "Pflichtliste" in found[0], found


def test_record_without_guard_tests_fails(record):
    record["guard_tests"] = []
    assert any("guard_tests" in text for text in violations(record=record))
