"""Owned WordPress source identity, shared by packaging and promotion."""
import hashlib
import importlib.util
import json
from pathlib import Path, PurePosixPath
import re
import subprocess


ROOT = Path(__file__).resolve().parents[2]
SHA = re.compile(r'^[0-9a-f]{40}$')
OWNED = {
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


LOADER = 'wordpress/deploy/bioco-mu-loader.php'
# Added after the first releases (#355). Commits and servers from before lack it.
ADDED_LATER = {'wordpress/web/app/mu-plugins/bioco-docs': 'mu-plugins/bioco-docs'}


def may_be_absent(source, loader):
    """A plugin added later is missing on purpose only while the loader does not name it."""
    return source in ADDED_LATER and (PurePosixPath(source).name + '/').encode() not in loader


def installed_sources():
    """Shell words for `find`, run below wp-content. Skips a plugin the server does not have yet."""
    always = [path for path in OWNED.values()
              if path != 'mu-plugins/bioco-import/content-seed' and path not in ADDED_LATER.values()]
    return ' '.join(always) + ' $(ls -d ' + ' '.join(ADDED_LATER.values()) + ' 2>/dev/null || true)'


def git(*args, binary=False, repository=ROOT):
    result = subprocess.run(['git', *args], cwd=repository, capture_output=True, check=True)
    return result.stdout if binary else result.stdout.decode().strip()


def package_module():
    """Load release-wordpress-package.py, whose file name cannot be imported directly."""
    spec = importlib.util.spec_from_file_location(
        'release_package', ROOT / 'wordpress/scripts/release-wordpress-package.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def digest(data):
    return sha256(json.dumps(data, sort_keys=True, separators=(',', ':')).encode())


def owned_files(commit, repository=ROOT, *, accepted=False):
    """Read Git objects, never an ignored or locally substituted release input.

    With accepted, an already released commit may contain file names that a new
    release must not add.
    """
    if not SHA.fullmatch(commit):
        raise ValueError('Commit must be a full lowercase Git SHA.')
    files = {}
    for row in git('ls-tree', '-rz', commit, '--', *OWNED, binary=True, repository=repository).split(b'\0'):
        if not row:
            continue
        metadata, name = row.split(b'\t', 1)
        mode, kind, oid = metadata.decode().split()
        path = name.decode()
        leaf = PurePosixPath(path).name
        if (path.startswith('/') or '..' in PurePosixPath(path).parts or '\\' in path
                or any(ord(char) < 32 for char in path)
                or not accepted and (leaf.startswith('.env') or leaf == 'wp-config.php'
                                     or leaf.endswith(('.key', '.pem', '.sql', '.log')))):
            raise ValueError('Unsafe owned source path: ' + path)
        if mode not in ('100644', '100755') or kind != 'blob':
            raise ValueError('Unsupported owned source: ' + path)
        files[path] = {'mode': int(mode[-3:], 8),
                       'data': git('cat-file', 'blob', oid, binary=True, repository=repository)}
    for source in OWNED:
        if (not any(path == source or path.startswith(source + '/') for path in files)
                and not may_be_absent(source, files.get(LOADER, {}).get('data', b''))):
            raise ValueError('Missing owned source: ' + source)
    return dict(sorted(files.items()))


def file_manifest(files):
    return {name: {'sha256': sha256(item['data']), 'mode': item['mode']}
            for name, item in files.items()}


def directory_files(root):
    """Read the owned files of a checkout or extraction in the shape of owned_files()."""
    files = {}
    for source in OWNED:
        path = Path(root) / source
        for item in [path, *path.rglob('*')]:
            if item.is_symlink():
                raise ValueError('Symlink in owned source: ' + source)
            if item.is_file():
                files[item.relative_to(root).as_posix()] = {
                    'mode': item.stat().st_mode & 0o777, 'data': item.read_bytes()}
    return dict(sorted(files.items()))


def synced_files(files):
    """Keep the files that deploy-wp-code.sh copies; its rsync rules match every path component."""
    result = {}
    for path, item in files.items():
        parts = PurePosixPath(path).parts
        if parts[-1] == '.gitignore':
            raise ValueError('.gitignore in owned source would change what the sync copies: ' + path)
        if not any(part in ('.git', '.DS_Store', 'node_modules', '.env')
                   or part.startswith('.env.') or part.endswith('.log') for part in parts):
            result[path] = item
    return result


def installed_paths(files):
    """Map a file_manifest() to {path below wp-content: SHA-256}."""
    result = {}
    for path, entry in files.items():
        for source, target in OWNED.items():
            if path == source or path.startswith(source + '/'):
                result[target + path[len(source):]] = entry['sha256']
                break
    return dict(sorted(result.items()))
