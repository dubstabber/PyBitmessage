"""
Phase 6.3 -- ``bitmessagemain.py -t`` must not be able to destroy a real
profile.

``src/tests/common.py:cleanup()`` ``os.remove``s ``keys.dat``,
``debug.log``, ``messages.dat``, ``knownnodes.dat``, ``.api_started`` and
``unittest.lock`` from ``state.appdata``, and ``bitmessagemain.py`` called
it **unconditionally** at the end of every ``-t`` run. ``state.enableGUI =
True`` is set just above it specifically so ``doCleanShutdown()`` does not
``os._exit(0)`` first -- the code is arranged so the deletion always
happens.

Since ``-t`` honours ``BITMESSAGE_HOME`` and had no sandbox of its own, the
smoke-test command that ``PLAN.md`` itself documented ran a destructive
suite against whatever profile was live. Bitmessage private keys exist
nowhere else: ``bmconfigparser.save()`` deletes its own ``.bak`` on success,
so after any clean shutdown there is no sibling copy either. ``3a8abef``
fixed the ``knownnodes.dat`` half of this; ``keys.dat`` and ``messages.dat``
were still going.

Two independent guards, because either one alone is a single edit away from
regressing:

* ``-t`` with no ``BITMESSAGE_HOME`` set redirects to a fresh temporary
  directory before anything resolves ``state.appdata``.
* ``cleanup()`` refuses to delete from the resolved default appdata folder
  no matter who calls it.

The tests below never touch the real profile: they point ``HOME`` at a
throwaway directory and clear ``XDG_CONFIG_HOME``, so
``paths.lookupAppdataFolder()`` resolves its genuine default path *inside*
the sandbox. That exercises the real resolution logic rather than mocking
it -- which matters, because the whole bug is about which directory gets
resolved.
"""
import os
import shutil
import subprocess
import sys

import pytest

import paths
from tests import common

SENTINEL = (
    '[bitmessagesettings]\n'
    'privsigningkey = 5JXBNPZQrLWyBpVEUwmSpcZFwWvIkT6xNoMLLPRQpxUyLPqNVsN\n'
)

SRC = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))), 'src')


class FakeHome(str):
    """
    The default appdata folder (with its trailing separator, as
    ``lookupAppdataFolder`` returns it), carrying the ``HOME`` it belongs to.

    It is a ``str`` so it can be passed straight to ``cleanup(home=...)``,
    and it carries ``.home`` because deriving that by ``dirname``-ing the
    appdata path is exactly the off-by-one that made the first version of
    the end-to-end test below pass without ever putting the sentinel at
    risk. A subprocess test that silently points at the wrong directory
    proves nothing, so the value is computed once, here, and not re-derived.
    """
    home = None


@pytest.fixture
def fake_home(tmp_path, monkeypatch):
    """
    A HOME whose default appdata folder is real as far as paths.py is
    concerned, but disposable as far as the developer running this is.
    """
    home = tmp_path / 'home'
    (home / '.config').mkdir(parents=True)
    monkeypatch.setenv('HOME', str(home))
    monkeypatch.delenv('XDG_CONFIG_HOME', raising=False)
    monkeypatch.delenv('BITMESSAGE_HOME', raising=False)
    appdata = home / '.config' / 'PyBitmessage'
    appdata.mkdir()
    result = FakeHome(str(appdata) + os.sep)
    result.home = str(home)
    return result


def child_env(fake):
    """The environment a real user running `-t` would have."""
    env = dict(os.environ, HOME=fake.home)
    env.pop('BITMESSAGE_HOME', None)
    env.pop('XDG_CONFIG_HOME', None)
    return env


def run_testmode(fake):
    """Run the documented smoke-test command exactly as PLAN.md gives it."""
    return subprocess.run(
        [sys.executable, 'bitmessagemain.py', '-t'],
        cwd=SRC, env=child_env(fake), capture_output=True,
        timeout=900, check=False)


def seed(appdata):
    """Put a recoverable-nowhere-else private key where -t would find it."""
    with open(os.path.join(appdata, 'keys.dat'), 'w') as handle:
        handle.write(SENTINEL)
    with open(os.path.join(appdata, 'messages.dat'), 'w') as handle:
        handle.write('not a real database, but it must survive')


def test_cleanup_refuses_to_delete_the_default_profile(fake_home):
    """
    The belt-and-braces guard: whatever asks, cleanup() will not remove
    files from the folder a normal install uses.
    """
    seed(fake_home)
    assert paths.lookupAppdataFolder() == fake_home

    common.cleanup(home=fake_home)

    with open(os.path.join(fake_home, 'keys.dat')) as handle:
        assert handle.read() == SENTINEL
    assert os.path.isfile(os.path.join(fake_home, 'messages.dat'))


def test_cleanup_still_works_on_an_unrelated_directory(tmp_path):
    """A directory that is neither the default profile nor the sandbox."""
    sandbox = str(tmp_path / 'sandbox') + os.sep
    os.makedirs(sandbox)
    seed(sandbox)

    common.cleanup(home=sandbox)

    assert not os.path.exists(os.path.join(sandbox, 'keys.dat'))
    assert not os.path.exists(os.path.join(sandbox, 'messages.dat'))


def test_cleanup_still_works_on_the_testmode_sandbox(tmp_path, monkeypatch):
    """
    The arrangement `-t` actually produces, which the first version of this
    file never tested -- and got wrong.

    `_sandbox_testmode()` exports BITMESSAGE_HOME, and
    `paths.lookupAppdataFolder()` returns that variable verbatim, so the
    sandbox looked *identical* to the default profile and the guard refused
    it. cleanup() was therefore a no-op in every real -t run: measured 3x
    "Refusing to clean up" per run, leaving keys.dat (with a generated
    privsigningkey and the API password) and messages.dat in /tmp forever,
    and silently breaking tests.core's `cleanup(files=('knownnodes.dat',))`
    setup so test_knownnodes_default asserted against a stale file.

    The old test passed only because its sandbox was a tmp_path distinct
    from the process's BITMESSAGE_HOME -- an arrangement -t never produces.
    """
    sandbox = str(tmp_path / 'minted') + os.sep
    os.makedirs(sandbox)
    seed(sandbox)
    monkeypatch.setenv('BITMESSAGE_HOME', sandbox)

    assert paths.lookupAppdataFolder() == sandbox, (
        'precondition: with BITMESSAGE_HOME set, the sandbox looks exactly '
        'like the default profile to lookupAppdataFolder -- which is why '
        'the first version of the guard refused it')
    assert paths.defaultAppdataFolder() != sandbox, (
        'defaultAppdataFolder must ignore BITMESSAGE_HOME')

    common.cleanup(home=sandbox)

    assert not os.path.exists(os.path.join(sandbox, 'keys.dat'))
    assert not os.path.exists(os.path.join(sandbox, 'messages.dat'))


def test_cleanup_is_unchanged_for_an_explicit_bitmessage_home(
        tmp_path, monkeypatch):
    """
    The guard is scoped to the platform-default profile, so pointing
    BITMESSAGE_HOME somewhere is exactly as destructive as it was before
    Phase 6 -- deliberately.

    The container depends on this: `Dockerfile:29` sets
    `BITMESSAGE_HOME=${HOME}` and `Dockerfile:42` runs `pybitmessage -t` to
    bake a config, removing everything except keys.dat afterwards, and
    `packages/docker/launcher.sh:13` then edits that file. Refusing there
    would have been a new behaviour, in a path this phase never tested.
    """
    profile = str(tmp_path / 'real') + os.sep
    os.makedirs(profile)
    seed(profile)
    monkeypatch.setenv('BITMESSAGE_HOME', profile)

    common.cleanup(home=profile)

    assert not os.path.exists(os.path.join(profile, 'keys.dat'))


def test_cleanup_defaults_to_state_appdata_and_is_still_guarded(
        fake_home, monkeypatch):
    """
    cleanup() with no argument reads state.appdata. If something has
    repointed that at the real profile, the guard must still hold.
    """
    import state
    seed(fake_home)
    monkeypatch.setattr(state, 'appdata', fake_home)

    common.cleanup()

    with open(os.path.join(fake_home, 'keys.dat')) as handle:
        assert handle.read() == SENTINEL


def test_cleanup_guard_ignores_a_trailing_separator_mismatch(fake_home):
    """
    lookupAppdataFolder() returns a trailing separator and callers do not
    always keep it. A guard that compares raw strings would be bypassed by
    the same directory spelled without its slash -- which is exactly the
    kind of near-miss that makes a safety check useless.
    """
    seed(fake_home)

    common.cleanup(home=fake_home.rstrip(os.sep))

    with open(os.path.join(fake_home, 'keys.dat')) as handle:
        assert handle.read() == SENTINEL


@pytest.mark.parametrize("argv,preset,redirects", [
    (['-t'], None, True),
    (['--test'], None, True),
    (['-d', '-t'], None, True),
    (['-t'], '/my/real/profile/', False),
    (['--test'], '/my/real/profile/', False),
    (['-f'], None, False),
    (['-d'], None, False),
    ([], None, False),
])
def test_redirect_fires_only_for_testmode_without_an_explicit_home(
        argv, preset, redirects, monkeypatch):
    """
    The trigger conditions, enumerated.

    An explicit BITMESSAGE_HOME must always win: pointing -t at a directory
    is how the sandboxed form in AGENTS.md works, and silently overriding it
    would break every existing invocation. And a normal -f/-d start must
    never be redirected -- that would move the user's whole profile.
    """
    import bitmessagemain

    monkeypatch.setattr(sys, 'argv', ['bitmessagemain.py'] + argv)
    if preset is None:
        monkeypatch.delenv('BITMESSAGE_HOME', raising=False)
    else:
        monkeypatch.setenv('BITMESSAGE_HOME', preset)

    bitmessagemain._sandbox_testmode()

    result = os.environ.get('BITMESSAGE_HOME')
    if redirects:
        assert result and 'pybitmessage-testmode-' in result
        assert result.endswith(os.sep), 'paths.py expects a trailing separator'
        assert os.path.isdir(result)
        # It mkdtemp()s and nothing ever removes it; without this the test
        # itself leaks a directory per parametrisation, measured at +3 per
        # pytest run. The daemon's own leak is recorded in the backlog.
        shutil.rmtree(result, ignore_errors=True)
    else:
        assert result == preset


@pytest.mark.slow
def test_testmode_redirects_away_from_the_default_profile(fake_home):
    """
    End to end, and the reason this item exists: run the actual documented
    command with BITMESSAGE_HOME unset and assert the sentinel private key
    is still there, byte for byte, afterwards.
    """
    seed(fake_home)
    proc = run_testmode(fake_home)

    with open(os.path.join(fake_home, 'keys.dat')) as handle:
        assert handle.read() == SENTINEL, (
            '-t destroyed the private key in the default profile.\n'
            'stdout:\n%s\nstderr:\n%s'
            % (proc.stdout.decode(errors='replace'),
               proc.stderr.decode(errors='replace')))
    assert os.path.isfile(os.path.join(fake_home, 'messages.dat'))

    # ...and it must say where it went, or the run is undebuggable.
    output = (proc.stdout + proc.stderr).decode(errors='replace')
    assert 'BITMESSAGE_HOME' in output or 'sandbox' in output.lower(), output


@pytest.mark.slow
def test_testmode_does_not_enable_the_api_on_the_default_profile(fake_home):
    """
    The second failure mode: -t writes apienabled=true with the credentials
    'username'/'password' into the live config *before* the suite runs, so
    an interrupted run left the real profile with a wide-open API. The
    redirect fixes this too -- assert it, because it is a distinct hazard
    from the deletion and would otherwise go untested.
    """
    with open(os.path.join(fake_home, 'keys.dat'), 'w') as handle:
        handle.write('[bitmessagesettings]\napienabled = false\n')

    run_testmode(fake_home)

    with open(os.path.join(fake_home, 'keys.dat')) as handle:
        content = handle.read()
    assert 'apienabled = false' in content
    assert 'password' not in content
