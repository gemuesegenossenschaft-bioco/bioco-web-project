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
UPLOADS = 'https://bioco.ch/wp-content/uploads/2026/08/'
PHOTO = UPLOADS + 'hof.jpg'
WRAPPED = f'{PASSTHRU}{PHOTO}&amp;nocache=1'
DOCTYPE = '<!DOCTYPE html>\n<html lang="de">\n'


def rendered_page(page, *, mode='passthru', errors=(), plugin=True, admin=False, suffix=True,
                  extensions=('jpg', 'png', 'webp', 'jpeg')):
    """Send a page through both buffers in the order the hooks open them.

    The second buffer applies the URL pattern of Converter for Media (the same in
    6.7.0 and 6.7.7; `suffix` is its filter webpc_passthru_url_nocache). The
    plugin registers it on init 10, unless a server error or another loading
    mode keeps it off. The second value counts the buffers opened before that.
    """
    code = """
namespace WebpConverter\\Loader {
    if (PLUGIN_ACTIVE) { class PassthruLoader {
        public static function get_loader_url() { return 'LOADER_URL'; }
        public function start_buffering() {
            $GLOBALS['before_plugin'] = ob_get_level();
            ob_start(fn($html) => preg_replace(
                '/(https?:\\/\\/(?:[^\\s()"\\']+)(?:wp-content\\/uploads)(?:[^\\s()"\\']+)\\.(?:EXTENSIONS))/',
                'LOADER_URL?src=$1NOCACHE_SUFFIX', $html));
        }
    } }
}
namespace {
define('ABSPATH', '/fixture/');
$callbacks = [];
function add_action($hook, $callback, $priority = 10) {
    if ($hook === 'init') $GLOBALS['callbacks'][$priority][] = $callback;
}
function is_admin() { return ADMIN_REQUEST; }
function get_option($name) { return $name === 'webpc_settings' ? ['loader_type' => 'LOADING_MODE', 'extensions' => explode('|', 'EXTENSIONS')] : false; }
function apply_filters($hook, $value) { return $hook === 'webpc_server_errors' ? json_decode('SERVER_ERRORS') : ($hook === 'webpc_passthru_url_nocache' ? 'NOCACHE_SUFFIX' !== '' : $value); }
require 'CALLBACK';
if (PLUGIN_ACTIVE && 'LOADING_MODE' === 'passthru' && 'SERVER_ERRORS' === '[]') {
    add_action('init', [new \\WebpConverter\\Loader\\PassthruLoader(), 'start_buffering']);
}
ksort($callbacks);
foreach ($callbacks as $group) foreach ($group as $callback) $callback();
fwrite(STDERR, (string) ($before_plugin ?? ob_get_level()));
echo stream_get_contents(STDIN);
while (ob_get_level()) ob_end_flush();
}
"""
    for name, value in (('LOADER_URL', PASSTHRU.removesuffix('?src=')),
                        ('NOCACHE_SUFFIX', '&amp;nocache=1' if suffix else ''), ('CALLBACK', str(CALLBACK)),
                        ('ADMIN_REQUEST', str(admin).lower()), ('PLUGIN_ACTIVE', str(plugin).lower()),
                        ('LOADING_MODE', mode), ('EXTENSIONS', '|'.join(extensions)), ('SERVER_ERRORS', json.dumps(list(errors)))):
        code = code.replace(name, value)
    result = subprocess.run(['php', '-d', 'output_buffering=0', '-r', code], input=page, text=True,
                            capture_output=True, check=True)
    return result.stdout, int(result.stderr)


def json_ld(url):
    return json.dumps({'@type': 'ImageObject', '@id': url, 'url': url}, separators=(',', ':'))


@pytest.mark.parametrize('extensions', [('jpg', 'png', 'webp', 'jpeg'), ('jpg', 'png', 'gif', 'jpeg')])
@pytest.mark.parametrize('suffix', [True, False])
@pytest.mark.parametrize('name', [
    'hof.jpg', 'hof.jpg?v=1', 'hof.jpg?fallback=mini.jpg', 'obst&amp;gemuese.jpg', 'a&#038;b.png', 'hof.jpg?a=1&amp;nocache=1&amp;fallback=mini.jpg',
    'hof.jpg.gif', 'hof.jpg?preview=small.gif', 'hof.gif', 'hof.gif?poster=hof.jpg',
    'hof.jpg?fallback=mini.jpg&amp;nocache=12', 'hof.jpg?fallback=mini.jpg&amp;nocache=1',
    'hof.jpg?fallback=mini.jpg&amp;nocache=1&amp;nocache=1', 'hof.jpg2',
    'hof.1600x0.jpeg',
])
def test_passthru_mode_keeps_canonical_urls_in_metadata_and_converts_visible_images(name, suffix, extensions):
    url = UPLOADS + name
    head = DOCTYPE + (f'<meta property="og:image" content="{url}" />\n'
                      f"<meta name='twitter:image' content='{url}'>\n"
                      f'<script type="application/ld+json" class="rank-math-schema">{json_ld(url)}</script>\n')
    page, _ = rendered_page(head + f'<img src="{PHOTO}">', suffix=suffix, extensions=extensions)
    assert page == head + f'<img src="{WRAPPED if suffix else PASSTHRU + PHOTO}">'


@pytest.mark.parametrize('suffix', [True, False])
@pytest.mark.parametrize('prolog', [
    '<?xml version="1.0" encoding="UTF-8"?><?xml-stylesheet href="//bioco.ch/main.xsl"?>\n', '',
    pytest.param('<?xml version="1.0"?><!--' + 'x' * 6_000_000 + '-->', id='large comment'),
    '\ufeff<?xml version="1.0"?>',
])
@pytest.mark.parametrize('entries', [
    f'<image:loc>{PHOTO}</image:loc>\n<image:loc>{UPLOADS}b.png</image:loc>',
    f'<image:loc>{PHOTO}</image:loc><image:loc>{UPLOADS}b.png</image:loc>',
    f'<image:loc><![CDATA[{PHOTO}]]></image:loc>',
])
def test_passthru_mode_keeps_canonical_urls_in_the_image_sitemap(prolog, entries, suffix):
    sitemap = f'{prolog}<urlset>{entries}</urlset>'
    unchanged = rendered_page(sitemap, suffix=suffix)[0] == sitemap
    assert unchanged


@pytest.mark.parametrize('name', ['hof.jpg', 'hof.jpg?fallback=mini.jpg&amp;nocache=12',
                                  'hof.jpg?fallback=mini.jpg&#038;nocache=1'])
@pytest.mark.parametrize('suffix', ['&amp;nocache=1', '&#038;nocache=1', ''])
@pytest.mark.parametrize('earlier', [1, 5])
def test_each_earlier_pass_of_the_plugin_is_undone_once(earlier, suffix, name):
    """/mitmachen holds an image that went through the plugin six times."""
    end = name.rindex('.jpg') + 4
    wrapped = PASSTHRU * earlier + UPLOADS + name[:end] + suffix * earlier + name[end:]
    page = f'{DOCTYPE}<meta property="og:image" content="{wrapped}">'
    assert rendered_page(page, suffix=bool(suffix))[0] == f'{DOCTYPE}<meta property="og:image" content="{UPLOADS}{name}">'


@pytest.mark.parametrize('url', [
    'https://bilder.example/wp-content/webpc-passthru.php?src=https://bilder.example/wp-content/uploads/a.jpg',
    'https://bilder.example/webpc-passthru.php?src=https://bilder.example/a.jpg&amp;nocache=1',
    'https://bioco.ch.example/wp-content/webpc-passthru.php?src=https://bioco.ch.example/wp-content/uploads/a.jpg',
    'https://bioco.ch/andere/webpc-passthru.php?src=https://bilder.example/a.jpg',
    'https://proxy.example/?url=https://bioco.ch/wp-content/uploads/a.jpg',
    'https://bioco.ch/wp-content/webpc-passthru.php?src=https://bilder.example/a.jpg',
])
@pytest.mark.parametrize('suffix', [True, False])
def test_image_proxies_of_others_stay_in_metadata(url, suffix):
    # The own photo makes sure that the page is processed at all.
    page = f'{DOCTYPE}<meta property="og:image" content="{url}"><meta name="twitter:image" content="{PHOTO}">'
    assert rendered_page(page, suffix=suffix)[0] == page


@pytest.mark.parametrize('prolog', ['\ufeff', '\ufeff<!-- a -->', '<!-- Cache -->\n', '\n <!-- a --> <!-- <html> -->', '<?xml version="1.0"?>\n'])
def test_page_is_restored_when_something_precedes_the_doctype(prolog):
    page = f'{prolog}{DOCTYPE}<meta property="og:image" content="{PHOTO}">'
    assert rendered_page(page)[0] == page


@pytest.mark.parametrize('markup', [
    '<meta data-note="a > b" property="og:image" content="{}">',
    '<META PROPERTY="og:image" CONTENT="{}">',
    '<script type="application/ld+json">{}</script >',
    "<script class='x' type='Application/LD+JSON' id=\"y\">{}</script>",
    '<script type=application/ld+json>{}</script>',
    '<div data-template="<!--"></div><meta content="{}">',
    '<div data-template="<script>"></div><meta content="{}">',
    '<p>1 < 2</p><meta content="{}">',
])
def test_every_spelling_of_the_metadata_elements_is_restored(markup):
    page = DOCTYPE + markup.format(PHOTO)
    assert rendered_page(page)[0] == page


@pytest.mark.parametrize('markup', [
    '<img src="{}">', '<a href="{}">Foto</a>',
    '<script>const a = \'<meta content="{}">\';</script>',
    '<script data-format="application/ld+json">"{}"</script>',
    '<script data-x=\' type="application/ld+json"\'>"{}"</script>',
    '<script type="application/json">"{}"</script>',
    '<!-- <meta property="og:image" content="{}"> -->',
    '<textarea><meta content="{}"></textarea>',
    '<template><meta content="{}"></template>',
    '<metadata content="{}"></metadata>',
    '<a title=\'<meta content="{}">\'>Foto</a>',
])
def test_everything_else_stays_as_the_plugin_wrote_it(markup):
    assert rendered_page(DOCTYPE + markup.format(PHOTO))[0] == DOCTYPE + markup.format(WRAPPED)


@pytest.mark.parametrize('response', [
    '{{"html":"<meta content=\'{}\'>"}}',
    'Text <meta content="{}">',
    '<?xml version="1.0"?><rss><channel><image:loc>{}</image:loc></channel></rss>',
])
def test_other_responses_stay_as_the_plugin_wrote_them(response):
    assert rendered_page(response.format(PHOTO))[0] == response.format(WRAPPED)


@pytest.mark.parametrize('filler', ['x', '<b>', '-'])
def test_large_schema_does_not_cancel_the_repair(filler):
    size = 6_000_000 // len(filler)
    page = (f'{DOCTYPE}<meta property="og:image" content="{PHOTO}">'
            f'<script type="application/ld+json">"{filler * size}" "{PHOTO}"</script><!--{filler * size}-->')
    unchanged = rendered_page(page)[0] == page
    assert unchanged  # Comparing here would make pytest diff twelve megabytes.


def test_buffer_opens_in_passthru_mode():
    assert rendered_page('')[1] == 1


@pytest.mark.parametrize('state', [
    {'mode': 'htaccess'}, {'plugin': False}, {'admin': True}, {'errors': ['passthru_not_working']},
])
def test_no_buffer_opens_when_the_plugin_leaves_pages_alone(state):
    assert rendered_page('', **state)[1] == 0
