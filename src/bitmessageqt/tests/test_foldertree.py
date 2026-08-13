"""
The messagelist item types, and the str/bytes boundary they sit on.

``MessageList_TimeWidget`` is the one Qt item in the GUI that carries a
value straight back into SQL: the msgid it stores under ``UserRole`` is
fed to ``sqlQuery``/``sqlExecute`` by the main window to delete, move and
mark messages read.  Two things about it changed with the port and both
fail *silently* if they regress:

* ``QByteArray(str)`` is a ``TypeError`` in PyQt6 -- and a real user's
  inbox turned out to hold **both** storage classes (4 BLOB rows and 4
  TEXT rows), because ``msgid blob`` is a SQLite affinity, not a
  constraint.  That ``TypeError`` aborted ``loadMessagelist`` between
  ``setUpdatesEnabled(False)`` and its restore, so the message panel
  froze and kept repainting stale content.
* The value must come back **in the type it was stored with**.  Coercing
  it is worse than crashing: measured on that profile, a TEXT msgid
  coerced to bytes matches the *BLOB duplicate* -- the wrong message --
  and on a database without such a duplicate it matches nothing at all.
  Either way trash / mark-read / reply silently act on the wrong row or
  no row, the exact bug class Phase 4.8 swept out of the API.

``TimestampRole`` is asserted to be an ``int`` for the same reason: the
``<`` overload sorts the Received column with it, and comparing an int
against a str raises, while comparing two strs sorts 9 after 10.

These tests need no backend: the items are constructed directly.
"""

import time
import unittest

from PyQt6 import QtCore  # pylint: disable=import-error

from bitmessageqt import foldertree

from .main import get_test_app

SAMPLE_MSGID = (
    b'\x9a\x00\xd4\xbf\x90\x1b\x9dN\xa19O\x0f\xb3Xr[('
    b'\x3f\xd4\xbf\x90\x1b\x9dN\xa19O\x0f\xb3Xr[')


class TestMessageListTimeWidget(unittest.TestCase):
    """The Received-column item"""

    @classmethod
    def setUpClass(cls):
        cls.app = get_test_app()

    def test_msgid_round_trips_as_bytes(self):
        """UserRole must hand back the exact bytes it was given"""
        item = foldertree.MessageList_TimeWidget(
            'label', False, 1600000000, SAMPLE_MSGID)
        stored = item.data(QtCore.Qt.ItemDataRole.UserRole)
        self.assertIsInstance(stored, bytes)
        self.assertEqual(stored, SAMPLE_MSGID)

    def test_msgid_str_is_preserved_not_coerced(self):
        """A TEXT-stored msgid must survive as the identical str.

        The real defect: QByteArray(str) raised, killing the whole
        message list. The tempting fix -- encode it to bytes -- is worse,
        because SQLite does not equate BLOB to TEXT, so the value would
        match the wrong row or no row when it goes back into SQL.
        """
        legacy = '27e644765a3e4b2e973ee7ccf958ea20'   # from a real inbox
        item = foldertree.MessageList_TimeWidget(
            'label', False, 1600000000, legacy)
        stored = item.data(QtCore.Qt.ItemDataRole.UserRole)
        self.assertIsInstance(stored, str)
        self.assertEqual(stored, legacy)

    def test_msgid_is_not_stringified(self):
        """str(QByteArray) is the b'...' repr; that must never leak out.

        Compared against the exact value the bug produced, so this fails
        with a readable diff rather than an incidental TypeError.
        """
        item = foldertree.MessageList_TimeWidget(
            'label', False, 1600000000, SAMPLE_MSGID)
        stored = item.data(QtCore.Qt.ItemDataRole.UserRole)
        bugged = str(QtCore.QByteArray(SAMPLE_MSGID))
        self.assertNotIsInstance(stored, str)
        self.assertNotEqual(stored, bugged)
        self.assertEqual(len(stored), len(SAMPLE_MSGID))

    def test_default_msgid_is_empty_bytes(self):
        """The default changed from '' to b'' -- QByteArray(str) raises"""
        item = foldertree.MessageList_TimeWidget('label', False, 1600000000)
        self.assertEqual(item.data(QtCore.Qt.ItemDataRole.UserRole), b'')

    def test_timestamp_is_an_int(self):
        """TimestampRole is what the < overload sorts on"""
        item = foldertree.MessageList_TimeWidget(
            'label', False, 1600000000, SAMPLE_MSGID)
        stored = item.data(foldertree.TimestampRole)
        self.assertIsInstance(stored, int)
        self.assertEqual(stored, 1600000000)

    def test_float_timestamp_is_coerced(self):
        """time.time() is a float; the role must still yield an int"""
        now = time.time()
        item = foldertree.MessageList_TimeWidget('label', False, now)
        self.assertIsInstance(
            item.data(foldertree.TimestampRole), int)
        self.assertEqual(item.data(foldertree.TimestampRole), int(now))

    def test_sorts_numerically_not_alphabetically(self):
        """The whole reason this class exists instead of QTableWidgetItem"""
        older = foldertree.MessageList_TimeWidget('a', False, 9)
        newer = foldertree.MessageList_TimeWidget('b', False, 10)
        self.assertTrue(older < newer)
        self.assertFalse(newer < older)

    def test_timestamp_role_does_not_collide_with_qt(self):
        """UserRole + 1 must stay above every built-in ItemDataRole"""
        self.assertGreater(
            foldertree.TimestampRole,
            QtCore.Qt.ItemDataRole.UserRole)

    def test_label_is_returned_for_display(self):
        """DisplayRole still yields the human-readable time string"""
        item = foldertree.MessageList_TimeWidget(
            'Jan 1, 2020', False, 1577836800, SAMPLE_MSGID)
        self.assertEqual(
            item.data(QtCore.Qt.ItemDataRole.DisplayRole), 'Jan 1, 2020')


class TestMessageListSubjectWidget(unittest.TestCase):
    """The Subject-column item"""

    @classmethod
    def setUpClass(cls):
        cls.app = get_test_app()

    def test_subject_under_userrole(self):
        """UserRole carries the unabbreviated subject"""
        item = foldertree.MessageList_SubjectWidget(
            'full subject', 'full sub...', False)
        self.assertEqual(
            item.data(QtCore.Qt.ItemDataRole.UserRole), 'full subject')

    def test_tooltip_is_escaped(self):
        """cgi.escape -> html.escape; the tooltip is rendered as rich text"""
        item = foldertree.MessageList_SubjectWidget(
            '<script>x</script>', 'label', False)
        tooltip = item.data(QtCore.Qt.ItemDataRole.ToolTipRole)
        self.assertNotIn('<script>', tooltip)
        self.assertIn('&lt;script&gt;', tooltip)

    def test_tolerates_a_bytes_subject(self):
        """sqlQuery hands back str, but a stray blob must not crash the UI"""
        item = foldertree.MessageList_SubjectWidget(
            'café'.encode('utf-8'), 'label', False)
        self.assertIn(
            'caf', item.data(QtCore.Qt.ItemDataRole.ToolTipRole))
