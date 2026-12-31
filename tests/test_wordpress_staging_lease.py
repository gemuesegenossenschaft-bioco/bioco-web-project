"""Drive the canonical staging entry point against an isolated fake host.

Keep/Replace/Remove evidence: tests/README.md, Production readiness slice.
"""
import json
import hashlib
import os
from pathlib import Path
import select
import shutil
import subprocess
import sys
import time

import pytest

from test_wordpress_production_promotion import path_without, stubborn_writer
from test_wordpress_release_package import fixture as package_fixture, ci_fixture, git


ROOT = Path(__file__).resolve().parents[1]


def fixture(tmp_path):
    repo, _, env = package_fixture(tmp_path)
    scripts = repo / 'wordpress/scripts'
    for plugin in ('bioco-core', 'bioco-content', 'bioco-forms', 'bioco-docs', 'bioco-import'):
        (repo / 'wordpress/web/app/mu-plugins' / plugin / (plugin + '.php')).write_text('<?php /* plugin */\n')
    for name in ('release-wordpress-staging.sh', 'release-wordpress-staging.py',
                 'stage-wordpress-code.sh', 'wordpress_staging_lease.py', 'wordpress_installation.py',
                 'deploy-wp-code.sh', 'editorial-fingerprint.php'):
        source = ROOT / 'wordpress/scripts' / name
        if source.exists():
            shutil.copy2(source, scripts / name)
    git(repo, 'add', '.')
    git(repo, 'commit', '-qm', 'staging fixture')
    baseline = git(repo, 'rev-parse', 'HEAD')
    (repo / 'wordpress/web/app/mu-plugins/bioco-core/owned.php').write_text('<?php /* candidate */\n')
    git(repo, 'add', '.')
    git(repo, 'commit', '-qm', 'candidate')
    candidate = git(repo, 'rev-parse', 'HEAD')
    git(repo, 'update-ref', 'refs/remotes/origin/wordpress', candidate)
    git(repo, 'update-ref', 'refs/heads/wordpress', candidate)
    git(repo, 'remote', 'add', 'origin', str(repo))
    env.update(BIOCO_WP_HOST='staging.example.test', BIOCO_WP_USER='deploy',
               BIOCO_WP_CONTENT='/srv/staging/wp-content',
               BIOCO_RELEASE_URL='https://staging.bioco.ch')
    host = tmp_path / 'host'
    content = host / 'site/wp-content'
    content.mkdir(parents=True)
    (host / 'marker.json').write_text(json.dumps({'commit': baseline, 'verify': 'passed', 'smoke': 'passed'}))
    (host / 'editorial').write_text('editor-authored content\n')
    for source, target in {
        'wordpress/web/app/mu-plugins': 'mu-plugins',
        'wordpress/web/app/themes': 'themes',
        'wordpress/content-seed': 'mu-plugins/bioco-import/content-seed',
    }.items():
        shutil.copytree(repo / source, content / target, dirs_exist_ok=True)
    (content / 'mu-plugins/bioco-core/owned.php').write_text('<?php /* public owned code */\n')
    shutil.copy2(repo / 'wordpress/deploy/bioco-mu-loader.php', content / 'mu-plugins/bioco-mu-loader.php')
    (content / 'uploads').mkdir()
    (content / 'uploads/editor.txt').write_text('editor media')
    (content / 'plugins').mkdir()
    (host / 'site/wp-includes').mkdir()
    (host / 'site/wp-includes/version.php').touch()
    bins = tmp_path / 'bin'
    bins.mkdir()
    shutil.copy2(ROOT / 'tests/fixtures/staging-host.py', bins / 'host.py')
    for mode in ('ssh', 'rsync', 'wp'):
        path = bins / mode
        path.write_text('#!/bin/sh\nexec ' + sys.executable + ' "' + str(bins / 'host.py') + '" ' + mode + ' "$@"\n')
        path.chmod(0o755)
    for name, event in [('render', 'smoke'), ('web-opcache', 'web-opcache')]:
        path = bins / name
        path.write_text('#!/bin/sh\nprintf "%s\\n" ' + event + ' >> "$BIOCO_TEST_HOST/events"\n'
                        + ('printf "%s\\n" "$BIOCO_RELEASE_RENDER_URL" "$BIOCO_RELEASE_RENDER_RESOLVE" >> "$BIOCO_TEST_HOST/render-env"\n' if name == 'render' else ''))
        path.chmod(0o755)
    env.update(PATH=str(bins) + os.pathsep + env['PATH'], BIOCO_TEST_HOST=str(host),
               BIOCO_WP_CONTENT=str(content), BIOCO_RELEASE_BACKUP_DIR=str(host / 'backups'),
               BIOCO_RELEASE_RENDER_GATE=str(bins / 'render'),
               BIOCO_RELEASE_WEB_OPCACHE_COMMAND=str(bins / 'web-opcache'))
    return repo, baseline, candidate, env


def command(repo, baseline, candidate, env, *args):
    return subprocess.run([str(repo / 'wordpress/scripts/release-wordpress-staging.sh'),
                           '--commit=' + candidate, '--expected-baseline=' + baseline, *args],
                          cwd=repo, env=env, text=True, capture_output=True, timeout=30)


def wait_for(path, process):
    deadline = time.monotonic() + 15
    while not path.exists() and time.monotonic() < deadline:
        assert process.poll() is None, process.communicate()
        time.sleep(0.02)
    assert path.exists(), 'fixture did not reach the release rendezvous'


def test_canonical_staging_refuses_production_before_any_transport(tmp_path):
    repo, baseline, candidate, env = fixture(tmp_path)
    env['BIOCO_RELEASE_URL'] = 'https://bioco.ch'
    result = command(repo, baseline, candidate, env, '--apply')
    assert result.returncode != 0
    assert 'fixed staging identity' in result.stdout + result.stderr
    assert not Path(env['TEST_GATE_CALLS']).exists()


def test_dry_run_builds_verified_package_without_remote_mutations(tmp_path):
    repo, baseline, candidate, env = fixture(tmp_path)
    host = Path(env['BIOCO_TEST_HOST'])
    before = (host / 'marker.json').read_bytes()
    result = command(repo, baseline, candidate, env)
    assert result.returncode == 0, result.stdout + result.stderr
    assert 'remote-mutations=0' in result.stdout
    assert (host / 'marker.json').read_bytes() == before
    assert not (host / 'events').exists()
    assert not (host / 'lock').exists()
    assert Path(env['TEST_GATE_CALLS']).read_text().splitlines() == ['checked']


@pytest.mark.parametrize('fingerprint_warning', [False, True])
def test_apply_installs_package_and_publishes_verified_receipt(tmp_path, fingerprint_warning):
    repo, baseline, candidate, env = fixture(tmp_path)
    if fingerprint_warning:
        env['TEST_FINGERPRINT_STDERR'] = '1'
    result = command(repo, baseline, candidate, env, '--apply')
    assert result.returncode == 0, result.stdout + result.stderr
    if fingerprint_warning:
        assert 'Unsuccessful stat on filename containing newline' in result.stderr
    host = Path(env['BIOCO_TEST_HOST'])
    marker = json.loads((host / 'marker.json').read_text())
    assert marker['commit'] == candidate
    assert marker['previous'] == baseline
    assert len(marker['package_sha256']) == len(marker['validation_identity']) == 64
    assert marker['compatibility']['wordpress'] == '6.8.3'
    assert marker['compatibility']['divi'] == '5.0.0'
    assert marker['verify'] == marker['smoke'] == 'passed'
    assert (host / 'events').read_text().splitlines()[-1] == 'marker-under-lease'
    assert (host / 'site/wp-content/uploads/editor.txt').read_text() == 'editor media'
    assert (host / 'editorial').read_text() == 'editor-authored content\n'
    # Asset URLs carry the file time and a 1970 date can keep files out of OPcache.
    assert (host / 'site/wp-content/mu-plugins/bioco-core/owned.php').stat().st_mtime > time.time() - 60
    receipt = json.loads(next((repo / 'output/releases').glob('*.json')).read_text())
    assert receipt['status'] == 'success'
    assert receipt['installed_manifest']
    durable = Path(receipt['remote_receipt'])
    assert json.loads(durable.read_text())['status'] == 'success'
    assert durable.stat().st_mode & 0o077 == 0
    assert next((host / 'backups').glob('*.sql')).stat().st_mode & 0o077 == 0
    assert all(file.stat().st_mode & 0o077 == 0 for file in (repo / 'output/releases').iterdir())


def test_receipt_larger_than_linux_argument_limit_is_durable(tmp_path):
    repo, baseline, candidate, env = fixture(tmp_path)
    durable = Path(env['BIOCO_TEST_HOST']) / 'backups/large-receipt.json'
    script = """
import argparse, os, runpy, sys
sys.path.insert(0, 'wordpress/scripts')
Staging = runpy.run_path('wordpress/scripts/release-wordpress-staging.py')['Staging']
stage = Staging(argparse.Namespace(commit=sys.argv[1], expected_baseline=sys.argv[2], apply=True))
stage.evidence['large'] = 'private-receipt-' * 10000
stage.receipt_path = sys.argv[3]
stage.persist_receipt()
"""
    result = subprocess.run([sys.executable, '-c', script, candidate, baseline, str(durable)],
                            cwd=repo, env=env, text=True, capture_output=True, timeout=15)
    assert result.returncode == 0, result.stdout + result.stderr
    assert durable.stat().st_size > 128 * 1024
    receipt = json.loads(durable.read_text())
    assert receipt['large'] == 'private-receipt-' * 10000
    assert receipt['commit'] == candidate
    assert receipt['previous'] == baseline
    assert durable.stat().st_mode & 0o077 == 0


def test_lease_commands_cannot_read_or_pollute_the_control_stream(tmp_path):
    repo, _, _, env = fixture(tmp_path)
    script = """
import runpy
staging_lease = runpy.run_path('wordpress/scripts/wordpress_staging_lease.py')['staging_lease']
with staging_lease(['ssh']) as lease:
    lease.publish("printf 'command output'")
    lease.publish('test -z "$(cat)"')
"""
    result = subprocess.run([sys.executable, '-c', script], cwd=repo, env=env,
                            text=True, capture_output=True, timeout=20)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize('scenario', ['TEST_PARTIAL_SYNC', 'TEST_LOSE_LEASE', 'TEST_FAIL_RUNTIME',
                                     'TEST_EDIT_DURING_RUNTIME', 'TEST_TAMPER_AFTER_RUNTIME',
                                     'TEST_FAIL_MARKER', 'TEST_CHANGE_BASELINE'])
def test_failed_release_keeps_success_marker_and_records_installed_state(tmp_path, scenario):
    repo, baseline, candidate, env = fixture(tmp_path)
    env[scenario] = '1'
    host = Path(env['BIOCO_TEST_HOST'])
    result = command(repo, baseline, candidate, env, '--apply')
    assert result.returncode != 0, result.stdout
    assert 'marker-under-lease' not in (host / 'events').read_text() if (host / 'events').exists() else True
    marker = json.loads((host / 'marker.json').read_text())
    assert marker['commit'] == ('b' * 40 if scenario == 'TEST_CHANGE_BASELINE' else baseline)
    receipt = json.loads(next((repo / 'output/releases').glob('*.json')).read_text())
    assert receipt['status'] == 'failed'
    assert receipt['installed_manifest']
    assert receipt['error']
    if scenario != 'TEST_CHANGE_BASELINE':
        durable = json.loads(Path(receipt['remote_receipt']).read_text())
        assert durable['status'] == 'failed'
        assert durable['installed_manifest'] == receipt['installed_manifest']
    if scenario == 'TEST_CHANGE_BASELINE':
        assert 'changed while acquiring' in receipt['error']
        assert not (host / 'events').exists()
    if scenario == 'TEST_EDIT_DURING_RUNTIME':
        assert (host / 'editorial').read_text() == 'later editor revision'
    if scenario == 'TEST_PARTIAL_SYNC':
        assert receipt['installed_manifest']['mu-plugins/bioco-core/owned.php'] != hashlib.sha256(b'<?php /* public owned code */\n').hexdigest()
        retry = command(repo, baseline, candidate, {k: v for k, v in env.items() if k != scenario}, '--apply')
        assert retry.returncode != 0
        assert 'accepted baseline' in retry.stderr


@pytest.mark.parametrize('delay', [0, 1])
def test_lost_lease_also_stops_a_worker_that_ignores_sigterm(tmp_path, delay):
    repo, baseline, candidate, env = fixture(tmp_path)
    with stubborn_writer(tmp_path, delay) as (writer, assert_stopped):
        env.update(TEST_LOSE_LEASE='1', TEST_STUBBORN_WRITER=str(writer))
        result = command(repo, baseline, candidate, env, '--apply')
        assert result.returncode != 0, result.stdout
        assert 'Staging server lease was lost.' in result.stderr
        assert_stopped()


@pytest.mark.parametrize('waitid', [True, False])
@pytest.mark.parametrize('status', [0, 3])
def test_only_a_failed_command_ends_its_group_and_never_after_reaping(tmp_path, waitid, status):
    # A successful ssh may leave a shared connection (ControlPersist) behind for other sessions.
    # A reaped leader frees its PID, so a later signal could reach an unrelated group.
    # macOS offers os.waitid only since Python 3.13; its ps then reports the exit status.
    script = """
import os, sys
sys.path.insert(0, 'wordpress/scripts')
import wordpress_staging_lease as module
if sys.argv[1] == 'False':
    vars(os).pop('waitid', None)
started, popen, killpg = [], module.subprocess.Popen, os.killpg
def recorded(*args, **kwargs):
    started.append(popen(*args, **kwargs))
    return started[-1]
module.subprocess.Popen = recorded
def checked(pid, number):
    # Popen sets returncode exactly when it reaps the process.
    if next(process for process in started if process.pid == pid).returncode is not None:
        print('signal-after-reaping')
    print('signal')
    killpg(pid, number)
os.killpg = checked
command = '(: > "$1/up"; exec cat) < "$1/stop" > "$1/alive" & while [ ! -e "$1/up" ]; do sleep 0.01; done; exit $2'
try:
    module.run_guarded(['sh', '-c', command, 'sh', *sys.argv[2:]], env=dict(os.environ), cwd='.')
except RuntimeError as error:
    print(error)
"""
    # Stand-in for the macOS ps: its xstat column is the wait status that Linux keeps in /proc.
    if sys.platform == 'linux':
        (tmp_path / 'ps').write_text(f"""#!{sys.executable}
import sys
assert sys.argv[1:-1] == ['-o', 'stat=', '-o', 'xstat=', '-p']
fields = open('/proc/' + sys.argv[-1] + '/stat').read().rsplit(')', 1)[1].split()
print(fields[0], format(int(fields[-1]), 'x'))
""")
        (tmp_path / 'ps').chmod(0o755)
    # The child is observed and stopped through FIFOs, never through a PID.
    for name in ('stop', 'alive'):
        os.mkfifo(tmp_path / name)
    stop = os.open(tmp_path / 'stop', os.O_RDWR)
    alive = os.open(tmp_path / 'alive', os.O_RDONLY | os.O_NONBLOCK)
    try:
        result = subprocess.run([sys.executable, '-c', script, str(waitid), str(tmp_path), str(status)], cwd=ROOT,
                                env=os.environ | {'PATH': str(tmp_path) + os.pathsep + os.environ['PATH']},
                                text=True, capture_output=True, timeout=20)
        assert result.returncode == 0, result.stderr
        assert (tmp_path / 'up').exists()
        assert 'signal-after-reaping' not in result.stdout
        if status:
            assert 'Release command failed: sh' in result.stdout
            assert select.select([alive], [], [], 5)[0] and os.read(alive, 1) == b'', 'a child outlived the failure'
        else:
            assert result.stdout == ''
            assert not select.select([alive], [], [], 0.3)[0], 'a successful command lost its background child'
    finally:
        os.close(stop)
        os.close(alive)


def test_undecodable_sync_output_is_logged_without_failing_the_release(tmp_path):
    repo, baseline, candidate, env = fixture(tmp_path)
    result = command(repo, baseline, candidate, env | {'TEST_INVALID_STDERR': '1'}, '--apply')
    assert result.returncode == 0, result.stdout + result.stderr
    assert 'rsync: \\xff' in result.stdout
    assert json.loads((Path(env['BIOCO_TEST_HOST']) / 'marker.json').read_text())['commit'] == candidate


def test_empty_ssh_port_is_refused_before_any_transport(tmp_path):
    repo, baseline, candidate, env = fixture(tmp_path)
    result = command(repo, baseline, candidate, env | {'BIOCO_WP_SSH_PORT': ''}, '--apply')
    assert result.returncode != 0
    assert 'Unsafe release target or SSH port' in result.stderr
    assert not (Path(env['BIOCO_TEST_HOST']) / 'events').exists()


def test_competing_callers_share_one_host_lease(tmp_path):
    repo, baseline, candidate, env = fixture(tmp_path)
    host = Path(env['BIOCO_TEST_HOST'])
    argv = [str(repo / 'wordpress/scripts/release-wordpress-staging.sh'),
            '--commit=' + candidate, '--expected-baseline=' + baseline, '--apply']
    first = subprocess.Popen(argv, cwd=repo, env=env | {'TEST_BLOCK_BACKUP': '1'},
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        wait_for(host / 'backup-started', first)
        second = command(repo, baseline, candidate, env, '--apply')
        assert second.returncode != 0, second.stdout
        assert 'acquire staging server lease' in second.stderr
    finally:
        (host / 'continue').touch()
        stdout, stderr = first.communicate(timeout=20)
    assert first.returncode == 0, stdout + stderr
    assert (host / 'events').read_text().splitlines().count('sync') == 9
    assert (host / 'events').read_text().splitlines().count('marker-under-lease') == 1


def test_failed_holder_releases_lease_and_repeat_does_not_reinstall(tmp_path):
    repo, baseline, candidate, env = fixture(tmp_path)
    host = Path(env['BIOCO_TEST_HOST'])
    failed = command(repo, baseline, candidate, env | {'TEST_FAIL_BACKUP': '1'}, '--apply')
    assert failed.returncode != 0
    installed = command(repo, baseline, candidate, env, '--apply')
    assert installed.returncode == 0, installed.stdout + installed.stderr
    events = (host / 'events').read_text()
    marker = (host / 'marker.json').read_bytes()
    repeat = command(repo, baseline, candidate, env, '--apply')
    assert repeat.returncode == 0, repeat.stdout + repeat.stderr
    assert 'release-already-staged' in repeat.stdout
    assert (host / 'marker.json').read_bytes() == marker
    assert (host / 'events').read_text() == events + 'runtime\nsmoke\n'


def test_killed_coordinator_keeps_lease_until_inflight_worker_stops(tmp_path):
    repo, baseline, candidate, env = fixture(tmp_path)
    host = Path(env['BIOCO_TEST_HOST'])
    argv = [str(repo / 'wordpress/scripts/release-wordpress-staging.sh'),
            '--commit=' + candidate, '--expected-baseline=' + baseline, '--apply']
    with (tmp_path / 'orphan.log').open('w') as output:
        first = subprocess.Popen(argv, cwd=repo, env=env | {'TEST_BLOCK_BACKUP': '1'},
                                 stdout=output, stderr=output)
        try:
            wait_for(host / 'backup-started', first)
            first.kill()
            first.wait(timeout=5)
            second = command(repo, baseline, candidate, env, '--apply')
            assert second.returncode != 0, second.stdout
            assert 'acquire staging server lease' in second.stderr
        finally:
            (host / 'continue').touch()
            if first.poll() is None:
                first.kill()
                first.wait(timeout=5)


@pytest.mark.parametrize('scenario', ['valid', 'failed-run', 'altered-artifact'])
def test_canonical_staging_consumes_only_trusted_exact_ci_package(tmp_path, scenario):
    repo, baseline, candidate, env = fixture(tmp_path)
    _, _, env = ci_fixture(tmp_path, (repo, candidate, env))
    if scenario == 'failed-run':
        run = json.loads((tmp_path / 'run.json').read_text())
        run['conclusion'] = 'failure'
        (tmp_path / 'run.json').write_text(json.dumps(run))
    elif scenario == 'altered-artifact':
        (tmp_path / 'artifact.zip').write_bytes(b'changed')
    result = command(repo, baseline, candidate, env, '--package-run-id=123', '--apply')
    host = Path(env['BIOCO_TEST_HOST'])
    assert Path(env['TEST_GATE_CALLS']).read_text().splitlines() == ['checked']
    if scenario == 'valid':
        assert result.returncode == 0, result.stdout + result.stderr
        assert json.loads((host / 'marker.json').read_text())['validation'] == 'trusted-ci'
    else:
        assert result.returncode != 0
        assert not (host / 'events').exists()
        assert not (host / 'lock').exists()


@pytest.mark.parametrize('program', ['php', 'mkdir', 'tee', 'git'])
@pytest.mark.parametrize('apply', [False, True])
def test_missing_local_program_stops_before_any_staging_connection(tmp_path, program, apply):
    repo, baseline, candidate, env = fixture(tmp_path)
    _, _, env = ci_fixture(tmp_path, (repo, candidate, env))
    connected = tmp_path / 'connected'
    (tmp_path / 'bin/ssh').write_text(f'#!/bin/sh\n: > {connected}\nexit 1\n')
    result = command(repo, baseline, candidate, path_without(tmp_path, env, program),
                     '--package-run-id=123', *(['--apply'] if apply else []))
    assert result.returncode != 0, result.stdout
    assert 'Missing local programs: ' + program + '.' in result.stderr
    assert not connected.exists()


@pytest.mark.parametrize('scenario', ['stale-marker', 'different-code', 'divergent-candidate'])
def test_stale_or_divergent_release_stops_before_validation_or_install(tmp_path, scenario):
    repo, baseline, candidate, env = fixture(tmp_path)
    host = Path(env['BIOCO_TEST_HOST'])
    if scenario == 'stale-marker':
        (host / 'marker.json').write_text(json.dumps({'commit': 'c' * 40}))
    elif scenario == 'different-code':
        (host / 'site/wp-content/mu-plugins/bioco-core/owned.php').write_text('<?php /* other accepted change */')
    else:
        git(repo, 'checkout', '-q', '--orphan', 'divergent')
        git(repo, 'commit', '-qm', 'unrelated candidate')
        candidate = git(repo, 'rev-parse', 'HEAD')
        git(repo, 'update-ref', 'refs/remotes/origin/wordpress', candidate)
    result = command(repo, baseline, candidate, env, '--apply')
    assert result.returncode != 0
    assert not Path(env['TEST_GATE_CALLS']).exists()
    assert not (host / 'events').exists()


@pytest.mark.parametrize('repeat', [False, True])
def test_smoke_target_cannot_inherit_production_origin_or_resolve(tmp_path, repeat):
    repo, baseline, candidate, env = fixture(tmp_path)
    if repeat:
        result = command(repo, baseline, candidate, env, '--apply')
        assert result.returncode == 0, result.stdout + result.stderr
    env.update(BIOCO_RELEASE_RENDER_URL='https://bioco.ch',
               BIOCO_RELEASE_RENDER_RESOLVE='bioco.ch:443:192.0.2.1',
               BIOCO_STAGING_URL='https://other.example.test')
    result = command(repo, baseline, candidate, env, '--apply')
    assert result.returncode == 0, result.stdout + result.stderr
    assert (Path(env['BIOCO_TEST_HOST']) / 'render-env').read_text().splitlines()[-2:] == ['https://staging.bioco.ch', '']


@pytest.mark.parametrize('when', ['before-package', 'under-lease'])
def test_cached_integration_tip_cannot_hide_remote_branch_change(tmp_path, when):
    repo, baseline, candidate, env = fixture(tmp_path)
    if when == 'before-package':
        git(repo, 'update-ref', 'refs/heads/wordpress', baseline)
    else:
        env['TEST_MOVE_INTEGRATION'] = '1'
    result = command(repo, baseline, candidate, env, '--apply')
    assert result.returncode != 0, result.stdout
    assert 'current remote integration tip' in result.stderr
    assert not (Path(env['BIOCO_TEST_HOST']) / 'events').exists()
