"""
Bootstrap for running the Qt UI tests under pytest.

These tests have two runners and this file serves only one of them:

* ``bitmessagemain.py -t`` loads them through ``src/tests/core.py``, which
  runs *after* ``pathmagic.setup()`` has put ``src/`` on ``sys.path`` and
  chdir'd into it, with a real ``BITMESSAGE_HOME`` and the daemon threads
  up.  That is the integration tier.
* ``pytest src/bitmessageqt/tests/`` has none of that, so everything the
  daemon would have arranged has to happen here -- and it has to happen
  at *conftest import* time, because ``bitmessageqt/__init__.py`` (the
  parent package of every test module) does ``import shared`` at line 24
  and pytest imports the parent package before the test module.

Nothing here starts a daemon thread or touches the network; the tests
this serves construct widgets and read config, nothing more.
"""

import os
import sys
import tempfile

import pytest

# --- Sandbox the application data directory ---------------------------------
# bmconfigparser writes (and migrates) keys.dat in the appdata folder as an
# import side effect, so this must be set before any application module is
# imported. setdefault keeps an explicit override, and matches what
# tests/conftest.py does for the daemon suite.
os.environ.setdefault(
    'BITMESSAGE_HOME', tempfile.mkdtemp(prefix='pybitmessage-qt-tests-'))

# --- Render without a display -----------------------------------------------
# The dev group ships xvfbwrapper, but Qt's own offscreen platform plugin
# needs no X server at all and no process to reap. Must precede the first
# QApplication; no test module builds one at import time.
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

# --- Make the application source importable ---------------------------------
# pathmagic's job, done by hand: 'import shared' / 'import queues' inside
# the GUI modules resolve against src/, not the repo root.
SRC_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

# --- Run in GUI mode --------------------------------------------------------
# The inverse of tests/conftest.py: state.enableGUI gates tr.translateText
# onto the real QCoreApplication.translate path, which is the one the GUI
# uses and which these tests are here to exercise.
import state  # noqa: E402  (needs SRC_DIR on sys.path first)

state.enableGUI = True

# --- Keep Qt's own settings out of the user's home --------------------------
# settingsmixin.saveSettings() writes through a bare QSettings(), which
# resolves to ~/.config/<organization>/<application>.conf. Redirect it into
# the sandbox so running the tests cannot leave stray geometry entries --
# or clobber real ones -- in the user's Qt configuration.
from PyQt6 import QtCore  # noqa: E402  pylint: disable=import-error

QtCore.QCoreApplication.setOrganizationName('PyBitmessageTests')
QtCore.QCoreApplication.setApplicationName('pybitmessageqt-tests')
QtCore.QSettings.setDefaultFormat(QtCore.QSettings.Format.IniFormat)
QtCore.QSettings.setPath(
    QtCore.QSettings.Format.IniFormat,
    QtCore.QSettings.Scope.UserScope,
    os.path.join(os.environ['BITMESSAGE_HOME'], 'qtsettings'))


@pytest.fixture(scope='session')
def qapp():
    """One QApplication for the whole session.

    Qt allows exactly one per process and forbids destroying and
    recreating it, so this is session-scoped by necessity, not by choice.
    """
    from PyQt6 import QtWidgets  # pylint: disable=import-error

    app = QtWidgets.QApplication.instance()
    if app is None:
        app = QtWidgets.QApplication(sys.argv[:1])
    return app


@pytest.fixture(autouse=True)
def fail_on_exception_in_qt_virtual():
    """Turn an exception raised inside a Qt virtual into a test failure.

    When Qt (C++) is the caller, an exception escaping a Python override
    -- ``data()``, ``setData()``, ``paintEvent()``, ``sizeHint()``,
    ``eventFilter()``, a validator -- cannot propagate into the calling
    frame. Python hands it to ``sys.excepthook``, and what happens next
    depends on which hook happens to be installed. Both possibilities are
    unacceptable for a test suite, and neither produces a failed test:

    * **No hook** (the interpreter default, while Qt is on the stack):
      the process dies with ``abort``, exit 134. One bad override takes
      the whole pytest run down and every later test never runs.
    * **Any hook at all**: the exception is fully suppressed and the Qt
      call returns normally. ``debug.py`` installs one at import, and
      every module here reaches it transitively (``foldertree`` ->
      ``bmconfigparser`` -> ``debug``), so this is the state the suite is
      actually in. A test that renders a view and asserts "nothing
      raised" then passes **while ``data()`` throws on every cell**.
      Verified: a ``QTableWidgetItem.data()`` that raises unconditionally
      logs seven CRITICALs and ``render()`` returns cleanly.

    ``foldertree`` alone has 17 ``data``/``setData`` overrides, all of
    which call ``config.get*`` or ``sqlQuery``, so this is the dominant
    silent-failure mode in the GUI. Recording the exceptions and failing
    the test restores the only useful behaviour.
    """
    recorded = []
    previous = sys.excepthook

    def record(exc_type, exc_value, exc_tb):
        recorded.append((exc_type, exc_value, exc_tb))

    sys.excepthook = record
    try:
        yield recorded
    finally:
        sys.excepthook = previous

    if recorded:
        import traceback
        pytest.fail(
            'exception(s) raised inside a Qt virtual and swallowed by'
            ' sys.excepthook:\n\n%s' % '\n'.join(
                ''.join(traceback.format_exception(exc_type, exc_value, exc_tb))
                for exc_type, exc_value, exc_tb in recorded))
