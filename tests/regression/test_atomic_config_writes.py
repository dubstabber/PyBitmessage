"""
Phase 6.8 -- config writes must be atomic, durable and owner-only.

Three defects in one write path.

**1. The process umask.** ``os.umask(0o077)`` existed in exactly two
places: inside ``bitmessagemain.daemonize()``, so ``-d`` only, and inside
``helper_startup``'s ``if needToCreateKeysFile:``, so first run only. A
normal ``-f`` start on an existing profile ran at whatever umask it
inherited -- measured 0022. ``-d`` was affected for the startup save too,
because ``debug.py`` calls ``helper_startup.loadConfig()`` at *import*
time, long before ``Main.start()`` reaches ``daemonize()``.

**2. The backup was world-readable.** ``bmconfigparser.save()`` copied
``keys.dat`` with ``shutil.copyfile``, which does not preserve mode -- it
creates a fresh file at ``0666 & ~umask``. Measured directly by
instrumenting ``os.remove`` to stat before deleting: ``keys.dat.<ts>.bak``
at mode **0644**, containing ``privsigningkey``. That is where the WIF
private keys and the API password actually leaked; ``keys.dat`` itself
stayed 0600 whenever it already existed, because ``open(name, 'w')``
truncates in place and preserves the mode.

**3. Non-atomic and unsynced.** ``save()`` truncated the live file, then
removed the backup as soon as the ``with`` block returned -- after a plain
``close()``, with no ``fsync`` on the file, no ``fsync`` on the directory
and no ``os.replace``. Nothing in the tree ever reads a ``.bak`` back, so
"recovery" was manual anyway. ``network/knownnodes.py:saveKnownNodes`` is
the same truncate-then-stream-JSON shape.

PLAN.md's own Phase 4.1 acceptance text named both sites -- "keys.dat
written 0600 with the umask restored (bitmessagemain.py, bmconfigparser.py)"
-- and only the bitmessagemain half ever landed. This is an incomplete fix
against a written plan, not a new discovery.

Characterisation first: the new writer must produce byte-identical output
to the old one for the same config, before any of the mode or atomicity
properties are asserted. A config writer that silently reformats is a much
worse bug than the one being fixed.
"""
import json
import os
import stat
import subprocess
import sys

import pytest

import paths
import state
from bmconfigparser import BMConfigParser
from network import knownnodes
from network.node import Peer

SRC = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))), 'src')

SAMPLE = {
    'bitmessagesettings': [
        ('settingsversion', '11'),
        ('port', '8444'),
        ('apienabled', 'true'),
        ('apiusername', 'someone'),
        ('apipassword', 'a password with spaces'),
        ('minimizetotray', 'false'),
    ],
    'BM-2cWy7cvHoq3f1rYMerRJp8PT653jjSuEdY': [
        ('label', 'a label with a % and a ; in it'),
        ('enabled', 'true'),
        ('privsigningkey',
         '5JXBSECRETSECRETSECRETSECRETSECRETSECRETSECRETSECRET'),
        ('privencryptionkey',
         '5KAnotherSECRETanotherSECRETanotherSECRETanotherSECR'),
    ],
}


def make_config():
    config = BMConfigParser()
    for section, options in SAMPLE.items():
        config.add_section(section)
        for option, value in options:
            config.set(section, option, value)
    return config


def mode_of(path):
    return stat.S_IMODE(os.stat(path).st_mode)


# ---------------------------------------------------------------------------
# Characterisation: the bytes on disk must not change.
# ---------------------------------------------------------------------------

def test_keys_dat_content_is_byte_identical_to_the_old_writer(
        tmp_path, monkeypatch):
    """
    The old writer, reproduced exactly: open(name, 'w') + config.write().
    The new one must produce the same bytes for the same config, or every
    profile in the world gets silently rewritten on first start.
    """
    old_path = tmp_path / 'old.dat'
    with open(old_path, 'w', encoding='utf-8') as handle:
        make_config().write(handle)
    expected = old_path.read_bytes()

    monkeypatch.setattr(state, 'appdata', str(tmp_path) + os.sep)
    config = make_config()
    config.save()

    assert (tmp_path / 'keys.dat').read_bytes() == expected


def test_knownnodes_dat_content_is_byte_identical_to_the_old_writer(
        tmp_path, monkeypatch):
    """Same contract for the peer cache."""
    saved = {s: dict(p) for s, p in knownnodes.knownNodes.items()}
    knownnodes.knownNodes.clear()
    knownnodes.knownNodes.update({s: {} for s in range(1, 4)})
    try:
        knownnodes.addKnownNode(1, Peer('1.2.3.4', 8444), lastseen=1626611891)
        knownnodes.addKnownNode(2, Peer('5.6.7.8', 8080), lastseen=1626611892)

        old_path = tmp_path / 'old.json'
        with open(old_path, 'w') as handle:
            knownnodes.json_serialize_knownnodes(handle)
        expected = old_path.read_bytes()

        knownnodes.saveKnownNodes(str(tmp_path))
        assert (tmp_path / 'knownnodes.dat').read_bytes() == expected
        # ...and it must still parse back to the same structure.
        with open(tmp_path / 'knownnodes.dat') as handle:
            assert isinstance(json.load(handle), list)
    finally:
        knownnodes.knownNodes.clear()
        knownnodes.knownNodes.update(saved)


def test_a_saved_config_reloads_identically(tmp_path, monkeypatch):
    """Round-trip, including the % and ; that Phase 4.8 had to fix."""
    monkeypatch.setattr(state, 'appdata', str(tmp_path) + os.sep)
    make_config().save()

    reloaded = BMConfigParser()
    reloaded.read(str(tmp_path / 'keys.dat'))
    for section, options in SAMPLE.items():
        for option, value in options:
            assert reloaded.get(section, option) == value


# ---------------------------------------------------------------------------
# Modes: nothing under appdata may be readable by anyone else.
# ---------------------------------------------------------------------------

def test_keys_dat_is_written_owner_only_whatever_the_umask(
        tmp_path, monkeypatch):
    """
    The writer must not depend on the ambient umask being right. A -f start
    on an existing profile inherits whatever the shell had -- measured 0022.
    """
    monkeypatch.setattr(state, 'appdata', str(tmp_path) + os.sep)
    previous = os.umask(0o000)
    try:
        make_config().save()
        assert mode_of(tmp_path / 'keys.dat') == 0o600
    finally:
        os.umask(previous)


def test_no_world_readable_backup_is_ever_created(tmp_path, monkeypatch):
    """
    The actual leak. shutil.copyfile does not preserve mode, so the backup
    landed at 0666 & ~umask -- caught at 0644 holding privsigningkey. Watch
    every file that appears in the directory during a save, not just the
    ones that survive it.
    """
    monkeypatch.setattr(state, 'appdata', str(tmp_path) + os.sep)
    config = make_config()
    config.save()  # create it once so the second save has something to back up

    seen = {}
    real_open = os.open

    def watch(path, flags, *args, **kwargs):
        fd = real_open(path, flags, *args, **kwargs)
        if flags & (os.O_CREAT | os.O_WRONLY | os.O_RDWR):
            try:
                seen[path] = stat.S_IMODE(os.fstat(fd).st_mode)
            except OSError:
                pass
        return fd

    monkeypatch.setattr(os, 'open', watch)
    previous = os.umask(0o000)
    try:
        config.save()
    finally:
        os.umask(previous)

    assert seen, 'nothing was created, so this test proves nothing'
    for path, mode in seen.items():
        assert mode & 0o077 == 0, (
            '%s was created mode %o -- it can contain WIF private keys and '
            'the API password' % (path, mode))


def test_no_secret_bearing_file_survives_a_save_at_a_loose_umask(
        tmp_path, monkeypatch):
    """Belt and braces: check what is actually left on disk, by content."""
    monkeypatch.setattr(state, 'appdata', str(tmp_path) + os.sep)
    config = make_config()
    config.save()
    previous = os.umask(0o000)
    try:
        config.save()
    finally:
        os.umask(previous)

    for name in os.listdir(tmp_path):
        path = tmp_path / name
        if not path.is_file():
            continue
        if 'privsigningkey' in path.read_text(errors='replace'):
            assert mode_of(path) & 0o077 == 0, (
                '%s holds private keys at mode %o' % (name, mode_of(path)))


def test_knownnodes_is_written_owner_only(tmp_path):
    previous = os.umask(0o000)
    try:
        knownnodes.saveKnownNodes(str(tmp_path))
        assert mode_of(tmp_path / 'knownnodes.dat') == 0o600
    finally:
        os.umask(previous)


# ---------------------------------------------------------------------------
# Atomicity: an interrupted write must leave the previous file intact.
# ---------------------------------------------------------------------------

def test_a_failed_write_leaves_the_original_intact(tmp_path, monkeypatch):
    """
    The whole point of writing through a temp file: a crash mid-write must
    not be able to produce a truncated or empty keys.dat. The old code
    truncated the live file first, so there was a window in which the only
    copy was the .bak it deleted moments later.
    """
    monkeypatch.setattr(state, 'appdata', str(tmp_path) + os.sep)
    config = make_config()
    config.save()
    good = (tmp_path / 'keys.dat').read_bytes()

    def explode(self, handle):
        handle.write('[bitmessagesettings]\ntruncated')
        raise OSError(28, 'No space left on device')

    monkeypatch.setattr(BMConfigParser, 'write', explode)
    with pytest.raises(OSError):
        config.save()

    assert (tmp_path / 'keys.dat').read_bytes() == good, (
        'the previous config was damaged by a failed write')


def test_a_failed_write_leaves_no_temp_file_behind(tmp_path, monkeypatch):
    """A profile that accumulates keys.dat.*.tmp forever is its own bug."""
    monkeypatch.setattr(state, 'appdata', str(tmp_path) + os.sep)
    config = make_config()
    config.save()

    def explode(self, handle):
        raise OSError(28, 'No space left on device')

    monkeypatch.setattr(BMConfigParser, 'write', explode)
    with pytest.raises(OSError):
        config.save()

    leftovers = [n for n in os.listdir(tmp_path) if n != 'keys.dat']
    assert not leftovers, leftovers


def test_the_write_is_fsynced(tmp_path, monkeypatch):
    """
    Durability, asserted rather than assumed: without fsync on both the file
    and its directory, os.replace is only atomic with respect to a crash of
    the *process*, not of the machine.
    """
    monkeypatch.setattr(state, 'appdata', str(tmp_path) + os.sep)
    synced = []
    real_fsync = os.fsync
    monkeypatch.setattr(
        os, 'fsync', lambda fd: (synced.append(fd), real_fsync(fd))[1])

    make_config().save()

    assert len(synced) >= 2, (
        'expected an fsync of the file and of the directory, saw %d'
        % len(synced))


# ---------------------------------------------------------------------------
# The process umask, end to end.
# ---------------------------------------------------------------------------

@pytest.mark.slow
def test_a_foreground_daemon_runs_at_an_owner_only_umask(tmp_path):
    """
    os.umask(0o077) was inside daemonize(), so -f never got it, and inside
    helper_startup's first-run branch, so an existing profile never got it.
    Measured from /proc/<pid>/status on a real -f start: Umask 0022.
    """
    home = tmp_path / 'home'
    home.mkdir()
    # A POPULATED profile, and the script must NOT call
    # _set_owner_only_umask() itself. The first version did both wrong: it
    # invoked the function explicitly, so deleting the module-level call it
    # exists to pin left the whole 668-test suite green. And on a *fresh*
    # profile helper_startup's first-run branch sets the umask anyway, so
    # even without the explicit call the mutant still printed 0077 -- only
    # a second start against an existing profile exposes it.
    (home / 'keys.dat').write_text(
        '[bitmessagesettings]\nsettingsversion = 11\ndontconnect = true\n')
    script = (
        "import os, sys\n"
        # Loosen it FIRST. A subprocess inherits the parent's umask, and by
        # the time this runs some other test has almost certainly imported
        # bitmessagemain into the pytest process -- which sets it to 0077
        # there. Without this line the child starts at 0077 no matter what
        # the module does, and the test passes on code with the call
        # deleted. Verified: it did.
        "os.umask(0o022)\n"
        "sys.argv = ['bitmessagemain.py', '-f']\n"
        "import pathmagic\n"
        "import bitmessagemain  # noqa: F401 -- import must set the umask\n"
        "current = os.umask(0o022)\n"
        "print('UMASK=%04o' % current)\n"
    )
    proc = subprocess.run(
        [sys.executable, '-c', script], cwd=SRC,
        env=dict(os.environ, BITMESSAGE_HOME=str(home) + os.sep),
        capture_output=True, timeout=120, check=True)
    assert b'UMASK=0077' in proc.stdout, proc.stdout + proc.stderr


def test_a_new_appdata_directory_is_not_world_readable(tmp_path):
    """
    The directory is the last line of defence when $HOME is 0755, which it
    is on Debian and Ubuntu. os.makedirs ran *before* the umask call.
    """
    import helper_startup
    profile = str(tmp_path / 'profile') + os.sep
    previous = os.umask(0o000)
    try:
        helper_startup.ensure_appdata_directory(profile)
        assert mode_of(tmp_path / 'profile') & 0o077 == 0
    finally:
        os.umask(previous)


# ---------------------------------------------------------------------------
# Existing profiles: the umask governs only what is created from now on.
# ---------------------------------------------------------------------------

def test_an_existing_loose_profile_is_tightened(tmp_path, caplog):
    """
    Found by running a real daemon and looking at a real installation, not
    by reading code: the profile directory was 0755, messages.dat -- the
    plaintext inbox and sent store -- was 0644, and a stale
    knownnodes.dat.pre-repair left by an earlier repair was 0666.

    The umask fix cannot reach any of that; those files already exist.
    """
    import helper_startup

    profile = tmp_path / 'profile'
    profile.mkdir(mode=0o755)
    loose = {
        'messages.dat': 0o644,
        'keys.dat': 0o644,
        'knownnodes.dat.pre-repair': 0o666,
        'debug.log': 0o640,
        'pybitmessageqt.conf': 0o644,
    }
    for name, mode in loose.items():
        path = profile / name
        path.write_text('x')
        os.chmod(path, mode)

    helper_startup.tighten_profile_permissions(str(profile) + os.sep)

    assert mode_of(profile) & 0o077 == 0, 'the directory is still traversable'
    for name in loose:
        assert mode_of(profile / name) & 0o077 == 0, name


def test_tightening_preserves_the_owner_bits(tmp_path):
    """
    Clear the group and other bits; do not go further. A keys.dat the user
    deliberately made read-only (0400) must not silently become writable,
    and an executable helper must keep its owner-execute bit.
    """
    import helper_startup

    profile = tmp_path / 'profile'
    profile.mkdir(mode=0o700)
    readonly = profile / 'keys.dat'
    readonly.write_text('x')
    os.chmod(readonly, 0o444)

    helper_startup.tighten_profile_permissions(str(profile) + os.sep)

    assert mode_of(readonly) == 0o400


def test_tightening_leaves_unrelated_files_alone(tmp_path):
    """
    This walks the user's data directory and chmods things. It must touch
    only what it is meant to -- a note the user dropped in there, or a
    plugin's own file, is none of its business.
    """
    import helper_startup

    profile = tmp_path / 'profile'
    profile.mkdir(mode=0o700)
    unrelated = profile / 'notes.txt'
    unrelated.write_text('mine')
    os.chmod(unrelated, 0o644)

    helper_startup.tighten_profile_permissions(str(profile) + os.sep)

    assert mode_of(unrelated) == 0o644


def test_tightening_is_idempotent_and_quiet_when_nothing_is_wrong(
        tmp_path, caplog):
    """
    It runs on every start, so a correct profile must produce no warnings --
    otherwise the log cries wolf and nobody reads the one that matters.
    """
    import logging

    import helper_startup

    profile = tmp_path / 'profile'
    profile.mkdir(mode=0o700)
    keys = profile / 'keys.dat'
    keys.write_text('x')
    os.chmod(keys, 0o600)

    with caplog.at_level(logging.WARNING):
        helper_startup.tighten_profile_permissions(str(profile) + os.sep)
        helper_startup.tighten_profile_permissions(str(profile) + os.sep)

    assert not [r for r in caplog.records if 'Tighten' in r.getMessage()]
    assert mode_of(keys) == 0o600


def test_tightening_survives_an_unreadable_profile(tmp_path):
    """It runs at startup; it must never be able to stop the daemon booting."""
    import helper_startup

    helper_startup.tighten_profile_permissions(
        str(tmp_path / 'does-not-exist') + os.sep)


def test_tightening_does_not_follow_a_symlink_out_of_the_profile(tmp_path):
    """
    os.stat and os.chmod both follow symlinks, and this routine chmods by
    name while walking os.listdir. A link named like a sensitive file must
    be skipped, not followed.

    Not a privilege boundary -- anyone who can drop a link in the profile
    already has the keys -- but a directory walker that chmods things
    outside the directory it was pointed at is wrong on its own terms.
    """
    import helper_startup

    profile = tmp_path / 'profile'
    profile.mkdir(mode=0o700)
    outside = tmp_path / 'outside.txt'
    outside.write_text('not mine to touch')
    os.chmod(outside, 0o644)
    os.symlink(str(outside), str(profile / 'keys.dat.bak'))

    helper_startup.tighten_profile_permissions(str(profile) + os.sep)

    assert mode_of(outside) == 0o644, 'it followed the link out of the profile'


def test_a_completed_write_is_not_reported_as_a_failure(tmp_path):
    """
    The directory fsync is best effort, and must stay that way.

    By the time it runs, the bytes are written, fsynced and renamed into
    place -- the write has *succeeded*. Raising there reports a completed
    write as a failure to a caller that has no way to tell the difference.

    The consequence was this project's worst failure shape. Unguarded, a
    profile directory that is writable but not readable (mode 0300) makes
    ``os.open(directory, O_RDONLY)`` raise ``PermissionError``, which
    escapes ``saveKnownNodes()`` into ``doCleanShutdown()``, kills the
    non-daemon shutdown thread before ``os._exit()``, and leaves a daemon
    that ignores SIGTERM. Reproduced on a real sandboxed daemon during the
    Phase 6 review: four SIGTERMs ignored, SIGKILL required, and the
    pre-6.8 writer (a plain ``open()``) succeeded on the same directory.

    ``os.open`` on a directory also always fails on Windows.

    Until this test existed, deleting the try/except left the entire
    694-test suite green -- verified by mutation.
    """
    profile = tmp_path / 'profile'
    profile.mkdir()
    target = profile / 'keys.dat'

    os.chmod(profile, 0o300)          # writable, not readable
    try:
        with paths.writeAtomically(str(target)) as handle:
            handle.write('[bitmessagesettings]\nsettingsversion = 11\n')
    finally:
        os.chmod(profile, 0o700)

    assert target.exists(), 'the write did not land'
    assert 'settingsversion' in target.read_text()


def test_a_failing_directory_fsync_does_not_propagate(tmp_path, monkeypatch):
    """
    The portable form of the same contract, independent of filesystem
    permissions -- this is what Windows does on every save.
    """
    real_open = os.open

    def refuse_directories(path, flags, *args, **kwargs):
        if os.path.isdir(path):
            raise OSError(13, 'Permission denied')
        return real_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(os, 'open', refuse_directories)

    target = tmp_path / 'knownnodes.dat'
    with paths.writeAtomically(str(target)) as handle:
        handle.write('[]')

    assert target.read_text() == '[]'


def test_a_real_write_failure_is_still_reported(tmp_path):
    """
    The guard must not swallow genuine failures -- only the post-rename
    durability step. An exception from the caller's own write still
    propagates, and the original file survives (pinned above too).
    """
    target = tmp_path / 'keys.dat'
    with pytest.raises(ValueError):
        with paths.writeAtomically(str(target)) as handle:
            handle.write('partial')
            raise ValueError('caller failed')
    assert not target.exists()


def test_the_mode_argument_is_honoured(tmp_path):
    """
    Pin ``writeAtomically``'s mode contract.

    Both current callers use the 0600 default, which ``mkstemp`` supplies
    anyway -- so deleting the ``os.chmod`` is an *equivalent mutant* for
    them and no existing test can kill it. This asserts the parameter
    itself, so the intent survives a future caller that passes something
    else.
    """
    target = tmp_path / 'other.dat'
    with paths.writeAtomically(str(target), mode=0o640) as handle:
        handle.write('x')
    assert mode_of(target) == 0o640

    default = tmp_path / 'default.dat'
    with paths.writeAtomically(str(default)) as handle:
        handle.write('x')
    assert mode_of(default) == 0o600
