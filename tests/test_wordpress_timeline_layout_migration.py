"""Saved native timeline: former import layout to the current one (#213).

The fixture is the composer output from before the change, so it does not depend
on the current defaults. Keep/Replace/Remove map: tests/README.md.
"""
import copy
import json
import subprocess
from pathlib import Path

import pytest

from test_wordpress_divi_static_layouts import _compose
from test_wordpress_editorial_layouts import HARNESS, walk
from test_wordpress_seed_warning_fixes import _wir_plan
from test_wordpress_verify_runtime import WP_SERIALIZER_STUB

ROOT = Path(__file__).parents[1]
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


def edited(change):
    saved = copy.deepcopy(SAVED)
    item = saved['innerBlocks'][2]
    badge, content = item['innerBlocks']
    if change == 'section padding':
        controls(saved)['spacing']['phone']['value']['padding']['left'] = '10px'
    elif change == 'section padding missing':
        del controls(saved)['spacing']['tablet']
    elif change == 'row width':
        controls(item)['sizing']['desktop']['value']['maxWidth'] = '900px'
    elif change == 'row distance':
        controls(item)['spacing']['desktop']['value']['margin']['bottom'] = '40px'
    elif change == 'row responsive border':
        controls(item)['border'] = {'tablet': {'value': {'styles': {'left': {'width': '4px'}}}}}
    elif change == 'badge alignment':
        controls(badge)['layout']['desktop']['value']['alignItems'] = 'center'
    elif change == 'content responsive padding':
        controls(content)['spacing']['tablet'] = {'value': {'padding': {'left': '8px'}}}
    elif change == 'extra column':
        item['innerBlocks'].append(copy.deepcopy(content))
        item['innerContent'].append(None)
    elif change == 'other row':
        item['attrs']['module']['advanced']['htmlAttributes']['desktop']['value']['class'] = 'eigene-zeile'
    return saved


@pytest.mark.parametrize('change', [
    'section padding', 'section padding missing', 'row width', 'row distance', 'row responsive border',
    'badge alignment', 'content responsive padding', 'extra column', 'other row',
])
def test_layout_edited_in_divi_is_refused_as_a_whole(change):
    assert 'imeline' in convert([edited(change)])['error']


def test_edits_after_the_conversion_belong_to_the_editor():
    converted = convert([SAVED])['blocks'][0]
    controls(converted['innerBlocks'][1])['sizing']['desktop']['value']['maxWidth'] = '1040px'
    result = convert([converted])
    assert result['count'] == 0 and result['blocks'][0]['attrs'] == converted['attrs']
    assert controls(result['blocks'][0]['innerBlocks'][1])['sizing']['desktop']['value']['maxWidth'] == '1040px'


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
    ({'post': '34', 'apply': True}, {'blocks': (SAVED, edited('row width'))}),
])
def test_command_refuses_without_writing(flags, options):
    result = command(flags, **options)
    assert result['error'] and result['saved'] == [] and result['log'] == []
