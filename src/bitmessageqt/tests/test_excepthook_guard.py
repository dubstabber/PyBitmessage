"""
Meta-tests for the ``fail_on_exception_in_qt_virtual`` guard in conftest.

The guard exists because an exception raised inside a Python override of
a Qt virtual, while Qt is the caller, never reaches the calling frame --
it goes to ``sys.excepthook``, and the shipped ``debug.py`` hook swallows
it silently. Without the guard a test can render a whole view, have
``data()`` raise on every single cell, and still pass.

A guard that does not fire is worse than no guard, because it justifies
trusting the suite. These pin that it fires, and that it stays quiet when
nothing is wrong.

Written as plain functions rather than ``unittest.TestCase`` methods so
they can request the fixture by name and inspect what it recorded; they
are pytest-only and contribute nothing to the ``-t`` run.
"""

from PyQt6 import QtGui, QtWidgets  # pylint: disable=import-error


class ExplodingItem(QtWidgets.QTableWidgetItem):
    """A table item whose data() raises for every role Qt asks about"""

    def data(self, role):
        raise RuntimeError('deliberate failure inside data()')


def _render(widget):
    """Force Qt (C++) to call the item's virtuals for real"""
    widget.resize(200, 60)
    widget.render(QtGui.QPixmap(widget.size()))


def test_guard_catches_exception_raised_inside_a_qt_virtual(
        fail_on_exception_in_qt_virtual, qapp):
    """The failure mode the guard exists for"""
    recorded = fail_on_exception_in_qt_virtual

    table = QtWidgets.QTableWidget(1, 1)
    table.setItem(0, 0, ExplodingItem())
    _render(table)

    assert recorded, (
        'render() called data() but nothing was recorded -- the guard is'
        ' not installed, and every "no exception raised" assertion in'
        ' this suite is worthless')
    assert any(
        issubclass(exc_type, RuntimeError) for exc_type, _, _ in recorded)
    # consumed: leave the list empty or the guard fails this test at teardown
    recorded.clear()


def test_guard_is_quiet_when_nothing_raises(
        fail_on_exception_in_qt_virtual, qapp):
    """The negative control: no false positives on a healthy widget"""
    recorded = fail_on_exception_in_qt_virtual

    table = QtWidgets.QTableWidget(1, 1)
    table.setItem(0, 0, QtWidgets.QTableWidgetItem('fine'))
    _render(table)

    assert recorded == []


def test_real_foldertree_items_survive_a_qt_driven_render(
        fail_on_exception_in_qt_virtual, qapp):
    """The overrides this port actually changed, driven from C++.

    foldertree has 17 data()/setData() overrides that call config.get*
    and sqlQuery. Calling them from Python -- which the rest of the suite
    does -- cannot catch a failure on the C++ side of the conversion.
    """
    import pytest

    from bitmessageqt import foldertree

    from .main import ensure_sql_thread

    if not ensure_sql_thread():
        pytest.skip('the SQL thread did not become ready')

    recorded = fail_on_exception_in_qt_virtual

    table = QtWidgets.QTableWidget(1, 3)
    table.setItem(0, 0, foldertree.MessageList_AddressWidget(
        address='BM-2cTest', label='someone', unread=False))
    table.setItem(0, 1, foldertree.MessageList_SubjectWidget(
        subject='a subject', label='a subject', unread=True))
    table.setItem(0, 2, foldertree.MessageList_TimeWidget(
        label='Jan 1', unread=False, timestamp=1577836800, msgid=b'\x01\x02'))
    _render(table)

    # sortItems() makes Qt call __lt__ and data(TimestampRole) from C++
    table.sortItems(2)

    assert recorded == [], 'a foldertree override raised under Qt dispatch'
