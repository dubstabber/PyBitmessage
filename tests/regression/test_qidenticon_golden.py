"""
Golden vectors for :mod:`qidenticon` rendering.

Identicons never touch the wire or proof-of-work, so these are not
consensus vectors -- but an identicon *is* the visual fingerprint of a
Bitmessage address, and users compare them by eye to spot a spoofed
contact. A silent change to the rendering is therefore a real user-facing
defect, and the PyQt4 -> PyQt6 port very nearly shipped one.

The trap: PyQt4 had no ``QPen(QColor, PenStyle)`` overload, so
``QPen(foreColor, Qt.NoPen)`` bound the ``QPen(QBrush, qreal width)`` form
with ``Qt.NoPen == 0`` landing on *width*. A width-0 pen in Qt is
**cosmetic**, not invisible -- it draws a 1px line -- so every patch was
outlined in its own fill colour. Porting the call to the obvious-looking
``QPen(Qt.PenStyle.NoPen)`` draws no outline at all and changes 3-9% of
the pixels of every identicon.

These vectors pin the rendering against that whole class of drift.
"""
import hashlib
import os

import pytest

pytestmark = pytest.mark.crypto

pytest.importorskip("PyQt6", reason="needs the 'qt' extra")


@pytest.fixture(scope="module")
def qt_app():
    """Offscreen QApplication; identicon rendering needs a QGuiApplication."""
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt6 import QtWidgets
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    yield app


def _digest(pixmap):
    """Stable hash of the rendered pixels, independent of QPixmap internals."""
    image = pixmap.toImage().convertToFormat(
        __import__("PyQt6.QtGui", fromlist=["QImage"]).QImage.Format.Format_RGBA8888)
    width, height = image.width(), image.height()
    raw = bytes(image.constBits().asstring(width * height * 4))
    return hashlib.sha256(raw).hexdigest()


# The md5 named in bitmessageqt/utils.py's comment as the reference
# identicon input, plus a second unrelated code as a negative control.
REFERENCE_CODE = 0x3fd4bf901b9d4ea1394f0fb358725b28
OTHER_CODE = 0x0123456789abcdef0123456789abcdef

DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "data", "qidenticon")

#: name -> (code, size, twoColor). Reference PNGs live in DATA_DIR and were
#: generated from the Qt4-equivalent pen. Regenerate with:
#:
#:   QT_QPA_PLATFORM=offscreen uv run python -c "
#:   import sys; sys.path.insert(0, 'src')
#:   from PyQt6 import QtWidgets; QtWidgets.QApplication([])
#:   import qidenticon
#:   qidenticon.render_identicon(CODE, SIZE, TWO, 255, 0).save(PATH, 'PNG')"
#:
#: ...and say in the commit message why the rendering legitimately changed.
CASES = {
    "ref48": (REFERENCE_CODE, 48, False),
    "ref48two": (REFERENCE_CODE, 48, True),
    "ref16": (REFERENCE_CODE, 16, False),
    "alt48": (OTHER_CODE, 48, False),
}

#: Identicons are flat-filled polygons with no text, so a correct render is
#: pixel-exact on any Qt build. The tolerance exists only to absorb a
#: hypothetical antialiasing tweak -- it is far below the 20-40% that any
#: real geometry or colour regression produces.
TOLERANCE = 0.01


def _fraction_differing(rendered, reference_path):
    """Fraction of pixels that differ from the checked-in reference."""
    from PyQt6 import QtGui  # pylint: disable=import-error
    reference = QtGui.QImage(reference_path)
    assert not reference.isNull(), reference_path
    image = rendered.toImage().convertToFormat(reference.format())
    assert (image.width(), image.height()) \
        == (reference.width(), reference.height()), "size changed"
    differing = sum(
        1
        for y in range(image.height())
        for x in range(image.width())
        if image.pixel(x, y) != reference.pixel(x, y)
    )
    return differing / float(image.width() * image.height())


@pytest.mark.parametrize("name", sorted(CASES))
def test_identicon_matches_its_golden_reference(qt_app, name):
    """The actual parity guard: pixels must match the checked-in render.

    An earlier version of this file deliberately shipped *no* pixel
    reference, reasoning that a hash would pin this environment's Qt build.
    A mutation run demolished that: eight of nine mutants survived,
    including five that repaint 20-40% of every avatar -- ignoring the
    ``invert`` flag, reversing the rotation order, rotating the corner or
    side patch positions, and shifting the background fill. The file was
    named "golden vectors" and contained no golden vector.

    A reference image with a tolerance keeps the Qt-portability property
    the old reasoning was actually after, while still failing on any real
    rendering change.
    """
    import qidenticon
    code, size, two_colour = CASES[name]
    rendered = qidenticon.render_identicon(code, size, two_colour, 255, 0)
    fraction = _fraction_differing(
        rendered, os.path.join(DATA_DIR, name + ".png"))
    assert fraction <= TOLERANCE, (
        "%s: %.1f%% of pixels differ from the golden reference "
        "(tolerance %.1f%%)" % (name, fraction * 100, TOLERANCE * 100))


def test_reference_identicon_is_stable(qt_app):
    """Same code, same parameters -> byte-identical pixels, every time.

    Weak on its own -- it passes for any deterministic renderer, including
    a wrong one -- so it only means anything alongside the golden
    comparison above.
    """
    import qidenticon
    first = _digest(qidenticon.render_identicon(REFERENCE_CODE, 48, False, 255, 0))
    second = _digest(qidenticon.render_identicon(REFERENCE_CODE, 48, False, 255, 0))
    assert first == second


def test_distinct_codes_render_differently(qt_app):
    """Negative control: the fingerprint must actually discriminate."""
    import qidenticon
    a = _digest(qidenticon.render_identicon(REFERENCE_CODE, 48, False, 255, 0))
    b = _digest(qidenticon.render_identicon(OTHER_CODE, 48, False, 255, 0))
    assert a != b


def test_nopen_is_the_qt4_cosmetic_pen_not_penstyle_nopen(qt_app):
    """
    The pen that draws patch outlines must stay the Qt4 width-0 cosmetic
    pen. Rewriting it to ``QPen(Qt.PenStyle.NoPen)`` -- which is what the
    variable name suggests -- silently restyles every avatar in the app.

    This asserts the *observable consequence*, not the source text: render
    with the current code and with an explicit Qt.PenStyle.NoPen build of
    the same function, and require that they differ. If someone "fixes"
    the pen, the two converge and this fails.
    """
    from PyQt6 import QtCore, QtGui  # noqa: F401  (used by the exec'd source)
    import qidenticon

    source = open(qidenticon.__file__).read()
    assert "QtGui.QPen(QtGui.QBrush(foreColor), 0)" in source, (
        "the width-0 cosmetic pen was replaced; see this test's docstring")

    restyled = source.replace(
        "QtGui.QPen(QtGui.QBrush(foreColor), 0)",
        "QtGui.QPen(QtCore.Qt.PenStyle.NoPen)")
    assert restyled != source
    namespace = {}
    exec(compile(restyled, "qidenticon_penstyle_nopen", "exec"), namespace)

    current = _digest(qidenticon.render_identicon(REFERENCE_CODE, 48, False, 255, 0))
    other = _digest(namespace["render_identicon"](REFERENCE_CODE, 48, False, 255, 0))
    assert current != other, (
        "Qt.PenStyle.NoPen now renders the same as the width-0 cosmetic pen; "
        "if Qt changed, re-derive which one matches PyQt4")


def test_penwidth_pads_the_image(qt_app):
    """penwidth widens the rendered pixmap; the default path passes 0."""
    import qidenticon
    plain = qidenticon.render_identicon(REFERENCE_CODE, 16, False, 255, 0)
    padded = qidenticon.render_identicon(REFERENCE_CODE, 16, False, 255, 4)
    assert padded.width() > plain.width()
    assert padded.height() > plain.height()


def test_two_colour_mode_differs(qt_app):
    """twoColor is a real parameter, not a no-op."""
    import qidenticon
    one = _digest(qidenticon.render_identicon(REFERENCE_CODE, 48, False, 255, 0))
    two = _digest(qidenticon.render_identicon(REFERENCE_CODE, 48, True, 255, 0))
    assert one != two
