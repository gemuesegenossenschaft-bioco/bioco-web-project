"""Keep a server lease (staging by default) alive and publish through its locked session."""
from contextlib import contextmanager, suppress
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
        self.interrupt = None  # Name of a received signal; require() raises it.
        self.unanswered = 0
        self.received = b''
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
        # Unbuffered: select() does not see a second line waiting in a Python buffer.
        deadline = time.monotonic() + 15
        while b'\n' not in self.received:
            # A signal must not wait for the answer; unanswered keeps the late one apart.
            self.raise_interrupt()
            if not self.selector.select(timeout=0.1):
                if time.monotonic() >= deadline:
                    raise RuntimeError(self.name.capitalize() + ' server lease did not respond.')
                continue
            data = os.read(self.process.stdout.fileno(), 4096)
            if not data:
                return ''
            self.received += data
        line, _, self.received = self.received.partition(b'\n')
        return line.decode(errors='replace').strip()

    def raise_interrupt(self):
        if self.interrupt:
            name, self.interrupt = self.interrupt, None
            raise KeyboardInterrupt('Interrupted by ' + name + '.')

    def require(self):
        self.raise_interrupt()
        if self.process.poll() is not None:
            raise RuntimeError(self.name.capitalize() + ' server lease was lost.')

    def execute(self, command):
        """Run one line inside the locked session, whose children keep the lock. Return its exit status."""
        self.require()
        if '\n' in command or '\r' in command:
            raise ValueError('Lease command must be one line.')
        self.unanswered += 1
        self.process.stdin.write(command + '\n')
        self.process.stdin.flush()
        # The session runs commands in order. Skip late answers to earlier ones.
        while self.unanswered:
            answer = self.read()
            self.unanswered -= 1
        if not answer.startswith('DONE '):
            raise RuntimeError(self.name.capitalize() + ' server lease was lost.')
        return int(answer.removeprefix('DONE '))

    def publish(self, command):
        if self.execute(command) != 0:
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


def leader_state(process):
    """Return 'running', 'succeeded' or 'failed' without reaping the leader.

    Until it is reaped, its PID and group number stay reserved.
    """
    if hasattr(os, 'waitid'):
        state = os.waitid(os.P_PID, process.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT)
        exited, clean = state is not None, state and (state.si_code, state.si_status) == (os.CLD_EXITED, 0)
    else:
        # macOS offers os.waitid only since Python 3.13. Its ps knows the exit status of a zombie.
        fields = subprocess.run(['ps', '-o', 'stat=', '-o', 'xstat=', '-p', str(process.pid)],
                                capture_output=True, text=True).stdout.split() or ['']
        exited, clean = fields[0].startswith('Z'), fields[1:] == ['0']
    return 'running' if not exited else 'succeeded' if clean else 'failed'


def wait_for_exit(process, *, lease=None, timeout=float('inf')):
    deadline, delay = time.monotonic() + timeout, 0.001
    while (state := leader_state(process)) == 'running' and time.monotonic() < deadline:
        if lease:
            lease.require()
        time.sleep(delay)
        delay = min(delay * 2, 0.05)
    return state


def signal_group(process, number):
    """Only for a leader that was not reaped; afterwards the number may name a foreign group."""
    try:
        os.killpg(process.pid, number)
    except (ProcessLookupError, PermissionError):  # macOS reports a group of zombies as EPERM.
        pass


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
            try:
                state = wait_for_exit(process, lease=lease)
                if lease:
                    lease.require()
            except BaseException:
                state = 'failed'
                # Without the lease another release may start: no grace period, or its early end.
                with suppress(RuntimeError):
                    if lease:
                        lease.require()
                    signal_group(process, signal.SIGTERM)
                    wait_for_exit(process, lease=lease, timeout=3)
                raise
            finally:
                # A success may leave a shared SSH connection behind; a failure leaves no writer.
                if state != 'succeeded':
                    signal_group(process, signal.SIGKILL)
                status = process.wait()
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
        finally:
            # Diagnostics belong in the release log, never in structured stdout
            # such as JSON inventories or the editorial fingerprint digest.
            errors.seek(0)
            if not private_label:
                print(errors.read(), end='', file=sys.stderr, flush=True)
