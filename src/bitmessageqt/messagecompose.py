"""
Message editor with a wheel zoom functionality
"""

from PyQt6 import QtCore, QtWidgets  # pylint: disable=import-error

from tr import _translate


class MessageCompose(QtWidgets.QTextEdit):
    """Editor class with wheel zoom functionality"""
    def __init__(self, parent=None):
        super(MessageCompose, self).__init__(parent)
        self.setAcceptRichText(False)
        self.defaultFontPointSize = self.currentFont().pointSize()

    def wheelEvent(self, event):
        """Mouse wheel scroll event handler"""
        # Qt6 dropped QWheelEvent.orientation() and delta(): the vertical
        # wheel movement is now the y component of angleDelta().
        delta = event.angleDelta().y()
        if (QtWidgets.QApplication.queryKeyboardModifiers()
                & QtCore.Qt.KeyboardModifier.ControlModifier) == \
                QtCore.Qt.KeyboardModifier.ControlModifier \
                and delta != 0:
            if delta > 0:
                self.zoomIn(1)
            else:
                self.zoomOut(1)
            # floor division: Python 2's int / int was floor division, and
            # a true-division float would render as "Zoom level 100.0%".
            zoom = self.currentFont().pointSize() \
                * 100 \
                // self.defaultFontPointSize
            QtWidgets.QApplication.activeWindow().statusBar(). \
                showMessage(
                    _translate("MainWindow", "Zoom level %1%").arg(str(zoom))
            )
        else:
            # in QTextEdit, super does not zoom, only scroll
            super(MessageCompose, self).wheelEvent(event)

    def reset(self):
        """Clear the edit content"""
        self.setText('')
