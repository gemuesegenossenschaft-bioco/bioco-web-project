"""External SSH/rsync/WP-CLI boundary for staging operator tests. No live service."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import signal
import sqlite3
import subprocess
import sys
import time


host = Path(os.environ['BIOCO_TEST_HOST'])
mode, *args = sys.argv[1:]


# Run marker PHP unchanged against a $wpdb whose SQL is executed by SQLite.
# Its default comparison is binary, like the BINARY operator it does not know.
WPDB = r'''
$argv = array_slice($argv, 1);
class FixtureWpdb {
    public $options = 'wp_options';
    function prepare($sql, ...$values) {
        return preg_replace_callback('/%s/', function () use (&$values) {
            return "'" . str_replace("'", "''", array_shift($values)) . "'";
        }, $sql);
    }
    private function run($sql) {
        global $argv;
        $process = proc_open([$argv[1], $argv[2], 'sql'], [['pipe', 'r'], ['pipe', 'w'], STDERR], $pipes);
        fwrite($pipes[0], json_encode(['sql' => str_replace('BINARY ', '', $sql)]));
        fclose($pipes[0]);
        $result = json_decode(stream_get_contents($pipes[1]), true);
        if (proc_close($process) !== 0) exit(1);
        return $result;
    }
    function get_var($sql) { return $this->run($sql)['value']; }
    function query($sql) { return $this->run($sql)['rows']; }
}
function wp_cache_delete($key, $group) {
    file_put_contents(getenv('BIOCO_TEST_HOST') . '/cache-deletes', "$group:$key\n", FILE_APPEND);
}
$wpdb = new FixtureWpdb();
eval($argv[0]);
'''


def php(code, value):
    return subprocess.run(['php', '-r', '$v = stream_get_contents(STDIN); echo ' + code + ';'],
                          input=value, text=True, capture_output=True, check=True).stdout


def event(value):
    with (host / 'events').open('a') as stream:
        stream.write(value + '\n')


if mode == 'ssh':
    command = args[-1]
    # Linux MAX_ARG_STRLEN includes the terminating NUL. Model the deployment
    # host's per-argument bound even when tests run on another operating system.
    if len(command.encode()) >= 128 * 1024:
        raise SystemExit('SSH command exceeds Linux argument limit')
    if command.startswith(('flock -n /tmp/bioco-wordpress-staging.lock ',
                           'flock -n /tmp/bioco-wordpress-production.lock ')):
        lock = (host / 'lock').open('a')
        (host / 'lock-name').write_text(shlex.split(command)[2])
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit(1)
        os.set_inheritable(lock.fileno(), True)
        (host / 'holder').write_text(str(os.getpid()))
        os.environ['BIOCO_TEST_LEASE_OWNER'] = str(os.getpid())
        if os.environ.get('TEST_CHANGE_BASELINE'):
            (host / 'marker.json').write_text(json.dumps({'commit': 'b' * 40}))
        if os.environ.get('TEST_ON_LOCK'):
            subprocess.run(['sh', '-c', os.environ['TEST_ON_LOCK']], cwd=host, check=True)
        if os.environ.get('TEST_MOVE_INTEGRATION'):
            repo = str(host.parent / 'repo')
            baseline = subprocess.check_output(['git', '-C', repo, 'rev-parse', 'HEAD^'], text=True).strip()
            subprocess.run(['git', '-C', repo, 'update-ref', 'refs/heads/wordpress', baseline], check=True)
        os.execvp('sh', shlex.split(command)[3:])
    if ' -type f -exec sha256sum {} +' in command and not shutil.which('sha256sum'):
        # Only without sha256sum (macOS): the same inventory of the local fake-host bytes.
        tokens = shlex.split(command.split('; ', 1)[1])
        root = Path(tokens[1].removesuffix(';'))
        sources = tokens[tokens.index('find') + 1:tokens.index('-type')]
        for source in sources:
            path = root / source
            for file in sorted([path] if path.is_file() else path.rglob('*')):
                if file.is_file():
                    print(hashlib.sha256(file.read_bytes()).hexdigest() + '  ' + file.relative_to(root).as_posix())
        raise SystemExit(0)
    status = subprocess.call(['bash', '-c', command])
    # Lose the connection after the N-th matching command already sent output.
    matching, _, number = os.environ.get('TEST_DISCONNECT_AFTER', '').rpartition('#')
    if matching and matching in command:
        calls = host / 'disconnect-calls'
        count = int(calls.read_text()) + 1 if calls.exists() else 1
        calls.write_text(str(count))
        if str(count) == number:
            print((host / 'marker.json').read_text(), file=sys.stderr)
            status = 255
    raise SystemExit(status)

if mode == 'sql':
    sql = json.load(sys.stdin)['sql']
    marker = host / 'marker.json'
    update = sql.startswith('UPDATE')
    if update:
        # Publication must run inside the dedicated holder session.
        assert os.environ.get('BIOCO_TEST_LEASE_OWNER') == (host / 'holder').read_text()
        if os.environ.get('TEST_FAIL_MARKER'):
            print(sql, file=sys.stderr)
            raise SystemExit(1)
        if os.environ.get('TEST_CHANGE_MARKER_BEFORE_UPDATE'):
            marker.write_text(json.dumps({'commit': 'b' * 40}))
    with sqlite3.connect(':memory:') as db:
        db.execute('CREATE TABLE wp_options (option_name TEXT, option_value TEXT)')
        db.execute('INSERT INTO wp_options VALUES (?, ?)', (
            'bioco_release_marker', php('serialize(json_decode($v, true))', marker.read_text())))
        cursor = db.execute(sql)
        value = None if update else cursor.fetchone()[0]
        if update and cursor.rowcount:
            stored = db.execute('SELECT option_value FROM wp_options').fetchone()[0]
            marker.write_text(php('json_encode(unserialize($v))', stored))
            event('marker-under-lease')
    if update and os.environ.get('TEST_LOSE_ACKNOWLEDGEMENT'):
        os.kill(int((host / 'holder').read_text()), signal.SIGKILL)
        time.sleep(0.2)
    if not update:
        # Another writer that ignores the lease, right after the N-th read.
        reads = host / 'marker-reads'
        count = int(reads.read_text()) + 1 if reads.exists() else 1
        reads.write_text(str(count))
        if os.environ.get('TEST_CHANGE_MARKER_AFTER_READ') == str(count):
            marker.write_text(json.dumps({'commit': 'b' * 40}))
    print(json.dumps({'value': value, 'rows': cursor.rowcount}))
    raise SystemExit(0)

if mode == 'rsync':
    source, target = args[-2:]
    target = Path(target.split(':', 1)[1])
    if '--dry-run' in args:
        raise SystemExit(0)
    event('sync')
    source = Path(source)
    if source.is_dir():
        if target.exists():
            shutil.rmtree(target)
        shutil.copytree(source, target)
    else:
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
    if os.environ.get('TEST_PARTIAL_SYNC'):
        raise SystemExit(1)
    if os.environ.get('TEST_INVALID_STDERR'):
        os.write(2, b'rsync: \xff\n')
    if os.environ.get('TEST_STUBBORN_WRITER'):
        writer = subprocess.Popen(['bash', os.environ['TEST_STUBBORN_WRITER']])
        beats = Path(os.environ['TEST_STUBBORN_WRITER']).with_name('stubborn-beats')
        while not (beats.exists() and beats.stat().st_size) and writer.poll() is None:
            time.sleep(0.02)
    if os.environ.get('TEST_LOSE_LEASE'):
        os.kill(int((host / 'holder').read_text()), signal.SIGKILL)
        time.sleep(0.2)
    raise SystemExit(0)

if mode == 'wp':
    args = [value for value in args if value not in ('--skip-plugins', '--skip-themes')]
    if args[:3] in (['option', 'get', 'siteurl'], ['option', 'get', 'home']):
        print(os.environ.get('TEST_SITE_URL', 'https://staging.bioco.ch'))
    elif args[:3] == ['option', 'get', 'bioco_release_marker']:
        # Like WP-CLI, which cannot tell a stored false from a missing option.
        if not (host / 'marker.json').exists() or (host / 'marker.json').read_text().strip() == 'false':
            raise SystemExit("Error: Could not get 'bioco_release_marker' option. Does it exist?")
        print((host / 'marker.json').read_text())
    elif args == ['option', 'list', '--field=option_name']:
        # After an SQL error WP-CLI prints nothing and still exits with 0.
        if not os.environ.get('TEST_FAIL_OPTION_LIST'):
            print('siteurl\nhome' + ('\nbioco_release_marker' if (host / 'marker.json').exists() else ''))
    elif args[:3] == ['option', 'update', 'bioco_release_marker']:
        # Publication must run inside the dedicated holder session.
        assert os.getppid() != 1
        assert os.environ.get('BIOCO_TEST_LEASE_OWNER') == (host / 'holder').read_text()
        os.kill(int((host / 'holder').read_text()), 0)
        if os.environ.get('TEST_FAIL_MARKER'):
            raise SystemExit(1)
        (host / 'marker.json').write_text(args[3])
        event('marker-under-lease')
        print("Success: Updated 'bioco_release_marker' option.")
    elif args[:2] == ['core', 'version']:
        print('6.8.3')
    elif args[:3] == ['theme', 'get', 'Divi']:
        print('5.0.0')
    elif args[:2] == ['plugin', 'list']:
        print(json.dumps([{'name': 'seo', 'status': 'active', 'version': '1.0'}]))
    elif args[:1] == ['eval'] and 'bioco_release_marker' in args[1]:
        raise SystemExit(subprocess.call(['php', '-r', WPDB, '--', args[1], sys.executable, __file__]))
    elif args[:1] == ['eval']:
        if os.environ.get('TEST_FINGERPRINT_STDERR'):
            print('Unsuccessful stat on filename containing newline at ea_php_cli.pm line 87.', file=sys.stderr)
        print(hashlib.sha256((host / 'editorial').read_bytes()).hexdigest())
    elif args[:2] == ['db', 'export']:
        if os.environ.get('TEST_FAIL_BACKUP'):
            raise SystemExit(1)
        Path(args[2]).write_text('private database fixture\n')
        event('backup')
        if os.environ.get('TEST_BLOCK_BACKUP'):
            (host / 'backup-started').touch()
            deadline = time.monotonic() + 15
            while not (host / 'continue').exists() and time.monotonic() < deadline:
                time.sleep(0.02)
    elif args[:3] == ['bioco', 'verify', '--runtime']:
        event('runtime')
        if os.environ.get('TEST_BLOCK_RUNTIME'):
            (host / 'runtime-started').touch()
            deadline = time.monotonic() + 10
            while not (host / 'continue').exists() and time.monotonic() < deadline:
                time.sleep(0.02)
        if os.environ.get('TEST_EDIT_DURING_RUNTIME'):
            (host / 'editorial').write_text('later editor revision')
        if os.environ.get('TEST_TAMPER_AFTER_RUNTIME'):
            (host / 'site/wp-content/mu-plugins/bioco-core/owned.php').write_text('<?php /* unexpected */')
        if os.environ.get('TEST_FAIL_RUNTIME'):
            raise SystemExit(1)
    elif args[:2] == ['bioco', 'editor-routing-guard']:
        event('routing')
    elif args[:2] == ['cache', 'flush']:
        event('cache')
    elif args[:3] == ['bioco', 'import', '--help']:
        pass
    else:
        raise SystemExit('Unexpected WP command: ' + repr(args))
