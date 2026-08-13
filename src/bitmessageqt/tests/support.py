"""
Test for the support request dialog.

Live-backend tier: drives the real main window's "Contact Support" menu
action against a live database, so only ``bitmessagemain.py -t`` runs
this (pytest does not collect it -- the filename does not match
``test_*.py``).

Note this is ``bitmessageqt/tests/support.py``; the module under test is
``bitmessageqt/support.py``.
"""

import sys

from shared import isAddressInMyAddressBook

from .main import TestBase, require_daemon_thread


class TestSupport(TestBase):
    """A test case for support module"""
    SUPPORT_ADDRESS = 'BM-2cUdgkDDAahwPAU6oD2A7DnjqZz3hgY832'
    SUPPORT_SUBJECT = 'Support request'

    def test(self):
        """trigger menu action "Contact Support" and check the result"""
        # actionSupport -> createSupportMessage -> createAddressIfNeeded,
        # which waits on the generator rather than failing without it
        require_daemon_thread('addressGenerator')
        ui = self.window.ui
        self.assertEqual(ui.lineEditTo.text(), '')
        self.assertEqual(ui.lineEditSubject.text(), '')

        ui.actionSupport.trigger()

        self.assertTrue(
            isAddressInMyAddressBook(self.SUPPORT_ADDRESS))

        self.assertEqual(
            ui.tabWidget.currentIndex(), ui.tabWidget.indexOf(ui.send))
        self.assertEqual(
            ui.lineEditTo.text(), self.SUPPORT_ADDRESS)
        self.assertEqual(
            ui.lineEditSubject.text(), self.SUPPORT_SUBJECT)
        self.assertIn(
            sys.version, ui.textEditMessage.toPlainText())

    def test_support_address_matches_the_module(self):
        """The literal above must track bitmessageqt/support.py"""
        from bitmessageqt import support
        self.assertEqual(support.SUPPORT_ADDRESS, self.SUPPORT_ADDRESS)
        self.assertEqual(support.SUPPORT_SUBJECT, self.SUPPORT_SUBJECT)
