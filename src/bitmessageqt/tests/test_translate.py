"""
``_translate(...).arg(...)`` through the *real* Qt translation path.

``tests/regression/test_tr.py`` already covers the ``TranslatedString``
placeholder algebra in detail, but it does so with PyQt monkeypatched
in and out.  This file is the other half: it exercises ``_translate``
exactly as the GUI does -- ``state.enableGUI`` true, a real
``QApplication`` constructed, so ``QCoreApplication.translate`` really
runs -- and checks the result still behaves like the ``QString`` the Qt4
code was written against.

That is worth pinning here because the GUI calls ``.arg()`` on a
translated string 43 times.  If the shim ever stops wrapping Qt's return
value, every one of those becomes ``AttributeError: 'str' object has no
attribute 'arg'`` -- and the same shim is used from daemon threads, so
the failure would not stay in the UI.
"""

import unittest

from PyQt6 import QtCore  # pylint: disable=import-error

import state
from tr import _translate

from .main import get_test_app


class TestTranslateInGuiMode(unittest.TestCase):
    """The GUI path: a real QCoreApplication.translate call"""

    @classmethod
    def setUpClass(cls):
        cls.app = get_test_app()

    def setUp(self):
        # conftest sets this, but -t and stray imports may not have
        self.enableGUI = state.enableGUI
        state.enableGUI = True

    def tearDown(self):
        state.enableGUI = self.enableGUI

    def test_returns_a_real_str(self):
        """It is handed to Qt setters and to '%s' formatting alike"""
        translated = _translate("MainWindow", "Test")
        self.assertIsInstance(translated, str)
        self.assertEqual(translated, "Test")

    def test_untranslated_text_passes_through(self):
        """With no catalog loaded, Qt returns the source string"""
        self.assertEqual(
            _translate("MainWindow", "Total Connections: %1"),
            "Total Connections: %1")

    def test_arg_substitutes(self):
        """The QString.arg() contract the call sites depend on"""
        self.assertEqual(
            _translate("MainWindow", "Generating %1 new addresses.").arg('3'),
            "Generating 3 new addresses.")

    def test_arg_chains(self):
        """.arg(a).arg(b) fills %1 then %2"""
        self.assertEqual(
            _translate("MainWindow", "%1 of %2").arg('1').arg('2'),
            "1 of 2")

    def test_arg_result_is_still_arg_capable(self):
        """Chaining only works if arg() returns the subclass, not str"""
        partial = _translate("MainWindow", "%1 of %2").arg('1')
        self.assertTrue(hasattr(partial, 'arg'))

    def test_arg_coerces_non_strings(self):
        """Call sites pass ints and floats straight in"""
        self.assertEqual(
            _translate("MainWindow", "%1 connections").arg(7),
            "7 connections")

    def test_result_goes_into_a_qt_setter_unchanged(self):
        """The end-to-end use: no str() wrapper needed at the call site"""
        from PyQt6 import QtWidgets  # pylint: disable=import-error
        label = QtWidgets.QLabel()
        label.setText(
            _translate("MainWindow", "Connected to %1 peers").arg(4))
        self.assertEqual(label.text(), "Connected to 4 peers")

    def test_plural_form(self):
        """n= selects a plural form; networkstatus formats bytes with it"""
        self.assertIsInstance(
            _translate("networkstatus", "byte(s)", None, n=2), str)

    def test_qt_translate_is_actually_being_used(self):
        """Guard the guard: prove we are not on the daemon fallback.

        The daemon path strips one '%' from the text, so a source string
        with a place marker distinguishes the two unambiguously.
        """
        state.enableGUI = False
        daemon_result = _translate("MainWindow", "%1 items")
        state.enableGUI = True
        gui_result = _translate("MainWindow", "%1 items")
        self.assertNotEqual(str(gui_result), str(daemon_result))
        self.assertEqual(gui_result, "%1 items")

    def test_translator_can_be_installed(self):
        """The languagebox/settings path: a QTranslator must attach"""
        translator = QtCore.QTranslator()
        self.assertTrue(hasattr(self.app, 'installTranslator'))
        self.app.installTranslator(translator)
        self.app.removeTranslator(translator)
