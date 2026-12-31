"""Disposable real WordPress for the documentation tests. See tests/README.md.

Needs PHP, a MySQL/MariaDB server and an unpacked WordPress core:
  BIOCO_DOCS_WP_CORE   directory with wp-load.php
  BIOCO_DOCS_DB        user:password@host:port, allowed to create databases
BIOCO_DOCS_TESTS=1 turns a missing runtime from a skip into a failure.
Optional: BIOCO_DOCS_PLUGINS, directories of further plugins separated by ':'.
Each site gets its own copy of core, its own database and its own port.
Only names starting with bioco_docs_test_ are ever created or dropped.
"""
from contextlib import contextmanager
import http.cookiejar
import json
import os
from pathlib import Path
import re
import shutil
import signal
import socket
import struct
import subprocess
import time
from urllib.error import HTTPError
from urllib.parse import quote, urlencode
from urllib.request import HTTPCookieProcessor, HTTPRedirectHandler, Request, build_opener
import uuid
import zlib

import pytest

ROOT = Path(__file__).resolve().parents[1]
WORDPRESS = ROOT / 'wordpress'
ROLES = ('subscriber', 'editor', 'administrator')
PASSWORD = 'docs-test-only'

ROUTER = r'''<?php
$path = rawurldecode(parse_url($_SERVER['REQUEST_URI'], PHP_URL_PATH));
$file = __DIR__ . $path;
if (is_dir($file) && is_file(rtrim($file, '/') . '/index.php') && $path !== '/') $file = rtrim($file, '/') . '/index.php';
if (is_file($file) && !str_ends_with($file, '.php')) return false;
if (!is_file($file)) $file = __DIR__ . '/index.php';
$script = substr($file, strlen(__DIR__));
$_SERVER['SCRIPT_NAME'] = $_SERVER['PHP_SELF'] = $script;
$_SERVER['SCRIPT_FILENAME'] = $file;
chdir(dirname($file));
require $file;
'''

# The documentation stores files in the home directory of the hosting account. PHP runs
# here without the original function, so that the parent of the site can play that part.
PHP = ['php', '-d', 'disable_functions=posix_getpwuid']
# A test may also start plain PHP. It then has no storage, so it cannot write to a real home.
ACCOUNT_HOME = ("if (function_exists('posix_getpwuid')) { define('BIOCO_DOCS_FILES_DIR', 'HOME'); }"
                " else { function posix_getpwuid($id) { return ['dir' => 'HOME']; } }\n")

INSTALL = r'''<?php
define('WP_INSTALLING', true);
$_SERVER['HTTP_HOST'] = parse_url($argv[1], PHP_URL_HOST) . ':' . parse_url($argv[1], PHP_URL_PORT);
require __DIR__ . '/wp-load.php';
require ABSPATH . 'wp-admin/includes/upgrade.php';
wp_install('Docs test', 'administrator', 'administrator@example.test', true, '', $argv[2]);
foreach (['subscriber', 'editor'] as $role) {
    wp_insert_user(['user_login' => $role, 'user_pass' => $argv[2], 'user_email' => $role . '@example.test',
        'display_name' => 'Name ' . $role, 'role' => $role]);
}
update_option('permalink_structure', '/%postname%/');
update_option('blog_public', 1);
switch_theme('bioco');
update_option('active_plugins', array_slice($argv, 3));
'''


def unavailable(reason):
    (pytest.fail if os.environ.get('BIOCO_DOCS_TESTS') == '1' else pytest.skip)(reason)


class Response:
    def __init__(self, raw):
        self.status, self.headers = raw.status, raw.headers
        self.body = raw.read()
        self.text = self.body.decode('utf-8', 'replace')

    @property
    def location(self):
        return self.headers.get('Location')

    def json(self):
        return json.loads(self.text)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


class Client:
    """One browser session. Never follows a redirect on its own."""

    def __init__(self, base):
        self.base = base
        self.opener = build_opener(HTTPCookieProcessor(http.cookiejar.CookieJar()), NoRedirect)
        self._nonce = None

    def request(self, method, path, data=None, headers=None, body=None):
        url = path if path.startswith('http') else self.base + path
        payload = urlencode(data, doseq=True).encode() if data is not None else body
        try:
            return Response(self.opener.open(Request(url, payload, headers or {}, method=method), timeout=60))
        except HTTPError as error:
            return Response(error)

    def get(self, path, **headers):
        return self.request('GET', path, headers=headers)

    def login(self, user, redirect_to=None):
        self.get('/wp-login.php')
        data = {'log': user, 'pwd': PASSWORD, 'testcookie': '1'}
        if redirect_to:
            data['redirect_to'] = redirect_to
        response = self.request('POST', '/wp-login.php', data)
        assert response.status == 302, response.text[:2000]
        return response

    def rest(self, method, route, payload=None):
        if self._nonce is None:
            self._nonce = self.get('/wp-admin/admin-ajax.php?action=rest-nonce').text
        headers = {'X-WP-Nonce': self._nonce} if self._nonce not in ('', '0') else {}
        body = None
        if payload is not None:
            headers['Content-Type'] = 'application/json'
            body = json.dumps(payload).encode()
        return self.request(method, '/wp-json' + route, headers=headers, body=body)


class Site:
    def __init__(self, directory):
        core = os.environ.get('BIOCO_DOCS_WP_CORE')
        database = re.fullmatch(r'([^:@]+):([^@]*)@([^:@]+):(\d+)', os.environ.get('BIOCO_DOCS_DB', ''))
        if not core or not database:
            unavailable('Set BIOCO_DOCS_WP_CORE and BIOCO_DOCS_DB to run against a real WordPress')
        self.db_user, self.db_password, self.db_host, self.db_port = database.groups()
        self.root = Path(directory) / 'site'
        self.database = 'bioco_docs_test_' + uuid.uuid4().hex[:12]
        shutil.copytree(core, self.root)
        self.content = self.root / 'wp-content'
        self.install_code()
        plugins = []
        for source in filter(None, os.environ.get('BIOCO_DOCS_PLUGINS', '').split(':')):
            source = Path(source)
            shutil.copytree(source, self.content / 'plugins' / source.name)
            plugins.append(next(source.name + '/' + file.name for file in sorted(source.glob('*.php'))
                                if 'Plugin Name:' in file.read_text(errors='replace')[:8192]))
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            self.port = sock.getsockname()[1]
        self.base = f'http://127.0.0.1:{self.port}'
        self.process = None
        self.configure()
        (self.root / 'router.php').write_text(ROUTER)
        (self.root / 'install-test.php').write_text(INSTALL)
        self.sql(f'CREATE DATABASE {self.database} CHARACTER SET utf8mb4', database='')
        self.run_php(self.root / 'install-test.php', self.base, PASSWORD, *plugins)
        self.start()

    def install_code(self):
        """The deployed layout: loader file beside the plugin directories."""
        target = self.content / 'mu-plugins'
        shutil.rmtree(target, ignore_errors=True)
        shutil.copytree(WORDPRESS / 'web/app/mu-plugins', target)
        shutil.copytree(WORDPRESS / 'content-seed', target / 'bioco-import/content-seed')
        shutil.copy2(WORDPRESS / 'deploy/bioco-mu-loader.php', target)
        shutil.copytree(WORDPRESS / 'web/app/themes/bioco', self.content / 'themes/bioco', dirs_exist_ok=True)

    def configure(self, home=None, **constants):
        values = {'DB_NAME': self.database, 'DB_USER': self.db_user, 'DB_PASSWORD': self.db_password,
                  'DB_HOST': f'{self.db_host}:{self.db_port}', 'DB_CHARSET': 'utf8mb4', 'DB_COLLATE': '',
                  'WP_HOME': self.base, 'WP_SITEURL': self.base, 'DISABLE_WP_CRON': True,
                  'WP_HTTP_BLOCK_EXTERNAL': True, 'AUTOMATIC_UPDATER_DISABLED': True,
                  # A site-wide limit that the documentation must ignore.
                  'WP_POST_REVISIONS': 2, 'WP_DEBUG': True, 'WP_DEBUG_DISPLAY': False,
                  'WP_DEBUG_LOG': str(self.root.parent / 'debug.log'), **constants}
        keys = [prefix + kind for prefix in ('AUTH', 'SECURE_AUTH', 'LOGGED_IN', 'NONCE') for kind in ('_KEY', '_SALT')]
        lines = [f'define({json.dumps(name)}, {json.dumps(value)});'
                 for name, value in {**values, **{key: key + self.database for key in keys}}.items()]
        (self.root / 'wp-config.php').write_text(
            '<?php\n' + ACCOUNT_HOME.replace('HOME', str(self.root.parent) if home is None else str(home)) + '\n'.join(lines) + "\n$table_prefix = 'wp_';\n"
            "if (!defined('ABSPATH')) define('ABSPATH', __DIR__ . '/');\nrequire_once ABSPATH . 'wp-settings.php';\n")

    def start(self):
        self.log = (self.root.parent / 'server.log').open('a')
        self.process = subprocess.Popen(
            [*PHP, '-d', 'opcache.revalidate_freq=0', '-d', 'upload_max_filesize=64M', '-d', 'post_max_size=64M', '-S', f'127.0.0.1:{self.port}', '-t', str(self.root), str(self.root / 'router.php')],
            env=os.environ | {'PHP_CLI_SERVER_WORKERS': '3'}, stdout=self.log, stderr=self.log, start_new_session=True)
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            try:
                socket.create_connection(('127.0.0.1', self.port), 1).close()
                return
            except OSError:
                time.sleep(0.05)
        raise AssertionError('PHP server did not start')

    def run_php(self, *args):
        result = subprocess.run([*PHP, *map(str, args)], cwd=self.root, text=True, capture_output=True, timeout=180)
        assert result.returncode == 0, result.stdout + result.stderr
        return result.stdout

    def php(self, code):
        """Run code inside WordPress without a user, like WP-Cron or WP-CLI."""
        script = self.root.parent / 'eval.php'
        script.write_text(f"<?php $_SERVER['HTTP_HOST'] = '127.0.0.1:{self.port}'; "
                          f"require '{self.root}/wp-load.php';\n{code}")
        return self.run_php(script)

    def sql(self, statement, database=None):
        name = self.database if database is None else database
        code = ('$db = new mysqli(...json_decode($argv[1])); $r = $db->query($argv[2]); '
                'echo json_encode($r === true ? [] : $r->fetch_all(MYSQLI_ASSOC));')
        return json.loads(self.run_php('-r', code, '--', json.dumps(
            [self.db_host, self.db_user, self.db_password, name, int(self.db_port)]), statement))

    @contextmanager
    def without_plugin(self):
        """The state after a rollback to a release without the documentation."""
        plugin, away = self.content / 'mu-plugins/bioco-docs', self.root.parent / 'bioco-docs'
        plugin.rename(away)
        try:
            yield
        finally:
            away.rename(plugin)

    def client(self, role=None):
        client = Client(self.base)
        if role:
            client.login(role)
        return client

    def php_errors(self):
        path = self.root.parent / 'debug.log'
        return [line for line in (path.read_text() if path.exists() else '').splitlines() if 'bioco-docs' in line]

    def close(self):
        if self.process:
            os.killpg(self.process.pid, signal.SIGTERM)
            self.process.wait(timeout=10)
            self.log.close()
        self.sql(f'DROP DATABASE IF EXISTS {self.database}', database='')


def docs_site(tmp_path_factory):
    """Body of the module fixtures: one site per test module."""
    site = Site(tmp_path_factory.mktemp('docs'))
    try:
        yield site
        assert site.php_errors() == []
    finally:
        site.close()


def create(client, title, content='<!-- wp:paragraph --><p>Text</p><!-- /wp:paragraph -->', status='publish', **meta):
    response = client.rest('POST', '/wp/v2/bioco-docs', {
        'title': title, 'content': content, 'status': status,
        'meta': {'_bioco_doc_' + key: value for key, value in meta.items()}})
    assert response.status == 201, response.text
    return response.json()


def png(width=1600, height=900, seed=0):
    """A valid picture without an image library. The seed makes its bytes unique."""
    def chunk(kind, data):
        return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data))
    row = b'\0' + bytes((x * 7 + seed) % 256 for x in range(width * 3))
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', width, height, 8, 2, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(row * height)) + chunk(b'IEND', b''))


def pdf(word='Inhalt', trailer='/Root 1 0 R'):
    """One red page with a complete structure."""
    objects = [b'<</Type/Catalog/Pages 2 0 R>>', b'<</Type/Pages/Kids[3 0 R]/Count 1>>',
               b'<</Type/Page/Parent 2 0 R/MediaBox[0 0 200 200]/Contents 4 0 R>>',
               b'<</Length 27>>stream\n1 0 0 rg 0 0 200 200 re f  \nendstream']
    data, offsets = f'%PDF-1.4\n%{word}\n'.encode(), []
    for number, content in enumerate(objects, 1):
        offsets.append(len(data))
        data += b'%d 0 obj' % number + content + b'endobj\n'
    table = b'0000000000 65535 f \n' + b''.join(b'%010d 00000 n \n' % offset for offset in offsets)
    return data + b'xref\n0 5\n' + table + f'trailer<</Size 5{trailer}>>\nstartxref\n{len(data)}\n%%EOF\n'.encode()


def upload(client, page_id, name, data, kind='application/octet-stream', route='/bioco-docs/v1/files'):
    """The form that the block editor sends for a file."""
    client.rest('GET', '/wp/v2/types')  # fetches the nonce
    parts = [f'--grenze\r\nContent-Disposition: form-data; name="post"\r\n\r\n{page_id}\r\n'.encode(),
             f'--grenze\r\nContent-Disposition: form-data; name="file"; filename="{name}"\r\nContent-Type: {kind}\r\n\r\n'.encode(),
             data, b'\r\n--grenze--\r\n']
    headers = {'Content-Type': 'multipart/form-data; boundary=grenze'}
    if client._nonce not in ('', '0'):
        headers['X-WP-Nonce'] = client._nonce
    return client.request('POST', '/wp-json' + route, headers=headers, body=b''.join(parts))


def requested(path):
    return quote(path, safe='')
