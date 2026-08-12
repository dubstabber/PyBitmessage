"""
Living Python-3.14 port-status tracker.

This is the map of the upgrade, expressed as tests:

* **IMPORTABLE_NOW** -- modules that already import under Python 3.14. Each is a
  green assertion; if a change breaks one, the port regressed.

* **BROKEN_NOW** -- modules that currently fail to import because of a
  Python 3.12+ stdlib removal, each tagged with its root cause. They are
  ``xfail(strict=False)``: as the port fixes the underlying cause, the matching
  test flips to ``XPASS``, giving the maintainer a precise, automatically
  updating progress bar of the migration.

Root causes captured (fixed in Phase 0, 2026-08):

* ``SafeConfigParser`` -- removed in Python 3.12. ``bmconfigparser`` subclassed
  it; fixed with a one-line change to ``configparser.ConfigParser`` (an alias
  for the same class since 3.2). Unblocked ~13 modules.
* ``distutils`` -- removed in Python 3.12. ``helper_startup`` now uses a plain
  tuple comparison instead of ``distutils.version.StrictVersion``.

Still broken:

* ``asyncore``/``smtpd`` -- removed in Python 3.12/3.14. Blocks only
  ``class_smtpServer`` (config-gated, never imported at boot); Phase 3/4
  decides between an ``aiosmtpd`` port and removal.

Run ``pytest tests/regression/test_python3_port_status.py -v`` to see the
current state of the migration at a glance.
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

# Modules that fail to import today, with the root cause of each.
BROKEN_NOW = [
    # cause: stdlib asyncore (removed 3.12) and smtpd (removed 3.12) --
    # optional feature, config-gated behind `smtpd` in bitmessagemain
    ("class_smtpServer", "asyncore/smtpd"),
]


@pytest.mark.parametrize("module_name", IMPORTABLE_NOW)
def test_module_imports_cleanly(module_name):
    """These import today and must keep importing through the port."""
    assert importlib.import_module(module_name) is not None


@pytest.mark.xfail(
    strict=False, reason="module blocked by a removed Python 3.12+ stdlib module"
)
@pytest.mark.parametrize(
    "module_name, cause",
    BROKEN_NOW,
    ids=[f"{m}[{c}]" for m, c in BROKEN_NOW],
)
def test_broken_module_import_tracked(module_name, cause):
    """
    XFAIL today; flips to XPASS once the port fixes *cause*.

    An XPASS here is good news: it means the module now imports. When you see
    one, delete its entry from ``BROKEN_NOW`` and (if appropriate) add it to
    ``IMPORTABLE_NOW`` to convert it into a hard regression guard. The ``cause``
    is carried in each parametrized test id (e.g. ``[bmconfigparser[...]]``).
    """
    importlib.import_module(module_name)
