# Phase 5 — the PyQt4 → PyQt6 GUI port

> What this phase actually did, what it found, and what it got wrong.
> Companion: [gui-port-contracts.md](gui-port-contracts.md) is the authoritative
> idiom/API contract everything was built to; [gui-port-plan.md](gui-port-plan.md)
> is the pre-work plan (corrected in three places by this phase — see below).
>
> 16 commits, 72 files, +5030/−3574, run as a 5-agent team via
> `/build-with-agent-team`. Completed 2026-08-13.

## Result

The desktop app runs again on **PyQt6 6.11 / Qt 6.11 / Python 3.14**.

| check | result |
|---|---|
| `grep -rn 'PyQt4\|PyQt5' src/` | clean (only test prose explaining the old API) |
| Python-2 constructs in `src/bitmessageqt/` | clean |
| all 23 submodules import via the real package `__init__` | 23/23 |
| daemon suite `uv run pytest tests/` | **504 passed, 4 skipped** |
| GUI suite `pytest src/bitmessageqt/tests/` | **85 passed** |
| `flake8 src` / `pycodestyle src` / `bandit` | clean — **now gating `bitmessageqt` and `plugins`** |
| daemon `-f` + SIGTERM | clean shutdown |
| `bitmessagemain.py -t` | runs again: **106 tests, all 88 GUI tests passing** (3 core failures, proven pre-existing against `d21abde`) |
| GUI offscreen boot | 6 tabs, `BMStatusBar`, non-null window icon, signal round-trip |

The offscreen boot confirms two things that were genuinely at risk: the promoted
widgets really are `STreeWidget`/`STableWidget`/`MessageView` rather than stock
ones, and the non-null window icon proves the `newPrefix:` search path that
replaced the deleted `.qrc` resolves in the live window.

## It was three ports, not two

The plan called it a dual port (Qt idioms + Python 2→3). It was three. About
**30 intra-package imports were Python-2 implicit-relative** (`import widgets`,
`from utils import avatarize`) — a hard `ModuleNotFoundError` under Python 3,
entirely independent of Qt. A file could be perfect PyQt6 and still not import.

## Three corrections to the plan, found by measuring

1. **`bitmessageui.py` must not be regenerated.** The plan said to run `pyuic6`
   on it. It claims to be pyuic4 output but has been hand-evolved far past
   `bitmessageui.ui`, which declares plain `QTreeWidget`/`QTextEdit` and **no
   `<customwidget>` entries at all**. Regenerating would have silently replaced
   every promoted widget with a stock one.
2. **`_translate(...).arg(...)` is called from daemon threads**
   (`class_singleWorker`, `class_addressGenerator`, `namecoin`, `upnp`). PyQt6's
   `translate` returns a plain `str`, which has no `.arg()`. `tr._translate` now
   returns a `str` subclass implementing Qt's `QString::arg` semantics.
3. **`QSound` is gone in Qt6** (removed, not moved), `QStringListModel` moved to
   `QtCore`, and `QFileDialog.getOpenFileName` now returns a tuple.

## Defects found

### Fixed in this phase

| defect | consequence |
|---|---|
| `__init__.py:802` connected `SIGNAL("rerender**Messge**listToLabels()")` | a typo. `api.py:806,818,1136` really do queue `rerenderMessagelistToLabels`, so **every address-book label change made through the API silently failed to re-render the GUI's message lists**. New-style signals make the typo an `AttributeError` at wiring time instead of a no-op. |
| `networkstatus.py` rendered the peer user agent with `"%s" % c.userAgent` | `bmproto` keeps it as raw wire **bytes**, so the peers table showed `b'/PyBitmessage:0.6.3.2/'`. Same class as the reprs Phase 4.8 swept, different source — grepping for `str(QByteArray)` would never have found it. |
| `QValidator.validate()` returning the Qt4 2-tuple | **aborts the interpreter** (exit 134), and only when Qt calls it — i.e. the first keystroke. Passes every import and construction check first. |
| PyQt6 sip classes cooperate with the MRO | `QDialog.__init__` now chains into a mixin's `__init__` where PyQt4 never did, breaking `AddAddressDialog`/`NewSubscriptionDialog` in their constructors. |
| `setSliderPosition(float)` at `__init__.py:831` | a hard `TypeError` where sip used to truncate — **the main window could not be constructed at all**. Fixed with `int()`, not `round()`: `helper_sent.py:39` feeds that config value to the wire as `expiresTime`, and `round()` would push the maximum past the 28-day clamp. |
| `QFont.setWeight(75)` | a **silent** Qt4→Qt6 rescale (0–99 → 1–1000). PyQt6 accepts the bare int, renders near-Thin, *and* clears a preceding `setBold(True)`. |
| `hashlib.md5(str)` in `utils.py`; `QPen(color, Qt.NoPen)` in `qidenticon.py` | a Py3 `TypeError` on every identicon; and a pen call that was silently binding the *width* overload. |
| `networkstatus.py:243` `/ 2` | printed `Inventory lookups per second: 3.5`. |
| `tr.TranslatedString._arg` protected by match *start* only | `"%%1".arg("5")` → `"%5"`, then the next `.arg()` re-ate the digit it had just written. |

### Claimed and RETRACTED

**`QMessageBox.question(parent, title, text, Yes, No)` was not broken.** This was
written up as a headline defect — 7 sites, 4 of them destructive prompts the user
supposedly could not decline. The adversarial review refuted it and I reproduced
the refutation: Qt6 still carries the Qt-4.0/4.1 source-compat branch in
`showNewMessageBox`, so the 5-argument form renders `['&Yes', '&No']` with default
`&No`, identical to the prescribed form. The "verification" behind the original
claim measured the **4-argument** call (`buttons=Yes`, no `defaultButton`) — a
different overload — and generalised from it.

The rewrite to `(Yes | No, No)` was kept as hardening: explicit, not reliant on a
deprecated compat shim, behaviourally identical. But the defect was invented, and
this is the second time in one phase that a confident claim of mine rested on
measuring the wrong thing.

### Fixed separately, each in its own commit (droppable)

- **`8595540`** — a **pre-existing sanitiser bypass**: `add_if_acceptable` emitted
  attribute values unescaped after `HTMLParser` had already resolved entities, so
  a crafted `class` value could close its own quote and inject an `<img>` that
  never passed the `allow_picture` check. Contained only because
  `MessageView.loadResource()` is a `pass` stub — which was separately verified
  to still refuse remote content under Qt6.
- **`6deb4d4`** — `inspect.stack()` twice per sanitised tag: **3.018s → 0.050s**
  on an 8000-tag message, on the GUI thread. Characterization-first.
- **`55a14e9`** — identicon rendering parity (see below).

### Found late, in the project's own tooling

- **`-t` hung forever, silently.** `src/tests/core.py` gated an `Xvfb` block on
  `import bitmessageqt.tests` succeeding. That import used to fail (PyQt4 was
  uninstallable), so the block never ran; the `qt` extra made it succeed, and
  `vdisplay.start()` then raised `FileNotFoundError` on any host without the
  Xvfb *binary* — into a `sys.excepthook` installed two lines earlier that prints
  nothing, with a non-daemon `sqlThread` keeping the process alive. No output, no
  traceback, no exit. **CI has Xvfb installed, so it would have passed there.**
  Replaced with `QT_QPA_PLATFORM=offscreen`.
- **The slow suite leaked a daemon per run.** `test_daemon_mode_creates_private_files`
  cleaned up with one SIGTERM, a 5s sleep and an assumption. A fresh daemon obeys
  SIGTERM; ones that have been up a while do not, and only die to SIGKILL. Four
  accumulated during this phase, at which point the bootstrap servers answer *Too
  many connections from your IP* and `-t` can no longer complete — which is what
  blocked two agents. Now escalates and verifies.

Both were found by cleaning up, not by anything failing. Both were invisible
precisely because the failure mode is *no output*.

### Reported, not fixed — daemon-side or out of scope

`shared.py:140`, four latent slot exceptions in `__init__.py`, `migrationwizard.py`
being dead, `__init__.py:2871`'s progress indicator, and the tracked private keys
in `src/bitmessagekivy/tests/sampleData/keys.dat`. All are in PLAN.md's backlog
with reproductions.

## What the lead got wrong

Recorded because the corrections were the most useful output of the phase — and
because **all three of the false claims share one shape**: a real measurement of
something *adjacent* to the claim, reported as if it measured the claim.

| claim | what was actually measured |
|---|---|
| identicon rendering "identical" at `penwidth=0` | nothing — it was reasoned, not measured; and the later "0 pixels differ" check ran against stale bytecode |
| `QMessageBox(…, Yes, No)` renders one button | the **4-argument** overload (`buttons=Yes`, no `defaultButton`) — a different call |
| `-t` creates "no `QApplication`" | that no *`QApplication` of mine* appeared — a `TestApp` one does |
| the portable-mode fix was correct | that it no longer raised — it had started **deleting the config it just wrote** |

None of these were careless in the moment; each had a command and an output
behind it. That is exactly why the pattern is worth naming: the failure is not
"didn't check", it is "checked the neighbour".

The fourth is the one that matters most, and it is a different failure: the
portable-mode repair **replaced a loud `TypeError` with silent data loss**. It
passed every gate — 504 tests, lint, bandit — because nothing exercises that
branch, and it destroys the user's message store. The lesson is not about
measurement but about scope: a fix to a data-moving code path with no test
coverage deserved a harness *before* it was committed, not after the review
caught it. See PLAN.md's backlog, which now opens with that gap.

1. **The identicon parity claim was false.** The foundation commit changed the
   patch-outline pen and asserted, in a code comment *and* a commit message, that
   it "renders identically". It does not — 3–9% of pixels differ on every avatar.
   A width-0 pen in Qt is *cosmetic*, not invisible: it draws a 1px line, so
   every patch was outlined in its own fill colour. The variable is named
   `nopen`, which is exactly why the wrong reading looked obviously right. Caught
   by an agent asked to check the lead's work, and independently by a second.
2. **Both lead-authored test files were nearly worthless.** A mutation audit
   found 8 of 9 mutants surviving `test_qidenticon_golden.py` — a file named
   "golden vectors" that contained no golden vector, because its docstring had
   argued a pixel hash would pin the local Qt build. And `test_tr.py` could not
   distinguish "we consulted Qt" from "we returned the English source": the app
   could have shipped **permanently untranslated in all 17 locales** behind a
   green gate. Both rebuilt and mutation-verified.
3. **`git add -A` while five agents were mid-edit** swept unvalidated parcel work
   into a commit titled for something else. Amended to say so; explicit paths
   thereafter.
4. **A `pgrep -x PyBitmessage` shutdown check** read other agents' daemons as its
   own failure to shut down.

## The methodology findings — the durable part

Five checks in this phase were **green while measuring nothing**. They are
written up in [gui-port-contracts.md](gui-port-contracts.md) because the pattern
recurs and is invisible by construction:

| check | why it was green | what it missed |
|---|---|---|
| `QMouseEvent` sent to a `QAbstractScrollArea` | `sendEvent` returned, event accepted | Qt routes input to `viewport()`; the handler never ran |
| AST sweep with `errors='replace'` + `except SyntaxError: continue` | no hits | `upnp.py`'s BOM silently skipped **a daemon module calling `.arg()`** — and that sweep was the evidence for the claim |
| identicon pixel diff | 0 differences | the file changed mid-run; it compared the fix against itself |
| harness printing `'0.0'` | harness said OK | `0.0` vs `0` *was* the defect, read past by eye |
| `swap_cross` mutant | 0.0% pixel change | measured in one-colour mode only, where the branch is unreachable; it changes ~11% in two-colour mode |

Two of those holes — the AST sweep and the "clean" scanner — were written by the
lead and an agent **independently**, which makes the failure structural rather
than anyone's slip. Hence the rule: **a zero result is only meaningful alongside
a denominator.** Report files-read against files-expected and fail loudly on the
gap; never swallow a parse or decode error; pin the revision before a
differential measurement; assert observable state, not the absence of an
exception; and mutation-test the guard.

And the one that cost an hour: **Python's `.pyc` here is timestamp-based with
1-second mtime resolution**, so a mutate → test → restore cycle that restores a
same-size file within one second keeps executing **stale bytecode**. That is why
`import qidenticon` and `exec()` of identical source disagreed by 64% of pixels,
why two sets of reference images were generated from a pre-fix module, and why a
"0 pixels differ" check appeared to confirm a fix while measuring the old code.
**Mutation results obtained without clearing `__pycache__` are unreliable in both
directions.**

## Decisions worth not re-litigating

- **The `.qrc` resource system is gone.** PyQt6 ships no `pyrcc` and no `rcc`
  binary is available here, so `bitmessage_icons.qrc` and its 1681-line generated
  module were deleted in favour of a `QDir` search path: `newPrefix:images/x.png`,
  which `QFile`, `QPixmap` and `QIcon` all resolve.
- **`.ui` files stay dynamically loaded** via `uic.loadUi`; only
  `bitmessageui.py` is compiled, and it is hand-maintained (see above).
- **`bitmessageui.ui` is kept but is stale** — it diverged from the `.py` long
  ago. It is loaded by nothing.
- **The py2 macOS build recipe moved** to `packages/unmaintained/osxpackage/`
  rather than being deleted or ported, matching the convention already used for
  `arch.sh`/`rpm.sh`/`slack.sh`.
- **`-t` is no longer Qt-free** — `src/tests/core.py:420` was dead while PyQt4
  was uninstallable, and the `qt` extra switched it on. Only `-f` demonstrates a
  Qt-free daemon.
