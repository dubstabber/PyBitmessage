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
"""

import os
import subprocess
import sys
import textwrap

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
    """PyQt4/pyopencl absence is not a failure (headless daemon)"""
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
