"""Every visible element has one recorded owner (#307).

Seam: `visible_elements.violations`. The first test judges the real tree. The
others apply one controlled violation to a temporary copy of the tree or to a
copy of the record, and require exactly the matching complaint.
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
def record():
    return copy.deepcopy(load_record())


def _append(path: Path, code: str) -> int:
    """Append PHP and return the line on which it starts."""
    text = path.read_text().rstrip("\n") + "\n"
    path.write_text(text + code + "\n")
    return text.count("\n") + 1


def _entry(record, element_id):
    return next(entry for entry in record["elements"] if entry["id"] == element_id)


def test_every_visible_element_has_one_recorded_owner():
    assert violations() == []


def test_unchanged_copy_is_clean_so_the_cases_below_fail_for_their_own_reason(tree):
    assert violations(tree) == []


# --- New registrations -----------------------------------------------------

def test_new_shortcode_fails_with_name_and_location(tree):
    path = tree / CORE / "includes/design-system.php"
    line = _append(path, "add_action('init', function () { add_shortcode('bioco_promo', fn() => '<h2>Neu</h2>'); });")
    found = violations(tree)
    assert any("shortcode:bioco_promo" in text and f"includes/design-system.php:{line}" in text for text in found), found


@pytest.mark.parametrize("source", [f"{CORE}/includes/record-layout-runtime.php", f"{THEME}/functions.php"])
@pytest.mark.parametrize("callback,name", [
    ("'bioco_append_section'", "bioco_append_section"),
    ("static fn($html) => $html . '<section>Neu</section>'", "closure("),
])
def test_new_content_filter_fails_with_name_and_location(tree, source, callback, name):
    line = _append(tree / source, "function bioco_append_section($html) { return $html . '<section>Neu</section>'; }"
                   f" add_filter('the_content', {callback}, 50);")
    found = violations(tree)
    assert len(found) == 1, found
    assert f"hook:the_content:{name}" in found[0]
    assert f"{source.removeprefix('web/app/')}:{line}" in found[0]


def test_content_filter_registered_during_the_request_fails(tree):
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


def test_new_acf_block_registered_in_php_fails(tree):
    _append(tree / CORE / "includes/helpers.php",
            "add_action('acf/init', function () { acf_register_block_type(['name' => 'promo']); });")
    assert any("block:acf/promo" in text for text in violations(tree))


def test_new_divi_module_and_template_file_fail(tree):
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


def test_plugin_added_to_the_deployed_loader_is_observed(tree):
    plugin = tree / "web/app/mu-plugins/bioco-promo"
    plugin.mkdir()
    (plugin / "bioco-promo.php").write_text("<?php add_shortcode('bioco_promo', fn() => 'Neu');")
    loader = tree / "deploy/bioco-mu-loader.php"
    text = loader.read_text()
    loader.write_text(text.replace("    'bioco-import/bioco-import.php',",
                                   "    'bioco-import/bioco-import.php',\n    'bioco-promo/bioco-promo.php',"))
    assert any("shortcode:bioco_promo" in text for text in violations(tree))


def test_unknown_registration_function_stops_the_check(tree):
    _append(tree / THEME / "functions.php", "register_widget('Bioco_Promo');")
    with pytest.raises(RuntimeError, match="register_widget"):
        violations(tree)


def test_output_while_loading_stops_the_check(tree):
    _append(tree / THEME / "functions.php", "echo '<p>Neu</p>';")
    with pytest.raises(RuntimeError, match="prints while it is being loaded"):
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
    entry = {"id": "shortcode:bioco_promo", "kind": "shortcode", "source": "themes/bioco-divi/functions.php",
             "owner": "exception", "issue": "#214", "since": "2027-01-15"}
    record["elements"] = sorted(record["elements"] + [entry], key=lambda item: item["id"])
    found = "\n".join(violations(tree, record))
    assert "nach dem Stichtag" in found
    assert "Obergrenze" in found
    # Backdating the entry still exceeds the limit.
    entry["since"] = visible_elements.EXCEPTIONS_FROZEN_ON
    found = violations(tree, record)
    assert len(found) == 1 and "Obergrenze" in found[0], found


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
