"""bitmessageqt tests

Two tiers live side by side here, split by what they need to run:

* **Offscreen widget tier** -- the ``test_*.py`` modules.  They build real
  widgets under ``QT_QPA_PLATFORM=offscreen`` and need no daemon, no
  database and no network, so ``pytest src/bitmessageqt/tests/`` runs
  them (see ``conftest.py``).
* **Live-backend tier** -- ``addressbook.py``, ``settings.py``,
  ``support.py`` and ``main.py``.  They drive the real main window
  against running daemon threads, so only ``bitmessagemain.py -t`` can
  run them.  pytest does not collect them: their names do not match
  ``test_*.py``.

``src/tests/core.py`` loads *both* tiers through
``unittest.TestLoader.loadTestsFromModule(bitmessageqt.tests)``, which
honours the ``load_tests`` protocol below.  The submodules are imported
there rather than at package level on purpose: ``core.py`` wraps ``import
bitmessageqt.tests`` in ``except ImportError``, so an eager import here
turns one unimportable test module into *silently zero* Qt tests in the
``-t`` run.  Importing inside ``load_tests``, and turning a failure into
a failing test case, makes it visible instead.
"""

import importlib
import traceback
import unittest

#: Modules holding test cases, in the order ``-t`` should run them:
#: cheap and self-contained first, live-backend last.
TEST_MODULES = (
    'test_import',
    'test_translate',
    'test_resources',
    'test_widgets',
    'test_foldertree',
    'test_uisignaler',
    'test_startup',
    'test_networkstatus',
    'test_excepthook_guard',
    'main',
    'addressbook',
    'settings',
    'support',
)


def _failed_import(name, exc):
    """A test case that reports *name* failing to import, and why"""
    message = 'Failed to import %s.%s:\n%s' % (
        __name__, name, ''.join(traceback.format_exception(exc)))

    class FailedImport(unittest.TestCase):
        """Placeholder standing in for an unimportable test module"""

    def test_module_imports(self):
        """The module could not be imported"""
        self.fail(message)

    # name the method after the module so the report says which one
    setattr(FailedImport, 'test_%s_imports' % name, test_module_imports)
    return FailedImport


def load_tests(loader, standard_tests, pattern=None):
    """Collect both tiers (``unittest`` load_tests protocol).

    One broken module must not hide the rest, so each import is isolated
    and a failure is reported as a failing test rather than raised.
    """
    # pylint: disable=unused-argument
    suite = unittest.TestSuite()
    for name in TEST_MODULES:
        try:
            module = importlib.import_module('.' + name, __name__)
        except Exception as exc:  # pylint: disable=broad-except
            suite.addTests(
                loader.loadTestsFromTestCase(_failed_import(name, exc)))
        else:
            suite.addTests(loader.loadTestsFromModule(module))
    return suite
