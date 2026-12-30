#!/usr/bin/env python3
"""Map the commit IDs in one release marker after a git-filter-repo history rewrite."""
import argparse
import base64
from contextlib import redirect_stderr, redirect_stdout
import copy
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

from wordpress_containment import PURGED_DOCUMENTS
from wordpress_release import ROOT, SHA, digest, file_manifest, git, owned_files, sha256
from wordpress_staging_lease import staging_lease


SITES = {'staging': 'https://staging.bioco.ch', 'production': 'https://bioco.ch'}
# Every commit field written by the staging release, production promotion and rollback.
COMMIT_FIELDS = (('commit',), ('previous',), ('staging_commit',), ('rolled_back_from',),
                 ('baseline_projection', 'source_commit'))
PRUNED = '0' * 40
# Refuse values that a JSON round trip would alter instead of rewriting them.
READ_MARKER = ' '.join("""
global $wpdb;
$stored = (string) $wpdb->get_var($wpdb->prepare(
"SELECT option_value FROM {$wpdb->options} WHERE option_name = %s", 'bioco_release_marker'));
$marker = @unserialize($stored, ['allowed_classes' => false]);
if (!is_array($marker) || serialize($marker) !== $stored
|| json_decode(json_encode($marker), true) !== $marker) $marker = null;
echo json_encode(['stored' => base64_encode($stored), 'marker' => $marker]);
""".split())
# One statement compares the exact stored bytes and writes. BINARY keeps a
# case-insensitive collation from accepting a different value.
SWAP_MARKER = ' '.join("""
global $wpdb;
$rows = $wpdb->query($wpdb->prepare(
"UPDATE {$wpdb->options} SET option_value = %s WHERE option_name = %s AND BINARY option_value = BINARY %s",
serialize(json_decode(base64_decode('@NEW@'), true)), 'bioco_release_marker', base64_decode('@OLD@')));
wp_cache_delete('bioco_release_marker', 'options');
wp_cache_delete('alloptions', 'options');
exit(1 === $rows ? 0 : 3);
""".split())
# Runs on the server: only there can symlinks, owner and permissions be judged.
BACKUP_GUARD = r"""
real="$(realpath -m -- "$dir")"; markers="$(realpath -m -- "$dir/markers")";
for base in "$root" "$content"; do
  base="$(realpath -e -- "$base")";
  for path in "$real" "$markers"; do
    case "$path/" in "$base"/*) echo refused=inside-wordpress; exit 0;; esac;
  done;
done;
path="$markers";
while [ "$path" != / ]; do
  if [ -e "$path/wp-load.php" ]; then echo refused=inside-another-wordpress; exit 0; fi;
  path="$(dirname -- "$path")";
done;
private() { [ -d "$1" ] && [ -O "$1" ] && [ "$(stat -c %a -- "$1")" = 700 ]; };
for path in "$real" "$markers"; do
  if [ -e "$path" ] && ! private "$path"; then echo refused=not-owned-or-not-mode-700; exit 0; fi;
done;
"""
BACKUP_SAVE = r"""
umask 077; mkdir -p -- "$real" "$markers";
if ! private "$real" || ! private "$markers"; then echo refused=not-owned-or-not-mode-700; exit 0; fi;
set -C; cat > "$markers/$name"; cat -- "$markers/$name";
"""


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


def field_name(path):
    return '.'.join(map(str, path))


def leaves(value, path=()):
    items = (value.items() if isinstance(value, dict)
             else enumerate(value) if isinstance(value, list) else None)
    if items is None:
        yield path, value
    else:
        for key, item in items:
            yield from leaves(item, path + (key,))


def marker_commits(marker, mapping):
    """Return {field path: SHA} for the known commit fields only."""
    fields = {}
    for path in COMMIT_FIELDS:
        if path[0] not in marker:
            continue
        # The writers store a full SHA or omit the field; no empty form exists.
        value = marker
        for key in path:
            value = value.get(key) if isinstance(value, dict) else None
        if not isinstance(value, str) or not SHA.fullmatch(value):
            raise ValueError('Marker field is not a full commit ID: ' + field_name(path))
        fields[path] = value
    if ('commit',) not in fields:
        raise ValueError('A valid accepted release marker is required.')
    known = set(mapping) | set(mapping.values())
    for path, value in leaves(marker):
        # Rewriting it would guess its meaning; ignoring it would leave a dead ID behind.
        if path not in fields and isinstance(value, str) and value in known:
            raise ValueError('Unknown marker field holds a mapped commit ID: ' + field_name(path)
                             + '; review it and extend COMMIT_FIELDS.')
    return fields


def replace_commits(marker, fields, targets):
    result = copy.deepcopy(marker)
    for path, commit in fields.items():
        parent = result
        for key in path[:-1]:
            parent = parent[key]
        parent[path[-1]] = targets[commit]
    return result


def resolve_targets(fields, mapping):
    """Return {SHA: new SHA}; IDs that are already new map to themselves."""
    rewritten = set(mapping.values())
    targets = {}
    for path, commit in fields.items():
        if commit not in mapping and commit not in rewritten:
            raise ValueError(f'Marker commit is missing from the commit map: {field_name(path)}={commit}')
        targets[commit] = mapping.get(commit, commit)
        if targets[commit] == PRUNED:
            raise ValueError(f'The rewrite removed the marker commit: {field_name(path)}={commit}')
    if any(old != new for old, new in targets.items()) and any(old not in mapping for old in targets):
        raise ValueError('Marker mixes old and new commit IDs; inspect it manually.')
    return targets


def has_commit(commit, repository):
    return subprocess.run(['git', 'cat-file', '-e', commit + '^{commit}'], cwd=repository,
                          capture_output=True).returncode == 0


def prove_trees(marker, targets, installed, old_repository, installed_paths):
    """Fail unless old and new commits ship the same files and modes.

    Return the applied exceptions: listed documents that the rewrite removed.
    """
    for old, new in targets.items():
        if not has_commit(new, ROOT):
            raise ValueError('New commit does not exist locally: ' + new)
        if old != new and not has_commit(old, old_repository):
            raise ValueError('Old commit is not available: ' + old
                             + '; pass --old-repository with the history before the rewrite.')
    exceptions = []
    for old, new in targets.items():
        after = file_manifest(owned_files(new))
        if old == marker['commit'] and installed != installed_paths(after):
            raise ValueError('Installed code differs from the new commit ' + new)
        if old == new:
            continue
        before = file_manifest(owned_files(old, old_repository))
        purged = {path: before[path] for path, value in PURGED_DOCUMENTS.items()
                  if before.get(path) == {'sha256': value, 'mode': 0o644} and path not in after}
        kept = {path: entry for path, entry in before.items() if path not in purged}
        if kept != after:
            raise ValueError(f'Shipped files differ between {old} and {new}')
        if set(installed_paths(purged)) & set(installed):
            raise ValueError('A document removed by the rewrite is still installed.')
        # Containment may have removed the documents before or after that release.
        if old == marker['commit'] and 'manifest' in marker and marker['manifest'] not in (
                digest(installed_paths(before)), digest(installed_paths(kept))):
            raise ValueError('Manifest recorded in the marker differs from the old commit ' + old)
        exceptions += [{'old': old, 'path': path, 'sha256': entry['sha256']}
                       for path, entry in purged.items()]
    return exceptions


def read_marker(target):
    """Return the exact stored option value (base64) and its decoded marker."""
    payload = target.wp('eval ' + shlex.quote(READ_MARKER), label='read release marker')
    value = json.loads(payload)
    if not isinstance(value, dict) or not isinstance(value.get('marker'), dict) or 'stored' not in value:
        raise ValueError('A valid accepted release marker is required.')
    return payload, value['stored'], value['marker']


def write_command(root, stored, marker):
    new = base64.b64encode(json.dumps(marker).encode()).decode()
    code = SWAP_MARKER.replace('@OLD@', stored).replace('@NEW@', new)
    return 'set -eu; cd ' + shlex.quote(root) + '; wp eval ' + shlex.quote(code)


def backup_path(site, root):
    default = str(Path(root).parent / 'backups/wordpress-staging') if site == 'staging' else ''
    path = os.environ.get('BIOCO_RELEASE_BACKUP_DIR', default)
    if not re.fullmatch(r'/[A-Za-z0-9._/-]+', path) or '..' in Path(path).parts:
        raise ValueError('BIOCO_RELEASE_BACKUP_DIR must be a private path outside WordPress.')
    return path


def guard_backup(target, path, *, name=None, payload=None):
    """Check the resolved directory on the server; with a name, also save the payload there."""
    script = BACKUP_GUARD + (BACKUP_SAVE if name else '')
    result = target.remote(' '.join(key + '=' + shlex.quote(value) + ';' for key, value in {
        'dir': path, 'root': target.root, 'content': target.content, 'name': name or ''}.items())
        + script, input_text=payload, label='save prior marker' if name else 'check backup directory')
    if result.startswith('refused='):
        raise ValueError('BIOCO_RELEASE_BACKUP_DIR was refused on the server: ' + result.removeprefix('refused='))
    if name and result != payload:
        raise ValueError('Saved prior marker could not be verified.')


def swap(target, lease, stored, prior, marker):
    """Write once; the stored marker, not the acknowledgement, decides the outcome."""
    failure = None
    try:
        lease.publish(write_command(target.root, stored, marker))
    except (RuntimeError, OSError) as error:
        failure = error
    target.lease = None
    try:
        current = read_marker(target)[2]
    except (ValueError, RuntimeError, OSError) as error:
        raise RuntimeError('Write outcome is unknown; run the same command again. '
                           'It changes nothing if the new marker is already stored.') from error
    if current == prior:
        raise RuntimeError(f'Marker was not written: {failure} Run the same command again.')
    if current != marker:
        raise RuntimeError('Marker was changed by another writer; inspect it before retrying.')
    if failure:
        print('write-acknowledgement=lost confirmed-by=stored-marker')


def rebaseline(args, target, backup, installed_paths, evidence):
    mapping = read_commit_map(args.commit_map)
    evidence['commit_map_sha256'] = sha256(args.commit_map.read_bytes())
    git('rev-parse', '--git-dir', repository=args.old_repository)
    target.identity()
    guard_backup(target, backup)
    payload, stored, prior = read_marker(target)
    fields = marker_commits(prior, mapping)
    targets = resolve_targets(fields, mapping)
    installed = target.manifest()
    exceptions = prove_trees(prior, targets, installed, args.old_repository, installed_paths)
    evidence['fields'] = [{'field': field_name(path), 'old': commit, 'new': targets[commit]}
                          for path, commit in fields.items()]
    evidence['exceptions'] = exceptions
    for row in evidence['fields']:
        print('field={field} old={old} new={new}'.format(**row))
    for row in exceptions:
        print('exception=purged-document old={old} path={path} sha256={sha256}'.format(**row))
    marker = replace_commits(prior, fields, targets)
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
        if read_marker(target)[1] != stored or target.manifest() != installed:
            raise ValueError('Marker or installed code changed while acquiring the server lease.')
        guard_backup(target, backup, name=evidence['attempt_id'] + '.json', payload=payload)
        print('prior-marker-saved=' + evidence['attempt_id'] + '.json')
        swap(target, lease, stored, prior, marker)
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
    # GIT_DIR, GIT_OBJECT_DIRECTORY, GIT_CONFIG_* and others would redirect every
    # git call away from the repository it names. This command needs none of them.
    for name in [name for name in os.environ if name.startswith('GIT_')]:
        del os.environ[name]
    # git-filter-repo can leave refs/replace/<old>, which would present the new
    # commit under the old ID and make every tree comparison pass.
    os.environ['GIT_NO_REPLACE_OBJECTS'] = '1'
    staging = staging_module()
    target = staging.Installation(site, private=True)
    backup = backup_path(args.site, target.root)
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
