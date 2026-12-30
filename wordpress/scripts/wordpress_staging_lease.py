"""Keep a server lease (staging by default) alive and publish through its locked session."""
from contextlib import contextmanager
import os
import selectors
import shlex
import signal
import subprocess
import sys
import tempfile
import time


class ServerLease:
    def __init__(self, ssh, name='staging'):
        self.name = name
        # The shell and its children inherit flock's descriptor. A marker
        # command therefore cannot outlive the lock protecting that command.
        protocol = ("printf 'READY\\n'; "
                    'while IFS= read -r command; do '
                    'sh -c "$command" </dev/null >&2; result=$?; '
                    "printf 'DONE %s\\n' \"$result\"; done")
        command = 'flock -n /tmp/bioco-wordpress-' + name + '.lock sh -c ' + shlex.quote(protocol)
        self.errors = tempfile.TemporaryFile(mode='w+')
        self.process = subprocess.Popen(ssh + [command], stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, stderr=self.errors,
                                        text=True, start_new_session=True)
        self.selector = selectors.DefaultSelector()
        self.selector.register(self.process.stdout, selectors.EVENT_READ)

    def read(self):
        if not self.selector.select(timeout=15):
            raise RuntimeError(self.name.capitalize() + ' server lease did not respond.')
        return self.process.stdout.readline().strip()

    def require(self):
        if self.process.poll() is not None:
            raise RuntimeError(self.name.capitalize() + ' server lease was lost.')

    def publish(self, command):
        self.require()
        if '\n' in command or '\r' in command:
            raise ValueError('Lease command must be one line.')
        self.process.stdin.write(command + '\n')
        self.process.stdin.flush()
        if self.read() != 'DONE 0':
            raise RuntimeError('Marker publication under ' + self.name + ' lease failed.')

    def close(self):
        try:
            self.process.stdin.close()
        except BrokenPipeError:
            pass
        try:
            self.process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            os.killpg(self.process.pid, signal.SIGKILL)
            self.process.wait()
        self.selector.close()
        self.process.stdout.close()
        self.errors.close()


@contextmanager
def staging_lease(ssh, name='staging'):
    lease = ServerLease(ssh, name)
    try:
        if lease.read() != 'READY':
            raise RuntimeError('Could not acquire ' + name + ' server lease; another release may own it.')
        lease.require()
        yield lease
    finally:
        lease.close()


def stop_group(process, grace=3):
    """Stop every member of the process group, also when its leader has already exited."""
    for number, seconds in ((signal.SIGTERM, grace), (signal.SIGKILL, 1)):
        deadline = time.monotonic() + seconds
        try:
            os.killpg(process.pid, number)
            while time.monotonic() < deadline:
                process.poll()
                os.killpg(process.pid, 0)
                time.sleep(0.05)
        except (ProcessLookupError, PermissionError):  # macOS reports a dead group as EPERM.
            break
    process.wait()


def run_guarded(argv, *, env, cwd, lease=None, input_text=None, private_label=None, diagnostic=False):
    """Cancel the whole local transport tree on lost lease; never accept it.

    With private_label, remote output is never printed; a failure names only
    that label and the exit status. The result is decoded strictly, because
    callers compare it; with diagnostic it is only log text, and an undecodable
    byte is escaped instead of failing a step that already changed the server.
    """
    if lease:
        lease.require()
    with (tempfile.TemporaryFile(mode='w+', errors='backslashreplace' if diagnostic else 'strict') as output,
          tempfile.TemporaryFile(mode='w+', errors='backslashreplace') as errors,
          tempfile.TemporaryFile(mode='w+') as source):
        # A file supplies EOF without blocking the lease monitor on a full pipe.
        if input_text is not None:
            source.write(input_text)
            source.seek(0)
        process = subprocess.Popen(argv, cwd=cwd, env=env, stdout=output,
                                    stdin=source if input_text is not None else None,
                                    stderr=errors, text=True, start_new_session=True,
                                    # Keep the holder's input open until an
                                    # in-flight transport exits even if this
                                    # coordinator is killed without cleanup.
                                    pass_fds=(lease.process.stdin.fileno(),) if lease else ())
        try:
            while True:
                if lease:
                    lease.require()
                try:
                    status = process.wait(timeout=0.1)
                    break
                except subprocess.TimeoutExpired:
                    continue
            if lease:
                lease.require()
            if status and private_label:
                raise RuntimeError(f'Remote step failed: {private_label} (exit status {status}); '
                                   'its output is withheld because it can contain private data.')
            if status:
                output.reconfigure(errors='backslashreplace')
            output.seek(0)
            result = output.read()
            if status:
                print(result, end='', flush=True)
                raise RuntimeError('Release command failed: ' + str(argv[0]))
            return result
        except BaseException:
            stop_group(process)
            raise
        finally:
            # Diagnostics belong in the release log, never in structured stdout
            # such as JSON inventories or the editorial fingerprint digest.
            errors.seek(0)
            if not private_label:
                print(errors.read(), end='', file=sys.stderr, flush=True)
