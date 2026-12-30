"""Drive the marker re-baseline command after a simulated history rewrite."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from test_wordpress_release_package import git
from test_wordpress_staging_lease import command as release, fixture as staging_fixture


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = 'rebaseline-release-marker.py'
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
        self.new_previous = self.rewrite(self.old_previous)
        self.new_commit = self.rewrite(self.old_commit, self.new_previous)
        git(repo, 'reset', '-q', '--hard', self.new_commit)
        for ref in ('refs/heads/wordpress', 'refs/remotes/origin/wordpress'):
            git(repo, 'update-ref', ref, self.new_commit)
        shutil.copy2(ROOT / 'wordpress/scripts' / SCRIPT, repo / 'wordpress/scripts' / SCRIPT)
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
    assert f'field=commit old={case.old_commit} new={case.new_commit} proof=old-objects' in result.stdout
    assert f'field=previous old={case.old_previous} new={case.new_previous}' in result.stdout
    assert 'rebaseline-dry-run-complete remote-mutations=0' in result.stdout
    assert case.stored() == case.marker
    case.assert_no_remote_write()


def test_apply_maps_only_commit_ids_and_repeat_is_a_noop(tmp_path):
    case = Case(tmp_path)
    prior = (case.host / 'marker.json').read_text()
    result = case.run('--apply')
    assert result.returncode == 0, result.stdout + result.stderr
    assert 'rebaseline-complete commit=' + case.new_commit in result.stdout
    assert case.stored() == case.expected()
    assert list(case.stored()) == list(case.marker)
    saved = list((case.host / 'backups/markers').iterdir())
    assert [path.read_text() for path in saved] == [prior + '\n']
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
    git(repo, 'add', 'wordpress/scripts/' + SCRIPT)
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


def test_recorded_manifest_proves_the_installed_commit_without_old_objects(tmp_path):
    case = Case(tmp_path)
    case.marker.pop('previous')
    case.write_marker(case.marker)
    result = case.run('--apply', old_repository=False)
    assert result.returncode == 0, result.stdout + result.stderr
    assert 'proof=recorded-manifest' in result.stdout
    assert case.stored() == case.marker | {'commit': case.new_commit}


@pytest.mark.parametrize('scenario', ['previous', 'no-manifest'])
def test_refuses_without_proof_of_the_old_tree(tmp_path, scenario):
    case = Case(tmp_path)
    if scenario == 'no-manifest':
        case.marker.pop('previous')
        case.marker.pop('manifest')
        case.write_marker(case.marker)
    case.refuses('No proof of equal shipped files', old_repository=False)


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
    case.env['BIOCO_RELEASE_BACKUP_DIR'] = str(case.content / 'uploads')
    case.refuses('BIOCO_RELEASE_BACKUP_DIR', site='production')


@pytest.mark.parametrize('field', ['commit', 'previous', 'unknown_field'])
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
def test_refuses_a_rewrite_that_changed_shipped_files(tmp_path, changed):
    case = Case(tmp_path)
    (case.repo / CHANGED).write_text('<?php /* altered by the rewrite */\n')
    git(case.repo, 'add', CHANGED)
    altered = case.rewrite(None, tree=git(case.repo, 'write-tree'))
    mapping = {case.old_previous: case.new_previous, case.old_commit: case.new_commit}
    mapping[case.old_commit if changed == 'commit' else case.old_previous] = altered
    case.write_map(mapping)
    case.refuses('Installed code differs' if changed == 'commit' else 'Shipped files differ')


def test_replace_refs_cannot_fake_the_old_tree(tmp_path):
    case = Case(tmp_path, prune=False)
    (case.repo / CHANGED).write_text('<?php /* altered by the rewrite */\n')
    git(case.repo, 'add', CHANGED)
    altered = case.rewrite(None, tree=git(case.repo, 'write-tree'))
    git(case.repo, 'replace', case.old_previous, altered)
    case.write_map({case.old_previous: altered, case.old_commit: case.new_commit})
    case.refuses('Shipped files differ', old_repository=False)


def test_refuses_installed_or_recorded_code_that_differs(tmp_path):
    case = Case(tmp_path)
    case.write_marker(case.marker | {'manifest': 'f' * 64})
    case.refuses('Manifest recorded in the marker differs')
    case.write_marker(case.marker)
    (case.content / 'mu-plugins/bioco-core/owned.php').write_text('<?php /* drift */\n')
    case.refuses('Installed code differs')


@pytest.mark.parametrize('scenario', ['before-lease', 'before-write'])
def test_concurrent_marker_change_is_never_overwritten(tmp_path, scenario):
    case = Case(tmp_path)
    case.env.update({'TEST_CHANGE_BASELINE': '1'} if scenario == 'before-lease'
                    else {'TEST_CHANGE_MARKER_AFTER_READ': '2'})
    result = case.run('--apply')
    assert result.returncode == 1, result.stdout
    assert 'changed' in result.stderr
    assert case.stored() == {'commit': 'b' * 40}
    assert not (case.host / 'events').exists()
    assert (case.host / 'backups').exists() == (scenario == 'before-write')


def test_failed_write_keeps_the_prior_marker_and_reports_failure(tmp_path):
    case = Case(tmp_path)
    case.env['TEST_FAIL_MARKER'] = '1'
    result = case.run('--apply')
    assert result.returncode == 1
    assert case.stored() == case.marker
    receipt = json.loads(next((case.repo / 'output/releases').glob('*.json')).read_text())
    assert receipt['status'] == 'failed'
    assert receipt['prior_marker'] == case.marker


def test_commit_map_is_ignored_by_git():
    for path in ('commit-map', 'wordpress/scripts/commit-map.txt'):
        assert subprocess.run(['git', 'check-ignore', '-q', path], cwd=ROOT).returncode == 0, path
