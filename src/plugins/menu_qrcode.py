# -*- coding: utf-8 -*-
"""
A menu plugin showing QR-Code for bitmessage address in modal dialog.
"""

from urllib.parse import urlencode

import qrcode
from PyQt6 import QtCore, QtGui, QtWidgets  # pylint: disable=import-error

from pybitmessage.tr import _translate


# http://stackoverflow.com/questions/20452486
class Image(qrcode.image.base.BaseImage):  # pylint: disable=abstract-method
    """Image output class for qrcode using QPainter"""

    def __init__(self, border, width, box_size, *args, **kwargs):
        # pylint: disable=super-init-not-called
        # qrcode >= 7 passes qrcode_modules (and any factory kwargs) to
        # the image factory, so the signature has to absorb them even
        # though this renderer only needs the geometry.
        self.border = border
        self.width = width
        self.box_size = box_size
        size = (width + border * 2) * box_size
        self._image = QtGui.QImage(
            size, size, QtGui.QImage.Format.Format_RGB16)
        self._image.fill(QtCore.Qt.GlobalColor.white)

    def pixmap(self):
        """Get image pixmap"""
        return QtGui.QPixmap.fromImage(self._image)

    def drawrect(self, row, col):
        """Draw a single rectangle - implementation"""
        painter = QtGui.QPainter(self._image)
        painter.fillRect(
            (col + self.border) * self.box_size,
            (row + self.border) * self.box_size,
            self.box_size, self.box_size,
            QtCore.Qt.GlobalColor.black)


class QRCodeDialog(QtWidgets.QDialog):
    """The dialog"""
    def __init__(self, parent):
        super(QRCodeDialog, self).__init__(parent)
        self.image = QtWidgets.QLabel(self)
        self.label = QtWidgets.QLabel(self)
        font = QtGui.QFont()
        font.setBold(True)
        # Qt4 weights ran 0..99, where 75 was QFont::Bold; Qt6 runs
        # 1..1000 with Bold == 700, so a literal 75 here would land
        # between Thin and ExtraLight -- and, coming after setBold(True),
        # would silently undo it.
        font.setWeight(QtGui.QFont.Weight.Bold)
        self.label.setFont(font)
        self.label.setAlignment(
            QtCore.Qt.AlignmentFlag.AlignLeft
            | QtCore.Qt.AlignmentFlag.AlignVCenter)
        buttonBox = QtWidgets.QDialogButtonBox(self)
        buttonBox.setOrientation(QtCore.Qt.Orientation.Horizontal)
        buttonBox.setStandardButtons(
            QtWidgets.QDialogButtonBox.StandardButton.Ok)
        buttonBox.accepted.connect(self.accept)
        layout = QtWidgets.QVBoxLayout(self)
        layout.addWidget(self.image)
        layout.addWidget(self.label)
        layout.addWidget(buttonBox)
        self.retranslateUi()

    def retranslateUi(self):
        """A conventional Qt Designer method for dynamic l10n"""
        self.setWindowTitle(_translate("QRCodeDialog", "QR-code"))

    def render(self, text):
        """Draw QR-code and address in labels"""
        pixmap = qrcode.make(text, image_factory=Image).pixmap()
        self.image.setPixmap(pixmap)
        self.label.setText(text)
        self.label.setToolTip(text)
        self.label.setFixedWidth(pixmap.width())
        self.setFixedSize(QtWidgets.QWidget.sizeHint(self))


def connect_plugin(form):
    """Plugin entry point"""
    def on_action_ShowQR():
        """A slot for popup menu action"""
        try:
            dialog = form.qrcode_dialog
        except AttributeError:
            form.qrcode_dialog = dialog = QRCodeDialog(form)
        account = form.getContactSelected()
        try:
            label = account._getLabel()  # pylint: disable=protected-access
        except AttributeError:
            try:
                label = account.getLabel()
            except AttributeError:
                return
        dialog.render(
            'bitmessage:%s' % account.address + (
                # label is str; urlencode utf-8 encodes it itself, which
                # is what the old .encode('utf-8') did by hand.
                '?' + urlencode({'label': label})
                if label != account.address else '')
        )
        dialog.exec()

    return on_action_ShowQR, _translate("MainWindow", "Show QR-code")
