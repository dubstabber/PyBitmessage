"""
BMConfigParser class definition and default configuration settings
"""

import configparser
import os
from threading import Event

try:
    import paths
    import state
except ImportError:
    from pybitmessage import paths, state

# configparser.SafeConfigParser was removed in Python 3.12;
# configparser.ConfigParser has been an alias for it since Python 3.2.
SafeConfigParser = configparser.ConfigParser
config_ready = Event()


class BMConfigParser(SafeConfigParser):
    """
    Singleton class inherited from :class:`configparser.ConfigParser`
    with additional methods specific to bitmessage config.
    """
    # pylint: disable=too-many-ancestors
    _temp = {}

    def __init__(self, defaults=None, **kwargs):
        # keys.dat is a *data store*, not a config file a human writes
        # macros in: the values are labels, passphrases and keys, so the
        # parser has to be lossless.
        #
        # interpolation=None: with the default BasicInterpolation, set()
        # raises ValueError on any bare '%' ("50% off"). save_address()
        # had already created the [BM-...] section by then, so the
        # address ended up in the config with no options at all -- which
        # broke every later listAddresses and, once saved, stopped the
        # daemon from starting again.
        #
        # No inline_comment_prefixes: a label like "a ; b" was written
        # whole by save() and then silently truncated to "a" on the next
        # read.
        #
        # strict=False stays: it merges duplicate sections/options
        # instead of raising, which a keys.dat written or hand-edited
        # under Python 2 may rely on.
        kwargs.setdefault('strict', False)
        kwargs.setdefault('interpolation', None)
        SafeConfigParser.__init__(self, defaults, **kwargs)

    def set(self, section, option, value=None):
        if self._optcre is self.OPTCRE or value:
            if not isinstance(value, str):
                raise TypeError("option values must be strings")
        if not self.validate(section, option, value):
            raise ValueError("Invalid value %s" % value)
        return SafeConfigParser.set(self, section, option, value)

    def get(self, section, option, **kwargs):  # pylint: disable=arguments-differ
        """Try returning temporary value before using parent get()"""
        try:
            return self._temp[section][option]
        except KeyError:
            pass
        return SafeConfigParser.get(
            self, section, option, **kwargs)

    def setTemp(self, section, option, value=None):
        """Temporary set option to value, not saving."""
        try:
            self._temp[section][option] = value
        except KeyError:
            self._temp[section] = {option: value}

    def safeGetBoolean(self, section, option):
        """Return value as boolean, False on exceptions"""
        try:
            return self.getboolean(section, option)
        except (configparser.NoSectionError, configparser.NoOptionError,
                ValueError, AttributeError):
            return False

    def safeGetInt(self, section, option, default=0):
        """Return value as integer, default on exceptions,
        0 if default missing"""
        try:
            return int(self.get(section, option))
        except (configparser.NoSectionError, configparser.NoOptionError,
                ValueError, AttributeError):
            return default

    def safeGetFloat(self, section, option, default=0.0):
        """Return value as float, default on exceptions,
        0.0 if default missing"""
        try:
            return self.getfloat(section, option)
        except (configparser.NoSectionError, configparser.NoOptionError,
                ValueError, AttributeError):
            return default

    def safeGet(self, section, option, default=None):
        """
        Return value as is, default on exceptions, None if default missing
        """
        try:
            return self.get(section, option)
        except (configparser.NoSectionError, configparser.NoOptionError,
                ValueError, AttributeError):
            return default

    def items(self, section, raw=False, vars=None):  # pylint: disable=redefined-builtin
        # pylint: disable=signature-differs
        """Return section variables as parent,
        but override the "raw" argument to always True"""
        return SafeConfigParser.items(self, section, True, vars)

    def _reset(self):
        """
        Reset current config.
        There doesn't appear to be a built in method for this.
        """
        self._temp = {}
        sections = self.sections()
        for x in sections:
            self.remove_section(x)

    def read(self, filenames=None, encoding='utf-8'):
        # pylint: disable=arguments-differ
        self._reset()
        try:
            SafeConfigParser.read(
                self, os.path.join(os.path.dirname(__file__), 'default.ini'),
                encoding=encoding)
            if filenames:
                SafeConfigParser.read(self, filenames, encoding=encoding)
        except UnicodeDecodeError:
            if encoding == 'latin-1':
                raise
            # a keys.dat written by Python 2 may contain arbitrary
            # non-UTF-8 bytes in address labels; latin-1 accepts any
            # byte sequence, matching Python 2's byte-transparent parsing
            self.read(filenames, encoding='latin-1')

    def addresses(self, sort=False):
        """Return a list of local bitmessage addresses (from section labels)"""
        sections = [x for x in self.sections() if x.startswith('BM-')]
        if sort:
            sections.sort(key=lambda item: self.get(item, 'label').lower())
        return sections

    def save(self):
        """
        Save the runtime config onto the filesystem.

        Written through a temporary file at 0600 and renamed into place, so
        an interrupted write cannot leave a truncated config and no copy of
        it can be read by another user.

        This replaces a copy-to-.bak / truncate-in-place / delete-the-.bak
        dance whose backup was created by ``shutil.copyfile``. That does not
        preserve mode, so the copy landed at ``0666 & ~umask`` -- measured at
        0644, containing ``privsigningkey`` and the API password -- and
        nothing in the tree ever read a ``.bak`` back, so it bought no
        recovery to offset the exposure. :func:`paths.writeAtomically` gives
        the durability the backup was reaching for, without the leak.
        """
        fileName = os.path.join(state.appdata, 'keys.dat')
        with paths.writeAtomically(fileName) as configfile:
            self.write(configfile)

    def validate(self, section, option, value):
        """Input validator interface (using factory pattern)"""
        try:
            return getattr(self, 'validate_%s_%s' % (section, option))(value)
        except AttributeError:
            return True

    @staticmethod
    def validate_bitmessagesettings_maxoutboundconnections(value):
        """Reject maxoutboundconnections that are too high or too low"""
        try:
            value = int(value)
        except ValueError:
            return False
        if value < 0 or value > 8:
            return False
        return True

    def search_addresses(self, address, searched_text):
        """Return the searched label of MyAddress"""
        return [x for x in [self.get(address, 'label').lower(),
                            address.lower()] if searched_text in x]

    def disable_address(self, address):
        """"Disabling the specific Address"""
        self.set(str(address), 'enabled', 'false')
        self.save()

    def enable_address(self, address):
        """"Enabling the specific Address"""
        self.set(address, 'enabled', 'true')
        self.save()


if not getattr(BMConfigParser, 'read_file', False):
    BMConfigParser.read_file = BMConfigParser.readfp

config = BMConfigParser()  # TODO: remove this crutch
