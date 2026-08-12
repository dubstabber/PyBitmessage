# Static Security Analysis

**Scope:** `src/` (excluding `bitmessagekivy`, `translations`, `tests`).
**Environment:** Python 3.14.6, OpenSSL 3.5.7, Linux.
**Tools:** Bandit 1.9.4, Semgrep (p/python + p/security-audit + p/secrets),
pip-audit — all run via `uvx` (no global install needed).
**Date:** 2026-08-12.

> This is a *source* security review to guide the modernization. It is not a
> penetration test or an audit of a running node. Findings are ranked by real
> exploitability, not just tool severity — several tool "High"s are benign in
> context, and one "nosec"-suppressed item is the most serious.

---

## 1. How to reproduce (tool setup)

Everything runs through `uv`/`uvx`, so nothing pollutes the project env:

```bash
# One-off scans (uvx fetches the tool into a throwaway env)
uvx bandit -r src -x src/bitmessagekivy,src/translations,src/tests -ll
uvx bandit -r src -x src/bitmessagekivy,src/translations,src/tests -f json -o bandit.json

uvx semgrep --config=p/python --config=p/security-audit --config=p/secrets \
    --exclude=src/bitmessagekivy --exclude=src/translations --exclude=src/tests src

# Dependency CVE audit (see notes on python_prctl below)
uv pip freeze > frozen.txt
uvx pip-audit -r frozen.txt --desc
```

To make these first-class dev dependencies once the project moves to
`pyproject.toml`:

```toml
[dependency-groups]
security = ["bandit[toml]", "semgrep", "pip-audit"]
```

```bash
uv run bandit -r src -c pyproject.toml
uv run semgrep --config=auto src
uv run pip-audit
```

A ready-to-use Bandit config (put in `pyproject.toml`):

```toml
[tool.bandit]
exclude_dirs = ["src/bitmessagekivy", "src/translations", "src/tests", "src/fallback/umsgpack"]
# B101 assert_used and B110 try_except_pass are noisy here; triage, don't blanket-skip.
```

---

## 2. Tool result summary

Bandit — 52 findings: **3 High, 8 Medium, 41 Low**.

| Test | Sev | Count | What it is |
|------|-----|-------|-----------|
| B324 | High | 3 | `hashlib.md5(...)` without `usedforsecurity=False` |
| B413 | High | 1 | imports the unmaintained **pycrypto** `RIPEMD160` |
| B608 | Medium | 8 | SQL built with `%`-string interpolation |
| B101 | Low | 23 | `assert` used (stripped under `python -O`) |
| B110 | Low | 11 | `try/except: pass` (silent failures) |
| B105 | Low | 2 | "hardcoded password" (both false positives — `''`) |
| B404/B603/B606/B607 | Low | 4 | `subprocess` usage (PoW helper, opencl) |

Semgrep — 8 findings: **2 Error, 6 Warning**.

| Rule | Sev | Location |
|------|-----|----------|
| `detected-private-key` | Error | `src/sslkeys/key.pem:1` |
| `use-defused-xml` | Error | `src/upnp.py:11` |
| `avoid-pickle` | Warning | `src/network/knownnodes.py:104` |
| `weak-ssl-version` | Warning | `src/network/tls.py:31` |
| `ssl-wrap-socket-is-deprecated` | Warning | `src/network/tls.py:89` |
| `insecure-hash-algorithm-md5` ×3 | Warning | `bitmessageqt/__init__.py:3782`, `utils.py:40,84` |

pip-audit — **no known CVEs** in the modern resolved versions
(`pycryptodome 3.23`, `msgpack 1.2.1`, `psutil 7.2.2`, `six 1.17`,
`qrcode 8.2`, `defusedxml 0.7.1`). Caveat: `pip-audit` on the raw
`requirements.txt` fails because `python_prctl` cannot build without
`libcap` headers — audit a resolved/pinned set instead, and note that the
**vendored `pyelliptic` crypto is invisible to pip-audit** (see Finding 3).

---

## 3. Ranked findings (exploitability-adjusted)

### 🔴 S1 — `pickle.load()` of `knownnodes.dat` (RCE on tampered file)
`src/network/knownnodes.py:104` — `knownNodes = pickle.load(source)` (suppressed
with `# nosec B301`). Python `pickle` executes arbitrary code during
deserialization. `knownnodes.dat` lives in the user's data dir; anyone (or any
process/malware) able to write that file gets **code execution** in the
Bitmessage process on next start. It is not attacker-reachable directly over the
network, which is why it's ranked below wormable issues, but the `nosec` hides a
genuine RCE trust-boundary violation.
**Fix:** serialize known nodes as JSON or msgpack (data-only). This is also a
Py3 cleanup opportunity — the on-disk format is already being migrated.
**Severity: High.**

### 🔴 S2 — Shipped private key in the repo
`src/sslkeys/key.pem` is a real PEM private key committed to the source tree
(Semgrep `detected-private-key`), paired with `cert.pem`. It backs the P2P TLS
wrapper (`network/tls.py`). Because every install ships the *same* key, TLS here
provides **encryption but not authentication** — any peer can present it. For
Bitmessage this is partly by design (peers are pseudonymous; identity is
enforced by the object-level crypto, not TLS), but it must be documented as a
non-secret, and it should never be treated as an identity. **Do not** reuse this
pattern for the API/SMTP TLS, which *do* need real certs.
**Fix:** generate the P2P cert/key per-install at first run (already partially
done for other keys); document that `sslkeys/*.pem` is a shared, public
throwaway. **Severity: High (as committed-secret hygiene) / Informational (as
protocol design).**

### 🟠 S3 — XML parsing without `defusedxml` (XXE / billion-laughs)
`src/upnp.py:11` parses SSDP/UPnP XML from the local network with the stdlib
`xml` module (Semgrep `use-defused-xml`). The XML-RPC API surface
(`src/api.py`, `SimpleXMLRPCServer`) is likewise built on stdlib XML. Untrusted
XML through stdlib parsers is vulnerable to entity-expansion DoS and, depending
on the parser, external-entity attacks. `defusedxml` is already an *optional*
extra in `setup.py` but is not actually used on these paths.
**Fix:** route UPnP and the XML-RPC server through `defusedxml`
(`defusedxml.xmlrpc.monkey_patch()` for the API), and make it a hard dependency.
**Severity: Medium–High** (UPnP is LAN-reachable; API is localhost by default).

### 🟠 S4 — TLS: no peer verification + deprecated/removed ssl APIs
`src/network/tls.py`:
- `context.check_hostname = False` and `context.verify_mode = ssl.CERT_NONE`
  (lines 75–76) — no certificate verification. As with S2 this is intentional
  for the pseudonymous P2P mesh, but it means the TLS layer is
  **confidentiality-only**; do not let this pattern leak into API/SMTP TLS.
- `ssl.PROTOCOL_TLS` / `PROTOCOL_SSLv23` / `PROTOCOL_TLSv1` (lines 22–31) are
  **deprecated** in modern `ssl`.
- `ssl.wrap_socket(...)` (line 89) was **removed in Python 3.12** — this branch
  will `AttributeError` at runtime. The primary path already uses
  `context.wrap_socket` (line 85), so the dead branch is likely unreachable, but
  it must be deleted during the port. (The maintainers already added an
  OpenSSL-3 guard — `OP_NO_TLSv1_3` because secp256k1 isn't valid for TLS 1.3 —
  at lines ~78–84, so this area has had partial attention.)
**Fix:** drop the legacy branch, replace deprecated constants with an
`ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER/CLIENT)` + explicit
`minimum_version = ssl.TLSVersion.TLSv1_2`. **Severity: Medium** (runtime
breakage) + **Low** (crypto posture, by-design).

### 🟠 S5 — SQL built with string interpolation (8×)
`%`-formatted SQL in `src/api.py:559,573,576,580,586`,
`src/bitmessagecurses/__init__.py:990,1043`, `src/bitmessageqt/__init__.py:4133`.
**Reviewed:** in every case the interpolated token is an internal constant
(a table/column name chosen by a literal `if`, or a fixed `'%%'` wildcard), and
the *user-controlled* values are passed as bound `?` parameters. So these are
**not** currently injectable. However, string-built SQL is fragile: a later edit
that interpolates a user value would silently become injectable.
**Fix:** whitelist table/column names via a dict and keep all values
parameterized; add a lint rule forbidding `%`/`.format`/f-strings in
`sqlQuery`. **Severity: Low now / Medium as latent risk.** (The project's own
SQL helper `helper_sql.py` correctly uses bound parameters — good baseline.)

### 🟡 S6 — MD5 used for non-security identicons (tool "High", real Low)
`bitmessageqt/__init__.py:3782`, `utils.py:40,84` hash an address with MD5 to
derive an avatar/identicon *filename*. Not a security use.
**Fix:** add `usedforsecurity=False` (also required for FIPS builds where MD5 is
disabled). **Severity: Low.**

### 🟡 S7 — Unmaintained pycrypto fallback for RIPEMD160
`src/fallback/__init__.py:21` falls back to `from Crypto.Hash import RIPEMD160`
(pyCrypto, unmaintained, CVE-prone) when `hashlib.new('ripemd160')` raises. On
OpenSSL 3 builds that ship RIPEMD160 only in the *legacy* provider, this
fallback fires. RIPEMD160 is **mandatory** for every Bitmessage address, so this
path matters.
**Fix:** make `pycryptodome` (not pyCrypto) the fallback — its
`Crypto.Hash.RIPEMD160` is API-compatible and maintained — or require the
OpenSSL legacy provider. On this test machine `hashlib.new('ripemd160')` works,
so the fallback is dormant here. **Severity: Low (security) / Medium (upgrade
correctness — see the crypto doc).**

### 🟡 S8 — Non-crypto RNG is correctly separated (positive finding)
`src/helper_random.py` uses stdlib `random` and its docstring explicitly says
*"Not suitable for security / cryptography operations."* The security-sensitive
RNG (`highlevelcrypto.randomBytes`) correctly uses `os.urandom()` with an
OpenSSL `RAND` fallback. Verified: keys and IVs come from the CSPRNG path. No
action needed — just don't let `helper_random` creep into key/nonce generation.

### ⚪ S9 — Low-noise items to triage, not blanket-suppress
- **`try/except: pass` ×11 (B110):** silent failure swallowing; several are in
  network teardown paths. Audit each; log instead of pass.
- **`assert` ×23 (B101):** stripped under `python -O`. Ensure none guard
  security invariants.
- **`subprocess` (B404/B603/B606/B607):** the PoW C-helper and OpenCL launch
  external processes; args are not attacker-controlled. Low risk; pin absolute
  paths.
- **`B105` hardcoded password ×2:** false positives (`== ''` comparisons in
  `addressvalidator.py`).

---

## 4. Crypto-review notes (things tools can't see)

- **Checksum/MAC comparisons:** verify all message-checksum and HMAC checks use
  constant-time comparison (`hmac.compare_digest`), not `==`. The ECIES decrypt
  in `pyelliptic/cipher.py` does MAC-then-decrypt — confirm the MAC check is
  constant-time during the port. (Cross-reference the crypto deep-dive doc.)
- **Vendored crypto is unaudited supply chain:** `src/pyelliptic/` is a fork of
  an abandoned library talking to `libcrypto` via `ctypes`. It is invisible to
  `pip-audit`. Longer term, migrating address/message crypto to `coincurve`
  (libsecp256k1) or `cryptography` removes both the OpenSSL-3 low-level-API risk
  and this supply-chain blind spot.
- **PoW target formula** has a Python 2→3 division-semantics change
  (`/` floor vs true) — a *consensus* concern, covered in the migration doc and
  pinned by `tests/regression/test_proofofwork.py`.

---

## 5. Priority order for remediation

1. **S1** — remove `pickle` from `knownnodes` (RCE hygiene). *Small.*
2. **S3** — `defusedxml` for UPnP + XML-RPC API. *Small.*
3. **S4** — modern `ssl.SSLContext`, delete removed `ssl.wrap_socket` branch
   (also a Py3.12 correctness fix). *Small.*
4. **S2** — per-install P2P cert generation + document `sslkeys` as non-secret.
   *Medium.*
5. **S7** — pycryptodome (not pyCrypto) RIPEMD160 fallback. *Small.*
6. **S5/S6/S9** — SQL name-whitelisting, `usedforsecurity=False`, triage
   `except: pass`. *Small, ongoing.*
7. **Long term** — replace vendored `pyelliptic` with a maintained,
   audited EC library. *Large.*
