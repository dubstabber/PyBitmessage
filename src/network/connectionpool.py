"""
`BMConnectionPool` class definition
"""
import errno
import logging
import re
import socket
import struct
import sys
import time
import random

from . import asyncore_pollchoose as asyncore
from . import knownnodes
import protocol
import state
from bmconfigparser import config
from .connectionchooser import chooseConnection
from .node import Peer
from .proxy import Proxy

logger = logging.getLogger('default')


class BMConnectionPool(object):
    """Pool of all existing connections"""
    # pylint: disable=too-many-instance-attributes
    trustedPeer = None
    """
    If the trustedpeer option is specified in keys.dat then this will
    contain a Peer which will be connected to instead of using the
    addresses advertised by other peers.

    The expected use case is where the user has a trusted server where
    they run a Bitmessage daemon permanently. If they then run a second
    instance of the client on a local machine periodically when they want
    to check for messages it will sync with the network a lot faster
    without compromising security.
    """

    def __init__(self):
        asyncore.set_rates(
            config.safeGetInt(
                "bitmessagesettings", "maxdownloadrate"),
            config.safeGetInt(
                "bitmessagesettings", "maxuploadrate")
        )
        self.outboundConnections = {}
        self.inboundConnections = {}
        self.listeningSockets = {}
        self.udpSockets = {}
        self.streams = []
        self._lastSpawned = 0
        self._spawnWait = 2
        self._bootstrapped = False

        trustedPeer = config.safeGet(
            'bitmessagesettings', 'trustedpeer')
        try:
            if trustedPeer:
                host, port = trustedPeer.split(':')
                self.trustedPeer = Peer(host, int(port))
        except ValueError:
            sys.exit(
                'Bad trustedpeer config setting! It should be set as'
                ' trustedpeer=<hostname>:<portnumber>'
            )

        # default timeout 300, lower than 30 doesn't make much practical sense
        self.idleTimeout = max([30,
                                config.safeGetInt('bootstrap',
                                                  'idle_timeout', 300)
                                ])

    def __len__(self):
        return len(self.outboundConnections) + len(self.inboundConnections)

    def connections(self):
        """
        Shortcut for combined list of connections from
        `inboundConnections` and `outboundConnections` dicts
        """
        return list(self.inboundConnections.values()) + list(self.outboundConnections.values())

    def establishedConnections(self):
        """Shortcut for list of connections having fullyEstablished == True"""
        return [
            x for x in self.connections() if x.fullyEstablished]

    def connectToStream(self, streamNumber):
        """Connect to a bitmessage stream"""
        self.streams.append(streamNumber)

    def getConnectionByAddr(self, addr):
        """
        Return an (existing) connection object based on a `Peer` object
        (IP and port)
        """
        try:
            return self.inboundConnections[addr]
        except KeyError:
            pass
        try:
            return self.inboundConnections[addr.host]
        except (KeyError, AttributeError):
            pass
        try:
            return self.outboundConnections[addr]
        except KeyError:
            pass
        try:
            return self.udpSockets[addr.host]
        except (KeyError, AttributeError):
            pass
        raise KeyError

    def isAlreadyConnected(self, nodeid):
        """Check if we're already connected to this peer"""
        for i in self.connections():
            try:
                if nodeid == i.nodeid:
                    return True
            except AttributeError:
                pass
        return False

    def addConnection(self, connection):
        """Add a connection object to our internal dict"""
        from .udp import UDPSocket
        connection.pool = self
        connection.add_channel()
        if isinstance(connection, UDPSocket):
            return
        if connection.isOutbound:
            self.outboundConnections[connection.destination] = connection
        else:
            if connection.destination.host in self.inboundConnections:
                self.inboundConnections[connection.destination] = connection
            else:
                self.inboundConnections[connection.destination.host] = \
                    connection

    def removeConnection(self, connection):
        """Remove a connection from our internal dict"""
        from .tcp import TCPServer
        from .udp import UDPSocket
        if isinstance(connection, UDPSocket):
            del self.udpSockets[connection.listening.host]
        elif isinstance(connection, TCPServer):
            del self.listeningSockets[Peer(
                connection.destination.host, connection.destination.port)]
        elif connection.isOutbound:
            try:
                del self.outboundConnections[connection.destination]
            except KeyError:
                pass
        else:
            try:
                del self.inboundConnections[connection.destination]
            except KeyError:
                try:
                    del self.inboundConnections[connection.destination.host]
                except KeyError:
                    pass
        connection.handle_close()

    @staticmethod
    def getListeningIP():
        """What IP are we supposed to be listening on?"""
        if config.safeGet(
                "bitmessagesettings", "onionhostname", "").endswith(".onion"):
            # A hidden service reaches us through the local tor, so the
            # listener belongs on onionbindip (127.0.0.1 by default).
            # This used to be overwritten unconditionally by the branch
            # below, and `sockslisten` is exactly what has to be enabled
            # to get a hidden service - so every onion node ended up
            # listening on all interfaces, advertising the operator's
            # clearnet IP on the same port as the onion service. An
            # explicit `network.bind` still wins, for operators who
            # deliberately front the node with something else.
            return config.safeGet("network", "bind") or config.safeGet(
                "bitmessagesettings", "onionbindip")
        host = '127.0.0.1'
        if (
            config.safeGetBoolean("bitmessagesettings", "sockslisten")
            or config.safeGet("bitmessagesettings", "socksproxytype")
            == "none"
        ):
            # python doesn't like bind + INADDR_ANY?
            # host = socket.INADDR_ANY
            host = config.get("network", "bind")
        return host

    def startListening(self, bind=None):
        """Open a listening socket and start accepting connections on it"""
        from .tcp import TCPServer
        if bind is None:
            bind = self.getListeningIP()
        port = config.safeGetInt("bitmessagesettings", "port")
        # correct port even if it changed
        ls = TCPServer(host=bind, port=port)
        ls.pool = self
        ls.add_channel()
        self.listeningSockets[ls.destination] = ls

    def startUDPSocket(self, bind=None):
        """
        Open an UDP socket. Depending on settings, it can either only
        accept incoming UDP packets, or also be able to send them.
        """
        from .udp import UDPSocket
        if bind is None:
            host = self.getListeningIP()
            udpSocket = UDPSocket(host=host, announcing=True)
        else:
            if bind is False:
                udpSocket = UDPSocket(announcing=False)
            else:
                udpSocket = UDPSocket(host=bind, announcing=True)
        udpSocket.pool = self
        udpSocket.add_channel()
        self.udpSockets[udpSocket.listening.host] = udpSocket

    def startBootstrappers(self):
        """Run the process of resolving bootstrap hostnames"""
        from .tcp import (
            bootstrap, Socks4aBMConnection, Socks5BMConnection,
            TCPConnection)
        proxy_type = config.safeGet(
            'bitmessagesettings', 'socksproxytype')
        # A plugins may be added here
        hostname = None
        if not proxy_type or proxy_type == 'none':
            connection_base = TCPConnection
        elif proxy_type == 'SOCKS5':
            connection_base = Socks5BMConnection
            # The historical onion bootstrap was a v2 address
            # (quzwelsuziwqgpt2.onion); Tor removed v2 support in 2021,
            # so that path could never succeed -- use the clearnet
            # bootstrap hosts through the proxy instead.
        elif proxy_type == 'SOCKS4a':
            connection_base = Socks4aBMConnection  # FIXME: I cannot test
        else:
            # This should never happen because socksproxytype setting
            # is handled in bitmessagemain before starting the connectionpool
            return

        bootstrapper = bootstrap(connection_base)
        if not hostname:
            port = random.choice([8080, 8444])  # nosec B311
            if config.safeGetBoolean('bootstrap', 'testnet'):
                hostname = 'bootstrap%s.testnet.bitmessage.org' % port
            else:
                hostname = 'bootstrap%s.bitmessage.org' % port
        else:
            port = 8444
        self.addConnection(bootstrapper(hostname, port))

    def loop(self):  # pylint: disable=too-many-branches,too-many-statements
        """Main Connectionpool's loop"""
        # pylint: disable=too-many-locals
        # defaults to empty loop if outbound connections are maxed
        spawnConnections = False
        acceptConnections = True
        if config.safeGetBoolean(
                'bitmessagesettings', 'dontconnect'):
            acceptConnections = False
        elif config.safeGetBoolean(
                'bitmessagesettings', 'sendoutgoingconnections'):
            spawnConnections = True
        socksproxytype = config.safeGet(
            'bitmessagesettings', 'socksproxytype', '')
        onionsocksproxytype = config.safeGet(
            'bitmessagesettings', 'onionsocksproxytype', '')
        if (
            socksproxytype[:5] == 'SOCKS'
            and not config.safeGetBoolean(
                'bitmessagesettings', 'sockslisten')
            and '.onion' not in config.safeGet(
                'bitmessagesettings', 'onionhostname', '')
        ):
            acceptConnections = False

        from .tcp import (
            Socks4aBMConnection, Socks5BMConnection, TCPConnection)

        # pylint: disable=too-many-nested-blocks
        if spawnConnections:
            if not knownnodes.knownNodesActual:
                self.startBootstrappers()
                knownnodes.knownNodesActual = True
            if not self._bootstrapped:
                self._bootstrapped = True
                # set_proxy/set_onion_proxy, not `Proxy.proxy = ...`:
                # assigning to the class replaces the property descriptor,
                # so the validation below never ran and an unconfigured
                # onion proxy handed socket.connect a str port -- a
                # TypeError that took down the whole network thread on the
                # first .onion dial.
                Proxy.set_proxy((
                    config.safeGet('bitmessagesettings', 'sockshostname'),
                    config.safeGetInt('bitmessagesettings', 'socksport'),
                ))
                # TODO AUTH
                # TODO reset based on GUI settings changes
                try:
                    if not onionsocksproxytype.startswith("SOCKS"):
                        raise ValueError
                    onion_host = config.safeGet(
                        'network', 'onionsockshostname', None)
                    onion_port = config.safeGetInt(
                        'network', 'onionsocksport', 0)
                    if not onion_host or not onion_port:
                        raise ValueError
                    Proxy.set_onion_proxy((onion_host, onion_port))
                except ValueError:
                    Proxy.set_onion_proxy(None)
            established = sum(
                1 for c in self.outboundConnections.values()
                if (c.connected and c.fullyEstablished))
            pending = len(self.outboundConnections) - established
            maxOutbound = config.safeGetInt(
                'bitmessagesettings', 'maxoutboundconnections')
            if established < maxOutbound:
                for i in range(
                        state.maximumNumberOfHalfOpenConnections - pending):
                    try:
                        chosen = self.trustedPeer or chooseConnection(
                            random.choice(self.streams))  # nosec B311
                    except ValueError:
                        continue
                    if chosen in self.outboundConnections:
                        continue
                    if chosen.host in self.inboundConnections \
                            and not config.safeGetBoolean(
                                'bootstrap', 'dup_ip'):
                        continue
                    # don't connect to self
                    if chosen in state.ownAddresses:
                        continue
                    # don't connect to the hosts from the same
                    # network group, defense against sibyl attacks
                    host_network_group = protocol.network_group(
                        chosen.host)
                    same_group = False
                    for j in self.outboundConnections.values():
                        if host_network_group == j.network_group:
                            same_group = True
                            if chosen.host == j.destination.host \
                                    and not config.safeGetBoolean(
                                        'bootstrap', 'commands'):
                                knownnodes.decreaseRating(chosen)
                            break
                    if same_group:
                        continue

                    try:
                        # Proxy.get_onion_proxy(), not Proxy.onion_proxy:
                        # the latter is an *instance* property, so read from
                        # class scope it is the property object -- always
                        # truthy. Every .onion peer therefore entered the
                        # dedicated-onion-proxy branch even with no onion
                        # proxy configured, matched neither inner test
                        # (onionsocksproxytype is absent from default.ini and
                        # defaults to ''), and was dropped on the floor: no
                        # connection, no log, after chooseConnection had
                        # already paid to select it. A node with Tor running
                        # and 18 onion peers known made zero onion
                        # connections and reported nothing.
                        is_onion = chosen.host.endswith(".onion")
                        onion_proxy = Proxy.get_onion_proxy()
                        if is_onion and onion_proxy and onionsocksproxytype \
                                in ("SOCKS5", "SOCKS4a"):
                            connection_class = (
                                Socks5BMConnection
                                if onionsocksproxytype == "SOCKS5"
                                else Socks4aBMConnection)
                        elif socksproxytype == "SOCKS5":
                            # Tor resolves and routes .onion natively over
                            # SOCKS5, so the main proxy is the normal way to
                            # reach onion peers when no dedicated one is set.
                            connection_class = Socks5BMConnection
                        elif socksproxytype == "SOCKS4a":
                            connection_class = Socks4aBMConnection
                        elif is_onion:
                            # Reachable only through a proxy; a direct
                            # connect would just fail DNS. Skip it, but say
                            # so rather than dropping it silently.
                            logger.debug(
                                'Skipping onion peer %s: no SOCKS proxy is'
                                ' configured', chosen.host)
                            continue
                        else:
                            connection_class = TCPConnection
                        self.addConnection(connection_class(chosen))
                    except socket.error as e:
                        if e.errno == errno.ENETUNREACH:
                            continue
                    except (OverflowError, ValueError, struct.error) as e:
                        # Defence in depth for a malformed peer. socket.error
                        # is OSError, and none of these are: connect_ex on an
                        # out-of-range port raises OverflowError, and
                        # pack('>H', port) raises struct.error. Either one
                        # escaping here reaches BMNetworkThread.run, which
                        # re-raises -- so a single bad entry in knownnodes.dat
                        # permanently ended the Asyncore thread while the
                        # process stayed up and kept answering the API.
                        # processonion and json_deserialize_knownnodes now
                        # reject such ports; this makes it survivable even if
                        # one arrives by a route nobody has thought of.
                        logger.warning(
                            'Skipping unusable peer %s: %s', chosen, e)
                        knownnodes.decreaseRating(chosen)
                        continue

                    self._lastSpawned = time.time()
        else:
            for i in self.outboundConnections.values():
                # FIXME: rating will be increased after next connection
                i.handle_close()

        if acceptConnections:
            if not self.listeningSockets:
                if config.safeGet('network', 'bind') == '':
                    self.startListening()
                else:
                    for bind in re.sub(
                        r'[^\w.]+', ' ',
                        config.safeGet('network', 'bind')
                    ).split():
                        self.startListening(bind)
                logger.info('Listening for incoming connections.')
            if not self.udpSockets:
                if config.safeGet('network', 'bind') == '':
                    self.startUDPSocket()
                else:
                    for bind in re.sub(
                        r'[^\w.]+', ' ',
                        config.safeGet('network', 'bind')
                    ).split():
                        self.startUDPSocket(bind)
                    self.startUDPSocket(False)
                logger.info('Starting UDP socket(s).')
        else:
            if self.listeningSockets:
                for i in self.listeningSockets.values():
                    i.close_reason = "Stopping listening"
                    i.accepting = i.connecting = i.connected = False
                logger.info('Stopped listening for incoming connections.')
            if self.udpSockets:
                for i in self.udpSockets.values():
                    i.close_reason = "Stopping UDP socket"
                    i.accepting = i.connecting = i.connected = False
                logger.info('Stopped udp sockets.')

        loopTime = float(self._spawnWait)
        if self._lastSpawned < time.time() - self._spawnWait:
            loopTime = 2.0
        try:
            asyncore.loop(timeout=loopTime, count=1000)
        except Exception:  # pylint: disable=broad-exception-caught
            # Anything escaping the poll loop reaches BMNetworkThread.run,
            # which re-raises -- so the Asyncore thread ends permanently
            # while the process stays up and keeps answering the API. The
            # node simply stops networking, which is the worst shape of
            # failure this project has: silent and total.
            #
            # A real node hit exactly that with "dictionary changed size
            # during iteration" from epoll_poller (fixed at source in
            # asyncore_pollchoose). This is the defence in depth for the
            # next one, and matches the guard invthread/downloadthread/
            # uploadthread already have.
            logger.exception(
                'Asyncore poll loop raised; the network thread continues')

        reaper = []
        for i in self.connections():
            minTx = time.time() - 20
            if i.fullyEstablished:
                minTx -= self.idleTimeout - 20
            if i.lastTx < minTx:
                if not i.fullyEstablished:
                    i.close_reason = "Timeout (%is)" % (
                        time.time() - i.lastTx)
                    i.set_state("close")
                elif config.safeGetBoolean('bootstrap', 'commands'):
                    i.close_reason = "Bootstrap idle"
                    i.set_state("close")
                else:
                    i.append_write_buf(protocol.CreatePacket(b'ping'))
        for i in (
            self.connections()
            + list(self.listeningSockets.values()) + list(self.udpSockets.values())
        ):
            if not (i.accepting or i.connecting or i.connected):
                reaper.append(i)
            else:
                try:
                    if i.state == "close":
                        reaper.append(i)
                except AttributeError:
                    pass
        for i in reaper:
            self.removeConnection(i)


pool = None
