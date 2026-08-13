# GUI Port — Shared Contracts (authoritative)

> **Every agent on the PyQt4→PyQt6 / Python2→3 GUI port builds to this document.**
> It is the single source of truth for idioms, names, and boundaries. If you need
> to deviate, **message the lead first** — the lead updates this file and notifies
> everyone. Do not silently diverge.
>
> Companion documents: `docs/modernization/PLAN.md` (project goals, traps),
> `docs/modernization/gui-port-plan.md` (ownership, coordination order).
>
> Everything below marked *verified* was checked by introspecting the **installed
> PyQt6 6.11.0 / Qt 6.11.1** in this repo's `uv` environment, not from memory.

---

## Contract 0 — scope, ownership, and the hard boundary

**In scope:** `src/bitmessageqt/**`, `src/tr.py`, `src/qidenticon.py`,
`src/depends.py` (PyQt version probe), `src/plugins/menu_qrcode.py`,
`src/bitmessageqt/tests/**`, `src/tests/core.py`, `src/tests/test_identicon.py`,
`tests/regression/test_checkdeps.py`, and the `qt` extra in `pyproject.toml`.

*(Corrected 2026-08-13: the identicon test is `src/tests/test_identicon.py`, in
the project's original suite — not `tests/test_identicon.py`. `tests/pytest.ini`
sets `testpaths = regression`, so `uv run pytest tests/` never collected it and
its `from PyQt5 import …` has been dead-skipped rather than green.
`src/build_osx.py` left this scope entirely: it moved to
`packages/unmaintained/osxpackage/`. `src/tests/core.py` joined it — making
`bitmessageqt.tests` importable turned a dead Xvfb branch there live.)*

**Out of scope — do not edit:** every daemon module (`api.py`, `protocol.py`,
`class_*.py`, `network/`, `pyelliptic/`, `helper_*.py`, `queues.py`, `state.py`,
`shared.py`, `bmconfigparser.py`, `addresses.py`, `paths.py`, `l10n.py`,
`defaults.py`, `version.py`, `singleinstance.py`, `bitmessagemain.py`). The GUI
**consumes** them read-only.

**The wire is untouchable.** Nothing in this port may change a byte that is
serialized to the network or fed to proof-of-work. If a change starts to reach
serialization, PoW, or daemon state: **stop and message the lead.**

**Headless-first.** The daemon must keep running with nothing consuming
`queues.UISignalQueue`. No GUI call may block a daemon thread.

**Lead-owned / serialized files** (never edited by a parcel agent):
`src/tr.py`, `src/qidenticon.py`, `src/depends.py`, `pyproject.toml`,
`bitmessageqt/widgets.py`, `bitmessageqt/utils.py`, `bitmessageqt/settingsmixin.py`,
`bitmessageqt/retranslateui.py`, `bitmessageqt/uisignaler.py`,
`bitmessageqt/foldertree.py`, `bitmessageqt/account.py`.

---

## Contract 1 — Qt idiom + Python 3

### 1.1 Import layout

```python
from PyQt6 import QtCore, QtGui, QtWidgets      # the standard three
from PyQt6 import uic                           # widgets.py only
from PyQt6.QtNetwork import QLocalSocket, QLocalServer   # __init__.py only
from PyQt6.QtCore import QThread, pyqtSignal    # uisignaler.py
```

A file that only needs one module imports only that one. There is **no**
`from PyQt6.Qt import *` aggregating module in PyQt6.

### 1.2 Class → module table (*verified against PyQt6 6.11.0*)

`QtGui` → `QtWidgets` is **not** a blind rename. Use this table.

**Moves `QtGui` → `QtWidgets`** (every class the old code touches):

```
QAbstractItemView  QApplication      QComboBox        QCompleter
QDialog            QDialogButtonBox  QFileDialog      QFontDialog
QFrame             QGridLayout       QHBoxLayout      QHeaderView
QLabel             QLineEdit         QMainWindow      QMenu
QMenuBar           QMessageBox       QPushButton      QSizePolicy
QSlider            QSplitter         QStatusBar       QStyleFactory
QSystemTrayIcon    QTabWidget        QTableWidget     QTableWidgetItem
QTextBrowser       QTextEdit         QToolBar         QTreeWidget
QTreeWidgetItem    QVBoxLayout       QWidget          QWizard
QWizardPage
```

**Stays in `QtGui`** (do *not* move these to `QtWidgets`):

```
QBrush   QColor    QDesktopServices  QFont      QFontMetrics  QIcon
QImage   QIntValidator  QPainter     QPalette   QPen          QPixmap
QTextCursor  QValidator
```

**Moved *into* `QtGui`** in Qt6 (were `QtGui` in Qt4 too — keep them there):

```
QAction   QShortcut
```

**Moved to `QtCore`:** `QStringListModel` (was `QtGui.QStringListModel` in Qt4).

**Gone entirely — needs a decision, not a rename:**

| Qt4 | Qt6 replacement |
|---|---|
| `QtGui.QSound` | **removed.** Use `QtMultimedia.QSoundEffect` (see §1.7) |
| `QtCore.QString` | `str` |
| `QtCore.QRegExp` | `QtCore.QRegularExpression` |
| `QtCore.QVariant` | still exists, but **do not use it**; model `data()` returns the native Python object |
| `QtCore.QObject.connect` / `QtCore.SIGNAL` | new-style signals (§1.4) |
| `QtGui.QApplication.UnicodeUTF8` | removed — drop the argument |
| `QtCore.QCoreApplication.CodecForTr` | removed — drop the argument |
| `QtCore.QLibraryInfo.location(...)` | `QtCore.QLibraryInfo.path(...)` |
| `qApp` | `QtWidgets.QApplication.instance()` |

### 1.3 Scoped enums — the complete verified mapping for this codebase

Every named enum is a Python `Enum` subclass in PyQt6; unscoped access raises
`AttributeError`. This table was generated by introspecting PyQt6 against every
enum access in `src/bitmessageqt/`. **Use it verbatim.**

```
QtCore.Qt.AlignLeft            -> QtCore.Qt.AlignmentFlag.AlignLeft
QtCore.Qt.AlignRight           -> QtCore.Qt.AlignmentFlag.AlignRight
QtCore.Qt.AscendingOrder       -> QtCore.Qt.SortOrder.AscendingOrder
QtCore.Qt.DescendingOrder      -> QtCore.Qt.SortOrder.DescendingOrder
QtCore.Qt.CaseInsensitive      -> QtCore.Qt.CaseSensitivity.CaseInsensitive
QtCore.Qt.ControlModifier      -> QtCore.Qt.KeyboardModifier.ControlModifier
QtCore.Qt.NoModifier           -> QtCore.Qt.KeyboardModifier.NoModifier
QtCore.Qt.ShiftModifier        -> QtCore.Qt.KeyboardModifier.ShiftModifier
QtCore.Qt.CustomContextMenu    -> QtCore.Qt.ContextMenuPolicy.CustomContextMenu
QtCore.Qt.DecorationRole       -> QtCore.Qt.ItemDataRole.DecorationRole
QtCore.Qt.DisplayRole          -> QtCore.Qt.ItemDataRole.DisplayRole
QtCore.Qt.EditRole             -> QtCore.Qt.ItemDataRole.EditRole
QtCore.Qt.FontRole             -> QtCore.Qt.ItemDataRole.FontRole
QtCore.Qt.ForegroundRole       -> QtCore.Qt.ItemDataRole.ForegroundRole
QtCore.Qt.ToolTipRole          -> QtCore.Qt.ItemDataRole.ToolTipRole
QtCore.Qt.UserRole             -> QtCore.Qt.ItemDataRole.UserRole
QtCore.Qt.Horizontal           -> QtCore.Qt.Orientation.Horizontal
QtCore.Qt.Vertical             -> QtCore.Qt.Orientation.Vertical
QtCore.Qt.ItemIsEditable       -> QtCore.Qt.ItemFlag.ItemIsEditable
QtCore.Qt.ItemIsEnabled        -> QtCore.Qt.ItemFlag.ItemIsEnabled
QtCore.Qt.ItemIsSelectable     -> QtCore.Qt.ItemFlag.ItemIsSelectable
QtCore.Qt.Key_C/_Delete/_F/_N/_P/_R -> QtCore.Qt.Key.Key_C  (etc.)
QtCore.Qt.LeftButton           -> QtCore.Qt.MouseButton.LeftButton
QtCore.Qt.MatchCaseSensitive   -> QtCore.Qt.MatchFlag.MatchCaseSensitive
QtCore.Qt.MatchExactly         -> QtCore.Qt.MatchFlag.MatchExactly
QtCore.Qt.MatchFixedString     -> QtCore.Qt.MatchFlag.MatchFixedString
QtCore.Qt.NoBrush              -> QtCore.Qt.BrushStyle.NoBrush
QtCore.Qt.SolidPattern         -> QtCore.Qt.BrushStyle.SolidPattern
QtCore.Qt.WA_DeleteOnClose     -> QtCore.Qt.WidgetAttribute.WA_DeleteOnClose
QtCore.Qt.WindowActive         -> QtCore.Qt.WindowState.WindowActive
QtCore.Qt.WindowMinimized      -> QtCore.Qt.WindowState.WindowMinimized
QtCore.QEvent.LanguageChange       -> QtCore.QEvent.Type.LanguageChange
QtCore.QEvent.WindowStateChange    -> QtCore.QEvent.Type.WindowStateChange
QtCore.QEventLoop.AllEvents        -> QtCore.QEventLoop.ProcessEventsFlag.AllEvents
QtCore.QLibraryInfo.TranslationsPath -> QtCore.QLibraryInfo.LibraryPath.TranslationsPath
QtCore.QSettings.NativeFormat      -> QtCore.QSettings.Format.NativeFormat

QtGui.QAbstractItemView.ExtendedSelection -> QtWidgets.QAbstractItemView.SelectionMode.ExtendedSelection
QtGui.QAbstractItemView.SingleSelection   -> QtWidgets.QAbstractItemView.SelectionMode.SingleSelection
QtGui.QAbstractItemView.NoEditTriggers    -> QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers
QtGui.QAbstractItemView.SelectRows        -> QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows
QtGui.QComboBox.AdjustToContents      -> QtWidgets.QComboBox.SizeAdjustPolicy.AdjustToContents
QtGui.QComboBox.InsertAlphabetically  -> QtWidgets.QComboBox.InsertPolicy.InsertAlphabetically
QtGui.QCompleter.PopupCompletion      -> QtWidgets.QCompleter.CompletionMode.PopupCompletion
QtGui.QDialog.Accepted                -> QtWidgets.QDialog.DialogCode.Accepted
QtGui.QDialog.Rejected                -> QtWidgets.QDialog.DialogCode.Rejected
QtGui.QDialogButtonBox.Ok             -> QtWidgets.QDialogButtonBox.StandardButton.Ok
QtGui.QFrame.Sunken                   -> QtWidgets.QFrame.Shadow.Sunken
QtGui.QHeaderView.ResizeToContents    -> QtWidgets.QHeaderView.ResizeMode.ResizeToContents
QtGui.QMessageBox.Yes/No/Ok/Cancel    -> QtWidgets.QMessageBox.StandardButton.Yes (etc.)
QtGui.QSizePolicy.Expanding           -> QtWidgets.QSizePolicy.Policy.Expanding
QtGui.QSizePolicy.Fixed               -> QtWidgets.QSizePolicy.Policy.Fixed
QtGui.QSizePolicy.MinimumExpanding    -> QtWidgets.QSizePolicy.Policy.MinimumExpanding
QtGui.QSystemTrayIcon.Trigger         -> QtWidgets.QSystemTrayIcon.ActivationReason.Trigger
QtGui.QTabWidget.North                -> QtWidgets.QTabWidget.TabPosition.North
QtGui.QTabWidget.Rounded              -> QtWidgets.QTabWidget.TabShape.Rounded
QtGui.QTextEdit.FixedPixelWidth       -> QtWidgets.QTextEdit.LineWrapMode.FixedPixelWidth

QtGui.QFont.Bold          -> QtGui.QFont.Weight.Bold
QtGui.QIcon.Normal        -> QtGui.QIcon.Mode.Normal
QtGui.QIcon.Selected      -> QtGui.QIcon.Mode.Selected
QtGui.QIcon.Off           -> QtGui.QIcon.State.Off
QtGui.QImage.Format_ARGB32-> QtGui.QImage.Format.Format_ARGB32
QtGui.QImage.Format_RGB16 -> QtGui.QImage.Format.Format_RGB16
QtCore.Qt.white / Qt.black-> QtCore.Qt.GlobalColor.white / .black
QtCore.Qt.AlignVCenter    -> QtCore.Qt.AlignmentFlag.AlignVCenter
QtGui.QFont.Weight.Bold   -> pass the ENUM to setWeight(), never the int 75
QtGui.QPalette.Active     -> QtGui.QPalette.ColorGroup.Active
QtGui.QPalette.Inactive   -> QtGui.QPalette.ColorGroup.Inactive
QtGui.QPalette.Disabled   -> QtGui.QPalette.ColorGroup.Disabled
QtGui.QPalette.ButtonText -> QtGui.QPalette.ColorRole.ButtonText
QtGui.QTextCursor.End         -> QtGui.QTextCursor.MoveOperation.End
QtGui.QTextCursor.MoveAnchor  -> QtGui.QTextCursor.MoveMode.MoveAnchor
QtGui.QValidator.Acceptable   -> QtGui.QValidator.State.Acceptable
QtGui.QValidator.Intermediate -> QtGui.QValidator.State.Intermediate

QtNetwork.QLocalSocket.ConnectionRefusedError
    -> QtNetwork.QLocalSocket.LocalSocketError.ConnectionRefusedError
QtGui.QSystemTrayIcon.showMessage(title, msg, 1, 2000)
    -> QtWidgets.QSystemTrayIcon.showMessage(
           title, msg, QtWidgets.QSystemTrayIcon.MessageIcon.Information, 2000)
       # the 3rd argument is now a scoped enum; a bare int is REJECTED
```

Still fine in Qt6, in case a parcel assumed otherwise (verified):
`QToolBar.addAction(text, callable)` and `QMenu.addAction(text, callable)` both
survive, and the Contract-1.9 grandparent skip constructs correctly on a
`QMainWindow` subclass.

**Combining flags** still works (`Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled`)
and yields the flag type. Comparing an int to a scoped enum is **False** in
PyQt6 — if you need the int, use `.value`.

If you hit an enum not in this table, resolve it by introspection, do not guess:

```bash
uv run python -c "
from PyQt6 import QtCore, QtGui, QtWidgets
import enum
cls = QtWidgets.QSomething
for a in dir(cls):
    s = getattr(cls, a, None)
    if isinstance(s, type) and issubclass(s, enum.Enum) and hasattr(s, 'MEMBER'):
        print(a)"
```

Then tell the lead so it lands in this table.

### 1.4 Signals → new-style

`QtCore.SIGNAL` and `QtCore.QObject.connect(...)` **do not exist** in PyQt6, so a
missed conversion is a loud `AttributeError` at wiring time. Convert:

```python
# old
QtCore.QObject.connect(self.pushButton, QtCore.SIGNAL("clicked()"), self.click)
# new
self.pushButton.clicked.connect(self.click)
```

```python
# old, custom signal
self.emit(SIGNAL("myThing(PyQt_PyObject)"), payload)
# new
class Foo(QtCore.QObject):
    myThing = QtCore.pyqtSignal(object)
    ...
    self.myThing.emit(payload)
```

Rules:
- Custom-signal payloads are **`object`**, never `PyQt_PyObject`.
- Keep signal *names* identical — this is a mechanism swap, not a redesign.
- Auto-connect-by-name (`on_<obj>_<signal>`) still works via
  `QtCore.QMetaObject.connectSlotsByName`; do not hand-connect a slot that is
  already auto-connected or it fires twice.
- `@QtCore.pyqtSlot(...)` only where a specific overload must be selected.

### 1.5 Removed Qt methods

| old | new |
|---|---|
| `dialog.exec_()` | `dialog.exec()` |
| `printer.print_()` | `printer.print()` |
| `QFileDialog.getOpenFileName(...)` returns a path | returns **`(path, selectedFilter)`** — unpack it |
| `QFileDialog.getSaveFileName(...)` | same tuple change |
| `QFontDialog.getFont(...)` | returns `(QFont, bool)` (unchanged, but check the call) |
| `QVariant.toPyObject()` / `.toString()` / `.toByteArray()` | delete the call; the value is already a Python object |
| `x.text().toUtf8()` | `x.text()` — already `str` (see §1.6) |
| `QApplication.translate(ctx, txt, None, QApplication.UnicodeUTF8)` | `QApplication.translate(ctx, txt)` |
| `item.setTextColor(color)` on a **`QTableWidgetItem`** | `item.setForeground(color)` (takes a `QColor` directly). *`QTextEdit.setTextColor` still exists — this is the item-view one only.* |
| `header.setResizeMode(...)` | `header.setSectionResizeMode(...)` |
| `event.orientation()` / `event.delta()` on a `QWheelEvent` | `event.angleDelta().y()` (non-zero ⇒ vertical; sign ⇒ direction) |
| `url.hasQueryItem(k)` / `url.queryItemValue(k)` | `QtCore.QUrlQuery(url).hasQueryItem(k)` / `.queryItemValue(k, QtCore.QUrl.ComponentFormattingOption.FullyDecoded)` — the formatting option is needed to match Qt4's percent-decoded return |
| `def __init__(self, parent=0)` | `parent=None`. **`0` is a hard `TypeError`** in PyQt6 (`argument 1 has unexpected type 'int'`), not a silent no-op |
| bare `QApplication.translate(...).arg(...)` | `tr._translate(...).arg(...)` — only `_translate` returns the `.arg()`-capable `TranslatedString` (Contract 6); the bare Qt call returns a plain `str` and `.arg()` is an `AttributeError` |

#### `QMessageBox.question(parent, title, text, Yes, No)` — RETRACTED

**This entry was wrong. It is kept, corrected, as a worked example of a bad
measurement.**

It originally claimed the Qt4 two-button form renders a single Yes button with no
escape, citing:

```
buttons=Yes      -> ['&Yes']          escapeButton() -> None
buttons=Yes|No   -> ['&Yes', '&No']
```

That evidence is real but it measures the **4-argument** call — `buttons=Yes`
with *no* `defaultButton` — which is a different overload from the 5-argument Qt4
form it was used to condemn. Measured properly, on PyQt6 6.11 / Qt 6.11:

```
5-arg (Yes, No)      -> ['&Yes', '&No']  default '&No'   <- the "broken" form
4-arg (buttons=Yes)  -> ['&Yes']         default None    <- what was measured
5-arg (Yes|No, No)   -> ['&Yes', '&No']  default '&No'   <- the prescribed form
```

Qt6 still carries the Qt-4.0/4.1 source-compatibility branch in
`QMessageBox::showNewMessageBox`: when `defaultButton && !(buttons & defaultButton)`
it routes to `showOldMessageBox` and treats the two arguments as `button0`/`button1`.
So the old calls behaved **correctly**, and are indistinguishable from the
prescribed form on button texts, roles, icon, default, and the Escape/Enter return.

The 7 call sites were still rewritten to `(Yes | No, No)` and that change stays:
it is explicit, it does not depend on a deprecated compatibility shim, and it is
byte-identical in behaviour. But it is a **hardening**, not a bug fix, and the
port's history says so now.

#### `QFont.setWeight(<int>)` — a silent rescale

*(found by periphery, independently reproduced)*

Qt4's weight scale was 0–99 (`Bold == 75`); Qt6's is 1–1000 (`Bold == 700`).
PyQt6 **accepts a bare int without error**, so `setWeight(75)` ports "cleanly"
and renders near-Thin. Worse, it *clears* a preceding `setBold(True)`:

```
setBold(True); setWeight(75)                  -> weight=75  bold=False
setBold(True); setWeight(QFont.Weight.Bold)   -> weight=700 bold=True
```

Always pass the scoped enum. Unlike every other row in the enum table this one is
a **silent divergence, not an `AttributeError`** — the only `setWeight` in the
tree was `plugins/menu_qrcode.py:50`.

#### `QValidator.validate()` reimplementations — a process-abort, not an exception

*(found by dialogs-address, independently reproduced)*

PyQt4: `validate(input, pos) -> (State, int)`.
**PyQt6: `validate(input, pos) -> (State, str, int)`** — the possibly-fixed-up
string comes back too. Return the old 2-tuple and PyQt raises
`TypeError: invalid result from …validate()` **and aborts the process (exit 134)**.

The vicious part: it does not fail at import, at construction, or when *you* call
`validate()` from Python. It only fails when **Qt** calls it — i.e. the first
keystroke into the `QLineEdit`. `qtcheck.py` and "instantiate the dialog" both
pass, and it still dies in the user's hands. If you reimplement `validate()`,
return `(state, s, pos)` from **every** branch, including implicit `None`
fall-throughs, and exercise it by actually typing into the widget:

```python
le = QtWidgets.QLineEdit(); le.setValidator(v); le.insert('x')   # must survive
```

The only reimplementation in the tree is `addressvalidator.py`. `settings.py`
uses the built-in `QIntValidator`, which is unaffected.

#### `_translate`'s dead `encoding` slot — a silent pluralisation loss

*(found by dialogs-settings)*

Qt4 call sites read:

```python
_translate("networkstatus", "Processed %n public key(s).", None,
           QtCore.QCoreApplication.CodecForTr, state.numberOfPubkeysProcessed)
```

`CodecForTr` is removed. Deleting just that argument would have slid the plural
count into the old 4th parameter `encoding` and **silently stopped pluralising**
every counter. So `tr._translate` **dropped the dead slot**; the signature is now:

```python
_translate(context, text, disambiguation=None, n=None)
```

A leftover 5-argument call is now a loud `TypeError` instead of a silent
mistranslation. **Write the count as a keyword** — correct under either
signature:

```python
_translate("networkstatus", "Processed %n public key(s).", None,
           n=state.numberOfPubkeysProcessed)
```

All 12 affected sites are in `src/bitmessageqt/` (`networkstatus.py` ×5,
`__init__.py` ×6, `bitmessageui.py` ×1, `address_dialogs.py` ×1); no daemon
module passes ≥4 positional arguments. `bitmessageui.py` additionally defines its
own pyuic4 `_translate` shim built on `QApplication.UnicodeUTF8` — **delete the
shim and use `from tr import _translate`**, so the whole GUI shares one
implementation and gets `.arg()` (Contract 6) for free.

### 1.6 Python 2 → 3 (applies to *every* owned file, Qt or not)

| old | new |
|---|---|
| `unicode(x)` | `str(x)` |
| `unicode(x, 'utf-8')` where `x` is **bytes** | `x.decode('utf-8')` |
| `unicode(x, 'utf-8', 'ignore')` where `x` is already **`str`** | just `x` — **delete the wrapper** |
| `from cgi import escape` | `from html import escape` (`cgi` removed in 3.13) |
| `from Queue import Empty` | `from queue import Empty` |
| `from HTMLParser import HTMLParser` | `from html.parser import HTMLParser` |
| `from urllib import quote_plus` | `from urllib.parse import quote_plus` |
| `from urlparse import urlparse` | `from urllib.parse import urlparse` |
| `.iteritems()` / `.itervalues()` | `.items()` / `.values()` |
| `xrange(...)` | `range(...)` |
| `int / int` used as floor division | `int // int`. **Silent, not a crash** — `pointSize() * 100 / defaultFontPointSize` now yields a float and renders "Zoom level 108.333%". Audit every `/` whose operands are integers. |
| `super(SomeQtClass, self).__init__()` used as a *grandparent* skip | see §1.8 |

**Which values are already `str` in this codebase** (do not re-decode them):

- `config.get(...)`, `config.safeGet(...)` → `str` (configparser is text-mode)
- `sqlQuery(...)` results for `text` columns (`label`, `subject`, `address`,
  `folder`, …) → `str`; `blob`/`msgid`/`ackdata`-shaped columns → `bytes`
- every Qt getter: `QLineEdit.text()`, `QLabel.text()`, `QTableWidgetItem.text()`,
  `QComboBox.currentText()`, `QModelIndex.data(...)` → `str`

So `unicode(config.get(addr, 'label'), 'utf-8')` becomes **`config.get(addr, 'label')`**,
and `str(self.lineEdit.text().toUtf8())` becomes **`self.lineEdit.text()`**.

### 1.7 Sound — `QSound` is gone

`bitmessageqt/__init__.py` uses `QtGui.QSound.play` / `QtGui.QSound.isAvailable`.
`QSound` does not exist in Qt6.

**Decision:** use `QtMultimedia.QSoundEffect`, imported lazily and guarded, so a
Qt build without QtMultimedia degrades to silence rather than crashing the GUI:

```python
try:
    from PyQt6.QtMultimedia import QSoundEffect
except ImportError:
    QSoundEffect = None
```

`QSoundEffect` is object-based (not a static `play(path)`), and the object must
outlive the call — keep a reference on the window. `isAvailable()` has no
equivalent: treat "available" as `QSoundEffect is not None`.
`QSoundEffect` supports **`.wav` only**; the existing `sound.extensions`
(`wav`, `mp3`, `oga`) stay for file discovery, but non-wav playback is a
best-effort no-op. This is a UI nicety; it must never raise.

### 1.8 Intra-package imports must be **explicit relative**

`src/bitmessageqt/` is a package, and only `src/` goes on `sys.path`
(`pathmagic`). The old code used Python-2 implicit relative imports
(`import widgets`, `from utils import avatarize`) — **these do not resolve in
Python 3** and are a hard `ModuleNotFoundError`. Convert every import of a
sibling module in the package:

```python
import widgets                      ->  from . import widgets
from utils import avatarize         ->  from .utils import avatarize
from settings import getSOCKSProxyType  ->  from .settings import getSOCKSProxyType
import settingsmixin                ->  from . import settingsmixin
```

Imports of **top-level** `src/` modules stay absolute — `import queues`,
`from tr import _translate`, `from bmconfigparser import config`,
`from helper_sql import sqlQuery`, `import paths`, `import state`.

### 1.9 PyQt6 sip classes cooperate with the MRO — a mixin's `__init__` now runs

*(found by dialogs-address)*

In `class AddressDataDialog(QDialog, AddressCheckMixin)`, **PyQt6's
`QDialog.__init__` chains on to `AddressCheckMixin.__init__`**. PyQt4 never made
that call. So a mixin `__init__` that touches widgets now runs *before*
`widgets.load()` has created them — an `AttributeError` in the constructor.

All three spellings chain identically — `super().__init__()`, the unbound
`QDialog.__init__(self, …)`, and the Contract-1.9 grandparent skip — so **there is
no way to opt out**. The mixin has to tolerate the early call: guard on the
widget existing, and keep the subclass's explicit `Mixin.__init__(self)` as the
call that does the wiring, preserving Qt4 ordering.

**Sweep your parcel for `class X(SomeQtClass, Mixin)` where `Mixin` defines
`__init__`.** Verified safe because they define no `__init__`:
`settingsmixin.SettingsMixin`, `foldertree.AccountMixin`,
`addressvalidator.AddressPassPhraseValidatorMixin`.

### 1.10 `super()` calls

The old code contains `super(QtGui.QTreeWidgetItem, self).__init__()` — a
deliberate *grandparent skip* (calls `object.__init__`, bypassing the mixin MRO),
flagged `# pylint: disable=bad-super-call`. **Preserve the semantics**, updating
only the module: `super(QtWidgets.QTreeWidgetItem, self).__init__()`. Do **not**
"simplify" it to `super().__init__()` — that changes which `__init__` runs.

---

## Contract 2 — the UISignaler daemon→GUI signal set

`uisignaler.py` is a `QThread` draining `queues.UISignalQueue` and re-emitting Qt
signals. Ported to `pyqtSignal` class attributes; consumers use
`signaler.<name>.connect(slot)`. **Names are frozen.**

```python
class UISignaler(QThread):
    writeNewAddressToTable = pyqtSignal(object, object, object)
    updateStatusBar = pyqtSignal(object)
    updateSentItemStatusByToAddress = pyqtSignal(object, object)
    updateSentItemStatusByAckdata = pyqtSignal(object, object)
    displayNewInboxMessage = pyqtSignal(object, object, object, object, object)
    displayNewSentMessage = pyqtSignal(object, object, object, object, object, object)
    updateNetworkStatusTab = pyqtSignal(object, object, object)
    updateNumberOfMessagesProcessed = pyqtSignal()
    updateNumberOfPubkeysProcessed = pyqtSignal()
    updateNumberOfBroadcastsProcessed = pyqtSignal()
    setStatusIcon = pyqtSignal(object)
    changedInboxUnread = pyqtSignal(object)
    rerenderMessagelistFromLabels = pyqtSignal()
    rerenderMessagelistToLabels = pyqtSignal()
    rerenderAddressBook = pyqtSignal()
    rerenderSubscriptions = pyqtSignal()
    rerenderBlackWhiteList = pyqtSignal()
    removeInboxRowByMsgid = pyqtSignal(object)
    newVersionAvailable = pyqtSignal(object)
    displayAlert = pyqtSignal(object, object, object)   # queue command is 'alert'
```

Queue-command → signal mapping is 1:1 by name **except** `alert` → `displayAlert`.
`writeNewAddressToTable` still coerces its third argument with `str(streamNumber)`.
An unrecognized command writes to `sys.stderr` and is otherwise ignored.

`UISignaler.get()` remains a classmethod returning a process-wide singleton.

**Headless invariant:** nothing in `uisignaler.py` may be imported by a daemon
path, and the daemon must run with this thread never started.

---

## Contract 3 — frozen cross-parcel public names

The port is a mechanical idiom swap. **Do not rename any symbol another parcel
imports.** Renames go through the lead.

| module | frozen public names |
|---|---|
| `widgets` | `load`, `resource_path` |
| `utils` | `avatarize`, `identiconize`, `str_broadcast_subscribers`, `str_chan` |
| `settingsmixin` | `SettingsMixin`, `SMainWindow`, `STableWidget`, `SSplitter`, `STreeWidget` |
| `retranslateui` | `RetranslateMixin` |
| `uisignaler` | `UISignaler` (+ the Contract-2 signal names) |
| `foldertree` | `AccountMixin`, `AddressBookCompleter`, `BMTreeWidgetItem`, `BMTableWidgetItem`, `BMAddressWidget`, `Ui_FolderWidget`, `Ui_AddressWidget`, `Ui_SubscriptionWidget`, `MessageList_AddressWidget`, `MessageList_SubjectWidget`, `MessageList_TimeWidget`, `Ui_AddressBookWidgetItem`, `Ui_AddressBookWidgetItemLabel`, `Ui_AddressBookWidgetItemAddress`, `TimestampRole` |
| `account` | `AccountMixin`, `AccountColor`, `BMAccount`, `GatewayAccount`, `MailchuckAccount`, `accountClass`, `getSortedSubscriptions`, `GatewayAccount.registerLabel`, `NoAccount` (if present) |
| `messageview` | `MessageView` |
| `messagecompose` | `MessageCompose` |
| `safehtmlparser` | `SafeHTMLParser` |
| `statusbar` | `BMStatusBar` |
| `migrationwizard` | `Ui_MigrationWizard` |
| `bitmessageui` | `Ui_MainWindow` |
| `networkstatus` | `NetworkStatus` |
| `blacklist` | `Blacklist` |
| `settings` | `SettingsDialog`, `getSOCKSProxyType` |
| `languagebox` | `LanguageBox` |
| `dialogs` | `AddAddressDialog`, `AboutDialog`, `IconGlossaryDialog`, `HelpDialog`, `ConnectDialog`, `NewChanDialog` (re-export), `EmailGatewayDialog` (re-export), `SpecialAddressBehaviorDialog` (re-export), `NewSubscriptionDialog` (re-export), `RegenerateAddressesDialog` (re-export), `NewAddressDialog` (re-export) |
| `addressvalidator` | `AddressValidator`, `PassPhraseValidator` |
| `address_dialogs` | `AddAddressDialog`, `NewAddressDialog`, `NewSubscriptionDialog`, `RegenerateAddressesDialog`, `SpecialAddressBehaviorDialog`, `EmailGatewayDialog`, `AddressCheckMixin`, `AddressDataDialog` |
| `newchandialog` | `NewChanDialog` |
| `support` | `createSupportMessage`, `checkAddressBook`, `checkHasNormalAddress`, `createAddressIfNeeded`, `SUPPORT_ADDRESS`, `SUPPORT_LABEL`, `SUPPORT_MY_LABEL`, `SUPPORT_SUBJECT`, `SUPPORT_MESSAGE` |
| `sound` | `SOUND_*` constants, `is_connection_sound`, `extensions` |

Run `git diff` on your parcel before reporting done and confirm no name in this
table changed.

---

## Contract 4 — the daemon boundary (str/bytes and queue tuples)

The daemon is already Python-3 correct. **Match its expectations exactly**; the
API (`src/api.py`) is the reference implementation for every queue tuple.

### 4.1 Queue tuples the GUI *produces*

```python
queues.addressGeneratorQueue.put((
    'createChan', addressVersionNumber, streamNumber, label, passphrase, live))
#   label: str          passphrase: BYTES      live: bool

queues.addressGeneratorQueue.put((
    'joinChan', chanAddress, label, passphrase, live))
#   chanAddress: str    label: str             passphrase: BYTES

queues.addressGeneratorQueue.put((
    'createRandomAddress', addressVersion, streamNumber, label, 1, "",
    eighteenByteRipe, nonceTrialsPerByte, payloadLengthExtraBytes))
#   label: str
# NOTE: class_addressGenerator dispatches on len(queueValue), and BOTH the
# 7-tuple and the 9-tuple forms are valid. NewAddressDialog sends the
# 7-tuple, which is what the Qt4 code sent -- do not "normalise" it.

queues.addressGeneratorQueue.put((
    'createDeterministicAddresses', addressVersion, streamNumber, label,
    numberOfAddresses, deterministicPassphrase, eighteenByteRipe,
    nonceTrialsPerByte, payloadLengthExtraBytes))
#   deterministicPassphrase: BYTES

queues.workerQueue.put(('sendmessage', toAddress))     # toAddress: str
queues.workerQueue.put(('sendbroadcast', ''))
queues.UISignalQueue.put(('updateStatusBar', message))
```

**Rule of thumb, verified against `api.py`:** *passphrases and anything that
becomes key material are `bytes`; labels, addresses, subjects and bodies are
`str`.* A `QLineEdit.text()` is `str`, so a passphrase site needs an explicit
`.encode('utf-8')` that the PyQt4 code got for free from `.toUtf8()`.

### 4.2 Values the GUI *consumes*

- `helper_sql.sqlQuery` — `text` columns → `str`, blob columns → `bytes`.
  Message `msgid`/`ackdata` are **bytes**; if you put one in a Qt item, wrap it
  (`QtCore.QByteArray(msgid)`) and unwrap with `bytes(...)`, never `str(...)`.
  `str(QByteArray)` yields the `"b'...'"` *repr* — the exact class of bug Phase
  4.8 spent a sweep removing.
- **`foldertree.MessageList_TimeWidget` (frozen):**
  `MessageList_TimeWidget(label=None, unread=False, timestamp=None, msgid=b'')`
  — `msgid` is **bytes** (the default changed from `''` to `b''`;
  `QByteArray(str)` is a `TypeError` in PyQt6).
  `item.data(Qt.ItemDataRole.UserRole)` returns **`bytes`**, and
  `item.data(foldertree.TimestampRole)` returns **`int`**. Callers in
  `__init__.py` must treat the msgid as bytes and feed it straight to
  `sqlQuery`/`sqlExecute`.
- `bmconfigparser.config.get/safeGet` → `str`.
- `network.stats` / `connectionpool` — read-only; never block on them from a
  slot.

### 4.3 Never do this

- Import a GUI module from a daemon module.
- Call `sqlQuery`/`sqlExecute` from a `paintEvent`/`data()` hot path more than
  the existing code already does (this port does not change data flow).
- Change a queue-tuple shape. If one looks wrong, message the lead.

---

## Contract 5 — resources (`.qrc` is deleted)

PyQt6 ships **no `pyrcc6`**, and no `rcc` binary is available in this
environment. **Decision: drop the Qt resource system entirely.**

- `bitmessageqt/bitmessage_icons.qrc` and the 1681-line generated
  `bitmessageqt/bitmessage_icons_rc.py` are **deleted**.
- `widgets.py` registers a Qt **search-path prefix** at import time:

  ```python
  QtCore.QDir.addSearchPath('newPrefix', paths.codePath())
  ```

- Every `":/newPrefix/images/foo.png"` becomes `"newPrefix:images/foo.png"` —
  in `.py` **and** in the `.ui` XML.
- In `.ui` files, drop `resource="bitmessage_icons.qrc"` attributes and the
  `<include location="bitmessage_icons.qrc"/>` element; keep the `<pixmap>` /
  `<iconset>` text, rewritten to the `newPrefix:` form.

*Verified:* `QPixmap("newPrefix:images/can-icon-24px.png")` and
`QIcon("newPrefix:images/redicon.png")` both resolve non-null under PyQt6 with
the search path registered. `QFile` honours it too.

Because `widgets.py` is imported by every dialog that loads a `.ui`, the
registration happens before any pixmap is constructed. `bitmessageqt/__init__.py`
must also import `widgets` before instantiating `Ui_MainWindow`.

---

## Contract 6 — `_translate` and `.arg()`

`src/tr.py` is **lead-owned**. Read this so you know what it returns.

Qt4's `QApplication.translate` returned a `QString`, which has `.arg()`. PyQt6
returns a plain **`str`**, which does not — and `.arg()` is called on translated
strings **43 times in the GUI and ~25 times in daemon modules**
(`class_singleWorker.py`, `class_addressGenerator.py`, `namecoin.py`, `upnp.py`).
Letting it become a plain `str` would raise `AttributeError` **inside daemon
threads**.

**Decision:** `tr._translate` returns a `str` subclass implementing Qt's
`QString.arg` semantics (substitute the lowest-numbered remaining `%n`
placeholder). Call sites are unchanged:

```python
_translate("MainWindow", "Generating %1 new addresses.").arg(str(n))
```

- The result **is** a `str` — `isinstance(x, str)` is True, it formats,
  concatenates, and goes into Qt setters unchanged.
- `.arg()` chains: `.arg(a).arg(b)` fills `%1` then `%2`.
- The headless (`enableGUI == False`) path keeps its existing
  `translateClass` behavior unchanged — that is characterization-tested.
- Translation source strings keep their `%1`-style placeholders, so the shipped
  `.ts`/`.qm` files stay valid. **Do not** rewrite them to `%s`/`{}`.

Agents: just call `_translate(...)` and `.arg(...)` as the old code did. Do not
add `str()` around a `_translate` result that is then `.arg()`-ed.

---

## Contract 7 — `.ui` files

- **Keep dynamic loading.** `widgets.load(name, self)` → `uic.loadUi(path, self)`.
  `PyQt6.uic.loadUi(uifile, baseinstance)` is signature-compatible.
- **`bitmessageui.py` must NOT be regenerated.** *(Corrected 2026-08-13 —
  gui-port-plan.md says to run `pyuic6` on it; that is wrong and would destroy
  the UI.)* The file says "generated by pyuic4", but it has been hand-evolved
  far beyond `bitmessageui.ui`: the `.py` builds `settingsmixin.SSplitter`,
  `STreeWidget`, `STableWidget`, `MessageView`, `MessageCompose`,
  `AddressBookCompleter`, `NetworkStatus` and `Blacklist`, while the `.ui`
  declares plain `QTreeWidget`/`QTextEdit` and **no `<customwidget>` entries at
  all**. Regenerating would silently replace every promoted widget with a stock
  one. **Port `bitmessageui.py` by hand, like any other source file**, and leave
  `bitmessageui.ui` alone (stale designer artifact, loaded by nothing).
- A `.ui` file belongs to the parcel that owns its dialog. Two agents must never
  edit the same `.ui`.
- **Delete `addpeer.ui` and `wanlan.ui`** — referenced nowhere (lead does this).
- Qt6's `uic` rejects some Qt4 XML. Expect and fix: stale
  `resource="bitmessage_icons.qrc"` attributes (Contract 5), `<property
  name="margin">` (→ `leftMargin`/`topMargin`/… or drop), and
  `<class>QtGui::…</class>` custom-widget headers that must point at the Qt6
  module. Verify each owned `.ui` actually loads (see validation).

---

## Validation — run before reporting done

```bash
cd /home/hwang/Projects/PyBitmessage

# 1. syntax
uv run python -m py_compile src/bitmessageqt/<your files>

# 2. leftovers in YOUR files — all four greps must be empty
grep -nE 'PyQt4|PyQt5|QtCore\.SIGNAL|\bSIGNAL\(|\.exec_\(|QVariant|toPyObject|toUtf8\(' <files>
grep -nE '\bunicode\(|\.iteritems\(|\.itervalues\(|\bxrange\(|from (cgi|Queue|HTMLParser|urlparse) import|from urllib import quote' <files>
grep -nE 'QtGui\.Q(Widget|Dialog|Application|Label|LineEdit|PushButton|Menu|MessageBox|ComboBox|TableWidget|TreeWidget|Splitter|TabWidget|ToolBar|StatusBar|MainWindow|FileDialog|FontDialog|SizePolicy|Frame|Slider|HeaderView|CompleterId|Completer|SystemTrayIcon|TextEdit|TextBrowser|WizardPage|Wizard|DialogButtonBox|AbstractItemView|GridLayout|VBoxLayout|HBoxLayout|MenuBar|StyleFactory|Sound)\b' <files>
grep -nE 'Qt\.(Align|Item|Match|Key_|User|Display|Edit|Decoration|Font|Foreground|ToolTip|Ascending|Descending|Horizontal|Vertical|No|Shift|Control|Left|Custom|Solid|WA_|Window|Case)[A-Za-z_]*' <files> | grep -vE 'Qt\.(AlignmentFlag|ItemDataRole|ItemFlag|MatchFlag|Key|SortOrder|Orientation|KeyboardModifier|MouseButton|ContextMenuPolicy|BrushStyle|WidgetAttribute|WindowState|CaseSensitivity)\.'

# 3. lint
uv run flake8 src/bitmessageqt/<your files> && uv run pycodestyle src/bitmessageqt/<your files>

# 4. each .ui you own still loads under Qt6's uic
QT_QPA_PLATFORM=offscreen uv run python -c "
import sys; sys.path.insert(0, 'src')
from PyQt6 import QtWidgets, uic
app = QtWidgets.QApplication([])
for f in ['src/bitmessageqt/<yours>.ui']:
    w = QtWidgets.QWidget(); uic.loadUi(f, w); print('OK', f)"
```

### Real imports during parallel work — use `tools/qtcheck.py`

`import bitmessageqt.<mod>` normally runs the package `__init__.py` (Agent 4's
4300-line file) first, which is why the plan called real imports an
integration-only check. **`tools/qtcheck.py` removes that blocker**: it stubs the
package with an empty module that still carries `__path__`, so your submodule
imports for real while `__init__.py` stays out of the way.

```bash
QT_QPA_PLATFORM=offscreen uv run python tools/qtcheck.py foldertree utils
QT_QPA_PLATFORM=offscreen uv run python tools/qtcheck.py --all        # everything
QT_QPA_PLATFORM=offscreen uv run python tools/qtcheck.py --real-init  # integration
```

**Import your own modules with it before reporting done** — a real import catches
what py_compile cannot (a wrong module for a class, a missing scoped enum at
class-definition time, a broken sibling import).

Also instantiate what you own, offscreen:

```bash
QT_QPA_PLATFORM=offscreen uv run python - <<'PY'
import sys, os, types
SRC = os.path.abspath('src'); sys.path.insert(0, SRC); os.chdir(SRC)
from PyQt6 import QtWidgets
app = QtWidgets.QApplication([])
pkg = types.ModuleType('bitmessageqt')
pkg.__path__ = [os.path.join(SRC, 'bitmessageqt')]
sys.modules['bitmessageqt'] = pkg
from bitmessageqt.yourmodule import YourDialog
d = YourDialog(); print('constructed', d)
PY
```

### Testing traps — a green test that proves nothing

*(found by widgets-core)*

- **`QAbstractScrollArea` subclasses receive input on their `viewport()`, not
  themselves.** `MessageView` is one. Sending a synthetic `QMouseEvent`/
  `QWheelEvent` to the widget **never enters `mousePressEvent`** — Qt routes real
  input through `viewportEvent()`. `sendEvent` returns normally and the event is
  accepted, so a test with a weak assertion **passes while exercising nothing**.
  Deliver to `view.viewport()`, and assert the observable effect (a mode actually
  toggled), never just "no exception".
- **`resizeEvent` sees the viewport width, not the widget width** (498 for a
  500 px widget). Assert a range, not equality.
- **Qt virtuals whose *return type* changed only fail when Qt calls them.**
  Calling an override from Python proves nothing — see the `QValidator.validate()`
  abort above. Drive them through Qt: `document().resource(...)`,
  `wizard.next()`, a real `QTimerEvent`, an actual `resize()`.

### An exception *inside* a Qt virtual aborts the process

*(found by widgets-core; verified across the full matrix)*

This is the `QValidator.validate()` abort generalised. It is **not** about the
return type — **any** exception raised while Qt is on the stack kills the
interpreter:

| situation | exit |
|---|---|
| `data()` raising, called from Python | caught normally |
| `data()` raising, called by **Qt** (a `render()`), no `sys.excepthook` | **134 (abort)** |
| same, with any `sys.excepthook` installed | 0 — fully suppressed |
| same, with the shipped `debug.py` hook | 0, logs CRITICAL |

`debug.py` sets `sys.excepthook = log_uncaught_exceptions` when it configures
logging. **Whether you get it depends on how the module was imported** — measured
both ways:

| import path | `sys.excepthook` | state |
|---|---|---|
| real `from bitmessageqt import foldertree` (runs the package `__init__`) | `log_uncaught_exceptions` | **swallowed** — the worse one |
| `tools/qtcheck.py`'s **stubbed** package (skips `__init__`) | unchanged | **abort**, exit 134 |

So a pytest run that imports the package normally is in the *swallow* state: an
exception inside a Qt virtual is logged and the widget silently misbehaves. An
earlier version of this table claimed submodule imports never install the hook;
that is only true of the stubbed path.

Consequences, in both directions:

- **In the app:** every `data()` in `foldertree.py` calls `config.get*` and
  `sqlQuery`. A missing config section or a DB hiccup logs one CRITICAL line and
  renders a blank cell — the app survives, but the log is now the *only* signal.
- **In tests, worse:** a GUI test that transitively imports `debug` has exceptions
  **silently swallowed**, so a test that renders a view and asserts "no exception"
  is green while `data()` throws on every cell — the same green-and-worthless
  shape as the `viewport()` trap. A test that does *not* import `debug` crashes
  the whole pytest process instead of failing one case.
- **Therefore the GUI test conftest must install a `sys.excepthook` that records
  the exception and fails the test.** Relying on either default is wrong: one
  hides failures, the other destroys the run.

### Sweeping for int-parameter methods: use the union, not the intersection

*(methodology warning from the class-1 sweep)*

Building the "takes an int" method list as *takes int **and** never takes float*
silently drops `resize`, `setValue`, `setMaximum`, `setMinimum`,
`setContentsMargins`, `setSpacing`, `setTabStopWidth` — because some unrelated
PyQt6 class has a float overload of the same name. That subtraction would hide a
real `setValue(x / 2)`. **Take the union and triage by hand**, and validate the
analyser against known-bad inputs before trusting a negative result.

### Mutation testing must clear `__pycache__` between mutants

Python's `.pyc` files here are **timestamp-based** (flags = 0) and mtime is stored
at **1-second resolution**. A mutate → test → restore cycle rewrites the source
twice within the same second, and if the restored file is the **same size** as the
original, CPython considers the cache valid and **keeps executing the stale
bytecode**. Reproduced directly: edit a module in place, re-import in a fresh
interpreter, still get the old value.

This produced a genuinely confusing hour. The lead's `qidenticon` golden PNGs were
generated from stale bytecode; `import qidenticon` and `exec(open(...).read())`
disagreed by 64% of pixels *on identical source*, because only the import path was
stale. The differential pen test looked vacuous when it was not, and a "0 pixels
differ" parity check that seemed to confirm the fix was measuring the pre-fix
module.

**Rules:**

```bash
find . -name '__pycache__' -type d -not -path './.venv/*' -exec rm -rf {} +
```

between every mutant, or set `PYTHONDONTWRITEBYTECODE=1` for the whole run.
A mutation result — killed *or* survived — obtained without this is unreliable in
**both** directions. Golden artefacts (reference images, recorded fixtures) must be
generated with the cache cleared, and regenerated any time the loading path is in
doubt.

### A zero result needs a denominator

Four separate checks in this port reported clean while measuring nothing:

| check | why it was green | what it missed |
|---|---|---|
| a `QMouseEvent` sent to a `QAbstractScrollArea` | `sendEvent` returns, event accepted | the handler never ran |
| an AST sweep using `read_text(errors='replace')` + `except SyntaxError: continue` | no hits | `upnp.py`'s UTF-8 BOM made it skip a **daemon module that calls `.arg()`** — silently |
| an identicon pixel diff | 0 differing pixels | the file changed mid-run; it compared the fix against itself |
| a validation harness printing `'0.0'` | harness said OK | `0.0` vs `0` is a real Py2/Py3 divergence, read past by eye |

The lead and a parcel agent wrote the *same* scanner hole independently, so treat
it as structural rather than as anyone's slip. Therefore:

- **Report files-read vs files-expected, and fail loudly on any gap.** A sweep
  that reports only hits cannot distinguish "clean" from "never looked".
- **Never swallow a parse/decode error** in a scanner. Read with `utf-8-sig`.
- **Pin the revision** (`git rev-parse HEAD`) before a review or a differential
  measurement; a moving tree turns a real difference into a zero.
- **Assert observable state**, never the absence of an exception.
- **Mutation-test the guard**: revert the fix and confirm the test goes red. A
  green test proves the code passes the test, not that the test would notice.

### Lint note

`setup.cfg` currently lists `bitmessageqt` in flake8's `exclude`, so
`uv run flake8 src` skips the whole package (pycodestyle does **not** skip it,
max-line-length 119). The exclusion is removed at integration and the package
must then pass flake8 — write to that standard now.

---

## Change log

| date | change |
|---|---|
| 2026-08-13 | Created. Class/enum tables generated by introspecting PyQt6 6.11.0. Resource decision (§Contract 5) = delete `.qrc`, use `newPrefix:` search path. `_translate` `.arg()` decision (§Contract 6). `QSound` → `QSoundEffect` decision (§1.7). |
