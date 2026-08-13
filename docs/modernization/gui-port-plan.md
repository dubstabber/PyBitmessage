# PyQt4 → PyQt6 (and Python 2 → 3) GUI Port — Agent-Team Plan

> **Purpose.** This is the plan document for `/build-with-agent-team` (see
> `.claude/skills/build-with-agent-team/SKILL.md`). It fixes the file ownership,
> the shared idiom contracts, the coordination order, the validation commands,
> and the acceptance criteria for porting `src/bitmessageqt/` to **PyQt6 on
> Python 3.14**.
>
> Read `docs/modernization/PLAN.md` first for the project's goals, working
> agreements, and traps. This is the *GUI track* — an independent workstream that
> must **never regress the headless daemon**. Created 2026-08-13; revised the
> same day after an adversarial review of the draft against the real code (8
> confirmed corrections folded in).

## Two ports in one — read this first

`src/bitmessageqt/` was **excluded from the Phase 4.2 Python-2 cleanup**, so it is
still Python-2 code *and* PyQt4 code. This job is therefore **both**:

1. **PyQt4 → PyQt6** (the Qt idioms), and
2. **Python 2 → 3.14** (the language/stdlib) — `unicode(...)` throughout
   (foldertree, messageview, support, blacklist, address_dialogs, newchandialog,
   safehtmlparser), `from cgi import escape` (`foldertree.py:7` — `cgi` was
   **removed in Python 3.13**, so this is a hard import error today),
   `from Queue import Empty` (`addressvalidator.py:7`), `from HTMLParser` /
   `from urllib import quote_plus` / `from urlparse import urlparse`
   (`safehtmlparser.py:5,7,8`), `.iteritems()` (`retranslateui.py:9`),
   `xrange()` (`__init__.py:2684,2935`).

A Qt-only port will not even import. Every agent ports **both** in its owned files.

## Goal & scope

Port the Qt GUI (`src/bitmessageqt/`, 25 `.py` + 17 `.ui`) to **PyQt6 on Python
3.14** so the desktop app runs again. In scope: only `src/bitmessageqt/` and its
`.ui`/resource files, plus the `qt` extra in `pyproject.toml`. **Out of scope, do
not touch:** every daemon module (`api.py`, `protocol.py`, `class_*`, `network/`,
`pyelliptic/`, `helper_*`, `queues.py`, `state.py`, `shared.py`,
`bmconfigparser.py`, `addresses.py`, …). Those are already Python-3 correct and
Qt-agnostic; the GUI **consumes** them read-only. Nothing here may change a byte
that goes on the wire or feeds proof-of-work.

## Step 0 — prerequisite (do this before anything)

**PyQt is not installed at all.** `pyproject.toml`'s `qt` extra pins
`PyQt5>=5.15` for `qidenticon` only, with the comment "the main GUI is still
PyQt4 and awaits its port". So:

1. Update the `qt` extra to depend on **PyQt6** (keep whatever `qidenticon`
   actually needs; qidenticon is pure-`QtGui.QImage`/`QColor` and works on Qt6).
2. `uv sync --extra qt` (and add it to the dev group / CI as the port stabilizes).
3. Confirm `uv run python -c "import PyQt6"` works before spawning agents.

## Why this is an agent-team job

`src/bitmessageqt/` splits into file-owned parcels sharing a single convention
(the Qt idiom + the daemon-signal set) with low coupling once the shared layer is
ported. That is what agent teams are for (PLAN.md's backlog names it "the best
candidate for a parallel agent team"). The coupled, byte-exact daemon work is not
here.

## Current state (measured, 2026-08-13)

- **Qt imports:** 23 of the 25 `.py` import PyQt4 — 12 as `from PyQt4 import
  QtCore, QtGui`; 7 import only `QtGui` (account, addressvalidator,
  migrationwizard, dialogs, statusbar, retranslateui, utils); 2 only `QtCore`
  (support, bitmessage_icons_rc); `uisignaler.py` uses `from PyQt4.QtCore import
  QThread, SIGNAL`; `widgets.py` uses `from PyQt4 import uic`; `__init__.py` also
  imports `PyQt4.QtNetwork`. **Two files import no PyQt at all** — `sound.py`
  (pure constants/helpers; no Qt work) and `safehtmlparser.py` (a stdlib
  `HTMLParser` subclass; its real work is Python-2→3, not Qt).
- **Generated files:** `bitmessageui.py` (pyuic4 output of `bitmessageui.ui`) and
  `bitmessage_icons_rc.py` (pyrcc4 output of `bitmessage_icons.qrc`).
- **`.ui` accounting:** **14** of the 17 `.ui` are loaded at runtime via
  `widgets.load(name, self)` → `uic.loadUi(resource_path(name), self)`
  (`widgets.py`); `bitmessageui.ui` is pre-compiled; **`addpeer.ui` and
  `wanlan.ui` are dead** — referenced nowhere in `src/`, so **delete** them
  rather than port (per PLAN.md's "prefer deleting straddle code").
- **Signals are all old-style.** No `pyqtSignal`/`pyqtSlot` yet. `__init__.py`
  alone has **60** `QtCore.QObject.connect(obj, QtCore.SIGNAL(...), slot)` sites.
  `uisignaler.py` emits ~20 named old-style signals (Contract 2). Old-style
  `SIGNAL()` also in `blacklist.py`, `address_dialogs.py`, `networkstatus.py`,
  `newchandialog.py`.
- **Removed-API usage:** `.exec_()` (`blacklist.py`, `__init__.py`),
  `QVariant`/`toPyObject` (`networkstatus.py`, `foldertree.py`, `__init__.py`),
  `QString` references (`address_dialogs.py`, `messageview.py`, `bitmessageui.py`,
  `__init__.py`). No `QRegExp`.
- **Daemon APIs the GUI consumes** (stable, read-only): `tr._translate` (~11
  files), `bmconfigparser.config`, `queues.UISignalQueue`/`workerQueue`, `state`,
  `helper_sql.sqlQuery/sqlExecute`, `addresses.decodeAddress/addBMIfNotPresent`,
  `paths`, `network.stats`, `connectionpool`, `namecoin`, `l10n`, `defaults`,
  `version`.

## Contract 1 — the shared Qt-idiom + Python-3 contract (central artifact)

Every agent builds to this so all files land on the same idioms. The lead
authors and publishes it (with the class table below) before the parallel spawn.
Verified against current PyQt6 docs (Context7):

1. **Module split — the biggest Qt change.** PyQt4 kept widgets *and* gui classes
   in `QtGui`; PyQt6 splits them. **Widgets** (`QApplication`, `QWidget`,
   `QDialog`, `QLabel`, `QLineEdit`, `QPushButton`, `QMenu`, `QMessageBox`,
   `QComboBox`, `QTableWidgetItem`, …) → **`QtWidgets`**. **Painting/resource**
   (`QIcon`, `QPixmap`, `QFont`, `QColor`, `QPainter`, `QValidator`, `QClipboard`,
   `QImage`, and — moved in Qt6 — **`QAction` and `QShortcut`**) → **`QtGui`**.
   Standard import: `from PyQt6 import QtCore, QtGui, QtWidgets`. **The lead builds
   the exact class table** from
   `grep -rhoE 'QtGui\.Q[A-Z][A-Za-z]+' src/bitmessageqt/*.py | sort -u`,
   resolving each to its Qt6 module, and ships it in every prompt.
2. **Scoped enums** (large churn): `Qt.AlignLeft` → `Qt.AlignmentFlag.AlignLeft`;
   `QMessageBox.Yes` → `QMessageBox.StandardButton.Yes`; `QFont.Bold` →
   `QFont.Weight.Bold`; `Qt.NoModifier` → `Qt.KeyboardModifier.NoModifier`;
   `Qt.ShiftModifier` → `Qt.KeyboardModifier.ShiftModifier`. Flags are a single
   `Flag` subclass named after the enum.
3. **Removed Qt methods/objects:** `exec_()` → `exec()`; `print_()` → `print()`;
   `qApp` → `QtWidgets.QApplication.instance()`; `QVariant` gone (model `data()`
   returns the native object; drop `.toPyObject()`); `QString` gone → `str`.
4. **Signals → new-style** (highest judgment): `QtCore.QObject.connect(obj,
   QtCore.SIGNAL("clicked()"), slot)` → `obj.clicked.connect(slot)`; custom
   signals via `SIGNAL("name(args)")` → `pyqtSignal` class attributes (Contract
   2); `@pyqtSlot(...)` where needed. `QtCore.SIGNAL` no longer exists, so a
   missed conversion is a loud `AttributeError` at wiring time — good.
5. **Python 2 → 3** (applies to *every* owned file, Qt or not): `unicode(x)` →
   `str(x)`; `unicode(x, 'utf-8'[, err])` → `x.decode('utf-8'[, err])` when `x`
   is bytes, else `str(x)`; `from cgi import escape` → `from html import escape`;
   `from Queue import Empty` → `from queue import Empty`; `from HTMLParser import
   HTMLParser` → `from html.parser import HTMLParser`; `from urllib import
   quote_plus` → `from urllib.parse import quote_plus`; `from urlparse import
   urlparse` → `from urllib.parse import urlparse`; `.iteritems()` → `.items()`;
   `xrange` → `range`. Sweep each owned file for these.
6. **`.ui` loading:** keep the dynamic path — change `widgets.py`'s `from PyQt4
   import uic` to `from PyQt6 import uic` (`uic.loadUi(path, widget)` is
   unchanged). Regenerate the one compiled form, `bitmessageui.py`, with `pyuic6`
   **at integration** (see ownership — it depends on widgets from several
   parcels). Fix any `.ui` XML Qt6's `uic` rejects as it surfaces.
7. **Resources — a real decision (no `pyrcc` in PyQt6).** `bitmessage_icons.qrc`
   → `bitmessage_icons_rc.py` was built with pyrcc4, which has no PyQt6
   equivalent. Choose one and apply it: (a) drop the `.qrc` compile and load icons
   by path via `QtGui.QIcon`/`QPixmap` (the `.ui` reference `:/…` paths, so add a
   resource shim or rewrite them); or (b) generate the module with an alternative
   (`pyside6-rcc`, or `rcc -g python`). Note the choice in Contract 1 so no dialog
   references a dead `:/…` path.
8. **str/bytes boundary:** Qt6 returns `str`; keep the daemon boundary explicit
   (`bytes` on the wire, `str`/base64 at the UI), per the codebase's discipline.

## Contract 2 — the UISignaler daemon→GUI signal set

`uisignaler.py` is a `QThread` reading `queues.UISignalQueue` and emitting Qt
signals the main window (and `blacklist.py`, `networkstatus.py`) connect to. Port
it to `pyqtSignal` class attributes (payloads are `object`); every consumer
switches to `signaler.<name>.connect(slot)`. Keep the names identical — this is a
mechanism swap, not a redesign. Complete set (name → arg count),
`pyqtSignal(object, …)`:

| signal | args | signal | args |
|---|---|---|---|
| `writeNewAddressToTable` | 3 | `updateNumberOfBroadcastsProcessed` | 0 |
| `updateStatusBar` | 1 | `setStatusIcon` | 1 |
| `updateSentItemStatusByToAddress` | 2 | `changedInboxUnread` | 1 |
| `updateSentItemStatusByAckdata` | 2 | `rerenderMessagelistFromLabels` | 0 |
| `displayNewInboxMessage` | 5 | `rerenderMessagelistToLabels` | 0 |
| `displayNewSentMessage` | 6 | `rerenderAddressBook` | 0 |
| `updateNetworkStatusTab` | 3 | `rerenderSubscriptions` | 0 |
| `updateNumberOfMessagesProcessed` | 0 | `rerenderBlackWhiteList` | 0 |
| `updateNumberOfPubkeysProcessed` | 0 | `removeInboxRowByMsgid` | 1 |
| `newVersionAvailable` | 1 | `displayAlert` (queue cmd `alert`) | 3 |

## Contract 3 — freeze every cross-parcel public name

The port is a mechanical idiom swap; it must **not rename any public symbol one
parcel imports from another**. The lead freezes the **complete** cross-parcel
name set before spawning (generate it: for each module, list its public names,
then grep peer parcels for imports of them). The known load-bearing set —
**authoritative, not illustrative**:

- `widgets.load`, `utils.{avatarize, str_broadcast_subscribers, str_chan}`,
  `settingsmixin.SettingsMixin`, `retranslateui.RetranslateMixin`,
  `uisignaler.UISignaler`
- `foldertree.{AccountMixin, AddressBookCompleter, Ui_FolderWidget,
  Ui_AddressWidget, Ui_SubscriptionWidget, MessageList_AddressWidget,
  MessageList_SubjectWidget, MessageList_TimeWidget, Ui_AddressBookWidgetItem,
  Ui_AddressBookWidgetItemLabel, Ui_AddressBookWidgetItemAddress}`
- `account.{AccountMixin, GatewayAccount, MailchuckAccount, accountClass,
  getSortedSubscriptions, BMAccount, AccountColor}`
- `messageview.MessageView`, `messagecompose.MessageCompose`,
  `safehtmlparser.SafeHTMLParser`, `statusbar.BMStatusBar`,
  `migrationwizard.Ui_MigrationWizard`, `bitmessageui.Ui_MainWindow`
- `networkstatus.NetworkStatus`, `blacklist.Blacklist`,
  `settings.{SettingsDialog, getSOCKSProxyType}`, `dialogs.AddAddressDialog`,
  `addressvalidator.{AddressValidator, PassPhraseValidator}`

Any needed rename goes through the lead, who updates the frozen set and every
consumer.

## File ownership (all 25 modules assigned)

### Foundation — lead, serial, **before** the parallel spawn

The shared layer everyone imports. Porting it first (Qt + Py3) and publishing
Contracts 1–3 is what unblocks parallel work.

- **Leaves:** `widgets.py` (uic loader), `utils.py`, `settingsmixin.py`,
  `retranslateui.py` (fix `.iteritems()`), `uisignaler.py` (publish Contract 2)
- **Shared widgets** (imported by 3–4 parcels incl. the main window):
  `foldertree.py` (port first; heavy — `unicode`, `cgi.escape`, `QVariant`), then
  `account.py` (imports `foldertree`)
- Resolve the resource decision (Contract 1 §7) so `:/…` paths resolve

### Agent 1 — core widgets

`messageview.py` (`unicode`; imports `safehtmlparser`), `safehtmlparser.py`
(**Python-2→3 only, no Qt**), `messagecompose.py`, `statusbar.py`, `sound.py`
(**no Qt, likely no change** — verify), `migrationwizard.py`

### Agent 2 — address & chan dialogs

`address_dialogs.py`, `newchandialog.py`, `addressvalidator.py` (fix
`from Queue`), `dialogs.py` (+ `.ui`: `addaddressdialog`, `newaddressdialog`,
`newsubscriptiondialog`, `regenerateaddresses`, `specialaddressbehavior`,
`emailgateway`, `newchandialog`, `about`, `iconglossary`, `help`, `connect`)

### Agent 3 — settings & status dialogs

`settings.py`, `languagebox.py`, `blacklist.py`, `networkstatus.py`, `support.py`
(+ `.ui`: `settings`, `blacklist`, `networkstatus`)

### Agent 4 / integration — main window + generated file

`__init__.py` (the ~4300-line `MyForm`; 60 old-style connects; owns the app
bootstrap, the `QtNetwork` single-instance check, `xrange`, and wiring every
UISignaler signal). **Regenerate `bitmessageui.py` here with `pyuic6`** — it
imports promoted widgets from Foundation (`foldertree`, `settingsmixin`), Agent 1
(`messageview`, `messagecompose`), and Agent 3 (`networkstatus`, `blacklist`), so
it cannot validate until those land. Apply the resource module here too.

### Delete (dead)

`addpeer.ui`, `wanlan.ui` — loaded by nothing.

## Coordination order

1. **Step 0 + Foundation (serial):** install PyQt6; port the leaves + shared
   widgets (`foldertree`→`account`); publish Contracts 1–3; delete the dead `.ui`.
   Validate each foundation module imports under Qt6/Py3.
2. **Parallel spawn:** Agents 1–3 build against the frozen names. Agent 4 begins
   the mechanical passes on `__init__.py` (QtGui→QtWidgets, enums, `exec_`,
   `xrange`) immediately, but its signal wiring and the `bitmessageui.py` regen
   block on Agents 1 and 3.
3. **Integration:** lead runs the pre-completion contract diff (each agent pastes
   its import block + one dialog's signal wiring; check for a stray `exec_`, an
   unscoped enum, a lingering `PyQt4`, `unicode(`, `QtGui.QWidget`), regenerates
   `bitmessageui.py`, then end-to-end validation.

## Validation

### Per agent (before reporting done)

```bash
# 1. syntax (always works, even before deps are ported)
uv run python -m py_compile <owned .py files>

# 2. Qt4/PyQt4 + Python-2 leftovers in owned files (expect empty).
#    NOTE: QtGui.QAction/QShortcut are CORRECT in Qt6 — do not flag them.
grep -rnE 'PyQt4|QtCore\.SIGNAL|\.exec_\(|QVariant|toPyObject|\bunicode\(|\.iteritems\(|\bxrange\(|from (cgi|Queue|HTMLParser|urlparse) import|QtGui\.Q(Widget|Dialog|Application|Label|LineEdit|PushButton|Menu|MessageBox|Action|Shortcut)' <owned files>
#    (QtGui.QAction/QShortcut ARE the Qt6 target; drop Action|Shortcut from the
#     forbidden list — they appear only because PyQt4 had them in QtGui too, so
#     verify by hand that those sites use the Qt6 form, not old QtGui widgets.)

# 3. lint
uv run flake8 <owned files> && uv run pycodestyle <owned files>
```

Full `import`/instantiation is an **integration-level** check: `import
bitmessageqt.<submodule>` runs the package `__init__.py` (Agent 4's file), so it
only succeeds once Foundation + `__init__.py` are ported. During parallel work,
gate on py_compile + the grep + lint; do real imports at integration.

### Lead, end-to-end (after all agents return)

```bash
uv run pytest tests/                       # daemon suite stays 393/0 (GUI must not regress it)
uv run pytest src/bitmessageqt/tests/      # the package's own tests
grep -rn 'PyQt4' src/                       # empty
grep -rnE '\bunicode\(|\.iteritems\(|\bxrange\(|from (cgi|Queue|HTMLParser|urlparse) import' src/bitmessageqt   # empty
uv run flake8 src && uv run pycodestyle src
QT_QPA_PLATFORM=offscreen uv run python src/bitmessagemain.py   # GUI boots offscreen
uv run python src/bitmessagemain.py -t      # headless self-test still exits 0
```

Then a human launch on a real display, and **close with the adversarial-review
`Workflow`** over the diff; fix confirmed findings; land granular commits; update
PLAN.md's backlog + add a phase report.

## Acceptance criteria

1. `grep -rn 'PyQt4' src/` is empty and the app runs under PyQt6.
2. **No Python-2 constructs remain in `src/bitmessageqt/`** (`unicode(`,
   `iteritems`, `xrange`, `cgi`/`Queue`/`HTMLParser`/`urlparse` imports).
3. Every dialog/widget instantiates offscreen; the main window opens; the message
   list / address book / network-status tab render; a `UISignalQueue` signal
   round-trips to its slot.
4. The daemon suite stays green (`uv run pytest tests/`, 393/0) and
   `bitmessagemain.py -t`/`-f` still work — **the GUI port did not regress the
   headless daemon**.
5. `src/bitmessageqt/tests/` pass; flake8 + pycodestyle clean over `src`.
6. No wire/PoW/daemon module changed (except read-only consumption); the two dead
   `.ui` are deleted.
7. The adversarial review ran and its confirmed findings are fixed.

## Non-negotiables (from PLAN.md)

- **Headless-first:** the daemon keeps running with nothing consuming
  `UISignalQueue`; no GUI call blocks a daemon thread.
- **Don't touch the wire or daemon logic** — anything reaching serialization,
  PoW, or daemon state stops and goes to the subagent Workflow with a golden
  vector.
- **Frequent granular commits** with rationale; **prefer deleting** dead GUI code
  (the two orphan `.ui`, any genuinely unused dialog).
- The **adversarial review closes** the work.

## Traps specific to this port

- **It is two ports, not one.** A file that is perfect PyQt6 still won't import if
  its `unicode()`/`from cgi import escape`/`from Queue import Empty` remain. Sweep
  Py2 constructs in every owned file, including the two Qt-free ones
  (`safehtmlparser.py`, and check `sound.py`).
- **`QtGui` → `QtWidgets` is not a blind rename** — `QIcon`/`QPixmap`/`QFont`/
  `QColor`/`QPainter`/`QValidator`/`QClipboard` stay in `QtGui`, and
  `QAction`/`QShortcut` *move to* `QtGui` in Qt6 (`bitmessageui.py`, `__init__.py`
  use `QtGui.QAction` legitimately after the port). Use the class table, not sed,
  and don't let the validation grep flag `QtGui.QAction`/`QShortcut`.
- **Importing a submodule runs `__init__.py`.** `import bitmessageqt.utils`
  executes the package `__init__.py` (Agent 4's file), so no submodule imports
  cleanly until Foundation + `__init__.py` are ported. Gate parallel work on
  `py_compile` + grep + lint; do real imports at integration.
- **Old-style signals fail loudly** — `QtCore.SIGNAL` is gone, so a missed connect
  is an `AttributeError` at wiring, not a silent no-op. Wire the UISignaler set
  (Contract 2) carefully.
- **`.ui` files are shared inputs** — the `.ui` follows its owning dialog's
  parcel; two agents must not edit the same one.
- **`pathmagic` chdirs to `src/`** on import — run checks from `src/`.
- **`bitmessagemain.py` with no args launches the GUI** (not the daemon); use
  `QT_QPA_PLATFORM=offscreen` in CI and `-t`/`-f` for headless checks.
- **`bitmessage_icons_rc.py` is generated** (1681 lines) — never hand-edit;
  regenerate or replace per the resource decision.
