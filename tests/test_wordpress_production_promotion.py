"""Isolated production promotion transport and code-only guards."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess

import pytest

ROOT = Path(__file__).parents[1]
SCRIPT = ROOT / 'wordpress/scripts/release-wordpress-production.py'
SOURCES = {
    'wordpress/web/app/mu-plugins/bioco-core': 'mu-plugins/bioco-core',
    'wordpress/web/app/mu-plugins/bioco-content': 'mu-plugins/bioco-content',
    'wordpress/web/app/mu-plugins/bioco-forms': 'mu-plugins/bioco-forms',
    'wordpress/web/app/mu-plugins/bioco-import': 'mu-plugins/bioco-import',
    'wordpress/web/app/themes/bioco': 'themes/bioco',
    'wordpress/web/app/themes/bioco-divi': 'themes/bioco-divi',
    'wordpress/deploy/bioco-mu-loader.php': 'mu-plugins/bioco-mu-loader.php',
    'wordpress/content-seed': 'mu-plugins/bioco-import/content-seed',
}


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
                    ROOT / 'wordpress/scripts/editorial-fingerprint.php']:
        shutil.copy2(library, script.parent / library.name)
    for name in ['release-wordpress-preflight.sh', 'deploy-wp-code.sh', 'flush-wordpress-web-opcache.sh']:
        path = script.parent / name
        path.write_text('#!/bin/sh\n'
            'echo ' + name + ' >> "$BIOCO_TEST_EVENTS"\n'
            + ('if [ "${BIOCO_TEST_LOSE_LEASE:-0}" = 1 ]; then : > "$BIOCO_TEST_EVENTS.sync-started"; sleep 5; echo sync-finished >> "$BIOCO_TEST_EVENTS"; fi\n'
               'echo "rollback=${BIOCO_RELEASE_ROLLBACK:-0}" >> "$BIOCO_TEST_EVENTS"\n'
               'if [ "${BIOCO_RELEASE_ROLLBACK:-0}" = 1 ]; then cp "$BIOCO_TEST_BASELINE" "$BIOCO_TEST_PROD_MANIFEST"; else cp "$BIOCO_TEST_CANDIDATE" "$BIOCO_TEST_PROD_MANIFEST"; fi\n' if name == 'deploy-wp-code.sh' else ''))
        path.chmod(0o755)
    smoke = repo / 'tests/wordpress-staging-render-gate.sh'
    smoke.parent.mkdir(parents=True)
    smoke.write_text('#!/bin/sh\necho smoke >> "$BIOCO_TEST_EVENTS"\n')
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
    stage_marker.write_text(json.dumps({'commit': candidate, 'verify': 'passed', 'smoke': 'passed'}))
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
 print(Path(os.environ['BIOCO_TEST_STAGE_MARKER' if 'stage.test' in target else 'BIOCO_TEST_PROD_MARKER']).read_text())
elif '-type l' in cmd:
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
    gh.write_text('#!/usr/bin/env python3\nimport json,os,sys\nif sys.argv[1]=="api":print(json.dumps({"user":{"login":os.getenv("BIOCO_TEST_REVIEW_AUTHOR","coderabbitai[bot]")}}))\nelse:print(json.dumps({"state":"MERGED","baseRefName":"wordpress","mergeCommit":{"oid":os.environ["BIOCO_TEST_CANDIDATE_SHA"]},"statusCheckRollup":[{"__typename":"CheckRun","name":n,"conclusion":"FAILURE" if os.getenv("BIOCO_TEST_BAD_CHECK")==n else "SUCCESS"} for n in ["WordPress tests","WordPress PHP and shell lint","WordPress generation and conformance"]]}))\n')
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
    return script, env, candidate, baseline, review, events, prod_marker


def promote(script, env, candidate, baseline, review, apply=False, rollback=False, bootstrap=False):
    return subprocess.run([str(script), '--commit='+candidate, '--expected-baseline='+baseline,
        '--review-evidence='+str(review), *(['--apply'] if apply else []),
        *(['--rollback'] if rollback else []), *(['--bootstrap-baseline'] if bootstrap else [])], env=env,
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


def test_rollback_at_accepted_baseline_preserves_marker_without_remote_write(tmp_path):
    script, env, candidate, baseline, review, events, marker = fixture(tmp_path)
    before = marker.read_text()
    result = promote(script, env, candidate, baseline, review, apply=True, rollback=True)
    assert result.returncode == 0, result.stderr + result.stdout
    assert 'rollback-already-baseline remote-mutations=0' in result.stdout
    assert marker.read_text() == before
    assert 'flock -n' not in events.read_text()
    assert 'wp option update' not in events.read_text()
    assert 'deploy-wp-code.sh' not in events.read_text()


def test_first_unmarked_promotion_requires_explicit_bootstrap_and_exact_baseline(tmp_path):
    script, env, candidate, baseline, review, events, marker = fixture(tmp_path)
    marker.write_text('null')
    assert promote(script, env, candidate, baseline, review).returncode != 0
    review.write_text(json.dumps(json.loads(review.read_text()) | {'bootstrap_baseline': True}))
    assert promote(script, env, candidate, baseline, review).returncode != 0
    result = promote(script, env, candidate, baseline, review, bootstrap=True)
    assert result.returncode == 0, result.stderr
    assert 'remote-mutations=0' in result.stdout


@pytest.mark.parametrize('change', ['identity', 'review', 'staging', 'manifest', 'check', 'author'])
def test_conflicts_stop_before_production_lease_or_backup(tmp_path, change):
    script, env, candidate, baseline, review, events, marker = fixture(tmp_path)
    if change == 'identity': env['BIOCO_TEST_WRONG_IDENTITY'] = '1'
    if change == 'review': review.write_text(review.read_text().replace('"blocking_findings": []', '"blocking_findings": ["open"]'))
    if change == 'staging': Path(env['BIOCO_TEST_STAGE_MARKER']).write_text(json.dumps({'commit':baseline,'verify':'passed','smoke':'passed'}))
    if change == 'manifest': Path(env['BIOCO_TEST_PROD_MANIFEST']).write_text('{}')
    if change == 'check': env['BIOCO_TEST_BAD_CHECK'] = 'WordPress tests'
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
    assert 'Symlink in installed owned code' in result.stderr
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
    assert len(updates) == 2 and all(line.startswith('lease:') for line in updates)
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
    assert 'Checkout differs from the requested commit.' in result.stderr
    assert not events.exists()


@pytest.mark.parametrize('stored', ['null', '{"note": "no commit"}'])
def test_bootstrap_rollback_accepts_a_marker_without_commit(tmp_path, stored):
    script, env, candidate, baseline, review, events, marker = fixture(tmp_path)
    marker.write_text(stored)
    review.write_text(json.dumps(json.loads(review.read_text()) | {'bootstrap_baseline': True}))
    refused = promote(script, env, candidate, baseline, review, apply=True, rollback=True)
    assert refused.returncode == 1 and marker.read_text() == stored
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
    assert 'BIOCO_RELEASE_URL:' not in workflow and 'wp bioco import' not in workflow
    assert 'github.ref == \'refs/heads/wordpress\'' in workflow
