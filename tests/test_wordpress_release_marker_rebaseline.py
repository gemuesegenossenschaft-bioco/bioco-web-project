"""Drive the marker re-baseline command after a simulated history rewrite."""
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

import pytest
import yaml

from test_wordpress_release_package import git
from test_wordpress_staging_lease import command as release, fixture as staging_fixture


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'wordpress/scripts'))
from wordpress_containment import PURGED_DOCUMENTS

SCRIPT = 'rebaseline-release-marker.py'
TOOLS = (SCRIPT, 'wordpress_containment.py')
CHANGED = 'wordpress/web/app/mu-plugins/bioco-core/owned.php'


class Case:
    """An installed release whose commits got new IDs; the old objects are pruned."""

    def __init__(self, tmp_path, *, prune=True):
        self.repo, self.old_previous, self.old_commit, self.env = staging_fixture(tmp_path)
        repo = self.repo
        self.host = Path(self.env['BIOCO_TEST_HOST'])
        self.content = self.host / 'site/wp-content'
        shutil.copy2(repo / CHANGED, self.content / 'mu-plugins/bioco-core/owned.php')
        self.old_repository = tmp_path / 'before-rewrite'
        git(repo, 'clone', '-q', '--no-local', str(repo), str(self.old_repository))
        git(self.old_repository, 'config', 'user.name', 'Test')
        git(self.old_repository, 'config', 'user.email', 'test@example.test')
        self.new_previous = self.rewrite(self.old_previous)
        self.new_commit = self.rewrite(self.old_commit, self.new_previous)
        git(repo, 'reset', '-q', '--hard', self.new_commit)
        for ref in ('refs/heads/wordpress', 'refs/remotes/origin/wordpress'):
            git(repo, 'update-ref', ref, self.new_commit)
        for name in TOOLS:
            shutil.copy2(ROOT / 'wordpress/scripts' / name, repo / 'wordpress/scripts' / name)
        if prune:
            git(repo, 'update-ref', '-d', 'ORIG_HEAD')
            git(repo, 'reflog', 'expire', '--expire=now', '--all')
            git(repo, 'gc', '-q', '--prune=now')
            assert not self.exists(self.old_commit) and not self.exists(self.old_previous)
        self.map = tmp_path / 'commit-map'
        self.write_map({self.old_previous: self.new_previous, self.old_commit: self.new_commit})
        self.marker = {
            'commit': self.old_commit, 'previous': self.old_previous, 'timestamp': '20261230T100000Z',
            'site': 'https://staging.bioco.ch', 'package_sha256': 'a' * 64,
            'compatibility': {'plugins': [{'name': 'seo', 'version': '1.0'}]},
            'manifest': self.installed_digest(), 'verify': 'passed', 'smoke': 'passed',
            'backup': f'/private/20261230T100000Z-{self.old_commit}.sql'}
        self.write_marker(self.marker)

    def altered_commit(self, repository, path, content, mode='100644'):
        """Commit the previous tree plus one changed file, without touching a checkout."""
        blob = subprocess.run(['git', 'hash-object', '-w', '--stdin'], cwd=repository, input=content,
                              check=True, capture_output=True).stdout.decode().strip()
        tree = (self.new_previous if repository == self.repo else self.old_previous) + '^{tree}'
        git(repository, 'read-tree', tree)
        git(repository, 'update-index', '--add', '--cacheinfo', f'{mode},{blob},{path}')
        commit = git(repository, 'commit-tree', git(repository, 'write-tree'), '-m', 'altered')
        git(repository, 'read-tree', 'HEAD')
        return commit

    def rewrite(self, commit, parent=None, tree=None):
        return git(self.repo, 'commit-tree', tree or commit + '^{tree}',
                   *(['-p', parent] if parent else []), '-m', 'rewritten')

    def exists(self, commit):
        return subprocess.run(['git', 'cat-file', '-e', commit], cwd=self.repo,
                              capture_output=True).returncode == 0

    def installed_digest(self):
        files = {}
        for name in ('mu-plugins', 'themes'):
            for path in (self.content / name).rglob('*'):
                if path.is_file():
                    files[path.relative_to(self.content).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
        return hashlib.sha256(json.dumps(files, sort_keys=True, separators=(',', ':')).encode()).hexdigest()

    def write_map(self, mapping):
        self.map.write_text(f'{"old":<40} new\n' + ''.join(f'{old} {new}\n' for old, new in mapping.items()))

    def write_marker(self, marker):
        (self.host / 'marker.json').write_text(json.dumps(marker))

    def stored(self):
        return json.loads((self.host / 'marker.json').read_text())

    def expected(self):
        return self.marker | {'commit': self.new_commit, 'previous': self.new_previous}

    def run(self, *args, site='staging', old_repository=True):
        return subprocess.run(
            [sys.executable, str(self.repo / 'wordpress/scripts' / SCRIPT), '--site=' + site,
             '--commit-map=' + str(self.map),
             *(['--old-repository=' + str(self.old_repository)] if old_repository else []), *args],
            cwd=self.repo, env=self.env, text=True, capture_output=True, timeout=60)

    def assert_no_remote_write(self):
        assert not (self.host / 'lock').exists()
        assert not (self.host / 'events').exists()
        assert not (self.host / 'backups').exists()

    def refuses(self, message, *args, **kwargs):
        before = (self.host / 'marker.json').read_bytes()
        result = self.run('--apply', *args, **kwargs)
        assert result.returncode == 1, result.stdout + result.stderr
        assert message in result.stderr
        assert (self.host / 'marker.json').read_bytes() == before
        self.assert_no_remote_write()
        return result


def test_dry_run_reports_mapping_without_remote_write(tmp_path):
    case = Case(tmp_path)
    result = case.run()
    assert result.returncode == 0, result.stdout + result.stderr
    assert f'field=commit old={case.old_commit} new={case.new_commit}' in result.stdout
    assert f'field=previous old={case.old_previous} new={case.new_previous}' in result.stdout
    assert 'rebaseline-dry-run-complete remote-mutations=0' in result.stdout
    assert case.stored() == case.marker
    case.assert_no_remote_write()


def test_empty_ssh_port_is_refused(tmp_path):
    case = Case(tmp_path)
    case.env['BIOCO_WP_SSH_PORT'] = ''
    case.refuses('Unsafe release target or SSH port')


def test_apply_maps_only_commit_ids_and_repeat_is_a_noop(tmp_path):
    case = Case(tmp_path)
    result = case.run('--apply')
    assert result.returncode == 0, result.stdout + result.stderr
    assert 'rebaseline-complete commit=' + case.new_commit in result.stdout
    assert case.stored() == case.expected()
    assert list(case.stored()) == list(case.marker)
    saved = list((case.host / 'backups/markers').iterdir())
    assert [json.loads(path.read_text())['marker'] for path in saved] == [case.marker]
    assert (case.host / 'cache-deletes').read_text().splitlines() == [
        'options:bioco_release_marker', 'options:alloptions']
    assert saved[0].stat().st_mode & 0o077 == 0
    assert all(path.stat().st_mode & 0o077 == 0 for path in (case.repo / 'output/releases').iterdir())
    events = (case.host / 'events').read_text()
    assert events.splitlines() == ['marker-under-lease']

    repeat = case.run('--apply', old_repository=False)
    assert repeat.returncode == 0, repeat.stdout + repeat.stderr
    assert 'rebaseline-already-done remote-mutations=0' in repeat.stdout
    assert case.stored() == case.expected()
    assert (case.host / 'events').read_text() == events
    assert len(list((case.host / 'backups/markers').iterdir())) == 1


def test_next_staging_release_accepts_the_rebaselined_marker(tmp_path):
    case = Case(tmp_path)
    repo = case.repo
    git(repo, 'add', *('wordpress/scripts/' + name for name in TOOLS))
    (repo / CHANGED).write_text('<?php /* next release */\n')
    git(repo, 'commit', '-qam', 'next')
    candidate = git(repo, 'rev-parse', 'HEAD')
    for ref in ('refs/heads/wordpress', 'refs/remotes/origin/wordpress'):
        git(repo, 'update-ref', ref, candidate)
    refused = release(repo, case.new_commit, candidate, case.env)
    assert refused.returncode != 0 and 'accepted baseline' in refused.stderr
    assert case.run('--apply').returncode == 0
    accepted = release(repo, case.new_commit, candidate, case.env, '--apply')
    assert accepted.returncode == 0, accepted.stdout + accepted.stderr
    assert case.stored()['previous'] == case.new_commit


def test_production_profile_maps_every_commit_field_under_its_own_lock(tmp_path):
    case = Case(tmp_path)
    case.env.update(TEST_SITE_URL='https://bioco.ch', BIOCO_RELEASE_URL='https://bioco.ch')
    case.marker |= {'staging_commit': case.old_commit,
                    'baseline_projection': {'source_commit': case.old_previous, 'protected_file_count': 3}}
    case.write_marker(case.marker)
    result = case.run('--apply', site='production')
    assert result.returncode == 0, result.stdout + result.stderr
    assert case.stored() == case.expected() | {
        'staging_commit': case.new_commit,
        'baseline_projection': {'source_commit': case.new_previous, 'protected_file_count': 3}}
    assert (case.host / 'lock-name').read_text() == '/tmp/bioco-wordpress-production.lock'


@pytest.mark.parametrize('fields', [('commit',), ('commit', 'previous')])
def test_refuses_without_the_old_objects(tmp_path, fields):
    case = Case(tmp_path)
    case.write_marker({key: value for key, value in case.marker.items()
                       if key not in ('commit', 'previous') or key in fields})
    case.refuses('Old commit is not available', old_repository=False)


def test_rollback_marker_maps_its_own_commit_field(tmp_path):
    case = Case(tmp_path)
    case.marker['rolled_back_from'] = case.marker.pop('previous')
    case.write_marker(case.marker)
    assert case.run('--apply').returncode == 0
    assert case.stored() == case.marker | {'commit': case.new_commit, 'rolled_back_from': case.new_previous}


@pytest.mark.parametrize('site,remote,configured', [
    ('staging', 'https://bioco.ch', 'https://staging.bioco.ch'),
    ('production', 'https://staging.bioco.ch', 'https://bioco.ch'),
    ('production', 'https://bioco.ch', 'https://staging.bioco.ch'),
])
def test_refuses_the_wrong_site(tmp_path, site, remote, configured):
    case = Case(tmp_path)
    case.env.update(TEST_SITE_URL=remote, BIOCO_RELEASE_URL=configured)
    case.refuses('does not match', site=site)


def test_production_requires_an_explicit_private_backup_directory(tmp_path):
    case = Case(tmp_path)
    case.env.update(TEST_SITE_URL='https://bioco.ch', BIOCO_RELEASE_URL='https://bioco.ch')
    case.env.pop('BIOCO_RELEASE_BACKUP_DIR')
    case.refuses('BIOCO_RELEASE_BACKUP_DIR', site='production')


@pytest.mark.parametrize('field', ['commit', 'previous'])
def test_refuses_a_commit_missing_from_the_map(tmp_path, field):
    case = Case(tmp_path)
    case.write_marker(case.marker | {field: 'd' * 40})
    case.refuses('missing from the commit map: ' + field)


@pytest.mark.parametrize('new,message', [('e' * 40, 'does not exist locally'),
                                         ('0' * 40, 'rewrite removed')])
def test_refuses_an_unavailable_new_commit(tmp_path, new, message):
    case = Case(tmp_path)
    case.write_map({case.old_previous: new, case.old_commit: case.new_commit})
    case.refuses(message)


def test_refuses_malformed_maps_and_markers(tmp_path):
    case = Case(tmp_path)
    valid = case.map.read_text()
    line = f'{case.old_commit} {case.new_commit}\n'
    for text, message in [(valid.split('\n', 1)[1], 'header'), (valid + 'abc def\n', 'line 4'),
                          (valid + line, 'line 4'),
                          (valid + f'{case.new_commit} {case.new_previous}\n', 'ambiguous')]:
        case.map.write_text(text)
        case.refuses(message)
    case.map.write_text(valid)
    for marker, message in [(case.marker | {'previous': case.old_previous[:12]}, 'not a full commit ID'),
                            (case.marker | {'previous': case.new_previous}, 'mixes old and new'),
                            ({'verify': 'passed'}, 'valid accepted release marker')]:
        case.write_marker(marker)
        case.refuses(message)


@pytest.mark.parametrize('changed', ['commit', 'previous'])
@pytest.mark.parametrize('content,mode', [(b'<?php /* altered by the rewrite */', '100644'), (None, '100755')])
def test_refuses_a_rewrite_that_changed_shipped_files_or_modes(tmp_path, changed, content, mode):
    case = Case(tmp_path)
    if content is None:
        source = case.new_commit if changed == 'commit' else case.new_previous
        content = subprocess.check_output(['git', 'show', source + ':' + CHANGED], cwd=case.repo)
    altered = case.altered_commit(case.repo, CHANGED, content, mode)
    mapping = {case.old_previous: case.new_previous, case.old_commit: case.new_commit}
    mapping[case.old_commit if changed == 'commit' else case.old_previous] = altered
    case.write_map(mapping)
    # Installed bytes do not show a mode change; the comparison of both commits does.
    case.refuses('Installed code differs' if (changed, mode) == ('commit', '100644') else 'Shipped files differ')


def test_replace_refs_cannot_fake_the_old_tree(tmp_path):
    case = Case(tmp_path, prune=False)
    altered = case.altered_commit(case.repo, CHANGED, b'<?php /* altered by the rewrite */')
    git(case.repo, 'replace', case.old_previous, altered)
    case.write_map({case.old_previous: altered, case.old_commit: case.new_commit})
    case.refuses('Shipped files differ', old_repository=False)


@pytest.mark.parametrize('variable,path', [('GIT_DIR', '.git'), ('GIT_OBJECT_DIRECTORY', '.git/objects')])
def test_git_environment_cannot_redirect_the_compared_repositories(tmp_path, variable, path):
    case = Case(tmp_path)
    case.env[variable] = str(case.repo / path)
    accepted = case.run()
    assert accepted.returncode == 0, accepted.stdout + accepted.stderr
    altered = case.altered_commit(case.old_repository, CHANGED, b'<?php /* differs before the rewrite */')
    case.write_map({altered: case.new_previous, case.old_commit: case.new_commit})
    case.write_marker(case.marker | {'previous': altered})
    case.refuses('Shipped files differ')

    # An equal commit that exists only in the other repository is not local.
    git(case.old_repository, 'fetch', '-q', str(case.repo), 'HEAD')
    content = subprocess.check_output(['git', 'show', case.new_previous + ':' + CHANGED], cwd=case.repo)
    foreign = case.altered_commit(case.old_repository, CHANGED, content)
    case.write_map({case.old_previous: foreign, case.old_commit: case.new_commit})
    case.write_marker(case.marker)
    case.env[variable] = str(case.old_repository / path)
    case.refuses('New commit does not exist locally')


def purge(case, *, path=None, content=b'synthetic-0', listed=b'synthetic-0', mode='100644'):
    """Give the old previous commit one document that the rewrite removed."""
    module = case.repo / 'wordpress/scripts/wordpress_containment.py'
    known, value = next(iter(PURGED_DOCUMENTS.items()))
    module.write_text(module.read_text().replace(value, hashlib.sha256(listed).hexdigest()))
    old = case.altered_commit(case.old_repository, path or known, content, mode)
    case.write_map({old: case.new_previous, case.old_commit: case.new_commit})
    case.marker |= {'previous': old, 'baseline_projection': {'source_commit': old}}
    case.write_marker(case.marker)
    return known, old


def test_listed_document_removed_by_the_rewrite_is_accepted_and_logged(tmp_path):
    case = Case(tmp_path)
    path, old = purge(case)
    result = case.run('--apply')
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.count('exception=purged-document') == 1
    assert f'exception=purged-document old={old} path={path}' in result.stdout
    assert case.stored() == case.expected() | {'baseline_projection': {'source_commit': case.new_previous}}
    receipt = json.loads(next((case.repo / 'output/releases').glob('*.json')).read_text())
    assert receipt['exceptions'] == [
        {'old': old, 'path': path, 'sha256': hashlib.sha256(b'synthetic-0').hexdigest()}]


@pytest.mark.parametrize('change', [
    {'content': b'other bytes'}, {'mode': '100755'},
    {'path': 'wordpress/content-seed/documents/unlisted.pdf'}])
def test_other_documents_removed_by_the_rewrite_are_refused(tmp_path, change):
    case = Case(tmp_path)
    purge(case, **change)
    case.refuses('Shipped files differ')


def test_removed_document_must_not_remain_installed(tmp_path):
    case = Case(tmp_path)
    path, _ = purge(case)
    installed = case.content / 'mu-plugins/bioco-import/content-seed/documents' / Path(path).name
    installed.parent.mkdir(parents=True)
    installed.write_bytes(b'synthetic-0')
    case.refuses('Installed code differs')


@pytest.mark.parametrize('recorded', ['with-documents', 'contained', 'unrelated'])
def test_installed_commit_may_have_shipped_the_removed_document(tmp_path, recorded):
    """The documents were removed from the server without a new release."""
    case = Case(tmp_path)
    path, old = purge(case)
    data = subprocess.check_output(['git', 'show', case.new_previous + ':' + CHANGED], cwd=case.repo)
    (case.content / 'mu-plugins/bioco-core/owned.php').write_bytes(data)
    contained = case.installed_digest()
    document = case.content / 'mu-plugins/bioco-import/content-seed/documents' / Path(path).name
    document.parent.mkdir(parents=True)
    document.write_bytes(b'synthetic-0')
    shipped = case.installed_digest()
    document.unlink()
    case.marker = {'commit': old, 'manifest': {
        'with-documents': shipped, 'contained': contained, 'unrelated': 'f' * 64}[recorded]}
    case.write_marker(case.marker)
    if recorded == 'unrelated':
        case.refuses('Manifest recorded in the marker differs')
        return
    result = case.run('--apply')
    assert result.returncode == 0, result.stdout + result.stderr
    assert case.stored() == case.marker | {'commit': case.new_previous}


def test_refuses_installed_or_recorded_code_that_differs(tmp_path):
    case = Case(tmp_path)
    case.write_marker(case.marker | {'manifest': 'f' * 64})
    case.refuses('Manifest recorded in the marker differs')
    case.write_marker(case.marker)
    (case.content / 'mu-plugins/bioco-core/owned.php').write_text('<?php /* drift */\n')
    case.refuses('Installed code differs')


@pytest.mark.parametrize('hook', [{'TEST_CHANGE_BASELINE': '1'},
                                  {'TEST_CHANGE_MARKER_AFTER_READ': '1'},
                                  {'TEST_CHANGE_MARKER_AFTER_READ': '2'},
                                  {'TEST_CHANGE_MARKER_BEFORE_UPDATE': '1'}])
def test_concurrent_marker_change_is_never_overwritten(tmp_path, hook):
    case = Case(tmp_path)
    case.env.update(hook)
    result = case.run('--apply')
    assert result.returncode == 1, result.stdout
    assert 'changed' in result.stderr
    assert case.stored() == {'commit': 'b' * 40}
    assert not (case.host / 'events').exists()


def test_lost_acknowledgement_is_resolved_from_the_stored_marker(tmp_path):
    case = Case(tmp_path)
    case.env['TEST_LOSE_ACKNOWLEDGEMENT'] = '1'
    result = case.run('--apply')
    assert result.returncode == 0, result.stdout + result.stderr
    assert 'write-acknowledgement=lost confirmed-by=stored-marker' in result.stdout
    assert case.stored() == case.expected()
    repeat = case.run('--apply')
    assert repeat.returncode == 0 and 'rebaseline-already-done' in repeat.stdout
    assert (case.host / 'events').read_text().splitlines() == ['marker-under-lease']


def test_failed_write_keeps_the_prior_marker_and_reports_failure(tmp_path):
    case = Case(tmp_path)
    case.env['TEST_FAIL_MARKER'] = '1'
    result = case.run('--apply')
    assert result.returncode == 1
    assert 'Marker was not written' in result.stderr
    assert_private(case, result)
    assert case.stored() == case.marker
    receipt = json.loads(next((case.repo / 'output/releases').glob('*.json')).read_text())
    assert receipt['status'] == 'failed'


def assert_private(case, result, *secrets):
    texts = [result.stdout, result.stderr,
             *(path.read_text() for path in (case.repo / 'output/releases').iterdir())]
    assert len(texts) == 4
    for secret in (case.marker['backup'], str(case.host), case.marker['package_sha256'],
                   case.marker['manifest'], 'option_value', '"stored"', 's:6:"commit"', *secrets):
        assert not any(secret in text for text in texts), secret


@pytest.mark.parametrize('disconnect,message', [
    ('SELECT option_value#1', 'Remote step failed: read release marker (exit status 255)'),
    ('SELECT option_value#2', 'Remote step failed: read release marker (exit status 255)'),
    ('SELECT option_value#3', 'Write outcome is unknown'),
    ('! -type d -print#1', 'Remote step failed: installed code (exit status 255)'),
    ('option get siteurl#1', 'Remote step failed: site identity (exit status 255)'),
    ('cat > #1', 'Remote step failed: save prior marker (exit status 255)')])
def test_disconnect_after_output_leaks_nothing(tmp_path, disconnect, message):
    case = Case(tmp_path)
    case.env['TEST_DISCONNECT_AFTER'] = disconnect
    result = case.run('--apply')
    assert result.returncode == 1, result.stdout
    assert message in result.stderr
    assert_private(case, result)
    assert case.stored() == (case.expected() if disconnect.endswith('#3') else case.marker)


def test_failed_mkdir_does_not_disclose_the_backup_path(tmp_path):
    case = Case(tmp_path)
    (tmp_path / 'plain-file').touch()
    backup = str(tmp_path / 'plain-file/backup')
    case.env['BIOCO_RELEASE_BACKUP_DIR'] = backup
    result = case.run('--apply')
    assert result.returncode == 1
    assert 'Remote step failed: save prior marker (exit status 1)' in result.stderr
    assert_private(case, result, backup, 'plain-file')
    assert case.stored() == case.marker


def test_logs_and_receipts_omit_the_marker_and_the_backup_path(tmp_path):
    case = Case(tmp_path)
    result = case.run('--apply')
    assert result.returncode == 0
    assert_private(case, result)
    receipt = json.loads(next((case.repo / 'output/releases').glob('*.json')).read_text())
    assert set(receipt) == {'attempt_id', 'site', 'status', 'mode', 'commit_map_sha256', 'fields', 'exceptions'}
    assert receipt['fields'] == [
        {'field': 'commit', 'old': case.old_commit, 'new': case.new_commit},
        {'field': 'previous', 'old': case.old_previous, 'new': case.new_previous}]


@pytest.mark.parametrize('scenario,message', [
    ('inside', 'inside-wordpress'), ('symlink', 'inside-wordpress'), ('markers-symlink', 'inside-wordpress'),
    ('other-site', 'inside-another-wordpress'), (0o755, 'not-owned-or-not-mode-700'),
    (0o500, 'not-owned-or-not-mode-700'), (0o1700, 'not-owned-or-not-mode-700'),
    ('markers-mode', 'not-owned-or-not-mode-700')])
def test_refuses_an_unsafe_backup_directory(tmp_path, scenario, message):
    case = Case(tmp_path)
    public = case.content / 'uploads'
    backup = tmp_path / 'private'
    if scenario == 'inside':
        backup = public
    elif scenario == 'symlink':
        backup.symlink_to(public)
    else:
        backup.mkdir(mode=0o700)
    if scenario == 'markers-symlink':
        (backup / 'markers').symlink_to(public)
    if scenario == 'other-site':
        (tmp_path / 'wp-load.php').touch()
    if scenario == 'markers-mode':
        (backup / 'markers').mkdir()
        (backup / 'markers').chmod(0o500)
    if isinstance(scenario, int):
        backup.chmod(scenario)
    case.env['BIOCO_RELEASE_BACKUP_DIR'] = str(backup)
    before = sorted(public.iterdir())
    case.refuses(message)
    assert sorted(public.iterdir()) == before


@pytest.mark.parametrize('field', ['commit', 'previous', 'staging_commit', 'rolled_back_from',
                                   'baseline_projection.source_commit', 'baseline_projection'])
def test_known_commit_fields_accept_only_full_lowercase_ids(tmp_path, field):
    case = Case(tmp_path)
    for value in ([], {}, {'sha': case.old_commit}, [case.old_commit], 7, None, '', 'A' * 40):
        parent, _, child = field.partition('.')
        # PHP stores {} and [] alike; both reach the command as [].
        case.write_marker(case.marker | {parent: {child: value} if child else value})
        name = 'baseline_projection.source_commit' if parent == 'baseline_projection' else field
        case.refuses('Marker field is not a full commit ID: ' + name)


def test_unrelated_hex_values_survive_and_unknown_commit_fields_abort(tmp_path):
    case = Case(tmp_path)
    case.marker |= {'asset_sha1': 'c' * 40, 'nested': {'commit': 'd' * 40, 'list': ['e' * 40]}}
    case.write_marker(case.marker)
    result = case.run('--apply')
    assert result.returncode == 0, result.stdout + result.stderr
    assert case.stored() == case.expected()
    for extra, field in [({'approved_commit': case.old_commit}, 'approved_commit'),
                         ({'nested': {'list': [case.old_previous]}}, 'nested.list.0')]:
        (case.host / 'marker.json').write_text(json.dumps(case.marker | extra))
        refused = case.run('--apply')
        assert refused.returncode == 1
        assert 'Unknown marker field holds a mapped commit ID: ' + field in refused.stderr
        assert case.stored() == case.marker | extra


def test_commit_map_is_ignored_by_git():
    for path in ('commit-map', 'wordpress/scripts/commit-map.txt'):
        assert subprocess.run(['git', 'check-ignore', '-q', path], cwd=ROOT).returncode == 0, path


WORKFLOWS = ROOT / '.github/workflows'


def workflow(name='rebaseline-wordpress-marker.yml'):
    # BaseLoader preserves GitHub's `on` key instead of treating it as YAML 1.1 true.
    return yaml.load((WORKFLOWS / name).read_text(), Loader=yaml.BaseLoader)


def named_step(config, name):
    job, = config['jobs'].values()
    return next(step for step in job['steps'] if step.get('name') == name)


def run_step(name, cwd, env, **values):
    """Run the real step the way the runner does; `values` replace its GitHub expressions."""
    step = named_step(workflow(), name)
    assert set(values) <= set(step['env'])
    return subprocess.run(['bash', '-e', '-c', step['run']], cwd=cwd, env=env | values,
                          text=True, capture_output=True, timeout=60)


def validate_inputs(cwd, env, runner, commit_map, site='staging', apply='false'):
    event = runner.with_name(runner.name + '-event.json')
    event.write_text(json.dumps({'inputs': {'site': site, 'commit_map': commit_map, 'apply': apply}}))
    return run_step('Validate inputs', cwd, env | {'RUNNER_TEMP': str(runner), 'GITHUB_EVENT_PATH': str(event)},
                    SITE=site, APPLY=apply)


def test_workflow_is_manual_staging_only_and_dry_run_by_default():
    config = workflow()
    assert set(config['on']) == {'workflow_dispatch'}
    inputs = config['on']['workflow_dispatch']['inputs']
    assert set(inputs) == {'site', 'commit_map', 'apply'}
    assert inputs['site']['type'] == 'choice' and inputs['site']['options'] == ['staging']
    assert inputs['apply']['type'] == 'boolean' and inputs['apply']['default'] == 'false'
    assert 'PRODUCTION_' not in json.dumps(config) and '--site=production' not in json.dumps(config)


def test_workflow_shares_the_staging_release_setup_with_fewer_permissions():
    config, release_config = workflow(), workflow('deploy-wordpress-staging.yml')
    assert config['permissions'] == {'contents': 'read'}
    job, = config['jobs'].values()
    release_job, = release_config['jobs'].values()
    assert release_config['concurrency'] == {'group': 'wordpress-staging-release', 'cancel-in-progress': 'false'}
    # A workflow-level group would apply before the ref guard.
    assert 'concurrency' not in config
    assert job['concurrency'] == {
        'group': "${{ github.ref == 'refs/heads/wordpress' && 'wordpress-staging-release'"
                 " || format('rebaseline-refused-{0}', github.run_id) }}",
        'cancel-in-progress': 'false'}
    assert 'permissions' not in job and 'continue-on-error' not in json.dumps(config)
    for key, value in {'if': "github.ref == 'refs/heads/wordpress'", 'runs-on': 'ubuntu-24.04',
                       'environment': 'staging'}.items():
        assert job[key] == release_job[key] == value
    name = 'Configure staging SSH key'
    assert named_step(config, name) == named_step(release_config, name)
    env = named_step(config, 'Re-baseline staging marker')['env']
    release_env = named_step(release_config, 'Run verified staging release')['env']
    assert set(env) == {'BIOCO_WP_HOST', 'BIOCO_WP_USER', 'BIOCO_WP_CONTENT', 'BIOCO_WP_SSH_PORT',
                        'BIOCO_RELEASE_URL', 'APPLY'}
    assert all(release_env[key] == value for key, value in env.items() if key != 'APPLY')
    actions = {step['uses'] for step in job['steps'] if 'uses' in step}
    assert actions <= {step['uses'] for step in release_job['steps'] if 'uses' in step}
    checkout = next(step for step in job['steps'] if step.get('uses', '').startswith('actions/checkout@'))
    assert checkout['with'] == {'fetch-depth': '0', 'persist-credentials': 'false'}


def test_workflow_never_evaluates_the_free_text_input():
    # An evaluated expression reaches the public log through the printed step env or script.
    expressions = re.findall(r'\$\{\{(.*?)\}\}', (WORKFLOWS / 'rebaseline-wordpress-marker.yml').read_text(), re.S)
    assert {text.strip() for text in expressions if 'input' in text or 'event' in text} == {
        'inputs.site', 'inputs.apply'}
    assert not any('commit_map' in text or 'toJSON' in text for text in expressions)
    inputs = workflow()['on']['workflow_dispatch']['inputs']
    assert [name for name, value in inputs.items() if value['type'] == 'string'] == ['commit_map']


def test_workflow_passes_values_through_env_and_checks_them_before_ssh():
    job, = workflow()['jobs'].values()
    names = [step.get('name') for step in job['steps']]
    assert all('${{' not in step.get('run', '') for step in job['steps'])
    assert names[0] == 'Validate inputs'
    assert (names.index('Fetch old commits into a separate repository')
            < names.index('Configure staging SSH key') < names.index('Re-baseline staging marker'))
    # The JSON receipt stays on the runner, as for the staging release.
    upload = named_step(workflow(), 'Upload re-baseline log')
    assert upload['with']['path'] == 'output/releases/*-rebaseline-staging-*.log'
    assert int(upload['with']['retention-days']) <= 7


@pytest.mark.parametrize('separator', [' ', '\n', ' \n\t '])
def test_workflow_writes_validated_pairs_as_commit_map(tmp_path, separator):
    ids = [character * 40 for character in 'abcd']
    runner = tmp_path / 'runner'
    runner.mkdir()
    result = validate_inputs(tmp_path, dict(os.environ), runner, separator.join(ids))
    assert result.returncode == 0, result.stdout + result.stderr
    path = runner / 'commit-map'
    assert path.read_text() == f'old new\n{ids[0]} {ids[1]}\n{ids[2]} {ids[3]}\n'
    assert path.stat().st_mode & 0o777 == 0o600


OLD, NEW = 'a' * 40, 'b' * 40


@pytest.mark.parametrize('commit_map,other', [
    ('', {}), (None, {}), (OLD, {}), (f'{OLD} {NEW} {OLD}', {}), (f'old new {OLD} {NEW}', {}),
    (f'{OLD} {NEW[:39]}', {}), (f'{OLD} {NEW}b', {}), (f'{OLD.upper()} {NEW}', {}), (f'{OLD},{NEW}', {}),
    (f'{OLD} $(touch${{IFS}}injected)', {}), ('* *', {}), (f'{OLD} {NEW} ' * 6, {}),
    (json.dumps({'commit': OLD, 'backup': '/private/poisoned.sql'}), {}),
    ('/home/poisoned/backups/markers /private/poisoned', {}), (f'{OLD} {NEW}\n::notice::poisoned x', {}),
    (f'{OLD} {NEW}', {'site': 'production'}), (f'{OLD} {NEW}', {'apply': 'yes'}), (f'{OLD} {NEW}', {'apply': ''}),
], ids=['empty', 'missing', 'single', 'odd', 'header', 'short', 'long', 'uppercase', 'comma', 'command', 'glob',
        'full-map', 'marker-json', 'backup-path', 'log-command', 'production', 'apply-yes', 'apply-empty'])
def test_workflow_rejects_malformed_inputs_without_repeating_them(tmp_path, commit_map, other):
    runner = tmp_path / 'runner'
    runner.mkdir()
    result = validate_inputs(tmp_path, dict(os.environ), runner, commit_map, **other)
    assert result.returncode == 1, result.stdout + result.stderr
    # The whole output is one fixed message from the script, so no rejected text can be in it.
    message, = result.stdout.splitlines()
    assert message.startswith('::error::') and result.stderr == ''
    assert f"fail '{message.removeprefix('::error::')}'" in named_step(workflow(), 'Validate inputs')['run']
    assert 'poisoned' not in message and OLD not in message and NEW not in message
    assert not list(runner.iterdir())
    assert {path.name for path in tmp_path.iterdir()} == {'runner', 'runner-event.json'}


@pytest.mark.parametrize('apply', ['false', 'true'])
@pytest.mark.parametrize('served', [True, False])
def test_workflow_steps_fetch_unreferenced_commits_and_run_the_command(tmp_path, apply, served):
    case = Case(tmp_path)
    runner = tmp_path / 'runner'
    runner.mkdir()
    # Like GitHub after the rewrite: the old commits exist, but no ref names them.
    git(case.old_repository, 'checkout', '-q', '--orphan', 'rewritten')
    git(case.old_repository, 'commit', '-qm', 'rewritten')
    for ref in git(case.old_repository, 'for-each-ref', '--format=%(refname)').splitlines():
        if ref != 'refs/heads/rewritten':
            git(case.old_repository, 'update-ref', '--no-deref', '-d', ref)
    git(case.old_repository, 'config', 'uploadpack.allowAnySHA1InWant', 'true')
    if not served:
        git(case.old_repository, 'reflog', 'expire', '--expire=now', '--all')
        git(case.old_repository, 'gc', '-q', '--prune=now')
    env = case.env | {'RUNNER_TEMP': str(runner), 'GITHUB_SERVER_URL': 'file://' + str(tmp_path),
                      'GITHUB_REPOSITORY': case.old_repository.name}
    pairs = f'{case.old_commit} {case.new_commit} {case.old_previous} {case.new_previous}'
    checked = validate_inputs(case.repo, env, runner, pairs, apply=apply)
    assert checked.returncode == 0, checked.stdout + checked.stderr
    fetched = run_step('Fetch old commits into a separate repository', case.repo, env, GH_TOKEN='fake-token')
    # Neither the token nor the Basic auth value built from it may be printed or stored.
    encoded = base64.b64encode(b'x-access-token:fake-token').decode()
    assert (runner / 'before-rewrite.git/config').is_file()
    for text in (fetched.stdout, fetched.stderr,
                 *(path.read_bytes().decode('latin-1') for path in runner.rglob('*') if path.is_file())):
        assert 'fake-token' not in text and encoded not in text
    if not served:
        assert fetched.returncode == 1
        assert 'GitHub did not deliver old commit ' + case.old_commit in fetched.stdout
        case.assert_no_remote_write()
        return
    assert fetched.returncode == 0, fetched.stdout + fetched.stderr
    result = run_step('Re-baseline staging marker', case.repo, env, APPLY=apply)
    assert result.returncode == 0, result.stdout + result.stderr
    log, = (case.repo / 'output/releases').glob('*-rebaseline-staging-*.log')
    for text in (result.stdout, result.stderr, log.read_text()):
        assert '/private/' not in text and str(case.host) not in text and 'package_sha256' not in text
    if apply == 'true':
        assert case.stored() == case.expected()
    else:
        assert 'rebaseline-dry-run-complete remote-mutations=0' in result.stdout
        assert case.stored() == case.marker
        case.assert_no_remote_write()
