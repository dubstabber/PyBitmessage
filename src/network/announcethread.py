"""
Announce myself (node address)
"""
import time

from bmconfigparser import config
from protocol import assembleAddrMessage

from .node import Peer
from .threads import StoppableThread


class AnnounceThread(StoppableThread):
    """A thread to manage regular announcing of this node"""
    name = "Announcer"
    announceInterval = 60

    def __init__(self, pool):
        super(AnnounceThread, self).__init__()
        self.pool = pool

    def run(self):
        self.lastSelfAnnounced = 0
        while not self._stopped:
            try:
                self._iteration()
            except Exception:  # pylint: disable=broad-exception-caught
                # One bad UDP socket must not end self-announcement for the
                # life of the process. Matches invthread/downloadthread/
                # uploadthread, which were hardened this way already.
                self.logger.exception(
                    'AnnounceThread iteration failed; thread continues')
            self.stop.wait(10)

    def _iteration(self):
        """Announce ourselves if the interval has elapsed."""
        if self.lastSelfAnnounced < time.time() - self.announceInterval:
            self.announceSelf()
            self.lastSelfAnnounced = time.time()

    def announceSelf(self):
        """Announce our presence"""
        for connection in self.pool.udpSockets.values():
            if not connection.announcing:
                continue
            for stream in self.pool.streams:
                addr = (
                    stream,
                    Peer(
                        '127.0.0.1',
                        config.safeGetInt('bitmessagesettings', 'port')),
                    int(time.time()))
                connection.append_write_buf(assembleAddrMessage([addr]))
