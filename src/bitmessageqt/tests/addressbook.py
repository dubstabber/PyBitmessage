"""
Test PyQt addressbook

Live-backend tier: needs the address generator thread and a real
database, so only ``bitmessagemain.py -t`` runs this (pytest does not
collect it -- the filename does not match ``test_*.py``).
"""
import helper_addressbook
from bitmessageqt.support import createAddressIfNeeded

from .main import TestBase, require_daemon_thread


class TestAddressbook(TestBase):
    """Test case for addressbook"""

    def setUp(self):
        # createAddressIfNeeded() blocks until the generator answers
        require_daemon_thread('addressGenerator')
        super(TestAddressbook, self).setUp()

    def test_add_own_address_to_addressbook(self):
        """Checking own address adding in addressbook"""
        try:
            address = createAddressIfNeeded(self.window)
            self.assertFalse(
                helper_addressbook.insert(label='test', address=address))
        except IndexError:
            self.fail("Can't generate addresses")
