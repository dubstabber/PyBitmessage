"""
Global runtime variables.
"""

import threading

neededPubkeys = {}

extPort = None
"""For UPnP"""

socksIP = None
"""for Tor hidden service"""

appdata = ""
"""holds the location of the application data storage directory"""

shutdown = 0
"""
Set to 1 by the `.shutdown.doCleanShutdown` function.
Used to tell the threads to exit.
"""

# Component control flags - set on startup, do not change during runtime
#     The defaults are for standalone GUI (default operating mode)
enableNetwork = True
"""enable network threads"""
enableObjProc = True
"""enable object processing thread"""
enableAPI = True
"""enable API (if configured)"""
enableGUI = True
"""enable the Qt GUI"""
enableSTDIO = False
"""enable STDIO threads"""
enableKivy = False
"""enable kivy app and test cases"""

maximumNumberOfHalfOpenConnections = 0

maximumLengthOfTimeToBotherResendingMessages = 0

ownAddresses = {}

discoveredPeers = {}
"""
Peers heard from the LAN discovery (UDP) path, mapped to the time last seen.

Written from ``network/udp.py``, read from ``network/connectionchooser.py``
and reaped by ``class_singleCleaner``. Always go through
:func:`addDiscoveredPeer` and :func:`reapDiscoveredPeers`: it was previously
an unlocked dict, so a reap racing an insert could raise ``RuntimeError:
dictionary changed size during iteration`` and take the cleaner thread with
it -- and, more importantly, it had **no size limit** at all while being fed
by anything on the local network.
"""
discoveredPeersLock = threading.Lock()
maximumDiscoveredPeers = 1000
"""
Ceiling on :data:`discoveredPeers`.

The reaper only runs every 300 s, so without this an on-LAN attacker
spraying ``addr`` packets could grow the dict without bound between passes.
1000 is generous: it is the same order as ``MAX_ADDR_COUNT``, and LAN
discovery is meant to find a handful of neighbours, not a subnet.
"""


def addDiscoveredPeer(peer, seen=None):
    """Record a LAN-discovered peer, bounded and under the lock."""
    import time as _time
    with discoveredPeersLock:
        if peer not in discoveredPeers \
                and len(discoveredPeers) >= maximumDiscoveredPeers:
            # Drop the least recently seen rather than refusing outright, so
            # a burst of junk cannot pin the table against real neighbours.
            oldest = min(discoveredPeers, key=discoveredPeers.get)
            del discoveredPeers[oldest]
        discoveredPeers[peer] = _time.time() if seen is None else seen


def reapDiscoveredPeers(expiry):
    """Drop every peer last seen before *expiry*."""
    with discoveredPeersLock:
        for peer in [k for k, v in discoveredPeers.items() if v < expiry]:
            del discoveredPeers[peer]


def popDiscoveredPeer():
    """Take an arbitrary discovered peer, or None. Used by the chooser."""
    import random as _random
    with discoveredPeersLock:
        if not discoveredPeers:
            return None
        peer = _random.choice(list(discoveredPeers))  # nosec B311
        del discoveredPeers[peer]
        return peer


kivy = False

kivyapp = None

testmode = False

clientHasReceivedIncomingConnections = False
"""used by API command clientStatus"""

numberOfMessagesProcessed = 0
numberOfBroadcastsProcessed = 0
numberOfPubkeysProcessed = 0

statusIconColor = "red"
"""
GUI status icon color
.. note:: bad style, refactor it
"""

ackdataForWhichImWatching = {}

thisapp = None
"""Singleton instance"""

backend_py3_compatible = False


class Placeholder(object):  # pylint:disable=too-few-public-methods
    """Placeholder class"""

    def __init__(self, className):
        self.className = className

    def __getattr__(self, name):
        self._raise()

    def __setitem__(self, key, value):
        self._raise()

    def __getitem__(self, key):
        self._raise()

    def _raise(self):
        raise NotImplementedError(
            "Probabaly you forgot to initialize state variable for {}".format(
                self.className
            )
        )


Inventory = Placeholder("Inventory")
