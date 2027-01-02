"""Scoped web OPcache and temporary-file cleanup. Coverage map: tests/README.md."""
import contextlib
import json
import os
import re
import signal
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PROBE = ROOT / 'wordpress/scripts/web-opcache-probe.php'
HELPER = ROOT / 'wordpress/scripts/flush-wordpress-web-opcache.sh'


@pytest.mark.parametrize('method,token,expires', [('GET', 'valid', 300), ('POST', 'wrong', 300), ('POST', 'valid', -1)])
def test_probe_rejects_unauthorized_or_expired_requests(tmp_path, method, token, expires):
    content = tmp_path / 'wp-content'
    content.mkdir()
    probe = content / 'probe.php'
    probe.write_text(PROBE.read_text())
    code = f"$biocoOpcacheToken='valid';$biocoOpcacheExpires=time()+({expires});$_SERVER['REQUEST_METHOD']='{method}';$_SERVER['HTTP_X_BIOCO_OPCACHE_TOKEN']='{token}';"
    code += f"register_shutdown_function(function(){{echo json_encode(['status'=>http_response_code()]);}});include '{probe}';"
    run = subprocess.run(['php', '-n', '-r', code], capture_output=True, text=True, check=True)
    assert json.loads(run.stdout)['status'] == 403
    assert probe.exists()


def test_probe_invalidates_only_owned_staging_code_and_deletes_itself(tmp_path):
    content = tmp_path / 'wp-content'
    content.mkdir()
    probe = content / 'probe.php'
    probe.write_text(PROBE.read_text())
    (tmp_path / 'wp-load.php').write_text('<?php // WordPress bootstrap boundary.\n')
    own = str(content / 'mu-plugins/bioco-core/bioco-core.php')
    unrelated = [str(content / 'plugins/vendor/plugin.php'), str(tmp_path / 'wp-includes/user.php'), str(tmp_path / 'production/wp-content/mu-plugins/bioco-core/bioco-core.php')]
    for path in [own] + unrelated:
        file = Path(path)
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text('<?php return 1;')
    paths = json.dumps([own] + unrelated).replace("'", "\\'")
    code = "$biocoOpcacheToken='valid';$biocoOpcacheExpires=time()+300;$_SERVER['REQUEST_METHOD']='POST';$_SERVER['HTTP_X_BIOCO_OPCACHE_TOKEN']='valid';"
    code += f"$paths=json_decode('{paths}',true);foreach($paths as $path){{if(!opcache_compile_file($path))exit(1);}}"
    code += f"include '{probe}';fwrite(STDERR,json_encode(array_map('opcache_is_script_cached',$paths)));"
    extensions = []
    available = subprocess.run(['php', '-n', '-r', 'echo function_exists("opcache_get_status")?1:0;'], capture_output=True, text=True, check=True)
    if available.stdout != '1':
        extensions = ['-d', 'zend_extension=opcache']
    run = subprocess.run(['php', '-n', *extensions, '-d', 'opcache.enable_cli=1', '-d', 'opcache.file_update_protection=0', '-r', code], capture_output=True, text=True)
    assert run.returncode == 0, run.stdout + run.stderr
    assert json.loads(run.stdout) == {'ok': True, 'invalidated': 1, 'security_hook': False}
    assert json.loads(run.stderr) == [False, True, True, True]
    assert not probe.exists()


PRIVATE = 'mitglied@example.test'
SUCCESS = (0, 200, '{"ok":true,"invalidated":2,"security_hook":true}')
FAKE_CURL = r"""#!/usr/bin/env python3
import json, os, re, subprocess, sys, time
from pathlib import Path
state = Path(os.environ['BIOCO_TEST_STATE'])
args, url = sys.argv[1:], sys.argv[-1]
if url.endswith('/wp-json/wp/v2/users'):
    print(os.environ['BIOCO_TEST_USERS_STATUS'], end='')
    sys.exit(0)
name = re.fullmatch(r'https://staging\.example\.test/wp-content/(bioco-opcache-[a-f0-9]{32}\.php)', url)
probes = [path for path in Path(os.environ['BIOCO_WP_CONTENT']).iterdir()
          if re.fullmatch(r'bioco-opcache-[a-f0-9]{32}\.php', path.name) and path.is_file() and not path.is_symlink()
          and 'biocoOpcacheToken' in path.read_text()]
assert name and [probe.name for probe in probes] == [name[1]]
# Without its token the uploaded probe refuses to run.
code = "register_shutdown_function(function(){echo json_encode(['status'=>http_response_code()]);}); include $argv[1];"
refused = subprocess.run(['php', '-r', code, str(probes[0])], capture_output=True, text=True, check=True)
assert refused.stdout == '{"status":403}'
token = re.search(r"Token = '([a-f0-9]{64})'", probes[0].read_text())[1]
# Arguments are visible in the process list.
assert token not in ' '.join(args)
assert args[args.index('--config') + 1] == '-'
assert sys.stdin.read() == f'header = "X-Bioco-Opcache-Token: {token}"\n'
with (state / 'requests').open('a') as log:
    log.write(json.dumps([name[1], token]) + '\n')
exit_code, status, body, *headers = json.loads((state / 'replies').read_text())[len((state / 'requests').read_text().splitlines()) - 1]
def fill(text):
    return text.replace('{token}', token).replace('{probe}', name[1])
if headers:
    Path(args[args.index('-D') + 1]).write_bytes(fill(headers[0]).encode('latin-1'))
if exit_code == 'hang':
    (state / 'hanging').touch()
    time.sleep(30)
sys.stdout.write(fill(body))
if '-w' in args:
    sys.stdout.write('\n%03d' % status)
if exit_code:
    print('curl: (%d) %s' % (exit_code, url), file=sys.stderr)
sys.exit(exit_code)
"""


def fake_transport(tmp_path, replies, *, users='401'):
    """One reply per probe request: (curl exit status, HTTP status, body[, header lines])."""
    content, bins, state = tmp_path / 'wp/wp-content', tmp_path / 'bin', tmp_path / 'state'
    for directory in (content, bins, state, tmp_path / 'tmp'):
        directory.mkdir(parents=True)
    (state / 'replies').write_text(json.dumps(replies))
    (state / 'requests').touch()
    for name, source in {
            'ssh': '#!/usr/bin/env bash\nset -euo pipefail\n'
                   'if [[ "${BIOCO_TEST_KEEP_PROBE:-0}" == 1 && "${@: -1}" == *"rm -f"* ]]; then\n'
                   '  echo cleanup >> "$BIOCO_TEST_STATE/cleanups"; exit 1\nfi\n'
                   'bash -c "${@: -1}"\n',
            'curl': FAKE_CURL,
            'sleep': '#!/bin/sh\necho "$1" >> "$BIOCO_TEST_STATE/pauses"\n'}.items():
        (bins / name).write_text(source)
        (bins / name).chmod(0o755)
    env = os.environ | {'PATH': f'{bins}:{os.environ["PATH"]}', 'BIOCO_TEST_STATE': str(state),
                        'TMPDIR': str(tmp_path / 'tmp'),
                        'BIOCO_TEST_USERS_STATUS': users,
                        'BIOCO_WP_HOST': 'staging.example.test', 'BIOCO_WP_USER': 'deploy',
                        'BIOCO_WP_CONTENT': str(content), 'BIOCO_RELEASE_URL': 'https://staging.example.test',
                        'BIOCO_RELEASE_SSH_BIN': str(bins / 'ssh'), 'BIOCO_RELEASE_CURL_BIN': str(bins / 'curl')}
    return env, content, state


def flush(tmp_path, replies, *, users='401', **extra):
    env, content, state = fake_transport(tmp_path, replies, users=users)
    run = subprocess.run([str(HELPER)], env=env | extra, capture_output=True, text=True)
    log = run.stdout + run.stderr
    requests = [json.loads(line) for line in (state / 'requests').read_text().splitlines()]
    for name, token in requests:
        assert token not in log
        assert name.removesuffix('.php').rsplit('-', 1)[1] not in log
    assert 'bioco-opcache-' not in log
    assert PRIVATE not in log
    assert list((tmp_path / 'tmp').iterdir()) == []
    if not extra:
        assert list(content.iterdir()) == []
    return run, log, requests, state


def test_helper_reports_success_without_a_second_probe(tmp_path):
    run, log, requests, state = flush(tmp_path, [SUCCESS])
    assert run.returncode == 0, log
    assert run.stdout == 'web-opcache invalidated=2 security-hook=1\nweb-security anonymous-users=401\n'
    assert run.stderr == ''
    assert len(requests) == 1
    assert not (state / 'pauses').exists()


TRANSIENT = {
    'html': ((0, 200, f'<html><body>{PRIVATE}</body></html>'), 'http-status=200 response=html'),
    'notice-before-json': ((0, 200, f'Notice: {PRIVATE}\n{{"ok":true,"invalidated":2}}'), 'http-status=200 response=not-json'),
    'empty': ((0, 200, ''), 'http-status=200 response=empty'),
    'ok-missing': ((0, 200, json.dumps({'message': PRIVATE})), 'http-status=200 response=ok-missing'),
    'json-without-object': ((0, 200, '0'), 'http-status=200 response=ok-missing'),
    'count-missing': ((0, 200, '{"ok":true}'), 'http-status=200 response=invalidated-missing'),
    'http-500': ((0, 500, f'<html>{PRIVATE}</html>'), 'http-status=500 response=html'),
    'valid-body-with-http-500': ((0, 500, SUCCESS[2]), 'http-status=500 response=probe-json'),
    'timeout': ((28, 0, ''), 'http-status=none response=timeout'),
    'timeout-in-body': ((28, 200, PRIVATE), 'http-status=200 response=timeout'),
    'dropped-after-interim-status': ((52, 100, ''), 'http-status=100 response=transport-error curl-exit=52'),
    'connection': ((7, 0, ''), 'http-status=none response=transport-error curl-exit=7'),
}


@pytest.mark.parametrize('reply,reported', TRANSIENT.values(), ids=TRANSIENT)
def test_helper_survives_one_transient_failure_with_a_new_probe(tmp_path, reply, reported):
    run, log, requests, state = flush(tmp_path, [reply, SUCCESS])
    assert run.returncode == 0, log
    assert f'attempt=1/2 {reported}' in run.stderr
    assert 'web-opcache invalidated=2' in run.stdout
    (first, first_token), (second, second_token) = requests
    assert first != second and first_token != second_token
    assert len((state / 'pauses').read_text().splitlines()) == 1


@pytest.mark.parametrize('reply,reported', TRANSIENT.values(), ids=TRANSIENT)
def test_helper_aborts_on_a_lasting_failure(tmp_path, reply, reported):
    run, log, requests, _ = flush(tmp_path, [reply, reply, SUCCESS])
    assert run.returncode == 1
    assert f'attempt=1/2 {reported}' in run.stderr
    assert f'attempt=2/2 {reported}' in run.stderr
    assert len(requests) == 2
    assert 'web-opcache invalidated' not in log
    assert 'web-security' not in log


@pytest.mark.parametrize('reply,reported', [
    ((0, 403, ''), 'http-status=403 response=empty'),
    ((0, 401, f'<html>{PRIVATE}</html>'), 'http-status=401 response=html'),
    ((28, 403, ''), 'http-status=403 response=timeout'),
    ((0, 302, ''), 'http-status=302 response=empty'),
    ((0, 404, ''), 'http-status=404 response=empty'),
    ((60, 0, ''), 'http-status=none response=transport-error curl-exit=60'),
], ids=['probe-refused', 'login', 'refused-then-timeout', 'redirect', 'not-found', 'certificate'])
def test_helper_never_retries_a_refusal(tmp_path, reply, reported):
    run, log, requests, _ = flush(tmp_path, [reply, SUCCESS])
    assert run.returncode == 1
    assert f'attempt=1/2 {reported}' in run.stderr
    assert len(requests) == 1
    assert 'web-opcache invalidated' not in log


def http(*lines, status=200):
    return '\r\n'.join([f'HTTP/1.1 {status} OK', *lines, '', ''])


def origin(tmp_path, body, headers, *, status=200, **extra):
    """What the log adds about the source of one unusable answer, always on a single line."""
    run, log, _, _ = flush(tmp_path, [(0, status, body, headers), SUCCESS], **extra)
    retried = status == 200
    assert run.returncode == (0 if retried else 1), log
    line, end, rest = run.stderr.partition('\n')
    assert (end, rest) == ('\n', '') and line.isprintable()
    # GitHub reads `::` at the start of a line and `##[` anywhere in it.
    assert '::' not in log and '##[' not in log
    level, tail = ('WARNING', '; retrying with a new probe.') if retried else ('ERROR', '')
    return re.fullmatch(f'{level}: web OPcache probe failed attempt=1/2 http-status={status} response=[a-z-]+ ?(.*)'
                        + re.escape(tail), line)[1]


def test_helper_names_the_source_of_an_html_answer(tmp_path):
    body = f'<!doctype html>\n<html><head><TITLE lang="en">\n  Pr&uuml;fung &amp; Schutz\n</TITLE></head><body>{PRIVATE}</body></html>'
    headers = http('X-LiteSpeed-Cache-Control: no-cache', 'Server: LiteSpeed', f'Set-Cookie: session={PRIVATE}',
                   f'Location: /?m={PRIVATE}', f'X-Powered-By: {PRIVATE}', 'content-type: text/html; charset=UTF-8')
    assert origin(tmp_path, body, headers) == (
        'title="Prüfung & Schutz" server="LiteSpeed" content-type="text/html; charset=UTF-8" '
        'x-litespeed-cache-control="no-cache"')


@pytest.mark.parametrize('body,title', [
    (f'<html><body>{PRIVATE}</body></html>', 'title=none '),
    (f'<html><title> </title>{PRIVATE}</html>', 'title=none '),
    (f'<html><title>{PRIVATE}<p>never closed</p></html>', 'title=none '),
    (f'<html><title>{PRIVATE}</title', 'title=none '),
    (f'<html><title>{PRIVATE}</title ', 'title=none '),
    (f'Notice: <title>{PRIVATE}</title>', ''),
], ids=['missing', 'blank', 'unclosed', 'cut-off', 'cut-off-after-space', 'not-html'])
def test_helper_reports_headers_without_a_title(tmp_path, body, title):
    assert origin(tmp_path, body, http('Server: nginx')) == title + 'server="nginx"'


def test_helper_reports_the_source_of_a_refusal(tmp_path):
    assert origin(tmp_path, '<title>Login</title>', http('Server: nginx', status=403), status=403) \
        == 'title="Login" server="nginx"'


@pytest.mark.parametrize('text,logged', [
    ('a\n::error::b', 'a :error:b'),
    ('a\r::set-output name=x::y', 'a :set-output name=x:y'),
    ('a&NewLine;&colon;&colon;stop-commands&colon;:z', 'a :stop-commands:z'),
    ('a ##[error]b ###[group]c &num;#&lbrack;command]d', 'a [error]b [group]c [command]d'),
    ('a:\x00:\x1b[31mb\x07', 'a:[31mb'),
    ('a\u200b\u202eb\u2028c\x85d', 'ab c d'),
    ('a" server="fake', "a' server='fake"),
    ('token {token}', 'token ***'),
    ('##{token}[error]', '##***[error]'),
    ('Not Found: https://staging.example.test/wp-content/{probe}?x=1 end', 'Not Found: *** end'),
    ('x' * 500, 'x' * 100 + '...'),
    ('x' * 90 + '{token}', 'x' * 90 + '***'),
], ids=['newline', 'carriage-return', 'entities', 'hash-command', 'controls', 'invisible', 'quote', 'token',
        'hash-before-token', 'probe', 'long', 'token-at-the-cut'])
def test_helper_disarms_a_malicious_title(tmp_path, text, logged):
    assert origin(tmp_path, f'<html><title>{text}</title></html>', http()) == f'title="{logged}"'


def test_helper_disarms_malicious_headers(tmp_path):
    headers = http(
        'Server: ::error::x\x1b[31m ##[error]\xfcy\rSet-Cookie: session=' + PRIVATE,
        f' folded={PRIVATE}', 'content-type: {token}', 'x-litespeed-cache: /wp-content/{probe}',
        f'x-litespeed-tag: {PRIVATE}', f'x-litespeed-vary: {PRIVATE}', f'x-litespeed-cache-controls: {PRIVATE}',
        'server: second', f'x-litespeed-cache-control: {"v" * 300}')
    assert origin(tmp_path, '<html></html>', headers) == (
        'title=none server=":error:x[31m [error]?y" content-type="***" x-litespeed-cache="***" '
        f'x-litespeed-cache-control="{"v" * 100}..."')


def test_helper_hides_cookie_values_that_the_answer_repeats(tmp_path):
    headers = http('Set-Cookie: early=interim-id', status=100) + http(
        'Server: x-plain-id-y', 'X-LiteSpeed-Cache: a%20b%2Bc%3A%3Ad', 'X-LiteSpeed-Cache-Control: no-cache abcd abc',
        'Content-Type: bare-secret "quoted-id"', 'Set-Cookie: one=plain-id; Path=/no-cache', 'set-cookie: two=a%20b%2Bc%3A%3Ad',
        'Set-Cookie: three=abcd', 'Set-Cookie: short=abc', 'Set-Cookie: bare-secret', 'Set-Cookie: four="quoted-id"; Secure', 'Set-Cookie: five=plain-id-long')
    title = 'interim-id plain-id-long a  b+c::d end'
    assert origin(tmp_path, f'<html><title>{title}</title></html>', headers) == (
        'title="*** *** *** end" server="x-***-y" content-type="*** \'***\'" x-litespeed-cache="***" '
        'x-litespeed-cache-control="no-cache *** abc"')


HIDDEN = f'<title>{PRIVATE}</title>'


@pytest.mark.parametrize('before,title', [
    (f'<!-- {HIDDEN} -->', '"Echt"'),
    (f'<!-- <script> {HIDDEN} -->', '"Echt"'),
    ('<!--><meta name=a>', '"Echt"'),
    *((f'<{tag} a="b">{HIDDEN}</{tag.upper()} >', '"Echt"')
      for tag in ('script', 'style', 'noscript')),
    *((f'<{tag}></{tag}><!-- </{tag}>{HIDDEN} -->', '"Echt"') for tag in ('script', 'style', 'noscript')),
    (f'<template></template><!-- </template>{HIDDEN} -->', 'none'),
    ('<template></template>', 'none'),
    ('<meta charset=utf-8><link rel=icon href="/a>b"/><base href=/>', '"Echt"'),
    *((f'<{tag}>{HIDDEN}</{tag}>', 'none') for tag in ('iframe', 'svg', 'textarea', 'xmp', 'unknown')),
    ('<body>', 'none'),
    ('</head>', 'none'),
    (f'<script><!-- <script></script>{HIDDEN}--></script>', 'none'),
    (f'<noscript><!-- </noscript>{HIDDEN} --></noscript>', 'none'),
    (f'<meta a=b"><!-- " >{HIDDEN} -->', 'none'),
    (f'<style></style a="{HIDDEN}">', '"Echt"'),
    (f'<script><!--\n{HIDDEN}\n//--></script>', '"Echt"'),
    (f'<meta content="{HIDDEN}"><meta content=\'>{HIDDEN}\'>', '"Echt"'),
    (f'<title-bar>{PRIVATE}</title-bar>', 'none'),
    (f'<!-- {HIDDEN}', 'none'),
    (f'<script>{HIDDEN}', 'none'),
    (f'<meta content="{HIDDEN}', 'none'),
], ids=['comment', 'script-in-comment', 'empty-comment', 'script', 'style', 'noscript', 'script-then-comment', 'style-then-comment', 'noscript-then-comment',
        'template-then-comment', 'template', 'head-elements', 'iframe', 'svg', 'textarea', 'xmp', 'unknown', 'body', 'end-of-head',
        'script-in-script', 'comment-across-noscript', 'stray-quote', 'attribute-of-end-tag', 'comment-in-script', 'attribute', 'other-element', 'open-comment', 'open-script', 'open-attribute'])
def test_helper_finds_only_the_real_title(tmp_path, before, title):
    body = f'<html><head>{before}<title>Echt</title></head></html>'
    assert origin(tmp_path, body, http()) == f'title={title}'


def test_helper_searches_the_title_in_the_first_64_kib(tmp_path):
    body = '<html><!--' + 'ü' * 40_000 + '--><title>Spät</title></html>'
    assert origin(tmp_path, body, http(), LC_ALL='C.UTF-8', PYTHONIOENCODING='utf-8') == 'title=none'


def test_helper_recognizes_html_after_a_byte_order_mark(tmp_path):
    run, *_ = flush(tmp_path, [(0, 200, '\ufeff<html><title>Echt</title></html>', http()), SUCCESS])
    assert 'response=html title="Echt"; retrying' in run.stderr


def test_helper_logs_backslashes_literally(tmp_path):
    body = r'<html><title>a\n::error::b\c</title></html>'
    assert origin(tmp_path, body, http(), BASHOPTS='xpg_echo') == r'title="a\n:error:b\c"'


def test_helper_reports_only_the_final_response_of_an_attempt(tmp_path):
    headers = http('Server: interim', 'X-LiteSpeed-Cache: old', status=100) + http('Server: final')
    run, *_ = flush(tmp_path, [(0, 200, '<html></html>', headers), (7, 0, '')])
    first, second = run.stderr.splitlines()
    assert 'title=none server="final"; retrying' in first and 'interim' not in first and 'old' not in first
    assert second == 'ERROR: web OPcache probe failed attempt=2/2 http-status=none response=transport-error curl-exit=7'


@pytest.mark.parametrize('body,title', [
    ('<title>Gross</title>' + '<title>' * 300_000, '"Gross"'),
    ('<!--' + '<!-- ' * 12_000 + '--><title>Gross</title>' + 'x' * 2_000_000, '"Gross"'),
    ('<meta ' + 'a="b" ' * 10_000 + '><title>Gross</title>', '"Gross"'),
    ('<meta>' * 10_000 + '<title>Gross</title>', '"Gross"'),
    ('<title>' + 'x' * 60_000 + '</title>', '"' + 'x' * 100 + '..."'),
    ('<a' * 500_000, 'none'),
    ('<!--' * 300_000, 'none'),
], ids=['many-titles', 'comment', 'attributes', 'tags', 'title', 'open-tags', 'open-comments'])
def test_helper_handles_a_large_html_answer(tmp_path, body, title):
    assert origin(tmp_path, '<html>' + body, http('Server: nginx')) == f'title={title} server="nginx"'


def test_helper_does_not_retry_an_open_users_endpoint(tmp_path):
    run, _, requests, _ = flush(tmp_path, [SUCCESS, SUCCESS], users='200')
    assert run.returncode == 1
    assert 'anonymous users endpoint returned 200, expected 401' in run.stderr
    assert len(requests) == 1


@pytest.mark.parametrize('reply', [SUCCESS, TRANSIENT['http-500'][0]], ids=['after-success', 'before-retry'])
def test_helper_stops_when_a_probe_cannot_be_removed(tmp_path, reply):
    run, _, requests, state = flush(tmp_path, [reply, SUCCESS], BIOCO_TEST_KEEP_PROBE='1')
    assert run.returncode == 1
    assert 'could not confirm that the web OPcache probe was removed' in run.stderr
    assert reply is SUCCESS or 'attempt=1/2 http-status=500 response=html' in run.stderr
    assert len(requests) == 1
    assert 'web-security' not in run.stdout
    # The exit trap tries once more.
    assert len((state / 'cleanups').read_text().splitlines()) == 2


def test_helper_hides_the_probe_path_when_the_upload_fails(tmp_path):
    env, content, _ = fake_transport(tmp_path, [SUCCESS])
    content.chmod(0o555)
    run = subprocess.run([str(HELPER)], env=env, capture_output=True, text=True)
    assert run.returncode == 1
    assert 'web OPcache probe upload failed' in run.stderr
    assert 'bioco-opcache-' not in run.stdout + run.stderr


def test_helper_first_removes_only_abandoned_probes(tmp_path):
    env, content, state = fake_transport(tmp_path, [SUCCESS])
    name = 'bioco-opcache-' + '0a' * 16
    abandoned = [content / f'{name}.php', content / f'bioco-opcache-{"f" * 32}.php']
    kept = [content / other for other in (
        f'bioco-opcache-{"a" * 31}.php', f'bioco-opcache-{"a" * 33}.php', f'bioco-opcache-{"A" * 32}.php',
        f'bioco-opcache-{"g" * 32}.php', f'{name}.php.bak', f'x{name}.php', 'index.php', f'plugins/{name}.php')]
    directory, link = (content / f'bioco-opcache-{digit * 32}.php' for digit in 'bc')
    kept.append(directory / f'{name}.php')
    for file in abandoned + kept:
        file.parent.mkdir(exist_ok=True)
        file.write_text('<?php')
    link.symlink_to(content / 'index.php')
    # Older than its token of 5 minutes. A younger one can belong to a release that runs now.
    for file in abandoned + kept + [directory]:
        os.utime(file, (time.time() - 420,) * 2)
    fresh = content / f'bioco-opcache-{"e" * 32}.php'
    fresh.write_text('<?php')
    os.utime(fresh, (time.time() - 290,) * 2)
    kept.append(fresh)
    run = subprocess.run([str(HELPER)], env=env, capture_output=True, text=True)
    assert run.returncode == 0, run.stdout + run.stderr
    assert [file for file in abandoned if file.exists()] == []
    assert [file for file in kept if not file.exists()] == []
    assert link.is_symlink()
    assert len((state / 'requests').read_text().splitlines()) == 1


def test_helper_stops_when_abandoned_probes_cannot_be_removed(tmp_path):
    env, content, state = fake_transport(tmp_path, [SUCCESS])
    abandoned = content / f'bioco-opcache-{"d" * 32}.php'
    abandoned.write_text('<?php')
    os.utime(abandoned, (time.time() - 420,) * 2)
    content.chmod(0o555)
    run = subprocess.run([str(HELPER)], env=env, capture_output=True, text=True)
    assert run.returncode == 1
    assert 'could not remove abandoned web OPcache probes' in run.stderr
    assert 'bioco-opcache-' not in run.stdout + run.stderr
    assert (state / 'requests').read_text() == ''


def test_helper_removes_the_probe_after_a_signal(tmp_path):
    env, content, state = fake_transport(tmp_path, [['hang', 0, ''], SUCCESS])
    process = subprocess.Popen([str(HELPER)], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               text=True, start_new_session=True)
    try:
        deadline = time.monotonic() + 20
        while not (state / 'hanging').exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        assert len(list(content.iterdir())) == 1
        os.killpg(process.pid, signal.SIGTERM)
        output, errors = process.communicate(timeout=20)
    finally:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)
    assert process.returncode == 1
    assert list(content.iterdir()) == []
    assert list((tmp_path / 'tmp').iterdir()) == []
    assert len((state / 'requests').read_text().splitlines()) == 1
    assert 'bioco-opcache-' not in output + errors


@pytest.mark.parametrize('outage', [False, True])
def test_helper_uses_content_route_with_real_http_transport(tmp_path, outage):
    """Host routing denies root PHP; curl must reach the allowed content URL."""
    wp_root = tmp_path / 'wp'
    (wp_root / 'wp-content').mkdir(parents=True)
    ssh = tmp_path / 'ssh'
    ssh.write_text('#!/usr/bin/env bash\nset -euo pipefail\nbash -c "${@: -1}"\n')
    ssh.chmod(0o755)
    requests = []

    class HostRouting(BaseHTTPRequestHandler):
        def do_POST(self):
            requests.append(self.path)
            allowed = self.path.startswith('/wp-content/bioco-opcache-') \
                and re.fullmatch('[a-f0-9]{64}', self.headers['X-Bioco-Opcache-Token'] or '')
            broken = outage and len(requests) == 1
            self.send_response(503 if broken else 200 if allowed else 404)
            self.send_header('X-LiteSpeed-Cache-Control', 'no-cache')
            self.send_header('Set-Cookie', f'session={PRIVATE}')
            self.end_headers()
            if broken:
                self.wfile.write(b'<html><title>Wartung</title></html>')
            elif allowed:
                self.wfile.write(b'{"ok":true,"invalidated":2}')

        def do_GET(self):
            requests.append(self.path)
            self.send_response(401 if self.path == '/wp-json/wp/v2/users' else 404)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(('127.0.0.1', 0), HostRouting)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    curl = tmp_path / 'mapped-curl'
    # Preserve real curl transport, mapping only the test HTTPS origin to HTTP.
    curl.write_text('#!/usr/bin/env python3\nimport os,sys\n'
                    f'args=[v.replace("https://staging.example.test", "http://127.0.0.1:{server.server_port}") for v in sys.argv[1:]]\n'
                    'os.execvp("curl", ["curl", *args])\n')
    curl.chmod(0o755)
    pause = tmp_path / 'sleep'
    pause.write_text('#!/bin/sh\n')
    pause.chmod(0o755)
    env = os.environ | {'PATH': f'{tmp_path}:{os.environ["PATH"]}',
                        'BIOCO_WP_HOST': 'staging.example.test', 'BIOCO_WP_USER': 'deploy',
                        'BIOCO_WP_CONTENT': str(wp_root / 'wp-content'),
                        'BIOCO_RELEASE_URL': 'https://staging.example.test',
                        'BIOCO_RELEASE_SSH_BIN': str(ssh), 'BIOCO_RELEASE_CURL_BIN': str(curl)}
    try:
        run = subprocess.run([str(HELPER)], env=env, capture_output=True, text=True)
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
    assert run.returncode == 0, run.stdout + run.stderr
    assert ('attempt=1/2 http-status=503 response=html title="Wartung" server="BaseHTTP' in run.stderr) is outage
    assert ('x-litespeed-cache-control="no-cache"; retrying' in run.stderr) is outage
    assert PRIVATE not in run.stderr
    *probes, users = requests
    assert len(set(probes)) == len(probes) == (2 if outage else 1)
    assert all(path.startswith('/wp-content/bioco-opcache-') for path in probes)
    assert users == '/wp-json/wp/v2/users'
    assert list(wp_root.rglob('bioco-opcache-*.php')) == []
