"""
Dependency-checking behavior: ``src/depends.py`` guidance and the
``checkdeps.py`` helper's exit status.

Phase 3 made msgpack a hard dependency and moved ``check_msgpack`` onto the
mandatory boot path, which exposed two ways of failing to report a missing
dependency usefully:

* ``try_import``'s install hint indexed ``PACKAGE_MANAGER[dist]`` and
  ``PACKAGES[module][dist]`` unguarded. ``detectOS()`` returns ``None`` for
  any distro outside its small catalogue (the dev host included) and
  ``'Windows'`` appears in no package table, so the hint raised ``KeyError``
  and the boot check reported "failed unexpectedly" with a traceback
  instead of telling the user what to install.
* ``checkdeps.py`` printed "All the dependencies satisfied" and exited 0
  whenever the OS was not in ``PACKAGE_MANAGER`` -- directly after listing
  missing *mandatory* dependencies. CI runs this script as a gate.

The GUI port (PyQt4 -> PyQt6) added a third: ``check_pyqt`` probed
``PyQt4.QtCore`` and gated on PyQt 4.8 / Qt 4.7, so on a correctly
installed PyQt6 system ``bitmessagemain.py`` refused to start the GUI.
The tests at the bottom pin the new probe *and* the headless invariant it
must not break -- ``import depends`` and the mandatory dependency check
have to stay Qt-free, because they run on the daemon's boot path.
"""

import os
import subprocess
import sys
import textwrap
import types

import pytest

import depends


REPO_ROOT = os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


# --------------------------------------------------------------------------- #
# depends.try_import                                                           #
# --------------------------------------------------------------------------- #
@pytest.fixture
def missing_module(monkeypatch):
    """Make one import fail, leaving the rest of the machinery intact"""
    real_import_module = depends.import_module

    def fake_import_module(name, *args, **kwargs):
        if name == 'definitely_not_installed':
            raise ImportError('simulated')
        return real_import_module(name, *args, **kwargs)

    monkeypatch.setattr(depends, 'import_module', fake_import_module)


def test_try_import_uncatalogued_os_gives_generic_hint(
        missing_module, monkeypatch, caplog):
    """detectOS() -> None must not turn the hint into a KeyError"""
    monkeypatch.setattr(depends, 'detectOS', lambda: None)
    assert depends.try_import(
        'definitely_not_installed', 'needed for tests') is None
    assert 'pip install definitely_not_installed' in caplog.text


def test_try_import_windows_gives_generic_hint(
        missing_module, monkeypatch, caplog):
    """'Windows' is in no package table either"""
    monkeypatch.setattr(depends, 'detectOS', lambda: 'Windows')
    assert depends.try_import(
        'definitely_not_installed', 'needed for tests') is None
    assert 'pip install definitely_not_installed' in caplog.text


def test_try_import_known_distro_gives_package_manager_hint(
        monkeypatch, caplog):
    """A catalogued distro still gets the exact install command"""
    real_import_module = depends.import_module

    def fake_import_module(name, *args, **kwargs):
        if name == 'msgpack':
            raise ImportError('simulated')
        return real_import_module(name, *args, **kwargs)

    monkeypatch.setattr(depends, 'import_module', fake_import_module)
    monkeypatch.setattr(depends, 'detectOS', lambda: 'Fedora')
    assert depends.try_import('msgpack', 'required') is None
    assert 'dnf install python3-msgpack' in caplog.text


def test_check_msgpack_reports_failure(missing_module, monkeypatch):
    """A missing msgpack must fail the check, not raise"""
    monkeypatch.setattr(depends, 'detectOS', lambda: None)
    real_import_module = depends.import_module

    def fake_import_module(name, *args, **kwargs):
        if name == 'msgpack':
            raise ImportError('simulated')
        return real_import_module(name, *args, **kwargs)

    monkeypatch.setattr(depends, 'import_module', fake_import_module)
    assert depends.check_msgpack() is False


def test_python_version_floor_matches_pyproject():
    """The runtime gate and requires-python must not drift apart"""
    tomllib = pytest.importorskip('tomllib')
    with open(os.path.join(REPO_ROOT, 'pyproject.toml'), 'rb') as src:
        requires_python = tomllib.load(src)['project']['requires-python']
    assert requires_python == '>=3.10'
    with open(depends.__file__) as src:
        source = src.read()
    # the early sys.exit gate, before any modern syntax can be reached
    assert '0x30A0000' in source


# --------------------------------------------------------------------------- #
# checkdeps.py exit status                                                     #
# --------------------------------------------------------------------------- #
def _run_checkdeps(tmp_path, hide=()):
    """Run checkdeps.py in a subprocess with some imports forced to fail.

    setuptools is always hidden so the C++ compile probe short-circuits --
    these tests are about reporting, not about the toolchain (and the real
    compile takes seconds).
    """
    stub_dir = tmp_path / 'stubs'
    stub_dir.mkdir()
    for name in set(hide) | {'setuptools'}:
        (stub_dir / ('%s.py' % name)).write_text(
            'raise ImportError("hidden by test")\n')
    env = dict(os.environ)
    env['PYTHONPATH'] = str(stub_dir)
    # run from elsewhere: the script must not depend on the cwd
    return subprocess.run(  # nosec B603
        [sys.executable, os.path.join(REPO_ROOT, 'checkdeps.py')],
        cwd=str(tmp_path), env=env, capture_output=True, text=True)


def test_checkdeps_exits_nonzero_on_missing_mandatory(tmp_path):
    """Uncatalogued OS + missing mandatory dep must still fail loudly"""
    result = _run_checkdeps(tmp_path, hide=['msgpack'])
    assert 'Missing mandatory dependencies: msgpack' in result.stdout
    assert 'All the mandatory dependencies satisfied' not in result.stdout
    assert result.returncode == 1


def test_checkdeps_passes_when_only_optional_missing(tmp_path):
    """PyQt6/pyopencl absence is not a failure (headless daemon)"""
    result = _run_checkdeps(tmp_path)
    assert 'All the mandatory dependencies satisfied' in result.stdout
    assert result.returncode == 0


def test_checkdeps_reports_skipped_compiler_check(tmp_path):
    """Without setuptools the probe cannot run - say so, don't fake a pass"""
    result = _run_checkdeps(tmp_path)
    assert 'Skipped the C++ compiler check' in result.stdout


def test_checkdeps_does_not_litter_the_working_directory(tmp_path):
    """The compile probe used to drop build/ wherever it was invoked"""
    before = set(os.listdir(tmp_path))
    subprocess.run(  # nosec B603
        [sys.executable, os.path.join(REPO_ROOT, 'checkdeps.py')],
        cwd=str(tmp_path), capture_output=True, text=True)
    assert set(os.listdir(tmp_path)) - before == set()


def test_extras_are_read_from_pyproject(tmp_path):
    """checkdeps must not import the (now minimal) setup.py for extras"""
    script = textwrap.dedent("""
        import sys
        sys.path.insert(0, %r)
        import checkdeps
        assert 'json' in checkdeps.EXTRAS_REQUIRE, checkdeps.EXTRAS_REQUIRE
        assert 'prctl' not in checkdeps.EXTRAS_REQUIRE
        print('ok')
    """ % REPO_ROOT)
    result = subprocess.run(  # nosec B603
        [sys.executable, '-c', script],
        cwd=str(tmp_path), capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert 'ok' in result.stdout


# --------------------------------------------------------------------------- #
# The package table                                                            #
# --------------------------------------------------------------------------- #
def test_packages_table_covers_every_catalogued_distro():
    """checkdeps.prereqToPackages() indexes PACKAGES[mod][distro] unguarded.

    A distro listed in PACKAGE_MANAGER but absent from a PACKAGES entry
    turns the "here is how to install it" summary into a KeyError.
    """
    for module, entry in depends.PACKAGES.items():
        missing = set(depends.PACKAGE_MANAGER) - set(entry)
        assert not missing, '%s has no package name for %s' % (
            module, ', '.join(sorted(missing)))


def test_packages_table_names_pyqt6_not_pyqt4():
    """try_import() looks the hint up by the *module* name it imported.

    ``try_import('PyQt6.QtCore')`` reduces to ``PyQt6``, so a table still
    keyed on ``PyQt4`` silently loses the install hint entirely.
    """
    assert 'PyQt4' not in depends.PACKAGES
    assert depends.PACKAGES['PyQt6']['optional'] is True


# --------------------------------------------------------------------------- #
# depends.check_pyqt (GUI only -- must stay off the daemon's boot path)        #
# --------------------------------------------------------------------------- #
def test_check_pyqt_accepts_the_installed_pyqt6():
    """bitmessagemain.py:145 refuses to start the GUI when this is False"""
    pytest.importorskip('PyQt6.QtCore', reason="the 'qt' extra is not installed")
    assert depends.check_pyqt() is True


def test_check_pyqt_reports_missing_pyqt6(monkeypatch, caplog):
    """A missing PyQt must fail the check and name PyQt6 in the advice"""
    real_import_module = depends.import_module

    def fake_import_module(name, *args, **kwargs):
        if name.startswith('PyQt'):
            raise ImportError('simulated')
        return real_import_module(name, *args, **kwargs)

    monkeypatch.setattr(depends, 'import_module', fake_import_module)
    monkeypatch.setattr(depends, 'detectOS', lambda: 'Fedora')
    assert depends.check_pyqt() is False
    assert 'PyQt6' in caplog.text
    assert 'PyQt4' not in caplog.text
    assert 'dnf install python3-pyqt6' in caplog.text


def _fake_qtcore(pyqt_version, qt_version):
    """A stand-in for PyQt6.QtCore reporting the given versions"""
    def as_str(hexversion):
        return '%d.%d.%d' % (
            hexversion >> 16, (hexversion >> 8) & 0xFF, hexversion & 0xFF)

    return types.SimpleNamespace(
        PYQT_VERSION=pyqt_version, PYQT_VERSION_STR=as_str(pyqt_version),
        QT_VERSION=qt_version, QT_VERSION_STR=as_str(qt_version))


def _patch_qtcore(monkeypatch, qtcore):
    monkeypatch.setattr(
        depends, 'try_import', lambda module, log_extra=False: qtcore)


def test_check_pyqt_rejects_a_qt_below_the_floor(monkeypatch, caplog):
    """The floor is PyQt6 >= 6.6, matching the 'qt' extra in pyproject"""
    _patch_qtcore(monkeypatch, _fake_qtcore(0x60200, 0x60200))
    assert depends.check_pyqt() is False
    assert 'too old' in caplog.text


# The two floors are checked independently, so a fixture below *both* of
# them cannot tell them apart: delete either check and such a test stays
# green. These pin one floor each. The low-binding/new-Qt combination is
# a real shipping configuration -- a distro that updates Qt ahead of the
# Python bindings -- and bitmessagemain.py:145 uses this answer to decide
# whether to refuse to start the GUI.
def test_check_pyqt_rejects_an_old_binding_against_a_new_qt(
        monkeypatch, caplog):
    """PyQt 6.2 bound against Qt 6.8: the PyQt floor alone must reject"""
    _patch_qtcore(monkeypatch, _fake_qtcore(0x60200, 0x60800))
    assert depends.check_pyqt() is False
    assert 'This version of PyQt is too old' in caplog.text
    assert 'This version of Qt is too old' not in caplog.text


def test_check_pyqt_rejects_an_old_qt_under_a_new_binding(
        monkeypatch, caplog):
    """PyQt 6.8 against Qt 6.2: the Qt floor alone must reject"""
    _patch_qtcore(monkeypatch, _fake_qtcore(0x60800, 0x60200))
    assert depends.check_pyqt() is False
    assert 'This version of Qt is too old' in caplog.text
    assert 'This version of PyQt is too old' not in caplog.text


def test_check_pyqt_accepts_exactly_the_floor(monkeypatch):
    """6.6.0/6.6.0 is supported: the comparison must be <, not <="""
    _patch_qtcore(monkeypatch, _fake_qtcore(0x60600, 0x60600))
    assert depends.check_pyqt() is True


def test_qt_floor_matches_pyproject():
    """The probe's floor and the 'qt' extra must not drift apart"""
    tomllib = pytest.importorskip('tomllib')
    with open(os.path.join(REPO_ROOT, 'pyproject.toml'), 'rb') as src:
        qt_extra = tomllib.load(src)['project']['optional-dependencies']['qt']
    assert any('PyQt6>=6.6' in spec for spec in qt_extra), qt_extra
    with open(depends.__file__) as src:
        assert '0x60600' in src.read()


# --------------------------------------------------------------------------- #
# Headless-first: the boot path must not need Qt                               #
# --------------------------------------------------------------------------- #
def test_importing_depends_does_not_import_qt(tmp_path):
    """depends is imported at bitmessagemain.py:25, before any UI choice"""
    script = textwrap.dedent("""
        import sys
        sys.path.insert(0, %r)
        import depends
        assert not [m for m in sys.modules if m.startswith('PyQt')], [
            m for m in sys.modules if m.startswith('PyQt')]
        print('ok')
    """ % os.path.join(REPO_ROOT, 'src'))
    result = subprocess.run(  # nosec B603
        [sys.executable, '-c', script],
        cwd=str(tmp_path), capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
    assert 'ok' in result.stdout


def test_mandatory_dependency_check_never_probes_qt(monkeypatch):
    """check_dependencies(optional=False) is what the daemon runs.

    A headless node with no Qt at all has to boot, so check_pyqt must
    only run when the caller explicitly asks for the optional checks.
    """
    called = []
    monkeypatch.setattr(
        depends, 'check_pyqt', lambda: called.append('pyqt') or True)
    depends.check_dependencies()
    assert called == []
    depends.check_dependencies(optional=True)
    # check_curses was the other optional probe; Phase 6.11 removed the
    # curses UI, so PyQt is the only optional dependency left.
    assert called == ['pyqt']
