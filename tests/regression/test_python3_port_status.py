"""
Python-3.14 port-status guard.

Every module in ``IMPORTABLE_NOW`` already imports under Python 3.14; each is a
green assertion, so if a change breaks one the port regressed.

This began as a *living* tracker with a second ``BROKEN_NOW`` list -- modules
that still failed to import because of a Python 3.12+ stdlib removal, each
marked ``xfail`` so it flipped to ``XPASS`` as the port fixed the cause. That
list is now empty: every module imports.

Root causes that were fixed (Phase 0, 2026-08):

* ``SafeConfigParser`` -- removed in Python 3.12. ``bmconfigparser`` subclassed
  it; fixed with a one-line change to ``configparser.ConfigParser`` (an alias
  for the same class since 3.2). Unblocked ~13 modules.
* ``distutils`` -- removed in Python 3.12. ``helper_startup`` now uses a plain
  tuple comparison instead of ``distutils.version.StrictVersion``.

The last holdout, ``class_smtpServer`` (stdlib ``asyncore``/``smtpd``, removed
in 3.12), was an opt-in, config-gated feature; Phase 4.4 removed it rather than
porting it to ``aiosmtpd``, so there are no broken modules left to track.

Run ``pytest tests/regression/test_python3_port_status.py -v`` to see the
current state at a glance.
"""
import importlib

import pytest

# Modules confirmed importable on Python 3.14 (2026-08, incl. Phase 0 fixes).
IMPORTABLE_NOW = [
    "addresses",
    "highlevelcrypto",
    "pyelliptic",
    "pyelliptic.openssl",
    "pyelliptic.arithmetic",
    "defaults",
    "version",
    "paths",
    "state",
    "queues",
    "helper_sql",
    "helper_random",
    "helper_ackPayload",
    "randomtrackingdict",
    "messagetypes",
    "messagetypes.message",
    "network.node",
    "network.dandelion",
    "network.asyncore_pollchoose",
    "network.tls",
    # unblocked by Phase 0 (SafeConfigParser -> ConfigParser):
    "bmconfigparser",
    "protocol",
    "helper_msgcoding",
    "proofofwork",
    "inventory",
    "l10n",
    "api",
    "network.bmproto",
    "network.connectionpool",
    "network.tcp",
    "network.proxy",
    "network.socks5",
    "network.socks4a",
    # unblocked by Phase 0 (distutils.StrictVersion -> tuple compare):
    "helper_bitcoin",
    "debug",
    # unblocked by Phase 0 (sqlite3.version removed in 3.14; boot gate fixed):
    "depends",
    "shutdown",
    "storage.sqlite",
    "storage.filesystem",
    # RIPEMD160 for every Bitmessage address -- crypto-critical, and never
    # import-tested until test_every_shipped_package_is_accounted_for
    # noticed it was shipped but unlisted.
    "fallback",
]


@pytest.mark.parametrize("module_name", IMPORTABLE_NOW)
def test_module_imports_cleanly(module_name):
    """These import today and must keep importing through the port."""
    assert importlib.import_module(module_name) is not None


# Packages we ship but deliberately do not import here, with the reason.
# Anything else that pyproject.toml ships must be importable.
SHIPPED_BUT_NOT_IMPORTED = {
    # Needs a QApplication and the qt extra; covered by the GUI suite
    # (QT_QPA_PLATFORM=offscreen pytest src/bitmessageqt/tests/).
    "pybitmessage.bitmessageqt",
    "pybitmessage.bitmessageqt.address_dialogs",
    "pybitmessage.bitmessageqt.bitmessageui",
    "pybitmessage.bitmessageqt.dialogs",
    "pybitmessage.bitmessageqt.foldertree",
    "pybitmessage.bitmessageqt.languagebox",
    "pybitmessage.bitmessageqt.messagecompose",
    "pybitmessage.bitmessageqt.messageview",
    "pybitmessage.bitmessageqt.networkstatus",
    "pybitmessage.bitmessageqt.newaddressdialog",
    "pybitmessage.bitmessageqt.newchandialog",
    "pybitmessage.bitmessageqt.safehtmlparser",
    "pybitmessage.bitmessageqt.settings",
    "pybitmessage.bitmessageqt.settingsmixin",
    "pybitmessage.bitmessageqt.statusbar",
    "pybitmessage.bitmessageqt.uisignaler",
    "pybitmessage.bitmessageqt.utils",
    "pybitmessage.bitmessageqt.widgets",
    # Excluded from the main lockfile by design; its pins support nothing
    # above Python 3.10 (see PLAN.md).
    "pybitmessage.bitmessagekivy",
    "pybitmessage.bitmessagekivy.baseclass",
    # Translations are .ts/.qm data, not importable code.
    "pybitmessage.translations",
    # Test helpers and mock packages, exercised by the suites themselves.
    "pybitmessage.tests",
    "pybitmessage.mockbm",
    # Plugins are loaded through importlib.metadata entry points and each
    # may need an optional extra; plugins/plugin.py skips missing imports.
    "pybitmessage.plugins",
}


def test_every_shipped_package_is_accounted_for():
    """
    The claim in this file's docstring -- "every module imports" -- must be
    *enforced*, not asserted. It was neither: ``bitmessagecurses`` was
    shipped in ``pyproject.toml``, advertised by the daemon's own usage
    text, and could not be imported at all (``import ConfigParser``), while
    every lint gate excluded it and this list simply omitted it. A tracker
    with a hand-maintained omission list tracks nothing.

    So: read the packages we actually ship, and require each one to be
    either covered above or explicitly excused here with a reason.
    """
    import pathlib
    import tomllib

    root = pathlib.Path(__file__).resolve().parents[2]
    with open(root / 'pyproject.toml', 'rb') as handle:
        shipped = set(tomllib.load(handle)['tool']['setuptools']['packages'])

    covered = {
        'pybitmessage.' + name.split('.')[0] for name in IMPORTABLE_NOW}
    covered |= {'pybitmessage'}
    unaccounted = shipped - covered - SHIPPED_BUT_NOT_IMPORTED

    assert not unaccounted, (
        'these packages are shipped in pyproject.toml but neither import-'
        'tested above nor excused in SHIPPED_BUT_NOT_IMPORTED: %s'
        % sorted(unaccounted))


def test_the_curses_ui_is_gone():
    """
    Phase 6.11 deleted it rather than porting it. It could not start in any
    configuration -- ``import ConfigParser``, 19 py2 ``unicode()`` calls, and
    an ``AttributeError`` in ``depends.check_curses`` -- and its most likely
    failure was a *hang*, not an error: without pythondialog,
    ``check_curses()`` returned False and ``bitmessagemain`` called a bare
    ``sys.exit()`` while non-daemon threads were already running.

    Asserted here so it cannot quietly come back half-ported.
    """
    with pytest.raises(ImportError):
        importlib.import_module('bitmessagecurses')


@pytest.mark.slow
def test_the_curses_flag_exits_instead_of_hanging(tmp_path):
    """
    The worst part of the old behaviour, and the part a deletion has to be
    checked for: `-c` did not fail, it *hung*. Without pythondialog,
    ``check_curses()`` returned False and ``bitmessagemain`` called a bare
    ``sys.exit()`` while ``sqlThread`` and ``objectProcessorThread`` were
    already running with ``daemon = False``, so the interpreter waited on
    them forever. Measured at rc=137 after a 30 s SIGKILL.

    An unknown flag must now be rejected by getopt, promptly.
    """
    import os
    import subprocess
    import sys
    import time

    src = os.path.join(
        os.path.dirname(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__)))), 'src')
    started = time.monotonic()
    proc = subprocess.run(
        [sys.executable, 'bitmessagemain.py', '-c'], cwd=src,
        env=dict(os.environ, BITMESSAGE_HOME=str(tmp_path) + os.sep),
        capture_output=True, timeout=60, check=False)

    assert proc.returncode != 0
    assert time.monotonic() - started < 30, 'it is still hanging'
    assert b'Usage' in proc.stdout + proc.stderr
