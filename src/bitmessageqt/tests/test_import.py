"""
Smoke tests: every ``bitmessageqt`` submodule imports.

This is the cheapest test in the suite and the one that catches the most
of the PyQt4 -> PyQt6 port's failure modes, because so many of them fire
at *import* time rather than when a widget is used:

* a class looked up in the wrong module (``QtGui.QDialog``) -- the class
  bodies reference these while the module is being executed,
* an unscoped enum (``QtCore.Qt.AlignLeft``) used as a default argument
  or class attribute,
* a Python-2 implicit relative import (``import widgets``), which is a
  hard ``ModuleNotFoundError`` in Python 3,
* a stdlib module removed in 3.12/3.13 (``cgi``, ``HTMLParser``).

It enumerates the package directory instead of naming modules, so a
module added later cannot quietly escape the check -- the old version of
this file listed ten of the twenty-three by hand.
"""

import ast
import os
import unittest

PACKAGE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def submodules():
    """Every ``.py`` in ``bitmessageqt`` except ``__init__`` and tests"""
    return sorted(
        name[:-3] for name in os.listdir(PACKAGE_DIR)
        if name.endswith('.py') and name != '__init__.py'
    )


class TestImports(unittest.TestCase):
    """Verify that every bitmessageqt module is importable"""

    def test_package_imports(self):
        """The bitmessageqt package itself imports"""
        import bitmessageqt
        self.assertTrue(hasattr(bitmessageqt, 'MyForm'))

    def test_every_submodule_imports(self):
        """No module in the package may be left unimportable"""
        broken = {}
        for name in submodules():
            try:
                __import__('bitmessageqt.%s' % name)
            except Exception as exc:  # pylint: disable=broad-except
                broken[name] = '%s: %s' % (type(exc).__name__, exc)
        self.assertEqual(broken, {}, '\n'.join(
            '%s -> %s' % item for item in sorted(broken.items())))

    def test_submodule_list_is_not_empty(self):
        """Guard the guard: an empty listing would pass vacuously"""
        self.assertGreater(len(submodules()), 15)

    def test_no_module_still_imports_pyqt4_or_pyqt5(self):
        """A leftover PyQt4/PyQt5 import is the port's headline defect.

        Read with ``ast`` rather than grepped: the ported modules
        legitimately *mention* PyQt4 in comments explaining what the old
        behaviour was, and a textual search would flag every one of them.
        Only real import statements count.
        """
        offenders = []
        for name in submodules() + ['__init__']:
            path = os.path.join(PACKAGE_DIR, '%s.py' % name)
            with open(path) as src:
                tree = ast.parse(src.read(), filename=path)
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    modules = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom):
                    modules = [node.module or '']
                else:
                    continue
                for module in modules:
                    if module.split('.')[0] in ('PyQt4', 'PyQt5'):
                        offenders.append(
                            '%s.py:%d: imports %s'
                            % (name, node.lineno, module))
        self.assertEqual(offenders, [], '\n'.join(offenders))
