"""
The API must never be able to block forever.

The RPC server handles **one request at a time** (``StoppableRPCServer.
serve_forever`` loops over ``handle_request``), so any handler that waits
on a worker thread without a bound takes the entire API down with it —
not just that call. A sweep of the API against live daemons found exactly
that: ``joinChan`` with a version-2 address never returned, and every
later call, on a fresh connection, hung too.

The cause was a request the address generator refuses to process. Its
version check ``continue``\\ s without answering, so
``apiAddressGeneratorReturnQueue.get()`` waited for a reply that was
never coming. Three things are pinned here:

* the generator answers even the requests it refuses;
* the API's wait is bounded, so a future silent path degrades to an
  error rather than a dead node;
* ``helper_sql``'s lock is released on every path — it used to be
  acquired and released around a blocking ``get()``, so one stuck query
  blocked every other thread that touches the database.
"""

import inspect
import queue as queue_module
import threading

import pytest

import api as api_module
import helper_sql
import queues
from class_addressGenerator import addressGenerator


# --------------------------------------------------------------------------- #
# The generator answers requests it refuses                                    #
# --------------------------------------------------------------------------- #
@pytest.fixture
def drained_queues():
    queues.apiAddressGeneratorReturnQueue.queue.clear()
    yield
    queues.apiAddressGeneratorReturnQueue.queue.clear()


@pytest.mark.parametrize('request_tuple', [
    # a v2 chan address: the generator only makes v3 and v4
    ('joinChan', 'BM-onkVu1KKL2UaUss5Upg9vXmqd3esTmV79', '[chan] t', b't',
     True),
    # a structurally wrong request
    ('createChan', 2, 1, '[chan] t', b't', True),
])
def test_generator_unblocks_refused_requests(drained_queues, request_tuple):
    """Whatever it refuses, an API caller must not be left waiting"""
    addressGenerator._unblock_api(request_tuple)
    assert queues.apiAddressGeneratorReturnQueue.get(timeout=5) == []


def test_generator_ignores_non_api_requests(drained_queues):
    """GUI-originated work has no API caller to answer"""
    addressGenerator._unblock_api(('stopThread', 'data'))
    with pytest.raises(queue_module.Empty):
        queues.apiAddressGeneratorReturnQueue.get(timeout=0.2)


def test_every_refusal_path_answers():
    """Guard: a new `continue` in the dispatch must unblock the caller.

    The version check and the malformed-request branch both return early;
    each one needs the _unblock_api call next to it.
    """
    source = inspect.getsource(addressGenerator.run)
    refusals = source.count('                    continue')
    unblocks = source.count('self._unblock_api(queueValue)')
    assert unblocks >= refusals, (
        'an early `continue` in addressGenerator.run does not answer the '
        'API caller (%d continues, %d _unblock_api calls)'
        % (refusals, unblocks))


# --------------------------------------------------------------------------- #
# The API's wait is bounded                                                    #
# --------------------------------------------------------------------------- #
def test_generator_result_times_out(monkeypatch, drained_queues):
    """A reply that never comes becomes an APIError, not a dead node"""
    monkeypatch.setattr(
        api_module.BMRPCDispatcher, '_GENERATOR_TIMEOUT', 0.2)
    with pytest.raises(api_module.APIError) as caught:
        api_module.BMRPCDispatcher._generator_result()
    assert 'did not answer' in caught.value.faultString


def test_generator_result_returns_the_answer(drained_queues):
    queues.apiAddressGeneratorReturnQueue.put(['BM-whatever'])
    assert api_module.BMRPCDispatcher._generator_result() == ['BM-whatever']


def test_no_unbounded_generator_waits_remain():
    with open(api_module.__file__) as src:
        source = src.read()
    assert 'apiAddressGeneratorReturnQueue.get()' not in source


# --------------------------------------------------------------------------- #
# The sql lock is released on every path                                       #
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize('name', [
    'sqlQuery', 'sqlExecute', 'sqlStoredProcedure'])
def test_sql_helpers_use_the_lock_as_a_context_manager(name):
    """acquire()/release() around a blocking get() leaks the lock.

    Whoever leaks it blocks every other thread that touches the
    database, which is how a single stuck query wedged the daemon.
    """
    source = inspect.getsource(getattr(helper_sql, name))
    assert 'with sql_lock:' in source
    assert 'sql_lock.acquire()' not in source


def test_sql_lock_is_released_when_a_query_raises(monkeypatch):
    """The lock must be free again after a failure"""
    monkeypatch.setattr(helper_sql, 'sql_available', True)

    class ExplodingQueue(object):
        @staticmethod
        def put(*args, **kwargs):
            raise RuntimeError('sql thread is gone')

    monkeypatch.setattr(helper_sql, 'sqlSubmitQueue', ExplodingQueue)
    with pytest.raises(RuntimeError):
        helper_sql.sqlQuery('SELECT 1')
    # a leaked lock would make this fail
    assert helper_sql.sql_lock.acquire(timeout=1)
    helper_sql.sql_lock.release()


def test_sql_lock_is_a_plain_lock():
    """The guard above assumes a non-reentrant lock"""
    assert isinstance(helper_sql.sql_lock, type(threading.Lock()))
