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


PASSTHRU = 'https://bioco.ch/wp-content/webpc-passthru.php?src='
PHOTO = 'https://bioco.ch/wp-content/uploads/2026/08/hof.jpg'


def rendered_page(page, *, mode='passthru', plugin=True, admin=False):
    """Send a page through both buffers in the order the hooks open them.

    The second buffer applies the URL pattern of Converter for Media 6.7.0,
    which the plugin opens on init 10.
    """
    code = f"""
define('ABSPATH', '/fixture/');
$init = [];
function add_action($hook, $callback, $priority = 10) {{
    if ($hook === 'init') $GLOBALS['init'][$priority][] = $callback;
}}
function is_admin() {{ return {'true' if admin else 'false'}; }}
function get_option($name) {{ return $name === 'webpc_settings' ? json_decode({json.dumps(json.dumps({'loader_type': mode}))}, true) : false; }}
{"class_alias('stdClass', 'WebpConverter\\Loader\\PassthruLoader');" if plugin else ''}
require '{CALLBACK}';
$init[10][] = fn() => ob_start(fn($html) => preg_replace(
    '/(https?:\\/\\/(?:[^\\s()"\\']+)(?:wp-content\\/uploads)(?:[^\\s()"\\']+)\\.(?:jpg|png|webp|jpeg))/',
    '{PASSTHRU}$1&amp;nocache=1', $html));
ksort($init);
foreach ($init as $callbacks) foreach ($callbacks as $callback) $callback();
echo stream_get_contents(STDIN);
while (ob_get_level()) ob_end_flush();
"""
    result = subprocess.run(['php', '-d', 'output_buffering=0', '-r', code], input=page, text=True,
                            capture_output=True, check=True)
    assert not result.stderr
    return result.stdout


def test_passthru_mode_keeps_canonical_urls_in_metadata_and_converts_visible_images():
    schema = json.dumps({'@type': 'ImageObject', '@id': PHOTO, 'url': PHOTO}, separators=(',', ':')).replace('\\/', '/')
    head = (f'<meta property="og:image" content="{PHOTO}" />\n'
            f'<meta name="twitter:image" content="{PHOTO}" />\n'
            f'<script type="application/ld+json" class="rank-math-schema">{schema}</script>\n')
    page = rendered_page(head + f'<img src="{PHOTO}">')
    assert page == head + f'<img src="{PASSTHRU}{PHOTO}&amp;nocache=1">'


def test_passthru_mode_keeps_canonical_urls_in_the_image_sitemap():
    entry = f'<url><image:image><image:loc>{PHOTO}</image:loc></image:image></url>'
    assert rendered_page(entry) == entry


def test_repeated_passthru_prefixes_are_removed_from_metadata():
    nested = f'<meta property="og:image" content="{PASSTHRU}{PHOTO}&amp;nocache=1&#038;nocache=1">'
    assert rendered_page(nested) == f'<meta property="og:image" content="{PHOTO}">'


def test_metadata_without_an_upload_and_other_scripts_stay_unchanged():
    page = ('<meta property="og:image" content="https://example.org/a.jpg">'
            f'<script>const photo = "{PASSTHRU}x";</script>')
    assert rendered_page(page) == page


@pytest.mark.parametrize('case', [{'mode': 'htaccess'}, {'plugin': False}, {'admin': True}])
def test_no_page_buffer_is_opened_when_the_plugin_does_not_rewrite_pages(case):
    tag = f'<meta property="og:image" content="{PHOTO}">'
    # The fixture always converts; an untouched result would mean our buffer ran.
    assert PASSTHRU in rendered_page(tag, **case)
