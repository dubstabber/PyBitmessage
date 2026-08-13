"""
Icon loading after the Qt resource system was dropped (Contract 5).

PyQt6 ships no ``pyrcc``, so ``bitmessage_icons.qrc`` and its generated
``bitmessage_icons_rc.py`` were deleted and replaced by a ``QDir`` search
path: ``":/newPrefix/images/x.png"`` became ``"newPrefix:images/x.png"``.

This substitution is the port's quietest failure mode.  A ``QPixmap`` or
``QIcon`` built from a path that does not resolve is **not** an error --
it is silently null, and Qt renders nothing.  Every toolbar button, the
tray icon and the connection-status light would just be blank, with no
traceback anywhere.  So these tests assert the pixmaps are non-null, and
that the prefix is registered as an import side effect of ``widgets``
(which is what makes it exist before ``uic`` builds the first icon).
"""

import ast
import os
import re
import unittest

from defusedxml.ElementTree import parse as parse_xml

from PyQt6 import QtCore, QtGui  # pylint: disable=import-error

import paths
from bitmessageqt import widgets

from .main import get_test_app

PACKAGE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

#: Forms that no code loads. Contract 7 keeps bitmessageui.ui on disk as
#: a stale Qt Designer artifact: bitmessageui.py has been hand-evolved
#: far past it (promoted widgets the .ui does not declare), so it is
#: deliberately not regenerated from -- or loaded from -- this file.
UNLOADED_FORMS = ('bitmessageui.ui',)


def form_base_class(path):
    """The Qt class a .ui declares for its top-level widget"""
    root = parse_xml(path).getroot()
    return root.find('widget').get('class')


def form_slots(path):
    """Slot names a .ui wires up in Qt Designer's <connections>.

    These live on the real dialog class, not on the Qt base class, so a
    form carrying them cannot be loaded onto a bare base instance.
    """
    root = parse_xml(path).getroot()
    return sorted({
        connection.findtext('slot').split('(')[0]
        for connection in root.iter('connection')
        if connection.findtext('slot')
    })


def loaded_forms():
    """The .ui files some module actually passes to widgets.load()"""
    pattern = re.compile(r"""['"]([A-Za-z0-9_]+\.ui)['"]""")
    found = set()
    for name in os.listdir(PACKAGE_DIR):
        if not name.endswith('.py'):
            continue
        with open(os.path.join(PACKAGE_DIR, name)) as src:
            for line in src:
                if 'widgets.load(' in line or 'loadUi(' in line:
                    found.update(pattern.findall(line))
    return sorted(found)


def _docstring_ids(tree):
    """ids of the Constant nodes that are docstrings, not real values"""
    found = set()
    for node in ast.walk(tree):
        if not isinstance(node, (
                ast.Module, ast.ClassDef,
                ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        body = getattr(node, 'body', None)
        if (body and isinstance(body[0], ast.Expr)
                and isinstance(body[0].value, ast.Constant)
                and isinstance(body[0].value.value, str)):
            found.add(id(body[0].value))
    return found


def referenced_resources():
    """Every ``newPrefix:`` path the shipped code and forms actually use.

    Derived rather than listed: a hand-kept inventory silently stops
    covering whatever gets added after it was written, and the failure
    mode here (a null pixmap) is invisible.

    Docstrings are skipped -- widgets.py documents the scheme with an
    illustrative ``newPrefix:images/foo.png`` that is not a real file.
    Directory prefixes are skipped too: ``__init__.py`` composes the tray
    icon path as ``"newPrefix:images/" + iconFileName`` at runtime, so
    only the base is visible statically (see
    :meth:`TestResourcePrefix.test_runtime_composed_icon_base_resolves`).
    """
    pattern = re.compile(r'newPrefix:[A-Za-z0-9_./-]+')
    found = set()
    for name in os.listdir(PACKAGE_DIR):
        if not name.endswith('.py'):
            continue
        path = os.path.join(PACKAGE_DIR, name)
        with open(path) as src:
            tree = ast.parse(src.read(), filename=path)
        docstrings = _docstring_ids(tree)
        for node in ast.walk(tree):
            if (isinstance(node, ast.Constant)
                    and isinstance(node.value, str)
                    and id(node) not in docstrings):
                found.update(pattern.findall(node.value))
    for name in loaded_forms():
        with open(os.path.join(PACKAGE_DIR, name)) as src:
            found.update(pattern.findall(src.read()))
    return sorted(path for path in found if not path.endswith('/'))


#: Icons referenced from the .ui files and from __init__.py.
ICONS = (
    'can-icon-16px.png',
    'can-icon-24px.png',
    'can-icon-24px-green.png',
    'can-icon-24px-red.png',
    'can-icon-24px-yellow.png',
    'redicon.png',
    'yellowicon.png',
    'greenicon.png',
    'addressbook.png',
    'blacklist.png',
    'identities.png',
    'inbox.png',
    'networkstatus.png',
    'subscriptions.png',
    'send.png',
)


class TestResourcePrefix(unittest.TestCase):
    """The newPrefix: search path"""

    @classmethod
    def setUpClass(cls):
        cls.app = get_test_app()

    def test_prefix_is_registered_on_import(self):
        """Importing widgets must be enough -- uic runs before any call"""
        self.assertIn(
            paths.codePath(),
            QtCore.QDir.searchPaths(widgets.RESOURCE_PREFIX))

    def test_prefix_name_is_newprefix(self):
        """The .ui files hardcode this spelling"""
        self.assertEqual(widgets.RESOURCE_PREFIX, 'newPrefix')

    def test_qfile_resolves_through_the_prefix(self):
        """QFile honours search paths, which is what uic relies on"""
        self.assertTrue(
            QtCore.QFile('newPrefix:images/can-icon-24px.png').exists())

    def test_every_icon_loads_as_a_pixmap(self):
        """A missing icon yields a null QPixmap, not an exception"""
        broken = [
            name for name in ICONS
            if QtGui.QPixmap('newPrefix:images/%s' % name).isNull()
        ]
        self.assertEqual(broken, [])

    def test_every_icon_loads_as_an_icon(self):
        """QIcon has its own loader; check it resolves the prefix too"""
        broken = [
            name for name in ICONS
            if QtGui.QIcon('newPrefix:images/%s' % name).isNull()
        ]
        self.assertEqual(broken, [])

    def test_icons_exist_on_disk(self):
        """Guard the guard: prove the names are real files"""
        images = os.path.join(paths.codePath(), 'images')
        missing = [
            name for name in ICONS
            if not os.path.isfile(os.path.join(images, name))
        ]
        self.assertEqual(missing, [])

    def test_every_referenced_resource_resolves(self):
        """The self-maintaining version of the icon check.

        Scans the .py files and the loaded forms for newPrefix: paths
        instead of trusting the list above, so an icon added later is
        covered without anyone remembering to update this file.
        """
        referenced = referenced_resources()
        self.assertGreater(len(referenced), len(ICONS) // 2, referenced)
        broken = [
            path for path in referenced
            if QtGui.QPixmap(path).isNull()
        ]
        self.assertEqual(broken, [], '\n'.join(broken))

    def test_runtime_composed_tray_icons_resolve(self):
        """__init__.py builds the tray icon path by concatenation.

        ``calcTrayIcon`` does ``QPixmap("newPrefix:images/" +
        iconFileName)``, which no static scan can follow. The names come
        from ``setTrayIconFile("can-icon-24px-%s.png" % color)`` with
        ``color`` restricted to red/yellow/green at __init__.py:1773,
        plus the literal red used at startup. A null pixmap here is an
        invisible tray icon -- and it is drawn on, so it would also make
        the unread-count badge vanish.
        """
        names = ['can-icon-24px-%s.png' % color
                 for color in ('red', 'yellow', 'green')]
        broken = [
            name for name in names
            if QtGui.QPixmap('newPrefix:images/' + name).isNull()
        ]
        self.assertEqual(broken, [], '\n'.join(broken))

    def test_unresolvable_path_is_null(self):
        """The negative control -- otherwise the checks above are vacuous"""
        self.assertTrue(
            QtGui.QPixmap('newPrefix:images/no-such-icon.png').isNull())

    def test_old_qrc_syntax_no_longer_resolves(self):
        """`:/newPrefix/...` must be gone from code and .ui alike.

        It cannot work without the compiled resource module, so any
        leftover would be a silently blank icon.
        """
        self.assertTrue(
            QtGui.QPixmap(':/newPrefix/images/can-icon-24px.png').isNull())

    def test_no_loaded_file_still_uses_the_qrc_syntax(self):
        """Catch the leftovers by inspection, since Qt will not complain.

        Scoped to files that are actually executed or loaded: the
        unloaded designer artifact still carries the old resource
        attributes and is allowed to (see UNLOADED_FORMS).

        Python is read with ``ast`` and only *string literals* starting
        with ``:/`` count -- widgets.py's docstring explains the old
        resource syntax at length, and a textual search would flag the
        very module that replaced it.
        """
        offenders = []
        for name in sorted(os.listdir(PACKAGE_DIR)):
            if not name.endswith('.py'):
                continue
            path = os.path.join(PACKAGE_DIR, name)
            with open(path) as src:
                tree = ast.parse(src.read(), filename=path)
            for node in ast.walk(tree):
                if (isinstance(node, ast.Constant)
                        and isinstance(node.value, str)
                        and node.value.startswith(':/')):
                    offenders.append(
                        '%s:%d: %r' % (name, node.lineno, node.value))
                elif isinstance(node, (ast.Import, ast.ImportFrom)):
                    imported = (
                        [alias.name for alias in node.names]
                        if isinstance(node, ast.Import)
                        else [node.module or ''])
                    for module in imported:
                        if 'bitmessage_icons' in module:
                            offenders.append(
                                '%s:%d: imports %s'
                                % (name, node.lineno, module))

        for name in loaded_forms():
            with open(os.path.join(PACKAGE_DIR, name)) as src:
                for lineno, line in enumerate(src, 1):
                    if ':/newPrefix' in line or 'bitmessage_icons' in line:
                        offenders.append(
                            '%s:%d: %s' % (name, lineno, line.strip()))

        self.assertEqual(offenders, [], '\n'.join(offenders))

    def test_the_generated_resource_module_is_gone(self):
        """Contract 5 deleted the .qrc and its 1681-line generated module"""
        for name in ('bitmessage_icons.qrc', 'bitmessage_icons_rc.py'):
            self.assertFalse(
                os.path.exists(os.path.join(PACKAGE_DIR, name)),
                '%s should have been deleted' % name)

    def test_unloaded_forms_really_are_unloaded(self):
        """Guard the exemption above: if it gets loaded, test it"""
        for name in UNLOADED_FORMS:
            self.assertNotIn(name, loaded_forms())


class TestFormLoading(unittest.TestCase):
    """widgets.load()/resource_path() find the .ui files"""

    @classmethod
    def setUpClass(cls):
        cls.app = get_test_app()

    def test_resource_path_finds_a_form(self):
        """resource_path() searches ui/ then bitmessageqt/"""
        found = widgets.resource_path('about.ui')
        self.assertIsNotNone(found)
        self.assertTrue(os.path.isfile(found))

    def test_every_loaded_form_loads_under_qt6_uic(self):
        """Qt6's uic rejects some Qt4 XML (stale qrc refs, 'margin', ...).

        Each form is loaded onto an instance of the base class it
        declares; PyQt6's uic checks that and refuses a mismatch, where
        PyQt4 did not.
        """
        from PyQt6 import QtWidgets, uic  # pylint: disable=import-error

        forms = loaded_forms()
        self.assertGreater(len(forms), 5)

        broken = {}
        for name in forms:
            path = os.path.join(PACKAGE_DIR, name)
            try:
                host = getattr(QtWidgets, form_base_class(path))()
                # Designer-declared slots belong to the real dialog
                # class. Stub exactly the names the form asks for -- a
                # widget attribute that genuinely fails to materialise
                # still raises.
                for slot in form_slots(path):
                    setattr(host, slot, lambda *args: None)
                uic.loadUi(path, host)
            except Exception as exc:  # pylint: disable=broad-except
                broken[name] = '%s: %s' % (type(exc).__name__, exc)
        self.assertEqual(broken, {}, '\n'.join(
            '%s -> %s' % item for item in sorted(broken.items())))

    def test_every_loaded_form_is_on_disk(self):
        """A widgets.load() naming a missing form is a None path to uic"""
        for name in loaded_forms():
            self.assertIsNotNone(
                widgets.resource_path(name), '%s not found' % name)
