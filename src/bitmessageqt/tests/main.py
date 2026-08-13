"""Common definitions for bitmessageqt tests"""
# pylint: disable=import-error
import sys
import threading
import unittest
import queue

from PyQt6 import QtCore, QtWidgets

from bmconfigparser import config
from tr import _translate
import queues


# pylint: disable=too-few-public-methods
class TestApp(QtWidgets.QApplication):
    """Lightweight QApplication subclass for tests, without the heavy
    BitmessageQtApplication init (QLocalSocket singleton check,
    organisation metadata, etc.)."""

    @staticmethod
    def get_windowstyle():
        """Get window style set in config or default.

        Delegates to the real application class rather than copying its
        logic: the copy that used to live here had already gone stale
        (it defaulted to 'GTK+', which Qt6's QStyleFactory does not
        provide), and settings.py compares the two for equality.
        """
        from bitmessageqt import BitmessageQtApplication
        return BitmessageQtApplication.get_windowstyle()


def get_test_app():
    """Return the existing QApplication or create a TestApp.

    If the running app is a plain QApplication (missing get_windowstyle),
    patch in the required methods from TestApp."""
    app = QtWidgets.QApplication.instance()
    if app is None:
        return TestApp(sys.argv[:1])
    if not hasattr(app, 'get_windowstyle'):
        # Bolt on the methods the tests expect; this happens when
        # another test already created a bare QApplication.
        app.get_windowstyle = TestApp.get_windowstyle
    return app


def ensure_sql_thread(timeout=30):
    """Start the real SQL thread unless a daemon already did.

    Several foldertree/account overrides call ``sqlQuery`` (which asserts
    ``sql_available``), so widgets carrying an address cannot be built at
    all without it. Under ``bitmessagemain.py -t`` the daemon's thread is
    already up and this is a no-op; under pytest it runs against the
    sandboxed ``BITMESSAGE_HOME`` from conftest. No network thread is
    started either way.
    """
    import helper_sql
    if helper_sql.sql_available:
        return True
    from class_sqlThread import sqlThread
    thread = sqlThread()
    thread.daemon = True
    thread.start()
    return helper_sql.sql_ready.wait(timeout)


def require_daemon_thread(name):
    """Skip the calling test unless daemon thread *name* is running.

    The live-backend tests do not merely fail without their daemon
    threads -- they *hang*. ``support.createAddressIfNeeded`` loops on
    ``while state.shutdown == 0 and not checkHasNormalAddress()``,
    waiting for an addressGenerator that will never answer. Under
    ``bitmessagemain.py -t`` the thread is there and nothing is skipped;
    anywhere else this turns an unbounded wait into a clear skip.
    """
    for thread in threading.enumerate():
        if thread.name == name:
            return
    raise unittest.SkipTest(
        'the %s thread is not running: this test needs a live backend'
        ' (run it via bitmessagemain.py -t)' % name)


class TestBase(unittest.TestCase):
    """Base class for bitmessageqt test case.

    Live-backend tier: this builds the real main window, so it only runs
    under ``bitmessagemain.py -t``.
    """

    @classmethod
    def setUpClass(cls):
        """Provide the UI test cases with common settings"""
        cls.config = config
        cls.app = get_test_app()

    def setUp(self):
        # imported here, not at module level: bitmessageqt/__init__.py
        # pulls in the whole daemon-facing main window, and the modules
        # that only need get_test_app() must not pay for that.
        import bitmessageqt
        self.app = self.__class__.app
        self.window = self.app.activeWindow()
        if not self.window:
            self.window = bitmessageqt.MyForm()
            self.window.appIndicatorInit(self.app)

    def tearDown(self):
        """Search for exceptions in closures called by timer and fail if any"""
        # self.app.deleteLater()
        concerning = []
        while True:
            try:
                thread, exc = queues.excQueue.get(block=False)
            except queue.Empty:
                break
            if thread == 'tests':
                concerning.append(exc)
        if concerning:
            self.fail(
                'Exceptions found in the main thread:\n%s' % '\n'.join((
                    str(e) for e in concerning
                )))


class TestMain(unittest.TestCase):
    """Test case for main window - basic features"""

    def test_translate(self):
        """Check the results of _translate() with various args.

        Qt4 returned a QString here; QString does not exist in PyQt6 and
        _translate now returns a str subclass that keeps QString's
        .arg() (see docs/modernization/gui-port-contracts.md, Contract 6).
        """
        translated = _translate("MainWindow", "Test")
        self.assertIsInstance(translated, str)
        self.assertEqual(translated, "Test")
        self.assertTrue(hasattr(translated, 'arg'))


class TestUISignaler(TestBase):
    """Test case for UISignalQueue"""

    def test_updateStatusBar(self):
        """Check arguments order of updateStatusBar command"""
        queues.UISignalQueue.put((
            'updateStatusBar', (
                _translate("test", "Testing updateStatusBar..."), 1)
        ))

        QtCore.QTimer.singleShot(60, self.app.quit)
        self.app.exec()
        # self.app.processEvents(
        #     QtCore.QEventLoop.ProcessEventsFlag.AllEvents, 60)
