"""
``-f/--foreground``: run the daemon without detaching.

Phase 3's container ran ``pybitmessage -d``, which double-forks. The fork
*grandfather* stays alive in ``while True: time.sleep(1)`` waiting for the
final child's SIGTERM ready-signal -- and inside a container that
grandfather is PID 1, where the kernel drops signals whose disposition is
still the default. So the ready-signal was ignored (the container stayed
up only because of that), and ``docker stop``'s SIGTERM was ignored too:
every stop escalated to SIGKILL and ``doCleanShutdown`` never ran, losing
the knownnodes/config writes it performs.

Foreground mode keeps the daemon in the initial process, which installs a
real SIGTERM handler, so a supervisor (container runtime, systemd
Type=simple) can stop it gracefully. This test asserts exactly that:
SIGTERM to the process it started terminates it, and the shutdown path
runs far enough to release and remove the single-instance lock.
"""

import os
import signal
import subprocess
import sys
import time

import pytest

REPO_ROOT = os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
MAIN = os.path.join(REPO_ROOT, 'src', 'bitmessagemain.py')

STARTUP_TIMEOUT = 60
SHUTDOWN_TIMEOUT = 60


def _wait_for(predicate, timeout):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(0.25)
    return False


@pytest.mark.slow
@pytest.mark.skipif(
    sys.platform.startswith('win'), reason='POSIX signal semantics')
def test_foreground_daemon_stops_on_sigterm(tmp_path):
    home = tmp_path / 'bmhome'
    home.mkdir()
    env = dict(os.environ)
    env['BITMESSAGE_HOME'] = str(home)
    lockfile = home / 'singleton.lock'
    logfile = home / 'stdout.log'

    with open(logfile, 'wb') as out:
        proc = subprocess.Popen(  # nosec B603
            [sys.executable, MAIN, '-f'],
            cwd=REPO_ROOT, env=env, stdout=out, stderr=subprocess.STDOUT)
    try:
        assert _wait_for(lockfile.exists, STARTUP_TIMEOUT), \
            'daemon never created %s' % lockfile

        # The lock must name the process we started: with -d it would name
        # a detached grandchild instead, which is the whole point.
        assert _wait_for(
            lambda: lockfile.read_text().strip().isdigit(), 10)
        assert int(lockfile.read_text().strip()) == proc.pid

        proc.send_signal(signal.SIGTERM)
        try:
            proc.wait(timeout=SHUTDOWN_TIMEOUT)
        except subprocess.TimeoutExpired:
            pytest.fail(
                'foreground daemon ignored SIGTERM (a container runtime '
                'would have to SIGKILL it, skipping the clean shutdown)')

        # doCleanShutdown ran: singleinstance.cleanup removed the lock
        assert not lockfile.exists()
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=30)


def test_foreground_option_is_documented():
    """usage() must list -f, and getopt must accept it"""
    import bitmessagemain
    import io
    import contextlib

    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        bitmessagemain.Main.usage()
    text = buffer.getvalue()
    assert '-f, --foreground' in text

    with open(MAIN) as src:
        source = src.read()
    # 'c' left the getopt string with the curses UI in Phase 6.11.
    assert '"hdft"' in source
    assert 'curses' not in source
    assert '"foreground"' in source
