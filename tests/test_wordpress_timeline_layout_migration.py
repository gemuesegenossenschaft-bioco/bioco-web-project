"""Saved native timeline: former import layout to the current one (#213).

The fixture is the composer output from before the change, so it does not depend
on the current defaults. Keep/Replace/Remove map: tests/README.md.
"""
import copy
import itertools
import json
import re
import subprocess
from pathlib import Path

import pytest

from test_wordpress_divi_static_layouts import _compose
from test_wordpress_editorial_layouts import HARNESS, walk
from test_wordpress_seed_warning_fixes import _wir_plan
from test_wordpress_verify_runtime import WP_SERIALIZER_STUB

ROOT = Path(__file__).parents[1]
THEME = ROOT / 'wordpress/web/app/themes/bioco-divi/style.css'
SAVED = json.loads((ROOT / 'tests/fixtures/timeline-saved-2026-10.json').read_text())


def php(script, payload):
    script = script.replace('WP_SERIALIZER', WP_SERIALIZER_STUB)
    result = subprocess.run(['php', '-r', script], cwd=ROOT, input=json.dumps(payload), text=True, capture_output=True, check=True)
    assert not result.stderr
    return json.loads(result.stdout)


def convert(blocks):
    return php(HARNESS.replace('bioco_import_editorial_content', 'bioco_import_timeline_layout_content'), blocks)


def controls(block):
    return block['attrs']['module']['decoration']


def without_layout(tree):
    tree = copy.deepcopy(tree)
    for block in walk([tree]):
        block['attrs'].get('module', {}).pop('decoration', None)
    return [(b['blockName'], b['attrs']) for b in walk([tree])]


def test_saved_import_layout_becomes_exactly_the_current_import_layout():
    plan = next(item for item in _wir_plan() if item['block'] == 'timeline')
    plan['values']['items'] = plan['values']['items'][:2]
    before = _compose({'block': 'rich-text', 'values': {'text': '<p>Vorher</p>'}})
    result = convert([before, SAVED])
    assert result['count'] == 1 and result['second'] == 0 and result['stable']
    assert result['blocks'][0]['attrs'] == before['attrs']
    expected = _compose(plan)
    assert [b['attrs'] for b in walk([result['blocks'][1]])] == [b['attrs'] for b in walk([expected])]


def test_added_reordered_and_restyled_entries_keep_everything_but_the_layout():
    saved = copy.deepcopy(SAVED)
    added = copy.deepcopy(saved['innerBlocks'][1])
    added['attrs']['module']['advanced']['htmlAttributes']['desktop']['value']['id'] = 'neu'
    added['innerBlocks'][0]['innerBlocks'][0]['attrs']['module']['decoration']['background']['desktop']['value']['color'] = '#8ab272'
    saved['innerBlocks'].append(added)
    saved['innerContent'].append(None)
    saved['innerBlocks'][1:3] = reversed(saved['innerBlocks'][1:3])
    saved['innerBlocks'][0]['innerBlocks'][0]['innerBlocks'][0]['attrs']['modulePreset'] = ['editor-preset']
    result = convert([saved])
    assert result['count'] == 1
    timeline = result['blocks'][0]
    assert without_layout(timeline) == without_layout(saved)
    assert controls(timeline['innerBlocks'][3]['innerBlocks'][0]['innerBlocks'][0])['background']['desktop']['value']['color'] == '#8ab272'


@pytest.mark.parametrize('width', ['820px', '1280px'])
def test_other_import_widths_stay(width):
    saved = copy.deepcopy(SAVED)
    for row in saved['innerBlocks']:
        controls(row)['sizing']['desktop']['value']['maxWidth'] = width
    result = convert([saved])
    assert result['count'] == 1 and result['second'] == 0
    for row in result['blocks'][0]['innerBlocks']:
        assert controls(row)['sizing']['desktop']['value'] == {'width': '80%', 'maxWidth': width, 'alignment': 'center'}


PARTS = {
    'section': lambda t: t,
    'header': lambda t: t['innerBlocks'][0],
    'item': lambda t: t['innerBlocks'][2],
    'badge': lambda t: t['innerBlocks'][2]['innerBlocks'][0],
    'content': lambda t: t['innerBlocks'][2]['innerBlocks'][1],
}
EDITS = {
    'sizing': {'maxWidth': '900px'},
    'spacing': {'margin': {'top': '40px'}},
    'layout': {'columnGap': '40px'},
    'border': {'styles': {'left': {'width': '7px'}}},
    'transform': {'translate': {'x': '9px'}},
    'position': {'mode': 'relative'},
}


def merge(target, change):
    for key, item in change.items():
        if isinstance(item, dict):
            merge(target.setdefault(key, {}), item)
        else:
            target[key] = item


def leaves(node, path=()):
    for key, item in node.items():
        if isinstance(item, dict):
            yield from leaves(item, path + (key,))
        else:
            yield path + (key,)


def php_many(trees):
    """One PHP process for a whole class of inputs."""
    script = HARNESS.split('try {')[0] + r"""
    $out = [];
    foreach (json_decode(stream_get_contents(STDIN), true) as $tree) {
        try { $out[] = ['count' => bioco_import_timeline_layout_content(serialize_blocks([$tree]))[1]]; }
        catch (RuntimeException $error) { $out[] = ['error' => $error->getMessage()]; }
    }
    echo json_encode($out);"""
    return php(script, trees)


@pytest.fixture(scope='module')
def current():
    return convert([SAVED])['blocks'][0]


@pytest.mark.parametrize('state', ['former', 'current'])
def test_any_layout_edit_on_any_device_or_state_is_refused(state, current):
    base = SAVED if state == 'former' else current
    names, trees = [], []
    for part, find in PARTS.items():
        for control, change in EDITS.items():
            for device, mode in [('desktop', 'value'), ('tablet', 'value'), ('phone', 'value'), ('desktop', 'hover')]:
                tree = copy.deepcopy(base)
                merge(controls(find(tree)), {control: {device: {mode: change}}})
                names.append((part, control, device, mode)); trees.append(tree)
        # Every value the import wrote, removed and changed.
        geometry = {k: v for k, v in controls(find(base)).items() if k not in ('background', 'attributes')}
        for path in leaves(geometry):
            for action in ('remove', 'change'):
                tree = copy.deepcopy(base)
                node = controls(find(tree))
                for key in path[:-1]:
                    node = node[key]
                if action == 'remove':
                    del node[path[-1]]
                else:
                    node[path[-1]] = '13px'
                names.append((part, *path, action)); trees.append(tree)
        for attrs in ({'css': {'desktop': {'value': {'mainElement': 'margin-left:9px'}}}}, {'modulePreset': ['editor-preset']}):
            tree = copy.deepcopy(base)
            find(tree)['attrs'].update(attrs)
            names.append((part, *attrs)); trees.append(tree)
    results = php_many(trees)
    assert len(results) > 200
    assert [n for n, r in zip(names, results, strict=True) if 'imeline' not in r.get('error', '')] == []


def test_rows_with_different_import_widths_are_refused():
    combinations = list(itertools.product(['820px', '1040px', '1280px'], repeat=3))
    trees = []
    for widths in combinations:
        tree = copy.deepcopy(SAVED)
        for row, width in zip(tree['innerBlocks'], widths, strict=True):
            controls(row)['sizing']['desktop']['value']['maxWidth'] = width
        trees.append(tree)
    for widths, result in zip(combinations, php_many(trees), strict=True):
        assert ('error' in result) == (len(set(widths)) > 1), widths


def test_partly_converted_timelines_are_refused(current):
    trees = []
    for index in range(len(SAVED['innerBlocks'])):
        tree = copy.deepcopy(SAVED)
        tree['innerBlocks'][index] = copy.deepcopy(current['innerBlocks'][index])
        trees.append(tree)
    for source, other in [(SAVED, current), (current, SAVED)]:
        tree = copy.deepcopy(source)
        tree['attrs'] = copy.deepcopy(other['attrs'])
        trees.append(tree)
    assert all('error' in r for r in php_many(trees))


@pytest.mark.parametrize('change', ['extra column', 'other row', 'no rows', 'swapped columns'])
def test_other_structures_are_refused(change):
    tree = copy.deepcopy(SAVED)
    item = tree['innerBlocks'][2]
    if change == 'extra column':
        item['innerBlocks'].append(copy.deepcopy(item['innerBlocks'][1]))
        item['innerContent'].append(None)
    elif change == 'other row':
        item['attrs']['module']['advanced']['htmlAttributes']['desktop']['value']['class'] = 'eigene-zeile'
    elif change == 'no rows':
        tree['innerBlocks'], tree['innerContent'] = [], []
    else:
        item['innerBlocks'].reverse()
    assert 'imeline' in convert([tree])['error']


@pytest.mark.parametrize('state', ['former', 'current'])
def test_changed_columns_classes_and_unknown_settings_are_refused(state, current):
    base = SAVED if state == 'former' else current
    parts = PARTS | {'header column': lambda t: t['innerBlocks'][0]['innerBlocks'][0]}
    legacy = sorted(set(re.findall(r'\.(bioco-divi-timeline[\w-]*)', THEME.read_text())))
    assert legacy
    names, trees = [], []

    def add(name, change):
        tree = copy.deepcopy(base)
        change(tree)
        names.append(name); trees.append(tree)

    for part, find in parts.items():
        def html(tree, find=find):
            return find(tree)['attrs']['module']['advanced']['htmlAttributes']
        for extra in [*legacy, 'eigene-klasse']:
            add((part, extra), lambda t, extra=extra: html(t)['desktop']['value'].update({'class': html(t)['desktop']['value']['class'] + ' ' + extra}))
        add((part, 'phone class'), lambda t: html(t).update(phone={'value': {'class': 'x'}}))
        add((part, 'style'), lambda t: html(t)['desktop']['value'].update(style='margin:9px'))
        add((part, 'editable attribute'), lambda t, find=find: merge(controls(find(t)), {'attributes': {'desktop': {'value': {'attributes': [{'name': 'style', 'value': 'margin:9px'}]}}}}))
        for key in ('columnStructure', 'type', 'gutter'):
            for device in ('desktop', 'tablet', 'phone'):
                add((part, key, device), lambda t, find=find, key=key, device=device: merge(
                    find(t)['attrs']['module']['advanced'], {key: {device: {'value': '1_2,1_2'}}}))
        add((part, 'unknown setting'), lambda t, find=find: find(t)['attrs'].update(neu={'desktop': {'value': 'x'}}))

    def two_header_columns(tree):
        row = tree['innerBlocks'][0]
        row['innerBlocks'].append(copy.deepcopy(row['innerBlocks'][0]))
        row['innerContent'].append(None)
    add('two header columns', two_header_columns)
    results = php_many(trees)
    assert [n for n, r in zip(names, results, strict=True) if 'imeline' not in r.get('error', '')] == []


@pytest.mark.parametrize('section_class', ['eigene-klasse', '', None])
@pytest.mark.parametrize('first', [True, False])
@pytest.mark.parametrize('nested', [True, False])
def test_timeline_without_its_section_class_stops_the_whole_page(section_class, first, nested):
    hidden = copy.deepcopy(SAVED)
    value = hidden['attrs']['module']['advanced']['htmlAttributes']['desktop']['value']
    if section_class is None:
        del value['class']
    else:
        value['class'] = section_class
    if nested:
        hidden = {'blockName': 'divi/placeholder', 'attrs': {}, 'innerBlocks': [hidden], 'innerHTML': '', 'innerContent': [None]}
    result = command({'post': '34', 'apply': True}, (hidden, SAVED) if first else (SAVED, hidden))
    assert 'section classes' in result['error'] and result['saved'] == []


def test_header_column_design_and_editable_anchor_list_stay():
    saved = copy.deepcopy(SAVED)
    column = saved['innerBlocks'][0]['innerBlocks'][0]
    controls(column)['sizing']['desktop']['value']['maxWidth'] = '500px'
    row = saved['innerBlocks'][1]
    controls(row)['attributes'] = {'desktop': {'value': {'attributes': [
        {'id': 'a', 'name': 'id', 'value': 'timeline_2013'}, {'id': 'b', 'name': 'class', 'value': 'bioco-timeline-item-row'}]}}}
    result = convert([saved])
    assert result['count'] == 1 and result['second'] == 0
    converted = result['blocks'][0]['innerBlocks']
    assert converted[0]['innerBlocks'][0]['attrs'] == column['attrs']
    assert controls(converted[1])['attributes'] == controls(row)['attributes']


def test_divi_save_defaults_and_colors_are_not_layout_edits():
    saved = copy.deepcopy(SAVED)
    for block in (saved, saved['innerBlocks'][0]):
        controls(block)['layout'] = {'desktop': {'value': {'display': 'block'}}}
    controls(saved)['background']['desktop']['value']['color'] = '#ffffff'
    controls(saved['innerBlocks'][1])['border'] = {}
    result = convert([saved])
    assert result['count'] == 1 and result['second'] == 0
    assert controls(result['blocks'][0])['background']['desktop']['value']['color'] == '#ffffff'
    assert controls(result['blocks'][0])['layout'] == {'desktop': {'value': {'display': 'block'}}}


EDITED = copy.deepcopy(SAVED)
controls(EDITED['innerBlocks'][1])['sizing']['desktop']['value']['maxWidth'] = '900px'

CLI = HARNESS.split('try {')[0] + r"""
class WP_CLI {
    static function error($m) { throw new RuntimeException($m); }
    static function success($m) { global $log; $log[] = $m; }
    static function log($m) { global $log; $log[] = $m; }
}
$input = json_decode(stream_get_contents(STDIN), true);
$post = (object) ['ID' => 34, 'post_type' => $input['type'], 'post_name' => 'wir', 'post_content' => serialize_blocks($input['blocks'])];
$log = []; $saved = [];
function get_post($id) { global $post; return $id === 34 ? $post : null; }
function bioco_import_native_save($page, $content) { global $saved; $saved[] = $content; }
require 'wordpress/web/app/mu-plugins/bioco-import/includes/cli.php';
$error = null;
try { (new Bioco_Import_CLI_Command())->timeline_layout([], $input['flags']); } catch (Throwable $e) { $error = $e->getMessage(); }
echo json_encode(['log' => $log, 'error' => $error, 'saved' => array_map(fn($c) => parse_blocks($c), $saved)]);
"""


def command(flags, blocks=(SAVED,), type='page'):
    return php(CLI, {'flags': flags, 'blocks': list(blocks), 'type': type})


def test_command_previews_by_default_and_writes_only_with_apply():
    preview = command({'post': '34'})
    assert preview == {'log': ['would-convert 34: 1 of 1 timeline(s).'], 'error': None, 'saved': []}
    applied = command({'post': '34', 'apply': True})
    assert applied['error'] is None and len(applied['saved']) == 1
    again = command({'post': '34', 'apply': True}, applied['saved'][0])
    assert again == {'log': ['converted 34: 0 of 1 timeline(s).'], 'error': None, 'saved': []}


@pytest.mark.parametrize('flags,options', [
    ({}, {}),
    ({'post': '0'}, {}),
    ({'post': '99', 'apply': True}, {}),
    ({'post': '34', 'apply': True}, {'type': 'post'}),
    ({'post': '34', 'apply': True}, {'blocks': (SAVED['innerBlocks'][0],)}),
    ({'post': '34', 'apply': True}, {'blocks': (SAVED, EDITED)}),
])
def test_command_refuses_without_writing(flags, options):
    result = command(flags, **options)
    assert result['error'] and result['saved'] == [] and result['log'] == []
