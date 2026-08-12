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

Root causes captured:

* ``SafeConfigParser`` -- removed in Python 3.12. ``bmconfigparser`` subclasses
  it; the fix is a one-line change to ``configparser.ConfigParser`` (an alias
  for the same class since 3.2). This single fix should unblock ~11 modules.
* ``distutils`` -- removed in Python 3.12. Replace ``distutils.version`` with
  ``packaging.version``.

Run ``pytest tests/regression/test_python3_port_status.py -v`` to see the
current state of the migration at a glance.
"""
import importlib

import pytest

# Modules confirmed importable on Python 3.14 (2026-08).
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
]

# Modules that fail to import today, with the root cause of each.
BROKEN_NOW = [
    # cause: configparser.SafeConfigParser removed in Python 3.12
    ("bmconfigparser", "SafeConfigParser"),
    ("protocol", "SafeConfigParser"),
    ("helper_msgcoding", "SafeConfigParser"),
    ("proofofwork", "SafeConfigParser"),
    ("inventory", "SafeConfigParser"),
    ("l10n", "SafeConfigParser"),
    ("api", "SafeConfigParser"),
    ("network.bmproto", "SafeConfigParser"),
    ("network.connectionpool", "SafeConfigParser"),
    ("network.tcp", "SafeConfigParser"),
    ("network.proxy", "SafeConfigParser"),
    ("network.socks5", "SafeConfigParser"),
    ("network.socks4a", "SafeConfigParser"),
    # cause: distutils removed in Python 3.12
    ("helper_bitcoin", "distutils"),
    ("debug", "distutils"),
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
