"""
SSL/TLS negotiation.
"""
import logging
import socket
import ssl

import network.asyncore_pollchoose as asyncore
from network.advanceddispatcher import AdvancedDispatcher
from network import receiveDataQueue

logger = logging.getLogger('default')

_DISCONNECTED_SSL = frozenset((ssl.SSL_ERROR_EOF,))


# ciphers
if (
    ssl.OPENSSL_VERSION_NUMBER >= 0x10100000
    and not ssl.OPENSSL_VERSION.startswith("LibreSSL")
):
    sslProtocolCiphers = "AECDH-AES256-SHA@SECLEVEL=0"
else:
    sslProtocolCiphers = "AECDH-AES256-SHA"


class TLSDispatcher(AdvancedDispatcher):
    """TLS functionality for classes derived from AdvancedDispatcher"""
    # pylint: disable=too-many-instance-attributes,super-init-not-called
    # pylint: disable=unused-argument
    def __init__(self, _=None, sock=None,
                 server_side=False, ciphers=sslProtocolCiphers):
        self.want_read = self.want_write = True
        # No certificate is involved: Bitmessage connections use the
        # anonymous suite AECDH-AES256-SHA, so nothing ever called
        # load_cert_chain(). The certfile/keyfile attributes only pointed
        # at src/sslkeys/*.pem -- a self-signed certificate that expired
        # in 2015, shipped in the repository together with its private
        # key -- and both are gone.
        self.server_side = server_side
        self.ciphers = ciphers
        self.tlsStarted = False
        self.tlsDone = False
        self.tlsVersion = "N/A"
        self.isSSL = False
        self.sslSocket = None

    def state_tls_init(self):
        """Prepare sockets for TLS handshake"""
        # Everything still queued at this point -- the verack, and for an
        # inbound connection our own version too -- belongs to the
        # *cleartext* part of the handshake and has to reach the peer
        # before the socket is wrapped.
        #
        # It also *must* leave before the wrap on Python 3:
        # SSLContext.wrap_socket() detaches the socket object it is given,
        # so self.socket.fileno() becomes -1 and the raw send that asyncore
        # would use to flush the buffer raises EBADF. EBADF is in this
        # asyncore fork's _DISCONNECTED set, so it is swallowed as a normal
        # disconnect: the connection died with no close_reason and the
        # verack never sent, which is why no outbound NODE_SSL connection
        # reached connection_fully_established. The Python 2 module-level
        # wrapper left the original socket usable, which is why the
        # ordering never mattered before.
        #
        # handle_write re-drives the state machine once the buffer drains.
        if self.write_buf:
            return False
        self.isSSL = True
        self.tlsStarted = True
        # Once the connection has been established, it's safe to wrap the
        # socket.
        #
        # Purpose is the side we are AUTHENTICATING, which is the opposite
        # of our own side: a server authenticates clients (CLIENT_AUTH ->
        # PROTOCOL_TLS_SERVER), a client authenticates servers
        # (SERVER_AUTH -> PROTOCOL_TLS_CLIENT). The previous code had
        # these swapped, which on Python >= 3.10 -- where
        # create_default_context returns side-locked contexts -- made
        # every NODE_SSL connection fail at wrap_socket with
        # "Cannot create a client socket with a PROTOCOL_TLS_SERVER
        # context".
        context = ssl.create_default_context(
            purpose=ssl.Purpose.CLIENT_AUTH
            if self.server_side else ssl.Purpose.SERVER_AUTH)
        context.set_ciphers(self.ciphers)
        context.set_ecdh_curve("secp256k1")
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        # AECDH-AES256-SHA is an anonymous TLS 1.2 suite; pin the version
        # so OpenSSL 3.x does not attempt TLS 1.3 (whose groups exclude
        # secp256k1 and which has no anonymous cipher). minimum/maximum
        # _version survives the fact that anon suites need OP_ALL kept.
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.maximum_version = ssl.TLSVersion.TLSv1_2
        self.sslSocket = context.wrap_socket(
            self.socket, server_side=self.server_side,
            do_handshake_on_connect=False)
        self.sslSocket.setblocking(0)
        self.want_read = self.want_write = True
        self.set_state("tls_handshake")
        return False

    @staticmethod
    def state_tls_handshake():
        """
        Do nothing while TLS handshake is pending, as during this phase
        we need to react to callbacks instead
        """
        return False

    def writable(self):
        """Handle writable checks for TLS-enabled sockets"""
        try:
            if self.tlsStarted and not self.tlsDone and not self.write_buf:
                return self.want_write
        except AttributeError:
            pass
        return AdvancedDispatcher.writable(self)

    def readable(self):
        """Handle readable check for TLS-enabled sockets"""
        try:
            # during TLS handshake, and after flushing write buffer,
            # return status of last handshake attempt
            if self.tlsStarted and not self.tlsDone and not self.write_buf:
                logger.debug('tls readable, %r', self.want_read)
                return self.want_read
            # prior to TLS handshake,
            # receiveDataThread should emulate synchronous behaviour
            if not self.fullyEstablished and (
                    self.expectBytes == 0 or not self.write_buf_empty()):
                return False
            # After TLS handshake, check for decrypted data sitting
            # in the SSL internal buffer that select/poll can't see
            if self.tlsDone:
                try:
                    if self.sslSocket.pending() > 0:
                        return True
                except (AttributeError, ssl.SSLError):
                    pass
        except AttributeError:
            pass
        return AdvancedDispatcher.readable(self)

    def handle_read(self):
        """
        Handle reads for sockets during TLS handshake. Requires special
        treatment as during the handshake, buffers must remain empty
        and normal reads must be ignored.
        """
        try:
            # wait for write buffer flush
            if self.tlsStarted and not self.tlsDone and not self.write_buf:
                self.tls_handshake()
            else:
                AdvancedDispatcher.handle_read(self)
        except AttributeError:
            AdvancedDispatcher.handle_read(self)
        except ssl.SSLError as err:
            if err.errno == ssl.SSL_ERROR_WANT_READ:
                return
            if err.errno not in _DISCONNECTED_SSL:
                logger.info("SSL Error: %s", err)
            self.close_reason = "SSL Error in handle_read"
            self.handle_close()

    def handle_write(self):
        """
        Handle writes for sockets during TLS handshake. Requires special
        treatment as during the handshake, buffers must remain empty
        and normal writes must be ignored.
        """
        try:
            # wait for write buffer flush
            if self.tlsStarted and not self.tlsDone and not self.write_buf:
                self.tls_handshake()
            else:
                AdvancedDispatcher.handle_write(self)
                # state_tls_init defers the wrap until the cleartext
                # buffer has drained. Nothing else would notice that it
                # just did: the poller only re-reads the connection state
                # when it next wakes, which costs a full poll timeout per
                # step and let peers hang up mid-handshake.
                if self.state == "tls_init" and not self.write_buf:
                    receiveDataQueue.put(self.destination)
        except AttributeError:
            AdvancedDispatcher.handle_write(self)
        except ssl.SSLError as err:
            if err.errno == ssl.SSL_ERROR_WANT_WRITE:
                return
            if err.errno not in _DISCONNECTED_SSL:
                logger.info("SSL Error: %s", err)
            self.close_reason = "SSL Error " + str(err) + " in handle_write"
            self.handle_close()

    def tls_handshake(self):
        """Perform TLS handshake and handle its stages"""
        # wait for flush
        if self.write_buf:
            return False
        # Perform the handshake.
        try:
            logger.debug("handshaking (internal)")
            self.sslSocket.do_handshake()
        except ssl.SSLError as err:
            self.close_reason = "SSL Error in tls_handshake"
            logger.info("%s:%i: handshake fail", *self.destination)
            self.want_read = self.want_write = False
            if err.args[0] == ssl.SSL_ERROR_WANT_READ:
                logger.debug("want read")
                self.want_read = True
            if err.args[0] == ssl.SSL_ERROR_WANT_WRITE:
                logger.debug("want write")
                self.want_write = True
            if not (self.want_write or self.want_read):
                raise
        except socket.error as err:
            # pylint: disable=protected-access
            if err.errno in asyncore._DISCONNECTED:
                self.close_reason = "socket.error in tls_handshake"
                self.handle_close()
            else:
                raise
        else:
            self.tlsVersion = self.sslSocket.version()
            logger.debug(
                '%s:%i: TLS handshake success, TLS protocol version: %s',
                self.destination.host, self.destination.port,
                self.tlsVersion)
            # Reset stale close_reason from WANT_READ/WANT_WRITE cycles
            self.close_reason = None
            # The handshake has completed, so remove this channel and...
            self.del_channel()
            self.set_socket(self.sslSocket)
            self.add_channel()
            self.tlsDone = True

            self.bm_proto_reset()
            self.set_state("connection_fully_established")
            receiveDataQueue.put(self.destination)
        return False
