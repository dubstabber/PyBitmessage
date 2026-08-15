"""
Path related functions
"""
import contextlib
import logging
import os
import re
import sys
import tempfile
from datetime import datetime
from shutil import move

logger = logging.getLogger('default')


@contextlib.contextmanager
def writeAtomically(fileName, mode=0o600, encoding='utf-8'):
    """
    Write *fileName* through a temporary file and rename it into place.

    Yields an open text handle. On a clean exit the content is flushed,
    ``fsync``ed, renamed over the target with :func:`os.replace`, and the
    containing directory is ``fsync``ed so the rename itself survives a
    power loss. On any exception the temporary file is removed and the
    original is left exactly as it was.

    Created at *mode* explicitly rather than relying on the process umask.
    ``keys.dat`` holds WIF private keys and the API password in plaintext,
    and its previous writer used ``shutil.copyfile`` for the backup -- which
    does **not** preserve mode, so the copy landed at ``0666 & ~umask``.
    That was measured at 0644, containing ``privsigningkey``.

    The old pattern was truncate-in-place then delete the backup, with no
    ``fsync`` anywhere, so there was a window in which a crash left a
    truncated config and nothing to recover from. Nothing in the tree ever
    read a ``.bak`` back, so recovery was manual in any case.
    """
    directory = os.path.dirname(fileName) or '.'
    handle = fd = tmpName = None
    try:
        fd, tmpName = tempfile.mkstemp(
            dir=directory, prefix=os.path.basename(fileName) + '.',
            suffix='.tmp')
        os.chmod(tmpName, mode)
        handle = os.fdopen(fd, 'w', encoding=encoding)
        fd = None  # fdopen took ownership
        yield handle
        handle.flush()
        os.fsync(handle.fileno())
        handle.close()
        handle = None
        os.replace(tmpName, fileName)
        tmpName = None
        # Durability of the rename, not just of the bytes. Best-effort, and
        # it must stay that way: at this point the write has ALREADY
        # succeeded and been renamed into place, so raising here reports a
        # completed write as a failure. os.open() on a directory fails
        # outright on Windows, and on a profile directory that is writable
        # but not readable (mode 0300) it raises PermissionError -- where
        # the pre-6.8 plain open() succeeded. That escaped through
        # saveKnownNodes() into doCleanShutdown(), killed the shutdown
        # thread before it could os._exit(), and left a daemon that ignored
        # four SIGTERMs and needed SIGKILL: this project's signature
        # failure, reintroduced by a durability improvement.
        try:
            dirFd = os.open(directory, os.O_RDONLY)
            try:
                os.fsync(dirFd)
            finally:
                os.close(dirFd)
        except OSError as err:
            logger.debug(
                'Could not fsync the directory %s after writing %s: %s',
                directory, fileName, err)
    finally:
        if handle is not None:
            handle.close()
        elif fd is not None:
            os.close(fd)
        if tmpName is not None:
            # Only reached on failure; a profile that accumulates
            # keys.dat.*.tmp forever would be a bug of its own.
            try:
                os.unlink(tmpName)
            except OSError:
                logger.warning('Could not remove temporary file %s', tmpName)


# When using py2exe or py2app, the variable frozen is added to the sys
# namespace.  This can be used to setup a different code path for
# binary distributions vs source distributions.
frozen = getattr(sys, 'frozen', None)


def lookupExeFolder():
    """Returns executable folder path"""
    if frozen:
        exeFolder = (
            # targetdir/Bitmessage.app/Contents/MacOS/Bitmessage
            os.path.dirname(sys.executable).split(os.path.sep)[0]
            if frozen == "macosx_app" else os.path.dirname(sys.executable))
    elif os.getenv('APPIMAGE'):
        exeFolder = os.path.dirname(os.getenv('APPIMAGE'))
    elif __file__:
        exeFolder = os.path.dirname(__file__)
    else:
        return ''
    return exeFolder + os.path.sep


def defaultAppdataFolder():
    """
    The profile folder a normal install uses, ignoring ``BITMESSAGE_HOME``.

    :func:`lookupAppdataFolder` returns ``$BITMESSAGE_HOME`` verbatim when it
    is set, which makes "is this the user's real profile?" unanswerable --
    every sandbox looks like the default. Callers that need to protect a
    *real* profile from a destructive operation want this instead.
    """
    saved = os.environ.pop('BITMESSAGE_HOME', None)
    try:
        return lookupAppdataFolder()
    finally:
        if saved is not None:
            os.environ['BITMESSAGE_HOME'] = saved


def lookupAppdataFolder():
    """Returns path of the folder where application data is stored"""
    APPNAME = "PyBitmessage"
    dataFolder = os.environ.get('BITMESSAGE_HOME')
    if dataFolder:
        if dataFolder[-1] not in (os.path.sep, os.path.altsep):
            dataFolder += os.path.sep
    elif sys.platform == 'darwin':
        try:
            dataFolder = os.path.join(
                os.environ['HOME'],
                'Library/Application Support/', APPNAME
            ) + '/'

        except KeyError:
            sys.exit(
                'Could not find home folder, please report this message'
                ' and your OS X version to the BitMessage Github.')
    elif sys.platform.startswith('win'):
        dataFolder = os.path.join(os.environ['APPDATA'], APPNAME) + os.path.sep
    else:
        try:
            dataFolder = os.path.join(os.environ['XDG_CONFIG_HOME'], APPNAME)
        except KeyError:
            dataFolder = os.path.join(os.environ['HOME'], '.config', APPNAME)

        # Migrate existing data to the proper location
        # if this is an existing install
        try:
            move(os.path.join(os.environ['HOME'], '.%s' % APPNAME), dataFolder)
            logger.info('Moving data folder to %s', dataFolder)
        except IOError:
            # Old directory may not exist.
            pass
        dataFolder = dataFolder + os.path.sep
    return dataFolder


def codePath():
    """Returns path to the program sources"""
    if not frozen:
        return os.path.dirname(__file__)
    return (
        os.environ.get('RESOURCEPATH')
        # pylint: disable=no-member,protected-access
        if frozen == "macosx_app" else sys._MEIPASS)


def tail(f, lines=20):
    """Returns last lines in the f file object"""
    total_lines_wanted = lines

    BLOCK_SIZE = 1024
    f.seek(0, 2)
    block_end_byte = f.tell()
    lines_to_go = total_lines_wanted
    block_number = -1
    # blocks of size BLOCK_SIZE, in reverse order starting
    # from the end of the file
    blocks = []
    while lines_to_go > 0 and block_end_byte > 0:
        if block_end_byte - BLOCK_SIZE > 0:
            # read the last block we haven't yet read
            f.seek(block_number * BLOCK_SIZE, 2)
            blocks.append(f.read(BLOCK_SIZE))
        else:
            # file too small, start from begining
            f.seek(0, 0)
            # only read what was not read
            blocks.append(f.read(block_end_byte))
        lines_found = blocks[-1].count('\n')
        lines_to_go -= lines_found
        block_end_byte -= BLOCK_SIZE
        block_number -= 1
    all_read_text = ''.join(reversed(blocks))
    return '\n'.join(all_read_text.splitlines()[-total_lines_wanted:])


def lastCommit():
    """
    Returns last commit information as dict with 'commit' and 'time' keys
    """
    githeadfile = os.path.join(codePath(), '..', '.git', 'logs', 'HEAD')
    result = {}
    if os.path.isfile(githeadfile):
        try:
            with open(githeadfile, 'rt') as githead:
                line = tail(githead, 1)
            result['commit'] = line.split()[1]
            result['time'] = datetime.fromtimestamp(
                float(re.search(r'>\s*(.*?)\s', line).group(1))
            )
        except (IOError, AttributeError, TypeError):
            pass
    return result
