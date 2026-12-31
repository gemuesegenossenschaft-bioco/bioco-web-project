"""A failed production release returns to the previous code by itself (#349).

Runs the canonical command, the real deploy tool and real rsync against the fake host.
A hook sees every step on production and can act before or after its N-th call.
"""
import calendar
import importlib.util
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import time
from types import SimpleNamespace

import pytest

from test_wordpress_production_promotion import installed_files, promote, real_sync_fixture
# The fixtures of the first release with a plugin that the baseline lacks.
from test_wordpress_docs_release import first_release, installed, production  # noqa: F401


class Release:
    def __init__(self, tmp_path):
        self.tmp = tmp_path
        self.values = real_sync_fixture(tmp_path)
        self.script, self.env, self.candidate, self.baseline, self.review = self.values
        self.host = tmp_path / 'prod'
        self.previous = {'commit': self.baseline, 'timestamp': '20261201T080000Z', 'smoke': 'passed'}
        self.marker(self.previous)
        self.before = installed_files(tmp_path)
        self.hooks = tmp_path / 'hooks'
        self.hooks.mkdir()
        self.wrap()

    def marker(self, value=None):
        path = self.host / 'marker.json'
        if value is not None:
            path.write_text(json.dumps(value))
        return json.loads(path.read_text())

    def wrap(self):
        bins, hook = self.tmp / 'bin', self.hooks / 'hook'
        hook.write_text(f'''#!/bin/sh
# hook <step> counts the call and acts before it; hook after <step> acts after the same call.
if [ "$1" = after ]; then name=after-$2-$(cat {self.hooks}/count-$2)
else
 n=$(($(cat {self.hooks}/count-$1 2>/dev/null || echo 0) + 1)); echo $n > {self.hooks}/count-$1
 name=before-$1-$n; echo $1-$n >> {self.hooks}/log
fi
[ ! -f {self.hooks}/$name ] || exec sh {self.hooks}/$name
''')
        real_rsync = shutil.which('rsync', path=self.env['PATH'])
        for name in ('ssh', 'wp'):
            (bins / name).rename(bins / (name + '-real'))
        (bins / 'ssh').write_text(f'''#!/bin/sh
for last; do :; done
step=
case "$*" in *prod.test*)
 case "$last" in
  *"-type f -exec sha256sum"*) step=manifest;;
  *"wp eval "*) step=fingerprint;;
  *"wp cache flush"*) step=cache;;
  *"wp bioco verify --runtime"*) step=runtime;;
  *"wp db export"*) step=backup;;
  *"wp option get bioco_release_marker"*) step=marker-read;;
 esac;;
esac
[ -n "$step" ] || exec {bins}/ssh-real "$@"
{hook} $step && {bins}/ssh-real "$@" && {hook} after $step
''')
        (bins / 'wp').write_text(f'''#!/bin/sh
case "$*" in "option update bioco_release_marker"*) ;; *) exec {bins}/wp-real "$@";; esac
{hook} marker-write && {bins}/wp-real "$@" && {hook} after marker-write
''')
        (bins / 'rsync').write_text(f'''#!/bin/sh
case "$*" in *--server*|*--dry-run*) exec {real_rsync} "$@";; esac
{hook} sync && {real_rsync} "$@" && {hook} after sync
''')
        for path in (hook, bins / 'ssh', bins / 'wp', bins / 'rsync'):
            path.chmod(0o755)
        self.env['BIOCO_TEST_HOOK'] = str(hook)

    def on(self, when, action):
        """when is before-<step>-<n> or after-<step>-<n>; the exit status of action decides the step."""
        (self.hooks / when).write_text(action + '\n')

    def log(self):
        path = self.hooks / 'log'
        return path.read_text().split() if path.exists() else []

    def run(self, **options):
        return promote(*self.values, apply=options.pop('apply', True), **options)

    def start(self, **options):
        return subprocess.Popen(
            [str(self.script), '--commit=' + self.candidate, '--expected-baseline=' + self.baseline,
             '--review-evidence=' + str(self.review), '--package-run-id=123', '--apply'], env=self.env,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            # A shell that runs the tests in the background ignores SIGINT for its children.
            preexec_fn=lambda: [signal.signal(number, signal.SIG_DFL) for number in (signal.SIGINT, signal.SIGHUP)],
            **options)

    def code(self):
        return installed_files(self.tmp)

    def assert_restored(self, returncode, stderr):
        assert returncode == 1, stderr
        assert 'Automatischer Rollback: abgeschlossen' in stderr, stderr
        assert 'Installiert: vorheriger Code ' + self.baseline in stderr
        assert 'Release-Marker: ' + self.baseline in stderr and 'Nächster Schritt: ' in stderr
        assert self.code() == self.before
        marker = self.marker()
        assert marker['commit'] == self.baseline and marker['rolled_back_from'] == self.candidate
        assert marker['verify'] == marker['smoke'] == 'passed'
        assert time.time() - calendar.timegm(time.strptime(marker['timestamp'], '%Y%m%dT%H%M%SZ')) < 120
        # Nothing was installed from the package.
        assert 'package_sha256' not in marker and 'validation_identity' not in marker


@pytest.fixture
def release(tmp_path):
    return Release(tmp_path)


KILL = 'kill -9 "$(cat {host}/holder)"; sleep 0.3'


@pytest.mark.parametrize('when', [
    'before-sync-1', 'after-sync-1', 'after-sync-5', 'after-sync-9',
    'before-manifest-3', 'after-cache-1', 'before-web-cache-1', 'after-runtime-1', 'before-smoke-1',
    'before-fingerprint-2', 'before-manifest-4',
    'before-marker-write-1', 'after-marker-write-1', 'before-marker-read-3'])
def test_failure_after_any_installation_step_restores_code_and_marker(release, when):
    release.on(when, 'exit 1')
    result = release.run()
    release.assert_restored(result.returncode, result.stderr)
    log = release.log()
    # Cache, runtime and smoke belong to the rollback, whatever ran before.
    for step in ('cache', 'web-cache', 'runtime', 'smoke'):
        assert max(i for i, name in enumerate(log) if name.startswith(step + '-')) > log.index('sync-' + (
            '10' if 'sync-10' in log else '2'))
    # Only the backup may touch the database, and nothing restores it.
    assert log.count('backup-1') == 1
    assert (release.host / 'editorial').read_text() == 'content\n'


def test_failure_before_the_installation_needs_no_rollback(release):
    release.on('before-backup-1', 'exit 1')
    result = release.run()
    assert result.returncode == 1 and 'Remote step failed: database backup' in result.stderr
    assert 'Rollback' not in result.stderr and 'sync-1' not in release.log()
    assert release.code() == release.before and release.marker() == release.previous


def test_wrong_installed_code_is_replaced_by_the_previous_code(release):
    # One file stays on the previous version although rsync reported success.
    core = Path(release.env['BIOCO_PROD_CONTENT']) / 'mu-plugins/bioco-core/owned.txt'
    old = release.tmp / 'old.txt'
    shutil.copy2(core, old)
    release.on('after-sync-9', f'cp {old} {core}')
    result = release.run()
    assert 'Deployed code manifest differs from candidate.' in result.stderr
    release.assert_restored(result.returncode, result.stderr)


def test_edits_during_release_and_rollback_survive(release):
    editorial = release.host / 'editorial'
    release.on('before-runtime-1', f'echo "saved during release" >> {editorial}')
    for step in ('sync-12', 'runtime-2', 'smoke-2'):
        release.on('before-' + step, f'echo "saved at {step}" >> {editorial}')
    result = release.run()
    assert 'Editorial data changed during code promotion.' in result.stderr
    release.assert_restored(result.returncode, result.stderr)
    assert editorial.read_text().splitlines() == [
        'content', 'saved during release', 'saved at sync-12', 'saved at runtime-2', 'saved at smoke-2']


def test_manual_rollback_still_refuses_an_edit_in_between(release):
    assert release.run().returncode == 0
    accepted = release.marker()
    release.on('before-runtime-2', f'echo later >> {release.host}/editorial')
    result = release.run(rollback=True)
    assert result.returncode == 1 and 'Editorial data changed during rollback.' in result.stderr
    assert 'Automatischer Rollback' not in result.stderr
    assert release.marker() == accepted


@pytest.mark.parametrize('when, installed_state', [
    ('before-smoke-1', 'neuer Code'), ('after-sync-1', 'gemischter Code'), ('after-sync-10', 'gemischter Code'),
    ('before-runtime-2', 'vorheriger Code')])
def test_lost_lease_stops_every_write_and_reports_the_state(release, when, installed_state):
    if when in ('after-sync-10', 'before-runtime-2'):
        release.on('before-smoke-1', 'exit 1')
    at_loss = release.tmp / 'at-loss'
    release.on(when, f'cp -r {release.host}/site {at_loss}; ' + KILL.format(host=release.host))
    result = release.run()
    assert result.returncode == 1
    assert 'Production server lease was lost.' in result.stderr
    assert 'Ohne Sperre hat der Lauf nichts mehr geschrieben.' in result.stderr
    assert 'Installiert: ' + installed_state in result.stderr, result.stderr
    assert 'Release-Marker: ' + release.baseline in result.stderr
    content = at_loss / 'wp-content'
    assert release.code() == {path.relative_to(content).as_posix(): path.read_bytes()
                              for path in content.rglob('*') if path.is_file()}
    step = when.split('-', 1)[1]
    after = release.log()[release.log().index(step) + 1:]
    assert set(name.rsplit('-', 1)[0] for name in after) <= {'manifest', 'marker-read'}, after
    assert release.marker() == release.previous


def test_failed_rollback_names_installed_code_and_next_step(release):
    release.on('before-smoke-1', 'exit 1')
    release.on('before-sync-10', 'exit 1')
    result = release.run()
    assert result.returncode == 1
    assert 'Automatischer Rollback: gescheitert' in result.stderr
    assert 'Installiert: neuer Code ' + release.candidate in result.stderr
    assert 'Release-Marker: ' + release.baseline in result.stderr
    assert 'eigener Freigabe' in result.stderr and '--rollback' in result.stderr
    assert release.marker() == release.previous
    # The named next step works.
    manual = release.run(rollback=True)
    assert manual.returncode == 0, manual.stderr
    assert release.code() == release.before and release.marker()['commit'] == release.baseline


def test_failed_check_after_the_rollback_does_not_skip_the_others(release):
    release.on('before-web-cache-1', 'exit 1')
    release.on('before-cache-2', 'exit 1')
    result = release.run()
    assert result.returncode == 1
    assert 'Automatischer Rollback: gescheitert: cache flush' in result.stderr
    assert 'Der Code stimmt; gescheiterte Prüfung klären' in result.stderr
    assert [name for name in release.log() if name in ('cache-2', 'web-cache-2', 'runtime-1', 'smoke-1')] == [
        'cache-2', 'web-cache-2', 'runtime-1', 'smoke-1']
    assert release.code() == release.before and release.marker() == release.previous


def test_rollback_by_hand_repeats_checks_that_the_automatic_one_missed(release):
    for step in ('before-smoke-1', 'before-cache-2', 'before-web-cache-2'):
        release.on(step, 'exit 1')
    failed = release.run()
    assert failed.returncode == 1 and 'Der Code stimmt' in failed.stderr
    release.on('before-web-cache-3', 'exit 1')
    assert release.run(rollback=True).returncode == 1
    again = release.run(rollback=True)
    assert again.returncode == 0 and 'rollback-already-baseline checks=passed' in again.stdout, again.stderr
    assert {'cache-4', 'web-cache-4'} <= set(release.log())
    # Then the final comparison reads code twice and the marker.
    assert release.log()[-4].startswith('smoke-') and 'sync-19' not in release.log()
    assert release.marker() == release.previous


@pytest.mark.parametrize('change, message', [
    ("echo later > {core}/owned.txt", 'gemischter Code'),
    ("echo null > {host}/marker.json", 'Release-Marker: beschädigt')], ids=['code', 'marker'])
def test_repeated_checks_end_with_the_final_comparison(release, change, message):
    core = Path(release.env['BIOCO_PROD_CONTENT']) / 'mu-plugins/bioco-core'
    release.on('before-smoke-1', change.format(core=core, host=release.host))
    result = release.run(rollback=True)
    assert result.returncode == 1 and 'checks=passed' not in result.stdout
    assert 'Rollback von Hand: gescheitert' in result.stderr and message in result.stderr, result.stderr
    assert 'Nächster Schritt: bioco.ch sofort prüfen.' in result.stderr


def test_bootstrap_does_not_accept_a_stored_null(release):
    (release.host / 'marker.json').write_text('null')
    release.review.write_text(json.dumps(json.loads(release.review.read_text()) | {'bootstrap_baseline': True}))
    result = release.run(bootstrap=True)
    assert result.returncode == 1 and 'A valid accepted release marker is required.' in result.stderr
    assert not (release.host / 'lock').exists()


def test_deploy_tool_failure_after_the_last_file_still_resets_the_caches(release):
    release.on('before-smoke-1', 'exit 1')
    release.on('after-sync-18', 'exit 1')
    result = release.run()
    assert result.returncode == 1 and 'Automatischer Rollback: gescheitert: code: ' in result.stderr
    assert 'Der Code stimmt' in result.stderr
    assert {'cache-2', 'web-cache-2', 'runtime-2', 'smoke-2'} <= set(release.log())
    assert release.code() == release.before and release.marker() == release.previous


@pytest.mark.parametrize('kind', ['file', 'symlink'])
def test_rollback_leaves_unreviewed_code_to_a_person(release, kind):
    foreign = Path(release.env['BIOCO_PROD_CONTENT']) / 'themes/bioco/foreign.php'
    release.on('before-runtime-1', f'echo foreign > {foreign}' if kind == 'file' else f'ln -s {release.tmp} {foreign}')
    result = release.run()
    assert result.returncode == 1 and 'Automatischer Rollback: gescheitert' in result.stderr
    assert ('themes/bioco/foreign.php' if kind == 'file' else 'Symlink or special file in installed owned code') in result.stderr
    assert 'Zuerst klären, woher die unbekannten Dateien' in result.stderr
    assert result.stderr.index('Zuerst klären') < result.stderr.index('--rollback')
    assert os.path.lexists(foreign) and 'sync-10' not in release.log()
    assert release.marker() == release.previous


def test_leftover_of_an_interrupted_transfer_does_not_block_the_rollback(release):
    core = Path(release.env['BIOCO_PROD_CONTENT']) / 'mu-plugins/bioco-core'
    release.on('after-sync-1', f'echo half > {core}/.owned.txt.Ab12Cd; exit 1')
    result = release.run()
    release.assert_restored(result.returncode, result.stderr)


def test_late_marker_command_cannot_overwrite_the_restored_marker(release):
    """The session answers after the timeout and stores the new marker while the rollback runs."""
    release.on('before-marker-write-1', 'sleep 17')
    result = release.run()
    assert 'server lease did not respond' in result.stderr
    release.assert_restored(result.returncode, result.stderr)
    assert 'marker-write-3' in release.log()


def test_unreadable_marker_is_overwritten_not_taken_for_granted(release):
    release.on('after-marker-write-1', 'exit 1')  # Stored, but reported as failed.
    release.on('before-marker-read-3', 'exit 1')
    release.on('before-marker-read-4', 'exit 1')
    result = release.run()
    assert result.returncode == 1 and 'Automatischer Rollback: gescheitert: release marker' in result.stderr
    assert 'Release-Marker: unbekannt' in result.stderr
    assert release.code() == release.before and release.marker() == release.previous


def test_failed_bootstrap_read_is_not_an_absent_marker(release):
    (release.host / 'marker.json').unlink()
    release.review.write_text(json.dumps(json.loads(release.review.read_text()) | {'bootstrap_baseline': True}))
    preview = release.run(apply=False, bootstrap=True)
    assert preview.returncode == 0 and '"previous_marker": null' in preview.stdout, preview.stderr
    # WP-CLI cannot read the production database.
    wp = release.tmp / 'bin/wp'
    wp.write_text(wp.read_text().replace(
        '#!/bin/sh', '#!/bin/sh\ncase "$BIOCO_TEST_HOST:$*" in */prod:"option get bioco"*|*/prod:"option list"*) exit 1;; esac', 1))
    refused = release.run(bootstrap=True)
    assert refused.returncode == 1 and 'read release marker' in refused.stderr
    assert not (release.host / 'lock').exists()


def test_empty_option_list_is_not_an_absent_marker(release):
    (release.host / 'marker.json').unlink()
    release.review.write_text(json.dumps(json.loads(release.review.read_text()) | {'bootstrap_baseline': True}))
    release.env['TEST_FAIL_OPTION_LIST'] = '1'
    refused = release.run(apply=False, bootstrap=True)
    assert refused.returncode == 1 and 'read release marker' in refused.stderr


def test_change_after_the_last_check_is_not_reported_as_complete(release):
    core = Path(release.env['BIOCO_PROD_CONTENT']) / 'mu-plugins/bioco-core/owned.txt'
    release.on('before-smoke-1', 'exit 1')
    # The last read, after the rollback marker was written.
    release.on('before-manifest-7', f'echo later > {core}')
    result = release.run()
    assert 'manifest-8' not in release.log()
    assert result.returncode == 1 and 'Automatischer Rollback: gescheitert' in result.stderr, result.stderr
    assert 'gemischter Code' in result.stderr and 'abgeschlossen' not in result.stderr


OLD, NEW = 'a' * 40, 'b' * 40


def fail():
    raise RuntimeError('unreadable')


@pytest.mark.parametrize('marker', [OLD, NEW, 'c' * 40, 'keiner', 'unbekannt', 'beschädigt'])
@pytest.mark.parametrize('code', ['vorheriger', 'neuer', 'gemischter', 'unbekannt'])
@pytest.mark.parametrize('failed', [False, True])
def test_final_state_decides_the_whole_report(monkeypatch, code, marker, failed):
    scripts = Path(__file__).parents[1] / 'wordpress/scripts'
    monkeypatch.syspath_prepend(str(scripts))
    spec = importlib.util.spec_from_file_location('release_production', scripts / 'release-wordpress-production.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    baseline, candidate = {'a.php': '1', 'b.php': '1'}, {'a.php': '2', 'b.php': '2'}
    installed_code = {'vorheriger': baseline, 'neuer': candidate, 'gemischter': {'a.php': '1', 'b.php': '2'}}
    prod = SimpleNamespace(
        lease=SimpleNamespace(require=lambda: None),
        manifest=lambda: installed_code[code] if code in installed_code else fail(),
        marker=lambda bootstrap: fail() if marker == 'unbekannt' else None if marker == 'keiner'
        else {'note': 'no commit'} if marker == 'beschädigt' else {'commit': marker})
    problems = [('smoke: ', RuntimeError('failed'))] if failed else []
    done, report = module.final_report(prod, 'Automatischer Rollback', NEW, OLD, baseline, candidate,
                                       RuntimeError('cause'), problems)
    action = report.split('Nächster Schritt: ')[1]
    complete = code == 'vorheriger' and marker == OLD and not failed
    assert done == complete
    assert ('Rollback: abgeschlossen' in report) == complete
    assert ('neuen Release' in action) == complete
    assert ('Rollback: gescheitert' in report) != complete
    assert 'Installiert: ' + code in report and 'Release-Marker: ' + marker in report
    if complete:
        return
    assert ('auf dem Server lesen' in action) == ('unbekannt' in (code, marker))
    if 'unbekannt' not in (code, marker):
        assert ('fremden Marker' in action) == (marker == 'c' * 40)
        assert ('Der Code stimmt' in action) == (code == 'vorheriger' and marker == OLD)
        assert ('--rollback' in action) == (marker != 'c' * 40 and (code, marker) != ('vorheriger', OLD))
        assert ('--bootstrap-baseline' in action) == (marker == 'keiner')
        assert ('Marker klären' in action) == (marker == 'beschädigt')


@pytest.mark.parametrize('stored', [
    '{"note": "no commit"}', '{"commit": null}', '{"commit": "short"}', '{"commit": 5}', '{}', '[]', '["a"]',
    '""', '"text"', '5', '0', 'true', 'null'])
def test_damaged_marker_is_not_reported_as_absent(release, stored):
    # Another writer damages it after the automatic rollback has written its own.
    release.on('before-smoke-1', 'exit 1')
    release.on('before-manifest-7', f"echo '{stored}' > {release.host}/marker.json")
    result = release.run()
    assert result.returncode == 1 and 'Release-Marker: beschädigt' in result.stderr, result.stderr
    assert 'Marker klären' in result.stderr and '--bootstrap-baseline' not in result.stderr


@pytest.mark.parametrize('stored', [None, 'false'], ids=['valid-marker', 'stored-false'])
def test_failed_marker_read_is_unknown_even_if_the_list_names_it(release, stored):
    release.on('before-smoke-1', 'exit 1')
    # WP-CLI reports a stored false like an error, so both cases look the same.
    failing = f'echo false > {release.host}/marker.json' if stored else f': > {release.tmp}/fail-get'
    release.on('before-manifest-7', failing)
    wp = release.tmp / 'bin/wp'
    wp.write_text(wp.read_text().replace(
        '#!/bin/sh', f'#!/bin/sh\ncase "$*" in "option get bioco"*) [ ! -e {release.tmp}/fail-get ] || exit 1;; esac', 1))
    result = release.run()
    assert result.returncode == 1 and 'Release-Marker: unbekannt' in result.stderr, result.stderr
    assert 'auf dem Server lesen' in result.stderr and '--bootstrap-baseline' not in result.stderr
    if not stored:
        assert release.marker()['commit'] == release.baseline


def test_leftover_after_a_lost_lease_must_be_clarified_first(release):
    core = Path(release.env['BIOCO_PROD_CONTENT']) / 'mu-plugins/bioco-core'
    release.on('after-sync-1', f'echo half > {core}/.owned.txt.Ab12Cd; ' + KILL.format(host=release.host))
    result = release.run()
    assert result.returncode == 1 and '.owned.txt.Ab12Cd' in result.stderr
    assert result.stderr.index('Zuerst klären, woher') < result.stderr.index('--rollback')


def test_special_file_in_owned_code_stops_like_a_symlink(release):
    pipe = Path(release.env['BIOCO_PROD_CONTENT']) / 'themes/bioco/pipe'
    os.mkfifo(pipe)
    result = release.run()
    assert result.returncode == 1 and 'special file in installed owned code' in result.stderr
    assert not (release.host / 'lock').exists()


def test_signal_does_not_wait_for_the_marker_answer(release):
    started, done, late = (release.tmp / name for name in ('started', 'done', 'late'))
    release.on('before-marker-write-1', f': > {started}; sleep 8')
    release.on('after-marker-write-1', f': > {done}')
    release.on('before-sync-10', f'[ ! -e {done} ] || : > {late}')
    process = release.start()
    try:
        wait_for(started, process)
        process.send_signal(signal.SIGTERM)
        stderr = process.communicate(timeout=60)[1]
    finally:
        process.kill()
        process.wait()
    assert 'Interrupted by SIGTERM.' in stderr
    assert done.exists() and not late.exists(), 'the rollback waited for the answer'
    # The late answer belongs to the abandoned marker, not to the restoring one.
    release.assert_restored(process.returncode, stderr)


def test_first_marked_release_records_the_baseline_after_a_rollback(release):
    (release.host / 'marker.json').unlink()
    release.review.write_text(json.dumps(json.loads(release.review.read_text()) | {'bootstrap_baseline': True}))
    release.on('after-marker-write-1', 'exit 1')
    result = release.run(bootstrap=True)
    assert result.returncode == 1 and 'Automatischer Rollback: abgeschlossen' in result.stderr, result.stderr
    assert release.code() == release.before
    assert release.marker()['commit'] == release.baseline
    assert release.marker()['rolled_back_from'] == release.candidate


def test_rollback_marker_is_a_valid_baseline_for_release_and_rollback(release):
    release.on('before-smoke-1', 'exit 1')
    result = release.run()
    release.assert_restored(result.returncode, result.stderr)
    marker = release.marker()
    already = release.run(rollback=True, apply=False)
    assert already.returncode == 0 and 'rollback-already-baseline remote-mutations=0' in already.stdout
    assert release.marker() == marker
    again = release.run()
    assert again.returncode == 0, again.stderr
    assert release.marker()['commit'] == release.candidate and 'rolled_back_from' not in release.marker()
    back = release.run(rollback=True)
    assert back.returncode == 0, back.stderr
    assert release.code() == release.before
    # Both ways back write the same fields.
    assert release.marker().keys() == marker.keys()


@pytest.mark.parametrize('when', ['before-marker-write-1', 'after-marker-write-1', 'before-marker-write-2', 'after-marker-write-2'])
def test_failed_rollback_marker_still_names_the_previous_commit(release, when):
    release.on('before-smoke-1', 'exit 1')
    release.on(when, 'exit 1')
    result = release.run()
    assert result.returncode == 1 and 'Automatischer Rollback: gescheitert' in result.stderr
    assert 'Installiert: vorheriger Code' in result.stderr and 'Der Code stimmt' in result.stderr
    assert release.code() == release.before and release.marker()['commit'] == release.baseline


def wait_for(path, process):
    deadline = time.monotonic() + 60
    while not path.exists() and time.monotonic() < deadline:
        assert process.poll() is None, process.communicate()
        time.sleep(0.02)
    assert path.exists()


@pytest.mark.parametrize('number', [signal.SIGINT, signal.SIGTERM, signal.SIGHUP])
@pytest.mark.parametrize('step', ['sync-5', 'smoke-1'])
def test_signal_takes_the_same_way_back(release, number, step):
    started, second = release.tmp / 'started', release.tmp / 'second'
    release.on('before-' + step, f': > {started}; sleep 30')
    release.on('before-runtime-' + ('1' if step == 'sync-5' else '2'), f': > {second}; sleep 1')
    process = release.start()
    try:
        wait_for(started, process)
        process.send_signal(number)
        # GitHub sends SIGTERM after SIGINT. It must not stop the running rollback.
        wait_for(second, process)
        process.send_signal(signal.SIGTERM)
        process.send_signal(signal.SIGINT)
        stderr = process.communicate(timeout=60)[1]
    finally:
        process.kill()
        process.wait()
    assert 'Interrupted by ' + number.name in stderr
    release.assert_restored(process.returncode, stderr)


def test_signal_before_the_installation_writes_no_code(release):
    started = release.tmp / 'started'
    release.on('before-backup-1', f': > {started}; sleep 30')
    process = release.start()
    try:
        wait_for(started, process)
        process.send_signal(signal.SIGTERM)
        stderr = process.communicate(timeout=60)[1]
    finally:
        process.kill()
        process.wait()
    assert process.returncode == 1 and 'Interrupted by SIGTERM.' in stderr
    assert 'sync-1' not in release.log() and release.marker() == release.previous


def test_closed_output_does_not_stop_the_rollback(release):
    """Ctrl-C also ends the tee behind the release."""
    started = release.tmp / 'started'
    release.on('before-smoke-1', f': > {started}; sleep 30')
    process = release.start()
    try:
        wait_for(started, process)
        process.stdout.close()
        process.stderr.close()
        process.send_signal(signal.SIGINT)
        assert process.wait(timeout=60) != 0
    finally:
        process.kill()
        process.wait()
    assert release.code() == release.before and 'smoke-2' in release.log()
    assert release.marker()['rolled_back_from'] == release.candidate


@pytest.mark.parametrize('apply', [False, True])
def test_impossible_rollback_stops_before_the_production_lease(release, apply):
    uploads = Path(release.env['BIOCO_PROD_CONTENT']) / 'uploads'
    uploads.rmdir()
    result = release.run(apply=apply)
    assert result.returncode == 1 and 'Automatic rollback is impossible' in result.stderr, result.stderr
    assert not (release.host / 'lock').exists()
    assert not {'backup-1', 'sync-1'} & set(release.log())
    assert release.code() == release.before


def test_preview_names_the_baseline_of_the_automatic_rollback(release):
    result = release.run(apply=False)
    assert result.returncode == 0, result.stderr
    preview = next(json.loads(line) for line in result.stdout.splitlines() if line.startswith('{"automatic'))
    assert preview['automatic_rollback_to'] == release.baseline
    assert not (release.host / 'lock').exists() and 'sync-1' not in release.log()


def test_success_needs_no_rollback(release):
    result = release.run()
    assert result.returncode == 0, result.stderr
    assert release.marker()['commit'] == release.candidate
    assert 'sync-10' not in release.log() and 'Rollback' not in result.stderr


def test_first_release_of_a_later_plugin_is_removed_again(production, tmp_path):  # noqa: F811
    promote_docs, host, baseline, candidate = production
    before = installed(host)
    hook = tmp_path / 'before-check'
    # After the new plugin is installed, someone saves: the fingerprint differs.
    hook.write_text(f'#!/bin/sh\n[ ! -d {host}/site/wp-content/mu-plugins/bioco-docs ] || echo saved > {host}/editorial\n')
    hook.chmod(0o755)
    result = promote_docs('--apply')
    assert result.returncode == 1 and 'Automatischer Rollback: abgeschlossen' in result.stderr, result.stderr
    assert installed(host) == before
    assert not (host / 'site/wp-content/mu-plugins/bioco-docs').exists()
    marker = json.loads((host / 'marker.json').read_text())
    assert marker['commit'] == baseline and marker['rolled_back_from'] == candidate
    assert (host / 'editorial').read_text() == 'saved\n'


@pytest.mark.parametrize('name, removed', [('.bioco-docs.php.Ab12Cd', True), ('.foreign.php.Ab12Cd', False)])
def test_only_own_transfer_leftovers_of_a_later_plugin_are_removed(production, tmp_path, name, removed):  # noqa: F811
    promote_docs, host, _, _ = production
    docs = host / 'site/wp-content/mu-plugins/bioco-docs'
    before = installed(host)
    hook = tmp_path / 'before-check'
    hook.write_text(f'#!/bin/sh\n[ ! -d {docs} ] || echo half > {docs}/{name}\n')
    hook.chmod(0o755)
    result = promote_docs('--apply')
    assert result.returncode == 1
    if removed:
        assert 'Automatischer Rollback: abgeschlossen' in result.stderr, result.stderr
        assert installed(host) == before and not docs.exists()
    else:
        assert 'Zuerst klären' in result.stderr and (docs / name).is_file()


@pytest.mark.parametrize('command, entry, repeated', [
    ('mkfifo {docs}/pipe', 'pipe', 'rollback-complete'),
    ('echo changed > {docs}/bioco-docs.php', 'bioco-docs.php', 'rollback-already-baseline'),  # The fixture has only this file.
    ('mv {docs} {tmp}/moved; ln -s {tmp}/moved {docs}', '', 'rollback-already-baseline')],
    ids=['special-file', 'changed-file', 'symlink-as-directory'])
def test_way_back_of_adr_0011_after_a_refused_automatic_rollback(production, tmp_path, command, entry, repeated):  # noqa: F811
    promote_docs, host, baseline, _ = production
    before = installed(host)
    docs, loader = (host / 'site/wp-content/mu-plugins' / name for name in ('bioco-docs', 'bioco-mu-loader.php'))
    hook = tmp_path / 'before-check'
    # The release fails on a changed text. The entry appears once the older code is back.
    hook.write_text(f'''#!/bin/sh
if grep -q bioco-docs {loader}; then echo saved > {host}/editorial; exit; fi
[ ! -d {docs} ] || [ -L {docs} ] || [ ! -f {host}/editorial ] || grep -q content {host}/editorial || {{ {command.format(docs=docs, tmp=tmp_path)}; }}
''')
    hook.chmod(0o755)
    (host / 'events').write_text('')
    failed = promote_docs('--apply')
    assert failed.returncode == 1 and 'Automatischer Rollback: gescheitert' in failed.stderr, failed.stderr
    assert 'beiseitelegen (ADR 0011). Erst danach mit eigener Freigabe' in failed.stderr
    assert os.path.lexists(docs / entry if entry else docs) and 'bioco-docs' not in loader.read_text()
    # The older code is live, so its caches are fresh and it is verified.
    assert (host / 'events').read_text().split().count('cache') == 2
    assert 'step=rollback-web-cache' in failed.stdout and 'step=rollback-smoke' in failed.stdout
    assert json.loads((host / 'marker.json').read_text())['commit'] == baseline

    hook.unlink()
    (docs / entry if entry else docs).rename(tmp_path / 'preserved')
    again = promote_docs('--rollback', '--apply')
    assert again.returncode == 0 and repeated in again.stdout, again.stdout + again.stderr
    assert installed(host) == before and (not os.path.lexists(docs) or not list(docs.iterdir()))
    assert json.loads((host / 'marker.json').read_text())['commit'] == baseline


def test_workflow_passes_a_cancellation_to_the_release():
    """GitHub signals only the first process of a step; a waiting shell would keep it."""
    workflow = (Path(__file__).parents[1] / '.github/workflows/deploy-wordpress-production.yml').read_text()
    assert 'exec wordpress/scripts/release-wordpress-production.py' in workflow
