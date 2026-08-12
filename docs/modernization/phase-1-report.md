# Phase 1 Report — Crypto & PoW Correctness on OpenSSL 3

> Executed 2026-08-12 against Python 3.14.6 / OpenSSL 3.5.7 (Linux).
> Scope per [00 — Executive Summary](00-executive-summary.md) Phase 1.
> Golden vectors were captured and committed **before** any code change;
> every fix below is pinned by them. The whole batch was adversarially
> reviewed by a six-lens verification workflow (findings below).

## Outcome

- **Regression suite: 187 passed, 2 xfailed** (was 111 / 2 after Phase 0).
  76 new tests: 35+ consensus golden-vector guards, 26 crypto KATs, and
  failure-mode/hardening guards including the settings-migration,
  addressGenerator-resilience and tr.py process-kill regressions found
  during verification.
- **PoW target math now reproduces Python 2 bit-for-bit** across a
  35-combination cross-checked table (three independent implementations
  agreed on every value before the fix landed).
- **EVP_MD_CTX leak eliminated**: 20k signature verifies grew RSS by
  492 KiB before the fix, 0 KiB after (measured on this machine).
- Boot gates re-verified: foreground `-t` exits 0 clean; daemonized
  `-d -t` boots, all threads up, test-mode self-stop ~60 s later, no
  errors logged.

## Golden vectors first (committed before any fix)

| Suite | Pins |
|-------|------|
| `tests/regression/test_pow_golden_vectors.py` | Exact py2 integer-floor targets for `proofofwork.getTarget` (incl. the `ttl=0` legacy pubkey form the API uses) across 25 combos; the exact acceptance boundary of `protocol.isProofOfWorkSufficient` across 10 combos (accept at target, reject at target+1). Values triple-computed by independent clean-room implementations. Landed as `xfail(strict=True)`, flipped to hard guards by the division fix. |
| `tests/regression/test_crypto_golden_vectors.py` | Byte-exact KATs: `pointMult`/deterministic keys (re-derived via pure-python secp256k1), ripe (hashlib-only), v3/v4 addresses + WIF (clean-room base58check), v4 non-malleability rejection, fixed ECDSA sigs over SHA1+SHA256 incl. the dual-digest fallback, fixed ECIES blob with structural parse and per-region tamper matrix (IV, ephemeral key, ciphertext, MAC). |

ECDSA signatures and the ECIES blob are verify/decrypt-only vectors
(OpenSSL draws random nonces/ephemerals), generated once and
independently verified (9/9 checks) before embedding.

## Fixes applied

| File | Fix |
|------|-----|
| `src/proofofwork.py`, `src/protocol.py` | `/` → `//` in `getTarget` and `isProofOfWorkSufficient`. Under py3 true division the validator was stricter than the network in 35/35 realistic combos (~1 in 15k objects silently rejected) and subject to 53-bit float rounding. |
| `src/api.py` | `disseminatePubkey`'s inline TTL-less target formula replaced by `proofofwork.getTarget(len(payload), 0, …)` — identical math, no duplication. |
| `src/pyelliptic/ecc.py` | `EVP_MD_CTX_new(md_ctx)` → `EVP_MD_CTX_reset(md_ctx)` in `sign`/`verify` (the py2-era `EVP_MD_CTX_init` was mistranslated; ctypes accepted the stray argument variadically and leaked a context per call). All five coordinate calls switched to the generic (non-deprecated) `EC_POINT_get/set_affine_coordinates`. |
| `src/pyelliptic/openssl.py` | Deprecated `_GFp` bindings now optional (no-deprecated OpenSSL builds can load); the pre-1.1.1 fallback for the generic coordinate names now binds `_GFp` instead of the mathematically wrong binary-field `_GF2m`; loader candidates gained `libcrypto.so.3`/`.1.1` sonames for minimal systems without dev symlinks or ldconfig. |
| `src/highlevelcrypto.py` | `pointMult` retry bounded at 10 attempts → `RuntimeError` (was an infinite bare-except busy loop on persistent OpenSSL failure); its `finally` no longer raises `NameError` when the first ctypes call failed. `verify`'s bare `except` narrowed to `except Exception` (Ctrl-C/SystemExit propagate again; still fail-closed). |
| `src/fallback/__init__.py` | Missing RIPEMD160 backend (no hashlib support and no pycryptodome) is now a clear `ImportError` at import time instead of a silent `None` that detonated later inside address generation. |
| `src/helper_bitcoin.py` | Full bytes-correct rewrite (was str+bytes `TypeError` plus an `int == str` compare that was always False) — network-triggerable via v1 address pubkeys under debug logging. Pinned against the Bitcoin wiki's classic pubkey→`16UwLL9Risc…` vector. |
| `src/proofofwork.py` | Shutdown interrupts raise a dedicated `PoWInterrupted` instead of `StopIteration` (PEP 479 hazard); `_doFastPoW` pins `multiprocessing.get_context('fork')` where available (py3.14 defaults to forkserver on Linux, which re-imports the whole app graph per worker); Windows C-DLL self-test passes `b""` not `""`. |
| `src/openclpow.py` | GPU path un-broke for py3: `hexlify`/`unhexlify` replace the removed `str.encode("hex")`/`.decode("hex")`; numpy dtype `str_` → `bytes_`. Untested here (no pyopencl/GPU), but no longer dead-on-arrival. |

## Verification

1. **Golden vector gate** — all 35 division vectors flipped from strict
   xfail to hard pass; all 26 KATs unchanged across the pyelliptic
   refactor.
2. **Leak measurement** — pre-fix ecc.py in an isolated tree: +492 KiB
   RSS per 20k verifies; post-fix: 0.
3. **Boot gate** — foreground and daemonized boots verified. Note for
   future sessions: `bitmessagemain -d` deliberately ends its
   foreground ancestors by SIGTERM (the daemonize ready-protocol), so
   the launching shell reports exit 143 for a *healthy* daemon start —
   easy to misread as a timeout kill. The daemonized child in `-t`
   mode self-stops ~30 s after the last API response and its clean
   shutdown deletes nothing until `state.shutdown` reaches 2.
4. **Adversarial workflow** — six independent lenses (consensus parity,
   ctypes refactor, runtime proof, failure modes, security, test
   quality) over the Phase 1 diff; every finding challenged by two
   independent refuters. Results below.

### Adversarial review findings (all fixed in the same batch)

Fourteen agents: six finder lenses, then two independent refuters per
finding (every finding below survived 2/2 refutation attempts, each
refuter reproducing it end-to-end). The clean sweep is as important as
the findings: the consensus lens verified the three `//` sites
**exactly** equivalent to py2 across a 202,450-case parity scan; the
ctypes lens probed every touched binding against `libcrypto.so.3`
(EVP_MD_CTX_reset present, argtypes correct, create/init/destroy
correctly absent on 3.x); the runtime lens re-proved the import sweep
(41/41), leak-freedom, a real solve→validate PoW round trip, a
fork-context `_doFastPoW` run and 200 helper_bitcoin round-trips; the
test-quality lens re-derived 12 golden vectors from the spec and
matched every literal bit-for-bit.

| Finding (lens) | Fix |
|----------------|-----|
| **v8 settings migration still used true division** (consensus): migrating a settingsversion≤8 keys.dat stored `'3125.0'`-style caps that `getint()` cannot parse, so the sanity check silently replaced the user's max-difficulty caps with the effectively-unlimited `ridiculousDifficulty` values. | `//` restored in `helper_startup.py`; pinned by a subprocess migration test on a crafted legacy keys.dat. |
| **`pointMult`'s new RuntimeError killed the addressGenerator thread permanently** (failure-modes): every API handler and the new-chan dialog then blocked forever on `apiAddressGeneratorReturnQueue`, bricking the single-threaded XML-RPC server. (The old code was no safer — its unguarded `finally` died on the *first* early failure.) | The per-request body of `class_addressGenerator.run()` now runs under try/except/finally: failures are logged, waiters get an empty reply, `task_done()` pairs with every `get()`. Pinned by a live-thread test. |
| **fallback's "install pycryptodome" message was unreachable** (failure-modes): highlevelcrypto's source-vs-package dual import caught the deliberate ImportError and the retry's `No module named 'pybitmessage'` became the final error. | Retry now only on `ModuleNotFoundError`; `depends.check_ripemd160` logs the underlying message. Pinned by an import-machinery test. |
| **`getTarget` returned float again for float TTLs** (consensus): two production callers pass float TTLs. Verifier proved no consensus break (sender-side only, target never above the network boundary), but the int guarantee didn't hold. | `ttl = int(ttl)` on entry; pinned by float-TTL vectors. |

Additional low-severity items triaged from the finder pool: the
unguarded `finally` frees in **all five** pyelliptic methods
(`_generate`, `raw_get_ecdh_key`, `raw_check_key`, `sign`, `verify`)
were masking real errors with `UnboundLocalError` — all now
None-initialized and freed conditionally; the boundary-vector test now
asserts its `eff_ttl` column. Version-gate `>=`-vs-`>` divergence
(unreleased 1.1.0-dev only) and the theoretical fork-with-threads and
SystemExit-during-verify concerns are documented, not changed.

### Found by the boot gate, not the workflow

`tr.translateText` called **`os._exit(0)`** — killing the entire
process from any thread, skipping buffers and cleanup, with exit
code 0 — whenever PyQt4 was missing and `state.enableGUI` was still
True (its default). The real daemon was safe only because `-d`/`-t`
clear the flag; tests and API embeddings importing application modules
directly were exposed (it silently killed pytest mid-run while looking
like a pass). `translateText` now degrades to the plain-text daemon
path, the test suite runs headless via conftest, and three tests pin
the behavior.

## Known-latent items deliberately left (tracked)

- Legacy-provider ciphers (`bf-*`, `rc4`) still listed in
  `cipher_algo` and `EVP_CipherInit_ex`'s return still unchecked
  (`cipher.py:34`) — confirmed non-functional but unused surface;
  prune in a later phase.
- `pyelliptic.ECC()`'s default curve remains `sect283r1`, which fails
  on stock distro OpenSSL 3 (no binary curves). Bitmessage always
  passes `secp256k1`; the trap stays pinned by
  `test_default_binary_curve_unsupported_on_modern_openssl`.
- SHA1 signature acceptance (`highlevelcrypto.verify` dual-digest
  fallback) is intentionally preserved for network compatibility;
  deprecation timeline is a design decision, not a port task.
- The EC layer still rides OpenSSL-3-deprecated `EC_KEY`/`ECDSA_sign`
  APIs (works on 3.5.7, dies on OpenSSL 4/no-deprecated); migration to
  EVP_PKEY or `cryptography`/`coincurve` is a separate project tracked
  in [02 — Cryptography](02-cryptography.md).
- Everything in the Phase 2 catalog (wire bytes sweep, TLS purpose
  swap, msgcoding, knownnodes pickle fallback, SOCKS/UPnP) is
  unchanged and still tracked in [05 — Python 3 Migration](05-python3-migration.md).

## Exit criteria

1. Golden vectors captured, cross-checked, and committed **before**
   the first code change. ✔
2. `pytest tests/` — 187 passed, 2 xfailed. ✔
3. PoW targets byte-identical to Python 2 across the vector table. ✔
4. Crypto KATs unchanged across the pyelliptic refactor; leak gone. ✔
5. Foreground and daemonized boots clean. ✔
