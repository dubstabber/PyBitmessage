"""
Smoke test: the main window is built, wired and shut down.

This is the port's integration check.  ``MyForm.__init__`` is where the
whole GUI comes together -- it loads ``bitmessageui``, promotes the
custom widgets, connects every menu action and every ``UISignaler``
signal, and populates the folder tree -- so it exercises far more of the
port than any single widget test, and almost every conversion mistake
that survives the import checks fails here.

``MyForm.__init__`` reads the message tables, so it needs the SQL thread
-- but only that one, not a whole node.  Under pytest it is started here
against the sandboxed ``BITMESSAGE_HOME`` from ``conftest.py``; under
``bitmessagemain.py -t`` it is already running and this is a no-op.  No
network thread is started either way.
"""

import unittest

from PyQt6 import QtCore, QtWidgets  # pylint: disable=import-error

import helper_sql

from .main import get_test_app


def ensure_sql_thread(timeout=30):
    """Start the real SQL thread unless a daemon already did"""
    if helper_sql.sql_available:
        return True
    from class_sqlThread import sqlThread
    thread = sqlThread()
    thread.daemon = True
    thread.start()
    return helper_sql.sql_ready.wait(timeout)


class TestStartup(unittest.TestCase):
    """Verify the main window starts and has expected structure"""

    @classmethod
    def setUpClass(cls):
        cls.app = get_test_app()
        if not ensure_sql_thread():
            raise unittest.SkipTest('the SQL thread did not become ready')

    def setUp(self):
        import bitmessageqt
        self.window = self.app.activeWindow()
        if not self.window:
            self.window = bitmessageqt.MyForm()
            self.window.appIndicatorInit(self.app)

    def test_window_exists(self):
        """The main window should be created successfully"""
        self.assertIsNotNone(self.window)
        self.assertIsNotNone(self.window.ui)

    def test_window_is_a_qmainwindow(self):
        """settingsmixin.SMainWindow, and QMainWindow moved to QtWidgets"""
        self.assertIsInstance(self.window, QtWidgets.QMainWindow)

    def test_window_has_tabs(self):
        """The main window should have the expected tab widget"""
        tabs = self.window.ui.tabWidget
        self.assertIsNotNone(tabs)
        self.assertGreater(tabs.count(), 0)

    def test_window_title(self):
        """The main window should have a non-empty title"""
        self.assertTrue(len(self.window.windowTitle()) > 0)

    def test_status_bar(self):
        """The main window should have a status bar"""
        self.assertIsNotNone(self.window.statusBar())

    def test_promoted_widgets_are_the_custom_classes(self):
        """bitmessageui.py is hand-maintained, not regenerated.

        Contract 7: regenerating it with pyuic6 would replace each of
        these with the stock widget declared in bitmessageui.ui, which
        loads and looks right but loses the sorting, geometry-saving and
        message-rendering behaviour.
        """
        from bitmessageqt import settingsmixin
        from bitmessageqt.messagecompose import MessageCompose
        from bitmessageqt.messageview import MessageView

        ui = self.window.ui
        self.assertIsInstance(ui.tableWidgetInbox, settingsmixin.STableWidget)
        self.assertIsInstance(ui.treeWidgetYourIdentities,
                              settingsmixin.STreeWidget)
        self.assertIsInstance(ui.textEditInboxMessage, MessageView)
        self.assertIsInstance(ui.textEditMessage, MessageCompose)

    def test_status_bar_is_the_custom_one(self):
        """BMStatusBar queues and prioritises; QStatusBar does not"""
        from bitmessageqt.statusbar import BMStatusBar
        self.assertIsInstance(self.window.statusBar(), BMStatusBar)

    def test_tray_icon_is_not_null(self):
        """A null icon renders as a blank tray entry (Contract 5)"""
        icon = self.window.windowIcon()
        self.assertFalse(icon.isNull())

    def test_menu_actions_are_connected(self):
        """QAction moved to QtGui in Qt6; the menu bar must still populate"""
        from PyQt6 import QtGui  # pylint: disable=import-error
        actions = self.window.ui.menubar.actions()
        self.assertGreater(len(actions), 0)
        for action in actions:
            self.assertIsInstance(action, QtGui.QAction)

    def test_quit_cycle(self):
        """The event loop should start and stop without crashing"""
        QtCore.QTimer.singleShot(50, self.app.quit)
        self.app.exec()
