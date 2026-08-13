"""
The daemon -> GUI bridge: UISignalQueue -> UISignaler -> a connected slot.

``UISignaler`` is a ``QThread`` that drains ``queues.UISignalQueue`` and
re-emits each command as a Qt signal.  The port replaced
``self.emit(SIGNAL("name(PyQt_PyObject)"), ...)`` with ``pyqtSignal``
class attributes, and that swap has a failure mode the old mechanism did
not: a signal whose *name* or *arity* no longer matches what ``run()``
emits raises inside the signaler thread, where nothing in the GUI is
watching.  The status bar simply stops updating.

So these tests drive the real ``run()`` loop and assert the payload that
comes out the other end, rather than checking that an attribute exists.
``run()`` is called directly on the calling thread over a *private*
queue, and stops when that queue runs dry -- no thread is started and
nothing is left running afterwards.

The queue has to be private rather than the module-level one.  Under
``bitmessagemain.py -t`` -- and in any pytest run that has already built
a main window, since ``MyForm.__init__`` calls ``UISignalThread.start()``
-- a real UISignaler is draining ``queues.UISignalQueue`` in the
background.  Sharing that queue means the two consumers race for every
command: the test would block forever waiting for an item the real
signaler had already taken, and would meanwhile be stealing the
application's own status updates.

Contract 2 (docs/modernization/gui-port-contracts.md) freezes these
names; the daemon puts these tuples on the queue and cannot be changed
to match the GUI.
"""

import queue
import threading
import unittest

import queues
from bitmessageqt.uisignaler import UISignaler

from .main import get_test_app


class StopSignaler(Exception):
    """Sentinel used to break out of the signaler's infinite loop"""


class _DrainOnceQueue(queue.Queue):
    """A queue that stops ``UISignaler.run()`` once it is exhausted.

    Only the thread driving the test sees the sentinel; a real signaler
    thread that happens to look at this object gets ordinary blocking
    behaviour rather than an exception that would kill it.
    """

    def __init__(self, owner):
        queue.Queue.__init__(self)
        self.owner = owner

    def get(self, *args, **kwargs):
        if threading.current_thread() is self.owner and self.empty():
            raise StopSignaler()
        return queue.Queue.get(self, *args, **kwargs)


class UISignalerTestCase(unittest.TestCase):
    """Drive UISignaler.run() over a queue loaded in advance"""

    @classmethod
    def setUpClass(cls):
        cls.app = get_test_app()

    def setUp(self):
        # Not UISignaler.get(): that singleton belongs to the real main
        # window when these run under bitmessagemain.py -t, and it is
        # already started and connected to its slots.
        self.signaler = UISignaler()

    def run_signaler(self, commands):
        """Feed *commands* through the real run() loop, then stop it"""
        private = _DrainOnceQueue(threading.current_thread())
        for command in commands:
            private.put(command)

        original = queues.UISignalQueue
        queues.UISignalQueue = private
        try:
            self.signaler.run()
        except StopSignaler:
            pass
        finally:
            queues.UISignalQueue = original


class TestUISignalerRoundTrip(UISignalerTestCase):
    """A queue command must reach a connected slot with its payload"""

    def test_update_status_bar(self):
        """The most-used command in the whole bridge"""
        received = []
        self.signaler.updateStatusBar.connect(received.append)
        self.run_signaler([('updateStatusBar', 'hello')])
        self.assertEqual(received, ['hello'])

    def test_update_status_bar_tuple_payload(self):
        """updateStatusBar also carries (message, priority) tuples"""
        received = []
        self.signaler.updateStatusBar.connect(received.append)
        self.run_signaler([('updateStatusBar', ('busy', 1))])
        self.assertEqual(received, [('busy', 1)])

    def test_write_new_address_to_table_coerces_stream(self):
        """Contract 2: the third argument is str(streamNumber)"""
        received = []
        self.signaler.writeNewAddressToTable.connect(
            lambda *args: received.append(args))
        self.run_signaler([
            ('writeNewAddressToTable', ('label', 'BM-2cTest', 1))])
        self.assertEqual(received, [('label', 'BM-2cTest', '1')])

    def test_display_new_inbox_message_unpacks_five_values(self):
        """A wrong arity here would raise inside the signaler thread"""
        received = []
        self.signaler.displayNewInboxMessage.connect(
            lambda *args: received.append(args))
        payload = (b'\x01\x02', 'to', 'from', 'subject', 'body')
        self.run_signaler([('displayNewInboxMessage', payload)])
        self.assertEqual(received, [payload])

    def test_display_new_sent_message_unpacks_six_values(self):
        """displayNewSentMessage is the only six-argument signal"""
        received = []
        self.signaler.displayNewSentMessage.connect(
            lambda *args: received.append(args))
        payload = ('to', 'fromLabel', 'from', 'subject', 'message', b'ack')
        self.run_signaler([('displayNewSentMessage', payload)])
        self.assertEqual(received, [payload])

    def test_msgid_payload_stays_bytes(self):
        """object-typed signals must not coerce bytes to str"""
        received = []
        self.signaler.removeInboxRowByMsgid.connect(received.append)
        self.run_signaler([('removeInboxRowByMsgid', b'\xde\xad\xbe\xef')])
        self.assertEqual(received, [b'\xde\xad\xbe\xef'])
        self.assertIsInstance(received[0], bytes)

    def test_argumentless_signal(self):
        """The counters carry no payload at all"""
        received = []
        self.signaler.updateNumberOfMessagesProcessed.connect(
            lambda: received.append(True))
        self.run_signaler([('updateNumberOfMessagesProcessed', None)])
        self.assertEqual(received, [True])

    def test_alert_maps_to_displayAlert(self):
        """The one command whose name differs from its signal"""
        received = []
        self.signaler.displayAlert.connect(
            lambda *args: received.append(args))
        self.run_signaler([('alert', ('title', 'text', False))])
        self.assertEqual(received, [('title', 'text', False)])

    def test_several_commands_in_order(self):
        """The loop keeps draining after the first command"""
        received = []
        self.signaler.updateStatusBar.connect(received.append)
        self.run_signaler([
            ('updateStatusBar', 'one'),
            ('updateStatusBar', 'two'),
            ('updateStatusBar', 'three'),
        ])
        self.assertEqual(received, ['one', 'two', 'three'])

    def test_unknown_command_is_ignored(self):
        """An unrecognised command warns but must not kill the thread"""
        received = []
        self.signaler.updateStatusBar.connect(received.append)
        self.run_signaler([
            ('noSuchCommand', 'ignored'),
            ('updateStatusBar', 'still running'),
        ])
        self.assertEqual(received, ['still running'])


class TestUISignalerContract(UISignalerTestCase):
    """The frozen signal set (Contract 2)"""

    #: command name -> signal name; identical except for 'alert'
    EXPECTED = (
        'writeNewAddressToTable', 'updateStatusBar',
        'updateSentItemStatusByToAddress', 'updateSentItemStatusByAckdata',
        'displayNewInboxMessage', 'displayNewSentMessage',
        'updateNetworkStatusTab', 'updateNumberOfMessagesProcessed',
        'updateNumberOfPubkeysProcessed',
        'updateNumberOfBroadcastsProcessed', 'setStatusIcon',
        'changedInboxUnread', 'rerenderMessagelistFromLabels',
        'rerenderMessagelistToLabels', 'rerenderAddressBook',
        'rerenderSubscriptions', 'rerenderBlackWhiteList',
        'removeInboxRowByMsgid', 'newVersionAvailable', 'displayAlert',
    )

    def test_every_contracted_signal_exists_and_is_connectable(self):
        """A missing name is an AttributeError in the consuming dialog"""
        for name in self.EXPECTED:
            signal = getattr(self.signaler, name, None)
            self.assertIsNotNone(signal, 'UISignaler has no %s' % name)
            signal.connect(lambda *args: None)

    def test_get_returns_a_process_wide_singleton(self):
        """Every tab calls UISignaler.get() and connects to the same one"""
        self.assertIs(UISignaler.get(), UISignaler.get())

    def test_signaler_is_a_qthread(self):
        """It must be startable as a thread by the main window"""
        from PyQt6.QtCore import QThread  # pylint: disable=import-error
        self.assertIsInstance(self.signaler, QThread)
        self.assertFalse(self.signaler.isRunning())
