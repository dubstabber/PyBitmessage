"""
Regression tests for ``bitmessageqt.addressvalidator``.

Two contracts are pinned here, both of which fail *silently* under the
checks a port normally runs (import the module, construct the object):

**1. Qt6 widened the ``QValidator.validate()`` reimplementation
contract.**  Qt4 wanted ``(State, int)``; Qt6 wants ``(State, str, int)``
-- the possibly fixed-up input comes back too.  Returning the old
2-tuple raises nothing at import, nothing at construction, and nothing
when Python calls ``validate()`` directly.  It only fails when *Qt*
calls it, i.e. on the first keystroke into the QLineEdit, and it does
not raise there either: it aborts the interpreter with SIGABRT
(``TypeError: invalid result from ...validate()``, exit 134).  So
:func:`test_typing_into_the_widget_does_not_abort` drives a real
QLineEdit rather than calling ``validate()`` itself.

**2. The chan passphrase crosses the daemon boundary as bytes.**  Under
PyQt4 ``QLineEdit.text().toUtf8()`` yielded a QByteArray that behaved as
bytes; under PyQt6 ``.text()`` is already ``str``.  The address
generator hashes the passphrase directly
(``highlevelcrypto.deterministic_keys`` does ``passphrase + nonce``), so
it is the sole input that determines the chan address -- while the
*label* beside it on the same queue tuple must stay ``str``.  Getting
that pair backwards produces a wrong chan address with no error
anywhere, which is why the exact utf-8 bytes are asserted for a
non-ascii passphrase.  ``src/api.py`` (``HandleCreateChan`` /
``HandleJoinChan``) is the reference implementation.
"""
import os
import sys
import types

import pytest

try:
    import PyQt6  # noqa: F401  pylint: disable=unused-import
    HAVE_PYQT = True
except ImportError:
    HAVE_PYQT = False

pytestmark = pytest.mark.skipif(not HAVE_PYQT, reason="needs the 'qt' extra")

# No X server in CI; must be set before the QApplication is built.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))
PKG_DIR = os.path.join(REPO_ROOT, "src", "bitmessageqt")

# A valid v4 address that is deliberately *not* one of our identities, so
# validate() reaches the generator branch instead of the "already present
# as one of your identities" early return.
OTHER_ADDRESS = "BM-2cVYYrhaY5Gbi3KqrX9Eae2NRNrkfrhCSA"
# Non-ascii on purpose: 'ä' is one codepoint but two utf-8 bytes, so a
# str/bytes mix-up cannot hide behind an ascii-only fixture.
PASSPHRASE = u"p\xe4ssphrase"


def _stub_package():
    """Make ``bitmessageqt`` importable without running its ``__init__``

    The package ``__init__`` builds the whole main window; a unit test of
    one validator has no business dragging that in (and during the
    PyQt4->PyQt6 port it does not import at all).  An empty module that
    still carries ``__path__`` lets the submodule import for real.
    """
    if "bitmessageqt" in sys.modules:
        return
    pkg = types.ModuleType("bitmessageqt")
    pkg.__path__ = [PKG_DIR]
    pkg.__package__ = "bitmessageqt"
    sys.modules["bitmessageqt"] = pkg


@pytest.fixture(scope="module")
def qt_app():
    """A process-wide QApplication (Qt allows only one)"""
    from PyQt6 import QtWidgets

    yield QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


@pytest.fixture
def validators(qt_app):  # pylint: disable=unused-argument,redefined-outer-name
    """An address/passphrase validator pair wired to real widgets

    Mirrors how ``NewChanDialog`` builds them: each validator watches one
    line edit and reads the other, and both share the feedback label and
    the button box.
    """
    from PyQt6 import QtWidgets

    _stub_package()
    from bitmessageqt.addressvalidator import (
        AddressValidator, PassPhraseValidator)

    import queues

    while not queues.addressGeneratorQueue.empty():
        queues.addressGeneratorQueue.get()

    box = QtWidgets.QDialogButtonBox(
        QtWidgets.QDialogButtonBox.StandardButton.Ok)
    address = QtWidgets.QLineEdit()
    passphrase = QtWidgets.QLineEdit()
    feedback = QtWidgets.QLabel()

    address.setValidator(
        AddressValidator(address, passphrase, feedback, box, False))
    passphrase.setValidator(
        PassPhraseValidator(passphrase, address, feedback, box, False))

    yield types.SimpleNamespace(
        address=address, passphrase=passphrase, feedback=feedback, box=box)

    while not queues.addressGeneratorQueue.empty():
        queues.addressGeneratorQueue.get()


# --- contract 1: the validate() return shape --------------------------------


def test_validate_returns_a_three_tuple_when_passphrase_is_empty(validators):
    """The early 'no chan name' return still has to be a 3-tuple"""
    from PyQt6 import QtGui

    result = validators.address.validator().validate("", 0)

    assert len(result) == 3, result
    assert result[0] is QtGui.QValidator.State.Intermediate
    assert result[1] == "" and result[2] == 0


def test_validate_returns_a_three_tuple_for_an_invalid_address(validators):
    """...and so does the 'address is not valid' return"""
    from PyQt6 import QtGui

    validators.passphrase.setText(PASSPHRASE)
    validators.address.setText("BM-thisisnotanaddress")

    result = validators.address.validator().validate("BM-thisisnotanaddress", 4)

    assert len(result) == 3, result
    assert result[0] is QtGui.QValidator.State.Intermediate
    assert result[2] == 4


def test_validate_returns_the_input_string_unmodified(validators):
    """This validator never fixes up the text, so it hands ``s`` back"""
    validators.passphrase.setText(PASSPHRASE)

    result = validators.passphrase.validator().validate(PASSPHRASE, 3)

    assert result[1] == PASSPHRASE
    assert result[2] == 3


def test_typing_into_the_widget_does_not_abort(validators):
    """
    Qt -- not Python -- calling validate() is what a 2-tuple kills.

    A wrong arity here does not raise: it aborts the interpreter, so the
    assertion below is really just "we are still running".
    """
    validators.passphrase.insert("abc")
    validators.address.insert("BM-")

    assert validators.passphrase.text() == "abc"
    assert validators.address.text() == "BM-"


# --- contract 2: the daemon str/bytes boundary ------------------------------


def test_createchan_request_puts_a_bytes_passphrase_and_a_str_label(
        validators):
    """No address typed -> createChan, with the label as text"""
    import queues
    from bitmessageqt.utils import str_chan

    validators.passphrase.setText(PASSPHRASE)
    validators.passphrase.validator().validate(PASSPHRASE, 0)

    command, version, stream, label, passphrase, live = \
        queues.addressGeneratorQueue.get(timeout=5)

    assert command == "createChan"
    assert (version, stream, live) == (4, 1, False)
    assert isinstance(label, str)
    assert label == str_chan + " " + PASSPHRASE
    assert isinstance(passphrase, bytes)
    assert passphrase == PASSPHRASE.encode("utf-8")
    # spelled out, so a change to the fixture cannot quietly weaken this
    assert passphrase == b"p\xc3\xa4ssphrase"


def test_joinchan_request_puts_a_bytes_passphrase_and_a_str_label(validators):
    """An address typed -> joinChan, address and label both text"""
    import queues
    from bitmessageqt.utils import str_chan

    validators.address.setText(OTHER_ADDRESS)
    validators.passphrase.setText(PASSPHRASE)
    validators.address.validator().validate(OTHER_ADDRESS, 0)

    command, address, label, passphrase, live = \
        queues.addressGeneratorQueue.get(timeout=5)

    assert command == "joinChan"
    assert address == OTHER_ADDRESS and isinstance(address, str)
    assert isinstance(label, str)
    assert label == "{} {}".format(str_chan, PASSPHRASE)
    assert isinstance(passphrase, bytes)
    assert passphrase == PASSPHRASE.encode("utf-8")
    assert live is False


def test_the_label_is_not_the_repr_of_the_passphrase_bytes(validators):
    """
    Guards the specific mix-up this port could produce.

    ``str(some_bytes)`` yields ``"b'...'"``; if the label were built from
    the encoded passphrase it would read ``[chan] b'p\\xc3\\xa4ssphrase'``
    and the chan would be created under a mangled name.
    """
    import queues

    validators.passphrase.setText(PASSPHRASE)
    validators.passphrase.validator().validate(PASSPHRASE, 0)

    label = queues.addressGeneratorQueue.get(timeout=5)[3]

    assert "\\x" not in label
    assert not label.endswith("'")
    assert PASSPHRASE in label
