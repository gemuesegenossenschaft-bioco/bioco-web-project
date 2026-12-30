"""Saved native timeline: former import layout to the current one (#213).

The fixture is the composer output from before the change, so it does not depend
on the current defaults. Keep/Replace/Remove map: tests/README.md.
"""
import copy
import hashlib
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
    'header column': lambda t: t['innerBlocks'][0]['innerBlocks'][0],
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
    legacy = sorted(set(re.findall(r'\.(bioco-divi-timeline[\w-]*)', THEME.read_text())))
    assert legacy
    names, trees = [], []

    def add(name, change):
        tree = copy.deepcopy(base)
        change(tree)
        names.append(name); trees.append(tree)

    for part, find in PARTS.items():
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


@pytest.mark.parametrize('width', ['42rem', '58rem', '74rem'])
@pytest.mark.parametrize('align', ['left', 'center'])
def test_header_import_variants_and_editable_anchor_list_stay(width, align):
    saved = copy.deepcopy(SAVED)
    column = saved['innerBlocks'][0]['innerBlocks'][0]
    controls(column)['sizing']['desktop']['value'].update(maxWidth=width, alignment=align)
    row = saved['innerBlocks'][1]
    controls(row)['attributes'] = {'desktop': {'value': {'attributes': [
        {'id': 'a', 'name': 'id', 'value': 'timeline_2013'}, {'id': 'b', 'name': 'class', 'value': 'bioco-timeline-item-row'}]}}}
    result = convert([saved])
    assert result['count'] == 1 and result['second'] == 0
    converted = result['blocks'][0]['innerBlocks']
    assert converted[0]['innerBlocks'][0]['attrs'] == column['attrs']
    assert controls(converted[1])['attributes'] == controls(row)['attributes']


def test_a_single_remaining_trace_stops_the_whole_page():
    """Strip every trace of a second timeline but one; each one alone must be noticed."""
    def strip(tree):
        for block in walk([tree]):
            block['attrs']['module'].get('meta', {}).clear()
            values = block['attrs']['module'].get('advanced', {}).get('htmlAttributes', {}).get('desktop', {}).get('value', {})
            values.pop('class', None)
            layout = block['attrs']['module'].get('decoration', {}).get('layout', {}).get('desktop', {}).get('value', {})
            layout.pop('columnGap', None)
        return tree

    bare = strip(copy.deepcopy(SAVED))
    names, pages = [], []
    for index, (original, _) in enumerate(zip(walk([SAVED]), walk([bare]), strict=True)):
        module = original['attrs']['module']
        traces = []
        css = module.get('advanced', {}).get('htmlAttributes', {}).get('desktop', {}).get('value', {}).get('class', '')
        if 'timeline' in css:
            traces.append({'advanced': {'htmlAttributes': {'desktop': {'value': {'class': css}}}}})
            traces.append({'advanced': {'htmlAttributes': {'desktop': {'value': {'class': 'x ' + css.replace('bioco-', 'bioco-divi-')}}}}})
        if module.get('meta', {}).get('adminLabel', {}).get('desktop', {}).get('value') == 'Zeitleiste Kopf':
            traces.append({'meta': module['meta']})
        if module.get('decoration', {}).get('layout', {}).get('desktop', {}).get('value', {}).get('gridTemplateColumns'):
            for align in ('start', 'stretch'):
                layout = copy.deepcopy(module['decoration']['layout'])
                layout['desktop']['value']['alignItems'] = align
                traces.append({'decoration': {'layout': layout}})
        if 'timeline' in css:
            for device, mode in [('desktop', 'value'), ('desktop', 'hover'), ('tablet', 'value'), ('phone', 'value')]:
                traces.append({'advanced': {'htmlAttributes': {device: {mode: {'class': css}}}}})
                traces.append({'decoration': {'attributes': {device: {mode: {'attributes': [{'name': 'class', 'value': css}]}}}}})
        for trace in traces:
            tree = copy.deepcopy(bare)
            merge(list(walk([tree]))[index]['attrs']['module'], copy.deepcopy(trace))
            for page in ([tree, SAVED], [SAVED, tree]):
                names.append((index, trace)); pages.append(page)
    assert len(pages) > 30
    script = HARNESS.split('try {')[0] + """
    $out = [];
    foreach (json_decode(stream_get_contents(STDIN), true) as $page) {
        try { $out[] = bioco_import_timeline_layout_content(serialize_blocks($page))[1]; }
        catch (RuntimeException $error) { $out[] = 'refused'; }
    }
    echo json_encode($out);"""
    assert [n for n, r in zip(names, php(script, pages), strict=True) if r != 'refused'] == []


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


@pytest.mark.parametrize('state', ['former', 'current'])
def test_header_only_before_the_first_entry(state, current):
    base = SAVED if state == 'former' else current
    rows = base['innerBlocks']
    orders = [[0, 0, 1, 2], [0, 1, 0, 2], [0, 1, 2, 0], [1, 0, 2], [1, 2, 0]]
    trees = [{**base, 'innerBlocks': [rows[i] for i in order], 'innerContent': [None] * len(order)} for order in orders]
    assert ['error' in r for r in php_many(trees)] == [True] * len(orders)
    # The header itself is optional and entries may be in any order.
    trees = [{**base, 'innerBlocks': [rows[i] for i in order], 'innerContent': [None] * len(order)} for order in ([1, 2], [0, 2, 1])]
    assert [r.get('count') for r in php_many(trees)] == [int(state == 'former')] * 2


@pytest.mark.parametrize('state', ['former', 'current'])
def test_layout_or_timeline_parts_inside_the_columns_are_refused(state, current):
    base = SAVED if state == 'former' else current
    ordinary = _compose({'block': 'rich-text', 'values': {'text': '<p>x</p>'}})
    text = ordinary['innerBlocks'][0]['innerBlocks'][0]['innerBlocks'][0]
    group = {'blockName': 'divi/group', 'attrs': {}, 'innerHTML': ''}
    inside = [base, base['innerBlocks'][0], base['innerBlocks'][1], base['innerBlocks'][1]['innerBlocks'][1], ordinary, ordinary['innerBlocks'][0]]
    inside += [{**r, 'blockName': r['blockName'] + '-inner'} for r in (ordinary['innerBlocks'][0], ordinary['innerBlocks'][0]['innerBlocks'][0])]
    for css in ('bioco-timeline-item-row', 'bioco-divi-timeline-badge', 'x bioco-timeline-section'):
        module = copy.deepcopy(text)
        module['attrs']['module']['advanced']['htmlAttributes']['desktop']['value']['class'] = css
        inside.append(module)
    columns = [PARTS['header column'], PARTS['badge'], PARTS['content']]

    def add(find, block):
        tree = copy.deepcopy(base)
        column = find(tree)
        column['innerBlocks'].append(copy.deepcopy(block))
        column['innerContent'].append(None)
        return tree

    trees = [add(find, block) for find in columns for item in inside
             for block in (item, {**group, 'innerBlocks': [item], 'innerContent': [None]})]
    assert ['error' in r for r in php_many(trees)] == [True] * len(trees)
    # An extra ordinary module is content, not layout.
    assert [r.get('count') for r in php_many([add(find, text) for find in columns])] == [int(state == 'former')] * 3


def test_ordinary_rows_with_a_similar_grid_or_label_are_left_alone():
    page = _compose({'block': 'rich-text', 'values': {'text': '<p>Termine</p>'}})
    page['attrs']['module']['meta'] = {'adminLabel': {'desktop': {'value': 'Zeitleiste'}}}
    row = page['innerBlocks'][0]
    merge(row['attrs'], {'module': {'decoration': {'layout': {'desktop': {'value': {
        'display': 'grid', 'gridColumnWidths': 'manual', 'gridTemplateColumns': '120px minmax(0, 1fr)'}}}}}})
    for blocks in ([page, SAVED], [SAVED, page]):
        result = convert(blocks)
        assert result['count'] == 1 and result['second'] == 0
        assert result['blocks'][blocks.index(page)]['attrs'] == page['attrs']
        assert result['blocks'][blocks.index(page)]['innerBlocks'][0]['attrs'] == row['attrs']


def test_conflicting_classes_elsewhere_on_the_page_do_not_matter():
    page = _compose({'block': 'rich-text', 'values': {'text': '<p>Termine</p>'}})
    page['attrs']['module']['advanced']['htmlAttributes']['desktop']['value']['class'] = 'eins'
    merge(controls(page) if 'decoration' in page['attrs']['module'] else page['attrs']['module'].setdefault('decoration', {}),
          {'attributes': {'desktop': {'value': {'attributes': [{'name': 'class', 'value': 'zwei'}]}}}})
    result = convert([page, SAVED])
    assert result['count'] == 1 and result['blocks'][0]['attrs'] == page['attrs']
    # The same conflict on a timeline is an edit.
    saved = copy.deepcopy(SAVED)
    merge(controls(saved), {'attributes': {'desktop': {'value': {'attributes': [{'name': 'class', 'value': 'zwei'}]}}}})
    assert 'error' in convert([saved])


EDITED = copy.deepcopy(SAVED)
controls(EDITED['innerBlocks'][1])['sizing']['desktop']['value']['maxWidth'] = '900px'

MANIFEST = json.loads((ROOT / 'wordpress/web/app/mu-plugins/bioco-core/assets/design-system.json').read_text())
EXPORT = json.loads((ROOT / 'wordpress/design-system/exports/presets.json').read_text())


def divi():
    """Preset and variable storage from the checked-in Divi export."""
    tokens = {t['title']: t['cssVar'] for group in MANIFEST['tokens'].values() for t in group}
    variables = {'gvid-bioco-' + hashlib.sha256(tokens[v['label']].encode()).hexdigest()[:16]: v for v in EXPORT['global_variables']}
    return copy.deepcopy({'presets': EXPORT['presets'], 'variables': {'numbers': variables}})


# The real command and the real save path. Only WordPress, Divi's storage and MySQL are
# replaced: the prepared UPDATE runs against an SQLite row that another writer can change.
# With BIOCO_TEST_MYSQL_SOCKET the same tests use a disposable MySQL or MariaDB server;
# BIOCO_TEST_MYSQL_ENGINE selects InnoDB (default) or MyISAM.
CLI = HARNESS.split('try {')[0] + r"""
class WP_CLI {
    static function error($m) { throw new RuntimeException($m); }
    static function success($m) { global $log; $log[] = $m; }
    static function log($m) { global $log; $log[] = $m; }
}
define('BIOCO_CORE_DIR', 'wordpress/web/app/mu-plugins/bioco-core');
function add_action(...$a) {}
function add_shortcode(...$a) {}
function wp_json_encode($v) { return json_encode($v); }
$input = json_decode(stream_get_contents(STDIN), true);
class FakePresets { static function get_data() { global $input; return $input['divi']['presets']; } }
class FakeData { static function get_global_variables() { global $input; return array_map(fn($v) => (object) $v, $input['divi']['variables']); } }
class_alias('FakePresets', 'ET\\Builder\\Packages\\GlobalData\\GlobalPreset');
class_alias('FakeData', 'ET\\Builder\\Packages\\GlobalData\\GlobalData');
class FakeDatabase {
    public $posts = 'posts';
    public $options = 'options';
    public $last_error = '';
    private $sqlite;
    private $process;
    private $mysql;
    function __construct() {
        $socket = getenv('BIOCO_TEST_MYSQL_SOCKET');
        if (!$socket) {
            $code = <<<'PY'
import json, sqlite3, sys
db = sqlite3.connect(':memory:', isolation_level=None)
for line in sys.stdin:
    cursor = db.execute(json.loads(line))
    print(json.dumps([cursor.rowcount, cursor.fetchall()]), flush=True)
PY;
            $this->process = proc_open(['python3', '-c', $code], [['pipe', 'r'], ['pipe', 'w']], $this->sqlite);
            $this->run('CREATE TABLE posts (ID, post_type, post_name, post_status, post_content, post_modified, post_modified_gmt)');
            $this->run('CREATE TABLE options (option_name, option_value)');
            return;
        }
        $this->mysql = new mysqli('localhost', 'root', '', '', 0, $socket);
        $this->mysql->set_charset('utf8mb4');
        $name = 'timeline_' . getmypid();
        $engine = getenv('BIOCO_TEST_MYSQL_ENGINE') ?: 'InnoDB';
        $this->run("CREATE DATABASE $name DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_520_ci");
        $this->mysql->select_db($name);
        $this->run("CREATE TABLE posts (ID bigint PRIMARY KEY, post_type varchar(20), post_name varchar(200), post_status varchar(20), post_content longtext, post_modified datetime, post_modified_gmt datetime) ENGINE=$engine");
        $this->run("CREATE TABLE options (option_name varchar(191) UNIQUE, option_value longtext) ENGINE=$engine");
        register_shutdown_function(fn() => $this->run("DROP DATABASE $name"));
    }
    function prepare($sql, ...$args) {
        return preg_replace_callback('/%[sd]/', function ($m) use (&$args) {
            $value = (string) array_shift($args);
            if ($m[0] === '%d') return (string) (int) $value;
            return "'" . ($this->mysql ? $this->mysql->real_escape_string($value) : str_replace("'", "''", $value)) . "'";
        }, $sql);
    }
    function run($sql) {
        if ($this->mysql) {
            $result = $this->mysql->query($sql);
            return [$this->mysql->affected_rows, $result instanceof mysqli_result ? $result->fetch_all() : []];
        }
        fwrite($this->sqlite[0], json_encode(str_replace('BINARY ', '', $sql)) . "\n");
        $result = json_decode((string) fgets($this->sqlite[1]), true);
        if (!is_array($result)) throw new RuntimeException('SQL failed');
        return $result;
    }
    function get_var($sql) { return $this->run($sql)[1][0][0] ?? null; }
    function query($sql) {
        global $input;
        if ($input['race']) $this->run($input['race']);
        return $this->run($sql)[0];
    }
}
$wpdb = new FakeDatabase();
$before = serialize_blocks($input['blocks']);
$wpdb->run($wpdb->prepare('INSERT INTO posts VALUES (34, %s, %s, %s, %s, %s, %s)', $input['type'], 'wir', $input['status'], $before, '2026-12-01 10:00:00', '2026-12-01 09:00:00'));
$options = ['et_divi_builder_global_presets_d5' => serialize($input['divi']['presets']), 'et_divi_global_variables' => serialize($input['divi']['variables'])];
foreach ($options as $name => $value) $wpdb->run($wpdb->prepare('INSERT INTO options VALUES (%s, %s)', $name, $value));
// WordPress loaded its option cache before the command started.
if ($input['early']) $wpdb->run($input['early']);
function get_option($name) { global $options; return isset($options[$name]) ? unserialize($options[$name]) : false; }
function wp_load_alloptions() { global $options; return $options; }
function wp_cache_get($name, $group) { return false; }
$log = []; $revisions = [];
function get_post($id) {
    global $wpdb;
    $row = $wpdb->run("SELECT * FROM posts WHERE ID = $id")[1][0] ?? null;
    return $row ? (object) array_combine(['ID', 'post_type', 'post_name', 'post_status', 'post_content', 'post_modified', 'post_modified_gmt'], $row) : null;
}
function current_time($format, $gmt = false) { return $gmt ? '2026-12-30 16:00:00' : '2026-12-30 17:00:00'; }
function clean_post_cache($id) {}
function wp_revisions_enabled($page) { return true; }
function _wp_put_post_revision($page) { global $revisions; $revisions[] = $page->post_content; return 35; }
function is_wp_error($value) { return false; }
require BIOCO_CORE_DIR . '/includes/design-system.php';
foreach (['design-system', 'native-migration', 'cli'] as $file) require "wordpress/web/app/mu-plugins/bioco-import/includes/$file.php";
$error = null;
try { (new Bioco_Import_CLI_Command())->timeline_layout([], $input['flags']); } catch (Throwable $e) { $error = $e->getMessage(); }
$after = get_post(34);
echo json_encode(['log' => $log, 'error' => $error, 'saved' => $after->post_content === $before ? [] : [parse_blocks($after->post_content)],
    'status' => $after->post_status, 'revision' => $revisions === [] ? null : $revisions === [$before]]);
"""


def command(flags, blocks=(SAVED,), type='page', status='draft', race='', early='', storage=None):
    result = php(CLI, {'flags': flags, 'blocks': list(blocks), 'type': type, 'status': status, 'race': race, 'early': early, 'divi': storage or divi()})
    assert result['revision'] in (None, True)
    return {key: result[key] for key in ('log', 'error', 'saved')}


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
    ({'post': '34', 'apply': True}, {'status': 'trash'}),
    ({'post': '34', 'apply': True}, {'blocks': (SAVED['innerBlocks'][0],)}),
    ({'post': '34', 'apply': True}, {'blocks': (SAVED, EDITED)}),
])
def test_command_refuses_without_writing(flags, options):
    result = command(flags, **options)
    assert result['error'] and result['saved'] == [] and result['log'] == []


SPACING = ('group', 'divi/spacing', 'BIOCO Section Spacing')
SECTION = ('module', 'divi/section', 'BIOCO Standard Section')
ROW = ('module', 'divi/row', 'BIOCO Content Row')


def saved_preset(storage, kind, key, name):
    return next(p for p in storage['presets'][kind][key]['items'].values() if p['name'] == name)


def edit_preset(which, change, stores=('attrs', 'styleAttrs')):
    storage = divi()
    for store in stores:
        merge(saved_preset(storage, *which).setdefault(store, {}), copy.deepcopy(change))
    return storage


def default_preset(kind, key, attrs):
    storage = divi()
    group = storage['presets'][kind].setdefault(key, {'default': '', 'items': {}})
    group['default'] = 'eigen'
    group['items']['eigen'] = {'id': 'eigen', 'name': 'Eigenes', 'attrs': attrs, 'styleAttrs': attrs}
    return storage


def edited_variable(css, **change):
    storage = divi()
    variable = next(v for v in storage['variables']['numbers'].values() if v['label'] == css)
    variable.update(change)
    return storage


def decoration(device='desktop', **groups):
    return {'module': {'decoration': {k: {device: {'value': v}} for k, v in groups.items()}}}


def missing_preset(which):
    storage = divi()
    items = storage['presets'][which[0]][which[1]]['items']
    items.pop(saved_preset(storage, *which)['id'])
    return storage


@pytest.mark.parametrize('storage', [
    edit_preset(SPACING, decoration(spacing={'padding': {'top': '72px'}})),
    edit_preset(SPACING, decoration(spacing={'padding': {'top': '72px'}}), ('styleAttrs',)),
    edit_preset(SPACING, decoration('phone', spacing={'padding': {'left': '4px'}})),
    edit_preset(SECTION, decoration(spacing={'margin': {'top': '9px'}})),
    edit_preset(SECTION, decoration(sizing={'width': '50%'})),
    edit_preset(SECTION, decoration(sizing={'maxWidth': '900px'}), ('styleAttrs',)),
    edit_preset(SPACING, decoration(sizing={'width': '50%'})),
    edit_preset(SECTION, {'css': {'desktop': {'value': {'mainElement': 'margin:9px'}}}}),
    edit_preset(ROW, decoration('tablet', sizing={'width': '100%'})),
    edit_preset(ROW, decoration(spacing={'margin': {'top': '9px'}})),
    missing_preset(SECTION), missing_preset(SPACING), missing_preset(ROW),
    edited_variable('BIOCO Spacing 48px', value='72px'),
    edited_variable('BIOCO Spacing 48px', status='archived'),
    default_preset('module', 'divi/column', decoration(spacing={'padding': {'left': '30px'}})),
    default_preset('module', 'divi/row', decoration(border={'styles': {'left': {'width': '9px'}}})),
    default_preset('group', 'divi/spacing', decoration(spacing={'padding': {'left': '30px'}})),
    *[default_preset('module', name, decoration(attributes={'attributes': [{'name': attribute, 'value': value}]}))
      for name in ('divi/section', 'divi/row', 'divi/column')
      for attribute, value in (('style', 'margin-bottom:40px'), ('class', 'bioco-divi-timeline-item-row'))],
    default_preset('module', 'divi/column', {'module': {'advanced': {'htmlAttributes': {'phone': {'value': {'style': 'margin:9px'}}}}}}),
])
def test_edited_inherited_presets_stop_the_conversion(storage):
    result = command({'post': '34', 'apply': True}, storage=storage)
    assert 'preset was edited' in result['error'] and result['saved'] == []


def test_an_already_current_timeline_with_an_edited_preset_is_not_a_success(current):
    result = command({'post': '34', 'apply': True}, (current,), storage=edit_preset(SECTION, decoration(sizing={'width': '50%'})))
    assert 'BIOCO Standard Section' in result['error'] and result['log'] == [] and result['saved'] == []


def test_preview_already_names_an_edited_preset():
    result = command({'post': '34'}, storage=edited_variable('BIOCO Spacing 48px', value='72px'))
    assert result['error'].endswith('BIOCO Section Spacing') and result['log'] == []


@pytest.mark.parametrize('storage', [
    edit_preset(ROW, decoration(sizing={'maxWidth': '1200px'})),
    edited_variable('BIOCO Content Width', value='1200px'),
    edit_preset(SPACING, {'module': {'decoration': {'spacing': {'desktop': {'value': {'padding': {'top': '48px'}}}}}}}),
    default_preset('module', 'divi/column', decoration(background={'color': '#fff'})),
    default_preset('module', 'divi/heading', decoration(spacing={'margin': {'top': '9px'}})),
])
def test_preset_changes_without_effect_on_the_timeline_do_not_stop_it(storage):
    assert command({'post': '34', 'apply': True}, storage=storage)['error'] is None


@pytest.mark.parametrize('race', [
    "UPDATE posts SET post_status = 'trash', post_modified = '2026-12-02 10:00:00'",
    "UPDATE posts SET post_status = 'trash'",
    "UPDATE posts SET post_status = 'publish'",
    "UPDATE posts SET post_type = 'post'",
    "UPDATE posts SET post_modified = '2026-12-02 10:00:00'",
    "UPDATE posts SET post_content = REPLACE(post_content, 'Zeitleiste', 'zeitleiste')",
])
def test_any_save_between_reading_and_writing_wins(race):
    result = command({'post': '34', 'apply': True}, race=race)
    assert result['error'] == 'wir: Concurrent edit: wir' and result['log'] == []
    if 'post_content' not in race:
        assert result['saved'] == []


def test_a_header_column_with_its_own_width_and_css_is_refused():
    tree = copy.deepcopy(SAVED)
    column = tree['innerBlocks'][0]['innerBlocks'][0]
    merge(controls(column), {'sizing': {'phone': {'value': {'minWidth': '600px'}}}})
    column['attrs']['css'] = {'phone': {'value': {'mainElement': 'min-width:600px'}}}
    result = command({'post': '34', 'apply': True}, (tree,))
    assert 'header column' in result['error'] and result['saved'] == []


PRESET_SAVES = [
    "UPDATE options SET option_value = REPLACE(option_value, '1789587050', '1789587051') WHERE option_name = 'et_divi_builder_global_presets_d5'",
    "UPDATE options SET option_value = REPLACE(option_value, '48px', '72px') WHERE option_name = 'et_divi_global_variables'",
    "UPDATE options SET option_value = REPLACE(option_value, 'BIOCO', 'bioco') WHERE option_name = 'et_divi_global_variables'",
    "INSERT INTO options VALUES ('et_divi_builder_global_presets_ng', 'a:0:{}')",
    "DELETE FROM options WHERE option_name = 'et_divi_builder_global_presets_d5'",
]


@pytest.mark.parametrize('save', PRESET_SAVES)
def test_a_preset_save_between_check_and_write_wins(save):
    result = command({'post': '34', 'apply': True}, race=save)
    assert result == {'log': [], 'error': 'wir: Concurrent edit: wir', 'saved': []}


@pytest.mark.parametrize('save', PRESET_SAVES)
def test_a_preset_save_after_wordpress_loaded_its_options_is_noticed(save):
    result = command({'post': '34', 'apply': True}, early=save)
    assert 'presets were just saved' in result['error'] and result['saved'] == []


def test_unknown_preset_storage_is_refused():
    script = CLI.replace("$options = ['et_divi_builder_global_presets_d5' =>", "$options = ['other' =>")
    payload = {'flags': {'post': '34', 'apply': True}, 'blocks': [SAVED], 'type': 'page', 'status': 'draft', 'race': '', 'early': '', 'divi': divi()}
    result = php(script, payload)
    assert 'storage was not found' in result['error'] and result['saved'] == []
