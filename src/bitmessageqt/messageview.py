"""
Custom message viewer with support for switching between HTML and plain
text rendering, HTML sanitization, lazy rendering (as you scroll down),
zoom and URL click warning popup

"""

from PyQt6 import QtCore, QtGui, QtWidgets  # pylint: disable=import-error

from .safehtmlparser import SafeHTMLParser
from tr import _translate


class MessageView(QtWidgets.QTextBrowser):
    """Message content viewer class, can switch between plaintext and HTML"""
    MODE_PLAIN = 0
    MODE_HTML = 1

    def __init__(self, parent=None):
        super(MessageView, self).__init__(parent)
        self.mode = MessageView.MODE_PLAIN
        self.html = None
        self.setOpenExternalLinks(False)
        self.setOpenLinks(False)
        self.anchorClicked.connect(self.confirmURL)
        self.out = ""
        self.outpos = 0
        self.document().setUndoRedoEnabled(False)
        self.rendering = False
        self.defaultFontPointSize = self.currentFont().pointSize()
        self.verticalScrollBar().valueChanged.connect(self.lazyRender)
        self.setWrappingWidth()

    def resizeEvent(self, event):
        """View resize event handler"""
        super(MessageView, self).resizeEvent(event)
        self.setWrappingWidth(event.size().width())

    def mousePressEvent(self, event):
        """Mouse press button event handler"""
        if event.button() == QtCore.Qt.MouseButton.LeftButton and self.html \
                and self.html.has_html and self.cursorForPosition(
                    event.pos()).block().blockNumber() == 0:
            if self.mode == MessageView.MODE_PLAIN:
                self.showHTML()
            else:
                self.showPlain()
        else:
            super(MessageView, self).mousePressEvent(event)

    def wheelEvent(self, event):
        """Mouse wheel scroll event handler"""
        # super will actually automatically take care of zooming
        super(MessageView, self).wheelEvent(event)
        # Qt6 dropped QWheelEvent.orientation(): a vertical wheel is now a
        # non-zero y component of angleDelta().
        if (
                QtWidgets.QApplication.queryKeyboardModifiers()
                & QtCore.Qt.KeyboardModifier.ControlModifier) == \
                QtCore.Qt.KeyboardModifier.ControlModifier \
                and event.angleDelta().y() != 0:
            # floor division: Python 2's int / int was floor division, and
            # a true-division float would render as "Zoom level 100.0%".
            zoom = self.currentFont().pointSize() \
                * 100 \
                // self.defaultFontPointSize
            QtWidgets.QApplication.activeWindow().statusBar().\
                showMessage(_translate("MainWindow",
                                       "Zoom level %1%").
                            arg(str(zoom)))

    def setWrappingWidth(self, width=None):
        """Set word-wrapping width"""
        self.setLineWrapMode(QtWidgets.QTextEdit.LineWrapMode.FixedPixelWidth)
        if width is None:
            width = self.width()
        self.setLineWrapColumnOrWidth(width)

    def confirmURL(self, link):
        """Show a dialog requesting URL opening confirmation"""
        if link.scheme() == "mailto":
            window = QtWidgets.QApplication.activeWindow()
            window.ui.lineEditTo.setText(link.path())
            # Qt6 has no QUrl.hasQueryItem()/queryItemValue(); the query
            # accessors live on QUrlQuery. FullyDecoded matches what Qt4
            # returned (percent-decoded text).
            query = QtCore.QUrlQuery(link)
            decoded = QtCore.QUrl.ComponentFormattingOption.FullyDecoded
            if query.hasQueryItem("subject"):
                window.ui.lineEditSubject.setText(
                    query.queryItemValue("subject", decoded))
            if query.hasQueryItem("body"):
                window.ui.textEditMessage.setText(
                    query.queryItemValue("body", decoded))
            window.setSendFromComboBox()
            window.ui.tabWidgetSend.setCurrentIndex(0)
            window.ui.tabWidget.setCurrentIndex(
                window.ui.tabWidget.indexOf(window.ui.send)
            )
            window.ui.textEditMessage.setFocus()
            return
        # Qt4's two-button compatibility overload is gone: the buttons to
        # offer are one OR-ed argument, the default button the next. Both
        # Yes and No must be offered - this dialog is the only thing between
        # a message and the browser, so it cannot be a Yes-only prompt.
        reply = QtWidgets.QMessageBox.warning(
            self,
            _translate(
                "MessageView",
                "Follow external link"),
            _translate(
                "MessageView",
                "The link \"%1\" will open in a browser. It may be a security risk, it could de-anonymise you"
                " or download malicious data. Are you sure?").arg(link.toString()),
            QtWidgets.QMessageBox.StandardButton.Yes
            | QtWidgets.QMessageBox.StandardButton.No,
            QtWidgets.QMessageBox.StandardButton.No)
        if reply == QtWidgets.QMessageBox.StandardButton.Yes:
            QtGui.QDesktopServices.openUrl(link)

    def loadResource(self, restype, name):
        """
        Callback for loading referenced objects, such as an image. For security reasons at the moment doesn't do
        anything)
        """
        pass

    def lazyRender(self):
        """
        Partially render a message. This is to avoid UI freezing when loading huge messages. It continues loading as
        you scroll down.
        """
        if self.rendering:
            return
        self.rendering = True
        position = self.verticalScrollBar().value()
        cursor = QtGui.QTextCursor(self.document())
        while self.outpos < len(self.out) \
                and self.verticalScrollBar().value() \
                >= self.document().size().height() \
                - 2 * self.size().height():
            startpos = self.outpos
            self.outpos += 10240
            # find next end of tag
            if self.mode == MessageView.MODE_HTML:
                pos = self.out.find(">", self.outpos)
                if pos > self.outpos:
                    self.outpos = pos + 1
            cursor.movePosition(QtGui.QTextCursor.MoveOperation.End,
                                QtGui.QTextCursor.MoveMode.MoveAnchor)
            cursor.insertHtml(self.out[startpos:self.outpos])
        self.verticalScrollBar().setValue(position)
        self.rendering = False

    def showPlain(self):
        """Render message as plain text."""
        self.mode = MessageView.MODE_PLAIN
        out = self.html.raw
        if self.html.has_html:
            out = "<div align=\"center\" style=\"text-decoration: underline;\"><b>" + _translate(
                "MessageView", "HTML detected, click here to display") + "</b></div><br/>" + out
        self.out = out
        self.outpos = 0
        self.setHtml("")
        self.lazyRender()

    def showHTML(self):
        """Render message as HTML"""
        self.mode = MessageView.MODE_HTML
        out = self.html.sanitised
        out = "<div align=\"center\" style=\"text-decoration: underline;\"><b>" + _translate(
            "MessageView", "Click here to disable HTML") + "</b></div><br/>" + out
        self.out = out
        self.outpos = 0
        self.setHtml("")
        self.lazyRender()

    def setContent(self, data):
        """Set message content from argument"""
        self.html = SafeHTMLParser()
        self.html.reset()
        self.html.reset_safe()
        self.html.allow_picture = True
        self.html.feed(data)
        self.html.close()
        self.showPlain()
