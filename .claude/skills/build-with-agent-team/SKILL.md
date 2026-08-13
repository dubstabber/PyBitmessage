---
name: build-with-agent-team
description: Coordinate a team of Claude Code agents (tmux split panes) to carry out a large, file-parallel change in PyBitmessage — the canonical fit is the PyQt4→Qt6 GUI port. Takes a plan path (default docs/modernization/PLAN.md) and optional team size. For tightly-coupled daemon work (crypto, PoW, wire codec, API) prefer the subagent Workflow + adversarial review instead.
argument-hint: "[plan-path=docs/modernization/PLAN.md] [num-agents]"
disable-model-invocation: true
---

# Build with Agent Team — PyBitmessage

You are coordinating a build using Claude Code **Agent Teams**: several Claude
instances working in parallel in tmux panes, each owning its own files, messaging
each other and you (the lead) to stay aligned. Read the plan, define the shared
contracts, spawn the team, keep them aligned, and validate the integrated result.

This is a single-language Python 3.14 headless daemon (with an optional Qt GUI
and a curses UI), **not** a web app. There is no frontend/backend/database split
and no HTTP contract. Split work by **file ownership**, and make the contracts
about Python signatures, Qt idioms, queue/thread messages, and the byte-exact
wire — never about URLs, response envelopes, or SSE.

## When to use a team vs. the subagent Workflow

This project's default method is the **subagent `Workflow`** (deterministic
fan-out; the adversarial review — lens finders → skeptic verifiers — that closes
every phase). Reach for an Agent Team only when the extra coordination pays off:

| Use an **Agent Team** (this skill) | Use the **subagent Workflow** (default) |
|---|---|
| Work splits into **file-owned parcels** with low cross-file coupling | Work is **tightly coupled** (crypto, PoW, wire codec, one module's internals) |
| A shared **idiom/convention** must hold across many files | Byte-exact output guarded by **golden vectors** |
| Long-lived, chatty, worth watching live in panes | Research, audits, and the **review that closes any phase** |
| **Canonical fit: the PyQt4→Qt6 GUI port** (34 files, per-dialog ownership) | Daemon behavior changes, characterization-test-first work |

If the task is *not* file-parallel — anything that changes shared daemon state,
the protocol, or crypto — stop and use the Workflow instead. A chatty team over
coupled code produces merge conflicts and divergent assumptions, not speed.

## Non-negotiables (this project's working agreements)

Fold these into every agent prompt; they override generic "ship it" instincts:

- **Characterization tests before load-bearing changes.** Capture verified-correct
  behavior first (golden vectors where output must be byte-exact), then change code.
- **The wire is the contract.** Protocol objects and proof-of-work must stay
  *consensus-identical*. No team member changes bytes that go on the wire or feed
  PoW without a golden vector proving byte-for-byte parity. A crash is cheap;
  silent divergence from the network is not.
- **Headless-first.** The GUI never blocks the daemon. A daemon with no UI must
  run with nothing consuming `queues.UISignalQueue` (`statusBar` is a no-op).
- **Frequent, granular commits**, each a reviewable snapshot with its rationale.
- **Prefer deleting straddle code to porting it.**
- **An adversarial review closes the work** — a `Workflow` over the final diff
  (lens finders + skeptics that must try to refute each finding). See PLAN.md's
  "Working agreements".

## Step 1: Read the plan

Read the plan at `$ARGUMENTS[0]` (default `docs/modernization/PLAN.md`). It is the
living plan: goals, current state, validation commands, the deferred backlog, the
decisions not to re-litigate, and the traps. Identify the specific parcel of work
this run covers and its acceptance criteria.

## Step 2: Determine team structure

If a size is given (`$ARGUMENTS[1]`), use it. Otherwise size to the number of
**independent file-parcels**, not layers (there is only one language here).

Parallelizable axes that actually exist in this repo:

- **The Qt GUI port** — `src/bitmessageqt/` (33 `.py` + 17 `.ui`, 34 files still
  import PyQt4). Clean per-dialog / per-widget ownership. *This is the parcel
  agent teams are for.*
- **Daemon subsystems** (worse fit — coupled, prefer the Workflow): `src/pyelliptic`
  (crypto ctypes), `src/network` (the vendored asyncore fork, SOCKS, TLS),
  `src/messagetypes` + `protocol.py` (wire), `api.py` (the RPC API),
  `src/storage` + `class_sqlThread.py` (persistence).

**Shared-file hazard list** — many modules import these, so edits to them must be
**lead-owned or serialized**, never split across parallel agents:
`queues.py`, `shared.py`, `state.py`, `bmconfigparser.py`, `debug.py`,
`bitmessageqt/__init__.py`, `bitmessageqt/retranslateui.py`, and any generated
`ui_*.py` / `*_rc.py`.

For each agent define: **Name**; **Owns** (exact files/globs); **Does NOT touch**;
**Responsibilities**; **Validation commands** (Step 7).

Rough sizing: 2 agents (a couple of file groups) · 3–4 (the GUI port split by
dialog family + shared widgets/glue) · 5+ only if parcels are genuinely disjoint.

## Step 3: Set up the team

tmux is installed on this host (3.7b). Enable split panes:

```
teammateMode: "tmux"
```

Agent Teams are experimental — the session needs
`CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS=1` (see README.md).

## Step 4: Define the contracts (Python/Qt, not web)

Contracts are what let parallel agents avoid diverging. Author them upfront from
the plan, specific enough to build against without guessing. For this project they
are of four kinds:

### a) The shared Qt-idiom contract — the single most important artifact for the GUI port

One document (lead- or one-agent-owned) that every GUI agent builds to, so all 34
files land on the *same* PyQt6 idioms. It must settle, at minimum (verified against
current PyQt6 docs):

- **Import layout:** `from PyQt6 import QtCore, QtGui, QtWidgets` (and specific
  classes as the file already does). The aggregating `from PyQt5.Qt import *`
  convenience module is **removed** in PyQt6.
- **Scoped enums (biggest churn):** every named enum is now a Python `Enum`
  subclass — use the fully scoped name. `Qt.AlignLeft` → `Qt.AlignmentFlag.AlignLeft`;
  `QMessageBox.Yes` → `QMessageBox.StandardButton.Yes`;
  `QFont.Bold` → `QFont.Weight.Bold`. Flag types are a single `Flag` subclass
  named after the enum.
- **Removed methods/objects:** `exec_()` → `exec()`; `print_()` → `print()`;
  `qApp` is gone (use `QApplication.instance()`); `QVariant`, `QString`,
  `QRegExp` (→ `QRegularExpression`) are gone. `pyqtSignal`/`pyqtSlot` stay.
- **`.ui` handling:** decide *one* approach and apply it everywhere — compile with
  `pyuic6 -o ui_<name>.py <name>.ui` (committed, imported), or load dynamically
  with `PyQt6.uic.loadUi(path, self)` / `loadUiType(path)`. Match the repo's
  existing `*.ui` → generated-module convention.
- **Resources:** PyQt6 has **no `pyrcc`**. The repo ships `bitmessage_icons.qrc`
  and `bitmessage_icons_rc.py` — the contract must choose a replacement (load icons
  by path via `QIcon`/`QPixmap`, or a build step), because the old `.qrc`→`_rc.py`
  compile no longer exists. Do not assume a `pyrcc6`.
- **str/bytes:** Qt6 hands back `str`; keep the daemon boundary explicit
  (`bytes` on the wire, `str` in the UI), consistent with the codebase's existing
  encode/decode discipline.

### b) Module API contracts (exact signatures, not prose)

When a GUI or subsystem agent depends on another's Python, pin the interface
exactly: function/method signatures, the module path it is imported from, and the
data shapes. Examples in this repo: what `bitmessageqt` imports from
`helper_sent` / `helper_inbox` / `helper_addressbook`; the queue message tuples it
puts and gets (e.g. `queues.workerQueue.put(('sendmessage', toAddress))`,
`('updateStatusBar', message)`); the `@command`-decorated `api.py` handler shapes a
UI or CLI calls. Give the exact tuple/signature, never "it sends a message".

### c) The byte-exact wire invariant (cross-cutting, non-negotiable)

Any object serialized to the network or fed to PoW must remain identical. This is
owned by *everyone* and changed by *no one* without a golden vector. GUI work
should not touch it at all; if a parcel appears to, that is a signal to route it to
the Workflow instead.

### d) The queue/thread contract

The GUI consumes `UISignalQueue` signal tuples emitted by daemon threads; the
daemon must keep running when nothing consumes them (headless). Cross-thread calls
from the GUI must not block a daemon thread. Name the signal tuples both sides use.

### Contract quality checklist

Before putting a contract in an agent prompt, verify:
- Are Python signatures and import paths **exact**?
- Are queue/signal tuple shapes **exact** (`('name', payload)`), both producer and consumer?
- Is the Qt-idiom contract settled on enum scoping, `.ui` loading, and resources?
- Are any byte-exact / wire-touching paths flagged and routed appropriately?

## Step 5: Spawn all agents in parallel

With contracts defined, spawn simultaneously — that is the point of a team. Enter
**Delegate Mode** (Shift+Tab) first; you coordinate, you do not implement.

### Spawn prompt structure

```
You are the [ROLE] agent for the PyBitmessage [parcel] work.

## Your Ownership
- You own: [exact files/globs]
- Do NOT touch: [other agents' files + the shared-file hazard list]

## What You're Building
[Relevant slice of the plan]

## Contracts (build to these exactly; message the lead before deviating)
### Qt-idiom contract (consume) — [paste it]
### Module API you produce — [exact signatures]
### Module API you consume — [exact signatures]
### Byte-exact / wire note — you must not change wire bytes or PoW

## Non-negotiables
- Characterization test (or headless instantiation) before/with the change
- Headless-safe: nothing you write may block a daemon thread or require a UI
- Granular commits with rationale

## Coordination
- Message the lead if you find something that affects a shared contract
- Ask before deviating from any agreed contract
- Cross-review [other agent]'s Qt idioms / signatures at [integration point]

## Before Reporting Done (run these; fix all failures)
1. [import/compile check]
2. [headless instantiation]
3. [lint on owned files]
Do NOT report done until all pass.
```

## Step 6: Facilitate collaboration

Keep the team aligned and unblocked:

- Relay contract issues; when a deviation is justified, **update the contract and
  notify every affected agent**.
- Track a shared task list; only block tasks that truly need another agent's output
  (e.g. cross-module integration).
- **Pre-completion contract diff** (the Python/Qt version): ask each GUI agent to
  paste its PyQt6 import block and one dialog's signal/slot wiring; compare against
  the idiom contract and flag drift (a stray `exec_()`, an unscoped `Qt.AlignLeft`,
  a lingering `PyQt4` import) before integration.
- **Cross-review:** each agent reviews another's — Qt idioms, signatures, and
  especially headless-safety / thread-safety for anything touching daemon queues.

## Step 7: Validation

Two levels: each agent validates its files; you validate the integrated system.

### Agent validation (GUI parcel)

- **Imports/compiles under 3.14:** `uv run python -c "import bitmessageqt.<module>"`
  (from `src/`, which `pathmagic` treats as the root).
- **Instantiates headless:** construct the ported dialog/widget with
  `QT_QPA_PLATFORM=offscreen`, e.g.
  `QT_QPA_PLATFORM=offscreen uv run python -c "from PyQt6.QtWidgets import QApplication; import bitmessageqt.<mod> as m; QApplication([]); m.<Dialog>()"`.
- **No PyQt4 left:** `grep -rn 'PyQt4' src/bitmessageqt/<owned files>` is empty.
- **`.ui` regenerated** per the idiom contract (`pyuic6 -o ui_<x>.py <x>.ui`) if that
  is the chosen approach.
- **Lint on owned files:** `uv run flake8 <files> && uv run pycodestyle <files>`.

### Agent validation (daemon-touching parcel)

- `uv run pytest tests/ -m 'not slow'` and the relevant golden-vector suite
  (`test_wire_golden_vectors.py`, `test_pow_golden_vectors.py`,
  `test_crypto_golden_vectors.py`).
- `uv run python src/bitmessagemain.py -t` (boots, runs the in-process suite, exits 0).

### Lead validation (end-to-end, after all agents return)

From PLAN.md's validation commands:

- **Full suite:** `uv run pytest tests/` (baseline **393 passed, 0 xfailed**;
  `-m 'not slow'` to skip the real-daemon tests).
- **Lint gate:** `uv run flake8 src && uv run pycodestyle src`; then
  `uv run bandit -r -q -s B101,B411,B413,B608 -x '*/bitmessagecurses/*,*/bitmessageqt/*,*/tests/*' src`.
- **Boot:** `uv run python src/bitmessagemain.py -t` exits 0; `-f` (foreground)
  responds to SIGTERM with a clean shutdown.
- **Packaging (if touched):** `uv build` (sdist + wheel, compiles `bitmsghash`).
- **GUI port done-check:** `grep -rn 'PyQt4' src/` is empty; the app launches under
  Qt6 (offscreen for CI, real display for a human check).
- **Close with the adversarial review** `Workflow` over the whole diff, then land
  granular commits and update PLAN.md / the phase report.

If validation fails: identify the owning agent, re-spawn it with the specific
failure, re-validate.

## Worked example — the PyQt4 → Qt6 GUI port team

A 4-agent split of `src/bitmessageqt/` (adapt to the real file list):

- **idiom+shell** — owns the **Qt-idiom contract doc**, the main window
  (`bitmessageui.*`, `account.py`, `uisignaler.py`), app bootstrap, and the
  resource decision (`bitmessage_icons.qrc`/`_rc.py`).
- **dialogs-A** — address & chan dialogs: `address_dialogs.py`, `newchandialog.*`,
  `newaddressdialog.ui`, `addaddressdialog.ui`, `newsubscriptiondialog.ui`,
  `addressvalidator.py`.
- **dialogs-B** — settings & status dialogs: `settings.py`/`settings.ui`,
  `blacklist.*`, `networkstatus.*`, `emailgateway.ui`, `help.ui`, `about.ui`,
  `connect.ui`.
- **widgets+glue** — `foldertree.py`, `messageview.py`, `messagecompose.py`,
  `statusbar.py`, `languagebox.py`, `settingsmixin.py`, `widgets.py`,
  `safehtmlparser.py`, `utils.py`.

Lead-owned / serialized: `__init__.py`, `retranslateui.py`, anything importing
`queues`/`shared`/`state`. Shared contract: the Qt-idiom doc. Validation: each
dialog instantiates offscreen; no PyQt4 imports remain; the full suite stays green;
the adversarial review closes it. The GUI stays an **independent track** — it must
never regress the headless daemon.

## Pitfalls to prevent (this project)

1. **Editing a shared module in parallel** — `queues.py`/`shared.py`/`state.py`/
   `bmconfigparser.py` belong to the lead or one agent; never split them.
2. **Divergent Qt idioms** — half the files use `Qt.AlignLeft`, half
   `Qt.AlignmentFlag.AlignLeft`. The idiom contract exists to prevent this; run the
   pre-completion contract diff.
3. **A GUI change reaching into daemon threads** — anything that blocks a daemon
   thread or assumes a UI is present violates headless-first; route it to the Workflow.
4. **Touching the wire/PoW** — if a parcel starts changing serialized bytes, stop;
   that needs a golden vector and the Workflow, not a chatty agent.
5. **Regenerated-file conflicts** — two agents regenerating `ui_*.py`/`*_rc.py`; make
   generation a single owned step.
6. **`pathmagic` chdir trap** — importing `pathmagic` chdirs to `src/`; relative
   paths (e.g. a `logging.dat`) land there. Validate imports from `src/`.
7. **`-d` exit-143 trap** — `bitmessagemain -d` SIGTERMs its foreground ancestors,
   so the launching shell sees exit 143 on a *healthy* start. Use `-f` for anything
   supervised, and kill test daemons via the PID in `<home>/singleton.lock`.
8. **Lead over-implementing** — stay in Delegate Mode; your job is contracts,
   relays, and end-to-end validation.

## Definition of done

1. Every agent's owned files import, instantiate headless, and lint clean.
2. No `PyQt4` imports remain in the touched files (for the GUI port).
3. The full suite is green (`uv run pytest tests/`), lint + bandit clean, and the
   daemon boots (`-t` exit 0; `-f` clean SIGTERM).
4. Cross-review feedback addressed; the Qt-idiom contract held across all files.
5. The plan's acceptance criteria are met and byte-exact invariants are intact.
6. **The adversarial review `Workflow` ran over the diff**, its confirmed findings
   are fixed, and PLAN.md / the phase report reflect the result.

## Execute

Now read the plan at `$ARGUMENTS[0]` (default `docs/modernization/PLAN.md`) and begin:

1. Read the plan; identify this run's parcel and acceptance criteria.
2. Confirm the parcel is genuinely file-parallel — if not, use the subagent Workflow instead.
3. Size the team (`$ARGUMENTS[1]` or by independent file-parcels); define ownership + validation per agent.
4. Author the contracts — the Qt-idiom doc, exact module signatures, queue/signal tuples — and flag any wire-touching path.
5. Enter Delegate Mode (Shift+Tab); enable `teammateMode: "tmux"`.
6. Spawn all agents in parallel with contracts + non-negotiables + validation checklists.
7. Relay messages, mediate contract deviations, run the pre-completion contract diff.
8. When all agents return, run end-to-end validation yourself.
9. Close with the adversarial review Workflow; land granular commits; update the plan.
