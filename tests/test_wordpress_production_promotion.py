"""Isolated production promotion transport and code-only guards."""
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import time

import pytest

from test_wordpress_release_package import ci_fixture

ROOT = Path(__file__).parents[1]
SCRIPT = ROOT / 'wordpress/scripts/release-wordpress-production.py'
SOURCES = {
    'wordpress/web/app/mu-plugins/bioco-core': 'mu-plugins/bioco-core',
    'wordpress/web/app/mu-plugins/bioco-content': 'mu-plugins/bioco-content',
    'wordpress/web/app/mu-plugins/bioco-forms': 'mu-plugins/bioco-forms',
    'wordpress/web/app/mu-plugins/bioco-docs': 'mu-plugins/bioco-docs',
    'wordpress/web/app/mu-plugins/bioco-import': 'mu-plugins/bioco-import',
    'wordpress/web/app/themes/bioco': 'themes/bioco',
    'wordpress/web/app/themes/bioco-divi': 'themes/bioco-divi',
    'wordpress/deploy/bioco-mu-loader.php': 'mu-plugins/bioco-mu-loader.php',
    'wordpress/content-seed': 'mu-plugins/bioco-import/content-seed',
}


@contextmanager
def stubborn_writer(tmp_path, delay=0):
    """Yield a script that ignores SIGTERM and keeps writing, and a check that it stopped."""
    script, beats, started, stop = (tmp_path / ('stubborn-' + name) for name in ('sh', 'beats', 'started', 'stop'))
    # Bounded and stopped by a file: its PID may already belong to another process.
    script.write_text(f'trap "" TERM INT\nsleep {delay}\n: > {started}\n'
                      f'for i in $(seq 200); do [ -e {stop} ] && exit; echo beat >> {beats}; sleep 0.05; done\n')

    def assert_stopped():
        assert beats.stat().st_size > 0
        time.sleep(0.2)
        before = beats.stat().st_size
        time.sleep(0.4)
        assert beats.stat().st_size == before, 'a cancelled worker still writes'
        # Both fixtures lose the lease right after the first beat; a grace period would add 3 s.
        assert beats.stat().st_mtime - started.stat().st_mtime < 2, 'the worker kept writing after the lost lease'

    try:
        yield script, assert_stopped
    finally:
        stop.touch()


def command(args, cwd):
    return subprocess.run(args, cwd=cwd, check=True, text=True, capture_output=True).stdout.strip()


def manifest(repo, version):
    result = {}
    for source, target in SOURCES.items():
        path = repo / source
        for file in ([path] if path.is_file() else path.rglob('*')):
            if file.is_file():
                data = file.read_bytes() if version == 'candidate' else subprocess.run(
                    ['git', 'show', f'{version}:{file.relative_to(repo)}'], cwd=repo,
                    check=True, capture_output=True).stdout
                result[target + ('' if path.is_file() else '/' + file.relative_to(path).as_posix())] = hashlib.sha256(data).hexdigest()
    return result


def accept_package(tmp_path, repo, env, candidate, stage_marker):
    """Publish the CI package of the candidate and record it in the staging marker."""
    directory = tmp_path / ('ci-' + candidate[:12])
    directory.mkdir()
    # The build writes its own events; the promotion must not repeat them.
    ci_env = ci_fixture(directory, (repo, candidate, env | {'BIOCO_TEST_EVENTS': os.devnull}))[2]
    env['BIOCO_PACKAGE_GH_BIN'] = ci_env['BIOCO_PACKAGE_GH_BIN']
    receipt = json.loads((directory / 'built/receipt.json').read_text())
    stage_marker.write_text(json.dumps({'commit': candidate, 'verify': 'passed', 'smoke': 'passed',
        'package_sha256': receipt['package_sha256'], 'validation_identity': receipt['validation_identity']}))
    return directory


def fixture(tmp_path):
    repo = tmp_path / 'repo'
    repo.mkdir()
    command(['git', 'init', '-q'], repo)
    command(['git', 'config', 'user.email', 'test@example.test'], repo)
    command(['git', 'config', 'user.name', 'Test'], repo)
    (repo / '.gitignore').write_text('__pycache__/\n')
    for source in SOURCES:
        path = repo / source
        if path.suffix == '.php': path.parent.mkdir(parents=True, exist_ok=True); path.write_text('<?php baseline\n')
        else: path.mkdir(parents=True, exist_ok=True); (path / 'owned.txt').write_text('baseline\n')
    script = repo / 'wordpress/scripts/release-wordpress-production.py'
    script.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(SCRIPT, script)
    for library in [*(ROOT / 'wordpress/scripts').glob('wordpress_*.py'),
                    ROOT / 'wordpress/scripts/release-wordpress-package.py',
                    ROOT / 'wordpress/scripts/editorial-fingerprint.php']:
        shutil.copy2(library, script.parent / library.name)
    for name in ['release-wordpress-preflight.sh', 'deploy-wp-code.sh', 'flush-wordpress-web-opcache.sh']:
        path = script.parent / name
        path.write_text('#!/bin/sh\n'
            # Like the real tool: without --apply nothing is written.
            + ('case "$*" in *--apply*) ;; *) echo rollback-check >> "$BIOCO_TEST_EVENTS"; exit 0;; esac\n' if name == 'deploy-wp-code.sh' else '')
            + ('[ -z "${BIOCO_TEST_HOOK:-}" ] || "$BIOCO_TEST_HOOK" web-cache || exit 1\n' if name.startswith('flush') else '')
            + 'echo ' + name + ' >> "$BIOCO_TEST_EVENTS"\n'
            + ('if [ "${BIOCO_TEST_STUBBORN_LEADER:-0}" = 1 ]; then exec bash "$BIOCO_TEST_STUBBORN_WRITER"; fi\n'
               'if [ "${BIOCO_TEST_LOSE_LEASE:-0}" = 1 ]; then if [ -n "${BIOCO_TEST_STUBBORN_WRITER:-}" ]; then bash "$BIOCO_TEST_STUBBORN_WRITER" & while [ ! -s "${BIOCO_TEST_STUBBORN_WRITER%sh}beats" ] && kill -0 $!; do sleep 0.02; done; fi; : > "$BIOCO_TEST_EVENTS.sync-started"; sleep 5; echo sync-finished >> "$BIOCO_TEST_EVENTS"; fi\n'
               'if [ "${BIOCO_TEST_INVALID_STDERR:-0}" = 1 ]; then printf "rsync: \\377\\n"; printf "rsync: \\377\\n" >&2; fi\n'
               'echo "rollback=${BIOCO_RELEASE_ROLLBACK:-0}" >> "$BIOCO_TEST_EVENTS"\n'
               'if [ "${BIOCO_RELEASE_ROLLBACK:-0}" = 1 ]; then cp "$BIOCO_TEST_BASELINE" "$BIOCO_TEST_PROD_MANIFEST"; else cp "$BIOCO_TEST_CANDIDATE" "$BIOCO_TEST_PROD_MANIFEST"; fi\n' if name == 'deploy-wp-code.sh' else '')
            + ('for gate in pytest forms-browser required-tests hardcoded-content seed-plan php-lint divi-design-system-contract; do\n'
               '  echo "gate=$gate status=passed"\ndone\n' if name == 'release-wordpress-preflight.sh' else ''))
        path.chmod(0o755)
    (script.parent / 'build-divi-design-system.py').write_text('')
    smoke = repo / 'tests/wordpress-staging-render-gate.sh'
    smoke.parent.mkdir(parents=True)
    smoke.write_text('#!/bin/sh\n[ -z "${BIOCO_TEST_HOOK:-}" ] || "$BIOCO_TEST_HOOK" smoke || exit 1\necho smoke >> "$BIOCO_TEST_EVENTS"\n')
    smoke.chmod(0o755)
    command(['git', 'add', '.'], repo)
    command(['git', 'commit', '-qm', 'baseline'], repo)
    baseline = command(['git', 'rev-parse', 'HEAD'], repo)
    (repo / 'wordpress/web/app/mu-plugins/bioco-core/owned.txt').write_text('candidate\n')
    command(['git', 'add', '.'], repo)
    command(['git', 'commit', '-qm', 'candidate'], repo)
    candidate = command(['git', 'rev-parse', 'HEAD'], repo)
    command(['git', 'update-ref', 'refs/remotes/origin/wordpress', candidate], repo)
    baseline_manifest = manifest(repo, baseline)
    candidate_manifest = manifest(repo, 'candidate')
    prod_manifest_file = tmp_path / 'prod-manifest.json'
    prod_manifest_file.write_text(json.dumps(baseline_manifest))
    stage_manifest_file = tmp_path / 'stage-manifest.json'
    stage_manifest_file.write_text(json.dumps(candidate_manifest))
    candidate_file = tmp_path / 'candidate-manifest.json'
    candidate_file.write_text(json.dumps(candidate_manifest))
    baseline_file = tmp_path / 'baseline-manifest.json'
    baseline_file.write_text(json.dumps(baseline_manifest))
    prod_marker = tmp_path / 'prod-marker.json'
    prod_marker.write_text(json.dumps({'commit': baseline}))
    stage_marker = tmp_path / 'stage-marker.json'
    review = tmp_path / 'review.json'
    review.write_text(json.dumps({'commit': candidate, 'accepted_baseline': baseline,
        'coderabbit_agreed': True, 'blocking_findings': [], 'review_pr': 258,
        'review_url': 'https://github.com/gemuesegenossenschaft-bioco/bioco-web-project/pull/258#issuecomment-123'}))
    review.chmod(0o600)
    ssh = tmp_path / 'ssh'
    ssh.write_text('''#!/usr/bin/env python3
import json,os,select,subprocess,sys,shlex
from pathlib import Path
args=sys.argv[1:]; target=next(arg for arg in args if '@' in arg); cmd=args[-1]
events=Path(os.environ['BIOCO_TEST_EVENTS'])
leased=os.getenv('BIOCO_TEST_UNDER_LEASE')=='1'
with events.open('a') as file:file.write(('stage:' if 'stage.test' in target else 'lease:' if leased else 'prod:')+cmd+'\\n')
if 'flock -n' in cmd:
 print('READY',flush=True)
 while True:
  if Path(str(events)+'.sync-started').exists():sys.exit(1)
  if not select.select([sys.stdin],[],[],0.05)[0]:continue
  line=sys.stdin.readline()
  if not line:sys.exit(0)
  # Like the real holder: run the command inside the locked session.
  done=subprocess.run([sys.executable,__file__,target,line.rstrip('\\n')],env=os.environ|{'BIOCO_TEST_UNDER_LEASE':'1'},stdin=subprocess.DEVNULL,stdout=sys.stderr)
  print('DONE',done.returncode,flush=True)
if 'wp option get siteurl' in cmd:
 url='https://staging.bioco.ch' if 'stage.test' in target else 'https://bioco.ch'
 if os.getenv('BIOCO_TEST_WRONG_IDENTITY')=='1' and 'prod.test' in target:url='https://staging.bioco.ch'
 print(url+'\\n'+url)
elif 'wp option get bioco_release_marker' in cmd:
 marker=Path(os.environ['BIOCO_TEST_STAGE_MARKER' if 'stage.test' in target else 'BIOCO_TEST_PROD_MARKER'])
 if marker.exists():print(marker.read_text())
 elif 'option list' in cmd:print('absent')
 else:sys.exit(1)
elif cmd.endswith('! -type f ! -type d -print'):
 link=os.getenv('BIOCO_TEST_SYMLINK','')
 if link and link in target:print('themes/bioco/linked.php')
elif 'sha256sum' in cmd:
 data=json.loads(Path(os.environ['BIOCO_TEST_STAGE_MANIFEST' if 'stage.test' in target else 'BIOCO_TEST_PROD_MANIFEST']).read_text())
 for name,sha in sorted(data.items()):print(sha+'  '+name)
elif 'wp eval ' in cmd:print('a'*64)
elif 'wp option update bioco_release_marker' in cmd:
 if os.getenv('BIOCO_TEST_FAIL_MARKER')=='1':sys.exit(1)
 words=shlex.split(cmd)
 data=json.loads(words[words.index('bioco_release_marker')+1])
 Path(os.environ['BIOCO_TEST_PROD_MARKER']).write_text(json.dumps(data))
elif 'wp db export' in cmd and os.getenv('BIOCO_TEST_FAIL_BACKUP')=='1':print('private-remote-output');print('private-remote-output',file=sys.stderr);sys.exit(1)
elif 'wp db export' in cmd or 'wp cache flush' in cmd or 'wp bioco verify --runtime' in cmd:pass
else:print('unexpected ssh command: '+cmd,file=sys.stderr);sys.exit(1)
''')
    ssh.chmod(0o755)
    gh = tmp_path / 'gh'
    gh.write_text('#!/usr/bin/env python3\nimport json,os,sys\nif sys.argv[1]=="api":print(json.dumps({"user":{"login":os.getenv("BIOCO_TEST_REVIEW_AUTHOR","coderabbitai[bot]")}}))\nelse:print(json.dumps({"state":"MERGED","baseRefName":"wordpress","mergeCommit":{"oid":os.environ["BIOCO_TEST_CANDIDATE_SHA"]},"statusCheckRollup":[{"__typename":"CheckRun","name":n,"conclusion":"FAILURE" if os.getenv("BIOCO_TEST_BAD_CHECK")==n else "SUCCESS"} for n in ["WordPress tests","WordPress PHP and shell lint","WordPress generation and conformance","WordPress documentation"]]}))\n')
    gh.chmod(0o755)
    events = tmp_path / 'events'
    env = {k:v for k,v in os.environ.items() if not k.startswith('BIOCO_')}
    env.update(BIOCO_PROD_HOST='prod.test', BIOCO_PROD_USER='deploy', BIOCO_PROD_CONTENT='/srv/prod/wp-content',
        BIOCO_PROD_BACKUP_DIR='/srv/private/backups',
        BIOCO_STAGE_HOST='stage.test', BIOCO_STAGE_USER='deploy', BIOCO_STAGE_CONTENT='/srv/stage/wp-content',
        BIOCO_PRODUCTION_SSH_BIN=str(ssh), BIOCO_PRODUCTION_GH_BIN=str(gh), BIOCO_TEST_EVENTS=str(events),
        BIOCO_TEST_PROD_MANIFEST=str(prod_manifest_file), BIOCO_TEST_STAGE_MANIFEST=str(stage_manifest_file),
        BIOCO_TEST_CANDIDATE=str(candidate_file), BIOCO_TEST_PROD_MARKER=str(prod_marker),
        BIOCO_TEST_STAGE_MARKER=str(stage_marker), BIOCO_TEST_CANDIDATE_SHA=candidate)
    env['BIOCO_TEST_BASELINE'] = str(baseline_file)
    accept_package(tmp_path, repo, env, candidate, stage_marker)
    return script, env, candidate, baseline, review, events, prod_marker


def promote(script, env, candidate, baseline, review, apply=False, rollback=False, bootstrap=False, run='123'):
    return subprocess.run([str(script), '--commit='+candidate, '--expected-baseline='+baseline,
        '--review-evidence='+str(review), *(['--apply'] if apply else []),
        *(['--rollback'] if rollback else ['--package-run-id=' + run] if run else []), *(['--bootstrap-baseline'] if bootstrap else [])], env=env,
        text=True, capture_output=True)


def test_dry_run_reads_identity_receipts_and_manifests_without_remote_write(tmp_path):
    script, env, candidate, baseline, review, events, marker = fixture(tmp_path)
    result = promote(script, env, candidate, baseline, review)
    assert result.returncode == 0, result.stderr
    assert 'release-dry-run-complete remote-mutations=0' in result.stdout
    assert json.loads(marker.read_text()) == {'commit': baseline}
    assert not any(word in events.read_text() for word in ['flock -n', 'wp db export', 'wp option update', 'wp cache flush'])


def test_apply_keeps_lease_through_backup_sync_verify_and_marker(tmp_path):
    script, env, candidate, baseline, review, events, marker = fixture(tmp_path)
    result = promote(script, env, candidate, baseline, review, apply=True)
    assert result.returncode == 0, result.stderr + result.stdout
    text = events.read_text()
    assert text.index('flock -n') < text.index('wp db export') < text.index('deploy-wp-code.sh') < text.index('wp bioco verify --runtime') < text.index('wp option update bioco_release_marker')
    assert json.loads(marker.read_text())['commit'] == candidate
    assert 'wp bioco import' not in text and 'editor-routing-guard' not in text


def test_code_only_rollback_restores_baseline_without_database_restore(tmp_path):
    script, env, candidate, baseline, review, events, marker = fixture(tmp_path)
    assert promote(script, env, candidate, baseline, review, apply=True).returncode == 0
    before = events.read_text()
    result = promote(script, env, candidate, baseline, review, apply=True, rollback=True)
    assert result.returncode == 0, result.stderr + result.stdout
    assert json.loads(marker.read_text())['commit'] == baseline
    assert json.loads(Path(env['BIOCO_TEST_PROD_MANIFEST']).read_text()) == json.loads(Path(env['BIOCO_TEST_BASELINE']).read_text())
    rollback_events = events.read_text()[len(before):]
    assert 'flock -n' in rollback_events and 'deploy-wp-code.sh' in rollback_events
    assert 'rollback=1' in rollback_events and 'rollback=0' not in rollback_events
    assert 'wp db export' not in rollback_events and 'wp db import' not in rollback_events


def test_rollback_at_accepted_baseline_only_repeats_the_checks(tmp_path):
    script, env, candidate, baseline, review, events, marker = fixture(tmp_path)
    before = marker.read_text()
    result = promote(script, env, candidate, baseline, review, apply=True, rollback=True)
    assert result.returncode == 0, result.stderr + result.stdout
    assert 'rollback-already-baseline checks=passed' in result.stdout
    assert marker.read_text() == before
    # The checks that an earlier rollback may have missed, under the lease.
    text = events.read_text()
    assert text.index('flock -n') < text.index('wp cache flush') < text.index('flush-wordpress-web-opcache.sh') \
        < text.index('wp bioco verify --runtime') < text.index('smoke')
    assert 'wp option update' not in events.read_text()
    assert 'deploy-wp-code.sh' not in events.read_text()


def test_first_unmarked_promotion_requires_explicit_bootstrap_and_exact_baseline(tmp_path):
    script, env, candidate, baseline, review, events, marker = fixture(tmp_path)
    marker.unlink()
    assert promote(script, env, candidate, baseline, review).returncode != 0
    review.write_text(json.dumps(json.loads(review.read_text()) | {'bootstrap_baseline': True}))
    assert promote(script, env, candidate, baseline, review).returncode != 0
    result = promote(script, env, candidate, baseline, review, bootstrap=True)
    assert result.returncode == 0, result.stderr
    assert 'remote-mutations=0' in result.stdout


@pytest.mark.parametrize('change', ['identity', 'review', 'staging', 'manifest', 'check', 'docs-check', 'author'])
def test_conflicts_stop_before_production_lease_or_backup(tmp_path, change):
    script, env, candidate, baseline, review, events, marker = fixture(tmp_path)
    if change == 'identity': env['BIOCO_TEST_WRONG_IDENTITY'] = '1'
    if change == 'review': review.write_text(review.read_text().replace('"blocking_findings": []', '"blocking_findings": ["open"]'))
    if change == 'staging': Path(env['BIOCO_TEST_STAGE_MARKER']).write_text(json.dumps({'commit':baseline,'verify':'passed','smoke':'passed'}))
    if change == 'manifest': Path(env['BIOCO_TEST_PROD_MANIFEST']).write_text('{}')
    if change == 'check': env['BIOCO_TEST_BAD_CHECK'] = 'WordPress tests'
    if change == 'docs-check': env['BIOCO_TEST_BAD_CHECK'] = 'WordPress documentation'
    if change == 'author': env['BIOCO_TEST_REVIEW_AUTHOR'] = 'other-user'
    result = promote(script, env, candidate, baseline, review, apply=True)
    assert result.returncode != 0
    assert json.loads(marker.read_text()) == {'commit': baseline}
    if events.exists(): assert 'flock -n' not in events.read_text() and 'wp db export' not in events.read_text()


def prepared(tmp_path, rollback):
    values = fixture(tmp_path)
    script, env, candidate, baseline, review, events, marker = values
    if rollback:
        assert promote(script, env, candidate, baseline, review, apply=True).returncode == 0
        events.unlink()
    return values


@pytest.mark.parametrize('host, rollback', [('prod.test', False), ('prod.test', True), ('stage.test', False)])
def test_symlink_in_installed_code_stops_before_production_lease(tmp_path, host, rollback):
    script, env, candidate, baseline, review, events, marker = prepared(tmp_path, rollback)
    before = marker.read_text()
    env['BIOCO_TEST_SYMLINK'] = host
    result = promote(script, env, candidate, baseline, review, apply=True, rollback=rollback)
    assert result.returncode == 1, result.stdout
    assert 'Symlink or special file in installed owned code' in result.stderr
    assert 'flock -n' not in events.read_text() and 'deploy-wp-code.sh' not in events.read_text()
    assert marker.read_text() == before


@pytest.mark.parametrize('rollback', [False, True])
def test_lost_lease_cancels_running_step_and_keeps_marker(tmp_path, rollback):
    script, env, candidate, baseline, review, events, marker = prepared(tmp_path, rollback)
    before = marker.read_text()
    env['BIOCO_TEST_LOSE_LEASE'] = '1'
    result = promote(script, env, candidate, baseline, review, apply=True, rollback=rollback)
    assert result.returncode == 1, result.stdout
    assert 'Production server lease was lost.' in result.stderr
    text = events.read_text()
    assert 'deploy-wp-code.sh' in text and 'sync-finished' not in text
    assert 'wp cache flush' not in text and 'wp option update' not in text
    assert marker.read_text() == before


@pytest.mark.parametrize('delay', [0, 1])
def test_lost_lease_also_stops_a_worker_that_ignores_sigterm(tmp_path, delay):
    script, env, candidate, baseline, review, events, marker = fixture(tmp_path)
    with stubborn_writer(tmp_path, delay) as (writer, assert_stopped):
        env.update(BIOCO_TEST_LOSE_LEASE='1', BIOCO_TEST_STUBBORN_WRITER=str(writer))
        result = promote(script, env, candidate, baseline, review, apply=True)
        assert result.returncode == 1, result.stdout
        assert 'Production server lease was lost.' in result.stderr
        assert_stopped()


def test_lease_lost_during_the_grace_period_ends_the_worker_at_once(tmp_path):
    script, env, candidate, baseline, review, events, marker = fixture(tmp_path)
    before = marker.read_text()
    beats, lose_lease = tmp_path / 'stubborn-beats', Path(str(events) + '.sync-started')
    with stubborn_writer(tmp_path) as (writer, _):
        env.update(BIOCO_TEST_STUBBORN_LEADER='1', BIOCO_TEST_STUBBORN_WRITER=str(writer))
        process = subprocess.Popen(
            [str(script), '--commit=' + candidate, '--expected-baseline=' + baseline,
             '--review-evidence=' + str(review), '--package-run-id=123', '--apply'], env=env, stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE, text=True,
            # A shell that runs the tests in the background ignores SIGINT for its children.
            preexec_fn=lambda: signal.signal(signal.SIGINT, signal.default_int_handler))
        try:
            deadline = time.monotonic() + 20
            while not beats.exists() and time.monotonic() < deadline:
                time.sleep(0.02)
            process.send_signal(signal.SIGINT)
            time.sleep(0.5)
            assert process.poll() is None, 'the worker got no grace period while the lease was held'
            lose_lease.touch()
            stderr = process.communicate(timeout=20)[1]
        finally:
            process.kill()
            process.wait()
        assert process.returncode == 1 and 'Interrupted by SIGINT.' in stderr
        assert beats.stat().st_mtime - lose_lease.stat().st_mtime < 1
        assert marker.read_text() == before


@pytest.mark.parametrize('rollback', [False, True])
def test_undecodable_sync_output_is_logged_without_failing_the_release(tmp_path, rollback):
    script, env, candidate, baseline, review, events, marker = prepared(tmp_path, rollback)
    env['BIOCO_TEST_INVALID_STDERR'] = '1'
    result = promote(script, env, candidate, baseline, review, apply=True, rollback=rollback)
    assert result.returncode == 0, result.stderr + result.stdout
    assert 'rsync: \\xff' in result.stdout and 'rsync: \\xff' in result.stderr
    assert json.loads(marker.read_text())['commit'] == (baseline if rollback else candidate)


def test_empty_production_ssh_port_means_the_default(tmp_path):
    script, env, candidate, baseline, review, events, marker = fixture(tmp_path)
    env.update(BIOCO_PROD_SSH_PORT='', BIOCO_STAGE_SSH_PORT='')
    result = promote(script, env, candidate, baseline, review)
    assert result.returncode == 0, result.stderr


CORE = 'wordpress/web/app/mu-plugins/bioco-core/'
# Files in an accepted baseline that deploy-wp-code.sh never copies.
UNSYNCED = ('debug.log', '.DS_Store', '.env', '.env.example', 'old.log/kept.txt',
            '.env.d/kept.txt', 'node_modules/kept.js')


def real_sync_fixture(tmp_path):
    """Production and staging as real directories, installed by the real deploy script and rsync."""
    script, env, *_, review, _, _ = fixture(tmp_path)
    repo = script.parents[2]
    shutil.copy2(ROOT / 'wordpress/scripts/deploy-wp-code.sh', script.parent / 'deploy-wp-code.sh')
    for plugin in ('core', 'content', 'forms', 'docs', 'import'):
        (repo / f'wordpress/web/app/mu-plugins/bioco-{plugin}/bioco-{plugin}.php').write_text('<?php\n')
    # Copied by the sync, although new releases may not contain it.
    (repo / CORE / 'accepted.sql').write_text('$Format:%H$\n')
    (repo / CORE / 'tool.sh').write_text('#!/bin/sh\n')
    (repo / CORE / 'tool.sh').chmod(0o755)
    # These attributes change only git archive, neither the checkout nor the blobs.
    (repo / CORE / '.gitattributes').write_text('owned.txt export-ignore\naccepted.sql export-subst\n')
    for name in UNSYNCED:
        path = repo / CORE / name
        path.parent.mkdir(exist_ok=True)
        path.write_text('not deployed\n')
    command(['git', 'add', '-f', '.'], repo)
    command(['git', 'commit', '-qm', 'accepted baseline'], repo)
    baseline = command(['git', 'rev-parse', 'HEAD'], repo)
    bins = tmp_path / 'bin'
    bins.mkdir()
    shutil.copy2(ROOT / 'tests/fixtures/staging-host.py', bins / 'host.py')
    (bins / 'wp').write_text(f'#!/bin/sh\nexec {sys.executable} {bins}/host.py wp "$@"\n')
    # Select the installation by target host; rsync runs its real server side.
    (bins / 'ssh').write_text(f'''#!/bin/sh
case "$*" in
 *prod.test*) export BIOCO_TEST_HOST={tmp_path}/prod TEST_SITE_URL=https://bioco.ch;;
 *stage.test*) export BIOCO_TEST_HOST={tmp_path}/stage TEST_SITE_URL=https://staging.bioco.ch;;
 *) exit 9;;
esac
for last; do :; done
# Another process changes the checkout after every check, just before the sync.
case "$last" in *'wp db export'*) [ -z "${{TEST_EDIT_CHECKOUT:-}}" ] || echo changed > "$TEST_EDIT_CHECKOUT";; esac
while [ "${{1%.test}}" = "$1" ]; do shift; done; shift
if [ "$1" = rsync ]; then exec "$@"; fi
exec {sys.executable} {bins}/host.py ssh "$last"
''')
    for name in ('wp', 'ssh'):
        (bins / name).chmod(0o755)
    env.update(PATH=str(bins) + os.pathsep + env['PATH'], BIOCO_PRODUCTION_SSH_BIN=str(bins / 'ssh'),
               BIOCO_PROD_BACKUP_DIR=str(tmp_path / 'backups'))
    for site in ('prod', 'stage'):
        content = tmp_path / site / 'site/wp-content'
        for name in ('uploads', 'plugins', '../wp-includes'):
            (content / name).mkdir(parents=True, exist_ok=True)
        (content / '../wp-includes/version.php').touch()
        (tmp_path / site / 'editorial').write_text('content\n')
        env[f'BIOCO_{site.upper()}_CONTENT'] = str(content)

    def install(site, commit):
        command(['git', 'checkout', '-q', commit], repo)
        subprocess.run(['bash', str(script.parent / 'deploy-wp-code.sh'), f'--host={site}.test', '--user=deploy',
                        '--wp-content=' + env[f'BIOCO_{site.upper()}_CONTENT'], '--apply'],
                       env=env, check=True, capture_output=True, text=True)

    install('prod', baseline)
    (tmp_path / 'prod/marker.json').write_text(json.dumps({'commit': baseline}))
    command(['git', 'rm', '-q', *(CORE + name for name in (*UNSYNCED, 'accepted.sql', 'tool.sh'))], repo)
    (repo / CORE / 'owned.txt').write_text('next candidate\n')
    (repo / 'wordpress/web/app/themes/bioco/owned.txt').write_text('next candidate\n')
    command(['git', 'commit', '-qam', 'candidate'], repo)
    candidate = command(['git', 'rev-parse', 'HEAD'], repo)
    command(['git', 'update-ref', 'refs/remotes/origin/wordpress', candidate], repo)
    install('stage', candidate)
    accept_package(tmp_path, repo, env, candidate, tmp_path / 'stage/marker.json')
    env['BIOCO_TEST_CANDIDATE_SHA'] = candidate
    review.write_text(json.dumps(json.loads(review.read_text()) | {'commit': candidate, 'accepted_baseline': baseline}))
    return script, env, candidate, baseline, review


def installed_files(tmp_path):
    root = tmp_path / 'prod/site/wp-content'
    return {path.relative_to(root).as_posix(): path.read_bytes() for path in root.rglob('*') if path.is_file()}


def test_rollback_restores_the_exact_blobs_of_an_accepted_baseline(tmp_path):
    values = real_sync_fixture(tmp_path)
    accepted = installed_files(tmp_path)
    assert 'mu-plugins/bioco-core/accepted.sql' in accepted
    assert not any('mu-plugins/bioco-core/' + name in accepted for name in UNSYNCED)
    result = promote(*values, apply=True)
    assert result.returncode == 0, result.stderr + result.stdout
    assert 'mu-plugins/bioco-core/accepted.sql' not in installed_files(tmp_path)
    result = promote(*values, apply=True, rollback=True)
    assert result.returncode == 0, result.stderr + result.stdout
    assert installed_files(tmp_path) == accepted
    core = Path(values[1]['BIOCO_PROD_CONTENT']) / 'mu-plugins/bioco-core'
    assert core.joinpath('tool.sh').stat().st_mode & 0o777 == 0o755
    assert core.joinpath('owned.txt').stat().st_mode & 0o777 == 0o644
    marker = json.loads((tmp_path / 'prod/marker.json').read_text())
    assert marker['commit'] == values[3]


def test_promotion_installs_the_package_accepted_on_staging(tmp_path):
    values = real_sync_fixture(tmp_path)
    script, env, candidate, baseline, _ = values
    owned = script.parents[2] / CORE / 'owned.txt'
    env['TEST_EDIT_CHECKOUT'] = str(owned)
    started = datetime.now(timezone.utc).replace(microsecond=0)
    result = promote(*values, apply=True)
    assert result.returncode == 0, result.stderr + result.stdout
    assert owned.read_text() == 'changed\n'
    installed = Path(env['BIOCO_PROD_CONTENT']) / 'mu-plugins/bioco-core/owned.txt'
    assert installed.read_text() == 'next candidate\n'
    # Asset URLs carry the file time and a 1970 date can keep files out of OPcache.
    assert installed.stat().st_mtime >= started.timestamp()
    marker = json.loads((tmp_path / 'prod/marker.json').read_text())
    staged = json.loads((tmp_path / 'stage/marker.json').read_text())
    assert marker['commit'] == candidate and marker['previous'] == baseline
    assert marker['package_sha256'] == staged['package_sha256']
    assert marker['validation_identity'] == staged['validation_identity']
    stamp = datetime.strptime(marker['timestamp'], '%Y%m%dT%H%M%SZ').replace(tzinfo=timezone.utc)
    assert started <= stamp <= datetime.now(timezone.utc)
    assert marker['timestamp'] in marker['backup']


@pytest.mark.parametrize('apply', [False, True])
@pytest.mark.parametrize('change, message', [
    ('different', 'Staging did not accept this package.'),
    ('unrecorded', 'Staging did not accept this package.'),
    ('altered', 'Downloaded artifact differs'),
    ('expired', 'Artifact is expired'),
    ('absent', 'Expected one package artifact'),
    ('other-run', 'actions/runs/124'),
    ('no-run-id', '--package-run-id'),
])
def test_promotion_without_the_staged_package_stops_before_any_write(tmp_path, apply, change, message):
    script, env, candidate, baseline, review, events, marker = fixture(tmp_path)
    before = marker.read_text()
    ci = Path(env['BIOCO_PACKAGE_GH_BIN']).parent
    artifacts = json.loads((ci / 'artifacts.json').read_text())
    stage_marker = Path(env['BIOCO_TEST_STAGE_MARKER'])
    staged = json.loads(stage_marker.read_text())
    if change == 'different': staged['package_sha256'] = 'f' * 64
    if change == 'unrecorded': del staged['package_sha256']
    if change == 'altered': (ci / 'artifact.zip').write_bytes(b'changed')
    if change == 'expired': artifacts['artifacts'][0]['expired'] = True
    if change == 'absent': artifacts['artifacts'] = []
    (ci / 'artifacts.json').write_text(json.dumps(artifacts))
    stage_marker.write_text(json.dumps(staged))
    run = {'other-run': '124', 'no-run-id': None}.get(change, '123')
    result = promote(script, env, candidate, baseline, review, apply=apply, run=run)
    assert result.returncode == 1, result.stdout
    assert message in result.stderr
    text = events.read_text() if events.exists() else ''
    assert not any(word in text for word in ['flock -n', 'wp db export', 'deploy-wp-code.sh', 'wp option update'])
    assert marker.read_text() == before


def path_without(tmp_path, env, program):
    """Offer every program of the current PATH except one."""
    bins = tmp_path / ('without-' + program)
    bins.mkdir()
    for directory in env['PATH'].split(os.pathsep):
        for file in Path(directory).glob('*'):
            if file.name != program and not os.path.lexists(bins / file.name):
                (bins / file.name).symlink_to(file)
    return env | {'PATH': str(bins)}


@pytest.mark.parametrize('program', ['php', 'curl', 'rsync', 'mktemp', 'mkdir', 'tee', 'git'])
@pytest.mark.parametrize('apply, rollback', [(False, False), (True, False), (False, True), (True, True)])
def test_missing_local_program_stops_before_the_production_lease(tmp_path, program, apply, rollback):
    script, env, candidate, baseline, review, events, marker = prepared(tmp_path, rollback)
    before = marker.read_text()
    result = promote(script, path_without(tmp_path, env, program), candidate, baseline, review,
                     apply=apply, rollback=rollback)
    assert result.returncode == 1, result.stdout
    assert 'Missing local programs: ' + program + '.' in result.stderr
    assert not events.exists()
    assert marker.read_text() == before


def test_promotion_reuses_the_package_checks_instead_of_running_them_again(tmp_path):
    script, env, candidate, baseline, review, events, marker = fixture(tmp_path)
    result = promote(script, env, candidate, baseline, review, apply=True)
    assert result.returncode == 0, result.stderr + result.stdout
    assert 'release-wordpress-preflight.sh' not in events.read_text()


def test_rollback_needs_no_package_and_accepts_its_id_only_for_promotion(tmp_path):
    script, env, candidate, baseline, review, events, marker = prepared(tmp_path, rollback=True)
    assert json.loads(marker.read_text())['package_sha256']
    Path(env['BIOCO_PACKAGE_GH_BIN']).unlink()
    refused = subprocess.run([str(script), '--commit=' + candidate, '--expected-baseline=' + baseline,
                              '--review-evidence=' + str(review), '--package-run-id=123', '--rollback', '--apply'],
                             env=env, text=True, capture_output=True)
    assert refused.returncode == 1 and '--package-run-id' in refused.stderr
    assert not events.exists()
    result = promote(script, env, candidate, baseline, review, apply=True, rollback=True)
    assert result.returncode == 0, result.stderr + result.stdout
    restored = json.loads(marker.read_text())
    assert restored['commit'] == baseline and restored['timestamp']
    # Nothing was installed from a package, so the marker must not name one.
    assert 'package_sha256' not in restored and 'validation_identity' not in restored


def test_ignore_rules_that_change_the_sync_stop_before_production_lease(tmp_path):
    script, env, _, baseline, review = real_sync_fixture(tmp_path)
    repo = script.parents[2]
    accepted = installed_files(tmp_path)
    (repo / CORE / '.gitignore').write_text('owned.txt\n')
    command(['git', 'add', '-f', '.'], repo)
    command(['git', 'commit', '-qm', 'ignore rules'], repo)
    candidate = command(['git', 'rev-parse', 'HEAD'], repo)
    command(['git', 'update-ref', 'refs/remotes/origin/wordpress', candidate], repo)
    result = promote(script, env, candidate, baseline, review, apply=True)
    assert result.returncode == 1, result.stdout
    assert '.gitignore in owned source would change what the sync copies' in result.stderr
    assert not (tmp_path / 'prod/lock').exists()
    assert installed_files(tmp_path) == accepted


@pytest.mark.parametrize('rollback', [False, True])
def test_marker_is_published_through_the_locked_session(tmp_path, rollback):
    script, env, candidate, baseline, review, events, marker = prepared(tmp_path, rollback)
    before = marker.read_text()
    failed = promote(script, env | {'BIOCO_TEST_FAIL_MARKER': '1'}, candidate, baseline, review,
                     apply=True, rollback=rollback)
    assert failed.returncode == 1, failed.stdout
    assert 'under production lease failed' in failed.stderr
    assert marker.read_text() == before
    # The failed attempt left code installed; restore it to repeat the same request.
    source = 'BIOCO_TEST_CANDIDATE' if rollback else 'BIOCO_TEST_BASELINE'
    shutil.copy2(env[source], env['BIOCO_TEST_PROD_MANIFEST'])
    result = promote(script, env, candidate, baseline, review, apply=True, rollback=rollback)
    assert result.returncode == 0, result.stderr + result.stdout
    updates = [line for line in events.read_text().splitlines() if 'wp option update' in line]
    # A failed promotion also tries to record its automatic rollback.
    assert len(updates) == (2 if rollback else 3) and all(line.startswith('lease:') for line in updates)
    assert json.loads(marker.read_text())['commit'] == (baseline if rollback else candidate)


def test_failed_remote_step_names_itself_without_its_output_or_target(tmp_path):
    script, env, candidate, baseline, review, events, marker = fixture(tmp_path)
    env['BIOCO_TEST_FAIL_BACKUP'] = '1'
    result = promote(script, env, candidate, baseline, review, apply=True)
    assert result.returncode == 1, result.stdout
    assert 'Remote step failed: database backup' in result.stderr
    assert 'private-remote-output' not in result.stdout + result.stderr
    assert 'prod.test' not in result.stdout + result.stderr
    assert 'deploy-wp-code.sh' not in events.read_text()


@pytest.mark.parametrize('missing', ['BIOCO_PROD_', 'BIOCO_STAGE_'])
def test_missing_credentials_never_fall_back_to_another_target(tmp_path, missing):
    script, env, candidate, baseline, review, events, marker = fixture(tmp_path)
    for key in ('HOST', 'USER', 'CONTENT'):
        env['BIOCO_WP_' + key] = env.pop(missing + key)
    result = promote(script, env, candidate, baseline, review, apply=True)
    assert result.returncode == 1, result.stdout
    assert missing + '*' in result.stderr
    assert not events.exists()


@pytest.mark.parametrize('flag', ['--skip-worktree', '--assume-unchanged'])
def test_checkout_change_hidden_from_git_status_is_never_deployed(tmp_path, flag):
    script, env, candidate, baseline, review, events, marker = fixture(tmp_path)
    repo = script.parents[2]
    owned = 'wordpress/web/app/mu-plugins/bioco-core/owned.txt'
    command(['git', 'update-index', flag, owned], repo)
    (repo / owned).write_text('hidden change\n')
    assert command(['git', 'status', '--porcelain'], repo) == ''
    result = promote(script, env, candidate, baseline, review, apply=True)
    assert result.returncode == 1, result.stdout
    assert 'index flags that can hide' in result.stderr
    assert not events.exists()


@pytest.mark.parametrize('stored', [None, '{"note": "no commit"}'])
def test_bootstrap_rollback_accepts_a_marker_without_commit(tmp_path, stored):
    script, env, candidate, baseline, review, events, marker = fixture(tmp_path)
    if stored: marker.write_text(stored)
    else: marker.unlink()
    review.write_text(json.dumps(json.loads(review.read_text()) | {'bootstrap_baseline': True}))
    refused = promote(script, env, candidate, baseline, review, apply=True, rollback=True)
    assert refused.returncode == 1 and (marker.read_text() == stored if stored else not marker.exists())
    result = promote(script, env, candidate, baseline, review, apply=True, rollback=True, bootstrap=True)
    assert result.returncode == 0, result.stderr + result.stdout
    assert json.loads(marker.read_text())['commit'] == baseline


def test_workflow_has_fixed_profile_separate_secrets_and_no_caller_url():
    workflow = (ROOT / '.github/workflows/deploy-wordpress-production.yml').read_text()
    assert 'environment: production' in workflow
    assert 'BIOCO_PROD_HOST: ${{ secrets.PRODUCTION_SSH_HOST }}' in workflow
    assert 'BIOCO_STAGE_HOST: ${{ secrets.STAGING_SSH_HOST }}' in workflow
    assert 'release-wordpress-production.py' in workflow
    assert 'review_evidence:' in workflow and 'expected_baseline:' in workflow
    assert 'package_run_id:' in workflow and '--package-run-id="$PACKAGE_RUN_ID"' in workflow
    assert 'actions: read' in workflow and 'actions: write' not in workflow
    assert 'BIOCO_RELEASE_URL:' not in workflow and 'wp bioco import' not in workflow
    assert 'github.ref == \'refs/heads/wordpress\'' in workflow
