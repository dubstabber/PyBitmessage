"""
Loading of Qt Designer forms, and the icon search path.

PyQt6 ships no ``pyrcc``, so the old ``bitmessage_icons.qrc`` ->
``bitmessage_icons_rc.py`` compile has no successor.  Instead of a
generated 1681-line module we register a Qt *search path* prefix here:
``newPrefix:images/foo.png`` resolves through ``QDir``, exactly like the
old ``:/newPrefix/images/foo.png`` resource path did, and works for
``QFile``, ``QPixmap`` and ``QIcon`` alike.

Registering it at import time is what makes it reliable: every dialog
that loads a ``.ui`` imports this module first, so the prefix exists
before ``uic`` constructs a single pixmap.
"""

import os.path

from PyQt6 import QtCore, uic  # pylint: disable=import-error

import paths

#: Prefix used by the ``.ui`` files and by icon lookups in code.
RESOURCE_PREFIX = 'newPrefix'


def register_resource_prefix():
    """Point ``newPrefix:`` at the directory holding ``images/``"""
    QtCore.QDir.addSearchPath(RESOURCE_PREFIX, paths.codePath())


def resource_path(resFile):
    """Locate a form (or other resource) shipped next to the code"""
    baseDir = paths.codePath()
    for subDir in ["ui", "bitmessageqt"]:
        if (os.path.isdir(os.path.join(baseDir, subDir))
                and os.path.isfile(os.path.join(baseDir, subDir, resFile))):
            return os.path.join(baseDir, subDir, resFile)


def load(resFile, widget):
    """Load a Qt Designer form onto an existing widget"""
    uic.loadUi(resource_path(resFile), widget)


register_resource_prefix()
