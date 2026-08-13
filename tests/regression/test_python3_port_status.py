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
]


@pytest.mark.parametrize("module_name", IMPORTABLE_NOW)
def test_module_imports_cleanly(module_name):
    """These import today and must keep importing through the port."""
    assert importlib.import_module(module_name) is not None
