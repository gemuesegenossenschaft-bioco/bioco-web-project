"""Real Apache routing and HTTP gate tests. See tests/README.md.

No WordPress/Divi installation is needed. Private files are sentinel fixtures;
Apache executes the actual generated .htaccess, including its internal rewrites.
"""
import importlib.util
import os
import re
import shutil
import socket
import subprocess
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

ROOT = Path(__file__).parents[1]


def load_script(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / 'wordpress/scripts' / name)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope='module')
def apache_site(tmp_path_factory):
    binary = shutil.which('httpd') or shutil.which('apache2')
    modules = next((path for path in (
        Path('/usr/libexec/apache2'), Path('/usr/lib/apache2/modules'),
    ) if (path / 'mod_rewrite.so').exists()), None)
    if not binary or not modules:
        if os.environ.get('BIOCO_APACHE_TESTS') == '1':
            pytest.fail('Apache and mod_rewrite are required for the release gate')
        pytest.skip('Install Apache or set BIOCO_APACHE_TESTS=1 to require it')
    root = tmp_path_factory.mktemp('apache-editor')
    docroot = root / 'public'
    docroot.mkdir()
    private_wp = root / 'wordpress'
    private_wp.mkdir()
    (docroot / '_bioco_wp').symlink_to(private_wp, target_is_directory=True)
    gate = load_script('check-editor-assets.py')
    config = gate.routing.generate()
    (docroot / '.htaccess').write_text(config)
    (private_wp / '.htaccess').write_text(gate.routing.generate_private_child_guard())
    for path in gate.PUBLIC_ASSETS:
        asset = private_wp / path.lstrip('/')
        asset.parent.mkdir(parents=True, exist_ok=True)
        asset.write_text('.bioco-routing-sentinel { color: green; }\n' if path.endswith('.css')
                         else 'window.biocoRoutingSentinel = true;\n')
    for path in ('vendor/autoload.php', 'wp-config.php', '.env',
                 'wp-includes/js/dist/vendor/config.php',
                 'wp-includes/js/dist/vendor/react.min.js.map',
                 'wp-content/plugins/seo-by-rank-math/vendor/cmb2/cmb2/includes/CMB2.php',
                 'wp-content/plugins/seo-by-rank-math/vendor/cmb2/cmb2/js/cmb2.min.js.map'):
        asset = private_wp / path
        asset.parent.mkdir(parents=True, exist_ok=True)
        asset.write_text('PRIVATE_SENTINEL_MUST_NOT_BE_SERVED')
    # A stale root file must not win over the routed WordPress asset.
    stale = docroot / 'wp-includes/js/dist/vendor/react.min.js'
    stale.parent.mkdir(parents=True)
    stale.write_text('STALE_ROOT_ASSET')
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    module_names = ['mpm_event', 'authz_core', 'authz_host', 'mime', 'rewrite']
    # macOS ships unixd as a DSO; Ubuntu compiles it into the server.
    if (modules / 'mod_unixd.so').exists():
        module_names.append('unixd')
    # CI may run as root; give Apache's worker traverse access to pytest's parents.
    identity = ''
    if os.geteuid() == 0:
        identity = 'User nobody\nGroup nogroup\n'
        for path in (root, *root.parents):
            if path == Path('/tmp') or path == Path('/'):
                break
            path.chmod(path.stat().st_mode | 0o055)
    apache_config = root / 'httpd.conf'
    apache_config.write_text(
        f'ServerRoot "{root}"\nPidFile "{root}/httpd.pid"\n'
        f'Listen 127.0.0.1:{port}\nServerName bioco.ch\n' + identity
        + ''.join(f'LoadModule {name}_module "{modules}/mod_{name}.so"\n'
                  for name in module_names)
        + f'ErrorLog "{root}/error.log"\nLogLevel warn\n'
        + f'DocumentRoot "{docroot}"\nTypesConfig /dev/null\n'
        + 'AddType application/javascript .js\nAddType text/css .css\n'
        + f'<Directory "{root}">\nRequire all granted\n'
          'Options FollowSymLinks\nAllowOverride All\n</Directory>\n')
    command = [binary, '-f', str(apache_config)]
    syntax = subprocess.run([*command, '-t'], capture_output=True, text=True)
    assert syntax.returncode == 0, syntax.stderr
    process = subprocess.Popen([*command, '-DFOREGROUND'], stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE)
    base_url = f'http://127.0.0.1:{port}'
    try:
        for _ in range(100):
            if process.poll() is not None:
                pytest.fail(process.communicate()[1].decode())
            try:
                with socket.create_connection(('127.0.0.1', port), timeout=.1):
                    break
            except OSError:
                time.sleep(.05)
        else:
            pytest.fail('Apache did not start')
        yield base_url, docroot, config, gate
    finally:
        process.terminate()
        try:
            process.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.communicate()


def get(base_url, path, host='bioco.ch'):
    request = Request(base_url + path, headers={'Host': host})
    try:
        with urlopen(request, timeout=5) as response:
            return response.status, response.read(), response.headers
    except HTTPError as error:
        return error.code, error.read(), error.headers


def test_apache_serves_every_editor_dependency_from_private_clone(apache_site):
    base, _, _, gate = apache_site
    for path in gate.PUBLIC_ASSETS:
        status, body, headers = get(base, path + '?ver=7.1.3')
        assert status == 200, path
        css = path.endswith('.css')
        assert body == (b'.bioco-routing-sentinel { color: green; }\n' if css
                        else b'window.biocoRoutingSentinel = true;\n'), path
        assert headers.get_content_type() == ('text/css' if css else 'application/javascript')


@pytest.mark.parametrize('path', [
    '/_bioco_wp/wp-includes/js/dist/vendor/react.min.js',
    '/_bioco_wp%2fwp-includes/js/dist/vendor/react.min.js',
    '/wp-config.php', '/.env', '/vendor/autoload.php',
    '/wp-includes/js/dist/vendor/config.php',
    '/wp-includes/js/dist/vendor/react.min.js.map',
    '/wp-includes/js/dist/vendor/react.min.js/config.php',
    '/wp-includes/js/dist/vendor/%2eenv',
    '/wp-content/plugins/seo-by-rank-math/vendor/cmb2/cmb2/includes/CMB2.php',
    '/wp-content/plugins/seo-by-rank-math/vendor/cmb2/cmb2/js/cmb2.min.js.map',
    '/_bioco_wp/wp-content/plugins/seo-by-rank-math/vendor/cmb2/cmb2/js/cmb2.min.js',
])
def test_apache_keeps_private_vendor_resources_denied(apache_site, path):
    status, body, _ = get(apache_site[0], path)
    # With AllowEncodedSlashes off Apache rejects encoded '/' before rewrite.
    assert status == (404 if '%2f' in path else 403), path
    assert b'PRIVATE_SENTINEL' not in body


def test_original_vendor_denial_breaks_editor_under_real_apache(apache_site):
    base, docroot, config, gate = apache_site
    original = '\n'.join(line for line in config.splitlines()
                         if gate.routing.CORE_VENDOR_PATTERN not in line)
    # Remove the orphaned www condition along with the removed rule.
    original = original.replace(
        'RewriteCond %{HTTP_HOST} ^www\\.bioco\\.ch(?::[0-9]+)?$ [NC]\n'
        'RewriteRule (^|/)', 'RewriteRule (^|/)')
    try:
        (docroot / '.htaccess').write_text(original)
        assert get(base, '/wp-includes/js/dist/vendor/react.min.js')[0] == 403
    finally:
        (docroot / '.htaccess').write_text(config)
    assert get(base, '/wp-includes/js/dist/vendor/react.min.js')[0] == 200


def test_direct_internal_asset_stays_denied_with_inherited_redirect_status(apache_site):
    base, docroot, config, _ = apache_site
    inherited = config.replace('RewriteEngine On\n', 'RewriteEngine On\nRewriteRule ^ - [E=REDIRECT_STATUS:200]\n', 1)
    try:
        (docroot / '.htaccess').write_text(inherited)
        assert get(base, '/_bioco_wp/wp-includes/js/dist/vendor/react.min.js')[0] == 403
        assert get(base, '/wp-includes/js/dist/vendor/react.min.js')[0] == 200
    finally:
        (docroot / '.htaccess').write_text(config)


def test_wordpress_child_rewrite_rules_cannot_expose_internal_assets(apache_site):
    base, docroot, _, gate = apache_site
    child = docroot / '_bioco_wp/.htaccess'
    guard = gate.routing.generate_private_child_guard()
    try:
        child.write_text(guard + '\n# BEGIN WordPress\nRewriteEngine On\n'
                         'RewriteRule ^index\\.php$ - [L]\n# END WordPress\n')
        assert get(base, '/_bioco_wp/wp-includes/js/dist/vendor/react.min.js')[0] == 403
        for path in gate.PUBLIC_ASSETS:
            assert get(base, path)[0] == 200, path
    finally:
        child.write_text(guard)


@pytest.mark.parametrize('path', [
    '/_bioco_wp/wp-includes/js/dist/vendor/react.min.js',
    '/%5fbioco_wp/wp-includes/js/dist/vendor/react.min.js',
    '/_bioco_%77p/wp-includes/js/dist/vendor/react.min.js',
    '/%5f%62%69%6f%63%6f%5f%77%70/wp-includes/js/dist/vendor/react.min.js',
    '/_bioco_wp/wp-includes/js/dist/vendor/config.php',
])
def test_child_guard_is_inherited_before_nested_rewrite_rules(apache_site, path):
    base, docroot, _, _ = apache_site
    nested = docroot / '_bioco_wp/wp-includes/js/dist/vendor/.htaccess'
    try:
        nested.write_text('RewriteEngine On\nRewriteRule ^ - [L]\n')
        status, body, _ = get(base, path)
        assert status == 403, path
        assert b'PRIVATE_SENTINEL' not in body
        assert get(base, '/wp-includes/js/dist/vendor/react.min.js')[0] == 200
    finally:
        nested.unlink()


def test_missing_child_guard_reproduces_wordpress_rewrite_regression(apache_site):
    base, docroot, _, gate = apache_site
    child = docroot / '_bioco_wp/.htaccess'
    try:
        child.write_text('RewriteEngine On\n')
        assert get(base, '/_bioco_wp/wp-includes/js/dist/vendor/react.min.js')[0] == 200
    finally:
        child.write_text(gate.routing.generate_private_child_guard())


def test_asset_probe_rejects_html_and_private_file_success():
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Thread
    gate = load_script('check-editor-assets.py')

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(404 if self.path == '/denied' else 200)
            self.send_header('Content-Type', 'text/html' if self.path == '/html'
                             else 'application/javascript')
            self.end_headers()
            self.wfile.write(b'<html>Login</html>' if self.path == '/html'
                             else b'window.React = {};')

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        base = f'http://127.0.0.1:{server.server_port}'
        try:
            assert gate.probe(base, '/react.js', True)['ok']
            assert not gate.probe(base, '/html', True)['ok']
            assert not gate.probe(base, '/javascript.css', True)['ok']
            assert not gate.probe(base, '/react.js', False)['ok']
            assert gate.probe(base, '/denied', False)['ok']
            assert not gate.probe(base, '/denied', True)['ok']
        finally:
            server.shutdown()
            worker.join(timeout=5)


def test_staging_guard_matches_generated_policy_and_denies_nested_vendor_sources(apache_site):
    base, docroot, production_config, gate = apache_site
    guard = gate.routing.generate_editor_asset_guard()
    shipped = ROOT / 'wordpress/web/app/mu-plugins/bioco-core/content/editor-asset-guard.conf'
    assert shipped.read_text() == guard
    original_child = (docroot / '_bioco_wp/.htaccess').read_text()
    # Run the same fixture as a vanilla staging root, without production rewrites.
    prior = []
    for name in ('wp-content', 'wp-includes'):
        target = docroot / name
        if target.exists():
            target.rename(docroot / (name + '.before-stage-test'))
            prior.append(name)
        shutil.copytree(docroot / '_bioco_wp' / name, target)
    nested = docroot / 'wp-content/plugins/seo-by-rank-math/vendor/cmb2/cmb2/.htaccess'
    uploads = docroot / 'wp-content/uploads/2026/10'
    uploads.mkdir(parents=True, exist_ok=True)
    try:
        (docroot / '.htaccess').write_text(guard + '\n# BEGIN WordPress\nRewriteEngine On\n# END WordPress\n')
        nested.write_text('RewriteEngine On\nRewriteRule ^ - [L]\n')
        (uploads / '.htaccess').write_text('RewriteEngine On\nRewriteRule ^ - [L]\n')
        (uploads / 'photo.jpg').write_bytes(b'PUBLIC_IMAGE')
        for extension in ('php', 'php5', 'phtml', 'phar'):
            (uploads / ('editor.' + extension)).write_bytes(b'PRIVATE_UPLOAD_SENTINEL')
        for path in gate.PUBLIC_ASSETS:
            assert get(base, path)[0] == 200, path
        assert get(base, '/wp-content/uploads/2026/10/photo.jpg')[0] == 200
        for filename in ('editor.php', 'editor.php5', 'editor.phtml', 'editor.phar',
                         'editor.%70hp', 'editor.php/path'):
            status, body, _ = get(base, '/wp-content/uploads/2026/10/' + filename)
            assert status == 403, filename
            assert b'PRIVATE_UPLOAD_SENTINEL' not in body
        for segment in ('vendor', '%76endor'):
            status, body, _ = get(base, '/wp-content/plugins/seo-by-rank-math/' + segment + '/cmb2/cmb2/includes/CMB2.php')
            assert status == 403
            assert b'PRIVATE_SENTINEL' not in body
    finally:
        (docroot / '.htaccess').write_text(production_config)
        for name in ('wp-content', 'wp-includes'):
            shutil.rmtree(docroot / name)
        for name in prior:
            (docroot / (name + '.before-stage-test')).rename(docroot / name)
        assert (docroot / '_bioco_wp/.htaccess').read_text() == original_child


# Written to uploads/.htaccess by Converter for Media 6.7.0 in its .htaccess mode,
# reduced to one source format. {root} and {output} depend on the document root.
IMAGE_PLUGIN_RULES = """RewriteEngine On
RewriteOptions Inherit
RewriteCond %{{HTTP_ACCEPT}} image/webp
RewriteCond %{{REQUEST_FILENAME}} -f
RewriteCond {root}wp-content/uploads-webpc/uploads/$1.jpg.webp -f
RewriteRule (?:.*/wp-content/)?(.+)\\.jpg$ {output}wp-content/uploads-webpc/uploads/$1.jpg.webp [NC,T=image/webp,L]
"""


def image_plugin_site(wordpress, rules):
    """Add one converted upload and return the cleanup."""
    content = wordpress / 'wp-content'
    created = [content / 'uploads', content / 'uploads-webpc']
    assert not any(path.exists() for path in created)
    (content / 'uploads/2026').mkdir(parents=True)
    (content / 'uploads-webpc/uploads/2026').mkdir(parents=True)
    (content / 'uploads/2026/hof.jpg').write_bytes(b'ORIGINAL_JPEG')
    (content / 'uploads/2026/klein.jpg').write_bytes(b'UNCONVERTED_JPEG')
    (content / 'uploads/2026/editor.php').write_bytes(b'PRIVATE_UPLOAD_SENTINEL')
    (content / 'uploads-webpc/uploads/2026/hof.jpg.webp').write_bytes(b'CONVERTED_WEBP')
    (content / 'uploads/.htaccess').write_text(rules)
    (content / 'uploads-webpc/.htaccess').write_text('AddType image/webp .webp\n')
    return lambda: [shutil.rmtree(path) for path in created]


def image(base_url, path, accept):
    request = Request(base_url + path, headers={'Host': 'bioco.ch', 'Accept': accept})
    with urlopen(request, timeout=5) as response:
        return response.read(), response.headers.get_content_type()


def test_image_plugin_rewrites_deliver_webp_on_the_staging_layout(apache_site):
    base, docroot, production_config, gate = apache_site
    (docroot / 'wp-content').mkdir(exist_ok=True)
    cleanup = image_plugin_site(docroot, IMAGE_PLUGIN_RULES.format(root='%{DOCUMENT_ROOT}/', output='/'))
    try:
        (docroot / '.htaccess').write_text(gate.routing.generate_editor_asset_guard()
                                           + '\n# BEGIN WordPress\nRewriteEngine On\n# END WordPress\n')
        photo = '/wp-content/uploads/2026/hof.jpg'
        assert image(base, photo, 'image/webp,*/*') == (b'CONVERTED_WEBP', 'image/webp')
        assert image(base, photo, '*/*')[0] == b'ORIGINAL_JPEG'
        assert image(base, '/wp-content/uploads/2026/klein.jpg', 'image/webp,*/*')[0] == b'UNCONVERTED_JPEG'
        assert get(base, '/wp-content/uploads/2026/editor.php')[0] == 403
    finally:
        cleanup()
        (docroot / '.htaccess').write_text(production_config)


def test_documented_routing_rule_enables_the_plugin_on_the_production_layout(apache_site):
    base, docroot, production_config, _ = apache_site
    adr = (ROOT / 'wordpress/adr/0012-converter-for-media.md').read_text()
    rule = re.search(r'`(RewriteRule \^\(wp-content/uploads/[^`]+)`', adr)[1]
    wordpress = (docroot / '_bioco_wp').resolve()
    jpg = IMAGE_PLUGIN_RULES.format(root=f'{wordpress}/', output='/')
    # The plugin repeats its rule once per source format.
    rules = '\n'.join(jpg.replace('jpg', extension) for extension in ('jpg', 'jpeg', 'png', 'gif'))
    cleanup = image_plugin_site(wordpress, rules)
    try:
        general = next(line for line in production_config.splitlines() if line.startswith('RewriteRule ^(wp-admin|wp-content'))
        (docroot / '.htaccess').write_text(production_config.replace(general, rule + '\n' + general))
        for extension in ('jpg', 'jpeg', 'png', 'gif'):
            (wordpress / f'wp-content/uploads/2026/test.{extension}').write_bytes(b'ORIGINAL')
            (wordpress / f'wp-content/uploads-webpc/uploads/2026/test.{extension}.webp').write_bytes(b'CONVERTED')
            photo = f'/wp-content/uploads/2026/test.{extension}'
            assert image(base, photo, 'image/webp,*/*') == (b'CONVERTED', 'image/webp'), extension
            assert image(base, photo, '*/*')[0] == b'ORIGINAL', extension
            assert get(base, '/_bioco_wp' + photo)[0] == 403
        assert get(base, '/wp-content/uploads/2026/editor.php')[0] == 403
    finally:
        cleanup()
        (docroot / '.htaccess').write_text(production_config)


def test_production_routing_ignores_image_plugin_rewrites_until_it_changes(apache_site):
    """Why production needs Pass Thru: [END] stops every rewrite below uploads.

    Images stay reachable, but no browser gets WebP. The routing change named in
    ADR 0012 must turn the first assertion around.
    """
    base, docroot, _, _ = apache_site
    wordpress = (docroot / '_bioco_wp').resolve()
    cleanup = image_plugin_site(wordpress, IMAGE_PLUGIN_RULES.format(root=f'{wordpress}/', output='/'))
    try:
        photo = '/wp-content/uploads/2026/hof.jpg'
        assert image(base, photo, 'image/webp,*/*')[0] == b'ORIGINAL_JPEG'
        assert image(base, photo, '*/*')[0] == b'ORIGINAL_JPEG'
        assert get(base, '/_bioco_wp' + photo)[0] == 403
    finally:
        cleanup()
