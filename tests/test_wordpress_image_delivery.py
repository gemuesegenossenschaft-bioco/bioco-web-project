"""The converter must not replace Divi sizing or unrelated image filters."""
import json
import subprocess
from pathlib import Path

import pytest


CALLBACK = (Path(__file__).parents[1] / 'wordpress/web/app/mu-plugins/bioco-core/includes/image-delivery.php')


@pytest.mark.parametrize('plugin,admin,removed', [(True, False, True), (False, False, False), (True, True, False)])
def test_late_theme_filters_are_removed_only_for_frontend_conversion(plugin, admin, removed):
    code = '''
define('ABSPATH', '/fixture/');
$actions = []; $filters = [];
function add_filter() {}
function add_action($hook, $callback, $priority = 10) { $GLOBALS['actions'][$hook][] = $callback; }
function remove_filter($hook, $callback, $priority = 10) { unset($GLOBALS['filters'][$hook][$callback]); }
function is_admin() { return ADMIN_REQUEST; }
'''
    code += f"define('ADMIN_REQUEST', {'true' if admin else 'false'});\n"
    if plugin:
        code += "function webp_uploads_get_image_output_format() { return 'webp'; }\n"
    code += f"require '{CALLBACK}';\n"
    # Divi registers these after after_setup_theme. Exercise the lifecycle,
    # including another plugin's filter that must remain in the chain.
    code += '''
foreach ($actions['after_setup_theme'] ?? [] as $callback) { $callback(); }
$filters = [
 'wp_calculate_image_srcset' => ['et_filter_wp_calculate_image_srcset'=>true, 'other_plugin'=>true],
 'wp_calculate_image_sizes' => ['et_filter_wp_calculate_image_sizes'=>true, 'other_plugin'=>true],
];
foreach ($actions['wp_loaded'] ?? [] as $callback) { $callback(); }
echo json_encode($filters);
'''
    result = subprocess.run(['php', '-r', code], text=True, capture_output=True, check=True)
    assert not result.stderr
    filters = json.loads(result.stdout)
    for hook in ('srcset', 'sizes'):
        values = filters['wp_calculate_image_' + hook]
        assert values['other_plugin']
        assert ('et_filter_wp_calculate_image_' + hook not in values) == removed


LOADER = 'https://bioco.ch/wp-content/webpc-passthru.php'
UPLOADS = 'https://bioco.ch/wp-content/uploads/2026/08/'
PHOTO = UPLOADS + 'hof.jpg'
WRAPPED = f'{LOADER}?src={PHOTO}&amp;nocache=1'
IMAGE = f'<img src="{PHOTO}">'
CONVERTED = f'<img src="{WRAPPED}">'
HEAD = (f'<title>Hof $1 \\0</title><meta property="og:image" content="{PHOTO}" />\n'
        f'<script type="application/ld+json">{{"url":"{PHOTO}"}}</script>\n')


def response(steps, *, mode='passthru', errors=False, plugin=True, admin=False, sitemap=''):
    """Run WordPress hooks around the buffer of Converter for Media.

    The stub follows PassthruLoader (the same in 6.7.0 and 6.7.7): it opens its
    buffer on init 10, asks webpc_dir_name for the directories when the buffer
    closes, and wraps every upload URL it finds. Returns the response and the
    number of buffers that were open before the plugin.
    """
    code = r"""
namespace WebpConverter\Loader {
    if (PLUGIN) { class PassthruLoader {
        public function start_buffering() {
            ob_start(function ($html) {
                $dir = apply_filters('webpc_dir_name', 'wp-content/uploads', 'uploads');
                if (!$dir) return $html;
                return preg_replace('/(https?:\/\/(?:[^\s()"\']+)(?:' . str_replace('/', '\/', $dir) . ')(?:[^\s()"\']+)\.(?:jpg|png))/',
                    LOADER . '?src=$1&amp;nocache=1', $html);
            });
        }
    } }
}
namespace {
define('ABSPATH', '/fixture/');
$hooks = []; $done = [];
function add_filter($hook, $callback, $priority = 10) { $GLOBALS['hooks'][$hook][$priority][] = $callback; }
function add_action($hook, $callback, $priority = 10) { add_filter($hook, $callback, $priority); }
function apply_filters($hook, $value) {
    $callbacks = $GLOBALS['hooks'][$hook] ?? [];
    ksort($callbacks);
    foreach ($callbacks as $group) foreach ($group as $callback) $value = $callback($value);
    return $value;
}
function do_action($hook) { $GLOBALS['done'][$hook] = true; apply_filters($hook, null); }
function did_action($hook) { return (int) isset($GLOBALS['done'][$hook]); }
function is_admin() { return ADMIN; }
function get_option($name) { return $name === 'webpc_settings' ? ['loader_type' => MODE] : false; }
function get_query_var($name) { return $name === 'sitemap' ? SITEMAP : ''; }
function wp_generate_uuid4() { return bin2hex(random_bytes(16)); }
require CALLBACK;
if (PLUGIN && MODE === 'passthru' && !ERRORS) {
    add_action('init', [new \WebpConverter\Loader\PassthruLoader(), 'start_buffering']);
}
add_action('init', function () { fwrite(STDERR, (string) ob_get_level()); }, 9);
add_action('rank_math/head', function () { echo HEAD; });
STEPS
while (ob_get_level()) ob_end_flush();
}
"""
    php = lambda value: json.dumps(value).replace('$', '\\$') if isinstance(value, str) else str(value).lower()
    constants = {'LOADER': LOADER, 'HEAD': HEAD, 'CALLBACK': str(CALLBACK), 'PLUGIN': plugin, 'MODE': mode,
                 'ERRORS': errors, 'ADMIN': admin, 'SITEMAP': sitemap}
    defines = ''.join(f"define('{name}', {php(value)});\n" for name, value in constants.items())
    code = 'namespace {\n' + defines + '}' + code.replace('STEPS', steps)
    result = subprocess.run(['php', '-d', 'output_buffering=0', '-r', code], text=True, capture_output=True, check=True)
    return result.stdout, int(result.stderr)


def page(body=IMAGE):
    return ("do_action('init'); do_action('template_redirect'); echo '<head>';"
            f"do_action('rank_math/head'); echo '</head>{body}';")


def test_stub_wraps_metadata_without_the_fix():
    """Head tags printed outside rank_math/head show what the plugin does."""
    output, _ = response(page('<meta content="' + PHOTO + '">'))
    assert output.endswith(f'</head><meta content="{WRAPPED}">')


def test_passthru_mode_keeps_head_tags_and_converts_visible_images():
    assert response(page())[0] == f'<head>{HEAD}</head>{CONVERTED}'


def test_head_tags_survive_an_early_flush():
    steps = page().replace("echo '</head>", "ob_flush(); ob_end_flush(); ob_flush(); echo '</head>", 1)
    # The plugin's buffer is closed by then, so only the head tags count here.
    assert response(steps)[0] == f'<head>{HEAD}</head>{IMAGE}'


def test_page_after_discarded_buffers_has_its_head_tags():
    steps = page().replace("do_action('template_redirect');",
                           "do_action('template_redirect'); while (ob_get_level()) ob_end_clean();")
    assert response(steps)[0] == f'<head>{HEAD}</head>{IMAGE}'


def test_head_tags_in_a_rest_response_stay_valid_json():
    """Rank Math's getHead route captures rank_math/head and returns it as JSON."""
    output, _ = response("do_action('init'); ob_start(); do_action('rank_math/head');"
                         "echo json_encode(['head' => ob_get_clean()]);")
    assert json.loads(output) == {'head': HEAD}


def test_sitemap_keeps_canonical_urls():
    sitemap = f'<urlset><image:loc>{PHOTO}</image:loc></urlset>'
    # Rank Math prints it on parse_query and exits, before template_redirect.
    output, _ = response(f"do_action('init'); apply_filters('rank_math/sitemap/http_headers', []); echo '{sitemap}'; exit;")
    assert output == sitemap


def test_html_page_for_an_unknown_sitemap_still_converts_images():
    """Rank Math sends no sitemap headers for it, only the query variable is set."""
    assert response(page(), sitemap='missing')[0] == f'<head>{HEAD}</head>{CONVERTED}'


@pytest.mark.parametrize('mode', ['htaccess', 'htaccess_bypassing', 'passthru'])
def test_directory_is_hidden_only_from_pass_thru(mode):
    """The Bypassing Nginx mode would match foreign URLs without a directory."""
    output, _ = response("do_action('init'); apply_filters('rank_math/sitemap/http_headers', []);"
                         "echo '[' . apply_filters('webpc_dir_name', 'wp-content/uploads') . ']';", mode=mode)
    assert output == ('[]' if mode == 'passthru' else '[wp-content/uploads]')


def test_enclosing_buffer_is_open_before_the_plugin_starts():
    assert response(page())[1] == 1


@pytest.mark.parametrize('state', [{'mode': 'htaccess'}, {'plugin': False}, {'admin': True}])
def test_nothing_is_buffered_when_the_plugin_leaves_pages_alone(state):
    output, buffers = response(page(), **state)
    assert buffers == 0
    if not state.get('admin'):
        assert output == f'<head>{HEAD}</head>{IMAGE}'


def test_page_is_unchanged_while_the_plugin_reports_a_server_error():
    assert response(page(), errors=True)[0] == f'<head>{HEAD}</head>{IMAGE}'
