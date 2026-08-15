import os
import sys
import time
import unittest


_files = (
    'keys.dat', 'debug.log', 'messages.dat', 'knownnodes.dat',
    '.api_started', 'unittest.lock'
)


def is_default_appdata(home):
    """
    True if *home* is the profile directory a normal install would use.

    Compared by ``realpath`` rather than as strings: ``lookupAppdataFolder()``
    returns a trailing separator and callers do not reliably keep it, so a
    plain ``==`` would be defeated by the same directory spelled without its
    slash -- and a safety check with a trivial bypass is worse than none,
    because it reads as protection.
    """
    import paths
    try:
        return (
            os.path.realpath(home)
            == os.path.realpath(paths.lookupAppdataFolder()))
    except OSError:
        return False


def cleanup(home=None, files=_files):
    """
    Cleanup application files.

    Refuses to touch the default profile directory. This deletes private
    keys that exist nowhere else -- ``bmconfigparser.save()`` removes its own
    ``.bak`` on success, so after a clean shutdown there is no sibling copy
    to recover from. ``bitmessagemain.py`` now also gives ``-t`` its own
    throwaway ``BITMESSAGE_HOME``; this is the second, independent guard,
    because either one alone is a single edit away from regressing.
    """
    if not home:
        import state
        home = state.appdata
    if is_default_appdata(home):
        print(
            'Refusing to clean up %s: that is the default profile directory,'
            ' and these files include private keys that exist nowhere else.'
            % home)
        return
    for pfile in files:
        try:
            os.remove(os.path.join(home, pfile))
        except OSError:
            pass


def checkup():
    """Checkup files in the src dir"""
    src_dir = os.path.abspath(
        os.path.join(os.path.dirname(__file__), os.pardir))
    for f in _files:
        if os.path.isfile(os.path.join(src_dir, f)):
            return 'Found application file %s in src dir' % f


def skip_python3():
    """Raise unittest.SkipTest() if detected python3"""
    if sys.hexversion >= 0x3000000:
        raise unittest.SkipTest('Module is not ported to python3')


def put_signal_file(path, filename):
    """Creates file, presence of which is a signal about some event."""
    with open(os.path.join(path, filename), 'wb') as outfile:
        outfile.write(b'%i' % time.time())
