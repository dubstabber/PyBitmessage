import logging

logger = logging.getLogger('default')


class MsgBase(object):  # pylint: disable=too-few-public-methods
    """Base class for message types"""
    def __init__(self):
        self.data = {"": type(self).__name__.lower()}


class Message(MsgBase):
    """Encapsulate a message"""
    # pylint: disable=attribute-defined-outside-init

    @staticmethod
    def _as_text(value):
        """UTF-8 and variable type validator: text in, text out, '' else"""
        # msgpack yields str on py3 (bytes came from py2-era unpackers);
        # any other type is a malformed message and becomes ''.
        if isinstance(value, bytes):
            return value.decode('utf-8', 'replace')
        if isinstance(value, str):
            return value
        return ''

    def decode(self, data):
        """Decode a message"""
        data["subject"] = self._as_text(data.get("subject", ""))
        data["body"] = self._as_text(data.get("body", ""))
        self.subject = data["subject"]
        self.body = data["body"]

    def encode(self, data):
        """Encode a message"""
        super(Message, self).__init__()
        # normalize like decode() does: the API hands over bytes, and
        # msgpack would then carry a bin field where every other client
        # expects text
        self.data["subject"] = self._as_text(data.get("subject", ""))
        self.data["body"] = self._as_text(data.get("body", ""))

        return self.data

    def process(self):
        """Process a message"""
        logger.debug("Subject: %i bytes", len(self.subject))
        logger.debug("Body: %i bytes", len(self.body))
