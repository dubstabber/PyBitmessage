# PyBitmessage Python-3 Modernization Regression Suite

This `tests/` tree is a **characterization / regression harness** created to
guard the Python 2 → Python 3.14 upgrade. It is separate from the project's
original suite in `src/tests/` and is designed to run *before, during, and
after* the port without installing the package.

## Why it exists

The port has to change load-bearing crypto, protocol, and networking code. This
suite locks in the *current, verified-correct* behavior of the pieces that
already work under Python 3.14, so a refactor that silently breaks them fails
loudly. It also encodes the known breakages as tracked expected-failures, giving
a live progress bar of the migration.

## Two tiers of tests

| Tier | Marker | Meaning |
|------|--------|---------|
| **Green now** | *(none)* | Runs and passes on Python 3.14 today. A failure = regression. |
| **Known breakage** | `xfail(strict=False)` + `known_python3_breakage` | Currently fails because of a Python 3.12+ stdlib removal. Flips to **XPASS** when the port fixes the cause — that's your signal the fix landed. |

When a `known_python3_breakage` test turns **XPASS**, promote it: remove the
`xfail`, and (for import checks) move the module from `BROKEN_NOW` to
`IMPORTABLE_NOW` in `regression/test_python3_port_status.py`.

## What's covered

| File | Subject | Status |
|------|---------|--------|
| `test_crypto_highlevel.py` | `highlevelcrypto` sign/verify, ECIES, hashing, WIF, RNG (secp256k1) | green |
| `test_pyelliptic_ecc.py` | `pyelliptic` ECC on secp256k1 **+ the `sect283r1` GF2m trap** | green |
| `test_addresses.py` | varint + Base58 address encode/decode + checksum | green |
| `test_proofofwork.py` | PoW acceptance algorithm & target formula; **Py2/3 division hazard** | green (+1 xfail) |
| `test_serialization.py` | msgpack round-trip; **vendored umsgpack fallback breakage** | green (+1 xfail) |
| `test_randomtrackingdict.py` | download-scheduler dict semantics | green |
| `test_python3_port_status.py` | live import-status map of the whole port | green + xfail |
| `test_protocol_wire.py` | wire framing/checksum (needs `protocol` to import) | xfail until port |

## Running

```bash
# 1. Create the environment from the lockfile (Phase 3: uv + pyproject.toml)
uv sync --group dev

# 2. Run the suite from the repo root
uv run pytest tests/                # uses tests/pytest.ini
uv run pytest tests/ -v             # verbose, shows every xfail reason
uv run pytest tests/ -m crypto      # only crypto tests
uv run pytest tests/ --cov=src      # with coverage
```

`tests/conftest.py` puts `src/` on `sys.path`, so the suite also runs
without installing the package (any env with the dev deps will do).

## Baseline (Python 3.14.6, OpenSSL 3.5.7, 2026-08)

```
352 passed, 1 xfailed        # during Phase 4 (API hardening + Tor)
```

Two markers gate the tests that need more than a Python interpreter:

* `slow` — starts a real daemon (foreground SIGTERM shutdown, daemon-mode
  file permissions). Deselect with `-m 'not slow'`.
* `tor` — needs a real `tor` binary and the `tor` extra, and is skipped
  unless `PYBITMESSAGE_TEST_TOR=1` is set, so CI stays hermetic::

      uv sync --extra tor
      PYBITMESSAGE_TEST_TOR=1 uv run pytest tests/ -m tor

The Phase 2 baseline was `257 passed, 2 xfailed`, Phase 1 was
`187 passed, 2 xfailed` and Phase 0 was `111 passed, 2 xfailed`.
Phase 1 added the PoW consensus golden vectors, the crypto known-answer
suites and the failure-mode hardening guards; Phase 2 added the
wire/codec golden vectors, the network wire-path guards, the TLS 1.2
loopback handshake test, the SOCKS/UPnP/knownnodes tests and a
deterministic message send→receive round-trip; Phase 3 added the plugin
loader characterization (importlib.metadata port), the OS thread-naming
tests (python_prctl drop), the packaging/checkdeps guards, the API
response-marshalling tests (the `jsonrpclib-pelix` str/bytes break) and
the foreground-shutdown test, and retired the vendored-umsgpack xfail by
deleting the fallback and making msgpack a hard dependency. Phase 4 added
the API hardening and encoding suites (found by driving a live daemon's
API), the onion addressing guards, the proxy-configuration tests and the
opt-in live Tor suite (see `docs/modernization/phase-{1,2,3}-report.md`
and `PLAN.md`).

Pre-Phase-0 baseline was `80 passed, 21 xfailed`; the Phase 0 boot fixes
(`SafeConfigParser` → `ConfigParser`, `distutils` removal, the Py3 exit gate,
`sqlite3.version`) flipped 20 xfails to XPASS and they were promoted to hard
regression guards. The last remaining xfail, `class_smtpServer` (stdlib
`asyncore`/`smtpd`, removed in 3.12; a config-gated optional feature), was
retired in Phase 4.4 by removing the feature rather than porting it to
`aiosmtpd` — so there are no xfails left. See `docs/modernization/` for the
full analysis and remediation roadmap.
