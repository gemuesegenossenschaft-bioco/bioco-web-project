"""One WordPress installation behind SSH, shared by every release command."""
import json
import os
from pathlib import Path
import re
import shlex
import shutil

from wordpress_release import ROOT, SHA, installed_sources
from wordpress_staging_lease import run_guarded


# Everything that stage-wordpress-code.sh, deploy-wp-code.sh, flush-wordpress-web-opcache.sh
# and wordpress-staging-render-gate.sh start locally, most of it after the first write.
# The preflight also needs diff; it fails on its own before any write.
PROGRAMS = ('env', 'bash', 'ssh', 'rsync', 'php', 'curl', 'python3', 'git', 'dirname', 'find',
            'mkdir', 'mktemp', 'rm', 'sed', 'sleep', 'tee', 'tr', 'wc')


def require_programs():
    """Stop before any remote call if a later release step could not run here."""
    programs = [*PROGRAMS, os.environ.get('BIOCO_RELEASE_CURL_BIN') or 'curl']
    missing = sorted({name for name in programs if shutil.which(name) is None})
    if missing:
        raise ValueError('Missing local programs: ' + ', '.join(missing) + '.')


class UnreviewedCode(ValueError):
    """A person must look at the installed files before any command changes them."""


class DamagedMarker(ValueError):
    """The option exists and was read, but it names no commit."""


class Installation:
    """One WordPress installation behind SSH, bound to a fixed public identity.

    `credentials` names the environment variables of this target
    (<credentials>HOST, USER, CONTENT and SSH_PORT). It has no default, so no
    command can reach another site's server by forgetting it.
    With `private`, remote output never reaches the log or an error message.
    While `lease` is set, losing it cancels every guarded call.
    """

    def __init__(self, site, *, credentials, ssh_program='BIOCO_RELEASE_SSH_BIN', private=False):
        self.site = site
        self.private = private
        self.host, self.user, self.content = (
            os.environ.get(credentials + key, '') for key in ('HOST', 'USER', 'CONTENT'))
        self.port = os.environ.get(credentials + 'SSH_PORT', '22')
        if (not all(re.fullmatch(r'[A-Za-z0-9._-]+', value) and not value.startswith('-') for value in (self.host, self.user))
                or not re.fullmatch(r'/[A-Za-z0-9._/-]+/wp-content', self.content)
                or '..' in Path(self.content).parts
                or not re.fullmatch(r'[0-9]{1,5}', self.port) or not 1 <= int(self.port) <= 65535):
            raise ValueError('Unsafe release target or SSH port in ' + credentials + '*.')
        self.root = self.content.removesuffix('/wp-content')
        self.ssh = [os.environ.get(ssh_program, 'ssh'), '-p', self.port,
                    '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10', self.user + '@' + self.host]
        self.env = dict(os.environ)
        self.lease = None

    def remote(self, command, *, input_text=None, label='remote command', diagnostic=False):
        return run_guarded(self.ssh + ['set -eu; ' + command], env=self.env, cwd=ROOT,
                           lease=self.lease, input_text=input_text,
                           private_label=label if self.private else None,
                           diagnostic=diagnostic).strip()

    def wp(self, command, *, label='WP-CLI command', diagnostic=False):
        return self.remote('cd ' + shlex.quote(self.root) + '; wp ' + command, label=label,
                           diagnostic=diagnostic)

    def identity(self):
        values = self.wp('option get siteurl; wp option get home', label='site identity').splitlines()
        if len(values) != 2 or any(value.rstrip('/') != self.site for value in values):
            raise ValueError('Remote WordPress does not match the fixed site identity ' + self.site + '.')

    def marker(self, *, bootstrap=False):
        """Read the accepted marker; bootstrap also accepts one without a commit, or none (None)."""
        # WP-CLI also fails when it cannot read, and its list can then be empty without an error.
        # Only a list that names siteurl, which always exists, proves whether the marker is absent.
        # The two words are no JSON, so no stored value can look like them.
        missing = (' 2>/dev/null || { names=$(wp option list --field=option_name) '
                   '&& echo "$names" | grep -qx siteurl '
                   '&& if echo "$names" | grep -qx bioco_release_marker; then echo unusable; else echo absent; fi; }'
                   ) if bootstrap else ''
        text = self.wp('option get bioco_release_marker --format=json' + missing, label='read release marker')
        if bootstrap and text == 'absent':
            return None
        # WP-CLI refuses to print a stored false.
        value = None if bootstrap and text == 'unusable' else json.loads(text)
        if bootstrap and isinstance(value, dict) and value.get('commit') is None:
            return value
        if (not isinstance(value, dict) or not isinstance(value.get('commit'), str)
                or not SHA.fullmatch(value['commit'])):
            raise DamagedMarker('A valid accepted release marker is required.')
        return value

    def publish_marker(self, marker):
        """Write the marker inside the locked session and confirm that it was stored."""
        self.lease.publish('set -eu; cd ' + shlex.quote(self.root) + '; wp option update bioco_release_marker '
                           + shlex.quote(json.dumps(marker, separators=(',', ':'))) + ' --format=json >/dev/null')
        if self.marker() != marker:
            raise ValueError('Published ' + self.lease.name + ' marker was not retained.')

    def manifest(self):
        prefix = 'cd ' + shlex.quote(self.content) + '; find ' + installed_sources()
        if self.remote(prefix + ' ! -type f ! -type d -print', label='installed code'):
            raise UnreviewedCode('Symlink or special file in installed owned code.')
        found = {}
        for line in self.remote(prefix + ' -type f -exec sha256sum {} +', label='installed code').splitlines():
            match = re.fullmatch(r'([0-9a-f]{64})  (.+)', line)
            if not match or match[2] in found:
                raise ValueError('Invalid installed code manifest.')
            found[match[2]] = match[1]
        return dict(sorted(found.items()))

    def fingerprint(self):
        code = (ROOT / 'wordpress/scripts/editorial-fingerprint.php').read_text().removeprefix('<?php')
        value = self.wp('eval ' + shlex.quote(code), label='editorial fingerprint')
        if not re.fullmatch(r'[0-9a-f]{64}', value):
            raise ValueError('Invalid editorial fingerprint.')
        return value


class Tee:
    def __init__(self, stream, log):
        self.stream, self.log = stream, log

    def write(self, text):
        self.stream.write(text)
        self.log.write(text)
        self.flush()

    def flush(self):
        self.stream.flush()
        self.log.flush()
