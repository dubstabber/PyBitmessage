"""
Regression tests for :mod:`tr` -- the translation shim.

Historically ``translateText`` called ``os._exit(0)`` when PyQt was
missing and ``state.enableGUI`` was still True (its default).  Any process
that imported application modules without going through ``bitmessagemain``
(tests, API embeddings) was silently killed -- from any thread, skipping
buffers and cleanup, with exit code 0 -- the first time anything asked for
a translated string.  It must degrade to the plain-text daemon path
instead.

The GUI port (PyQt4 -> PyQt6) adds a second contract.  Qt4's
``QApplication.translate`` returned a ``QString``, which has ``.arg()``;
PyQt6 returns a plain ``str``, which does not.  ``.arg()`` is called on
translated strings from *daemon* threads (class_singleWorker,
class_addressGenerator, namecoin, upnp), so a plain ``str`` would raise
``AttributeError`` deep inside the worker.  ``_translate`` therefore
returns a ``str`` subclass that implements Qt's ``QString::arg``
placeholder semantics.
"""
import sys

import pytest

import state
import tr

pytestmark = pytest.mark.crypto

try:
    import PyQt6  # noqa: F401  pylint: disable=unused-import
    HAVE_PYQT = True
except ImportError:
    HAVE_PYQT = False


def _block_pyqt(monkeypatch):
    """Make ``from PyQt6 import ...`` raise ImportError for this test."""
    monkeypatch.setitem(sys.modules, "PyQt6", None)


def test_translate_survives_missing_qt_with_gui_enabled(monkeypatch, capsys):
    """With the GUI enabled but PyQt absent, the process must survive."""
    monkeypatch.setattr(state, "enableGUI", True)
    _block_pyqt(monkeypatch)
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


# --- the Qt branch: a str you can still call .arg() on ------------------

@pytest.mark.skipif(not HAVE_PYQT, reason="needs the 'qt' extra")
def test_translate_gui_mode_actually_consults_qt(monkeypatch):
    """The GUI branch must look the string up, not hand back the source.

    Every other test here runs with no translator installed, where
    ``QCoreApplication.translate`` is the identity function -- so they
    cannot tell "we consulted Qt" from "we returned the English source".
    A mutation run proved it: replacing the whole ``translate`` call with
    plain ``text`` left all of them green, which means the application
    could ship permanently untranslated in all 17 shipped locales and
    this suite would not notice.

    Installing a real catalog is the only thing that pins it.
    """
    import os
    from PyQt6 import QtCore, QtWidgets  # pylint: disable=import-error

    catalog = os.path.join(
        os.path.dirname(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__)))),
        'src', 'translations', 'bitmessage_de.qm')
    if not os.path.isfile(catalog):
        pytest.skip('shipped de catalog not present')

    # Qt aborts the *interpreter* (qFatal, exit 134) rather than raising if
    # it cannot open a display, so on a headless host an unguarded
    # QApplication here takes the whole pytest run down instead of failing
    # one test. The daemon suite is documented as a bare `pytest tests/`,
    # so it must not assume a display exists.
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    translator = QtCore.QTranslator()
    assert translator.load(catalog), catalog
    assert app.installTranslator(translator)
    try:
        monkeypatch.setattr(state, "enableGUI", True)
        assert tr._translate("MainWindow", "Send") == "Senden"
        assert tr._translate("MainWindow", "Subject:") == "Betreff:"
        # and it is still the .arg()-capable subclass, not a bare str
        assert hasattr(tr._translate("MainWindow", "Send"), "arg")
    finally:
        app.removeTranslator(translator)


@pytest.mark.skipif(not HAVE_PYQT, reason="needs the 'qt' extra")
def test_translate_gui_mode_arg_fills_every_occurrence_of_a_marker(
        monkeypatch):
    """Qt's arg() replaces *all* occurrences of the lowest marker."""
    monkeypatch.setattr(state, "enableGUI", True)
    assert tr._translate("MainWindow", "%1 and %1").arg("X") == "X and X"


@pytest.mark.skipif(not HAVE_PYQT, reason="needs the 'qt' extra")
def test_translate_gui_mode_protected_span_shift_is_exact(monkeypatch):
    """Spans must shift by replacements that end at or before their start.

    Off-by-one here (``m.end() <= start`` weakened to ``<``) corrupts a
    later substitution only when three or more markers are in play *and*
    an earlier value itself contained a marker -- so nothing else in this
    file catches it.
    """
    monkeypatch.setattr(state, "enableGUI", True)
    result = tr._translate("MainWindow", "%2%1%3").arg("%5").arg("B").arg("C")
    assert result == "B%5C"


@pytest.mark.skipif(not HAVE_PYQT, reason="needs the 'qt' extra")
def test_translate_gui_mode_returns_a_real_str(monkeypatch):
    """Callers concatenate and format the result; it must be a str."""
    monkeypatch.setattr(state, "enableGUI", True)
    result = tr._translate("MainWindow", "plain text")
    assert isinstance(result, str)
    assert result == "plain text"
    assert "a " + result == "a plain text"


@pytest.mark.skipif(not HAVE_PYQT, reason="needs the 'qt' extra")
def test_translate_gui_mode_arg_substitutes_placeholder(monkeypatch):
    """The daemon does _translate(...).arg(x) from worker threads."""
    monkeypatch.setattr(state, "enableGUI", True)
    result = tr._translate("MainWindow", "Generating %1 new addresses.")
    assert result.arg("3") == "Generating 3 new addresses."


@pytest.mark.skipif(not HAVE_PYQT, reason="needs the 'qt' extra")
def test_translate_gui_mode_arg_chains_in_placeholder_order(monkeypatch):
    """class_singleWorker chains .arg().arg().arg() on one string."""
    monkeypatch.setattr(state, "enableGUI", True)
    result = tr._translate("MainWindow", "%1 then %2 then %3")
    assert result.arg("a").arg("b").arg("c") == "a then b then c"


@pytest.mark.skipif(not HAVE_PYQT, reason="needs the 'qt' extra")
def test_translate_gui_mode_arg_fills_lowest_numbered_first(monkeypatch):
    """Qt fills the lowest-numbered marker, not the leftmost."""
    monkeypatch.setattr(state, "enableGUI", True)
    result = tr._translate("MainWindow", "%2 before %1")
    assert result.arg("first") == "%2 before first"
    assert result.arg("first").arg("second") == "second before first"


@pytest.mark.skipif(not HAVE_PYQT, reason="needs the 'qt' extra")
def test_translate_gui_mode_arg_returns_arg_capable_result(monkeypatch):
    """The value returned by .arg() must itself accept .arg()."""
    monkeypatch.setattr(state, "enableGUI", True)
    result = tr._translate("MainWindow", "%1/%2").arg("a")
    assert hasattr(result, "arg")
    assert result.arg("b") == "a/b"


@pytest.mark.skipif(not HAVE_PYQT, reason="needs the 'qt' extra")
def test_translate_gui_mode_arg_accepts_several_values(monkeypatch):
    """Qt's arg() has a multi-argument overload."""
    monkeypatch.setattr(state, "enableGUI", True)
    assert tr._translate("MainWindow", "%1-%2").arg("a", "b") == "a-b"


@pytest.mark.skipif(not HAVE_PYQT, reason="needs the 'qt' extra")
def test_translate_gui_mode_arg_coerces_non_strings(monkeypatch):
    """Call sites pass ints and floats straight through."""
    monkeypatch.setattr(state, "enableGUI", True)
    assert tr._translate("MainWindow", "%1 items").arg(7) == "7 items"


@pytest.mark.skipif(not HAVE_PYQT, reason="needs the 'qt' extra")
def test_translate_gui_mode_arg_does_not_reinterpret_substituted_text(
        monkeypatch):
    """A substituted value containing %1 must not be filled by the next arg."""
    monkeypatch.setattr(state, "enableGUI", True)
    result = tr._translate("MainWindow", "%1 and %2").arg("%2").arg("x")
    assert result == "%2 and x"


@pytest.mark.skipif(not HAVE_PYQT, reason="needs the 'qt' extra")
def test_translate_gui_mode_arg_does_not_reconsume_across_a_literal_percent(
        monkeypatch):
    """A marker abutting substituted text must not re-eat that text.

    ``"%%1".arg("5")`` gives ``"%5"``, where the ``5`` is substituted text
    and the ``%`` is a literal from the template. A protected-span check
    that only tested the match's *start* saw an unprotected ``%`` at index
    0, treated ``%5`` as a live marker, and let the next ``.arg()`` eat
    the digit it had just written.
    """
    monkeypatch.setattr(state, "enableGUI", True)
    result = tr._translate("MainWindow", "%%1").arg("5")
    assert result == "%5"
    assert result.arg("Z") == "%5"


@pytest.mark.skipif(not HAVE_PYQT, reason="needs the 'qt' extra")
def test_translate_gui_mode_arg_survives_backslashes(monkeypatch):
    """re.sub replacement escapes would corrupt a Windows path."""
    monkeypatch.setattr(state, "enableGUI", True)
    result = tr._translate("MainWindow", "at %1").arg(r"C:\new\g<0>")
    assert result == r"at C:\new\g<0>"


@pytest.mark.skipif(not HAVE_PYQT, reason="needs the 'qt' extra")
def test_translate_gui_mode_arg_without_placeholder_is_a_noop(monkeypatch):
    """Qt drops the value when there is no marker left; never raise."""
    monkeypatch.setattr(state, "enableGUI", True)
    assert tr._translate("MainWindow", "no markers").arg("x") == "no markers"


@pytest.mark.skipif(not HAVE_PYQT, reason="needs the 'qt' extra")
def test_translate_gui_mode_distinguishes_two_digit_markers(monkeypatch):
    """%1 must not eat the prefix of %10."""
    monkeypatch.setattr(state, "enableGUI", True)
    result = tr._translate("MainWindow", "%1 %10").arg("a")
    assert result == "a %10"


@pytest.mark.skipif(not HAVE_PYQT, reason="needs the 'qt' extra")
def test_translate_gui_mode_plural_form(monkeypatch):
    """The n= form reaches Qt's plural machinery (used by l10n callers)."""
    monkeypatch.setattr(state, "enableGUI", True)
    assert tr._translate("MainWindow", "%n message(s)", None, n=3) \
        == "3 message(s)"


@pytest.mark.skipif(not HAVE_PYQT, reason="needs the 'qt' extra")
def test_translate_plural_count_is_the_fourth_parameter(monkeypatch):
    """Positional n still pluralises -- the dead 'encoding' slot is gone.

    Qt4 call sites passed ``QCoreApplication.CodecForTr`` 4th and the
    plural count 5th.  CodecForTr no longer exists, and had the dead slot
    been kept, the obvious port -- deleting that argument -- would have
    slid ``n`` into ``encoding`` and quietly stopped pluralising every
    counter in the network-status tab.
    """
    monkeypatch.setattr(state, "enableGUI", True)
    assert tr._translate("MainWindow", "%n message(s)", None, 3) \
        == "3 message(s)"


def test_translate_rejects_the_removed_encoding_argument():
    """A missed CodecForTr conversion must be loud, not silent."""
    with pytest.raises(TypeError):
        tr._translate("MainWindow", "%n message(s)", None, "codec", 3)
