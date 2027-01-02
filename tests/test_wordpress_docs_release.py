"""First release and rollback of a plugin that the accepted baseline lacks (#355).

Runs the canonical commands. The fake host executes their shell commands on real files.
"""
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tarfile
import time

import pytest

from test_wordpress_production_promotion import accept_package
from test_wordpress_release_package import git
from test_wordpress_staging_lease import command as stage, fixture as staging_fixture

ROOT = Path(__file__).resolve().parents[1]
DOCS = 'wordpress/web/app/mu-plugins/bioco-docs'
LOADER = 'wordpress/deploy/bioco-mu-loader.php'


def commit(repo, message):
    git(repo, 'add', '-A')
    git(repo, 'commit', '-qm', message)
    return git(repo, 'rev-parse', 'HEAD')


def install(repo, content):
    """Put the owned files of the checkout on the host."""
    for name in ('mu-plugins', 'themes'):
        shutil.rmtree(content / name)
        shutil.copytree(repo / 'wordpress/web/app' / name, content / name)
    shutil.copytree(repo / 'wordpress/content-seed', content / 'mu-plugins/bioco-import/content-seed')
    shutil.copy2(repo / LOADER, content / 'mu-plugins/bioco-mu-loader.php')


@pytest.fixture
def first_release(tmp_path, request):
    """Baseline without the plugin, candidate that adds it as a single file. With a parameter
    the candidate also has the own host (#358), and with 'earlier' the baseline has the rest."""
    own_host = getattr(request, 'param', '')
    earlier = own_host == 'earlier'
    repo, _, _, env = staging_fixture(tmp_path)
    scripts = repo / 'wordpress/scripts'
    for library in [*(ROOT / 'wordpress/scripts').glob('wordpress_*.py'), ROOT / 'wordpress/scripts/release-wordpress-production.py']:
        shutil.copy2(library, scripts / library.name)
    for path in (scripts / 'flush-wordpress-web-opcache.sh', repo / 'tests/wordpress-staging-render-gate.sh'):
        path.parent.mkdir(exist_ok=True)
        path.write_text('#!/bin/sh\n')
        path.chmod(0o755)
    (scripts / 'release-wordpress-preflight.sh').chmod(0o755)
    shutil.rmtree(repo / DOCS)
    # The deploy tool of an older release does not know the new directory.
    deploy = scripts / 'deploy-wp-code.sh'
    current = deploy.read_text()
    deploy.write_text(''.join(line for line in current.splitlines(True) if earlier or 'bioco-docs' not in line))
    if earlier:
        (repo / DOCS).mkdir()
        (repo / DOCS / 'bioco-docs.php').write_text('<?php /* documentation without its own host */\n')
        (repo / LOADER).write_text("<?php /* 'bioco-docs/bioco-docs.php', earlier */\n")
    baseline = commit(repo, 'baseline without documentation')
    deploy.write_text(current)
    host = Path(env['BIOCO_TEST_HOST'])
    install(repo, Path(env['BIOCO_WP_CONTENT']))
    (host / 'marker.json').write_text(json.dumps({'commit': baseline}))
    (repo / DOCS).mkdir(exist_ok=True)
    (repo / DOCS / 'bioco-docs.php').write_text('<?php /* documentation */\n')
    if own_host:
        (repo / DOCS / 'includes').mkdir()
        (repo / DOCS / 'includes/host.php').write_text('<?php /* own host */\n')
    (repo / LOADER).write_text("<?php /* 'bioco-docs/bioco-docs.php' */\n")
    candidate = commit(repo, 'candidate adds documentation')
    for ref in ('refs/remotes/origin/wordpress', 'refs/heads/wordpress'):
        git(repo, 'update-ref', ref, candidate)
    return repo, baseline, candidate, env, host


def test_staging_accepts_a_baseline_without_the_new_plugin(first_release):
    repo, baseline, candidate, env, host = first_release
    result = stage(repo, baseline, candidate, env, '--apply')
    assert result.returncode == 0, result.stdout + result.stderr
    assert (Path(env['BIOCO_WP_CONTENT']) / 'mu-plugins/bioco-docs/bioco-docs.php').is_file()
    assert json.loads((host / 'marker.json').read_text())['commit'] == candidate
    assert 'bioco-docs main file is present' in result.stdout


@pytest.mark.parametrize('first_release', ['new', 'earlier'], ids=['plugin-is-new', 'own-host-is-new'], indirect=True)
def test_staging_resumes_the_real_files_and_leaves_the_front_controller_alone(first_release):
    """An interrupted first release (#284). The document root of the own host is set up by hand (ADR 0013)."""
    repo, baseline, _, env, host = first_release
    shutil.rmtree(repo / DOCS)
    for source in (DOCS, 'wordpress/deploy/docs-host'):
        shutil.copytree(ROOT / source, repo / source)
    shutil.copy2(ROOT / LOADER, repo / LOADER)
    candidate = commit(repo, 'candidate with the real files')
    for ref in ('refs/remotes/origin/wordpress', 'refs/heads/wordpress'):
        git(repo, 'update-ref', ref, candidate)
    by_hand = host / 'docs-host/index.php'
    by_hand.parent.mkdir()
    by_hand.write_text('set up by hand')
    failed = stage(repo, baseline, candidate, env | {'BIOCO_RELEASE_WEB_OPCACHE_COMMAND': shutil.which('false')}, '--apply')
    assert failed.returncode != 0 and json.loads((host / 'marker.json').read_text())['commit'] == baseline

    included = Path(env['BIOCO_WP_CONTENT']) / 'mu-plugins/bioco-docs/includes/host.php'
    content = included.read_bytes()
    included.unlink()
    refused = stage(repo, baseline, candidate, env, '--resume-installed=' + candidate, '--apply')
    assert refused.returncode != 0 and 'not exactly the commit to resume' in refused.stderr
    included.write_bytes(content)

    result = stage(repo, baseline, candidate, env, '--resume-installed=' + candidate, '--apply')
    assert result.returncode == 0, result.stdout + result.stderr
    marker = json.loads((host / 'marker.json').read_text())
    assert (marker['commit'], marker['previous']) == (candidate, baseline)
    files = lambda root: {str(path.relative_to(root)): path.read_bytes() for path in root.rglob('*') if path.is_file()}
    assert files(included.parents[1]) == files(repo / DOCS)
    recorded = json.loads(Path(marker['receipt']).read_text())['installed_manifest']
    assert {name for name in recorded if 'bioco-docs/' in name} == {
        'mu-plugins/bioco-docs/' + name for name in files(repo / DOCS)}
    assert not [name for name in [*recorded, *installed(host)] if 'docs-host' in name]
    assert files(by_hand.parent) == {'index.php': b'set up by hand'}


def test_staging_refuses_unexpected_files_of_the_new_plugin(first_release):
    repo, baseline, candidate, env, _ = first_release
    leftover = Path(env['BIOCO_WP_CONTENT']) / 'mu-plugins/bioco-docs/leftover.php'
    leftover.parent.mkdir()
    leftover.write_text('<?php')
    result = stage(repo, baseline, candidate, env)
    assert result.returncode != 0
    assert 'installed bytes differ from the accepted baseline' in result.stderr


def test_a_commit_that_loads_the_plugin_must_contain_it(first_release):
    repo, _, candidate, env, _ = first_release
    shutil.rmtree(repo / DOCS)
    broken = commit(repo, 'loader names a missing plugin')
    code = ('import sys; sys.path.insert(0, "wordpress/scripts"); from wordpress_release import owned_files; '
            'print(len(owned_files(sys.argv[1])))')
    run = lambda sha: subprocess.run([sys.executable, '-c', code, sha], cwd=repo, text=True, capture_output=True)
    assert run(candidate).returncode == 0
    result = run(broken)
    assert result.returncode != 0 and 'Missing owned source: ' + DOCS in result.stderr


@pytest.fixture
def production(first_release, tmp_path):
    repo, baseline, candidate, env, host = first_release
    stage_host, prod_host = tmp_path / 'stage-host', host
    shutil.copytree(host, stage_host)
    install(repo, stage_host / 'site/wp-content')
    accept_package(tmp_path, repo, env, candidate, stage_host / 'marker.json')
    bins = tmp_path / 'bin'
    (bins / 'prod-ssh').write_text(f'''#!/bin/sh
for last; do :; done
case "$*" in
  *stage.test*) export BIOCO_TEST_HOST={stage_host} ;;
  *) export BIOCO_TEST_HOST={prod_host} TEST_SITE_URL=https://bioco.ch
     # Each test may act right before a command, while the rollback holds its lease.
     case "$last" in
       *" ! -type f ! -type d -print") if [ -f {prod_host}/holder ] && [ -x {tmp_path}/before-check ]; then {tmp_path}/before-check; fi ;;
     esac
     case "$last" in *"wp option update"*) export BIOCO_TEST_LEASE_OWNER="$(cat {prod_host}/holder)" ;; esac ;;
esac
exec {bins}/ssh "$@"
''')
    (bins / 'gh').write_text(f'''#!{sys.executable}
import json, os, sys
print(json.dumps({{'user': {{'login': 'coderabbitai[bot]'}}}} if sys.argv[1] == 'api' else {{
    'state': 'MERGED', 'baseRefName': 'wordpress', 'mergeCommit': {{'oid': '{candidate}'}},
    'statusCheckRollup': [{{'__typename': 'CheckRun', 'name': name, 'conclusion': 'SUCCESS'}} for name in (
        'WordPress tests', 'WordPress PHP and shell lint', 'WordPress generation and conformance',
        *(['WordPress documentation'] * (not os.path.exists({str(tmp_path / 'no-docs-check')!r}))))]}}))
''')
    (bins / 'rm').write_text(f'''#!/bin/sh
case "$*" in *mu-plugins/bioco-docs) if [ -x {tmp_path}/before-removal ]; then {tmp_path}/before-removal; fi ;; esac
exec {shutil.which('rm')} "$@"
''')
    for name in ('prod-ssh', 'gh', 'rm'):
        (bins / name).chmod(0o755)
    review = tmp_path / 'review.json'
    review.write_text(json.dumps({
        'commit': candidate, 'accepted_baseline': baseline, 'coderabbit_agreed': True, 'blocking_findings': [], 'review_pr': 1,
        'review_url': 'https://github.com/gemuesegenossenschaft-bioco/bioco-web-project/pull/1#issuecomment-1'}))
    review.chmod(0o600)
    env.update(BIOCO_PRODUCTION_SSH_BIN=str(bins / 'prod-ssh'), BIOCO_PRODUCTION_GH_BIN=str(bins / 'gh'),
               BIOCO_PROD_BACKUP_DIR=str(prod_host / 'backups'), BIOCO_RELEASE_REPO_ROOT=str(repo))
    for prefix, name, content in (('PROD', 'prod.test', prod_host), ('STAGE', 'stage.test', stage_host)):
        env.update({f'BIOCO_{prefix}_HOST': name, f'BIOCO_{prefix}_USER': 'deploy',
                    f'BIOCO_{prefix}_CONTENT': str(content / 'site/wp-content')})

    def promote(*args):
        return subprocess.run([sys.executable, str(repo / 'wordpress/scripts/release-wordpress-production.py'), '--commit=' + candidate,
                               '--expected-baseline=' + baseline, '--review-evidence=' + str(review),
                               *([] if '--rollback' in args else ['--package-run-id=123']), *args],
                              cwd=repo, env=env, text=True, capture_output=True, timeout=60)
    return promote, prod_host, baseline, candidate


def installed(host):
    content = host / 'site/wp-content'
    return {str(path.relative_to(content)): path.read_bytes() for path in content.rglob('*') if path.is_file()}


def test_production_first_release_and_rollback_leave_exactly_the_baseline(production, tmp_path):
    promote, host, baseline, candidate = production
    before = installed(host)
    ci = tmp_path / ('ci-' + candidate[:12])
    with tarfile.open(ci / 'built/package.tar.gz') as package:
        assert DOCS + '/bioco-docs.php' in package.getnames()
    result = promote('--apply')
    assert result.returncode == 0, result.stdout + result.stderr
    assert 'mu-plugins/bioco-docs/bioco-docs.php' in installed(host)
    assert (host / 'site/wp-content/mu-plugins/bioco-docs/bioco-docs.php').stat().st_mtime > time.time() - 60
    marker, staged = (json.loads((root / 'marker.json').read_text()) for root in (host, tmp_path / 'stage-host'))
    assert marker['commit'] == candidate and marker['package_sha256'] == staged['package_sha256']

    # The older baseline comes from Git, also after the package has expired.
    (ci / 'gh').unlink()
    result = promote('--rollback', '--apply')
    assert result.returncode == 0, result.stdout + result.stderr
    assert installed(host) == before
    assert not (host / 'site/wp-content/mu-plugins/bioco-docs').exists()
    assert json.loads((host / 'marker.json').read_text())['commit'] == baseline


def own_host(host):
    """Answer of the real front controller on the installed files. WordPress itself is a stand-in."""
    root, entry = host / 'site', host / 'docs-host'
    if not entry.exists():
        shutil.copytree(ROOT / 'wordpress/deploy/docs-host', entry)
        (host / 'bioco-docs-wordpress.txt').write_text(f'{root}\n')
        (root / 'wp-config.php').write_text('<?php\n')
        (root / 'wp-load.php').write_text("<?php echo 'Website'; function bioco_docs_serve() { bioco_docs_open(); exit('Dokumentation'); }")
    return subprocess.run(['php', str(entry / 'index.php')], text=True, capture_output=True, check=True).stdout


@pytest.mark.parametrize('first_release', ['new', 'earlier'], ids=['plugin-is-new', 'own-host-is-new'], indirect=True)
@pytest.mark.parametrize('automatic', [False, True], ids=['manual', 'automatic'])
def test_rollback_closes_the_own_host_of_the_documentation(production, tmp_path, automatic):
    """Its front controller is not part of a release and stays (ADR 0013)."""
    promote, host, baseline, _ = production
    seen = tmp_path / 'seen'
    assert 'zurzeit geschlossen' in own_host(host)
    before = installed(host)
    if automatic:
        # After the installation someone saves: the release fails and returns by itself.
        hook = tmp_path / 'before-check'
        hook.write_text(f'#!/bin/sh\n[ ! -f {host}/site/wp-content/mu-plugins/bioco-docs/includes/host.php ] || '
                        f'{{ php {host}/docs-host/index.php >> {seen}; echo saved > {host}/editorial; }}\n')
        hook.chmod(0o755)
        result = promote('--apply')
        assert result.returncode == 1 and 'Automatischer Rollback: abgeschlossen' in result.stderr, result.stderr
        assert seen.read_text().startswith('Dokumentation'), 'open in between'
    else:
        result = promote('--apply')
        assert result.returncode == 0 and own_host(host) == 'Dokumentation', result.stderr
        result = promote('--rollback', '--apply')
        assert result.returncode == 0, result.stderr
    assert installed(host) == before and json.loads((host / 'marker.json').read_text())['commit'] == baseline
    answer = own_host(host)
    assert 'zurzeit geschlossen' in answer and 'Website' not in answer and 'Dokumentation' not in answer


def recover(promote, host, baseline, docs, entry, outside):
    """ADR 0011: preserve the entry outside the owned directories, then run the same rollback again."""
    entry.rename(outside)
    result = promote('--rollback', '--apply')
    assert result.returncode == 0, result.stdout + result.stderr
    assert 'rollback-complete commit=' + baseline in result.stdout
    marker = json.loads((host / 'marker.json').read_text())
    assert (marker['commit'], marker['verify'], marker['smoke']) == (baseline, 'passed', 'passed')
    assert not docs.exists() and os.path.lexists(outside)


@pytest.mark.parametrize('command, entry, message', [
    ('ln -s {outside} {docs}/link', 'link', 'Symlink or special file in installed owned code'),
    ('echo changed > {docs}/bioco-docs.php', 'bioco-docs.php', 'refuses to remove unreviewed files')], ids=['symlink', 'changed-file'])
def test_production_rollback_keeps_a_later_plugin_with_unreviewed_content(production, tmp_path, command, entry, message):
    """It appears after the older code is back, just before the directory would go."""
    promote, host, baseline, candidate = production
    assert promote('--apply').returncode == 0
    docs, loader = (host / 'site/wp-content/mu-plugins' / name for name in ('bioco-docs', 'bioco-mu-loader.php'))
    hook = tmp_path / 'before-check'
    hook.write_text(f'#!/bin/sh\ngrep -q bioco-docs {loader} || {command.format(outside=tmp_path, docs=docs)}\n')
    hook.chmod(0o755)
    result = promote('--rollback', '--apply')
    assert result.returncode != 0 and message in result.stderr, result.stderr
    assert (docs / 'bioco-docs.php').is_file()
    assert json.loads((host / 'marker.json').read_text())['commit'] == candidate
    # How the ADR tells this case from a refusal before the older code is installed.
    assert 'step=rollback-code-sync' in result.stdout and 'bioco-docs' not in loader.read_text()
    hook.unlink()
    recover(promote, host, baseline, docs, docs / entry, tmp_path / 'preserved')


@pytest.mark.parametrize('command, message', [
    ('echo foreign > {docs}/foreign', 'refuses code outside the candidate/baseline manifests'),
    ('ln -s {docs} {docs}/foreign', 'Symlink or special file in installed owned code')], ids=['file', 'symlink'])
def test_rollback_refused_before_the_older_code_is_installed(production, tmp_path, command, message):
    promote, host, baseline, candidate = production
    assert promote('--apply').returncode == 0
    docs, loader = (host / 'site/wp-content/mu-plugins' / name for name in ('bioco-docs', 'bioco-mu-loader.php'))
    subprocess.run(command.format(docs=docs), shell=True, check=True)
    before = installed(host)
    result = promote('--rollback', '--apply')
    assert result.returncode != 0 and message in result.stderr, result.stderr
    assert 'step=rollback-code-sync' not in result.stdout and 'bioco-docs' in loader.read_text() and installed(host) == before
    assert json.loads((host / 'marker.json').read_text())['commit'] == candidate
    recover(promote, host, baseline, docs, docs / 'foreign', tmp_path / 'preserved')


@pytest.mark.parametrize('command, kind', [
    ('mkfifo {docs}/pipe', stat.S_IFIFO),
    ('rm -r {docs}; echo foreign > {docs}', stat.S_IFREG),
    ('mv {docs} {outside}/moved; ln -s {outside}/moved {docs}', stat.S_IFLNK)], ids=['fifo', 'file-as-directory', 'symlink-as-directory'])
def test_production_rollback_refuses_other_entry_types(production, tmp_path, command, kind):
    promote, host, _, candidate = production
    assert promote('--apply').returncode == 0
    docs, loader = (host / 'site/wp-content/mu-plugins' / name for name in ('bioco-docs', 'bioco-mu-loader.php'))
    hook = tmp_path / 'before-check'
    hook.write_text(f'#!/bin/sh\ngrep -q bioco-docs {loader} && exit\n{command.format(outside=tmp_path, docs=docs)}\n')
    hook.chmod(0o755)
    result = promote('--rollback', '--apply')
    entry = docs / 'pipe' if kind == stat.S_IFIFO else docs
    assert os.path.lexists(entry) and stat.S_IFMT(entry.lstat().st_mode) == kind, result.stdout + result.stderr
    assert result.returncode != 0 and ('refuses to remove' in result.stderr or 'Symlink' in result.stderr), result.stderr
    if kind == stat.S_IFREG:
        assert docs.read_text() == 'foreign\n'
    else:
        assert (docs / 'bioco-docs.php').is_file()
    assert json.loads((host / 'marker.json').read_text())['commit'] == candidate


def test_removal_that_outlives_the_connection_keeps_the_lock(production, tmp_path):
    """No other release can start while the server still deletes."""
    promote, host, _, candidate = production
    assert promote('--apply').returncode == 0
    hook, lock = tmp_path / 'before-removal', tmp_path / 'lock-state'
    # A real server keeps running a command whose connection is gone, hence the own session.
    hook.write_text(f'''#!{sys.executable}
import fcntl, os, signal, time
os.setsid()
os.kill(int(open({str(host / 'holder')!r}).read()), signal.SIGKILL)
time.sleep(0.3)
try:
    fcntl.flock(open({str(host / 'lock')!r}, 'a'), fcntl.LOCK_EX | fcntl.LOCK_NB)
    state = 'free'
except BlockingIOError:
    state = 'held'
open({str(lock)!r}, 'w').write(state)
''')
    hook.chmod(0o755)
    result = promote('--rollback', '--apply')
    assert result.returncode != 0 and 'Production server lease was lost.' in result.stderr, result.stderr
    deadline = time.monotonic() + 10
    while not (lock.exists() and lock.read_text()) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert lock.read_text() == 'held'
    assert json.loads((host / 'marker.json').read_text())['commit'] == candidate


def test_production_requires_the_documentation_check(production, tmp_path):
    promote, host, baseline, _ = production
    (tmp_path / 'no-docs-check').touch()
    result = promote('--apply')
    assert result.returncode != 0 and 'Required reviewed PR checks did not all pass' in result.stderr
    assert json.loads((host / 'marker.json').read_text())['commit'] == baseline


def test_owned_directory_lists_agree():
    """The scripts keep their own lists. One missing entry would skip a step silently."""
    scripts = ROOT / 'wordpress/scripts'
    assert os.path.isdir(ROOT / DOCS)
    for name in ('wordpress_release.py', 'deploy-wp-code.sh', 'stage-wordpress-code.sh', 'release-wordpress-preflight.sh',
                 'web-opcache-probe.php'):
        text = (scripts / name).read_text()
        assert text.count('mu-plugins/bioco-docs') >= text.count('mu-plugins/bioco-forms') > 0, name
