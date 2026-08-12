# Cryptography

> The ECC/OpenSSL ctypes stack, address crypto, RNG, proof-of-work, and OpenSSL 3.x risk.
>
> *Analyzed on Python 3.14.6 / OpenSSL 3.5.7 (Linux). Generated 2026-08-12 as part of the Python 3 modernization analysis. Every non-trivial claim is cited as `file:line`. Findings marked CONFIRMED were verified by running code on the target interpreter.*

## Cryptography

### Architecture overview

All asymmetric crypto (ECDH, ECDSA, ECIES, blind signatures) is done through a **vendored, patched fork of pyelliptic** (`src/pyelliptic/`, Yann GUIBET's 2011 library, modified by Bitmessage devs), which is a hand-rolled **ctypes wrapper around libcrypto** (`src/pyelliptic/openssl.py`). There is no `cryptography`, no `pyca`, no `libsecp256k1` — the app dlopens `libcrypto.so` and calls the **legacy low-level EC_KEY/EC_POINT/BN API** directly. `src/highlevelcrypto.py` is the application-facing facade; hashing is stdlib `hashlib` plus OpenSSL one-shot `HMAC`. The protocol curve is **secp256k1** everywhere (`src/highlevelcrypto.py:137`, `165`, `178`, `183`), signatures are DER-encoded ECDSA over SHA1-or-SHA256, and message encryption is an ECIES construction (ephemeral ECDH → SHA512 KDF → AES-256-CBC + HMAC-SHA256).

### Runtime verification (CONFIRMED, executed on Python 3.14.6 / OpenSSL 3.5.7)

I ran a full-stack probe (scratchpad `crypto_probe.py`) importing from `./src`. **The core crypto stack does not merely import — it functions correctly end-to-end under Python 3.14 + OpenSSL 3.5:**

| Check | Result |
|---|---|
| `pyelliptic` loads libcrypto | OK — loaded `libcrypto.so`, reports `OpenSSL 3.5.7`, hexversion `0x30500070` |
| `hashlib.new('ripemd160')` | OK (RIPEMD160 is in OpenSSL's default provider since 3.0.7) |
| `random_keys()` / `pointMult` / `privToPub` | OK (65-byte `\x04` pubkey) |
| ECDSA sign/verify, SHA256 and SHA1, tamper rejected | OK |
| ECIES `encrypt`/`decrypt` roundtrip, tampered MAC rejected | OK |
| ECDH key agreement symmetric between two keypairs | OK |
| WIF encode/decode roundtrip (bytes input) | OK |
| WIF decode with **str** input | **FAIL** — `TypeError` (all in-tree callers `.encode()` first, see below) |
| `encodeAddress`/`decodeAddress` v4 roundtrip | OK |
| ECC blind signature full roundtrip (`eccblind.py`) | OK |
| `Cipher('aes-256-cbc')` | OK |
| `Cipher('bf-cbc')`, `Cipher('rc4')` | **FAIL** — legacy provider not loaded in OpenSSL 3.x |
| HMAC-SHA256, PBKDF2 | OK |
| `import proofofwork` | **FAIL** — `configparser.SafeConfigParser` cascade via `bmconfigparser` |
| Pure-python PoW inner loop (logic replicated standalone) | OK — finds valid nonce |
| `helper_bitcoin` | **FAIL** — import cascade + py2-only bytes handling |

So the porting risk is *not* "does OpenSSL 3 still work" (it does, today) — it is (a) the wrapper's total dependence on APIs OpenSSL has deprecated and may remove, and (b) specific py2-isms in the PoW and Bitcoin-address paths.

### `src/pyelliptic/openssl.py` — complete ctypes binding inventory vs OpenSSL 3.x

`_OpenSSL.__init__` (`openssl.py:103-616`) binds the following libcrypto symbols. Status legend: **DEPRECATED-3.0** = declared deprecated in OpenSSL 3.0 but still exported by default builds (removed only if OpenSSL is compiled `no-deprecated`); **LEGACY-PROVIDER** = symbol exists but the algorithm fails at runtime unless the legacy provider is loaded; **GATED-OK** = only bound on old OpenSSL, correctly version-gated.

**EC_KEY family — all DEPRECATED-3.0** (replaced by EVP_PKEY/OSSL_PARAM API):

| Symbol | openssl.py line |
|---|---|
| `EC_KEY_free` | 150 |
| `EC_KEY_new_by_curve_name` | 154 |
| `EC_KEY_generate_key` | 158 |
| `EC_KEY_check_key` | 162 |
| `EC_KEY_get0_private_key` | 166 |
| `EC_KEY_get0_public_key` | 170 |
| `EC_KEY_get0_group` | 174 |
| `EC_KEY_set_private_key` | 201 (re-bound again at 274 — duplicate) |
| `EC_KEY_set_public_key` | 206 |
| `EC_KEY_set_group` | 211 |
| `EC_KEY_OpenSSL` | 280 (bound when hexversion ≥ 1.1.0) |
| `EC_KEY_set_method` | 284 |

**ECDH / ECDSA — DEPRECATED-3.0:**

| Symbol | Line | Note |
|---|---|---|
| `ECDH_compute_key` | 298 | the sole ECDH primitive used (`ecc.py:252`) |
| `ECDSA_sign` | 407 | raw-digest signing (`ecc.py:378`) |
| `ECDSA_verify` | 413 | `ecc.py:379`, `ecc.py:442` |
| `i2o_ECPublicKey` | 464 | used by `highlevelcrypto.pointMult` (`highlevelcrypto.py:146-148`) |
| `ECDH_OpenSSL` / `ECDH_set_method` | 289-296 | GATED-OK — removed in OpenSSL 1.1.0, only bound when hexversion < 1.1.0 |

**EC_POINT coordinate functions — the `_GFp` variants are DEPRECATED-3.0 and bound *unconditionally*:**

- `EC_POINT_get_affine_coordinates_GFp` — `openssl.py:178-185`, **no try/except**. Used directly at `ecc.py:179` (keygen).
- `EC_POINT_set_affine_coordinates_GFp` — `openssl.py:216-223`, **no try/except**. Used at `ecc.py:227`, `306`, `358`, `423`.
- `EC_POINT_set_compressed_coordinates_GFp` — fallback binding at `openssl.py:244-245`.
- The generic (non-deprecated) `EC_POINT_get/set_affine_coordinates` are also bound (`openssl.py:187-199`, `225-237`) but **only `eccblind.py` uses them**; `ecc.py` still calls the `_GFp` names. On an OpenSSL built with `no-deprecated`, the unconditional `_GFp` bindings raise `AttributeError` inside `_OpenSSL.__init__`, `loadOpenSSL()`'s blanket `except` (`openssl.py:827`) swallows it, and the user gets the misleading "Couldn't find and load the OpenSSL library" (`openssl.py:829`). CONFIRMED fine on stock Fedora OpenSSL 3.5.7; SUSPECTED failure on `no-deprecated` builds.
- Worse, the pre-1.1.1 fallback for the generic names binds the **`_GF2m`** (binary-field) variants (`openssl.py:192-193`, `230-231`) — mathematically wrong for prime curves; dormant on any modern OpenSSL but a landmine.

**Not deprecated / safe on 3.x:** `BN_new/free/clear_free/num_bits/bn2bin/bn2binpad(optional, 136-143)/bin2bn` (116-148), blind-sig BN ops `BN_CTX_new/dup/rand/set_word/mul/mod_add/mod_inverse/mod_mul/lshift/sub_word/cmp/is_odd/bn2dec` (491-568), `EC_GROUP_new_by_curve_name/get_order/get_cofactor/get0_generator` (570-588), `EC_POINT_new/free/mul/copy/add/cmp/set_to_infinity` (253-272, 590-613), `EVP_CIPHER_CTX_new/reset/free`, `EVP_CipherInit_ex/Update/Final_ex` (305-382), `EVP_Digest*` (384-405), `EVP_MD_CTX_new/reset/free` (420-430, GATED correctly vs the removed-in-1.1.0 `EVP_MD_CTX_create/init/destroy` at 438-448), `EVP_sha1/sha256/sha512` (432, 460, 468), `RAND_bytes` (456), one-shot `HMAC` (472 — note the one-shot `HMAC()` is *not* deprecated in 3.0; only the `HMAC_CTX_*`/`HMAC_Init_ex` family is, and this code correctly uses the one-shot), `PKCS5_PBKDF2_HMAC` (479).

**LEGACY-PROVIDER ciphers (CONFIRMED broken at runtime):** `EVP_bf_cbc` (348), `EVP_bf_cfb64` (352), `EVP_rc4` (356). The symbols resolve, `EVP_CipherInit_ex` fails silently (return value **unchecked** at `cipher.py:34-35`), and the error only surfaces as `EVP_CipherUpdate FAIL` (`cipher.py:65`). Bitmessage's protocol only uses `aes-256-cbc`, so this is dead surface — but it should be pruned from `cipher_algo` (`openssl.py:618-643`) rather than left to fail confusingly.

**Version-detection and structs:**
- `get_version()` (`openssl.py:43-72`) handles 1.1/3.x (`OpenSSL_version`/`OpenSSL_version_num`) and 1.0 (`SSLeay*`). If both fail it returns `(None, None, None)`; under py3, `self._version.startswith(...)` (`openssl.py:109`) then raises `AttributeError` and `None >= 0x10100000` (`openssl.py:279`) would raise `TypeError` (py2 silently compared `None < int`). Cosmetic on mainstream builds.
- The `BIGNUM` and `EC_POINT` `ctypes.Structure` definitions (`openssl.py:75-95`) mirror **pre-1.1.0 internal layouts** that have been opaque since 1.1.0. They are only ever used as typed pointers, never dereferenced field-wise (verified by grep), so they are harmless — but misleading and should become `c_void_p`.
- Version gates are inconsistent: `openssl.py` uses `>= 0x10100000` (279, 360, 419) while `ecc.py`/`cipher.py` use `> 0x10100000` (`ecc.py:248, 334, 369, 392, 407, 433, 459`; `cipher.py:86`). Exactly-1.1.0 would bind new symbols but call old names → `AttributeError`. Theoretical today.
- `loadOpenSSL()`'s candidate list (`openssl.py:804-822`) never includes `libcrypto.so.3`; it worked here because the dev symlink `libcrypto.so` exists and `find_library('ssl')` is a fallback. On minimal containers without ldconfig/dev symlinks this fails. SUSPECTED packaging risk.

### `ecc.py`, `cipher.py`, `hash.py` — mechanics and defects

**ECIES** (`ecc.py:473-514`): ephemeral keypair per message → `ECDH_compute_key` raw shared secret → `key = SHA512(secret)`; `key_e = key[:32]` AES-256-CBC key, `key_m = key[32:]` HMAC key. Wire format `IV(16) ‖ ephemeral pubkey(70) ‖ ciphertext ‖ HMAC-SHA256(32)` computed over everything before the MAC (`ecc.py:492-494`). Decrypt verifies MAC with a constant-time compare (`hash.py:11-33`, `equals` at `ecc.py:510`) **before** decrypting — correct encrypt-then-MAC order.

**ECDSA** (`ecc.py:326-462`): digest computed via EVP (`EVP_DigestInit_ex/Update/Final_ex`), then raw `ECDSA_sign` (k-nonce generated internally by OpenSSL's CSPRNG). Sign self-verifies before returning (`ecc.py:379-382`) — good hygiene.

Defects found by reading (all CONFIRMED against the source; the leak mechanism confirmed at runtime):

1. **EVP_MD_CTX leak on every sign and every verify.** `md_ctx = OpenSSL.EVP_MD_CTX_new()` at `ecc.py:335`/`408`, then the code calls `OpenSSL.EVP_MD_CTX_new(md_ctx)` again at `ecc.py:370` and `ecc.py:434`. Since `EVP_MD_CTX_new.argtypes = []` (`openssl.py:422`), ctypes treats the extra argument as variadic and **the call succeeds, allocating a second context whose pointer is discarded** — I confirmed at runtime that the extra-arg call returns a fresh pointer. This was a mechanical mistranslation of the old `EVP_MD_CTX_init(md_ctx)` when 1.1.0 support was added. A long-running node leaks one `EVP_MD_CTX` per signature verification, and `highlevelcrypto.verify` with `digestAlg=None` verifies **twice** (SHA1 then SHA256, `highlevelcrypto.py:225-232`) for every network object.
2. **Hardcoded 32-byte ECDH buffer** — `ecc.py:215` (`malloc(0, 32)`) and `ecc.py:253` (`ECDH_compute_key(..., 32, ...)`) only work for ≤256-bit curves, yet the class default curve is `sect283r1` (`ecc.py:56`). Latent — Bitmessage always passes secp256k1 — but the default is a trap.
3. `EVP_CipherInit_ex` return value unchecked (`cipher.py:34-35`), and its argtypes declare 3 parameters while 6 are passed (`openssl.py:307-309`) — functional (non-variadic callee, standard call ABI) but zero type-safety.
4. `Cipher.__del__` (`cipher.py:84-90`) calls both `EVP_CIPHER_CTX_reset` and `EVP_CIPHER_CTX_free` — fine on 3.x — but raises `AttributeError` noise if `__init__` failed before `self.ctx` was set.

### `eccblind.py` / `eccblindchain.py`

ECC blind signatures (Nikooghadam-Zakerolhosseini scheme) over secp256k1, used for the (optional) certification chain. Uses only non-deprecated primitives: `EC_GROUP_*`, `EC_POINT_mul/add/cmp`, `BN_rand`/`BN_mod_*` — **notably it already uses the generic `EC_POINT_get/set_affine_coordinates` and `EC_POINT_set_compressed_coordinates`** (`eccblind.py:153, 162-164, 187-191`), so this module is the *most* OpenSSL-3-ready file in the package. CONFIRMED full blind-sign/unblind/verify roundtrip works on 3.5.7. Blinding factors and `k` come from `BN_rand` (`eccblind.py:121-127`) — OpenSSL CSPRNG, correct. `verify` checks `EC_POINT_cmp` result explicitly for the error case (`eccblind.py:384-386`). `ECCBlindChain.verify` returns `None` (falsy) rather than `False` on an empty chain (`eccblindchain.py:52`) — sloppy but fail-closed.

### `arithmetic.py`

Pure-python secp256k1 (used only for base conversions and as a reference implementation — `highlevelcrypto` uses it exclusively for base58/hex conversions, not point math on hot paths). It is **bytes-native under py3**: `get_code_string` returns bytes (`arithmetic.py:25-41`), and `decode()` on a **str** input raises `TypeError: argument should be integer or bytes-like object` — CONFIRMED at runtime (`b'123...'.find('1')` is illegal in py3). All in-tree callers pass bytes (WIF callers `.encode()` first: `class_singleWorker.py:206-210`, `1117-1119`, `shared.py:104-107`). Two py2-only dead functions remain: `bin_to_b58check` (`arithmetic.py:156-161`, `'\x00' + inp` str+bytes concat, str-pattern `re.match` on bytes) and its caller `pubkey_to_address` — no in-tree callers (grep-verified); should be deleted or fixed.

### `src/highlevelcrypto.py`

- **Key derivation**: `random_keys()` = 32 bytes `os.urandom` → `pointMult` (`highlevelcrypto.py:96-100`); `deterministic_keys(passphrase, nonce)` = `sha512(passphrase + nonce)[:32]` (`highlevelcrypto.py:103-107`). Note: *single unsalted SHA512, no KDF stretching* — weak passphrases for deterministic addresses are cheaply brute-forceable. Long-standing Bitmessage design property, not a port regression, but worth stating in a security doc. Py3 hazard (SUSPECTED): `passphrase + nonce` requires bytes; the queue producers (QT GUI / API) must be audited to enqueue bytes, else `TypeError` at `class_addressGenerator.py:257-263`.
- **`pointMult`** (`highlevelcrypto.py:124-160`): EC_KEY + `EC_POINT_mul` + deprecated `i2o_ECPublicKey` to serialize the uncompressed pubkey. It sits in a `while True:` with a **bare `except` + `time.sleep(0.2)` retry** — a workaround for a rare Windows access violation. If OpenSSL ever fails persistently (e.g. missing deprecated symbol), this becomes an **infinite busy loop spamming tracebacks** instead of an error. Also, the `finally` block (`157-160`) references `pub_key/priv_key/k` which are unbound if the first ctypes call raised → `NameError` from `finally`.
- **Sign/verify** (`highlevelcrypto.py:199-238`): signing defaults to SHA256 (`sign`, line 210); verification with `digestAlg=None` accepts **SHA1 or SHA256** (`225-232`) for backward compatibility (issue #953 referenced in the module docstring). This doubles verification cost per object (and doubles the MD_CTX leak above) and keeps a SHA1-forgery surface alive; a deprecation timeline belongs in the design doc. `verify` ends in a bare `except: return False` (`237-238`) — fail-closed, but it also silently converts infrastructure breakage (a broken binding after an OpenSSL upgrade) into "every signature on the network is invalid", which would look like a mass-drop, not an error. It also swallows `KeyboardInterrupt`/`SystemExit`.
- **ECIES entry points** `encrypt/decrypt/makeCryptor/makePubCryptor` (`165-194`) pin `secp256k1` and use the pyelliptic wire pubkey format built by `hexToPubkey` (`110-114`, curve id `0x02ca` = 714 = secp256k1). CONFIRMED working roundtrip.

### Address crypto

- **`src/addresses.py`** — CONFIRMED py3-clean at runtime. `encodeAddress` builds `varint(version) ‖ varint(stream) ‖ ripe` with leading-zero stripping (v4 uses `lstrip(b'\x00')`, `addresses.py:160`), checksum = first 4 bytes of `double_sha512` (`addresses.py:165`, delegating to `highlevelcrypto.double_sha512`, `highlevelcrypto.py:84-86`), then integer→Base58 (`ALPHABET` str, `addresses.py:18`). `decodeAddress` enforces v4 non-malleability (leading `\x00` in ripe rejected, `addresses.py:252-255`) and minimal varint encoding (`decodeVarint`, `addresses.py:87-139`). Py2 relic `hex(integer)[2:].rstrip('L')` at `addresses.py:193` is harmless under py3. The address digest is `RIPEMD160(SHA512(pubSign ‖ pubEnc))` via `highlevelcrypto.to_ripe` (`highlevelcrypto.py:74-81`) → `fallback.RIPEMD160Hash`. **RIPEMD160 availability**: `src/fallback/__init__.py:17-25` probes `hashlib` and falls back to pycryptodome, which is **not installed**; if a distro OpenSSL lacks ripemd160 (any 3.0.0–3.0.6, or ripemd disabled), `RIPEMD160Hash` is silently set to `None` (`fallback/__init__.py:23`) and the app dies later with `'NoneType' object is not callable`. On this machine hashlib ripemd160 works (CONFIRMED). Recommend a pure-python RIPEMD160 fallback or a hard startup check.
- **`src/helper_bitcoin.py`** — **CONFIRMED broken under py3**, twice over: (a) currently unimportable via the `debug`→`bmconfigparser` cascade; (b) even fixed, `'\x00' + ripe.digest()` is str+bytes `TypeError` (`helper_bitcoin.py:22`, `46`), and `binaryBitcoinAddress[0] == '\x00'` compares `int == str`, always `False` under py3 (`helper_bitcoin.py:28`, `52`), silently dropping the leading-`1` count. Called from `class_objectProcessor.py:587-588` when processing **v1 address pubkeys** — a rare but network-triggerable code path that will raise `TypeError` in the object processor thread.
- **`src/helper_ackPayload.py`** — py3-clean (its `privToPub(hexlify(...))`/`encrypt` path exercises only bytes; equivalent flow CONFIRMED in the probe). Stealth-level-2 acks encrypt a CSPRNG dummy message to a CSPRNG dummy key (`helper_ackPayload.py:27-34`); only the dummy *length* comes from the non-crypto RNG (`helper_random.randomrandrange(234, 801)`, line 32) — see below.

### Randomness

**All key/nonce/IV material comes from CSPRNGs — no violations found:**

- Keys: `highlevelcrypto.randomBytes` = `os.urandom` with `OpenSSL.rand` (`RAND_bytes`, retry-checked loop at `openssl.py:725-740`) as fallback (`highlevelcrypto.py:64-69`).
- ECIES ephemeral keys: `EC_KEY_generate_key` (OpenSSL RAND) via `ECC.__init__` → `_generate` (`ecc.py:78`, `162-195`).
- ECDSA `k`: internal to OpenSSL `ECDSA_sign`.
- AES IVs: `Cipher.gen_IV` → `OpenSSL.rand` (`cipher.py:52-56`).
- Blind-signature secrets: `BN_rand` (`eccblind.py:121-127`).

`src/helper_random.py` wraps the stdlib `random` module (Mersenne Twister) and its own docstring says "Not suitable for security" (`helper_random.py:1`). Its uses are all non-key-material, verified by grep: TTL fuzzing ±300s (`class_singleWorker.py:264, 331, 416, 500, 602, 902, 1404, 1480`), dummy-ack length (`helper_ackPayload.py:32`), peer sampling (`randomtrackingdict.py:123`, `helper_startup.py:171`), API port choice (`api.py:245`), connection-layer jitter (`src/network/*`), and the anti-self-connect node nonce (`protocol.py:84`). None of these are secret-keying uses; the residual concern is **fingerprinting/traffic analysis** — MT19937 outputs (TTL fuzz, ack lengths) are predictable given state, which marginally weakens the stealth-ack and timing obfuscation. Low severity; switching these to `random.SystemRandom` is a one-line hardening.

One py2→3 behavioral note: under py3, `random.sample`/`shuffle` behavior differs on dict views (must be sequences) — `randomtrackingdict` already maintains a list, fine.

### Proof of work

Four backends selected in `proofofwork.run` (`proofofwork.py:296-313`): OpenCL GPU → C extension → multiprocessing "fast" python → single-thread "safe" python.

- **C extension NOT built** — CONFIRMED, no `.so` in `src/bitmsghash/` (only `bitmsghash.cpp`, `.cl`, Makefiles). `init()` (`proofofwork.py:346-408`) tries to dlopen then auto-`make` (`buildCPoW`, `265-293`). The exported interface `extern "C" unsigned long long BitmessagePOW(unsigned char* starthash, unsigned long long target)` (`bitmsghash.cpp:127`) matches the ctypes call in `_doCPoW` (`proofofwork.py:169-182`); nothing Python-version-specific here (pure ctypes, no CPython API), so the C path should work under py3 once built. The Windows-only self-test passes a **str** `""` to `_doCPoW` (`proofofwork.py:364`, `375`) — `ctypes.create_string_buffer(str, 64)` is a py3 `TypeError`, so on Windows the C DLL would never validate (SUSPECTED, not run).
- **Pure-python fallback works under py3** — CONFIRMED: I replicated `trial_value` + `getTarget` + the `_doSafePoW` loop standalone and it finds a valid nonce (`pack('>Q', nonce) + initialHash` double-SHA512, all bytes-clean, `proofofwork.py:98-125`). However the **module itself cannot be imported** today (CONFIRMED `AttributeError: SafeConfigParser` via `from bmconfigparser import config` at `proofofwork.py:20`) — the config fix is a prerequisite.
- **PoW target arithmetic changed semantics py2→py3 — CONFIRMED numerically.** `getTarget` (`proofofwork.py:318-324`) and the validator `protocol.isProofOfWorkSufficient` (`protocol.py:307-310`) both compute `2**64 / (ntpb * (len + 8 + extra + ((TTL*(len+8+extra)) / 2**16)))` with `/`. Under py2 both divisions floored; under py3 they are true division returning **float**. I compared 20 realistic (length, TTL) combinations: **19/20 produce different targets**, e.g. payload=100, TTL=300 → py3 target 16,572,821,630,274 vs py2 16,573,894,046,459 (py3 is ~6.5×10⁻⁵ *stricter* because the inner `/2**16` no longer floors). Consequences: py3 senders slightly overwork (harmless); py3 **validators reject borderline objects that py2 nodes accept** (~1 in ~15,000 objects), a small but real network-consistency fault, plus the target is now subject to float 53-bit rounding. Fix: restore `//` in both files (and keep `int(target)` at `proofofwork.py:301`).
- **GPU path is py2-only — CONFIRMED by reading**: `initialHash.encode("hex")` (`proofofwork.py:187`) — bytes have no `.encode`; and `("0000000000000000" + hash_).decode("hex")` (`src/openclpow.py:86`) — `str.decode` removed in py3. Broken the moment a user enables OpenCL; needs `hexlify`/`unhexlify`. (`pyopencl`/`numpy` aren't installed here anyway.)
- **Control flow**: PoW interruption is signaled by `raise StopIteration("Interrupted")` (`proofofwork.py:123, 152, 160, 180, 205, 300`) and grep shows **no `except StopIteration` anywhere in `src/`** — the singleWorker thread just dies on shutdown, same as py2; but PEP 479 makes this a `RuntimeError` if any of this ever runs inside a generator. Replace with a dedicated exception.
- **`_doFastPoW` + Python 3.14**: the default `multiprocessing` start method on Linux is no longer `fork` (3.14 switched to `forkserver`); workers must re-import `proofofwork`, which drags in the whole `bmconfigparser`/`state` import graph in the child. After the config fix this likely works but is heavy and easy to deadlock with a partially-initialized app; consider an explicit `get_context('fork')` or a slimmer worker module (SUSPECTED, untestable until imports are fixed).

### Python 2→3 crypto correctness hazards (consolidated)

| Location | Hazard | Status |
|---|---|---|
| `proofofwork.py:318-324`, `protocol.py:307-310` | `/` vs `//`: PoW targets differ from py2 nodes; float precision | **CONFIRMED** (numeric comparison) |
| `proofofwork.py:187`, `openclpow.py:86` | `.encode("hex")`/`.decode("hex")` removed | CONFIRMED by reading |
| `helper_bitcoin.py:22,28,46,52` | str+bytes concat; `bytes[0] == str` always False | CONFIRMED by reading |
| `pyelliptic/arithmetic.py:56-66` | `decode()` raises TypeError on str input; WIF/base58 callers must pass bytes (all current callers do) | **CONFIRMED** at runtime |
| `pyelliptic/arithmetic.py:156-166` | `bin_to_b58check`/`pubkey_to_address` py2-only (dead code) | CONFIRMED by reading |
| `highlevelcrypto.py:105` | `passphrase + nonce` requires bytes passphrase from GUI/API producers | SUSPECTED (audit producers) |
| `proofofwork.py:364,375` | `create_string_buffer("", 64)` str on Windows self-test | SUSPECTED |
| `openssl.py:279` | `None >= int` TypeError if version detection fails | SUSPECTED (exotic builds) |
| Hashing/HMAC/pack-unpack elsewhere | `hashlib`, `struct`, `hmac` paths are bytes-clean throughout `highlevelcrypto`/`addresses`/`pyelliptic` | **CONFIRMED** by roundtrip tests |

### Top risks / action items (ranked)

1. **[High — availability] Unblock imports first**: `proofofwork`, `helper_bitcoin`, and everything crypto-adjacent that touches `bmconfigparser` fails on py3.14 before crypto even runs (CONFIRMED). Crypto itself is *not* the blocker.
2. **[High — network correctness] Restore integer PoW math**: change `/` → `//` in `proofofwork.getTarget` (`proofofwork.py:318-324`) and `protocol.isProofOfWorkSufficient` (`protocol.py:307-310`); CONFIRMED 19/20 parameter combos currently yield stricter-than-py2 targets, causing sporadic rejection of valid network objects.
3. **[High — future-proofing] The entire EC layer is built on OpenSSL-3.0-deprecated ABI** (`EC_KEY_*`, `ECDH_compute_key`, `ECDSA_sign/verify`, `i2o_ECPublicKey`, `EC_POINT_*_GFp` — see line-by-line table). Works today on 3.5.7 (CONFIRMED end-to-end), breaks entirely on `no-deprecated` builds and whenever OpenSSL 4 removes them. Medium-term: migrate `ecc.py`/`highlevelcrypto` to EVP_PKEY, or to `cryptography`/`coincurve`. Short-term: at minimum switch `ecc.py` to the generic `EC_POINT_get/set_affine_coordinates` (already bound and already used by `eccblind.py`).
4. **[Medium — resource leak] Fix the per-call `EVP_MD_CTX` leak** at `ecc.py:370` and `ecc.py:434` (`EVP_MD_CTX_new(md_ctx)` mistranslation of `EVP_MD_CTX_init`); leaks once per sign and once per verify, and every received object is verified up to twice.
5. **[Medium] Fix the py2-only GPU PoW path** (`proofofwork.py:187`, `openclpow.py:86`) or gate it off under py3; fix `helper_bitcoin.py` bytes handling (network-triggerable `TypeError` via v1 pubkeys, `class_objectProcessor.py:587`).
6. **[Medium — robustness] `pointMult`'s infinite bare-except retry loop** (`highlevelcrypto.py:134-160`) and `verify`'s bare `except: return False` (`highlevelcrypto.py:237`) convert persistent OpenSSL failures into a busy-hang / silent mass signature rejection; bound the retries and narrow the excepts.
7. **[Low — hardening] RIPEMD160 fallback is a silent `None`** (`fallback/__init__.py:23`) when hashlib lacks it and pycryptodome is absent; add a pure-python implementation or a loud startup check. Prune legacy-provider ciphers (`bf-*`, `rc4`) from `cipher_algo` (CONFIRMED non-functional on OpenSSL 3.x) and check `EVP_CipherInit_ex`'s return (`cipher.py:34`).
8. **[Low — crypto agility] Plan the SHA1 signature deprecation** (`highlevelcrypto.py:225-232` still accepts SHA1-ECDSA; `ecc.py:326/397` default to SHA1) and document that `deterministic_keys` (`highlevelcrypto.py:105`) applies no KDF stretching to passphrases. Consider `random.SystemRandom` for TTL fuzz / ack-length jitter (fingerprinting surface only; no CSPRNG violations found for keys/IVs/nonces — CONFIRMED).

---

## Runtime addendum (lead cross-verification, 2026-08-12)

Verified directly against Python 3.14.6 + OpenSSL 3.5.7 while writing the
regression suite (`tests/regression/test_pyelliptic_ecc.py`,
`test_crypto_highlevel.py`):

- **The full Bitmessage crypto path works on secp256k1.** `random_keys`,
  `sign`/`verify` (with tamper + wrong-key rejection), ECIES `encrypt`/`decrypt`,
  `pointMult`, `to_ripe`, `deterministic_keys`, and WIF round-trips all pass at
  runtime. This is now locked by regression tests.

- **Latent trap — pyelliptic's default `sect283r1` curve is unusable here.**
  `pyelliptic.ECC()` with **no arguments** defaults to `curve='sect283r1'`, a
  binary-field (GF2m) curve. On this OpenSSL 3.5.7 build (as on stock
  Fedora/Nobara/Debian OpenSSL 3, which compile **without** binary-curve
  support) `EC_KEY_generate_key` fails and the constructor raises
  `Exception: [OpenSSL] EC_KEY_generate_key FAIL`. Bitmessage itself is
  unaffected because it always passes `curve='secp256k1'` explicitly, but any
  code, test, or future refactor that constructs a bare `ECC()` will crash at
  runtime. **Action:** never rely on the pyelliptic default; consider changing
  the default to `secp256k1` during the port, or removing the GF2m code paths
  entirely (`openssl.py` `EC_POINT_*_GF2m` bindings). Pinned by
  `test_default_binary_curve_unsupported_on_modern_openssl`.

- **RIPEMD160** (`hashlib.new('ripemd160')`) works on this machine because the
  OpenSSL legacy provider is available; the pycryptodome fallback
  (`fallback/__init__.py`) is dormant here. On a `no-legacy` OpenSSL build it
  becomes mandatory — see the dependencies doc and the security doc (S7).
