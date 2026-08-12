# Dependencies & Build Modernization

> Full dependency inventory, per-package 3.14 assessment, the C extension, and a concrete uv/pyproject migration.
>
> *Analyzed on Python 3.14.6 / OpenSSL 3.5.7 (Linux). Generated 2026-08-12 as part of the Python 3 modernization analysis. Every non-trivial claim is cited as `file:line`. Findings marked CONFIRMED were verified by running code on the target interpreter.*

## Dependencies & Build Modernization

### 1. Complete dependency inventory

Declarations are scattered across 8+ places, with three different and mutually inconsistent "sources of truth":

| Source | Declares |
|---|---|
| `requirements.txt:1-8` | coverage, psutil, pycryptodome, `PyQt5;python_version>="3.7" and platform_machine=="x86_64"`, `mock;python_version<="2.7"`, `python_prctl;platform_system=="Linux"`, six, `xvfbwrapper<0.2.10;platform_system=="Linux"` — this file is really the *test* environment (tox `deps = -rrequirements.txt`, `tox.ini` `[testenv]`) |
| `setup.py:65` | `install_requires = ['six']` only |
| `setup.py:99-111` | msgpack fallback: appends `msgpack-python` (if msgpack < 0.6) or `msgpack`; else tries `umsgpack`; else vendors `pybitmessage.fallback.umsgpack` |
| `setup.py:15-27` `EXTRAS_REQUIRE` | `docs`=sphinx, `gir`=pygobject, `json`=jsonrpclib, `notify2`=notify2, `opencl`=pyopencl+numpy, `prctl`=python_prctl, `qrcode`=qrcode, `sound;platform_system=="Windows"`=winsound (not a PyPI package — bogus), `tor`=stem, `xdg`=pyxdg, `xml`=defusedxml |
| `kivy-requirements.txt` | kivy==2.1.0, kivymd==1.0.2, kivy-garden.qrcode, opencv-python, pyzbar, telenium (git pin), Pillow==9.4.0, jaraco.* pins, pytz, pydantic==1.10.6, zbarcam[tox] — Android/Kivy UI only |
| `src/depends.py:59-136` `PACKAGES` | PyQt4 (!), msgpack, pyopencl, setuptools (mandatory), six (mandatory); plus runtime checks for sqlite3, OpenSSL, pythondialog + `dialog` binary (`depends.py:345-380`) |
| `checkdeps.py:32-38, 41-56` | system compilers/headers: `build-essential libssl-dev` (Debian), `gcc-c++ ... openssl-devel` (Fedora); `libcap-dev` for python_prctl only |
| `tox.ini` | `requires = virtualenv<20.22.0` (py2 relic, `tox.ini:1`), coverage, bandit, flake8, pylint, pycodestyle |
| `Dockerfile:3-24` | ubuntu:**bionic**, python2, `pip2 install jsonrpclib .`, system `libcap-dev libssl-dev python-msgpack` |
| `stdeb.cfg` | Build-Depends `libssl-dev python-all-dev python-setuptools python-six`; Recommends `python-msgpack python-qt4 python-stem tor`; Suggests `python-pyopencl python-jsonrpclib python-defusedxml python-qrcode` |
| `.buildbot/{appimage,kivy}/Dockerfile` | ubuntu bionic/focal, `libcap-dev libssl-dev`, python2/python3 mix |
| `.github/workflows/tox-tests.yml` | matrix py27→py3.10 max; system `build-essential libcap-dev libffi-dev libssl-dev`; nothing tests ≥3.11 |

Undeclared-but-required: **setuptools at runtime** — plugin discovery uses `pkg_resources.iter_entry_points` (`src/plugins/plugin.py:7,24`), which CONFIRMED emits "slated for removal as early as 2025-11-30" under setuptools on this machine. Must migrate to `importlib.metadata.entry_points`.

### 2. Per-dependency assessment (Python 3.14 target)

| Dependency | Used at | State under 3.14 | Verdict |
|---|---|---|---|
| **PyQt5** | Only `src/qidenticon.py:46` and `src/tests/test_identicon.py:7` | CONFIRMED: the actual GUI imports **PyQt4** in 34 files (`src/bitmessageqt/__init__.py:21-22`, `src/plugins/menu_qrcode.py:9`); PyQt5 in requirements.txt only feeds one test. PyQt4 has no Python 3 wheels and is dead. PyQt5 5.15.x wheels are cp38-abi3 so they *install* on 3.14 (SUSPECTED, verify), but Riverbank maintenance is minimal | GUI needs a **PyQt4→Qt6 (or ≥Qt5) port** as a separate workstream; until then only headless daemon is realistic. Put `PyQt5` (or `PyQt6` post-port) in a `qt` extra |
| **pycryptodome** | Only RIPEMD160 fallback: `src/fallback/__init__.py:21` (`from Crypto.Hash import RIPEMD160`), plus `src/tests/test_crypto.py:15` | CONFIRMED on this machine `hashlib.new('ripemd160')` works (OpenSSL 3.5.7 keeps ripemd160 in the default provider), so pycryptodome is never reached. **No overlap with pyelliptic**: pyelliptic does EC keygen/ECDH/ECDSA/AES via ctypes-libcrypto (`src/pyelliptic/openssl.py`); pycryptodome supplies only the RIPEMD-160 digest used for address hashing (`src/highlevelcrypto.py:76`) | Keep as optional safety net (some distros build OpenSSL `no-legacy` where ripemd160 is unavailable). Maintained, 3.14-compatible |
| **six** | 38 files; heaviest: `six.moves.queue` (14 files), `configparser`, `http_client`, `xmlrpc_client`, `urllib` shims | Works on 3.14 (six 1.17 installed) but is pure debt. Blocker beyond imports: `src/depends.py:445-449` does `if six.PY3: ... sys.exit()` — **the app hard-exits on any Python 3** at `bitmessagemain.py:26` regardless of everything else | Droppable with a mechanical `six.moves.*` → stdlib rewrite once the py2 straddle is abandoned. Remove the PY3 gate first |
| **msgpack / umsgpack** | `src/helper_msgcoding.py:13-19` tries `msgpack` → `umsgpack` → vendored `fallback.umsgpack.umsgpack` (v2.4.1, `src/fallback/umsgpack/umsgpack.py:57`) | CONFIRMED msgpack 1.1.2 works in the 3.14 base interpreter and exposes everything used (`dumps/loads`, `exceptions.PackException/UnpackException/ExtraData`, `helper_msgcoding.py:68,121-124`). Bug: `setup.py:109` appends PyPI name `"umsgpack"` but the module `umsgpack` is distributed as `u-msgpack-python` — that fallback was likely never pip-installable as written | Make `msgpack>=1.0` a hard dependency; delete the umsgpack fallback and the vendored copy |
| **psutil** | Tests only: `src/tests/test_api.py:10`, `src/tests/test_process.py:13` | Maintained; CONFIRMED psutil 7.2.2 imports on 3.14 here (note: it *is* present in the base interpreter, superseding the earlier snapshot — irrelevant for a uv venv, which won't see system site-packages) | Move to dev/test group |
| **python_prctl** | `src/threads.py:25,33` (`prctl.set_name`) for OS-level thread names; needs `libcap-dev` to build (`checkdeps.py:42-56`) | CONFIRMED redundant: Python 3.14 sets OS thread names natively (verified locally — a `threading.Thread(name="bmnetthread")` shows up in `/proc/self/task/*/comm`). The import is already `try/except`-guarded | **Drop entirely** on 3.14; removes the libcap-dev system dep |
| **stem** (Tor) | `src/plugins/proxyconfig_stem.py:21-24` | Last release 1.8.2 (2022); upstream effectively dormant. SUSPECTED to import on 3.14 but unexercised there | Keep in a `tor` extra; flag as at-risk, candidate for vendoring or replacement if it breaks |
| **qrcode** | `src/plugins/menu_qrcode.py:8` | Pure-python, actively maintained (8.x), 3.14 fine. But the plugin itself imports PyQt4 (`menu_qrcode.py:9`) — dead until the Qt port | Keep in `qrcode` extra; plugin blocked on Qt port |
| **notify2** | **Nowhere.** `src/plugins/notification_notify2.py:6-8` actually imports `gi` / `gi.repository.Notify` (PyGObject) | notify2 (PyPI) unmaintained since 2017; the extra is vestigial (`setup.py:19`) | Delete the `notify2` extra; the real dep is PyGObject (`gir` extra) |
| **pyopencl + numpy** | `src/openclpow.py:13-14` (GPU PoW) | Both actively maintained with 3.14 wheels (numpy 2.x) | Keep as `opencl` extra |
| **defusedxml** | `src/upnp.py:14` (UPnP XML parsing) and `src/api.py:99` (`defusedxml.xmlrpc.monkey_patch`) | CONFIRMED 0.7.1 imports on 3.14. Low-activity but stable | Promote from `xml` extra to a **hard dependency** — it's a security control on network-facing parsers, and the fallback is just a log warning (`api.py:102`) |
| **jsonrpclib** | `src/api.py:220-225`, graceful fallback to XML-RPC | Original `jsonrpclib` is Python-2-only/unmaintained (the Dockerfile pip2-installs it, `Dockerfile:24`). Python 3 fork is `jsonrpclib-pelix` | Replace with `jsonrpclib-pelix` in the `json` extra, or drop (XML-RPC fallback works, CONFIRMED `xmlrpc.server` imports on 3.14) |
| **pyxdg** | `src/plugins/desktop_xdg.py:5` | 0.28 (2022), dormant but functional pure Python | Keep in `xdg` extra |
| **xvfbwrapper** | Tests only: `src/tests/test_identicon.py:8`, `src/tests/core.py:421`. The `<0.2.10` pin (`requirements.txt:8`) is a py2 relic | Fine on 3.14 unpinned | Dev group, unpinned |
| **mock** | `requirements.txt:5` marker `python_version<="2.7"`; every test does `from unittest.mock import patch` first (`src/tests/test_helper_sent.py:5-10`) | n/a on py3 | Delete |
| **pythondialog + `dialog`(1)** | curses UI (`src/depends.py:345-380`, `src/bitmessagecurses/__init__.py:10`) — not declared in any requirements file today | pythondialog is maintained-ish | New `curses` extra if the curses UI is kept |
| **Kivy stack** | `kivy-requirements.txt` — Android UI only | kivy 2.1.0 (≤py3.10), Pillow 9.4.0 (≤3.11), pydantic 1.10 — **none support 3.14** | Exclude from this migration; keep as a separate pinned project/workspace member built with its own (older) interpreter |
| **setuptools (runtime)** | `src/plugins/plugin.py:7,24` `pkg_resources.iter_entry_points` | CONFIRMED deprecation warning; removal imminent | Port to `importlib.metadata.entry_points`; then setuptools is build-time only |

### 3. Vendored crypto (pyelliptic) vs OpenSSL 3.x — status

CONFIRMED working end-to-end on this machine (Python 3.14.6, OpenSSL 3.5.7): `pyelliptic.openssl.loadOpenSSL()` binds `libcrypto.so` and a full secp256k1 round-trip succeeds — ECIES encrypt/decrypt and ECDSA sign/verify both pass (ran `ECC(...).encrypt/decrypt/sign/verify` from `src/pyelliptic`).

Caveats to flag:
- Every `EC_KEY_*`, `ECDH_compute_key`, `EC_KEY_set_method`/`EC_KEY_OpenSSL` binding (`src/pyelliptic/openssl.py:150-213, 274-303`) is **deprecated in OpenSSL 3.0** (legacy EC API). They still exist in 3.5.7 because distros build with deprecated symbols; a distro built `no-deprecated`, or OpenSSL 4.x, removes them and `_OpenSSL.__init__` will raise `AttributeError` at bind time. Long-term fix: migrate to `EVP_PKEY`/OSSL_PARAM APIs or `cryptography`.
- The library search list is stale: `openssl.py` tail hardcodes `libcrypto.so.1.0.0`/`libssl.so.1.0.0` and finds `libcrypto.so` only via the unversioned dev symlink (present here because `openssl-devel-3.5.7` is installed) or `find_library('ssl')`. Add `libcrypto.so.3` to the list so end-user machines without `-devel` load reliably.
- The C PoW extension `src/bitmsghash/bitmsghash.cpp:19` uses `SHA512_Init/Update/Final` — CONFIRMED compile emits `OSSL_DEPRECATEDIN_3_0` warnings (`/usr/include/openssl/sha.h:127`) but links and loads fine (test-built in scratchpad; `BitmessagePOW` symbol resolves). Consider switching to `EVP_Digest*` eventually.

### 4. C extension build (`src/bitmsghash/`)

- Definition: `setup.py:59-63` — `Extension('pybitmessage.bitmsghash.bitmsghash', sources=['src/bitmsghash/bitmsghash.cpp'], libraries=['pthread', 'crypto'])`. The standalone `Makefile` matches (`src/bitmsghash/Makefile:19`: `-shared -fPIC -lcrypto -lpthread`).
- System requirements: a C++ compiler and OpenSSL headers only (`checkdeps.py:32-38`). **libcap is not needed for bitmsghash** — `libcap-dev` in CI/Dockerfiles is solely for `python_prctl` (`checkdeps.py:42-56`), which we drop on 3.14.
- CONFIRMED: no `.so`/`.dll` anywhere under `src/` (find returned nothing), and this machine has `gcc-c++ 16.1.1` + `openssl-devel 3.5.7`, so the build works today (verified by test-compiling in the scratchpad).
- Wart to remove: `src/proofofwork.py:275-291` shells out to `make -C .../bitmsghash` **at runtime** if the lib is missing. In a wheel-based world the extension ships prebuilt; keep the pure-Python paths as fallback.
- Pure-Python fallback: `_doSafePoW`/`_doFastPoW` (`src/proofofwork.py:115-166`) use only `hashlib.sha512` via `highlevelcrypto.double_sha512` and `multiprocessing` — CONFIRMED pure-stdlib code, no py3.14 hazards visible in those functions (they'll run once their imports — `bmconfigparser` etc. — are fixed; the `SafeConfigParser` breakage blocks importing `proofofwork` itself today).
- Backend recommendation: **stay on setuptools** as the PEP 517 backend. One tiny, flag-free Extension does not justify scikit-build-core (needs CMake) or meson-python (needs meson/ninja). setuptools ≥ 77 supports `[project]` metadata + `ext-modules` declared in `setup.py` (keep a minimized `setup.py` containing *only* the Extension), and uv drives it transparently.

### 5. Proposed uv migration

#### pyproject.toml skeleton (PEP 621 + PEP 735 dev groups)

```toml
[build-system]
requires = ["setuptools>=77", "wheel"]
build-backend = "setuptools.build_meta"

[project]
name = "pybitmessage"
version = "0.6.3.2"                    # replaces src/version.py import in setup.py:13
description = "Reference client for Bitmessage, a P2P communications protocol"
readme = "README.md"
license = "MIT"
requires-python = ">=3.10"             # target 3.14; floor set by port progress
dependencies = [
    "msgpack>=1.0.5",                  # promoted from fallback chain (helper_msgcoding.py:13)
    "defusedxml>=0.7.1",               # promoted from 'xml' extra (api.py:99, upnp.py:14)
    "six>=1.16",                       # TRANSITIONAL - delete after py2 straddle removal
]

[project.optional-dependencies]
qrcode  = ["qrcode>=7"]
tor     = ["stem>=1.8.2"]
opencl  = ["pyopencl", "numpy"]
xdg     = ["pyxdg"]
json    = ["jsonrpclib-pelix"]         # py3 fork; old 'jsonrpclib' is py2-only
gir     = ["PyGObject"]                # 'notify2' extra deleted - plugin imports gi (notification_notify2.py:6)
qt      = ["PyQt5>=5.15; platform_machine == 'x86_64'"]   # switch to PyQt6 after GUI port
ripemd  = ["pycryptodome"]             # only needed where OpenSSL lacks ripemd160
curses  = ["pythondialog"]             # + system 'dialog' binary
docs    = ["sphinx"]
# dropped: prctl (py3.14 names threads natively), notify2 (unused), sound/winsound (not a PyPI pkg)

[dependency-groups]
dev = [
    "coverage",
    "psutil",                          # tests/test_api.py:10, tests/test_process.py:13
    "xvfbwrapper; sys_platform == 'linux'",
    "pylint", "flake8", "pycodestyle", "bandit",
]

[project.scripts]
pybitmessage = "pybitmessage.bitmessagemain:main"   # all platforms, not just win (setup.py:184-186)

[project.entry-points."bitmessage.gui.menu"]
"address.qrcode" = "pybitmessage.plugins.menu_qrcode [qrcode]"
# ... mirror remaining entry_points from setup.py:159-187

[tool.setuptools]
package-dir = {"pybitmessage" = "src"}
# Extension stays in a minimal setup.py:
#   setup(ext_modules=[Extension('pybitmessage.bitmsghash.bitmsghash',
#         sources=['src/bitmsghash/bitmsghash.cpp'], libraries=['pthread','crypto'])])

[tool.uv]
# kivy stack intentionally excluded; lives in a separate workspace member with its own lock
```

Pinning strategy: commit `uv.lock` (exact, hashed, cross-platform resolution); keep version *floors* only in `pyproject.toml`. CI installs with `uv sync --frozen`. Renovate/dependabot bumps go through `uv lock --upgrade-package X`.

#### Replacing tox with uv-run CI

`tox.ini`'s py27/py35 matrix and `virtualenv<20.22.0` pin (`tox.ini:1-2`) are unsalvageable. Equivalent GH Actions:

```yaml
- uses: astral-sh/setup-uv@v5
  with: { python-version: "3.14" }
- run: sudo apt-get install -y build-essential libssl-dev   # C ext only
- run: uv sync --all-extras --group dev
- run: uv run python checkdeps.py
- run: uv run python src/bitmessagemain.py -t
- run: uv run coverage run -a -m tests && uv run coverage report
- run: uvx flake8 pybitmessage --count --select=E9,F63,F7,F82   # lint via uvx, no env needed
- run: uvx bandit -r -s B101,B411,B413,B608 -x checkdeps.*,bitmessagecurses,bitmessageqt,tests pybitmessage
```

#### Exact commands on this machine

```bash
cd /home/hwang/Projects/PyBitmessage
uv python install 3.14                # uv 0.11.8 confirmed at /home/hwang/.local/bin/uv
uv venv --python 3.14                 # creates .venv
uv sync --group dev                   # once pyproject.toml above exists
uv sync --all-extras --group dev      # full GUI/tests resolution
```

### 6. What is missing to run TODAY on this machine

Reconciled current state of the base 3.14.6 interpreter (CONFIRMED by import): present — `six 1.17`, `msgpack 1.1.2`, `psutil 7.2.2`, `defusedxml 0.7.1`; missing — `Crypto` (pycryptodome), `PyQt5`, `qrcode`, `stem`, `jsonrpclib`, `prctl`, `dialog`. System: `gcc-c++` and `openssl-devel` installed; `libcap-devel` **not** installed (only matters if python_prctl is kept). No compiled `bitmsghash.so` in the repo (CONFIRMED).

**(a) Headless daemon** — package set (a uv venv sees none of the system packages, so declare everything):

```bash
sudo dnf install -y gcc-c++ openssl-devel        # already present - no-op, kept for reproducibility
cd /home/hwang/Projects/PyBitmessage
uv venv --python 3.14
uv pip install six msgpack defusedxml            # minimum daemon set
# optional hardening: uv pip install pycryptodome   # NOT needed here - hashlib ripemd160 works (OpenSSL 3.5.7)
make -C src/bitmsghash                            # builds bitmsghash.so (verified toolchain works)
uv run python src/bitmessagemain.py -d
```

Caveat (code, not deps): this will still not start until the CONFIRMED 3.14 blockers are patched — `configparser.SafeConfigParser` subclassing (`src/bmconfigparser.py:18,22`), the deliberate `sys.exit()` on PY3 (`src/depends.py:445-449`), `distutils.version.StrictVersion` (`src/helper_startup.py:13`), and stdlib `asyncore`/`smtpd` in `src/class_smtpServer.py:4,10` (the network stack itself is fine — CONFIRMED the vendored `src/network/asyncore_pollchoose.py` imports cleanly on 3.14). Dependency installation is necessary, not sufficient.

**(b) Full GUI + tests:**

```bash
uv pip install PyQt5 qrcode psutil coverage xvfbwrapper pycryptodome stem jsonrpclib-pelix pyxdg pythondialog
sudo dnf install -y dialog                        # for the curses UI backend
# skip python_prctl + libcap-devel entirely on 3.14 (native thread naming confirmed)
uv run coverage run -a -m tests
```

Note: PyQt5 here satisfies `qidenticon.py`/`test_identicon.py` only; the main GUI imports PyQt4 (`src/bitmessageqt/__init__.py:21`) and cannot run on any Python 3 until ported.

### Top risks / action items (ranked)

1. **GUI is PyQt4, not PyQt5** (34 files, `src/bitmessageqt/__init__.py:21`) — the single largest migration item; installing PyQt5 fixes nothing. Decide PyQt6 vs PyQt5 target before any GUI work; ship headless-first.
2. **Hard PY3 exit gate** `src/depends.py:445-449` (`if six.PY3: sys.exit()`) — silently exits with status 0, masking all other breakage (this is why tox py3x "-t" runs appear green). Remove first.
3. **pyelliptic rides deprecated OpenSSL EC APIs** (`src/pyelliptic/openssl.py:150-303`) — CONFIRMED working on OpenSSL 3.5.7 today, but one `no-deprecated` distro build or OpenSSL 4.x breaks address generation and message crypto wholesale. Plan an EVP_PKEY or `cryptography`-based rewrite; meanwhile add `libcrypto.so.3` to the loader list.
4. **`pkg_resources` plugin loading** (`src/plugins/plugin.py:7,24`) — removal window already open (warning says 2025-11-30); breaks all plugins under new setuptools. Port to `importlib.metadata`.
5. **Packaging metadata is triplicated and wrong in places** — `setup.py:109` names a non-existent PyPI fallback (`umsgpack` vs `u-msgpack-python`), `notify2` extra is unused, `sound` extra names stdlib `winsound`, `platform.dist()` crashes on ≥3.8 (`setup.py:123`). The pyproject rewrite retires all of it.
6. **stem is dormant** — Tor integration may quietly break on 3.14; test `plugins/proxyconfig_stem.py` early or gate it.
7. **Kivy stack pins are 3.14-incompatible** (kivy 2.1.0, Pillow 9.4.0, pydantic 1.10) — exclude from the main lock; separate workspace member or freeze the Android build on its current toolchain.
8. Low risk: msgpack, defusedxml, psutil, qrcode, pyopencl/numpy, pyxdg, coverage, xvfbwrapper are all maintained and 3.14-clean; `mock`, `python_prctl` (native thread names CONFIRMED in 3.14), and the umsgpack fallback can simply be deleted.
