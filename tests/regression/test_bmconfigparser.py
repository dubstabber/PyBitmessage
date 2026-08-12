"""
Regression tests for :class:`bmconfigparser.BMConfigParser` Python-2 parse
parity.

Phase 0 swapped the removed ``configparser.SafeConfigParser`` base class for
``configparser.ConfigParser``. The Python 3 class defaults are *stricter* than
what a keys.dat written (or hand-edited) under Python 2 may rely on, so
``BMConfigParser`` explicitly restores the old tolerance. These tests pin that
contract:

* duplicate sections/options must merge (last value wins), not raise
  ``DuplicateSectionError``/``DuplicateOptionError`` at boot;
* `` ; inline comments`` after values must be stripped, not absorbed into the
  value (silently reverting ports/limits to defaults);
* files are decoded as UTF-8 with a byte-transparent latin-1 fallback, so a
  Python 2 keys.dat with arbitrary label bytes cannot crash boot with
  ``UnicodeDecodeError``, and ``save()`` writes UTF-8 regardless of locale.
"""
import os

import pytest

from bmconfigparser import BMConfigParser


@pytest.fixture()
def parser():
    """A fresh, non-singleton parser instance."""
    return BMConfigParser()


def write_keys(tmp_path, data, mode="w", **kwargs):
    """Write a keys.dat with *data* and return its path as str."""
    keys = tmp_path / "keys.dat"
    with open(str(keys), mode, **kwargs) as dst:
        dst.write(data)
    return str(keys)


def test_duplicate_option_last_wins(parser, tmp_path):
    """py2 had no strict mode: a repeated option must not abort boot."""
    keys = write_keys(
        tmp_path,
        "[bitmessagesettings]\nport = 8444\nport = 8555\n")
    parser.read(keys)
    assert parser.get("bitmessagesettings", "port") == "8555"


def test_duplicate_section_merges(parser, tmp_path):
    """py2 merged duplicate [sections]; pasting an address twice was safe."""
    keys = write_keys(
        tmp_path,
        "[BM-test]\nlabel = one\n"
        "[bitmessagesettings]\nport = 8444\n"
        "[BM-test]\nenabled = true\n")
    parser.read(keys)
    assert parser.get("BM-test", "label") == "one"
    assert parser.get("BM-test", "enabled") == "true"


def test_semicolons_are_kept_in_values(parser, tmp_path):
    """keys.dat is a data store: values must survive a round trip.

    Phase 0 enabled ``inline_comment_prefixes=(';',)`` to imitate py2's
    parse tolerance, but the file is machine-written and its values are
    labels, passphrases and keys. ``save()`` writes ``label = a ; b``
    whole and the next read silently truncated it to ``a`` — and for a
    chan passphrase that truncation changes the derived address, i.e.
    the user loses the chan. A hand-annotated ``port = 8444 ; note`` now
    fails loudly instead, which is the better trade.
    """
    keys = write_keys(
        tmp_path,
        "[BM-test]\nlabel = a ; b\n")
    parser.read(keys)
    assert parser.get("BM-test", "label") == "a ; b"


def test_semicolon_without_whitespace_is_kept(parser, tmp_path):
    keys = write_keys(
        tmp_path,
        "[BM-test]\nlabel = a;b\n")
    parser.read(keys)
    assert parser.get("BM-test", "label") == "a;b"


def test_percent_in_values_is_not_interpolated(parser, tmp_path):
    """A bare '%' must be storable: it used to brick the node.

    With the default BasicInterpolation, ``set()`` raised ValueError on
    "50% off" *after* save_address had already created the [BM-...]
    section, leaving an option-less section that broke listAddresses and
    then stopped the daemon from starting at all.
    """
    parser.add_section("BM-test")
    parser.set("BM-test", "label", "50% off")
    assert parser.get("BM-test", "label") == "50% off"
    keys = write_keys(tmp_path, "[BM-test]\nlabel = 50% off\n")
    parser.read(keys)
    assert parser.get("BM-test", "label") == "50% off"


def test_utf8_label_roundtrip(parser, tmp_path):
    """UTF-8 labels survive read regardless of locale."""
    keys = write_keys(
        tmp_path,
        u"[BM-test]\nlabel = café ☃\n",
        encoding="utf-8")
    parser.read(keys)
    assert parser.get("BM-test", "label") == u"café ☃"


def test_non_utf8_bytes_fall_back_to_latin1(parser, tmp_path):
    """A py2-written keys.dat with raw non-UTF-8 label bytes must not crash."""
    keys = write_keys(
        tmp_path,
        b"[BM-test]\nlabel = caf\xe9\n[bitmessagesettings]\nport = 8444\n",
        mode="wb")
    parser.read(keys)
    # latin-1 maps every byte 1:1; the label survives, boot does not crash
    assert parser.get("BM-test", "label") == u"caf\xe9"
    # and options after the offending line are still parsed
    assert parser.get("bitmessagesettings", "port") == "8444"


def test_save_writes_utf8(parser, tmp_path, monkeypatch):
    """save() must write UTF-8 independent of the process locale."""
    import state

    keys = write_keys(
        tmp_path, u"[BM-test]\nlabel = café\n", encoding="utf-8")
    parser.read(keys)
    monkeypatch.setattr(state, "appdata", str(tmp_path) + os.sep)
    parser.save()
    raw = (tmp_path / "keys.dat").read_bytes()
    assert u"café".encode("utf-8") in raw
