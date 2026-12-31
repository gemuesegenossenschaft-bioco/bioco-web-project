#!/usr/bin/env python3
"""Fixed-profile, code-only WordPress production promotion. Never imports content."""
import argparse
from contextlib import redirect_stderr, redirect_stdout, suppress
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shlex
import signal
import subprocess
import sys
import tempfile

from wordpress_containment import ContainmentPolicy, protected_files
from wordpress_installation import DamagedMarker, Installation, UnreviewedCode, require_programs
from wordpress_release import (ADDED_LATER, ROOT, SHA, digest, directory_files, file_manifest, git,
                               installed_paths, owned_files, package_module, synced_files)
from wordpress_staging_lease import run_guarded, staging_lease

SITE = 'https://bioco.ch'
STAGE = 'https://staging.bioco.ch'
REPO = 'gemuesegenossenschaft-bioco/bioco-web-project'
WEB_CACHE = ROOT / 'wordpress/scripts/flush-wordpress-web-opcache.sh'
SMOKE = ROOT / 'tests/wordpress-staging-render-gate.sh'


def fail(message):
    raise RuntimeError(message)


def utc_stamp():
    return datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')


def github(*args):
    return json.loads(subprocess.run([os.environ.get('BIOCO_PRODUCTION_GH_BIN', 'gh'), *args], cwd=ROOT,
                                     text=True, capture_output=True, check=True).stdout)


def extract_baseline(commit, directory):
    """Write the blobs behind the manifest; git archive would apply export attributes."""
    for name, item in owned_files(commit, accepted=True).items():
        path = directory / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(item['data'])
        path.chmod(item['mode'])
    name = 'wordpress/scripts/deploy-wp-code.sh'
    if not git('ls-tree', commit, '--', name).startswith('100755 blob '):
        fail('Baseline has no owned-code deploy tool.')
    script = directory / name
    script.parent.mkdir(parents=True)
    script.write_bytes(git('show', commit + ':' + name, binary=True))
    script.chmod(0o700)
    return script


def review_evidence(path, commit, baseline, bootstrap=False, containment_hash=None):
    if path.stat().st_mode & 0o077:
        fail('Private review evidence must be mode 0600.')
    data = json.loads(path.read_text())
    if data.get('containment_evidence_sha256') != containment_hash:
        fail('Review evidence does not bind the containment policy.')
    match = re.fullmatch(
        r'https://github\.com/gemuesegenossenschaft-bioco/bioco-web-project/pull/([0-9]+)#(issuecomment|pullrequestreview|discussion_r)-([0-9]+)',
        data.get('review_url', ''))
    if data.get('commit') != commit or data.get('accepted_baseline') != baseline \
            or data.get('coderabbit_agreed') is not True or data.get('blocking_findings') != [] \
            or not match or not isinstance(data.get('review_pr'), int) \
            or int(match[1]) != data['review_pr']:
        fail('Review evidence does not match this candidate and accepted baseline.')
    if bootstrap and data.get('bootstrap_baseline') is not True:
        fail('Initial unmarked baseline requires explicit review evidence.')
    pr = github('pr', 'view', str(data['review_pr']), '-R', REPO,
                '--json', 'state,baseRefName,mergeCommit,statusCheckRollup')
    if pr.get('state') != 'MERGED' or pr.get('baseRefName') != 'wordpress' \
            or (pr.get('mergeCommit') or {}).get('oid') != commit:
        fail('Reviewed PR does not identify this merged WordPress commit.')
    checks = {row.get('name'): row.get('conclusion') for row in pr.get('statusCheckRollup', [])
              if row.get('__typename') == 'CheckRun'}
    required = {'WordPress tests', 'WordPress PHP and shell lint',
                'WordPress generation and conformance'}
    if git('ls-tree', commit, '--', *ADDED_LATER):
        required.add('WordPress documentation')
    if any(checks.get(name) != 'SUCCESS' for name in required):
        fail('Required reviewed PR checks did not all pass.')
    kind, identifier = match[2], match[3]
    endpoint = ('issues/comments/' + identifier if kind == 'issuecomment' else
                'pulls/' + str(data['review_pr']) + '/reviews/' + identifier if kind == 'pullrequestreview' else
                'pulls/comments/' + identifier)
    review = github('api', 'repos/' + REPO + '/' + endpoint)
    if (review.get('user') or {}).get('login', '').lower() not in ('coderabbitai[bot]', 'coderabbitai'):
        fail('Linked CodeRabbit evidence is not authored by CodeRabbit.')
    return digest(data)


def local_guard(commit, baseline):
    package_module().clean_candidate(commit)
    if git('rev-parse', 'refs/remotes/origin/wordpress') != commit:
        fail('Candidate is not the known origin/wordpress tip; fetch and review again.')
    git('merge-base', '--is-ancestor', baseline, commit)


def source_manifest(files):
    return installed_paths(file_manifest(synced_files(files)))


def step(prod, name, argv, **env):
    print('step=' + name, flush=True)
    print(run_guarded(argv, env=prod.env | env, cwd=ROOT, lease=prod.lease,
                      diagnostic=True), end='', flush=True)


def deploy(prod, name, script, *, apply=True, **env):
    step(prod, name, [str(script), '--host=' + prod.host, '--user=' + prod.user,
                      '--wp-content=' + prod.content, '--ssh-port=' + prod.port,
                      *(['--apply'] if apply else [])], **env)


def checks(prod, prefix=''):
    """What follows every code change, in this order."""
    return [('cache flush', lambda: prod.wp('cache flush', label='cache flush', diagnostic=True)),
            ('web-cache', lambda: step(prod, prefix + 'web-cache', [str(WEB_CACHE)])),
            ('runtime verification', lambda: prod.wp('bioco verify --runtime', label='runtime verification',
                                                     diagnostic=True)),
            ('smoke', lambda: step(prod, prefix + 'smoke', [str(SMOKE)]))]


def interrupted_transfer(path, candidate_manifest):
    """rsync writes .name.XXXXXX next to the file it installs; both returning steps may delete a leftover."""
    match = re.fullmatch(r'(.+/)\.([^/]+)\.[A-Za-z0-9]{6}', path)
    return bool(match) and match[1] + match[2] in candidate_manifest


def remove_later_plugins(prod, baseline_manifest, candidate_manifest):
    """The deploy tool of an older baseline does not know plugins added after it."""
    for added in ADDED_LATER.values():
        if any(path.startswith(added + '/') for path in baseline_manifest):
            continue
        # Read again under the lease. This also refuses symlinks.
        if any((path + '/').startswith(added + '/') and value != candidate_manifest.get(path)
               and not interrupted_transfer(path, candidate_manifest) for path, value in prod.manifest().items()):
            raise UnreviewedCode('Rollback refuses to remove unreviewed files in ' + added + '.')
        # The manifest lists regular files only. Anything else that is no directory stays.
        path = shlex.quote(prod.content + '/' + added)
        # Inside the locked session: a removal that outlives the connection keeps the lock.
        status = prod.lease.execute(
            f'set -eu; if [ -L {path} ] || {{ [ -e {path} ] && [ ! -d {path} ]; }}; then exit 3; fi; '
            f'[ -d {path} ] || exit 0; other=$(find {path} ! -type f ! -type d -print); '
            f'[ -z "$other" ] || exit 3; rm -rf -- {path}')
        if status == 3:
            raise UnreviewedCode('Rollback refuses to remove ' + added + ': it holds more than files and directories.')
        if status:
            fail('Remote step failed: remove later plugin (exit status ' + str(status) + ').')


def prepare_restore(directory, baseline_sha, baseline_manifest, policy):
    """Extract the exact baseline and return its deploy tool."""
    script = extract_baseline(baseline_sha, directory)
    if policy: policy.sanitize(directory)
    if source_manifest(directory_files(directory)) != baseline_manifest:
        fail('Private rollback extraction differs from its reviewed manifest.')
    return script


def restore_code(prod, script, baseline_manifest, candidate_manifest):
    deploy(prod, 'rollback-code-sync', script, BIOCO_RELEASE_ROLLBACK='1')
    remove_later_plugins(prod, baseline_manifest, candidate_manifest)
    if prod.manifest() != baseline_manifest: fail('Rollback code manifest differs from baseline.')


def publish_rollback(prod, candidate_sha, baseline_sha, baseline_manifest, policy, fingerprint):
    """The accepted commit stays the baseline; rolled_back_from names the withdrawn candidate."""
    receipt = {'commit': baseline_sha, 'rolled_back_from': candidate_sha, 'timestamp': utc_stamp(),
        'manifest': digest(baseline_manifest), 'editorial_fingerprint': fingerprint,
        'verify': 'passed', 'smoke': 'passed'}
    if policy: receipt['baseline_projection'] = policy.receipt()
    prod.publish_marker(receipt)


def unreviewed(current, *manifests):
    return sorted(path for path, value in current.items()
                  if all(value != manifest.get(path) for manifest in manifests))


def on_abort(handler):
    """Handlers do not reach child processes, unlike SIG_IGN. Keep what nohup ignores ignored."""
    for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        if signal.getsignal(number) is not signal.SIG_IGN:
            signal.signal(number, handler)


def verify_baseline(prod, baseline_manifest, policy):
    if prod.manifest() != baseline_manifest: fail('Rollback code changed during verification.')
    if policy: policy.verify_remote(prod)


def run_all(prod, steps, problems):
    """A failed marker or object cache must not skip the web cache reset. A lost lease ends it."""
    for name, check in steps:
        try:
            check()
        except Exception as problem:
            prod.lease.require()
            problems.append((name + ': ', problem))


def final_report(prod, title, commit, baseline_sha, baseline, candidate, error, problems, *, bootstrap=False):
    """Read code and marker once more. Return whether both are the previous ones, and the message."""
    lost = False
    try:
        prod.lease.require()
    except RuntimeError:
        prod.lease, lost = None, True  # Reading stays allowed.
    same = unread = False
    clarify = any(isinstance(problem, UnreviewedCode) for _, problem in problems)
    try:
        current = prod.manifest()
        # Without exception: a rollback by hand also refuses the rest of an interrupted transfer.
        unknown = unreviewed(current, baseline, candidate)
        clarify = clarify or bool(unknown)
        same = current == baseline
        different = sum(current.get(path) != baseline.get(path) for path in current.keys() | baseline.keys())
        code = ('vorheriger Code ' + baseline_sha if same else
                'neuer Code ' + commit if current == candidate else
                f'gemischter Code, {different} Dateien weichen vom vorherigen Stand {baseline_sha} ab')
        if unknown:
            code += ' (unbekannt: ' + ', '.join(unknown[:5]) + ')'
    except UnreviewedCode as problem:
        code, clarify = 'unbekannt, ' + str(problem).rstrip('.'), True
    except Exception:
        unread = True
        code = 'unbekannt, der Server liess sich nicht lesen'
    try:
        stored = prod.marker(bootstrap=True)
        marker = 'keiner' if stored is None else stored.get('commit') or 'beschädigt'
    except DamagedMarker:
        marker = 'beschädigt'
    except Exception:
        marker = 'unbekannt'
    # What is installed now decides, not only the checks before it.
    complete = not problems and same and marker == baseline_sha
    if complete:
        result = 'abgeschlossen, Cache, Laufzeitprüfung und Smoke-Test bestanden'
        action = 'Ursache beheben, dann einen neuen Release prüfen und freigeben lassen.'
    else:
        result = 'gescheitert: ' + (
            ' | '.join(name + (str(problem) or repr(problem)) for name, problem in problems)
            or 'Code oder Marker entsprechen am Schluss nicht nachweislich dem vorherigen Stand')
        action = 'bioco.ch sofort prüfen. '
        if lost:
            result += ' Ohne Sperre hat der Lauf nichts mehr geschrieben.'
            action += 'Klären, ob ein anderer Release läuft. '
        manual = ('mit eigener Freigabe von Hand zurücksetzen: gleicher Befehl mit --rollback '
                  + ('und --bootstrap-baseline ' if marker == 'keiner' else '')
                  + 'statt --package-run-id, zuerst ohne --apply.')
        if clarify:
            action += ('Zuerst klären, woher die unbekannten Dateien im eigenen Code stammen, und sie ausserhalb '
                       'davon beiseitelegen (ADR 0011). Erst danach ') + manual
        elif unread or marker == 'unbekannt':
            action += 'Zuerst Code und Marker auf dem Server lesen. Weichen sie ab, ' + manual
        elif marker == 'beschädigt':
            action += ('Zuerst den gespeicherten Release-Marker klären: Er ist vorhanden, nennt aber keinen '
                       'gültigen Commit. Erst danach ') + manual
        elif marker not in (baseline_sha, commit, 'keiner'):
            action += 'Zuerst klären, welcher Lauf den fremden Marker geschrieben hat.'
        elif same and (marker == baseline_sha or marker == 'keiner' and bootstrap):
            action += 'Der Code stimmt; gescheiterte Prüfung klären, vor dem nächsten Release.'
        else:
            action += 'Danach ' + manual
    return complete, '\n'.join([str(error) or repr(error), title + ': ' + result,
                      'Installiert: ' + code + '. Release-Marker: ' + marker
                      + '. Datenbank und Inhalte hat der Rollback nicht verändert.',
                      'Nächster Schritt: ' + action])


class SafeOutput:
    """A closed terminal or pipe must not stop the rollback."""

    def __init__(self, stream):
        self.stream = stream

    def write(self, text):
        with suppress(OSError):
            self.stream.write(text)

    def flush(self):
        with suppress(OSError):
            self.stream.flush()


class AutomaticRollback:
    """Return a failed promotion to the baseline it started from, under the same lease.

    Everything it needs is extracted and checked before the first write. It compares no
    editorial fingerprint: it touches only owned code, so a save during the release or
    the rollback stays and must not leave the site on the failed code.
    """

    def __init__(self, prod, directory, commit, baseline_sha, baseline, candidate, policy):
        self.prod, self.commit, self.baseline_sha = prod, commit, baseline_sha
        self.baseline, self.candidate, self.policy = baseline, candidate, policy
        for path in (WEB_CACHE, SMOKE):
            if not os.access(path, os.X_OK):
                fail('Automatic rollback is impossible, a check is missing: ' + path.name + '.')
        self.script = prepare_restore(directory, baseline_sha, baseline, policy)
        # The accepted tool itself proves that it still accepts this target.
        try:
            deploy(prod, 'rollback-check', self.script, apply=False, BIOCO_RELEASE_ROLLBACK='1')
        except RuntimeError as error:
            fail('Automatic rollback is impossible, its dry run failed: ' + str(error))

    def run(self, error, previous):
        """Always raises: a promotion that needed a rollback has failed."""
        on_abort(lambda *_: None)
        self.prod.lease.interrupt = None
        with redirect_stdout(SafeOutput(sys.stdout)), redirect_stderr(SafeOutput(sys.stderr)):
            print('automatic-rollback status=running to=' + self.baseline_sha
                  + ' error=' + (str(error) or repr(error)), file=sys.stderr, flush=True)
            problems = []
            try:
                self.restore(previous, problems)
            except Exception as problem:
                problems.append(('', problem))
            _, report = final_report(self.prod, 'Automatischer Rollback', self.commit, self.baseline_sha,
                                     self.baseline, self.candidate, error, problems, bootstrap=previous is None)
        raise RuntimeError(report) from error

    def restore(self, previous, problems):
        prod = self.prod
        # Only file reads before the code is back: the failed code can break WP-CLI.
        unknown = self.unknown(prod.manifest())
        if unknown:
            raise UnreviewedCode('Rollback refuses code outside the candidate/baseline manifests: '
                                 + ', '.join(unknown[:5]) + '.')
        steps = [('release marker', lambda: self.restore_marker(previous)),
                 *checks(prod, 'rollback-'), ('final code', lambda: verify_baseline(prod, self.baseline, self.policy))]
        try:
            restore_code(prod, self.script, self.baseline, self.candidate)
        except Exception as problem:
            prod.lease.require()
            problems.append(('code: ', problem))
            if isinstance(problem, UnreviewedCode):
                # The sync is complete, only an entry of a later plugin stays. The older code needs
                # fresh caches now: once that entry is moved, a manual rollback can find nothing to do.
                steps = checks(prod, 'rollback-')
            elif prod.manifest() != self.baseline:
                return
        run_all(prod, steps, problems)
        if not problems:
            # Read now and not compared: edits made in the meantime are welcome.
            publish_rollback(prod, self.commit, self.baseline_sha, self.baseline, self.policy, prod.fingerprint())

    def restore_marker(self, previous):
        """Marker and code agree from here on, even if a later check fails.

        Write without reading first: the marker may be unreadable, and an unanswered
        marker command can still run. The session queues this one behind it.
        """
        self.prod.publish_marker(previous or {
            'commit': self.baseline_sha, 'rolled_back_from': self.commit,
            'timestamp': utc_stamp(), 'manifest': digest(self.baseline)})

    def unknown(self, current):
        return [path for path in unreviewed(current, self.baseline, self.candidate)
                if not interrupted_transfer(path, self.candidate)]


def rollback(prod, candidate_sha, baseline_sha, baseline_manifest, candidate_manifest, apply, bootstrap=False, policy=None):
    prod.identity()
    if policy: policy.verify_remote(prod)
    previous = prod.marker(bootstrap=bootstrap)
    current = prod.manifest()
    if (previous or {}).get('commit') not in ((None, candidate_sha, baseline_sha) if bootstrap
                                               else (candidate_sha, baseline_sha)):
        fail('Rollback marker is unrelated to the reviewed candidate and baseline.')
    if unreviewed(current, baseline_manifest, candidate_manifest):
        fail('Rollback refuses code outside the candidate/baseline manifests.')
    print(json.dumps({'mode': 'rollback-apply' if apply else 'rollback-dry-run',
        'target': SITE, 'current_marker': previous, 'current_manifest': digest(current),
        'rollback_to': baseline_sha, 'baseline_manifest': digest(baseline_manifest),
        'baseline_projection': policy.receipt() if policy else None}, sort_keys=True), flush=True)
    already = (previous or {}).get('commit') == baseline_sha and current == baseline_manifest
    if already and not apply:
        print('rollback-already-baseline remote-mutations=0')
        return
    if not apply:
        print('rollback-dry-run-complete remote-mutations=0')
        return
    with staging_lease(prod.ssh, 'production') as lease:
        prod.lease = lease
        prod.identity()
        if prod.marker(bootstrap=bootstrap) != previous or prod.manifest() != current:
            fail('Production changed while acquiring rollback lease.')
        if policy: policy.verify_remote(prod)
        if already:
            # An earlier rollback may have restored the code without finishing its checks.
            problems = []
            try:
                run_all(prod, [*checks(prod, 'rollback-'), ('final code', lambda: verify_baseline(
                    prod, baseline_manifest, policy))], problems)
            except Exception as problem:
                problems.append(('', problem))
            complete, report = final_report(prod, 'Rollback von Hand', candidate_sha, baseline_sha, baseline_manifest,
                                            candidate_manifest, 'Nachgeholte Prüfungen nicht bestanden.', problems)
            if not complete: fail(report)
            print('rollback-already-baseline checks=passed')
            return
        before = prod.fingerprint()
        with tempfile.TemporaryDirectory() as directory:
            script = prepare_restore(Path(directory), baseline_sha, baseline_manifest, policy)
            restore_code(prod, script, baseline_manifest, candidate_manifest)
        for _, check in checks(prod, 'rollback-'): check()
        if prod.fingerprint() != before: fail('Editorial data changed during rollback.')
        if prod.manifest() != baseline_manifest: fail('Rollback code changed during verification.')
        if policy: policy.verify_remote(prod)
        publish_rollback(prod, candidate_sha, baseline_sha, baseline_manifest, policy, before)
        print('rollback-complete commit=' + baseline_sha + ' manifest=' + digest(baseline_manifest))


def promote(temporary):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--commit', required=True)
    parser.add_argument('--expected-baseline', required=True)
    parser.add_argument('--review-evidence', type=Path, required=True)
    parser.add_argument('--package-run-id', type=int,
                        help='CI run whose package staging accepted; required unless --rollback.')
    parser.add_argument('--containment-evidence', type=Path,
                        help='Private reviewed proof of the exact protected-document baseline projection.')
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--rollback', action='store_true', help='Restore only owned code to the expected baseline.')
    parser.add_argument('--bootstrap-baseline', action='store_true',
                        help='Accept an absent production marker only when owned code matches the baseline.')
    args = parser.parse_args()
    if not SHA.fullmatch(args.commit) or not SHA.fullmatch(args.expected_baseline):
        fail('Both commit values must be full lowercase SHAs.')
    # The rollback installs the baseline from Git, so an expired package never blocks it.
    if (args.package_run_id is None) != args.rollback:
        fail('Promotion requires --package-run-id; rollback does not accept it.')
    require_programs()
    local_guard(args.commit, args.expected_baseline)
    for name in ('BIOCO_PROD_SSH_PORT', 'BIOCO_STAGE_SSH_PORT'):
        if os.environ.get(name) == '':
            del os.environ[name]  # Only this command reads an empty port as the default.
    prod, stage = (Installation(site, credentials=credentials, private=True,
                                ssh_program='BIOCO_PRODUCTION_SSH_BIN')
                   for site, credentials in ((SITE, 'BIOCO_PROD_'), (STAGE, 'BIOCO_STAGE_')))
    if (prod.host, prod.content) == (stage.host, stage.content):
        fail('Production and staging target the same installation.')
    candidate = source_manifest(owned_files(args.commit))
    baseline = source_manifest(owned_files(args.expected_baseline, accepted=True))
    if protected_files(candidate): fail('Candidate would republish protected member documents.')
    policy = (ContainmentPolicy(args.containment_evidence, args.commit, args.expected_baseline,
                               baseline, candidate, prod) if args.containment_evidence else None)
    if protected_files(baseline) and policy is None:
        fail('Protected baseline requires reviewed containment evidence; raw rollback is forbidden.')
    if policy: baseline = policy.project(baseline)
    evidence_hash = review_evidence(args.review_evidence, args.commit, args.expected_baseline,
                                    args.bootstrap_baseline, policy.evidence_sha256 if policy else None)
    if args.rollback:
        # Long and before any lease: stream its output instead of collecting it.
        print('step=preflight', flush=True)
        subprocess.run([str(ROOT / 'wordpress/scripts/release-wordpress-preflight.sh')], cwd=ROOT, check=True)
    else:
        print('step=package', flush=True)
        package = package_module()
        package.verify_ci(args.commit, args.package_run_id, temporary / 'package')
        tested = package.verify(args.commit, temporary / 'package')
    stage.identity()
    staged = stage.marker()
    if staged.get('commit') != args.commit or staged.get('verify') != 'passed' or staged.get('smoke') != 'passed':
        fail('Staging release receipt is not successful for the exact candidate.')
    if stage.manifest() != candidate:
        fail('Staging code differs from the reviewed candidate.')
    if not args.rollback and staged.get('package_sha256') != tested['package_sha256']:
        fail('Staging did not accept this package.')
    prod.env.update(BIOCO_WP_HOST=prod.host, BIOCO_WP_USER=prod.user,
                    BIOCO_WP_CONTENT=prod.content, BIOCO_WP_SSH_PORT=prod.port,
                    BIOCO_RELEASE_URL=SITE, BIOCO_RELEASE_RENDER_URL=SITE,
                    BIOCO_RELEASE_RENDER_RESOLVE='', BIOCO_RELEASE_SSH_BIN=prod.ssh[0])
    if args.rollback:
        rollback(prod, args.commit, args.expected_baseline, baseline, candidate, args.apply,
                 args.bootstrap_baseline, policy)
        return
    prod.identity()
    if policy: policy.verify_remote(prod)
    previous = prod.marker(bootstrap=args.bootstrap_baseline)
    if ((previous is None and not args.bootstrap_baseline)
            or (previous is not None and previous.get('commit') != args.expected_baseline)):
        fail('Production marker differs from accepted baseline.')
    if prod.manifest() != baseline:
        fail('Production code differs from accepted baseline.')
    print(json.dumps({'mode': 'apply' if args.apply else 'dry-run', 'target': SITE,
        'candidate': args.commit, 'expected_baseline': args.expected_baseline,
        'previous_marker': previous, 'staging_marker': staged,
        'package_sha256': tested['package_sha256'], 'candidate_manifest': digest(candidate),
        'baseline_manifest': digest(baseline), 'automatic_rollback_to': args.expected_baseline,
        'owned_changed': sorted(set(candidate) ^ set(baseline) |
            {p for p in candidate.keys() & baseline.keys() if candidate[p] != baseline[p]}),
        'baseline_projection': policy.receipt() if policy else None,
        'review_evidence_sha256': evidence_hash}, sort_keys=True), flush=True)
    recovery = AutomaticRollback(prod, temporary / 'baseline', args.commit, args.expected_baseline,
                                 baseline, candidate, policy)
    if not args.apply:
        print('release-dry-run-complete remote-mutations=0')
        return
    backup_dir = os.environ.get('BIOCO_PROD_BACKUP_DIR', '')
    if not re.fullmatch(r'/[A-Za-z0-9._/-]+', backup_dir) or '..' in Path(backup_dir).parts \
            or backup_dir == prod.root or backup_dir.startswith(prod.root + '/'):
        fail('BIOCO_PROD_BACKUP_DIR must be a private path outside WordPress.')
    timestamp = utc_stamp()
    backup = backup_dir.rstrip('/') + '/' + timestamp + '-' + args.commit + '.sql'
    script = package.extract(args.commit, temporary / 'package', temporary / 'source')
    with staging_lease(prod.ssh, 'production') as lease:
        # Act on a signal at the next lease check, never between starting and stopping a worker.
        on_abort(lambda number, _: setattr(lease, 'interrupt', signal.Signals(number).name))
        prod.lease = lease
        prod.identity()
        if prod.marker(bootstrap=args.bootstrap_baseline) != previous or prod.manifest() != baseline:
            fail('Production changed while acquiring lease.')
        if policy: policy.verify_remote(prod)
        before = prod.fingerprint()
        prod.remote(f'umask 077; mkdir -p {shlex.quote(backup_dir)}; cd {shlex.quote(prod.root)}; '
                    f'wp db export {shlex.quote(backup)} --quiet; test -s {shlex.quote(backup)}',
                    label='database backup', diagnostic=True)
        try:
            deploy(prod, 'code-sync', script)
            if prod.manifest() != candidate: fail('Deployed code manifest differs from candidate.')
            for _, check in checks(prod): check()
            if prod.fingerprint() != before: fail('Editorial data changed during code promotion.')
            if prod.manifest() != candidate: fail('Deployed code changed during verification.')
            if policy: policy.verify_remote(prod)
            receipt = {'commit': args.commit, 'previous': args.expected_baseline,
                'staging_commit': staged['commit'], 'manifest': digest(candidate),
                'timestamp': timestamp, 'package_sha256': tested['package_sha256'],
                'validation_identity': tested['validation_identity'],
                'editorial_fingerprint': before, 'backup': backup,
                'review_evidence_sha256': evidence_hash, 'verify': 'passed', 'smoke': 'passed'}
            if policy: receipt['baseline_projection'] = policy.receipt()
            prod.publish_marker(receipt)
        except BaseException as error:
            recovery.run(error, previous)
        print('release-complete commit=' + args.commit + ' manifest=' + digest(candidate)
              + ' backup=' + backup)


def main():
    with tempfile.TemporaryDirectory(prefix='bioco-promotion-') as temporary:
        promote(Path(temporary))


if __name__ == '__main__':
    try: main()
    except (ValueError, RuntimeError, OSError, subprocess.CalledProcessError, KeyboardInterrupt) as error:
        print('release-status=failed error=' + (str(error) or repr(error)), file=sys.stderr)
        raise SystemExit(1)
