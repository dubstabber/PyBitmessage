"""
Message encoding end decoding functions
"""

import zlib

import messagetypes
from bmconfigparser import config
from debug import logger
from tr import _translate

try:
    import msgpack
except ImportError as err:
    raise ImportError(
        "PyBitmessage requires the 'msgpack' package for message"
        " encoding (the vendored umsgpack fallback was removed)."
        " Install it with your package manager, `pip install msgpack`"
        " or `uv sync`."
    ) from err


def _as_text(value):
    """Decode UTF-8 bytes to text, pass text through"""
    if isinstance(value, bytes):
        return value.decode('utf-8', 'replace')
    return value


BITMESSAGE_ENCODING_IGNORE = 0
BITMESSAGE_ENCODING_TRIVIAL = 1
BITMESSAGE_ENCODING_SIMPLE = 2
BITMESSAGE_ENCODING_EXTENDED = 3


class MsgEncodeException(Exception):
    """Exception during message encoding"""
    pass


class MsgDecodeException(Exception):
    """Exception during message decoding"""
    pass


class DecompressionSizeException(MsgDecodeException):
    # pylint: disable=super-init-not-called
    """Decompression resulted in too much data (attack protection)"""
    def __init__(self, size):
        self.size = size


class MsgEncode(object):
    """Message encoder class"""
    def __init__(self, message, encoding=BITMESSAGE_ENCODING_SIMPLE):
        self.data = None
        self.encoding = encoding
        self.length = 0
        if self.encoding == BITMESSAGE_ENCODING_EXTENDED:
            self.encodeExtended(message)
        elif self.encoding == BITMESSAGE_ENCODING_SIMPLE:
            self.encodeSimple(message)
        elif self.encoding == BITMESSAGE_ENCODING_TRIVIAL:
            self.encodeTrivial(message)
        else:
            raise MsgEncodeException("Unknown encoding %i" % (encoding))

    # pylint: disable=no-member
    def encodeExtended(self, message):
        """Handle extended encoding"""
        try:
            msgObj = messagetypes.message.Message()
            self.data = zlib.compress(msgpack.dumps(msgObj.encode(message)), 9)
        except zlib.error:
            logger.error("Error compressing message")
            raise MsgEncodeException("Error compressing message")
        except msgpack.exceptions.PackException:
            logger.error("Error msgpacking message")
            raise MsgEncodeException("Error msgpacking message")
        self.length = len(self.data)

    def encodeSimple(self, message):
        """Handle simple encoding"""
        # Callers pass either text or raw UTF-8 bytes: the API
        # base64-decodes both fields into bytes and sqlite hands back
        # whatever was stored. Interpolating bytes with '%s' embeds the
        # *repr*, so a message sent through the API went onto the wire as
        # "Subject:b'hello'\nBody:b'world'" - visible to every recipient
        # and impossible to undo after the fact.
        subject = _as_text(message['subject'])
        body = _as_text(message['body'])
        # The wire carries bytes, and the message length field must count
        # encoded bytes (they differ from characters for non-ASCII text).
        self.data = ('Subject:%s\nBody:%s' % (subject, body)).encode('utf-8')
        self.length = len(self.data)

    def encodeTrivial(self, message):
        """Handle trivial encoding"""
        body = message['body']
        if isinstance(body, str):
            body = body.encode('utf-8')
        self.data = body
        self.length = len(self.data)


class MsgDecode(object):
    """Message decoder class"""
    def __init__(self, encoding, data):
        self.encoding = encoding
        if self.encoding == BITMESSAGE_ENCODING_EXTENDED:
            self.decodeExtended(data)
        elif self.encoding in (
                BITMESSAGE_ENCODING_SIMPLE, BITMESSAGE_ENCODING_TRIVIAL):
            self.decodeSimple(data)
        else:
            self.body = _translate(
                "MsgDecode",
                "The message has an unknown encoding.\n"
                "Perhaps you should upgrade Bitmessage.")
            self.subject = _translate("MsgDecode", "Unknown encoding")

    def decodeExtended(self, data):
        """Handle extended encoding"""
        dc = zlib.decompressobj()
        tmp = b""
        while len(tmp) <= config.safeGetInt("zlib", "maxsize"):
            try:
                got = dc.decompress(
                    data, config.safeGetInt("zlib", "maxsize")
                    + 1 - len(tmp))
                # EOF
                if got == b"":
                    break
                tmp += got
                data = dc.unconsumed_tail
            except zlib.error:
                logger.error("Error decompressing message")
                raise MsgDecodeException("Error decompressing message")
        else:
            raise DecompressionSizeException(len(tmp))

        try:
            # Decode msgpack strings with replacement characters so a
            # peer sending invalid UTF-8 cannot crash the unpacker
            # (py2's unpackers returned raw bytes and the values were
            # decoded with 'replace' later).
            tmp = msgpack.loads(tmp, unicode_errors='replace')
        # pylint: disable=no-member
        except (msgpack.exceptions.UnpackException,
                msgpack.exceptions.ExtraData,
                ValueError):
            logger.error("Error msgunpacking message")
            raise MsgDecodeException("Error msgunpacking message")

        try:
            msgType = tmp[""]
        except KeyError:
            logger.error("Message type missing")
            raise MsgDecodeException("Message type missing")

        msgObj = messagetypes.constructObject(tmp)
        if msgObj is None:
            raise MsgDecodeException("Malformed message")
        try:
            msgObj.process()
        except:  # noqa:E722
            raise MsgDecodeException("Malformed message")
        if msgType == "message":
            self.subject = msgObj.subject
            self.body = msgObj.body

    def decodeSimple(self, data):
        """Handle simple encoding"""
        # Decrypted wire payloads arrive as bytes; the module-level
        # string.find() this used was removed in Python 3.
        if isinstance(data, bytes):
            data = data.decode('utf-8', 'replace')
        bodyPositionIndex = data.find('\nBody:')
        if bodyPositionIndex > 1:
            subject = data[8:bodyPositionIndex]
            # Only save and show the first 500 characters of the subject.
            # Any more is probably an attack.
            subject = subject[:500]
            body = data[bodyPositionIndex + 6:]
        else:
            subject = ''
            body = data
        # Throw away any extra lines (headers) after the subject.
        if subject:
            subject = subject.splitlines()[0]
        self.subject = subject
        self.body = body
