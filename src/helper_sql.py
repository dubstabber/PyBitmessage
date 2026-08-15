"""
SQL-related functions defined here are really pass the queries (or other SQL
commands) to :class:`.threads.sqlThread` through `sqlSubmitQueue` queue and check
or return the result got from `sqlReturnQueue`.

This is done that way because :mod:`sqlite3` is so thread-unsafe that they
won't even let you call it from different threads using your own locks.
SQLite objects can only be used from one thread.

.. note:: This actually only applies for certain deployments, and/or
   really old version of sqlite. I haven't actually seen it anywhere.
   Current versions do have support for threading and multiprocessing.
   I don't see an urgent reason to refactor this, but it should be noted
   in the comment that the problem is mostly not valid. Sadly, last time
   I checked, there is no reliable way to check whether the library is
   or isn't thread-safe.
"""

import threading

import queue


sqlSubmitQueue = queue.Queue()
"""the queue for SQL"""
sqlReturnQueue = queue.Queue()
"""the queue for results"""
sql_lock = threading.Lock()
""" lock to prevent queueing a new request until the previous response
    is available """
sql_available = False
"""set to True by `.threads.sqlThread` immediately upon start"""
sql_ready = threading.Event()
"""set by `.threads.sqlThread` when ready for processing (after
   initialization is done)"""
sql_timeout = 60
"""timeout for waiting for sql_ready in seconds"""
sql_reply_poll = 1.0
"""how often :func:`_await_reply` re-checks that the SQL thread is alive"""


class SqlThreadGoneError(RuntimeError):
    """
    Raised when the SQL thread ended while a caller was waiting for it.

    Better than the alternative, which was to block forever: `sqlQuery`
    waits while holding the global `sql_lock`, so a single unanswered
    query used to stop every other thread that touches the database --
    including `shutdown.doCleanShutdown`, which issues a SELECT of its own.
    That is how a dead SQL thread turned into a daemon that survived four
    SIGTERMs and needed SIGKILL.
    """


def _require_sql_thread():
    """
    Refuse to queue work the SQL thread will never pick up.

    This was ``assert sql_available``, which is stripped under ``python -O``
    and, being an AssertionError, said nothing useful about what had
    happened. It also only ever covered "the thread has not started yet" --
    the flag was set True at thread start and never reset, so once the
    thread died it kept passing. It is now cleared when the thread ends, so
    this is a live check rather than a start-up one.
    """
    if not sql_available:
        raise SqlThreadGoneError(
            'The SQL thread is not running, so this query cannot be'
            ' answered. See debug.log for the error that ended it.')


def _await_reply():
    """
    Wait for the SQL thread's reply, giving up if that thread is gone.

    Deliberately not ``sqlReturnQueue.get(timeout=N)``: a deadline on the
    query itself would abort legitimately slow statements on a large
    ``messages.dat``. Keying on `sql_available` instead means an honest
    slow query waits as long as it needs to, and only a thread that has
    actually ended produces an error.
    """
    while True:
        try:
            return sqlReturnQueue.get(timeout=sql_reply_poll)
        except queue.Empty:
            if not sql_available:
                raise SqlThreadGoneError(
                    'The SQL thread is no longer running, so this query can'
                    ' never be answered. See debug.log for the error that'
                    ' ended it.') from None


def sqlQuery(sql_statement, *args):
    """
    Query sqlite and return results

    :param str sql_statement: SQL statement string
    :param list args: SQL query parameters
    :rtype: list
    """
    _require_sql_thread()
    # `with`, not acquire/release: anything raising in between (or a
    # reply that never arrives) used to leave the lock held, and every
    # other thread that touches the database then blocked forever -- one
    # bad query wedged the whole daemon, API included.
    with sql_lock:
        sqlSubmitQueue.put(sql_statement)

        if args == ():
            sqlSubmitQueue.put('')
        elif isinstance(args[0], (list, tuple)):
            sqlSubmitQueue.put(args[0])
        else:
            sqlSubmitQueue.put(args)
        queryreturn, _ = _await_reply()

    return queryreturn


def sqlExecuteChunked(sql_statement, idCount, *args):
    """Execute chunked SQL statement to avoid argument limit"""
    # SQLITE_MAX_VARIABLE_NUMBER,
    # unfortunately getting/setting isn't exposed to python
    _require_sql_thread()
    sqlExecuteChunked.chunkSize = 999

    if idCount == 0 or idCount > len(args):
        return 0

    total_row_count = 0
    with sql_lock:
        for i in range(
                len(args) - idCount, len(args),
                sqlExecuteChunked.chunkSize - (len(args) - idCount)
        ):
            chunk_slice = args[
                i:i + sqlExecuteChunked.chunkSize - (len(args) - idCount)
            ]
            sqlSubmitQueue.put(
                sql_statement.format(','.join('?' * len(chunk_slice)))
            )
            # first static args, and then iterative chunk
            sqlSubmitQueue.put(
                args[0:len(args) - idCount] + chunk_slice
            )
            ret_val = _await_reply()
            total_row_count += ret_val[1]
        sqlSubmitQueue.put('commit')
    return total_row_count


def sqlExecute(sql_statement, *args):
    """Execute SQL statement (optionally with arguments)"""
    _require_sql_thread()
    with sql_lock:
        sqlSubmitQueue.put(sql_statement)

        if args == ():
            sqlSubmitQueue.put('')
        else:
            sqlSubmitQueue.put(args)
        _, rowcount = _await_reply()
        sqlSubmitQueue.put('commit')
    return rowcount


def sqlExecuteScript(sql_statement):
    """Execute SQL script statement"""

    statements = sql_statement.split(";")
    with SqlBulkExecute() as sql:
        for q in statements:
            sql.execute("{}".format(q))


def sqlStoredProcedure(procName):
    """Schedule procName to be run"""
    _require_sql_thread()
    with sql_lock:
        sqlSubmitQueue.put(procName)
        if procName == "exit":
            sqlSubmitQueue.task_done()
            sqlSubmitQueue.put("terminate")


class SqlBulkExecute(object):
    """This is used when you have to execute the same statement in a cycle."""

    def __enter__(self):
        sql_lock.acquire()
        return self

    def __exit__(self, exc_type, value, traceback):
        sqlSubmitQueue.put('commit')
        sql_lock.release()

    @staticmethod
    def execute(sql_statement, *args):
        """Used for statements that do not return results."""
        _require_sql_thread()
        sqlSubmitQueue.put(sql_statement)

        if args == ():
            sqlSubmitQueue.put('')
        else:
            sqlSubmitQueue.put(args)
        _await_reply()
