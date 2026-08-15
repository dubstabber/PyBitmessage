"""
The peers table, driven through UISignaler exactly as the daemon drives it.

Promoted from the throwaway validation harness the *dialogs-settings*
parcel wrote (``validate_parcel.py``); the assertions and the fake
connection are theirs. Nothing else in the repository covers the peers
table, and it is where the port's two nastiest habits meet:

* the ``userAgent`` column is raw **wire bytes**, so a ``str()`` on it
  renders the ``b'...'`` repr into the UI -- the bug class Phase 4.8
  spent a sweep removing, and one this test actually caught;
* the ``UserRole`` payloads are a native ``Peer`` object and a ``bool``,
  which under Qt4 arrived wrapped in a ``QVariant`` and were unwrapped
  with ``.toPyObject()``. That method does not exist in PyQt6, and the
  *removal* path compares the stored value against a live ``Peer`` -- so
  a regression there does not raise, it just silently stops removing
  rows.

These go through ``signal.emit()`` rather than calling the slot, so Qt
performs the argument marshalling; calling ``updateNetworkStatusTab``
directly would bypass exactly the conversion under test.
"""

import unittest

from PyQt6 import QtCore, QtWidgets  # pylint: disable=import-error

import state
from bitmessageqt.networkstatus import NetworkStatus
from bitmessageqt.uisignaler import UISignaler

from .main import ensure_sql_thread, get_test_app


def ensure_network_state():
    """The two globals the tab reads, initialised as the daemon does.

    ``state.Inventory`` and ``connectionpool.pool`` are placeholders that
    raise ``NotImplementedError`` until ``bitmessagemain`` assigns them
    (``bitmessagemain.py:189``). ``runEveryTwoSeconds`` reads the former
    and ``updateNetworkStatusTab`` the latter, so the tab cannot be
    exercised without both. Neither opens a socket by itself; no network
    thread is started.
    """
    from network import connectionpool

    if isinstance(state.Inventory, state.Placeholder):
        from inventory import Inventory
        state.Inventory = Inventory()
    if connectionpool.pool is None:
        connectionpool.pool = connectionpool.BMConnectionPool()
    return connectionpool.pool


class FakeConnection(object):  # pylint: disable=too-few-public-methods
    """Stands in for a network connection object in the pool"""
    userAgent = b'/PyBitmessage:0.6.3.2/'   # bytes, as it comes off the wire
    tlsVersion = 'TLSv1.3'
    streams = [1]


class StubMainWindow(QtWidgets.QMainWindow):
    """The minimum of MyForm that NetworkStatus reaches for.

    ``updateNetworkStatusTab`` calls ``self.window().setStatusIcon(...)``
    at three points. In the running application the tab lives inside
    MyForm's QTabWidget, so ``window()`` is MyForm; an unparented
    NetworkStatus is its *own* window and the call is an AttributeError.
    Constructing the real MyForm here would drag in the whole daemon-
    facing main window for the sake of one method, so this stands in for
    it -- and recording the colours makes them assertable, which the
    original harness did with a fake object of its own.

    Note this is exactly the kind of failure that hides without
    conftest's excepthook guard: the AttributeError is raised inside a Qt
    signal delivery, gets swallowed, and the test passes with an empty
    table.
    """

    def __init__(self):
        super(StubMainWindow, self).__init__()
        self.status_icons = []

    def setStatusIcon(self, color):
        """Record what the tab asked the tray icon to become"""
        self.status_icons.append(color)


class NetworkStatusTestCase(unittest.TestCase):
    """A NetworkStatus tab wired to its own signaler"""

    @classmethod
    def setUpClass(cls):
        cls.app = get_test_app()
        if not ensure_sql_thread():
            raise unittest.SkipTest('the SQL thread did not become ready')
        cls.pool = ensure_network_state()

    def setUp(self):
        # a private signaler, not UISignaler.get(): the singleton belongs
        # to the real main window when this runs under -t
        self.signaler = UISignaler()
        self.window = StubMainWindow()
        self.widget = NetworkStatus(self.window)
        self.window.setCentralWidget(self.widget)
        state.statusIconColor = 'red'
        self.signaler.updateNetworkStatusTab.connect(
            self.widget.updateNetworkStatusTab)
        self.signaler.updateNumberOfMessagesProcessed.connect(
            self.widget.updateNumberOfMessagesProcessed)
        self.signaler.updateNumberOfPubkeysProcessed.connect(
            self.widget.updateNumberOfPubkeysProcessed)
        self.signaler.updateNumberOfBroadcastsProcessed.connect(
            self.widget.updateNumberOfBroadcastsProcessed)

    def add_peer(self, host='127.0.0.1', port=8444, user_agent=None):
        """Register a fake connection and announce it, as the daemon does"""
        peer = state.Peer(host, port)
        connection = FakeConnection()
        if user_agent is not None:
            connection.userAgent = user_agent
        self.pool.outboundConnections[peer] = connection
        self.addCleanup(self.pool.outboundConnections.pop, peer, None)
        self.signaler.updateNetworkStatusTab.emit(True, True, peer)
        QtWidgets.QApplication.processEvents()
        return peer

    @property
    def table(self):
        """The peers table"""
        return self.widget.tableWidgetConnectionCount


class TestPeersTable(NetworkStatusTestCase):
    """updateNetworkStatusTab(outbound, add, destination)"""

    def test_add_inserts_a_row(self):
        self.add_peer()
        self.assertEqual(self.table.rowCount(), 1)

    def test_row_contents(self):
        """The whole visible row, so a column shift cannot hide"""
        self.add_peer()
        self.assertEqual(
            [self.table.item(0, col).text() for col in range(5)],
            ['127.0.0.1:8444', '-', '/PyBitmessage:0.6.3.2/', 'TLSv1.3', '1'])

    def test_user_agent_is_decoded_not_repr(self):
        """userAgent is bytes; str() on it would render b'...' in the UI"""
        self.add_peer()
        user_agent = self.table.item(0, 2).text()
        self.assertEqual(user_agent, '/PyBitmessage:0.6.3.2/')
        self.assertFalse(
            user_agent.startswith("b'"),
            'the bytes user agent was rendered as its repr')

    def test_user_agent_from_the_real_wire_type_is_decoded(self):
        """
        The wire hands over a **bytearray**, not bytes, and that is what
        actually reaches this table.

        ``AdvancedDispatcher.read_buf`` is a ``bytearray``; ``payload`` is a
        slice of it, so every ``s``-token field ``decode_payload_content``
        produces -- including ``userAgent`` -- is a ``bytearray`` too. And
        ``isinstance(bytearray(), bytes)`` is **False**, so the decode guard
        in ``networkstatus._text`` was skipped and Qt rendered
        ``bytearray(b'/PyBitmessage:0.6.3.2/')`` into the peer table.

        The sibling test above passes plain ``bytes`` -- a type this field
        never actually has -- which is exactly why the bug shipped despite
        having a test named for it. Reported from a real running node.
        """
        self.add_peer(user_agent=bytearray(b'/PyBitmessage:0.6.3.2/'))
        user_agent = self.table.item(0, 2).text()
        self.assertEqual(user_agent, '/PyBitmessage:0.6.3.2/')
        self.assertNotIn(
            'bytearray', user_agent,
            'the bytearray user agent was rendered as its repr')

    def test_userrole_returns_the_native_peer_object(self):
        """QVariant is gone: data() hands back the Python object itself"""
        peer = self.add_peer()
        stored = self.table.item(0, 0).data(QtCore.Qt.ItemDataRole.UserRole)
        self.assertEqual(stored, peer)
        self.assertIsInstance(stored, type(peer))

    def test_userrole_bool_is_a_real_bool(self):
        """The outbound flag is compared with `is True` on the remove path"""
        self.add_peer()
        self.assertIs(
            self.table.item(0, 1).data(QtCore.Qt.ItemDataRole.UserRole), True)

    def test_remove_drops_the_row(self):
        """The path that used .toPyObject() to find the row to delete.

        A regression here does not raise -- the comparison simply never
        matches and disconnected peers accumulate in the table forever.
        """
        peer = self.add_peer()
        self.assertEqual(self.table.rowCount(), 1)
        self.signaler.updateNetworkStatusTab.emit(True, False, peer)
        QtWidgets.QApplication.processEvents()
        self.assertEqual(self.table.rowCount(), 0)

    def test_first_connection_turns_the_status_icon_yellow(self):
        """The tab drives the tray icon; red -> yellow on first peer"""
        self.assertEqual(self.window.status_icons, [])
        self.add_peer()
        self.assertIn('yellow', self.window.status_icons)

    def test_losing_the_last_connection_turns_it_back_to_red(self):
        """rowCount()==0 with a non-red colour must go back to red"""
        peer = self.add_peer()
        state.statusIconColor = 'yellow'
        self.window.status_icons = []
        self.signaler.updateNetworkStatusTab.emit(True, False, peer)
        QtWidgets.QApplication.processEvents()
        self.assertIn('red', self.window.status_icons)

    def test_remove_leaves_other_peers_alone(self):
        """Removing one row must not clear the table"""
        first = self.add_peer(port=8444)
        self.add_peer(port=8445)
        self.assertEqual(self.table.rowCount(), 2)
        self.signaler.updateNetworkStatusTab.emit(True, False, first)
        QtWidgets.QApplication.processEvents()
        self.assertEqual(self.table.rowCount(), 1)
        self.assertEqual(self.table.item(0, 0).text(), '127.0.0.1:8445')


class TestCounterSignals(NetworkStatusTestCase):
    """The three zero-arg counter signals reach their labels"""

    def test_counters_populate_their_labels(self):
        self.signaler.updateNumberOfMessagesProcessed.emit()
        self.signaler.updateNumberOfPubkeysProcessed.emit()
        self.signaler.updateNumberOfBroadcastsProcessed.emit()
        QtWidgets.QApplication.processEvents()
        self.assertTrue(self.widget.labelMessageCount.text())
        self.assertTrue(self.widget.labelPubkeyCount.text())
        self.assertTrue(self.widget.labelBroadcastCount.text())

    def test_counter_label_text_is_translated_and_substituted(self):
        """These use _translate(...).arg(), Contract 6's whole point.

        A leftover '%1' in the label is what a broken .arg() looks like
        from the user's side.
        """
        self.signaler.updateNumberOfMessagesProcessed.emit()
        QtWidgets.QApplication.processEvents()
        text = self.widget.labelMessageCount.text()
        self.assertNotIn('%1', text)
        self.assertIn('0', text)


class TestRetranslate(NetworkStatusTestCase):
    """runEveryTwoSeconds and retranslateUi both go through .arg()"""

    def test_run_every_two_seconds(self):
        """The periodic refresh must not raise or leave a raw marker"""
        self.widget.runEveryTwoSeconds()
        QtWidgets.QApplication.processEvents()
        self.assertNotIn('%1', self.widget.labelTotalConnections.text())

    def test_retranslate_ui(self):
        """Language changes re-run every translated string in the tab"""
        self.widget.retranslateUi()
        self.assertNotIn('%1', self.widget.labelTotalConnections.text())
