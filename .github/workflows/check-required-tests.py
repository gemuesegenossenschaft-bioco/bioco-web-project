#!/usr/bin/env python3
"""Fail closed when required PR coverage is absent, skipped or failed."""

import argparse
import json
from pathlib import Path
from xml.etree import ElementTree as ET

DEFAULT_POLICY = Path(__file__).with_name('wordpress-required-tests.json')
# Required by name, whatever the policy file says (#307). Editing the policy or
# deleting the module cannot drop them.
MANDATORY_TESTS = {
    'tests/test_wordpress_visible_elements.py': (
        'test_every_visible_element_has_one_recorded_owner',
        'test_unchanged_copy_is_clean_so_the_cases_below_fail_for_their_own_reason',
        'test_new_shortcode_fails_with_name_and_location',
        'test_new_content_filter_fails_with_name_and_location',
        'test_content_filter_registered_during_the_request_fails',
        'test_second_closure_on_a_recorded_hook_fails',
        'test_new_acf_block_without_divi_module_fails_with_name_and_location',
        'test_new_acf_block_registered_in_php_fails',
        'test_new_divi_module_and_template_file_fail',
        'test_plugin_added_to_the_deployed_loader_is_observed',
        'test_unknown_registration_function_fails_with_location',
        'test_output_while_loading_stops_the_check',
        'test_filter_added_inside_an_existing_divi_callback_fails',
        'test_filter_added_inside_any_new_callback_fails',
        'test_filter_added_while_a_shortcode_renders_fails',
        'test_shortcode_behind_a_request_state_fails_by_name',
        'test_registration_call_that_no_state_reaches_fails_with_location',
        'test_second_call_on_the_same_line_cannot_hide',
        'test_side_effect_stops_the_check',
        'test_endless_code_is_stopped',
        'test_removed_element_leaves_a_stale_entry_that_fails',
        'test_entry_naming_the_wrong_file_fails',
        'test_exception_without_issue_reference_fails',
        'test_exception_without_valid_date_fails',
        'test_new_exception_fails_even_with_issue_and_date',
        'test_swapping_an_old_exception_for_a_new_one_fails',
        'test_extending_the_frozen_list_fails',
        'test_relabelled_exception_needs_a_reason',
        'test_resolved_exception_must_lower_the_limit',
        'test_owner_class_must_fit_the_kind',
        'test_callback_that_prints_markup_cannot_be_not_visible',
        'test_changed_closure_needs_a_new_review',
        'test_reformatted_closure_keeps_its_fingerprint',
        'test_an_element_cannot_have_two_owners',
        'test_record_stays_sorted_for_review',
        'test_record_names_this_guard',
        'test_guard_missing_from_the_required_list_fails',
        'test_record_without_guard_tests_fails',
    ),
}


def check(policy, reports, mandatory=None):
    mandatory = mandatory or {}
    required = {path.removesuffix('.py').replace('/', '.'): path
                for path in [*policy['required_modules'], *mandatory]}
    exemptions = set(policy['operator_only_nodes'])
    outcomes = {}
    errors = []
    for report in reports:
        try:
            tree = ET.parse(report)
        except (OSError, ET.ParseError) as error:
            errors.append(f'missing or malformed report {report}: {error}')
            continue
        for case in tree.iter('testcase'):
            classname = case.get('classname', '')
            for module, path in required.items():
                if classname != module and not classname.startswith(module + '.'):
                    continue
                class_suffix = classname[len(module):].lstrip('.')
                name = case.get('name', '')
                node = path + '::' + (class_suffix.replace('.', '::') + '::' if class_suffix else '') + name
                status = ('failed' if case.find('failure') is not None or case.find('error') is not None
                          else 'skipped' if case.find('skipped') is not None else 'passed')
                outcomes.setdefault(module, {}).setdefault(node, set()).add(status)
    for module, path in required.items():
        cases = {node: statuses for node, statuses in outcomes.get(module, {}).items()
                 if node not in exemptions}
        if not cases:
            errors.append(f'missing required module: {path}')
        elif not any('passed' in statuses for statuses in cases.values()):
            errors.append(f'entire required module skipped or failed: {path}')
        for node, statuses in cases.items():
            if 'failed' in statuses:
                errors.append(f'failed required test: {node}')
            elif 'passed' not in statuses:
                errors.append(f'skipped required test: {node}')
        executed = {node.removeprefix(path + '::').split('[')[0] for node in cases}
        for name in mandatory.get(path, ()):
            if name not in executed:
                errors.append(f'missing mandatory test: {path}::{name}')
    for node in sorted(exemptions):
        print(f'operator follow-up (not CI evidence): {node}')
    if errors:
        for error in errors:
            print(f'ERROR: {error}')
        return 1
    print(f'Required coverage passed: {len(required)} modules, {len(reports)} reports')
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--policy', type=Path, default=DEFAULT_POLICY,
                        help='test fixtures only: replaces the policy and the mandatory tests')
    parser.add_argument('reports', type=Path, nargs='+')
    args = parser.parse_args()
    return check(json.loads(args.policy.read_text()), args.reports,
                 MANDATORY_TESTS if args.policy == DEFAULT_POLICY else None)


if __name__ == '__main__':
    raise SystemExit(main())
