"""
Network status tab widget definition.
"""

import time

from PyQt6 import QtCore, QtGui, QtWidgets  # pylint: disable=import-error

import l10n
import network.stats
import state
from network import connectionpool, knownnodes
from tr import _translate
from . import widgets
from .retranslateui import RetranslateMixin
from .uisignaler import UISignaler


def _text(value):
    """
    Render a peer-supplied value for display.

    ``bmproto`` keeps ``userAgent`` as the raw wire bytes, so under Python 3
    ``"%s" % value`` would put a repr in the peers table instead of the
    string.

    It must accept ``bytearray``, not just ``bytes``:
    ``AdvancedDispatcher.read_buf`` is a ``bytearray`` and ``payload`` is a
    slice of it, so every ``s``-token field ``decode_payload_content``
    produces is a ``bytearray`` -- and ``isinstance(bytearray(), bytes)``
    is **False**. Guarding on ``bytes`` alone let the repr
    ``bytearray(b'/PyBitmessage:0.6.3.2/')`` through into the UI, which is
    what a real node showed.
    """
    return (
        value.decode('utf-8', 'replace')
        if isinstance(value, (bytes, bytearray, memoryview)) else value)


class NetworkStatus(QtWidgets.QWidget, RetranslateMixin):
    """Network status tab"""
    def __init__(self, parent=None):
        super(NetworkStatus, self).__init__(parent)
        widgets.load('networkstatus.ui', self)

        header = self.tableWidgetConnectionCount.horizontalHeader()
        header.setSectionResizeMode(
            QtWidgets.QHeaderView.ResizeMode.ResizeToContents)

        # Somehow this value was 5 when I tested
        if header.sortIndicatorSection() > 4:
            header.setSortIndicator(0, QtCore.Qt.SortOrder.AscendingOrder)

        self.startup = time.localtime()

        self.UISignalThread = UISignaler.get()
        self.UISignalThread.updateNumberOfMessagesProcessed.connect(
            self.updateNumberOfMessagesProcessed)
        self.UISignalThread.updateNumberOfPubkeysProcessed.connect(
            self.updateNumberOfPubkeysProcessed)
        self.UISignalThread.updateNumberOfBroadcastsProcessed.connect(
            self.updateNumberOfBroadcastsProcessed)
        self.UISignalThread.updateNetworkStatusTab.connect(
            self.updateNetworkStatusTab)

        self.timer = QtCore.QTimer()
        self.timer.timeout.connect(self.runEveryTwoSeconds)

    def startUpdate(self):
        """Start a timer to update counters every 2 seconds"""
        state.Inventory.numberOfInventoryLookupsPerformed = 0
        self.runEveryTwoSeconds()
        self.timer.start(2000)  # milliseconds

    def stopUpdate(self):
        """Stop counter update timer"""
        self.timer.stop()

    def formatBytes(self, num):
        """Format bytes nicely (SI prefixes)"""
        # pylint: disable=no-self-use
        for x in [
                _translate("networkstatus", "byte(s)", None, n=num),
                "kB",
                "MB",
                "GB",
        ]:
            if num < 1000.0:
                return "%3.0f %s" % (num, x)
            num /= 1000.0
        return "%3.0f %s" % (num, 'TB')

    def formatByteRate(self, num):
        """Format transfer speed in kB/s"""
        # pylint: disable=no-self-use
        num /= 1000
        return "%4.0f kB" % num

    def updateNumberOfObjectsToBeSynced(self):
        """Update the counter for number of objects to be synced"""
        self.labelSyncStatus.setText(
            _translate(
                "networkstatus",
                "Object(s) to be synced: %n",
                None,
                n=network.stats.pendingDownload()
                + network.stats.pendingUpload()))

    def updateNumberOfMessagesProcessed(self):
        """Update the counter for number of processed messages"""
        self.updateNumberOfObjectsToBeSynced()
        self.labelMessageCount.setText(
            _translate(
                "networkstatus",
                "Processed %n person-to-person message(s).",
                None,
                n=state.numberOfMessagesProcessed))

    def updateNumberOfBroadcastsProcessed(self):
        """Update the counter for the number of processed broadcasts"""
        self.updateNumberOfObjectsToBeSynced()
        self.labelBroadcastCount.setText(
            _translate(
                "networkstatus",
                "Processed %n broadcast message(s).",
                None,
                n=state.numberOfBroadcastsProcessed))

    def updateNumberOfPubkeysProcessed(self):
        """Update the counter for the number of processed pubkeys"""
        self.updateNumberOfObjectsToBeSynced()
        self.labelPubkeyCount.setText(
            _translate(
                "networkstatus",
                "Processed %n public key(s).",
                None,
                n=state.numberOfPubkeysProcessed))

    def updateNumberOfBytes(self):
        """
        This function is run every two seconds, so we divide the rate of bytes
        sent and received by 2.
        """
        self.labelBytesRecvCount.setText(
            _translate(
                "networkstatus",
                "Down: %1/s  Total: %2").arg(
                    self.formatByteRate(network.stats.downloadSpeed()),
                    self.formatBytes(network.stats.receivedBytes())))
        self.labelBytesSentCount.setText(
            _translate(
                "networkstatus", "Up: %1/s  Total: %2").arg(
                    self.formatByteRate(network.stats.uploadSpeed()),
                    self.formatBytes(network.stats.sentBytes())))

    def updateNetworkStatusTab(self, outbound, add, destination):
        """Add or remove an entry to the list of connected peers"""
        # pylint: disable=too-many-branches,undefined-variable
        if outbound:
            try:
                c = connectionpool.pool.outboundConnections[destination]
            except KeyError:
                if add:
                    return
        else:
            try:
                c = connectionpool.pool.inboundConnections[destination]
            except KeyError:
                try:
                    c = connectionpool.pool.inboundConnections[destination.host]
                except KeyError:
                    if add:
                        return

        self.tableWidgetConnectionCount.setUpdatesEnabled(False)
        self.tableWidgetConnectionCount.setSortingEnabled(False)

        if add:
            self.tableWidgetConnectionCount.insertRow(0)
            self.tableWidgetConnectionCount.setItem(
                0, 0,
                QtWidgets.QTableWidgetItem(
                    "%s:%i" % (destination.host, destination.port))
            )
            self.tableWidgetConnectionCount.setItem(
                0, 2,
                QtWidgets.QTableWidgetItem("%s" % (_text(c.userAgent)))
            )
            self.tableWidgetConnectionCount.setItem(
                0, 3,
                QtWidgets.QTableWidgetItem("%s" % (_text(c.tlsVersion)))
            )
            self.tableWidgetConnectionCount.setItem(
                0, 4,
                QtWidgets.QTableWidgetItem(
                    "%s" % (",".join(map(str, c.streams))))
            )
            try:
                # .. todo:: FIXME: hard coded stream no
                rating = "%.1f" % (knownnodes.knownNodes[1][destination]['rating'])
            except KeyError:
                rating = "-"
            self.tableWidgetConnectionCount.setItem(
                0, 1,
                QtWidgets.QTableWidgetItem("%s" % (rating))
            )
            brush = QtGui.QBrush(
                QtGui.QColor("yellow" if outbound else "green"),
                QtCore.Qt.BrushStyle.SolidPattern)
            for j in range(1):
                self.tableWidgetConnectionCount.item(0, j).setBackground(brush)
                self.tableWidgetConnectionCount.item(0, j).setForeground(
                    QtGui.QBrush(
                        QtGui.QColor("black"),
                        QtCore.Qt.BrushStyle.SolidPattern))
            self.tableWidgetConnectionCount.item(0, 0).setData(
                QtCore.Qt.ItemDataRole.UserRole, destination)
            self.tableWidgetConnectionCount.item(0, 1).setData(
                QtCore.Qt.ItemDataRole.UserRole, outbound)
        else:
            if not connectionpool.pool.inboundConnections:
                self.window().setStatusIcon('yellow')
            for i in range(self.tableWidgetConnectionCount.rowCount()):
                # data() hands back the stored Python object directly --
                # nothing to unwrap.
                if self.tableWidgetConnectionCount.item(i, 0).data(
                        QtCore.Qt.ItemDataRole.UserRole) != destination:
                    continue
                if self.tableWidgetConnectionCount.item(i, 1).data(
                        QtCore.Qt.ItemDataRole.UserRole) == outbound:
                    self.tableWidgetConnectionCount.removeRow(i)
                    break

        self.tableWidgetConnectionCount.setUpdatesEnabled(True)
        self.tableWidgetConnectionCount.setSortingEnabled(True)
        self.labelTotalConnections.setText(
            _translate(
                "networkstatus", "Total Connections: %1").arg(
                    str(self.tableWidgetConnectionCount.rowCount())))
        # FYI: The 'singlelistener' thread sets the icon color to green when it
        # receives an incoming connection, meaning that the user's firewall is
        # configured correctly.
        if self.tableWidgetConnectionCount.rowCount() and state.statusIconColor == 'red':
            self.window().setStatusIcon('yellow')
        elif self.tableWidgetConnectionCount.rowCount() == 0 and state.statusIconColor != "red":
            self.window().setStatusIcon('red')

    # timer driven
    def runEveryTwoSeconds(self):
        """Updates counters, runs every 2 seconds if the timer is running"""
        self.labelLookupsPerSecond.setText(_translate("networkstatus", "Inventory lookups per second: %1").arg(
            str(state.Inventory.numberOfInventoryLookupsPerformed // 2)))
        state.Inventory.numberOfInventoryLookupsPerformed = 0
        self.updateNumberOfBytes()
        self.updateNumberOfObjectsToBeSynced()

    def retranslateUi(self):
        """Conventional Qt Designer method for dynamic l10n"""
        super(NetworkStatus, self).retranslateUi()
        self.labelTotalConnections.setText(
            _translate(
                "networkstatus", "Total Connections: %1").arg(
                    str(self.tableWidgetConnectionCount.rowCount())))
        self.labelStartupTime.setText(_translate(
            "networkstatus", "Since startup on %1"
        ).arg(l10n.formatTimestamp(self.startup)))
        self.updateNumberOfMessagesProcessed()
        self.updateNumberOfBroadcastsProcessed()
        self.updateNumberOfPubkeysProcessed()
