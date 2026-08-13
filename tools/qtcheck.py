#!/usr/bin/env python3
"""
Import (and optionally instantiate) ``bitmessageqt`` submodules without
running the package ``__init__.py``.

``import bitmessageqt.foldertree`` normally executes the 4300-line package
``__init__.py`` first, so during the PyQt4->PyQt6 port no submodule can be
imported until the main window lands.  This stubs the package with an
empty module that still carries ``__path__``, so submodules import for
real -- their own code, their own dependencies -- while ``__init__.py``
stays out of the way.

Usage::

    QT_QPA_PLATFORM=offscreen uv run python tools/qtcheck.py foldertree utils
    QT_QPA_PLATFORM=offscreen uv run python tools/qtcheck.py --all
    QT_QPA_PLATFORM=offscreen uv run python tools/qtcheck.py --real-init

``--real-init`` drops the stub, which is the integration-level check.
Exit status is non-zero if anything failed.
"""

import argparse
import importlib
import os
import sys
import traceback
import types

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(REPO, 'src')
PKG_DIR = os.path.join(SRC, 'bitmessageqt')


def stub_package():
    """Put an empty ``bitmessageqt`` package in sys.modules"""
    pkg = types.ModuleType('bitmessageqt')
    pkg.__path__ = [PKG_DIR]
    pkg.__package__ = 'bitmessageqt'
    sys.modules['bitmessageqt'] = pkg
    return pkg


def submodules():
    """Every .py in the package except __init__ and the tests subpackage"""
    return sorted(
        name[:-3] for name in os.listdir(PKG_DIR)
        if name.endswith('.py') and name != '__init__.py'
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('modules', nargs='*')
    parser.add_argument('--all', action='store_true')
    parser.add_argument(
        '--real-init', action='store_true',
        help='do not stub __init__.py (integration check)')
    args = parser.parse_args()

    sys.path.insert(0, SRC)
    os.chdir(SRC)  # pathmagic does this; relative resources resolve here

    from PyQt6 import QtWidgets  # pylint: disable=import-error
    QtWidgets.QApplication(sys.argv[:1])

    if not args.real_init:
        stub_package()

    names = args.modules or (submodules() if args.all else [])
    if not names:
        parser.error('name some modules, or pass --all')

    failed = []
    for name in names:
        target = name if name.startswith('bitmessageqt') else 'bitmessageqt.' + name
        try:
            importlib.import_module(target)
        except Exception:  # pylint: disable=broad-except
            failed.append(name)
            print('FAIL %s' % target)
            traceback.print_exc()
        else:
            print('OK   %s' % target)

    print('\n%d/%d imported' % (len(names) - len(failed), len(names)))
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
