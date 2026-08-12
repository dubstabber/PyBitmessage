"""
Regression tests for :mod:`tr` -- the translation shim.

Historically ``translateText`` called ``os._exit(0)`` when PyQt4 was
missing and ``state.enableGUI`` was still True (its default).  Any process
that imported application modules without going through ``bitmessagemain``
(tests, API embeddings) was silently killed -- from any thread, skipping
buffers and cleanup, with exit code 0 -- the first time anything asked for
a translated string.  It must degrade to the plain-text daemon path
instead.
"""
import pytest

import state
import tr

pytestmark = pytest.mark.crypto


def test_translate_survives_missing_qt_with_gui_enabled(monkeypatch, capsys):
    """PyQt4 is not importable here; the process must survive the attempt."""
    monkeypatch.setattr(state, "enableGUI", True)
    result = tr._translate("MainWindow", "Generating one new address")
    # Reaching this line at all is the regression guard (it used to die
    # with os._exit(0)); the result must be the untranslated text.
    assert result == "Generating one new address"
    assert "requires PyQt" in capsys.readouterr().out


def test_translate_daemon_mode_passthrough():
    assert state.enableGUI is False  # the suite runs headless (conftest)
    assert tr._translate("MainWindow", "plain text") == "plain text"


def test_translate_daemon_mode_placeholder_text():
    result = tr._translate("MainWindow", "Deleted %1 messages")
    # Placeholder-bearing strings return the arg-consuming shim object.
    assert result.arg(7) == "Deleted 1 messages"
