"""
Phase 6.6 -- one bad row must not wedge the whole daemon into a SIGKILL.

``class_sqlThread``'s main loop wraps ``self.cur.execute(item, parameters)``
in a try/except that logs and exits. The very next line,

    helper_sql.sqlReturnQueue.put((self.cur.fetchall(), rowcount))

sat **outside** it. sqlite reports row-level errors lazily at *fetch* time,
not execute time -- verified here, not assumed: a ``SELECT`` over a TEXT
column holding invalid UTF-8 executes cleanly and raises
``OperationalError: Could not decode to UTF-8 column 'subject'`` only when
the rows are pulled. ``database disk image is malformed`` behaves the same
way on a corrupt page.

So ``execute()`` succeeded, ``fetchall()`` raised, and ``run()`` returned --
the thread simply ended. What made that catastrophic rather than merely
bad:

* ``helper_sql.sqlQuery`` does an **untimed** ``sqlReturnQueue.get()``
  while holding the global ``sql_lock``, so the first caller blocked
  forever holding the lock and every other thread queued behind it.
* ``sql_available`` is set True at thread start and was never reset, so
  every ``assert sql_available`` kept passing and callers had no way to
  know the thread was gone.
* ``shutdown.doCleanShutdown`` itself issues
  ``SELECT address FROM subscriptions``, so SIGTERM blocked on the same
  lock -- and ``bitmessagemain``'s one-shot ``_shutdown_started`` made every
  later signal a no-op. The audit reproduced a daemon surviving **four
  SIGTERMs**, needing SIGKILL, with nothing in ``debug.log``.

Not remotely triggerable: ``helper_msgcoding`` decodes with
``errors='replace'``, ``api.py``'s ``_require_utf8`` rejects non-UTF-8 on
send, and bytes parameters store as BLOB. The realistic triggers are a
legacy Python-2 ``messages.dat`` -- which the version-1-onward schema ladder
in ``class_sqlThread`` makes an explicitly *supported* upgrade -- or on-disk
corruption, which is the common case in the field.

Two independent fixes, mirroring the two reasons it was fatal:

1. ``fetchall()`` moves inside the existing try, so a row-level error takes
   the same logged, fatal path every other SQL error takes.
2. Callers stop waiting forever. They poll instead, and give up the moment
   the SQL thread is no longer available -- so a dead thread surfaces as an
   exception per caller, with ``sql_lock`` released, rather than as a
   silent global deadlock.

The poll deliberately does *not* impose a deadline on the query itself. A
plain ``get(timeout=N)`` would abort legitimately slow queries on a large
``messages.dat``; keying on thread liveness instead has no false-positive
mode.
"""
import os
import queue
import sqlite3
import tempfile
import threading
import time

import pytest

import helper_sql
from helper_sql import SqlThreadGoneError, sqlExecute, sqlQuery, sql_lock

SRC = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))), 'src')


def drain(a_queue):
    while True:
        try:
            a_queue.get(block=False)
        except queue.Empty:
            return


@pytest.fixture
def isolated_queues(monkeypatch):
    """
    Swap in fresh submit/return queues for the duration of a test.

    ``tests/regression/test_phase2_review_fixes.py`` starts a **real**
    ``sqlThread`` in this same process. Without this, that thread happily
    consumed the statements these tests put on the global submit queue and
    answered them, so a test expecting "nobody will ever reply" got a reply
    -- passing in isolation and failing (or hanging) in a full run. Both
    ``helper_sql`` and ``class_sqlThread`` reach these queues by module
    attribute at call time, so rebinding the attribute is enough: the real
    thread stays blocked on the old queue object it is already sitting in.
    """
    monkeypatch.setattr(helper_sql, 'sqlSubmitQueue', queue.Queue())
    monkeypatch.setattr(helper_sql, 'sqlReturnQueue', queue.Queue())
    yield


@pytest.fixture
def sql_dies_mid_wait(isolated_queues):
    """
    The realistic shape: the thread is alive when the caller commits to
    waiting, and dies while it waits.

    Setting ``sql_available = False`` up front instead would exercise the
    wrong branch entirely -- ``_require_sql_thread()`` rejects the call
    before it ever reaches the wait -- and would prove nothing about the
    deadlock, which by definition happens to a caller already blocked.
    """
    saved = helper_sql.sql_available
    helper_sql.sql_available = True

    def kill_after(delay=helper_sql.sql_reply_poll * 0.5):
        def die():
            time.sleep(delay)
            helper_sql.sql_available = False
        killer = threading.Thread(target=die)
        killer.start()
        return killer

    try:
        yield kill_after
    finally:
        helper_sql.sql_available = saved


@pytest.fixture
def sql_gone(isolated_queues):
    """The thread is already gone before the call is made."""
    saved = helper_sql.sql_available
    helper_sql.sql_available = False
    try:
        yield
    finally:
        helper_sql.sql_available = saved


def test_fetch_errors_are_lazy_which_is_why_this_bug_existed():
    """
    Pin the sqlite behaviour the fix depends on. If a future sqlite made
    row decoding eager, the `fetchall` inside the try would be pointless
    and this test would say so rather than leaving a comment to rot.
    """
    path = os.path.join(tempfile.mkdtemp(), 'm.dat')
    conn = sqlite3.connect(path)
    conn.text_factory = str
    cur = conn.cursor()
    cur.execute("CREATE TABLE sent (subject text, status text)")
    cur.execute(
        "INSERT INTO sent VALUES (CAST(x'636166e9' AS TEXT), 'msgqueued')")
    conn.commit()

    # execute() is clean...
    cur.execute("SELECT subject FROM sent WHERE status='msgqueued'")
    # ...and the error only appears when the rows are pulled.
    with pytest.raises(sqlite3.OperationalError) as exc:
        cur.fetchall()
    assert 'Could not decode to UTF-8' in str(exc.value)
    conn.close()


def make_thread(db_path, rows=()):
    """A sqlThread with just enough state to drive _execute_with_retry."""
    import class_sqlThread

    conn = sqlite3.connect(str(db_path))
    conn.text_factory = str
    conn.execute("CREATE TABLE sent (subject text, status text)")
    for row in rows:
        conn.execute("INSERT INTO sent VALUES (%s, 'msgqueued')" % row)
    conn.commit()
    conn.close()

    thread = class_sqlThread.sqlThread()
    thread.conn = sqlite3.connect(str(db_path))
    thread.conn.text_factory = str
    thread.cur = thread.conn.cursor()
    return thread


def test_execute_with_retry_returns_rows_and_rowcount(tmp_path):
    """Characterisation: the happy path is unchanged."""
    thread = make_thread(tmp_path / 'ok.dat', rows=["'hello'", "'world'"])
    try:
        rows, rowcount = thread._execute_with_retry(
            "SELECT subject FROM sent ORDER BY subject", '')
        assert rows == [('hello',), ('world',)]
        assert rowcount == -1  # sqlite reports -1 for SELECT
    finally:
        thread.conn.close()


def test_a_fetch_error_propagates_from_execute_with_retry(tmp_path):
    """
    The placement fix. The error must come *out of* this call, so the
    caller's try/except sees it -- rather than being raised a line later,
    outside the guard, where it ended the thread silently.
    """
    thread = make_thread(
        tmp_path / 'bad.dat', rows=["CAST(x'636166e9' AS TEXT)"])
    try:
        with pytest.raises(sqlite3.OperationalError) as exc:
            thread._execute_with_retry(
                "SELECT subject FROM sent WHERE status='msgqueued'", '')
        assert 'Could not decode to UTF-8' in str(exc.value)
    finally:
        thread.conn.close()


class FlakyCursor:
    """
    A cursor proxy that fails the first *failures* executes.

    sqlite3.Cursor.execute is read-only, so it cannot be monkeypatched in
    place; delegating through a proxy keeps the real cursor doing the real
    work once it stops failing.
    """

    def __init__(self, real, error, failures):
        self._real = real
        self._error = error
        self._failures = failures
        self.calls = 0

    def execute(self, statement, parameters):
        self.calls += 1
        if self.calls <= self._failures:
            raise self._error
        return self._real.execute(statement, parameters)

    def fetchall(self):
        return self._real.fetchall()

    @property
    def rowcount(self):
        return self._real.rowcount


def test_a_transient_lock_is_retried_then_succeeds(tmp_path, monkeypatch):
    """
    A lock someone else held briefly must not kill a node that has been up
    for months. Every other exit from this loop is fatal, so a bare
    "database is locked" used to terminate the process.
    """
    thread = make_thread(tmp_path / 'busy.dat', rows=["'ok'"])
    cursor = FlakyCursor(
        thread.cur, sqlite3.OperationalError('database is locked'), failures=1)
    thread.cur = cursor
    monkeypatch.setattr(time, 'sleep', lambda _: None)
    try:
        rows, _ = thread._execute_with_retry("SELECT subject FROM sent", '')
        assert rows == [('ok',)]
        # Two attempts, not three: busy_timeout is an uninterruptible 30 s
        # C-level wait held under sql_lock, so three attempts came to ~92 s
        # -- past the TimeoutStopSec=90 shipped in the same commit.
        assert cursor.calls == 2, 'it should have retried once'
    finally:
        thread.conn.close()


def test_a_persistent_lock_eventually_gives_up(tmp_path, monkeypatch):
    """The retry must be bounded, not a new way to hang."""
    thread = make_thread(tmp_path / 'stuck.dat')
    cursor = FlakyCursor(
        thread.cur, sqlite3.OperationalError('database is locked'),
        failures=99)
    thread.cur = cursor
    monkeypatch.setattr(time, 'sleep', lambda _: None)
    try:
        with pytest.raises(sqlite3.OperationalError):
            thread._execute_with_retry("SELECT 1", '', attempts=3)
        assert cursor.calls == 3, 'the retry must be bounded'
    finally:
        thread.conn.close()


def test_a_retry_is_abandoned_once_shutdown_starts(tmp_path, monkeypatch):
    """
    busy_timeout is a C-level wait that cannot be interrupted, so a retry
    loop that ignores shutdown keeps the daemon unresponsive past systemd's
    TimeoutStopSec and gets SIGKILLed for it.
    """
    import state
    thread = make_thread(tmp_path / 'stopping.dat')
    cursor = FlakyCursor(
        thread.cur, sqlite3.OperationalError('database is locked'),
        failures=99)
    thread.cur = cursor
    monkeypatch.setattr(time, 'sleep', lambda _: None)
    monkeypatch.setattr(state, 'shutdown', 1)
    try:
        with pytest.raises(sqlite3.OperationalError):
            thread._execute_with_retry("SELECT 1", '', attempts=5)
        assert cursor.calls == 1, (
            'a shutdown in progress must abandon the retry immediately')
    finally:
        thread.conn.close()


def test_a_non_transient_error_is_not_retried(tmp_path):
    """
    Retrying a syntax error or a corrupt page just delays the diagnosis.
    Only SQLITE_BUSY/SQLITE_LOCKED are worth a second attempt.
    """
    thread = make_thread(tmp_path / 'broken.dat')
    cursor = FlakyCursor(
        thread.cur,
        sqlite3.OperationalError('database disk image is malformed'),
        failures=99)
    thread.cur = cursor
    try:
        with pytest.raises(sqlite3.OperationalError):
            thread._execute_with_retry("SELECT 1", '')
        assert cursor.calls == 1, 'a corrupt database must not be retried'
    finally:
        thread.conn.close()


def test_busy_timeout_is_set_on_the_connection():
    """
    Nothing in the tree set one, so the sqlite3 module's default 5 s applied
    and then raised "database is locked" -- which is not the disk-full
    string the handler special-cases, so the generic branch ran and killed
    the process.
    """
    import re
    source = open(
        os.path.join(SRC, 'class_sqlThread.py'), encoding='utf-8').read()
    match = re.search(r"PRAGMA busy_timeout = (\d+)", source)
    assert match, 'no busy_timeout pragma'
    assert int(match.group(1)) >= 10000, 'too short to ride out a backup'


def test_no_fatal_path_reports_success():
    """
    Every os._exit in this file is an error path -- the graceful `exit`
    command returns instead. Exiting 0 made systemd's Restart=on-failure
    treat a fatal database error as an intentional stop, so the node never
    came back.
    """
    source = open(
        os.path.join(SRC, 'class_sqlThread.py'), encoding='utf-8').read()
    assert 'os._exit(0)' not in source
    assert source.count('os._exit(1)') == 10


class _Exited(BaseException):
    """Stands in for os._exit, which would take the test runner with it."""

    def __init__(self, status):
        self.status = status
        super().__init__('os._exit(%r)' % status)


@pytest.mark.slow
def test_a_fetch_error_kills_the_daemon_loudly_instead_of_wedging_it(tmp_path):
    """
    The placement fix itself, end to end, because that is the only honest
    way to test it: the loop it lives in cannot be driven in-process without
    reimplementing the whole schema bootstrap, and a source-inspection test
    would pass on code that no longer runs.

    A real daemon, a real messages.dat carrying one legacy row whose subject
    is invalid UTF-8, and status='msgqueued' so singleWorker selects it
    about ten seconds after startup. Pre-fix the process stayed up, stopped
    answering every query, and survived four SIGTERMs. It must now log the
    failure and terminate on its own.
    """
    import shutil
    import subprocess
    import sys

    home = tmp_path / 'home'
    home.mkdir()
    db = home / 'messages.dat'

    # Bootstrap a real schema by letting the daemon create one.
    #
    # Deliberately -f, not -t: `-t` runs tests.common.cleanup() at the end,
    # which deletes messages.dat. (The first version of this test used -t
    # and passed only because a bug made that cleanup a no-op; when Phase
    # 6's adversarial review fixed the bug, this test failed -- correctly.)
    (home / 'keys.dat').write_text(
        '[bitmessagesettings]\nsettingsversion = 11\ndontconnect = true\n'
        'apienabled = false\n')
    boot = subprocess.Popen(
        [sys.executable, 'bitmessagemain.py', '-f'],
        cwd=SRC, env=dict(os.environ, BITMESSAGE_HOME=str(home) + os.sep),
        stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        for _ in range(120):
            if db.exists() and db.stat().st_size > 0:
                break
            time.sleep(0.5)
    finally:
        boot.terminate()
        try:
            boot.wait(timeout=60)
        except subprocess.TimeoutExpired:
            boot.kill()
            boot.wait(timeout=30)
    assert db.exists() and db.stat().st_size > 0, (
        'no messages.dat was created, so this test would prove nothing:\n%s'
        % boot.stderr.read().decode(errors='replace')[-2000:])

    conn = sqlite3.connect(str(db))
    conn.execute(
        "INSERT INTO sent (msgid, toaddress, fromaddress, subject, message,"
        " ackdata, senttime, lastactiontime, sleeptill, status, retrynumber,"
        " folder, encodingtype, ttl)"
        " VALUES (X'01', 'to', 'from', CAST(x'636166e9' AS TEXT), 'body',"
        " X'02', 0, 0, 0, 'msgqueued', 0, 'sent', 2, 216000)")
    conn.commit()
    conn.close()

    shutil.rmtree(str(home / 'debug.log'), ignore_errors=True)
    proc = subprocess.run(
        [sys.executable, 'bitmessagemain.py', '-f'],
        cwd=SRC, env=dict(os.environ, BITMESSAGE_HOME=str(home) + os.sep),
        capture_output=True, timeout=120, check=False)

    # Reaching here at all already proves it did not wedge: pre-fix the
    # daemon stayed up with every query blocked, and subprocess.run would
    # have raised TimeoutExpired rather than returning.
    log = (home / 'debug.log').read_text(errors='replace')
    assert 'Could not decode to UTF-8' in log, log[-3000:]
    assert 'CRITICAL' in log, 'the failure must be logged at CRITICAL'
    assert 'FROM  sent' in log or 'FROM sent' in log, (
        'the log must name the statement that failed, or the operator has'
        ' no way to find the offending row:\n%s' % log[-3000:])
    assert proc.returncode == 1, (
        'a fatal SQL error exited %r -- Restart=on-failure reads 0 as an'
        ' intentional stop and never restarts the node' % proc.returncode)


def test_a_waiting_caller_is_released_when_the_thread_dies(sql_dies_mid_wait):
    """
    The headline. Pre-fix this blocked forever holding sql_lock, taking the
    API, the shutdown path and every other thread with it.
    """
    killer = sql_dies_mid_wait()
    started = time.monotonic()
    with pytest.raises(SqlThreadGoneError):
        sqlQuery('SELECT 1')
    assert time.monotonic() - started < 30
    killer.join(5)


def test_a_waiting_sqlexecute_is_released_too(sql_dies_mid_wait):
    killer = sql_dies_mid_wait()
    with pytest.raises(SqlThreadGoneError):
        sqlExecute('DELETE FROM inbox WHERE msgid = ?', b'x')
    killer.join(5)


def test_the_lock_is_released_after_the_thread_dies(sql_dies_mid_wait):
    """
    A caller that raises must not leave sql_lock held -- otherwise the fix
    converts one wedged thread into every wedged thread, which is the bug
    it is meant to remove.
    """
    killer = sql_dies_mid_wait()
    with pytest.raises(SqlThreadGoneError):
        sqlQuery('SELECT 1')
    killer.join(5)

    assert sql_lock.acquire(blocking=False), 'sql_lock was left held'
    sql_lock.release()


def test_a_later_caller_is_refused_up_front(sql_gone):
    """
    Once the thread is known gone, callers must be turned away before they
    queue work nobody will pick up -- and with the same error, so callers
    have one thing to catch.
    """
    with pytest.raises(SqlThreadGoneError):
        sqlQuery('SELECT 1')
    with pytest.raises(SqlThreadGoneError):
        sqlExecute('DELETE FROM inbox')
    assert sql_lock.acquire(blocking=False), 'sql_lock was left held'
    sql_lock.release()


def test_the_guard_survives_python_dash_O(sql_gone):
    """
    It was `assert sql_available`, which -O strips entirely. A guard that
    evaporates under an optimisation flag is not a guard, so this asserts
    the check is a real statement rather than an assertion.
    """
    import subprocess
    import sys
    proc = subprocess.run(
        [sys.executable, '-O', '-c',
         'import pathmagic, helper_sql;'
         ' helper_sql.sql_available = False;'
         ' \n'
         'try:\n'
         '    helper_sql.sqlQuery("SELECT 1")\n'
         'except helper_sql.SqlThreadGoneError:\n'
         '    print("GUARDED")\n'],
        cwd=SRC, capture_output=True, timeout=120, check=False)
    assert b'GUARDED' in proc.stdout, proc.stderr


def test_every_waiting_caller_is_released_not_just_the_first(
        sql_dies_mid_wait):
    """
    sql_lock serialises callers, so the second and third are blocked on the
    lock rather than the queue. They must all come back.
    """
    errors = []

    def caller():
        try:
            sqlQuery('SELECT 1')
        except BaseException as exc:  # noqa: B036
            errors.append(type(exc))

    threads = [threading.Thread(target=caller) for _ in range(3)]
    for thread in threads:
        thread.start()
    killer = sql_dies_mid_wait()
    for thread in threads:
        thread.join(30)
        assert not thread.is_alive(), 'a caller is still blocked'
    killer.join(5)

    assert errors == [SqlThreadGoneError] * 3


def test_a_slow_query_is_not_aborted_by_the_poll(isolated_queues):
    """
    The false-positive guard, and the reason this is not a plain
    get(timeout=N): a query that simply takes a while on a large
    messages.dat must still be answered, not abandoned. The poll keys on
    thread liveness, never on elapsed time.
    """
    saved = helper_sql.sql_available
    helper_sql.sql_available = True
    try:
        def slow_responder():
            # longer than one poll interval, so the wait definitely loops
            time.sleep(helper_sql.sql_reply_poll * 2.5)
            helper_sql.sqlSubmitQueue.get()
            helper_sql.sqlSubmitQueue.get()
            helper_sql.sqlReturnQueue.put(([('slow', 'answer')], 1))

        responder = threading.Thread(target=slow_responder)
        responder.start()
        assert sqlQuery('SELECT slow') == [('slow', 'answer')]
        responder.join(30)
    finally:
        helper_sql.sql_available = saved


def test_sql_available_is_cleared_when_the_thread_ends():
    """
    The signal the callers key on. sql_available was set True at thread
    start and never reset, so `assert sql_available` kept passing long
    after the thread was gone.
    """
    import class_sqlThread

    thread = class_sqlThread.sqlThread()

    def die():
        raise RuntimeError('probe: the SQL thread ended unexpectedly')

    thread._run = die
    helper_sql.sql_available = True
    try:
        with pytest.raises(RuntimeError):
            thread.run()
        assert helper_sql.sql_available is False
    finally:
        helper_sql.sql_available = False


def test_sql_available_is_cleared_on_a_graceful_exit_too():
    """`exit` returns normally; callers must still learn the thread is gone."""
    import class_sqlThread

    thread = class_sqlThread.sqlThread()
    thread._run = lambda: None
    helper_sql.sql_available = True
    try:
        thread.run()
        assert helper_sql.sql_available is False
    finally:
        helper_sql.sql_available = False
