"""
Pytest configuration and shared fixtures for the PyBitmessage regression suite.

This suite is a *characterization / regression* harness written to guard the
Python 2 -> Python 3.14 modernization. It runs against the application source in
``src/`` without installing the package, so it works both before and after the
port lands.

Two tiers of tests live here:

* **Green now** -- exercise modules that already import and behave correctly
  under Python 3.14 + OpenSSL 3.x (crypto, addresses, serialization, ...).
  These must keep passing through the whole upgrade; a failure means a
  regression was introduced.

* **Known breakage** -- documented, *expected* failures caused by Python 3.12+
  stdlib removals (``configparser.SafeConfigParser``, ``distutils``,
  ``asyncore``). They are marked ``xfail(strict=False)`` so that, once the port
  fixes the underlying module, the test flips to ``XPASS`` and signals that the
  fix worked and the behavior is now locked in. See
  :func:`pytest_configure` for the marker.

Run with::

    pytest tests/ -v

or with coverage::

    pytest tests/ --cov=src --cov-report=term-missing
"""
import os
import sys
import tempfile

import pytest

# --- Sandbox the application data directory ----------------------------------
# Importing some application modules (``debug``, ``api`` -> ``helper_startup
# .loadConfig()``) creates or *migrates* keys.dat in the appdata folder as an
# import side effect. Point BITMESSAGE_HOME at a throwaway directory before
# anything imports them, so running the test suite can never touch a user's
# real ~/.config/PyBitmessage. ``setdefault`` keeps an explicit override.
os.environ.setdefault(
    "BITMESSAGE_HOME", tempfile.mkdtemp(prefix="pybitmessage-tests-"))

# --- Make the application source importable ---------------------------------
# The app lives in ``src/`` (``pybitmessage`` at the repo root is a symlink to
# it). We insert ``src`` on sys.path so ``import highlevelcrypto`` etc. resolve
# the same way the running daemon resolves them via ``pathmagic``.
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC_DIR = os.path.join(REPO_ROOT, "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

# --- Run the suite in daemon (headless) mode ---------------------------------
# state.enableGUI defaults to True; bitmessagemain clears it for -d/-t runs.
# Tests import application modules directly, so mirror daemon mode here.
# (Historically tr.translateText called os._exit(0) when PyQt4 was missing
# and enableGUI was left True -- which silently killed the whole pytest
# process with exit code 0 mid-run.)
import state  # noqa: E402  (needs SRC_DIR on sys.path first)

state.enableGUI = False


def pytest_configure(config):
    """Register the custom markers this suite uses."""
    config.addinivalue_line(
        "markers",
        "known_python3_breakage(reason): a currently-expected failure caused "
        "by a Python 3.12+ stdlib removal; should turn XPASS once the port "
        "fixes the module.",
    )
    config.addinivalue_line(
        "markers",
        "crypto: exercises the cryptographic stack (OpenSSL/pyelliptic).",
    )
    config.addinivalue_line(
        "markers",
        "network: exercises the networking / wire-protocol stack.",
    )
    config.addinivalue_line(
        "markers",
        "slow: starts a real daemon process; deselect with -m 'not slow'.",
    )
    config.addinivalue_line(
        "markers",
        "tor: needs a real tor daemon; opt in with PYBITMESSAGE_TEST_TOR=1.",
    )


def imports(module_name):
    """Return ``(ok, exc)`` for attempting to import *module_name*.

    Helper used by the port-status tracker so a broken import is captured as
    data instead of aborting collection.
    """
    try:
        __import__(module_name)
        return True, None
    except Exception as exc:  # noqa: BLE001 - we want every failure mode
        return False, exc


@pytest.fixture(scope="session")
def keypair():
    """A fresh Bitmessage secp256k1 keypair as ``(privkey, pubkey)`` bytes."""
    import highlevelcrypto

    return highlevelcrypto.random_keys()


@pytest.fixture(autouse=True)
def _reset_api_auth_failures():
    """
    Clear the API's per-source authentication-failure table between tests.

    Phase 6.9 replaced ``time.sleep(2)`` on the serve thread with a counter
    keyed by peer address. That counter is module-global and every test
    connects from 127.0.0.1, so without this a test that deliberately sends
    bad credentials leaves the next one throttled -- it gets 429 where it
    expected 401, and only in a full run, never in isolation. That is the
    same cross-test leakage shape that ``test_sql_thread_resilience``'s
    queue isolation exists to prevent; it is cheap enough to make
    impossible globally.
    """
    try:
        import api
    except ImportError:
        yield
        return
    api.reset_auth_failures()
    try:
        yield
    finally:
        api.reset_auth_failures()
