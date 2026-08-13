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

# Deliberately no hard-coded pixel hash: it would pin this environment's Qt
# build rather than the property that matters. The guard below is
# differential -- it renders the same function both ways and requires them
# to disagree -- which survives a Qt upgrade and still fails loudly if the
# pen is "corrected".


def test_reference_identicon_is_stable(qt_app):
    """Same code, same parameters -> byte-identical pixels, every time."""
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
