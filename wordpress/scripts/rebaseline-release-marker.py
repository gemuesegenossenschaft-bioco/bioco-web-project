#!/usr/bin/env python3
"""Map the commit IDs in one release marker after a git-filter-repo history rewrite."""
import argparse
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timezone
import importlib.util
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import uuid

from wordpress_release import ROOT, SHA, digest, file_manifest, git, owned_files, sha256
from wordpress_staging_lease import staging_lease


SITES = {'staging': 'https://staging.bioco.ch', 'production': 'https://bioco.ch'}
# Every commit field written by the staging, promotion and rollback commands.
COMMIT_FIELDS = {'commit', 'previous', 'staging_commit', 'rolled_back_from', 'source_commit'}
PRUNED = '0' * 40


def staging_module():
    spec = importlib.util.spec_from_file_location(
        'release_staging', ROOT / 'wordpress/scripts/release-wordpress-staging.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def read_commit_map(path):
    lines = path.read_text().splitlines()
    if not lines or lines[0].split() != ['old', 'new']:
        raise ValueError('Commit map lacks the git-filter-repo header "old new".')
    mapping = {}
    for number, line in enumerate(lines[1:], 2):
        pair = line.split()
        if len(pair) != 2 or not all(SHA.fullmatch(value) for value in pair) or pair[0] in mapping:
            raise ValueError(f'Invalid or repeated commit map entry in line {number}.')
        mapping[pair[0]] = pair[1]
    if any(mapping.get(new, new) != new for new in mapping.values()):
        raise ValueError('Commit map is ambiguous: a new commit ID is mapped again.')
    return mapping


def marker_commits(value, field=''):
    """Yield (field, SHA). Any full SHA counts, so a new marker field cannot be missed."""
    if isinstance(value, dict):
        for key, item in value.items():
            name = field + '.' + key if field else key
            if key in COMMIT_FIELDS and not (isinstance(item, str) and SHA.fullmatch(item)):
                raise ValueError('Marker field is not a full commit ID: ' + name)
            yield from marker_commits(item, name)
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from marker_commits(item, f'{field}[{index}]')
    elif isinstance(value, str) and SHA.fullmatch(value):
        yield field, value


def replace_commits(value, targets):
    if isinstance(value, dict):
        return {key: replace_commits(item, targets) for key, item in value.items()}
    if isinstance(value, list):
        return [replace_commits(item, targets) for item in value]
    return targets.get(value, value) if isinstance(value, str) else value


def resolve_targets(fields, mapping):
    """Return {SHA: new SHA}; IDs that are already new map to themselves."""
    rewritten = set(mapping.values())
    targets = {}
    for field, commit in fields:
        if commit not in mapping and commit not in rewritten:
            raise ValueError(f'Marker commit is missing from the commit map: {field}={commit}')
        targets[commit] = mapping.get(commit, commit)
        if targets[commit] == PRUNED:
            raise ValueError(f'The rewrite removed the marker commit: {field}={commit}')
    if any(old != new for old, new in targets.items()) and any(old not in mapping for old in targets):
        raise ValueError('Marker mixes old and new commit IDs; inspect it manually.')
    return targets


def has_commit(commit, repository):
    return subprocess.run(['git', 'cat-file', '-e', commit + '^{commit}'], cwd=repository,
                          capture_output=True).returncode == 0


def backup_directory(site, root):
    default = str(Path(root).parent / 'backups/wordpress-staging') if site == 'staging' else ''
    path = os.environ.get('BIOCO_RELEASE_BACKUP_DIR', default)
    if (not re.fullmatch(r'/[A-Za-z0-9._/-]+', path) or '..' in Path(path).parts
            or Path(path).is_relative_to(Path(root))):
        raise ValueError('BIOCO_RELEASE_BACKUP_DIR must be a private path outside WordPress.')
    return path.rstrip('/')


def prove_trees(marker, targets, installed, old_repository, installed_paths):
    """Fail unless old and new commits ship the same files; return the proof per old SHA."""
    for new in targets.values():
        if not has_commit(new, ROOT):
            raise ValueError('New commit does not exist locally: ' + new)
    current = marker['commit']
    proofs = {}
    for old, new in targets.items():
        shipped = file_manifest(owned_files(new))
        recorded = None
        if old == current:
            if installed != installed_paths(shipped):
                raise ValueError('Installed code differs from the new commit ' + new)
            recorded = marker.get('manifest')
            if recorded is not None and recorded != digest(installed_paths(shipped)):
                raise ValueError('Manifest recorded in the marker differs from the new commit ' + new)
        if old == new:
            proofs[old] = 'unchanged-id'
        elif has_commit(old, old_repository):
            if file_manifest(owned_files(old, old_repository)) != shipped:
                raise ValueError(f'Shipped files differ between {old} and {new}')
            proofs[old] = 'old-objects'
        elif recorded is not None:
            proofs[old] = 'recorded-manifest'
        else:
            raise ValueError('No proof of equal shipped files for ' + old
                             + '; pass --old-repository with the history before the rewrite.')
    return proofs


def rebaseline(args, target, backup, installed_paths, evidence):
    mapping = read_commit_map(args.commit_map)
    evidence['commit_map_sha256'] = sha256(args.commit_map.read_bytes())
    git('rev-parse', '--git-dir', repository=args.old_repository)
    target.identity()
    raw = target.raw_marker()
    prior = json.loads(raw)
    evidence['prior_marker'] = prior
    if not isinstance(prior, dict) or 'commit' not in prior:
        raise ValueError('A valid accepted release marker is required.')
    fields = list(marker_commits(prior))
    targets = resolve_targets(fields, mapping)
    installed = target.manifest()
    evidence['proofs'] = prove_trees(prior, targets, installed, args.old_repository, installed_paths)
    for field, commit in fields:
        print(f'field={field} old={commit} new={targets[commit]} proof={evidence["proofs"][commit]}')
    marker = replace_commits(prior, targets)
    evidence['marker'] = marker
    if marker == prior:
        evidence['status'] = 'unchanged'
        print('rebaseline-already-done remote-mutations=0')
        return
    if not args.apply:
        evidence['status'] = 'dry-run'
        print('rebaseline-dry-run-complete remote-mutations=0')
        return
    with staging_lease(target.ssh, args.site) as lease:
        target.lease = lease
        target.identity()
        if target.raw_marker() != raw or target.manifest() != installed:
            raise ValueError('Marker or installed code changed while acquiring the server lease.')
        saved = backup + '/markers/' + evidence['attempt_id'] + '.json'
        target.remote('umask 077; mkdir -p ' + shlex.quote(str(Path(saved).parent)) + '; set -C; cat > '
                      + shlex.quote(saved), input_text=raw + '\n')
        if target.remote('cat ' + shlex.quote(saved)) != raw:
            raise ValueError('Saved prior marker could not be verified.')
        evidence['prior_marker_backup'] = saved
        print('prior-marker-backup=' + saved)
        # Compare and write in one command of the session that holds the lease.
        read = 'wp option get bioco_release_marker --format=json'
        try:
            lease.publish('set -eu; cd ' + shlex.quote(target.root) + '; current="$(' + read + ')"; '
                          'test "$current" = ' + shlex.quote(raw) + '; '
                          'wp option update bioco_release_marker '
                          + shlex.quote(json.dumps(marker, separators=(',', ':'))) + ' --format=json >/dev/null')
        except RuntimeError as error:
            raise RuntimeError(str(error) + ' The marker changed since it was read or the write failed; '
                               'inspect it before retrying.') from error
        if target.marker() != marker:
            raise ValueError('Written marker was not retained.')
        evidence['status'] = 'success'
        print('rebaseline-complete commit=' + marker['commit'])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--site', choices=sorted(SITES), required=True)
    parser.add_argument('--commit-map', type=Path, required=True,
                        help='Private commit-map file written by git-filter-repo; never commit it.')
    parser.add_argument('--old-repository', type=Path, default=ROOT,
                        help='Private clone with the history before the rewrite (default: this checkout).')
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    site = SITES[args.site]
    if os.environ.get('BIOCO_RELEASE_URL', site).rstrip('/') != site:
        raise ValueError('BIOCO_RELEASE_URL does not match the selected site ' + site)
    # git-filter-repo can leave refs/replace/<old>, which would present the new
    # commit under the old ID and make every tree comparison pass.
    os.environ['GIT_NO_REPLACE_OBJECTS'] = '1'
    staging = staging_module()
    target = staging.Installation(site)
    backup = backup_directory(args.site, target.root)
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    name = stamp + '-rebaseline-' + args.site + '-' + uuid.uuid4().hex[:8]
    evidence = {'attempt_id': name, 'site': site, 'status': 'failed',
                'mode': 'apply' if args.apply else 'dry-run'}
    log_dir = Path(os.environ.get('BIOCO_RELEASE_LOG_DIR', str(ROOT / 'output/releases')))
    log_dir.mkdir(parents=True, exist_ok=True)
    log_dir.chmod(0o700)
    log_path = log_dir / (name + '.log')
    with log_path.open('x') as log:
        log_path.chmod(0o600)
        with (redirect_stdout(staging.Tee(sys.stdout, log)),
              redirect_stderr(staging.Tee(sys.stderr, log))):
            print('site=' + site + ' mode=' + evidence['mode'])
            try:
                rebaseline(args, target, backup, staging.installed_paths, evidence)
            except Exception as error:
                evidence['error'] = str(error)
                print('rebaseline-error=' + str(error))
                raise
            finally:
                path = log_dir / (name + '.json')
                with path.open('x') as receipt:
                    path.chmod(0o600)
                    json.dump(evidence, receipt, indent=2)
                    receipt.write('\n')
                print('rebaseline-status=' + evidence['status'])
                print('rebaseline-receipt=' + str(path))


if __name__ == '__main__':
    try:
        main()
    except (ValueError, RuntimeError, OSError, subprocess.CalledProcessError) as error:
        print('rebaseline-status=failed error=' + str(error), file=sys.stderr)
        raise SystemExit(1)
