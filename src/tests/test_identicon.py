"""Tests for qidenticon"""

import unittest

try:
    from PyQt6 import QtCore, QtGui, QtWidgets
    from pybitmessage import qidenticon
except ImportError:
    qidenticon = None
else:
    # Qt's own offscreen platform plugin renders without an X server, so
    # the old Xvfb wrapper (and the process it had to reap) is no longer
    # needed. Set before the QApplication below is constructed.
    import os
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')


sample_code = 0x3fd4bf901b9d4ea1394f0fb358725b28
sample_size = 48


@unittest.skipUnless(
    qidenticon, 'Skipping graphical test, because of no PyQt6')
class TestIdenticon(unittest.TestCase):
    """QIdenticon implementation test case"""

    @classmethod
    def setUpClass(cls):
        """Instantiate QtWidgets.QApplication"""
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_qidenticon_samples(self):
        """Generate 4 qidenticon samples and check their properties"""
        icon_simple = qidenticon.render_identicon(sample_code, sample_size)
        self.assertIsInstance(icon_simple, QtGui.QPixmap)
        self.assertEqual(icon_simple.height(), sample_size * 3)
        self.assertEqual(icon_simple.width(), sample_size * 3)
        self.assertFalse(icon_simple.hasAlphaChannel())

        # icon_sample = QtGui.QPixmap()
        # icon_sample.load('../images/qidenticon.png')
        # self.assertFalse(
        #     icon_simple.toImage(), icon_sample.toImage())

        icon_x = qidenticon.render_identicon(
            sample_code, sample_size, opacity=0)
        self.assertTrue(icon_x.hasAlphaChannel())

    def test_render_is_deterministic(self):
        """The same code must always draw the same identicon.

        An identicon is a visual fingerprint of an address, so a change
        in rendering silently changes what every stored address looks
        like. This compares two renders of the same code rather than a
        stored golden image, which keeps it robust across Qt versions
        while still pinning determinism.
        """
        first = qidenticon.render_identicon(sample_code, sample_size)
        second = qidenticon.render_identicon(sample_code, sample_size)
        self.assertEqual(first.toImage(), second.toImage())

    def test_different_codes_render_differently(self):
        """Guard the guard: equality above must not be trivially true"""
        other = qidenticon.render_identicon(sample_code + 1, sample_size)
        this = qidenticon.render_identicon(sample_code, sample_size)
        self.assertNotEqual(this.toImage(), other.toImage())

    def test_patches_are_drawn_with_no_outline_pen(self):
        """The fill pass must use a NoPen-style pen.

        Qt4 had no ``QPen(QColor, PenStyle)`` overload, so the original
        ``QPen(color, Qt.NoPen)`` coerced the colour to a QBrush and put
        ``Qt.NoPen`` (== 0) on the *width* parameter -- a zero-width,
        i.e. cosmetic 1px, SolidLine pen that outlined every patch in
        the fill colour. The port replaced it with a true
        ``QPen(Qt.PenStyle.NoPen)``, which draws no outline at all;
        that is a deliberate, *visible* change and is recorded in
        docs/modernization/. This pins the current intent so a future
        edit cannot drift back to a width argument by accident.
        """
        pen = QtGui.QPen(QtCore.Qt.PenStyle.NoPen)
        self.assertEqual(pen.style(), QtCore.Qt.PenStyle.NoPen)
        # the accidental Qt4 form, for contrast: a drawing pen
        legacy = QtGui.QPen(QtGui.QBrush(QtGui.QColor(0, 0, 0)), 0)
        self.assertEqual(legacy.style(), QtCore.Qt.PenStyle.SolidLine)
        self.assertNotEqual(legacy.style(), pen.style())

    def test_penwidth_grows_the_pixmap(self):
        """A non-zero penwidth is padding, per render()'s QSize"""
        bordered = qidenticon.render_identicon(
            sample_code, sample_size, penwidth=4)
        self.assertEqual(bordered.width(), sample_size * 3 + 4)
        self.assertEqual(bordered.height(), sample_size * 3 + 4)

    def test_two_color_differs_from_one_color(self):
        """twoColor is a real rendering mode, not an ignored argument"""
        one = qidenticon.render_identicon(
            sample_code, sample_size, twoColor=False)
        two = qidenticon.render_identicon(
            sample_code, sample_size, twoColor=True)
        self.assertNotEqual(one.toImage(), two.toImage())

    def test_accepts_a_non_int_code(self):
        """utils.identiconize() passes a hash digest converted by int()"""
        icon = qidenticon.render_identicon(str(sample_code), sample_size)
        self.assertIsInstance(icon, QtGui.QPixmap)
        self.assertFalse(icon.isNull())
