"""
Tests for the shutdown path leaving the Qt event loop.

Qt 6 changed ``QCoreApplication::quit()``: it no longer just exits the
event loop, it *asks* to quit by posting a close event to every top-level
window, and any window that ignores that event cancels the shutdown. The
Qt 6.8 porting notes are explicit:

    In Qt 6, QCoreApplication::quit() now attempts to close all top-level
    windows by posting a close event, which windows can ignore to cancel
    the shutdown. For the previous behavior of simply exiting the event
    loop, use QCoreApplication::exit().

``MyForm.closeEvent`` unconditionally calls ``event.ignore()`` -- it has
to, because closing the main window may only mean "hide to tray". Under
PyQt4 that was harmless, since ``quit()`` exited the loop regardless.
Under PyQt6 it means ``MyForm.quit()`` tears the whole core down
(``doCleanShutdown`` runs to completion, the network and SQL threads
exit) and then the process *stays alive* in the event loop with nothing
left to serve -- exactly the "it flushes and then never closes" symptom.
"""

from PyQt6 import QtCore, QtWidgets  # pylint: disable=import-error


class _IgnoresClose(QtWidgets.QWidget):
    """A window that refuses to close, the way MyForm.closeEvent does"""

    def closeEvent(self, event):  # pylint: disable=invalid-name
        event.ignore()


def test_qt6_quit_is_cancelled_by_a_window_that_ignores_close(qapp):
    """Characterize the Qt 6 semantic that broke shutdown.

    This is why the fix cannot be "call quit() harder".
    """
    window = _IgnoresClose()
    window.show()
    observed = []

    def request_quit():
        qapp.quit()

    def check_still_running():
        # If quit() had worked, the loop would already be gone and this
        # timer would never fire.
        observed.append('loop survived quit()')
        qapp.exit(0)

    QtCore.QTimer.singleShot(0, request_quit)
    QtCore.QTimer.singleShot(250, check_still_running)
    try:
        qapp.exec()
    finally:
        window.hide()
        window.deleteLater()

    assert observed == ['loop survived quit()']


def test_exit_leaves_the_loop_even_when_a_window_ignores_close(qapp):
    """exit() is the documented Qt 6 replacement, and it is not refusable."""
    window = _IgnoresClose()
    window.show()
    observed = []

    def request_exit():
        qapp.exit(0)

    def should_never_run():
        observed.append('loop survived exit()')
        qapp.exit(1)

    QtCore.QTimer.singleShot(0, request_exit)
    QtCore.QTimer.singleShot(250, should_never_run)
    try:
        rc = qapp.exec()
    finally:
        window.hide()
        window.deleteLater()

    assert observed == []
    assert rc == 0


def test_myform_quit_leaves_the_event_loop_unconditionally():
    """The shutdown must not be cancellable by a closeEvent.

    By the time MyForm.quit() gets here doCleanShutdown() has already
    stopped the core, so a refused quit leaves a process that can never
    do anything again.
    """
    import inspect

    from bitmessageqt import MyForm

    source = inspect.getsource(MyForm.quit)
    assert 'app.exit(' in source, (
        'MyForm.quit() must exit the event loop with app.exit(); under'
        ' Qt 6 app.quit() is refused by MyForm.closeEvent')
    assert 'app.quit()' not in source
