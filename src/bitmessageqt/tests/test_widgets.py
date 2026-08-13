"""
Unit tests for individual bitmessageqt widgets.

Offscreen tier: these construct the real widget under test and nothing
else -- no daemon threads, no database writes, no network.  Under pytest
``conftest.py`` selects Qt's offscreen platform plugin, so no X server
(and no Xvfb) is needed; under ``bitmessagemain.py -t`` they run on
whatever display ``core.py`` arranged.

Constructing a widget for real is the point: a scoped-enum or
QtGui/QtWidgets mistake inside a constructor body only fires when that
constructor runs, so an import check alone would miss it.
"""

import os
import unittest

from PyQt6 import QtCore, QtGui, QtWidgets  # pylint: disable=import-error

from .main import get_test_app


class WidgetTestCase(unittest.TestCase):
    """Base for tests that need a QApplication but no backend"""

    @classmethod
    def setUpClass(cls):
        cls.app = get_test_app()


class TestSafeHTMLParser(WidgetTestCase):
    """Test the SafeHTMLParser used for message rendering"""

    def test_sanitise(self):
        """Check that dangerous HTML is stripped"""
        from bitmessageqt.safehtmlparser import SafeHTMLParser
        parser = SafeHTMLParser()
        parser.reset()
        parser.reset_safe()
        parser.feed("<b>hello</b> <script/>alert('x')</script> &amp; world")
        self.assertIn("hello", parser.sanitised)
        self.assertNotIn("<script", parser.sanitised)

    def test_sanitised_is_str(self):
        """The result feeds QTextBrowser.setHtml, which wants str.

        HTMLParser moved from the removed ``HTMLParser`` module to
        ``html.parser`` and is text-only in Python 3; a bytes leak here
        would render as a b'...' repr in the message pane.
        """
        from bitmessageqt.safehtmlparser import SafeHTMLParser
        parser = SafeHTMLParser()
        parser.reset()
        parser.reset_safe()
        parser.feed("plain text")
        self.assertIsInstance(parser.sanitised, str)

    def test_detects_html(self):
        """is_html() decides whether MessageView renders HTML or text"""
        from bitmessageqt.safehtmlparser import SafeHTMLParser
        self.assertTrue(SafeHTMLParser().is_html("<b>bold</b>"))
        self.assertFalse(SafeHTMLParser().is_html("just text"))


class TestMessageView(WidgetTestCase):
    """Test the MessageView widget in isolation"""

    def test_create_messageview(self):
        """MessageView widget can be instantiated"""
        from bitmessageqt.messageview import MessageView
        widget = MessageView(None)
        self.assertIsNotNone(widget)

    def test_messageview_set_content(self):
        """MessageView.setContent renders the given text"""
        from bitmessageqt.messageview import MessageView
        widget = MessageView(None)
        widget.setContent("Hello, this is a <b>test</b> message.")
        self.assertIn("test", widget.toPlainText())

    def test_messageview_is_a_textbrowser(self):
        """QTextBrowser moved QtGui -> QtWidgets in Qt6"""
        from bitmessageqt.messageview import MessageView
        self.assertTrue(issubclass(MessageView, QtWidgets.QTextBrowser))


class TestMessageCompose(WidgetTestCase):
    """Test the message composition widget"""

    def test_create_messagecompose(self):
        """MessageCompose can be instantiated and holds text"""
        from bitmessageqt.messagecompose import MessageCompose
        widget = MessageCompose(None)
        widget.setPlainText("hello")
        self.assertEqual(widget.toPlainText(), "hello")

    def test_reset_returns_str(self):
        """Composed text goes into a queue tuple as str (Contract 4.1)"""
        from bitmessageqt.messagecompose import MessageCompose
        widget = MessageCompose(None)
        widget.setPlainText("body")
        self.assertIsInstance(widget.toPlainText(), str)


class TestAddressValidator(WidgetTestCase):
    """Test the AddressValidator"""

    def test_create_validator(self):
        """AddressValidator can be instantiated with a buttonBox"""
        from bitmessageqt.addressvalidator import AddressValidator
        line_edit = QtWidgets.QLineEdit()
        # AddressValidator.setParams() reads the Ok button label on init,
        # so a real QDialogButtonBox is the simplest way to satisfy that.
        button_box = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.StandardButton.Ok)
        validator = AddressValidator(line_edit, buttonBox=button_box)
        self.assertIsNotNone(validator)
        self.assertFalse(validator.isValid)

    def test_validator_returns_a_scoped_state(self):
        """QValidator.validate must return a QValidator.State in Qt6.

        Returning the bare int that Qt4 used would compare False against
        every State member, so the dialog would never enable its Ok
        button. This calls validate() from Python, which checks the
        return *type* but not the C++ dispatch -- see the keystroke test
        below for that half.
        """
        from bitmessageqt.addressvalidator import PassPhraseValidator
        line_edit = QtWidgets.QLineEdit()
        button_box = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.StandardButton.Ok)
        validator = PassPhraseValidator(line_edit, buttonBox=button_box)
        result = validator.validate("", 0)
        self.assertEqual(
            len(result), 3,
            'Qt6 widened the contract to (State, str, int); the Qt4'
            ' 2-tuple aborts the process when Qt itself calls this')
        state, text, pos = result
        self.assertIsInstance(state, QtGui.QValidator.State)
        self.assertIsInstance(text, str)
        self.assertIsInstance(pos, int)

    def test_validator_survives_a_real_keystroke(self):
        """Drive validate() from Qt, not from Python.

        A wrong return arity here does not raise into the caller -- Qt is
        on the stack, so PyQt hands the error to sys.excepthook and the
        process aborts (exit 134) or the failure is swallowed. Either way
        it survives every import check and every direct call, and only
        fires on the user's first keystroke. conftest's autouse guard
        turns the swallowed case into a failure; a genuine abort would
        take the run down, which is also unmissable.
        """
        from bitmessageqt.addressvalidator import PassPhraseValidator

        line_edit = QtWidgets.QLineEdit()
        button_box = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.StandardButton.Ok)
        line_edit.setValidator(
            PassPhraseValidator(line_edit, buttonBox=button_box))

        # insert() runs the validator through Qt's own input pipeline
        line_edit.insert('a')
        line_edit.insert('b')
        self.assertEqual(line_edit.text(), 'ab')


class TestLanguageBox(WidgetTestCase):
    """Test the language selection combobox"""

    def test_create_languagebox(self):
        """LanguageBox can be instantiated"""
        from bitmessageqt.languagebox import LanguageBox
        parent = QtWidgets.QWidget()
        combo = LanguageBox(parent)
        self.assertIsNotNone(combo)
        self.assertGreater(combo.count(), 0)

    def test_languagebox_items_carry_a_locale(self):
        """The UserRole payload is the locale the settings dialog saves"""
        from bitmessageqt.languagebox import LanguageBox
        # keep the parent alive: dropping it takes the child C++ object
        # with it and every later call raises RuntimeError
        parent = QtWidgets.QWidget()
        combo = LanguageBox(parent)
        locales = [
            combo.itemData(i, QtCore.Qt.ItemDataRole.UserRole)
            for i in range(combo.count())
        ]
        self.assertIn('system', locales)
        for locale in locales:
            self.assertIsInstance(locale, str)


class TestStatusBar(WidgetTestCase):
    """Test the rotating status bar"""

    def test_create_statusbar(self):
        """addImportant() queues the message and shows it immediately"""
        from bitmessageqt.statusbar import BMStatusBar
        bar = BMStatusBar(None)
        bar.addImportant("important")
        self.assertEqual(bar.important[-1][0], "important")
        self.assertEqual(bar.currentMessage(), "important")


class TestNetworkStatus(WidgetTestCase):
    """Test the network status tab"""

    def test_create_networkstatus(self):
        """NetworkStatus can be instantiated"""
        from bitmessageqt.networkstatus import NetworkStatus
        widget = NetworkStatus(None)
        self.assertIsNotNone(widget.tableWidgetConnectionCount)


class TestBlacklist(WidgetTestCase):
    """Test the blacklist tab"""

    def test_create_blacklist(self):
        """Blacklist can be instantiated"""
        from bitmessageqt.blacklist import Blacklist
        widget = Blacklist(None)
        self.assertIsNotNone(widget.tableWidgetBlacklist)


class TestSettingsMixin(WidgetTestCase):
    """Test the geometry-persisting widget subclasses"""

    def test_promoted_widgets_are_qtwidgets_subclasses(self):
        """bitmessageui.py builds these; a wrong base breaks the window"""
        from bitmessageqt import settingsmixin
        self.assertTrue(
            issubclass(settingsmixin.STableWidget, QtWidgets.QTableWidget))
        self.assertTrue(
            issubclass(settingsmixin.STreeWidget, QtWidgets.QTreeWidget))
        self.assertTrue(
            issubclass(settingsmixin.SSplitter, QtWidgets.QSplitter))
        self.assertTrue(
            issubclass(settingsmixin.SMainWindow, QtWidgets.QMainWindow))

    def test_settings_roundtrip_without_a_display(self):
        """saveSettings/loadSettings must not raise offscreen.

        readState() used to call ``state.toByteArray()`` on the value,
        a QVariant method that no longer exists; the ported code has to
        cope with QSettings handing back the object directly.
        """
        from bitmessageqt import settingsmixin

        settings = QtCore.QSettings()
        if settings.fileName().startswith(os.path.expanduser('~')):
            # conftest.py redirects QSettings into the sandbox; without
            # it (e.g. under bitmessagemain.py -t) this would write a
            # stray entry into the user's real Qt configuration.
            self.skipTest(
                'QSettings is not sandboxed (%s); refusing to write to the'
                ' user configuration' % settings.fileName())

        table = settingsmixin.STableWidget()
        table.setObjectName('testTable')
        table.setColumnCount(3)
        header = table.horizontalHeader()
        header.resizeSection(0, 123)
        table.saveSettings()

        # observable state, not merely "nothing raised": a fresh widget
        # must come back with the column width the first one saved
        restored = settingsmixin.STableWidget()
        restored.setObjectName('testTable')
        restored.setColumnCount(3)
        restored.loadSettings()
        self.assertEqual(restored.horizontalHeader().sectionSize(0), 123)
