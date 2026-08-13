"""
src/bitmessageqt/newchandialog.py
=================================

"""
# pylint: disable=import-error,ungrouped-imports,wrong-import-order
from PyQt6 import QtCore, QtWidgets

from addresses import addBMIfNotPresent
from queues import (addressGeneratorQueue,
                    apiAddressGeneratorReturnQueue,
                    UISignalQueue)
from tr import _translate
from . import widgets
from .addressvalidator import AddressValidator, PassPhraseValidator
from .utils import str_chan


class NewChanDialog(QtWidgets.QDialog):
    """The `New Chan` dialog"""
    def __init__(self, parent=None):
        super(NewChanDialog, self).__init__(parent)
        widgets.load('newchandialog.ui', self)
        self.parent = parent
        self.chanAddress.setValidator(
            AddressValidator(
                self.chanAddress,
                self.chanPassPhrase,
                self.validatorFeedback,
                self.buttonBox,
                False))
        self.chanPassPhrase.setValidator(
            PassPhraseValidator(
                self.chanPassPhrase,
                self.chanAddress,
                self.validatorFeedback,
                self.buttonBox,
                False))

        self.timer = QtCore.QTimer()
        self.timer.timeout.connect(self.delayedUpdateStatus)
        self.timer.start(500)  # milliseconds
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_DeleteOnClose)
        self.show()

    def delayedUpdateStatus(self):
        """Related to updating the UI for the chan passphrase validity"""
        self.chanPassPhrase.validator().checkQueue()

    def accept(self):
        """Proceed in joining the chan"""
        self.timer.stop()
        self.hide()
        apiAddressGeneratorReturnQueue.queue.clear()
        # QLineEdit.text() is already str. The passphrase is key material
        # -- the generator hashes it to derive the chan's keys -- so it
        # goes on the queue as utf-8 bytes, which is exactly what the old
        # QString conversion handed over. The label is text, built the
        # same way api.py's HandleCreateChan/HandleJoinChan build it.
        passPhrase = self.chanPassPhrase.text()
        label = str_chan + ' ' + passPhrase
        if self.chanAddress.text() == "":
            addressGeneratorQueue.put(
                ('createChan', 4, 1, label,
                 passPhrase.encode('utf-8'),
                 True))
        else:
            addressGeneratorQueue.put(
                ('joinChan', addBMIfNotPresent(self.chanAddress.text()),
                 label,
                 passPhrase.encode('utf-8'),
                 True))
        addressGeneratorReturnValue = apiAddressGeneratorReturnQueue.get(True)
        if addressGeneratorReturnValue \
                and addressGeneratorReturnValue[0] \
                != 'chan name does not match address':
            UISignalQueue.put(('updateStatusBar',
                               _translate("newchandialog",
                                          "Successfully created / joined chan %1").
                              arg(passPhrase)))
            self.parent.ui.tabWidget.setCurrentIndex(
                self.parent.ui.tabWidget.indexOf(self.parent.ui.chans)
            )
            self.done(QtWidgets.QDialog.DialogCode.Accepted)
        else:
            UISignalQueue.put(('updateStatusBar',
                               _translate("newchandialog",
                                          "Chan creation / joining failed")))
            self.done(QtWidgets.QDialog.DialogCode.Rejected)

    def reject(self):
        """Cancel joining the chan"""
        self.timer.stop()
        self.hide()
        UISignalQueue.put(('updateStatusBar',
                           _translate("newchandialog",
                                      "Chan creation / joining cancelled")))
        self.done(QtWidgets.QDialog.DialogCode.Rejected)
