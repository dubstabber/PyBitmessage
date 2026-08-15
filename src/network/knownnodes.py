"""
Manipulations with knownNodes dictionary.
"""
# TODO: knownnodes object maybe?
# pylint: disable=global-statement

import json
import logging
import os
import threading
import time
try:
    from collections.abc import Iterable
except ImportError:
    from collections import Iterable

import paths
import state
from bmconfigparser import config
from network.node import Peer

state.Peer = Peer

knownNodesLock = threading.RLock()
"""Thread lock for knownnodes modification"""
knownNodes = {stream: {} for stream in range(1, 4)}
"""The dict of known nodes for each stream"""

knownNodesTrimAmount = 2000
"""trim stream knownnodes dict to this length"""

knownNodesForgetRating = -0.5
"""forget a node after rating is this low"""

knownNodesActual = False

# Bootstrap server address management thresholds
BOOTSTRAP_INSERT_AGE = 21660
"""6h + 1min: unverified addresses are inserted with this age"""

BOOTSTRAP_RETRY_COOLDOWN = 3600
"""1 hour: don't retry connecting to a peer within this window"""

logger = logging.getLogger('default')

DEFAULT_NODES = (
    Peer('5.45.99.75', 8444),
    Peer('75.167.159.54', 8444),
    Peer('95.165.168.168', 8444),
    Peer('85.180.139.241', 8444),
    Peer('158.222.217.190', 8080),
    Peer('178.62.12.187', 8448),
    Peer('24.188.198.204', 8111),
    Peer('109.147.204.113', 1195),
    Peer('178.11.46.221', 8444)
)

TESTNET_NODES = (
    Peer('46.62.252.34', 8444),
    Peer('5.78.198.100', 8444)
)


def json_serialize_knownnodes(output):
    """
    Reorganize knownnodes dict and write it as JSON to output
    """
    _serialized = []
    for stream, peers in knownNodes.items():
        for peer, info in peers.items():
            info.update(rating=round(info.get('rating', 0), 2))
            _serialized.append({
                'stream': stream, 'peer': peer._asdict(), 'info': info
            })
    json.dump(_serialized, output, indent=4)


def is_valid_port(port):
    """
    A port that a socket will actually accept.

    ``bool`` is excluded deliberately: it is an ``int`` subclass, so
    ``True`` would otherwise pass and become port 1.
    """
    return isinstance(port, int) and not isinstance(port, bool) \
        and 0 < port <= 65535


def json_deserialize_knownnodes(source):
    """
    Read JSON from source and make knownnodes dict
    """
    global knownNodesActual
    for node in json.load(source):
        peer = node['peer']
        info = node['info']
        # knownnodes.dat is attacker-influenced: every onionpeer object the
        # network relays can add an entry, and until Phase 6.4 the port on
        # one was unvalidated. Drop anything unusable on load so a cache
        # poisoned by an older build heals on the next restart instead of
        # persisting to the 28-day age-out. JSON also carries no type
        # discipline, so a string or null where an int belongs must not
        # become a Peer that later explodes inside struct.pack.
        port = peer.get('port', 8444)
        if not is_valid_port(port):
            logger.warning(
                'Dropping known node %s: port %r is not usable',
                peer.get('host'), port)
            continue
        peer = Peer(str(peer['host']), port)
        knownNodes[node['stream']][peer] = info
        default_nodes = (
            TESTNET_NODES if config.safeGetBoolean('bootstrap', 'testnet')
            else DEFAULT_NODES
        )
        if not (knownNodesActual
                or info.get('self')) and peer not in default_nodes:
            knownNodesActual = True


def saveKnownNodes(dirName=None):
    """
    Save knownnodes to filesystem.

    Atomic and fsynced, like keys.dat: this was a truncate-in-place stream
    of JSON, so an interruption mid-write left a half-written file. That is
    recoverable -- readKnownNodes catches ValueError and falls back to the
    DNS bootstrappers -- but it costs every peer rating the node had
    accumulated, and there is no reason to accept that when os.replace is
    free.
    """
    if dirName is None:
        dirName = state.appdata
    with knownNodesLock:
        with paths.writeAtomically(
                os.path.join(dirName, 'knownnodes.dat')) as output:
            json_serialize_knownnodes(output)


def addKnownNode(stream, peer, lastseen=None, is_self=False):
    """
    Add a new node to the dict or update lastseen if it already exists.
    Do it for each stream number if *stream* is `Iterable`.
    Returns True if added a new node.
    """
    # pylint: disable=too-many-branches
    if isinstance(stream, Iterable):
        with knownNodesLock:
            for s in stream:
                addKnownNode(s, peer, lastseen, is_self)
        return

    rating = 0.0
    if not lastseen:
        # FIXME: maybe about 28 days?
        lastseen = int(time.time())
    else:
        lastseen = int(lastseen)
        try:
            info = knownNodes[stream].get(peer)
            if lastseen > info['lastseen']:
                info['lastseen'] = lastseen
        except (KeyError, TypeError):
            pass
        else:
            return

    if not is_self:
        if len(knownNodes[stream]) > config.safeGetInt(
                "knownnodes", "maxnodes"):
            return

    knownNodes[stream][peer] = {
        'lastseen': lastseen,
        'rating': rating or 1 if is_self else 0,
        'self': is_self,
    }
    return True


def createDefaultKnownNodes():
    """Creating default Knownnodes"""
    past = time.time() - 2418600  # 28 days - 10 min
    nodes = (
        TESTNET_NODES if config.safeGetBoolean('bootstrap', 'testnet')
        else DEFAULT_NODES
    )
    for peer in nodes:
        addKnownNode(1, peer, past)
    saveKnownNodes()


def readKnownNodes():
    """Load knownnodes from filesystem"""
    try:
        with open(state.appdata + 'knownnodes.dat', 'rb') as source:
            with knownNodesLock:
                json_deserialize_knownnodes(source)
    except (IOError, OSError, KeyError, EOFError, ValueError):
        # A ValueError here means the file is not JSON. The historical
        # fallback unpickled it -- a local-file RCE gadget (a crafted
        # knownnodes.dat runs arbitrary code at boot). Legacy py2-era
        # files are simply rebuilt from the default nodes instead.
        logger.debug(
            'Failed to read nodes from knownnodes.dat', exc_info=True)
        createDefaultKnownNodes()

    # your own onion address, if setup
    onionhostname = config.safeGet('bitmessagesettings', 'onionhostname')
    if onionhostname and ".onion" in onionhostname:
        onionport = config.safeGetInt('bitmessagesettings', 'onionport')
        if onionport:
            self_peer = Peer(onionhostname, onionport)
            addKnownNode(1, self_peer, is_self=True)
            state.ownAddresses[self_peer] = True


def increaseRating(peer):
    """Increase rating of a peer node"""
    increaseAmount = 0.1
    maxRating = 1
    with knownNodesLock:
        for stream in knownNodes.keys():
            try:
                knownNodes[stream][peer]["rating"] = min(
                    knownNodes[stream][peer]["rating"] + increaseAmount,
                    maxRating
                )
            except KeyError:
                pass


def decreaseRating(peer):
    """Decrease rating of a peer node"""
    decreaseAmount = 0.1
    minRating = -1
    with knownNodesLock:
        for stream in knownNodes.keys():
            try:
                knownNodes[stream][peer]["rating"] = max(
                    knownNodes[stream][peer]["rating"] - decreaseAmount,
                    minRating
                )
            except KeyError:
                pass


def trimKnownNodes(recAddrStream=1):
    """Triming Knownnodes"""
    if len(knownNodes[recAddrStream]) < \
            config.safeGetInt("knownnodes", "maxnodes"):
        return
    with knownNodesLock:
        # Sort the Peer keys by their value's lastseen. The old code
        # indexed the Peer namedtuple itself with the string 'lastseen'
        # (x['lastseen']), a TypeError the moment maxnodes was exceeded.
        oldestList = sorted(
            knownNodes[recAddrStream],
            key=lambda peer: knownNodes[recAddrStream][peer]['lastseen']
        )[:knownNodesTrimAmount]
        for oldest in oldestList:
            del knownNodes[recAddrStream][oldest]


def dns():
    """Add DNS names to knownnodes"""
    for port in [8080, 8444]:
        if config.safeGetBoolean('bootstrap', 'testnet'):
            addKnownNode(
                1, Peer('bootstrap%s.testnet.bitmessage.org' % port, port))
        else:
            addKnownNode(
                1, Peer('bootstrap%s.bitmessage.org' % port, port))


def cleanupKnownNodes(pool):
    """
    Cleanup knownnodes: remove old nodes and nodes with low rating
    """
    global knownNodesActual
    now = int(time.time())
    needToWriteKnownNodesToDisk = False

    with knownNodesLock:
        for stream in knownNodes:
            if stream not in pool.streams:
                continue
            # take a snapshot: the loop deletes from the dict it iterates
            keys = list(knownNodes[stream].keys())
            for node in keys:
                if len(knownNodes[stream]) <= 1:  # leave at least one node
                    if stream == 1:
                        knownNodesActual = False
                    break
                try:
                    age = now - knownNodes[stream][node]["lastseen"]
                    # scrap old nodes (age > 28 days)
                    if age > 2419200:
                        needToWriteKnownNodesToDisk = True
                        del knownNodes[stream][node]
                        continue
                    # scrap old nodes (age > 3 hours) with low rating
                    if (age > 10800 and knownNodes[stream][node]["rating"]
                            <= knownNodesForgetRating):
                        needToWriteKnownNodesToDisk = True
                        del knownNodes[stream][node]
                        continue
                except TypeError:
                    logger.warning('Error in %s', node)
            keys = []

    # Let us write out the knowNodes to disk
    # if there is anything new to write out.
    if needToWriteKnownNodesToDisk:
        saveKnownNodes()
