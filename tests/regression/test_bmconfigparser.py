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


def test_inline_semicolon_comment_stripped(parser, tmp_path):
    """A hand-annotated ``port = 8444 ; note`` must still parse as 8444."""
    keys = write_keys(
        tmp_path,
        "[bitmessagesettings]\nport = 8444 ; tor port\n")
    parser.read(keys)
    assert parser.get("bitmessagesettings", "port") == "8444"
    assert parser.getint("bitmessagesettings", "port") == 8444


def test_semicolon_without_whitespace_is_kept(parser, tmp_path):
    """Only whitespace-preceded ';' starts a comment (py2 semantics)."""
    keys = write_keys(
        tmp_path,
        "[BM-test]\nlabel = a;b\n")
    parser.read(keys)
    assert parser.get("BM-test", "label") == "a;b"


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
