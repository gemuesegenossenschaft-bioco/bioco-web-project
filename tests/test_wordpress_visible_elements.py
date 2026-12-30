"""Every visible element has one recorded owner (#307).

Seam: `visible_elements.violations`. The first test judges the real tree. The
others apply one controlled violation to a temporary copy of the tree or to a
copy of the record, and require the matching complaint.
`check-required-tests.py` requires every test in this file by name.
"""
import copy
import json
import shutil
from pathlib import Path

import pytest

import visible_elements
from visible_elements import load_record, violations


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
    """For planted code that behaves the same in every state. Saves 12 PHP processes."""
    monkeypatch.setattr(visible_elements, "STATES", {"Seite, anonym": visible_elements.STATES["Seite, anonym"]})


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
])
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
    _append(tree / CORE / "includes/native-modules.php",
            "add_action('init', fn() => ET\\Builder\\Packages\\ModuleLibrary\\ModuleRegistration::register_module("
            "__DIR__ . '/../native-modules/promo'));")
    (tree / THEME / "page.php").write_text("<h1>Neu</h1>")
    found = "\n".join(violations(tree))
    assert "divi-module:bioco-divi/promo" in found
    assert "template:bioco-divi/page.php" in found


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
    calls = [
        ("if (getenv('BIOCO_PROMO')) add_shortcode('bioco_promo', fn() => 'Neu');", "add_shortcode"),
        ("function bioco_never() { \\add_filter('the_content', 'x'); }", "add_filter"),
        ("if (!function_exists('et_setup_theme')) register_block_type(__DIR__);", "register_block_type"),
        ("call_user_func('add_shortcode', 'bioco_promo', fn() => 'Neu');", "'add_shortcode'"),
        ("$GLOBALS['x'] = fn() => $wp_filter['the_content'];", "$wp_filter"),
    ]
    lines = [_append(tree / THEME / "functions.php", code) for code, _ in calls]
    found = "\n".join(violations(tree))
    for (code, function), line in zip(calls, lines):
        assert f"{function} in themes/bioco-divi/functions.php:{line} wurde in keinem Zustand beobachtet" in found, code


def test_second_call_on_the_same_line_cannot_hide(tree, one_state):
    line = _append(tree / THEME / "functions.php",
                   "add_filter('body_class', '__return_empty_array'); if (getenv('X')) add_filter('the_content', 'x');")
    assert any(f"2-mal in themes/bioco-divi/functions.php:{line}" in text for text in violations(tree))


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
])
def test_side_effect_stops_the_check(tree, tmp_path, one_state, code, expected):
    target = tmp_path / "written"
    _append(tree / THEME / "functions.php", code.format(target=target))
    with pytest.raises(RuntimeError, match=expected):
        violations(tree)
    assert not target.exists()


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


@pytest.mark.parametrize("issue", [None, "", "#", "später", "214"])
def test_exception_without_issue_reference_fails(record, issue):
    entry = _entry(record, "block:bioco/hero")
    if issue is None:
        del entry["issue"]
    else:
        entry["issue"] = issue
    found = violations(record=record)
    assert len(found) == 1 and "block:bioco/hero" in found[0] and "Issue-Verweis" in found[0], found


@pytest.mark.parametrize("since", [None, "bald", "2026-13-01"])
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
])
def test_relabelled_exception_needs_a_reason(record, monkeypatch, element, owner):
    monkeypatch.setattr(visible_elements, "EXCEPTION_LIMIT", visible_elements.EXCEPTION_LIMIT - 1)
    entry = _entry(record, element)
    entry["owner"] = owner
    del entry["issue"], entry["since"]
    found = violations(record=record)
    assert len(found) == 1 and element in found[0] and "reason" in found[0], found
    entry["reason"] = "Für die Prüfung sichtbar begründet."
    assert violations(record=record) == []


def test_resolved_exception_must_lower_the_limit(record):
    entry = _entry(record, "divi-module:bioco-divi/gallery")
    entry["owner"] = "divi"
    del entry["issue"], entry["since"]
    found = violations(record=record)
    assert len(found) == 1 and "Obergrenze" in found[0] and "senken" in found[0], found


@pytest.mark.parametrize("element,owner", [
    ("block:bioco/hero", "divi"), ("shortcode:bioco_utility_query", "divi"),
    ("block:bioco/hero", "not_visible"), ("template:bioco-divi/header.php", "not_visible"),
    ("block:bioco/hero", "egal"),
])
def test_owner_class_must_fit_the_kind(record, element, owner):
    _entry(record, element)["owner"] = owner
    assert any(element in text and "Eigentümer" in text for text in violations(record=record))


def test_callback_that_prints_markup_cannot_be_not_visible(tree, record):
    path = tree / THEME / "functions.php"
    _append(path, """
        add_action('wp_footer', function ($unused = 1) { echo '<h2>Neu</h2>'; });
        add_filter('the_title', function ($title) { return $title . '<b>Neu</b>'; });
        add_action('get_header', function () { if (is_singular('event')) echo '<h2>Neu</h2>'; });
        add_action('get_footer', function () { if (is_404()) wp_die('<h2>Neu</h2>'); });
    """)
    new = [text for text in violations(tree) if "hat keinen Eigentümer" in text]
    assert len(new) == 4, new
    record["elements"] = sorted(record["elements"] + [{
        "id": text.split(" (")[0], "kind": "hook", "source": "themes/bioco-divi/functions.php",
        "owner": "not_visible", "fingerprint": text.split('fingerprint "')[1][:12],
    } for text in new], key=lambda item: item["id"])
    found = violations(tree, record)
    assert len(found) == 4 and all("gibt Markup aus" in text for text in found), found


def test_changed_closure_needs_a_new_review(tree):
    _replace(tree / CORE / "includes/design-system.php", BODY, BODY + " echo '<h2>Neu</h2>';")
    found = violations(tree)
    assert len(found) == 1 and "wurde geändert" in found[0] and "template_before_body" in found[0], found


def test_reformatted_closure_keeps_its_fingerprint(tree):
    _replace(tree / CORE / "includes/design-system.php", BODY, "\n        " + BODY + "\n")
    assert violations(tree) == []


def test_an_element_cannot_have_two_owners(record):
    record["elements"].append(dict(_entry(record, "block:bioco/hero"), owner="record"))
    assert any("block:bioco/hero" in text and "mehrfach" in text for text in violations(record=record))


def test_record_stays_sorted_for_review(record):
    record["elements"].reverse()
    assert any("sortiert" in text for text in violations(record=record))


# --- Required tests --------------------------------------------------------

def test_record_names_this_guard():
    assert THIS_TEST in load_record()["guard_tests"]


def test_guard_missing_from_the_required_list_fails():
    found = violations(required_modules=["tests/test_wordpress_pr_gates.py"])
    assert len(found) == 1 and THIS_TEST in found[0] and "Pflichtliste" in found[0], found


def test_record_without_guard_tests_fails(record):
    record["guard_tests"] = []
    assert any("guard_tests" in text for text in violations(record=record))
