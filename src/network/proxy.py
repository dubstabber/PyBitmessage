"""
Set proxy if avaiable otherwise exception
"""
# pylint: disable=protected-access
import logging
import socket
import time

from . import asyncore_pollchoose as asyncore
from .advanceddispatcher import AdvancedDispatcher
from bmconfigparser import config
from .node import Peer

logger = logging.getLogger('default')


class ProxyError(Exception):
    """Base proxy exception class"""
    errorCodes = ("Unknown error",)

    def __init__(self, code=-1):
        self.code = code
        try:
            self.message = self.errorCodes[code]
        except IndexError:
            self.message = self.errorCodes[-1]
        super(ProxyError, self).__init__(self.message)


class GeneralProxyError(ProxyError):
    """General proxy error class (not specfic to an implementation)"""
    errorCodes = (
        "Success",
        "Invalid data",
        "Not connected",
        "Not available",
        "Bad proxy type",
        "Bad input",
        "Timed out",
        "Network unreachable",
        "Connection refused",
        "Host unreachable"
    )


class Proxy(AdvancedDispatcher):
    """Base proxy class"""
    # these are global, and if you change config during runtime,
    # all active/new instances should change too
    _proxy = ("127.0.0.1", 9050)
    _auth = None
    _onion_proxy = None
    _onion_auth = None
    _remote_dns = True

    @staticmethod
    def _validate_address(address):
        """Reject anything that is not a usable (host, port) pair"""
        if (not isinstance(address, tuple) or len(address) < 2
                or not isinstance(address[0], str)
                or not isinstance(address[1], int)
                or isinstance(address[1], bool)):
            raise ValueError('not a (host, port) pair: %r' % (address,))

    @classmethod
    def set_proxy(cls, address):
        """Set the global proxy address, validating it.

        Use this instead of ``Proxy.proxy = ...``: assigning to the class
        replaces the property *descriptor* with a plain tuple, which
        skips validation here and for every attribute below it.
        """
        Proxy._validate_address(address)
        Proxy._proxy = address

    @classmethod
    def set_onion_proxy(cls, address):
        """Set the onion-only proxy address (``None`` disables it)"""
        if address is not None:
            Proxy._validate_address(address)
        Proxy._onion_proxy = address

    @classmethod
    def get_onion_proxy(cls):
        """
        The onion-only proxy address, or ``None``.

        Use this rather than reading ``Proxy.onion_proxy`` from class
        scope. ``onion_proxy`` is an *instance* property, so on the class it
        evaluates to the ``property`` object itself -- which is always
        truthy. ``connectionpool.loop`` did exactly that, so every ``.onion``
        peer took a branch meant for "a dedicated onion proxy is configured"
        even when none was, and was then dropped without a connection or a
        log line because the branch's inner tests did not match either.

        The mirror of :meth:`set_proxy`'s warning: assigning to the class
        replaces the descriptor, reading from the class returns it.
        """
        return Proxy._onion_proxy

    @classmethod
    def get_proxy(cls):
        """The global proxy address. See :meth:`get_onion_proxy`."""
        return Proxy._proxy

    @property
    def proxy(self):
        """Return proxy IP and port"""
        return self.__class__._proxy

    @proxy.setter
    def proxy(self, address):
        """Set proxy IP and port"""
        self._validate_address(address)
        self.__class__._proxy = address

    @property
    def auth(self):
        """Return proxy authentication settings"""
        return self.__class__._auth

    @auth.setter
    def auth(self, authTuple):
        """Set proxy authentication (username and password)"""
        self.__class__._auth = authTuple

    @property
    def onion_proxy(self):
        """
        Return separate proxy IP and port for use only with onion
        addresses. Untested.
        """
        return self.__class__._onion_proxy

    @onion_proxy.setter
    def onion_proxy(self, address):
        """Set onion proxy address"""
        if address is not None:
            self._validate_address(address)
        self.__class__._onion_proxy = address

    @property
    def onion_auth(self):
        """Return proxy authentication settings for onion hosts only"""
        return self.__class__._onion_auth

    @onion_auth.setter
    def onion_auth(self, authTuple):
        """Set proxy authentication for onion hosts only. Untested."""
        self.__class__._onion_auth = authTuple

    def __init__(self, address):
        if not isinstance(address, Peer):
            raise ValueError
        AdvancedDispatcher.__init__(self)
        self.destination = address
        self.isOutbound = True
        self.fullyEstablished = False
        self.create_socket(socket.AF_INET, socket.SOCK_STREAM)
        if config.safeGetBoolean(
                "bitmessagesettings", "socksauthentication"):
            self.auth = (
                config.safeGet(
                    "bitmessagesettings", "socksusername"),
                config.safeGet(
                    "bitmessagesettings", "sockspassword"))
        else:
            self.auth = None
        self.connect(
            self.onion_proxy
            if address.host.endswith(".onion") and self.onion_proxy else
            self.proxy
        )

    def handle_connect(self):
        """Handle connection event (to the proxy)"""
        self.set_state("init")
        try:
            AdvancedDispatcher.handle_connect(self)
        except socket.error as e:
            if e.errno in asyncore._DISCONNECTED:
                logger.debug(
                    "%s:%i: Connection failed: %s",
                    self.destination.host, self.destination.port, e)
                return
        self.state_init()

    def state_proxy_handshake_done(self):
        """Handshake is complete at this point"""
        self.connectedAt = time.time()
        return False
