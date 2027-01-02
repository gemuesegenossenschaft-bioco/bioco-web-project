"""Saved native timeline: only known saved states are converted to the current layout (#213).

The fixture is the complete output of the import before the change, so it does not
depend on the current defaults. Keep/Replace/Remove map: tests/README.md.
"""
import copy
import hashlib
import json
import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from test_wordpress_divi_static_layouts import _compose
from test_wordpress_editorial_layouts import HARNESS, walk
from test_wordpress_seed_warning_fixes import _wir_plan
from test_wordpress_verify_runtime import WP_SERIALIZER_STUB

ROOT = Path(__file__).parents[1]
SAVED = json.loads((ROOT / 'tests/fixtures/timeline-saved-2026-10.json').read_text())
UNKNOWN = 'wir: Unbekannter Stand der Timeline, nichts geändert. Von Hand in Divi umstellen oder den Fingerabdruck neu aufnehmen.'


def php(script, payload):
    result = subprocess.run(['php', '-r', script], cwd=ROOT, input=json.dumps(payload), text=True, capture_output=True, check=True)
    assert not result.stderr
    return json.loads(result.stdout)


def controls(block):
    return block['attrs']['module'].setdefault('decoration', {})


def merge(target, change):
    for key, item in change.items():
        if isinstance(item, dict):
            merge(target.setdefault(key, {}), item)
        else:
            target[key] = item


def css_class(block):
    return block['attrs']['module']['advanced']['htmlAttributes']['desktop']['value']


MANIFEST = json.loads((ROOT / 'wordpress/web/app/mu-plugins/bioco-core/assets/design-system.json').read_text())
EXPORT = json.loads((ROOT / 'wordpress/design-system/exports/presets.json').read_text())


def divi():
    """Preset and variable storage from the checked-in Divi export."""
    tokens = {t['title']: t['cssVar'] for group in MANIFEST['tokens'].values() for t in group}
    variables = {'gvid-bioco-' + hashlib.sha256(tokens[v['label']].encode()).hexdigest()[:16]: v for v in EXPORT['global_variables']}
    # Divi exports only variables in its own syntax. The presets name the body font as a theme token;
    # the design-system command creates its variable from the manifest.
    font = next(t for t in MANIFEST['tokens']['fonts'] if t['cssVar'] == '--wp--preset--font-family--body')
    fonts = {'gvid-bioco-' + hashlib.sha256(font['cssVar'].encode()).hexdigest()[:16]: {'label': font['title'], 'value': font['value'], 'status': 'active'}}
    return copy.deepcopy({'presets': EXPORT['presets'], 'variables': {'numbers': variables, 'fonts': fonts}})


# The real command and the real save path. Only WordPress, Divi's storage and MySQL are
# replaced: the prepared UPDATE runs against an SQLite row that another writer can change.
# With BIOCO_TEST_MYSQL_SOCKET the same tests use a disposable MySQL or MariaDB server;
# BIOCO_TEST_MYSQL_ENGINE selects InnoDB (default) or MyISAM.
FAKES = HARNESS.split('try {')[0].replace('WP_SERIALIZER', WP_SERIALIZER_STUB.replace(
    "$name = $block['blockName'];", "$name = $block['blockName']; if ($name === null) return implode('', $block['innerContent']);")) + r"""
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
class FakeModes { static function get() { global $input; return $input['modes'] ?? []; } }
class_alias('FakeModes', 'ET\\Builder\\Packages\\GlobalData\\VariableConfiguration');
class_alias('FakePresets', 'ET\\Builder\\Packages\\GlobalData\\GlobalPreset');
class_alias('FakeData', 'ET\\Builder\\Packages\\GlobalData\\GlobalData');
require BIOCO_CORE_DIR . '/includes/design-system.php';
require 'wordpress/web/app/mu-plugins/bioco-import/includes/design-system.php';
"""
CLI = FAKES + r"""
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
            $this->run('CREATE TABLE posts (ID, post_type, post_name, post_status, post_content, post_modified, post_modified_gmt, post_parent, post_title, post_excerpt)');
            $this->run('CREATE TABLE options (option_name, option_value)');
            return;
        }
        $this->mysql = new mysqli('localhost', 'root', '', '', 0, $socket);
        $this->mysql->set_charset('utf8mb4');
        $name = 'timeline_' . getmypid();
        $engine = getenv('BIOCO_TEST_MYSQL_ENGINE') ?: 'InnoDB';
        $this->run("CREATE DATABASE $name DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_520_ci");
        $this->mysql->select_db($name);
        $this->run("CREATE TABLE posts (ID bigint PRIMARY KEY, post_type varchar(20), post_name varchar(200), post_status varchar(20), post_content longtext, post_modified datetime, post_modified_gmt datetime, post_parent bigint, post_title text, post_excerpt text) ENGINE=$engine");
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
        $changed = $this->run($sql)[0];
        if ($input['after'] ?? '') $this->run($input['after']);
        if ($input['late'] ?? false) throw new RuntimeException('Query hook failed.');
        return $changed;
    }
}
$wpdb = new FakeDatabase();
$before = $input['content'] ?? serialize_blocks($input['blocks']);
$wpdb->run($wpdb->prepare('INSERT INTO posts VALUES (34, %s, %s, %s, %s, %s, %s, 0, %s, %s)', $input['type'], 'wir', $input['status'], $before, '2026-12-01 10:00:00', '2026-12-01 09:00:00', 'Wir', 'Über uns'));
foreach ($input['rows'] ?? [] as [$id, $type, $parent, $content, $title]) $wpdb->run($wpdb->prepare("INSERT INTO posts VALUES (%d, %s, 'r', 'inherit', %s, '2026-12-01 10:00:00', '2026-12-01 09:00:00', %d, %s, 'Über uns')", $id, $type, $content, $parent, $title));
$options = ['et_divi_builder_global_presets_d5' => serialize($input['divi']['presets']), 'et_divi_global_variables' => serialize($input['divi']['variables'])];
foreach ($options as $name => $value) $wpdb->run($wpdb->prepare('INSERT INTO options VALUES (%s, %s)', $name, $value));
// WordPress loaded its option cache before the command started.
if ($input['early']) $wpdb->run($input['early']);
function maybe_unserialize($value) { return unserialize($value); }
function get_option($name) { global $options, $input; return $input['filter'][$name] ?? (isset($options[$name]) ? unserialize($options[$name]) : false); }
function wp_load_alloptions() { global $options; return $options; }
function wp_cache_get($name, $group) { return false; }
$log = [];
function get_post($id) {
    global $wpdb;
    $row = $wpdb->run("SELECT * FROM posts WHERE ID = $id")[1][0] ?? null;
    return $row ? (object) array_combine(['ID', 'post_type', 'post_name', 'post_status', 'post_content', 'post_modified', 'post_modified_gmt', 'post_parent', 'post_title', 'post_excerpt'], $row) : null;
}
function current_time($format, $gmt = false) { return $gmt ? '2026-12-30 16:00:00' : '2026-12-30 17:00:00'; }
function clean_post_cache($id) { global $input; if ($input['hook'] ?? false) throw new RuntimeException('Cache hook failed.'); }
function wp_revisions_enabled($page) { global $input; return $input['revisions'] ?? true; }
function current_user_can($capability, ...$args) {
    global $input;
    // false: nobody; 'other': may edit posts, but not this page.
    $user = $input['user'] ?? true;
    return $user && ($capability === 'edit_posts' || ($capability === 'edit_post' && $args === [34] && $user !== 'other'));
}
$cleared = [];
function did_action($name) { global $cleared; return $name === 'et_core_static_resources_removed' ? count($cleared) : 0; }
// Like Divi 5.8: failed marker files and a missing user go unreported.
if ($input['cache'] ?? true) {
    class ET_Core_PageResource {
        static function get_cache_directory() { global $input; return $input['folder'] ?? '/missing'; }
        static function can_write_to_filesystem() { global $input; return ($input['cache'] ?? '') !== 'read-only'; }
        static function is_file_stale($path) { return file_exists($path . '.stale'); }
        static function remove_static_resources($id, $owner = 'core', $force = false, $slug = 'all') {
            global $cleared, $input;
            if (($input['cache'] ?? '') === 'broken') throw new Error('cache');
            if (!current_user_can('edit_posts') || ($input['cache'] ?? '') === 'silent') return;
            if (in_array($owner, $input['unknown'] ?? [], true)) return;
            $root = self::get_cache_directory();
            // Divi's own patterns: loose files by owner alone, everything else by prefix.
            [$o, $s] = [$owner === 'all' ? '*' : $owner, $slug === 'all' ? '*' : $slug];
            $patterns = ["et-$o-*", "$id/et-$o-$s*"];
            foreach (['tb', 'tb-for', 'wpe'] as $kind) {
                foreach (['*', '*/*', '*/*/*'] as $folder) $patterns[] = "$folder/et-$o-$s-*$kind-$id*";
            }
            foreach ($patterns as $pattern) {
                foreach (glob("$root/$pattern") as $path) if (!str_ends_with($path, '.stale')) touch($path . '.stale');
            }
            $cleared[] = [$id, get_post($id)->post_content];
        }
    }
}
function _wp_put_post_revision($page) {
    global $wpdb, $input;
    $kind = $input['revision'] ?? '';
    if ($kind === 'throws') throw new RuntimeException('Revision hook failed.');
    if ($kind === 'none') return 0;
    if ($kind === 'error') return new WP_Error();
    $content = $kind === 'filtered' ? str_replace('Vorher', '', $page->post_content) : $page->post_content;
    $title = $kind === 'title' ? 'wir' : $page->post_title;
    $wpdb->run($wpdb->prepare("INSERT INTO posts VALUES (35, 'revision', 'r', 'inherit', %s, %s, %s, %d, %s, %s)", $content, $page->post_modified, $page->post_modified_gmt, $page->ID, $title, $page->post_excerpt));
    // Hooks that work past WordPress, unnoticed by its object cache.
    if ($kind === 'removed') $wpdb->run('DELETE FROM posts WHERE ID = 35');
    if ($kind === 'moved') $wpdb->run('UPDATE posts SET post_parent = 7 WHERE ID = 35');
    return 35;
}
class WP_Error {}
function wp_delete_post_revision($id) {
    global $wpdb, $input;
    if ($input['veto'] ?? false) return null;
    $wpdb->run("DELETE FROM posts WHERE ID = $id");
}
function is_wp_error($value) { return $value instanceof WP_Error; }
foreach (['native-migration', 'cli'] as $file) require "wordpress/web/app/mu-plugins/bioco-import/includes/$file.php";
$error = null;
try { (new Bioco_Import_CLI_Command())->timeline_layout([], $input['flags']); } catch (Throwable $e) { $error = $e->getMessage(); }
$after = get_post(34);
$revisions = array_column($wpdb->run('SELECT post_content FROM posts WHERE ID = 35')[1], 0);
echo json_encode(['cleared' => $cleared, 'log' => $log, 'error' => $error, 'content' => $after->post_content, 'content_changed' => $after->post_content !== $before, 'saved' => $after->post_content === $before ? [] : [parse_blocks($after->post_content)],
    'status' => $after->post_status, 'revision' => $revisions === [] ? null : $revisions === [$before]]);
"""


SPACING = ('group', 'divi/spacing', 'BIOCO Section Spacing')
SECTION = ('module', 'divi/section', 'BIOCO Standard Section')
ROW = ('module', 'divi/row', 'BIOCO Content Row')


INHERITED = [SPACING, SECTION, ROW, ('module', 'divi/heading', 'BIOCO Display Heading'),
             ('group', 'divi/font', 'BIOCO Heading Typography'), ('group', 'divi/font-body', 'BIOCO Body Typography')]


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


def body_font(missing=False, **change):
    """The presets name this variable only by its theme token."""
    storage = divi()
    if missing:
        storage['variables']['fonts'] = {}
    for variable in storage['variables']['fonts'].values():
        variable.update(change)
    return storage


def decoration(device='desktop', **groups):
    return {'module': {'decoration': {k: {device: {'value': v}} for k, v in groups.items()}}}


def missing_preset(which):
    storage = divi()
    items = storage['presets'][which[0]][which[1]]['items']
    items.pop(saved_preset(storage, *which)['id'])
    return storage


def command(flags, blocks=(SAVED,), type='page', status='draft', race='', early='', storage=None, **more):
    result = php(CLI, {**more, 'flags': flags, 'blocks': list(blocks), 'type': type, 'status': status, 'race': race, 'early': early, 'divi': storage or divi()})
    left = (more.get('veto') or more.get('kept')) and result['revision'] is not None
    # A page the command changed or whose content someone else replaced has its former content as the only revision.
    assert left or 'restore' in flags or result['revision'] == (True if result['content_changed'] else None)
    return {key: result[key] for key in ('log', 'error', 'saved', 'content', 'cleared')}


def states(pages, storage=None):
    """State per page in one PHP process: former, current, unknown or refused."""
    script = FAKES + """
    $out = [];
    foreach ($input['pages'] as $page) {
        try { $out[] = bioco_import_timeline_plan(serialize_blocks($page), ['Bioco_Divi_Foundation', 'timeline_presets'])['state'] ?? 'unknown'; }
        catch (RuntimeException $error) { $out[] = 'refused'; }
    }
    echo json_encode($out);"""
    return php(script, {'pages': pages, 'divi': storage or divi()})


APPLY = {'post': '34', 'apply': True}


@pytest.fixture(scope='module')
def current():
    return _compose(next(item for item in _wir_plan() if item['block'] == 'timeline'))


def text_section(text='<p>Termine</p>'):
    return _compose({'block': 'rich-text', 'values': {'text': text}})


def test_the_known_state_becomes_exactly_the_current_import_and_stays_there(current):
    marker = {'blockName': None, 'attrs': {}, 'innerBlocks': [], 'innerHTML': '', 'innerContent': ['<!-- bioco:section timeline,timeline_2013 -->\n']}
    before = text_section()
    result = command(APPLY, (before, marker, SAVED, text_section('<p>Nachher</p>')))
    assert result['error'] is None and result['log'][-1] == 'converted 34.'
    saved = result['saved'][0]
    assert saved[0]['attrs'] == before['attrs'] and 'bioco:section timeline,' in saved[1]['innerHTML']
    timeline = next(b for b in saved if b['blockName'] == 'divi/section' and 'timeline' in json.dumps(b))
    assert [(b['blockName'], b['attrs']) for b in walk([timeline])] == [(b['blockName'], b['attrs']) for b in walk([current])]
    again = command(APPLY, saved)
    assert again['error'] is None and again['saved'] == [] and again['log'][-1] == 'unchanged 34: bereits umgestellt.'


def test_dry_run_is_the_default_and_names_the_recorded_fingerprints():
    for flags in ({'post': '34'}, {'post': '34', 'dry-run': True}):
        result = command(flags)
        assert result['error'] is None and result['saved'] == [] and result['log'][-1] == 'would-convert 34.'
        names, values = zip(*(line.split(': ') for line in result['log'][:-1]), strict=True)
        assert names == ('section', 'presets', 'result', 'result-presets') and all(len(v) == 64 for v in values)


def test_unknown_state_prints_its_fingerprints_and_the_compared_state():
    saved = copy.deepcopy(SAVED)
    controls(saved['innerBlocks'][1])['sizing']['desktop']['value']['maxWidth'] = '900px'
    known, unknown = command({'post': '34', 'dump': True}), command({'post': '34', 'dump': True}, (saved,))
    assert unknown['error'] == UNKNOWN and unknown['saved'] == []
    differs = [a.split(':')[0] for a, b in zip(known['log'][:4], unknown['log'][:4], strict=True) if a != b]
    assert differs == ['section']  # the converter overwrites this very width
    for result in (known, unknown):
        dump = json.loads(result['log'][4])
        for part in ('section', 'presets'):
            line = next(line for line in result['log'] if line.startswith(part + ':'))
            canonical = json.dumps(dump[part], ensure_ascii=False, separators=(',', ':'))
            assert line == part + ': ' + hashlib.sha256(canonical.encode()).hexdigest()
    assert '900px' in unknown['log'][4] and 'BIOCO Section Spacing' in unknown['log'][4]


@pytest.mark.parametrize('flags,options', [
    ({}, {}),
    ({'post': '0'}, {}),
    ({**APPLY, 'dry-run': True}, {}),
    ({**APPLY, 'dump': True}, {}),
    ({**APPLY, 'restore': '35'}, {}),
    ({'post': '34', 'restore': '35', 'dump': True}, {}),
    ({'post': '34', 'restore': True}, {}),
    ({'post': '34', 'restore': '0'}, {}),
    ({'post': '34', 'restore': '35'}, {}),
    ({'post': '99', 'apply': True}, {}),
    (APPLY, {'type': 'post'}),
    (APPLY, {'status': 'trash'}),
    (APPLY, {'blocks': (text_section(),)}),
    (APPLY, {'blocks': (SAVED, SAVED)}),
    (APPLY, {'blocks': (SAVED['innerBlocks'][0],)}),
])
def test_command_refuses_without_writing(flags, options):
    result = command(flags, **options)
    assert result['error'] and result['saved'] == [] and result['log'] == [] and result['cleared'] == []


MUTATE = FAKES + """
    $keep = $input['keep'];
    // Change and remove every single stored value below the named keys.
    $variants = function (array $node, array $path = []) use (&$variants, $keep) {
        foreach ($node as $key => $value) {
            if (in_array($key, $keep, true)) continue;
            if (is_array($value)) {
                foreach ($variants($value, [...$path, $key]) as $name => $variant) yield $name => [$key => $variant] + $node;
            } else {
                yield implode('.', [...$path, $key]) . ' changed' => [$key => 'x' . $value] + $node;
                yield implode('.', [...$path, $key]) . ' removed' => array_diff_key($node, [$key => true]);
            }
        }
    };
    $state = function (array $section) {
        try { return bioco_import_timeline_plan(serialize_blocks([$section]), ['Bioco_Divi_Foundation', 'timeline_presets'])['state'] ?? 'unknown'; }
        catch (RuntimeException $error) { return 'refused'; }
    };
    $total = 0; $accepted = [];
"""


@pytest.mark.parametrize('state', ['former', 'current'])
def test_every_single_changed_or_removed_value_is_refused(state, current):
    script = MUTATE + """
    if ($state($input['section']) !== $input['state']) throw new RuntimeException('base');
    $sections = function (array $block) use (&$sections, $variants) {
        foreach ($variants($block['attrs']) as $name => $attrs) yield $block['blockName'] . ' ' . $name => ['attrs' => $attrs] + $block;
        foreach ($block['innerBlocks'] as $i => $child) {
            foreach ($sections($child) as $name => $variant) {
                $copy = $block; $copy['innerBlocks'][$i] = $variant;
                yield "$i/$name" => $copy;
            }
        }
    };
    foreach ($sections($input['section']) as $name => $section) {
        $total++;
        if (!in_array($state($section), ['unknown', 'refused'], true)) $accepted[] = $name;
    }
    echo json_encode([$total, $accepted]);"""
    total, accepted = php(script, {'section': SAVED if state == 'former' else current, 'state': state, 'divi': divi(), 'keep': []})
    assert total > 800 and accepted == []


@pytest.mark.parametrize('state', ['former', 'current'])
def test_every_changed_value_in_inherited_presets_is_refused(state, current):
    script = MUTATE + """
    $original = $input['divi'];
    foreach ($input['inherited'] as [$type, $key, $id]) {
        foreach ($variants($original['presets'][$type][$key]['items'][$id]) as $name => $preset) {
            $input['divi'] = $original; $input['divi']['presets'][$type][$key]['items'][$id] = $preset;
            $total++;
            if ($state($input['section']) !== 'unknown') $accepted[] = "$id $name";
        }
    }
    echo json_encode([$total, $accepted]);"""
    presets = [(kind, key, saved_preset(divi(), kind, key, name)['id']) for kind, key, name in INHERITED]
    total, accepted = php(script, {'section': SAVED if state == 'former' else current, 'divi': divi(), 'inherited': presets, 'keep': ['created', 'updated']})
    assert total > 80 and accepted == []


@pytest.mark.parametrize('state', ['former', 'current'])
def test_every_changed_value_in_inherited_variables_is_refused(state, current):
    """All variables of the checked-in export and the body font: used ones stop the page, by ID or by theme token; others do not."""
    script = MUTATE + """
    $original = $input['divi'];
    $original['variables']['numbers']['gvid-fremd'] = ['label' => 'Fremd', 'value' => '9px', 'status' => 'active'];
    $stops = [];
    foreach ($original['variables'] as $type => $items) {
        foreach ($items as $id => $item) {
            $all = iterator_to_array($variants($item));
            $all['deleted'] = null;
            foreach ($all as $name => $variant) {
                $input['divi'] = $original;
                if ($variant === null) unset($input['divi']['variables'][$type][$id]);
                else $input['divi']['variables'][$type][$id] = $variant;
                $stops[$item['label']][$name] = $state($input['section']);
            }
        }
    }
    echo json_encode($stops);"""
    stops = php(script, {'section': SAVED if state == 'former' else current, 'divi': divi(), 'keep': ['label', 'order', 'type']})
    used = {'BIOCO Body Font', 'BIOCO Content Width', 'BIOCO Spacing 48px', 'BIOCO Text Base', 'BIOCO Text 3XL'}
    variants = {'value changed', 'value removed', 'status changed', 'status removed', 'deleted'}
    assert used < stops.keys() and 'Fremd' in stops
    for label, results in stops.items():
        assert results == dict.fromkeys(variants, 'unknown' if label in used else state), label


def edited(change, base=SAVED):
    tree = copy.deepcopy(base)
    change(tree)
    return tree


def rows(order):
    return lambda t: t.update(innerBlocks=[copy.deepcopy(t['innerBlocks'][i]) for i in order], innerContent=[None] * len(order))


def add(find, block):
    def change(tree):
        parent = find(tree)
        parent['innerBlocks'].append(copy.deepcopy(block))
        parent['innerContent'].append(None)
    return change


def header_column(tree):
    return tree['innerBlocks'][0]['innerBlocks'][0]


def badge(tree):
    return tree['innerBlocks'][1]['innerBlocks'][0]['innerBlocks'][0]


ADDED = {
    'badge minimum width': lambda t: merge(controls(badge(t)), {'sizing': {'desktop': {'value': {'minWidth': '600px'}}}}),
    'header column width': lambda t: merge(controls(header_column(t)), {'sizing': {'phone': {'value': {'minWidth': '600px'}}}}),
    'header column CSS': lambda t: header_column(t)['attrs'].update(css={'phone': {'value': {'mainElement': 'min-width:600px'}}}),
    'hover': lambda t: merge(controls(t['innerBlocks'][2]), {'spacing': {'desktop': {'hover': {'margin': {'top': '9px'}}}}}),
    'section width': lambda t: merge(controls(t), {'sizing': {'desktop': {'value': {'width': '50%'}}}}),
    'columns': lambda t: merge(t['innerBlocks'][1]['attrs']['module']['advanced'], {'columnStructure': {'phone': {'value': '1_2,1_2'}}}),
    'extra class': lambda t: css_class(t['innerBlocks'][1]).update({'class': 'bioco-timeline-item-row bioco-divi-timeline-item-row'}),
    'phone class': lambda t: t['attrs']['module']['advanced']['htmlAttributes'].update(phone={'value': {'class': 'x'}}),
    'attribute list': lambda t: merge(controls(t), {'attributes': {'desktop': {'value': {'attributes': [{'name': 'style', 'value': 'margin:9px'}]}}}}),
    'preset': lambda t: header_column(t)['attrs'].update(modulePreset=['editor-preset']),
    'colour': lambda t: merge(controls(t), {'background': {'desktop': {'value': {'color': '#ffffff'}}}}),
    'Divi default': lambda t: merge(controls(t), {'layout': {'desktop': {'value': {'display': 'block'}}}}),
    'entry order': rows([0, 2, 1, 3, 4, 5, 6]),
    'header last': rows([1, 2, 3, 4, 5, 6, 0]),
    'header between entries': rows([0, 1, 0, 2, 3, 4, 5, 6]),
    'no header': rows([1, 2, 3, 4, 5, 6]),
    'missing entry': rows([0, 1, 2, 3, 4, 5]),
    'duplicated entry': rows([0, 1, 1, 2, 3, 4, 5, 6]),
    'no rows': rows([]),
    'swapped columns': lambda t: t['innerBlocks'][1]['innerBlocks'].reverse(),
    'extra text': add(lambda t: t['innerBlocks'][1]['innerBlocks'][1], badge(SAVED)),
    'nested row': add(header_column, SAVED['innerBlocks'][1]),
    'nested section': add(header_column, SAVED),
    'nested ordinary row': add(lambda t: t['innerBlocks'][1]['innerBlocks'][1], text_section()['innerBlocks'][0]),
    'other block type': lambda t: t['innerBlocks'][1].update(blockName='divi/row-inner'),
    'invisible character that makes a grid cell': lambda t: t['innerBlocks'][1]['innerContent'].insert(1, '\v'),
    'loose HTML': lambda t: t['innerContent'].insert(1, '<p>lose</p>'),
}


@pytest.mark.parametrize('state', ['former', 'current'])
def test_additions_and_other_structures_are_refused(state, current):
    base = SAVED if state == 'former' else current
    assert states([[base]]) == [state]
    result = dict(zip(ADDED, states([[edited(change, base)] for change in ADDED.values()]), strict=True))
    assert {name for name, value in result.items() if value not in ('unknown', 'refused')} == set()


def test_mixed_states_are_refused(current):
    pages = []
    for source, other in ((SAVED, current), (current, SAVED)):
        pages.append([{**source, 'attrs': other['attrs']}])
        for index, row in enumerate(other['innerBlocks']):
            pages.append([{**source, 'innerBlocks': [row if i == index else old for i, old in enumerate(source['innerBlocks'])]}])
    # The header column and the header row's own values differ in every case.
    assert set(states(pages)) == {'unknown'}


def renamed(tree, gap='32px'):
    """A second timeline with other classes, another header label and an own gap."""
    for block in walk([tree]):
        block['attrs']['module'].pop('meta', None)
        css_class(block)['class'] = 'eigene-klasse'
        layout = controls(block).get('layout', {}).get('desktop', {}).get('value', {})
        if 'columnGap' in layout:
            layout['columnGap'] = gap


def wrapped(block):
    return {'blockName': 'divi/placeholder', 'attrs': {}, 'innerBlocks': [block], 'innerHTML': '', 'innerContent': [None]}


def grid_row(value):
    page = text_section()
    merge(page['innerBlocks'][0]['attrs'], {'module': {'decoration': {'layout': value}}})
    return page


def test_any_further_timeline_or_its_grid_stops_the_whole_page(current):
    same_grid = grid_row(controls(SAVED['innerBlocks'][1])['layout'])
    others = [
        SAVED, current, edited(renamed), wrapped(edited(renamed)), same_grid,
        grid_row({'phone': {'value': {'gridTemplateColumns': '120px  minmax(0,1fr)'}}}),
        edited(lambda t: css_class(t).pop('class')),
        SAVED['innerBlocks'][1], text_section('<div class="bioco-divi-timeline">x</div>'),
        {'blockName': None, 'attrs': {}, 'innerBlocks': [], 'innerHTML': '', 'innerContent': ['<div class="bioco-timeline-item-row"></div>']},
    ]
    pages = [page for other in others for page in ([other, SAVED], [SAVED, other])]
    assert states(pages) == ['refused'] * len(pages)
    for blocks in ((edited(renamed), SAVED), (SAVED, same_grid)):
        result = command(APPLY, blocks)
        assert '2 Timeline-Abschnitte' in result['error'] and result['saved'] == []


GRIDS = ['120px\tminmax(0, 1fr)', '120px\nminmax(0,\r\n1fr)', '120px\fminmax(0,\r1fr)', '120PX MINMAX(0,1FR)',
         '120px /* Jahr */ minmax(0, 1fr)', '120px min\\6d ax(0, 1fr)', '120px m\\inmax(0, 1fr)']


def test_a_second_timeline_is_noticed_in_any_notation():
    others = [grid_row({'desktop': {'value': {'gridTemplateColumns': grid}}}) for grid in GRIDS]
    others += [text_section(f'<div class="{css}">x</div>') for css in ('bioco&#45;timeline-badge', 'bioco&#x2d;divi-timeline', 'BIOCO-TIMELINE-BADGE')]
    others.append(edited(lambda t: t['attrs'].update(css={'desktop': {'value': {'freeForm': '.bioco\\2d timeline-badge{color:red}'}}}), text_section()))
    pages = [page for other in others for page in ([other, SAVED], [SAVED, other])]
    pages += [[SAVED, other['innerBlocks'][0]] for other in others[:-1]]
    assert states(pages) == ['refused'] * len(pages)


@pytest.mark.parametrize('kind', ['element', 'group', 'group in element', 'element default', 'variable', 'css variable'])
def test_a_second_timeline_that_inherits_its_grid_is_noticed(kind):
    storage = divi()
    grid = '120px minmax(0, 1fr)'
    if 'variable' in kind:
        storage['variables']['strings'] = {'gvid-raster': {'label': 'Raster', 'value': grid, 'status': 'active'}}
        grid = '$variable({"type":"content","value":{"name":"gvid-raster","settings":{}}})$' if kind == 'variable' else 'var(--gvid-raster)'
    attrs = decoration(layout={'display': 'grid', 'gridTemplateColumns': grid})
    ref = {'module.decoration.layout': {'presetId': ['raster'], 'groupName': 'divi/layout'}}
    rows_, groups = storage['presets']['module']['divi/row'], storage['presets']['group']
    groups['divi/layout'] = {'default': '', 'items': {'raster': {'id': 'raster', 'name': 'Raster', 'attrs': attrs}}}
    rows_['items']['raster'] = {'id': 'raster', 'name': 'Raster', **({'groupPresets': ref} if kind == 'group in element' else {'attrs': attrs})}
    second = edited(renamed)
    for row in second['innerBlocks'][1:]:
        controls(row).pop('layout')
        row['attrs'].pop('modulePreset')
        if kind == 'group':
            row['attrs']['groupPreset'] = ref
        elif kind == 'element default':
            rows_['default'] = 'raster'
        else:
            row['attrs']['modulePreset'] = ['raster']
    # The same presets without a second timeline: only a default also reaches the known section.
    assert states([[SAVED, text_section()]], storage) == ['refused' if kind == 'element default' else 'former']
    assert states([[second, SAVED], [SAVED, second], [SAVED, second['innerBlocks'][1]]], storage) == ['refused'] * 3
    assert command(APPLY, (SAVED, second), storage=storage)['saved'] == []


@pytest.mark.parametrize('value', ['120px minmax(0, 1fr)', '$variable({"type":"content","value":{"name":"gvid-raster","settings":{}}})$'])
def test_a_grid_from_a_group_default_is_not_reported_as_lying_outside(value):
    storage = default_preset('group', 'divi/layout', decoration(layout={'gridTemplateColumns': value}))
    storage['variables']['strings'] = {'gvid-raster': {'label': 'Raster', 'value': '120px minmax(0, 1fr)', 'status': 'active'}}
    timeline = raw(SAVED)
    for content in (timeline, '\n ' + timeline + '\n', '<!-- wp:html --><p>x</p><!-- /wp:html -->' + timeline,
                    '<!-- wp:divi/placeholder -->' + timeline + '<!-- /wp:divi/placeholder -->',
                    '<!-- wp:divi/layout --><!-- wp:paragraph --><p>x</p><!-- /wp:paragraph --><!-- /wp:divi/layout -->' + timeline):
        result = command({'post': '34', 'dump': True}, content=content, storage=storage)
        assert result['error'] == UNKNOWN and len(result['log']) == 5
    # A module outside sections can inherit it, whatever its namespace and wrapper.
    for module in ('divi/text', 'bioco-divi/group-cards', 'fremd/modul'):
        for wrapper in ('', 'divi/placeholder', 'divi/layout', 'group'):
            block = f'<!-- wp:{module} /-->'
            block = f'<!-- wp:{wrapper} -->{block}<!-- /wp:{wrapper} -->' if wrapper else block
            for content in (block + timeline, timeline + block):
                assert 'ausserhalb' in command(APPLY, content=content, storage=storage)['error']


@pytest.mark.parametrize('module', ['divi/text', 'bioco-divi/group-cards', 'fremd/modul'])
def test_an_inherited_mark_outside_sections_is_noticed_for_any_module(module):
    marked = decoration(attributes={'attributes': [{'name': 'class', 'value': 'bioco-timeline-item-row'}]})
    ref = {'module.decoration.attributes': {'presetId': ['eigen'], 'groupName': 'divi/attributes'}}
    default, group = default_preset('module', module, marked), default_preset('group', 'divi/attributes', marked)
    explicit = copy.deepcopy(default)
    explicit['presets']['module'][module]['default'] = group['presets']['group']['divi/attributes']['default'] = ''
    linked = copy.deepcopy(group)
    linked['presets']['module'][module] = {'default': 'v', 'items': {'v': {'id': 'v', 'name': 'V', 'groupPresets': ref}}}
    for storage, attrs in ((default, {}), (explicit, {'modulePreset': ['eigen']}), (group, {'groupPreset': ref}), (linked, {})):
        block = {'blockName': module, 'attrs': attrs, 'innerBlocks': [], 'innerHTML': '', 'innerContent': []}
        assert states([[block, SAVED], [SAVED, block], [wrapped(block), SAVED]], storage) == ['refused'] * 3


@pytest.mark.parametrize('kind', ['numbers', 'strings', 'colors'])
def test_variable_modes_stop_the_conversion_even_when_recorded(kind, current, tmp_path, monkeypatch):
    modes = {kind: {'modes': {'kompakt': {'gvid-x': '2rem'}}}}
    for tree in (SAVED, current):
        result = command(APPLY, (tree,), modes=modes)
        assert result['error'] == UNKNOWN and result['saved'] == []
    grid = {'strings': {'modes': {'kompakt': {'gvid-x': '120px minmax(0, 1fr)'}}}}
    assert 'Timeline-Abschnitte' in command(APPLY, (SAVED, text_section()), modes=grid)['error']
    # Empty groups are no modes.
    assert command({'post': '34'}, modes={kind: {'modes': [], 'groups': []}})['error'] is None
    plugins = 'wordpress/web/app/mu-plugins/bioco-import/includes/'
    shutil.copytree(ROOT / plugins, tmp_path / 'includes')
    (tmp_path / 'includes/timeline-migration.php').write_text(recorded(SAVED, modes=modes))
    monkeypatch.setattr('test_wordpress_timeline_layout_migration.CLI', CLI.replace(plugins, str(tmp_path / 'includes') + '/'))
    for flags in (APPLY, {'post': '34'}):
        result = command(flags, modes=modes)
        assert 'Variablen-Modi' in result['error'] and result['saved'] == []
    assert command(APPLY, (current,), modes=modes)['log'][-1] == 'unchanged 34: bereits umgestellt.'


def raw(*blocks):
    return php(FAKES + "echo json_encode(serialize_blocks($input['blocks']));", {'blocks': list(blocks)})


def test_every_byte_outside_the_timeline_stays():
    converted = command(APPLY, content=raw(SAVED))['content']
    assert converted != raw(SAVED)
    before = ('<!-- bioco:section text -->\n<!-- wp:html -->0<!-- /wp:html -->\n'
              '<!--  wp:divi/section {"module":{},"b":"\\u00fc/\\/ä"}  -->\n<!-- wp:html -->0<!-- /wp:html --><!-- /wp:divi/section -->\n\n'
              '<!-- wp:divi/section {"x":{}} /--><!-- wp:divi/section --><!-- wp:divi/section {} --><!-- /wp:divi/section --><!-- /wp:divi/section -->')
    after = '\n<!-- wp:core/spacer {"a":{},"b":[]} /-->loser Text\n<!-- wp:divi/section {"y":{}} --><!-- /wp:divi/section -->\n'
    result = command(APPLY, content=before + raw(SAVED) + after)
    assert result['error'] is None
    assert result['content'] == before + converted + after
    # Also inside a wrapper.
    opening, closing = '<!-- wp:divi/placeholder {"z":{}} -->', '<!-- /wp:divi/placeholder -->'
    assert command(APPLY, content=opening + raw(SAVED) + closing)['content'] == opening + converted + closing


@pytest.mark.parametrize('damage', ['<!-- /wp:divi/section -->', '<!-- wp:divi/section -->'])
def test_unbalanced_sections_are_refused(damage):
    for content in (damage + raw(SAVED), raw(SAVED) + damage):
        result = command(APPLY, content=content)
        assert 'verschachtelt' in result['error'] and result['content'] == content


@pytest.mark.parametrize('damage', ['<!-- /wp:html -->', '<!-- /wp:divi/row -->'])
def test_a_section_wordpress_does_not_read_as_one_is_refused(damage):
    content = damage + raw(SAVED)
    result = command(APPLY, content=content)
    assert 'beschädigt' in result['error'] and result['content'] == content


def recorded(tree, storage=None, **more):
    """The command with this very state added to the known ones, as a pull request would."""
    prints = dict(line.split(': ') for line in command({'post': '34'}, (tree,), storage=storage, **more)['log'][:4])
    source = (ROOT / 'wordpress/web/app/mu-plugins/bioco-import/includes/timeline-migration.php').read_text()
    entry = "'neu' => [" + ', '.join(f"'{k}' => '{v}'" for k, v in prints.items()) + '],'
    source = source.replace("    return [\n        // Import of content-seed", '    return [' + entry + "\n        // Import of content-seed", 1)
    assert entry in source
    return source


def test_a_newly_recorded_state_converts_once(current, tmp_path, monkeypatch):
    def with_variable(tree):
        controls(tree['innerBlocks'][1])['sizing']['desktop']['value']['maxWidth'] = \
            '$variable({"type":"content","value":{"name":"gvid-breite","settings":{}}})$'

    def with_title(tree):
        header_column(tree)['innerBlocks'][0]['attrs']['title']['innerContent']['desktop']['value'] = 'Geschichte'

    storage = divi()
    storage['variables']['numbers']['gvid-breite'] = {'label': 'Breite', 'value': '1040px', 'status': 'active'}
    plugins = 'wordpress/web/app/mu-plugins/bioco-import/includes/'
    for tree, expected in ((edited(with_variable), ['converted 34.', 'unchanged 34: bereits umgestellt.']),
                           (edited(with_title), ['converted 34.', 'unchanged 34: bereits umgestellt.']),
                           (edited(with_title, current), ['unchanged 34: bereits umgestellt.'] * 2)):
        includes = tmp_path / 'includes'
        shutil.copytree(ROOT / plugins, includes, dirs_exist_ok=True)
        (includes / 'timeline-migration.php').write_text(recorded(tree, storage))
        monkeypatch.setattr('test_wordpress_timeline_layout_migration.CLI', CLI.replace(plugins, str(includes) + '/'))
        first = command(APPLY, (tree,), storage=storage)
        second = command(APPLY, content=first['content'], storage=storage)
        assert [first['log'][-1], second['log'][-1]] == expected and second['saved'] == []
        monkeypatch.undo()


def test_ordinary_sections_do_not_matter_and_stay():
    label = text_section()
    label['attrs']['module']['meta'] = {'adminLabel': {'desktop': {'value': 'Zeitleiste'}}}
    grid = grid_row({'desktop': {'value': {'display': 'grid', 'gridTemplateColumns': '1fr 1fr'}}})
    assert states([[label, SAVED, grid], [wrapped(SAVED)]]) == ['former', 'former']
    saved = command(APPLY, (label, SAVED, grid))['saved'][0]
    assert [saved[0]['attrs'], saved[2]['innerBlocks'][0]['attrs']] == [label['attrs'], grid['innerBlocks'][0]['attrs']]


def test_only_key_order_and_empty_leftovers_are_ignored():
    def reverse(node):
        return {k: reverse(v) for k, v in reversed(node.items())} if isinstance(node, dict) else node
    tree = copy.deepcopy(SAVED)
    for block in walk([tree]):
        block['attrs'] = reverse(block['attrs'])
        controls(block)['transform'] = {'desktop': {'value': {}}}
    assert states([[tree]]) == ['former']


@pytest.mark.parametrize('storage', [
    *[missing_preset(which) for which in INHERITED],
    edit_preset(SECTION, decoration(sizing={'width': '50%'})),
    edit_preset(SPACING, decoration('phone', spacing={'padding': {'left': '4px'}}), ('styleAttrs',)),
    edit_preset(SPACING, decoration(sizing={'width': '50%'}), ('renderAttrs',)),
    edit_preset(SECTION, {'css': {'desktop': {'value': {'mainElement': 'margin:9px'}}}}),
    edit_preset(ROW, decoration('tablet', sizing={'width': '100%'})),
    edited_variable('BIOCO Spacing 48px', value='72px'),
    edited_variable('BIOCO Spacing 48px', status='archived'),
    edited_variable('BIOCO Content Width', value='1200px'),
    body_font(value='Georgia, serif'),
    body_font(status='archived'),
    body_font(missing=True),
    *[default_preset('module', 'divi/' + name, decoration(sizing={'minWidth': '600px'})) for name in ('section', 'row', 'column', 'heading', 'text')],
    default_preset('module', 'divi/text', {'css': {'phone': {'value': {'mainElement': 'min-width:600px'}}}}),
    default_preset('module', 'divi/column', decoration(attributes={'attributes': [{'name': 'style', 'value': 'margin-bottom:40px'}]})),
    default_preset('group', 'divi/spacing', decoration(spacing={'padding': {'left': '30px'}})),
    default_preset('group', 'divi/neu', decoration(spacing={'padding': {'left': '30px'}})),
])
def test_other_inherited_presets_stop_the_conversion_and_the_repetition(storage, current):
    assert states([[SAVED], [current]], storage) == ['unknown', 'unknown']
    result = command(APPLY, storage=storage)
    assert result['error'] == UNKNOWN and result['saved'] == []


def test_a_variable_named_as_css_counts():
    """var(--gvid-…) is the same variable as Divi's own $variable(…)$ notation."""
    logs = []
    for value in ('10px', '900px'):
        storage = default_preset('module', 'divi/row', decoration(sizing={'minWidth': 'var(--gvid-mein)'}))
        storage['variables']['numbers']['gvid-mein'] = {'label': 'Mein', 'value': value, 'status': 'active'}
        logs.append(command({'post': '34', 'dump': True}, storage=storage)['log'])
        assert f'"value":"{value}"' in logs[-1][4]
    assert logs[0][1].startswith('presets: ') and logs[0][1] != logs[1][1]


def test_a_variable_behind_a_variable_counts():
    storage, other = divi(), divi()
    for target, value in ((storage, '48px'), (other, '72px')):
        merge(target['variables']['numbers'], {'gvid-innen': {'label': 'Innen', 'value': value, 'status': 'active'}})
        next(v for v in target['variables']['numbers'].values() if v['label'] == 'BIOCO Spacing 48px')['value'] = \
            '$variable({"type":"content","value":{"name":"gvid-innen","settings":{}}})$'
    logs = [command({'post': '34'}, storage=s)['log'][1] for s in (storage, other)]
    assert logs[0].startswith('presets: ') and logs[0] != logs[1]


@pytest.mark.parametrize('storage', [
    default_preset('module', 'divi/column', {}),
    default_preset('module', 'divi/button', decoration(spacing={'margin': {'top': '9px'}})),
    edit_preset(('module', 'divi/column', 'BIOCO Surface Card'), decoration(spacing={'margin': {'top': '9px'}})),
])
def test_presets_the_timeline_does_not_inherit_do_not_stop_it(storage):
    assert command(APPLY, storage=storage)['error'] is None


@pytest.mark.parametrize('race', [
    "UPDATE posts SET post_status = 'trash', post_modified = '2026-12-02 10:00:00'",
    "UPDATE posts SET post_status = 'trash'",
    "UPDATE posts SET post_status = 'publish'",
    "UPDATE posts SET post_type = 'post'",
    "UPDATE posts SET post_modified = '2026-12-02 10:00:00'",
    "UPDATE posts SET post_content = REPLACE(post_content, 'Zeitleiste', 'zeitleiste') WHERE ID = 34",
])
def test_any_save_between_reading_and_writing_wins(race):
    result = command(APPLY, race=race)
    edited = 'post_content' in race
    assert result['error'] == 'wir: Concurrent edit: wir' + (' Die Revision 35 bleibt erhalten.' if edited else '') and 'converted 34.' not in result['log']
    assert edited or result['saved'] == []


@pytest.mark.parametrize('race', [
    'DELETE FROM posts WHERE ID = 35',
    "UPDATE posts SET post_content = REPLACE(post_content, 'Zeitleiste', 'zeitleiste') WHERE ID = 35",
    'UPDATE posts SET post_parent = 7 WHERE ID = 35',
    "UPDATE posts SET post_type = 'post' WHERE ID = 35",
    "UPDATE posts SET post_title = 'wir' WHERE ID = 34",
])
def test_the_page_is_only_written_while_its_backup_exists(race):
    result = command(APPLY, content=raw(SAVED), race=race)
    assert result['error'] == 'wir: Concurrent edit: wir' and result['content'] == raw(SAVED) and result['cleared'] == []
    assert 'Alter Stand gesichert als Revision 35.' in result['log'] and 'converted 34.' not in result['log']


PRESET_SAVES = [
    "UPDATE options SET option_value = REPLACE(option_value, '1789587050', '1789587051') WHERE option_name = 'et_divi_builder_global_presets_d5'",
    "UPDATE options SET option_value = REPLACE(option_value, '48px', '72px') WHERE option_name = 'et_divi_global_variables'",
    "UPDATE options SET option_value = REPLACE(option_value, 'BIOCO', 'bioco') WHERE option_name = 'et_divi_global_variables'",
    "INSERT INTO options VALUES ('et_divi_builder_global_presets_ng', 'a:0:{}')",
    "DELETE FROM options WHERE option_name = 'et_divi_builder_global_presets_d5'",
]


@pytest.mark.parametrize('save', PRESET_SAVES)
def test_a_preset_save_between_check_and_write_wins(save):
    result = command(APPLY, race=save)
    assert result['error'] == 'wir: Concurrent edit: wir' and result['saved'] == []


@pytest.mark.parametrize('save', PRESET_SAVES)
def test_a_preset_save_after_wordpress_loaded_its_options_is_noticed(save):
    result = command(APPLY, early=save)
    assert 'presets were just saved' in result['error'] and result['saved'] == []


def test_unknown_preset_storage_is_refused():
    script = CLI.replace("$options = ['et_divi_builder_global_presets_d5' =>", "$options = ['other' =>")
    payload = {'flags': APPLY, 'blocks': [SAVED], 'type': 'page', 'status': 'draft', 'race': '', 'early': '', 'divi': divi()}
    result = php(script, payload)
    assert 'storage was not found' in result['error'] and result['saved'] == []


def test_apply_clears_the_css_cache_of_the_saved_page_and_the_dry_run_does_not():
    first = command(APPLY)
    assert first['error'] is None and first['cleared'] == [[34, first['content']]]
    # A repetition writes nothing, but clears again: this repairs an unconfirmed first run.
    again = command(APPLY, content=first['content'])
    assert again['saved'] == [] and again['cleared'] == [[34, first['content']]]
    for content in (raw(SAVED), first['content']):
        preview = command({'post': '34'}, content=content, user=False)
        assert preview['error'] is None and preview['cleared'] == []


@pytest.mark.parametrize('missing,word', [({'user': False}, '--user'), ({'user': 'other'}, '--user'), ({'cache': False}, 'CSS-Cache'), ({'cache': 'read-only'}, 'CSS-Cache')])
def test_apply_needs_a_way_to_clear_the_css_cache_before_it_writes(missing, word):
    result = command(APPLY, **missing)
    assert word in result['error'] and result['saved'] == [] and result['log'] == []


@pytest.mark.parametrize('failure', [{'cache': 'silent'}, {'cache': 'broken'}, {'hook': True}, {'late': True}])
def test_a_later_problem_says_that_the_page_is_saved(failure):
    result = command(APPLY, **failure)
    assert 'umgestellt, aber' in result['error'] and len(result['saved']) == 1
    assert 'converted 34.' not in result['log']
    # A failing WordPress hook does not keep Divi from clearing.
    assert len(result['cleared']) == ('cache' not in failure)


def block_marker(path):
    """Divi's marker for this file cannot be written: its name points into a missing folder."""
    marker = path.with_name(path.name + '.stale')
    marker.symlink_to(path.parent / 'fehlt' / 'marker')
    return marker


@pytest.mark.parametrize('stuck', ['et-core-unified-34-1.css', '777/et-core-unified-wpe-34.css', '34/et-divi-dynamic-late.css', '777/et-core-unified-tb-34-tb-9-777.css', '777/et-core-unified-tb-for-34.css'])
def test_css_that_stays_valid_is_not_a_success(stuck, tmp_path):
    names = ['et-core-unified-34-1.css', '777/et-core-unified-wpe-34.css', '34/et-core-unified-34.min.css', '34/et-divi-dynamic-late.css', '777/et-core-unified-tb-34-tb-9-777.css', '777/et-core-unified-tb-for-34.css']
    others = ['777/et-core-unified-777.css', '340/et-core-unified-340.css', '777/et-divi-dynamic-tb-341.css', '34/fremd.css']
    for name in names + others:
        (tmp_path / name).parent.mkdir(exist_ok=True)
        (tmp_path / name).write_text('alt')
    folder = str(tmp_path)
    marker = block_marker(tmp_path / stuck)
    result = command(APPLY, folder=folder)
    assert Path(stuck).name in result['error'] and 'umgestellt, aber' in result['error'] and len(result['saved']) == 1
    # Still stuck, then repaired.
    again = {'content': result['content'], 'folder': folder}
    assert Path(stuck).name in command(APPLY, **again)['error']
    marker.unlink()
    assert command(APPLY, **again)['error'] is None
    assert [name for name in others if (tmp_path / (name + '.stale')).exists()] == []


@pytest.mark.parametrize('linked', [False, True])
def test_a_newer_date_and_a_linked_folder_hide_no_valid_css(linked, tmp_path):
    folder, target = tmp_path / 'cache', tmp_path / 'ziel'
    folder.mkdir()
    (target if linked else folder / '34').mkdir()
    if linked:
        (folder / '34').symlink_to(target)
    path = folder / '34/et-core-unified-34.css'
    path.write_text('alt')
    os.utime(path, (time.time() + 60,) * 2)
    block_marker(path)
    result = command(APPLY, folder=str(folder))
    assert path.name in result['error'] and 'umgestellt, aber' in result['error']


@pytest.mark.parametrize('later', ['Später', raw(SAVED)])
def test_the_backup_stays_if_someone_saved_after_an_unclear_write(later):
    """The write worked, a hook failed and another editor saved before the command looked again."""
    former = raw(SAVED)
    other = "UPDATE posts SET post_content = '" + later.replace("\\", "\\\\" if os.environ.get('BIOCO_TEST_MYSQL_SOCKET') else "\\").replace("'", "''") + "' WHERE ID = 34"
    result = command(APPLY, content=former, late=True, after=other, kept=True)
    assert 'Query hook failed. Die Revision 35 bleibt erhalten.' in result['error'] and result['content'] == later


def test_a_revision_that_cannot_be_removed_is_named():
    page = (text_section('<p>Vorher</p>'), SAVED)
    assert 'Die Revision 35 ist noch vorhanden.' in command(APPLY, page, revision='filtered', veto=True)['error']
    result = command(APPLY, race="UPDATE posts SET post_status = 'publish' WHERE ID = 34", veto=True)
    assert 'Concurrent edit: wir Die Revision 35' in result['error'] and result['saved'] == []
    assert 'Alter Stand gesichert als Revision 35.' in command(APPLY)['log']


@pytest.mark.parametrize('revision', ['throws', 'none', 'error', 'filtered', 'removed', 'moved', 'title'])
def test_without_an_exact_revision_nothing_is_written(revision):
    result = command(APPLY, (text_section('<p>Vorher</p>'), SAVED), revision=revision)
    assert result['error'] and result['saved'] == [] and result['cleared'] == []


def test_without_revisions_nothing_is_written(current):
    for flags in (APPLY, {'post': '34'}):
        result = command(flags, revisions=False)
        assert 'Revisionen' in result['error'] and result['saved'] == [] and result['cleared'] == []
    assert command(APPLY, (current,), revisions=False)['error'] is None


@pytest.mark.parametrize('name', ['et_divi_builder_global_presets_d5', 'et_divi_builder_global_presets_ng', 'et_divi_global_variables'])
def test_filtered_preset_values_are_refused(name):
    """The guarded row would not be what the fingerprint was computed from."""
    result = command(APPLY, filter={name: {'other': 'value'}})
    assert 'A filter changes' in result['error'] and result['saved'] == []


def test_only_files_of_exactly_this_page_are_cleared(tmp_path):
    """Divi looks for prefixes: page 34 would also hit 340, and every loose file of an owner."""
    own = ['34/et-core-unified-34.min.css', '34/et-divi-dynamic-tb-9-34-late.css', '777/et-core-unified-tb-for-34.min.css',
           'a/b/c/et-core-unified-wpe-34-777.css', 'et-core-unified-34-1789587050.min.css']
    foreign = ['777/et-core-unified-tb-for-340.css', '777/et-core-unified-tb-340-777.css', '777/et-core-unified-wpe-341.css', '777/et-core-unified-tb-for-134.css',
               '340/et-core-unified-340.min.css', 'et-core-unified-340.min.css', 'et-core-unified-7-34.css', 'et-custom-fremd.css', 'et-divi-customizer-global.min.css', '34/fremd.css']
    for name in own + foreign:
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text('alt')
    # An owner this Divi does not know leaves everything as it is; the next one is used.
    result = command(APPLY, folder=str(tmp_path), unknown=['monarch'])
    assert result['error'] is None and len(result['cleared']) == 1
    assert sorted(str(p.relative_to(tmp_path)) for p in tmp_path.rglob('*.stale')) == sorted(name + '.stale' for name in own)


@pytest.mark.parametrize('cache', ['broken', 'silent'])
def test_the_files_are_cleared_even_if_divi_or_a_hook_fails(cache, tmp_path):
    path = tmp_path / '34/et-core-unified-34.min.css'
    path.parent.mkdir()
    path.write_text('alt')
    result = command(APPLY, folder=str(tmp_path), cache=cache)
    assert 'umgestellt, aber' in result['error'] and path.with_name(path.name + '.stale').exists()


def test_loose_files_of_every_owner_stop_the_command_before_it_writes(tmp_path):
    for owner in ('custom', 'monarch', 'bloom', 'extra', 'epanel', 'builder', 'divi', 'core'):
        (tmp_path / f'et-{owner}-fremd.css').write_text('alt')
    result = command(APPLY, folder=str(tmp_path))
    assert 'Stammordner' in result['error'] and result['saved'] == [] and list(tmp_path.glob('*.stale')) == []


RESTORE = {'post': '34', 'restore': '35'}


@pytest.fixture(scope='module')
def converted():
    """Former page, page as the command wrote it and the revision it left behind."""
    former = raw(text_section('<p>Vorher</p>'), SAVED, text_section('<p>Nachher</p>'))
    return former, command(APPLY, content=former)['content'], [35, 'revision', 34, former, 'Wir']


def test_restore_brings_back_exactly_the_former_page(converted):
    former, page, revision = converted
    preview = command({**RESTORE, 'dry-run': True}, content=page, rows=[revision], user=False)
    assert preview['error'] is None and preview['saved'] == [] and preview['cleared'] == [] and preview['log'] == ['would-restore 34.']
    result = command(RESTORE, content=page, rows=[revision])
    assert result['error'] is None and result['content'] == former and result['log'][-1] == 'restored 34.'
    assert result['cleared'] == [[34, former]]
    again = command(RESTORE, content=former, rows=[revision])
    assert again['error'] is None and again['saved'] == [] and again['log'][-1] == 'unchanged 34: bereits zurückgestellt.'
    assert again['cleared'] == [[34, former]]
    assert command(APPLY, content=former)['content'] == page


def test_restore_works_after_the_presets_changed(converted):
    former, page, revision = converted
    result = command(RESTORE, content=page, rows=[revision], storage=edit_preset(SPACING, decoration(spacing={'padding': {'top': '1px'}})))
    assert result['error'] is None and result['content'] == former


@pytest.mark.parametrize('change,word', [
    ('title', 'seit der Umstellung geändert'), ('excerpt', 'seit der Umstellung geändert'),
    ('paragraph', 'seit der Umstellung geändert'), ('timeline', 'seit der Umstellung geändert'),
    ('missing', 'nicht gefunden'), ('foreign', 'nicht gefunden'), ('page', 'nicht gefunden'),
    ('converted', 'keinen bekannten alten Stand'), ('other', 'keinen bekannten alten Stand'), ('user', '--user'), ('owner', '--user'),
])
def test_restore_refuses_everything_else_without_writing(change, word, converted):
    former, page, revision = converted
    user, early = True, ''
    if change == 'title':
        early = "UPDATE posts SET post_title = 'Wir alle' WHERE ID = 34"
    if change == 'excerpt':
        early = "UPDATE posts SET post_excerpt = 'über uns' WHERE ID = 34"
    if change == 'paragraph':
        page = page.replace('Nachher', 'Später')
    if change == 'timeline':
        page = page.replace('Zeitleiste', 'zeitleiste')
    if change == 'foreign':
        revision = [35, 'revision', 7, former, 'Wir']
    if change == 'page':
        revision = [35, 'page', 34, former, 'Wir']
    if change == 'converted':
        revision = [35, 'revision', 34, page, 'Wir']
    if change == 'other':
        def narrow(tree):
            controls(tree['innerBlocks'][1])['sizing']['desktop']['value']['maxWidth'] = '900px'
        revision = [35, 'revision', 34, former.replace(raw(SAVED), raw(edited(narrow))), 'Wir']
    if change in ('user', 'owner'):
        user = False if change == 'user' else 'other'
    result = command(RESTORE, content=page, rows=[] if change == 'missing' else [revision], user=user, early=early)
    assert word in result['error'] and result['content'] == page and result['cleared'] == [] and result['log'] == []


@pytest.mark.parametrize('race', [
    "UPDATE posts SET post_content = REPLACE(post_content, 'Nachher', 'nachher') WHERE ID = 34",
    "UPDATE posts SET post_title = 'Wir alle' WHERE ID = 34",
    "UPDATE posts SET post_status = 'trash' WHERE ID = 34",
    'DELETE FROM posts WHERE ID = 35',
])
def test_any_save_before_the_restore_is_written_wins(race, converted):
    former, page, revision = converted
    result = command(RESTORE, content=page, rows=[revision], race=race)
    assert result['error'] == 'wir: Concurrent edit: wir' and result['cleared'] == []
    assert result['content'] == (page.replace('Nachher', 'nachher') if 'Nachher' in race else page)


@pytest.mark.parametrize('failure', [{'cache': 'silent'}, {'cache': 'broken'}, {'hook': True}, {'late': True}])
def test_a_problem_after_the_restore_says_that_the_page_is_restored(failure, converted):
    former, page, revision = converted
    result = command(RESTORE, content=page, rows=[revision], **failure)
    assert 'zurückgestellt, aber' in result['error'] and result['content'] == former and result['log'] == []
