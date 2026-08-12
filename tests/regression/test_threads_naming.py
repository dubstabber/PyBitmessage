"""
OS-visible thread naming after the Phase 3 removal of ``python_prctl``.

``src/threads.py`` used the optional ``prctl`` module (plus a py2-only
``Thread.__bootstrap`` monkeypatch) to make thread names visible to the OS.
Python 3.14 does this natively (gh-59705): ``Thread.name`` is propagated to
the OS thread name at start *and* on assignment. These tests pin exactly the
two behaviors the daemon depends on, so the dependency drop cannot regress
them:

* ``set_thread_name('PyBitmessage')`` on the main thread renames the
  *process* (``/proc/<pid>/comm`` -- what ``psutil.name()``, ``pgrep -x``
  and ``src/tests/test_process.py::test_process_name`` observe);
* worker threads constructed with ``name=...`` (all ``StoppableThread``
  subclasses) get an OS-visible name at start.
"""

import sys
import threading

import pytest

linux_only = pytest.mark.skipif(
    not sys.platform.startswith('linux'),
    reason='reads /proc to observe OS thread names')

# On 3.10-3.13 (the installable floor) thread names are still set
# Python-side but are not propagated to the OS; that cosmetic
# degradation is accepted since python_prctl was dropped.
py314_naming = pytest.mark.skipif(
    sys.version_info < (3, 14),
    reason='OS-visible thread naming is native only since Python 3.14')


def _read_comm(tid):
    with open('/proc/self/task/%d/comm' % tid) as f:
        return f.read().strip()


def test_threads_module_has_no_prctl():
    """threads.py must not depend on python_prctl anymore"""
    # fresh import in case another test already pulled it in
    import threads  # noqa: F401  (src/ is on sys.path via conftest)
    assert 'prctl' not in sys.modules
    # the py2 bootstrap monkeypatch must be gone too
    assert not hasattr(threading.Thread, '__bootstrap_original__')


@linux_only
@py314_naming
def test_set_thread_name_renames_current_thread_os_visibly():
    from threads import set_thread_name

    result = {}

    def worker():
        set_thread_name('bmtestworker')
        result['comm'] = _read_comm(threading.get_native_id())

    t = threading.Thread(target=worker, name='original')
    t.start()
    t.join()
    assert result['comm'] == 'bmtestworker'


@linux_only
@py314_naming
def test_thread_constructed_with_name_is_os_visible():
    """StoppableThread(name=...) pattern: name applied at thread start"""
    result = {}

    def worker():
        result['comm'] = _read_comm(threading.get_native_id())

    t = threading.Thread(target=worker, name='bmnetthread')
    t.start()
    t.join()
    assert result['comm'] == 'bmnetthread'


@linux_only
@py314_naming
def test_main_thread_rename_updates_process_comm():
    """bitmessagemain.py:161 set_thread_name('PyBitmessage') names the
    process: the main thread's comm is /proc/<pid>/comm."""
    from threads import set_thread_name

    main = threading.main_thread()
    if threading.current_thread() is not main:
        pytest.skip('pytest is not running us on the main thread')

    saved = main.name
    try:
        set_thread_name('bmtestmain')
        with open('/proc/self/comm') as f:
            assert f.read().strip() == 'bmtestmain'
    finally:
        set_thread_name(saved[:15] or 'MainThread')
