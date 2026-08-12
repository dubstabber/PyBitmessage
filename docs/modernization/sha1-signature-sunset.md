# SHA-1 Signature Sunset Plan

> Status: **proposal**, not a change. Written 2026-08-12 as Phase 4 item 4.7.
> Nothing in this document has been implemented; it exists so the decision is
> made deliberately and, where it affects the network, in coordination with
> other implementations rather than unilaterally.

## What the code does today

Bitmessage object signatures are ECDSA over secp256k1. The digest is
selectable:

| Direction | Code | Behavior |
|---|---|---|
| Signing | `class_singleWorker.py:52-53`, `highlevelcrypto.sign()` | Uses the `digestalg` setting, **default `sha256`**. Every object this client signs (pubkey, msg, broadcast, onionpeer) uses SHA-256. |
| Verifying | `highlevelcrypto.verify()` (`highlevelcrypto.py:236-260`) | With no explicit algorithm it tries **SHA-1 first**, and only if that fails retries with SHA-256. Callers: `protocol.py:556`, `class_objectProcessor.py:378, 574, 926`. |

So this client is already SHA-256 for everything it *produces*. The remaining
SHA-1 surface is purely *acceptance* of what other nodes produce, and it is
deliberate: the network still carries objects (notably long-lived pubkeys)
signed by clients from before the SHA-256 migration, and refusing them would
make those identities unreachable.

`_choose_digest_alg` (`highlevelcrypto.py:218-226`) maps `"sha1"` to
`OpenSSL.digest_ecdsa_sha1` — a binding that exists precisely to keep the
legacy path working — and its own comment already says "this will eventually
be deprecated".

## Why it is not simply removed

1. **Consensus, not local policy.** Signature acceptance is part of what makes
   two nodes agree that an object is valid. A client that unilaterally rejects
   SHA-1 signatures silently partitions itself from peers that still relay and
   accept them, and it will drop pubkeys that other clients consider valid —
   the user sees "cannot send to that address" with no explanation.
2. **The risk is not the usual SHA-1 risk.** The practical attacks on SHA-1
   are *collision* attacks (SHAttered, 2017; chosen-prefix, 2020). Forging a
   signature on a specific existing object needs a *second-preimage*, which is
   not within reach. The realistic exposure is an attacker who controls the
   message being signed on both sides of a collision pair — for Bitmessage
   objects, whose contents are largely attacker-chosen, this is worth closing,
   but it is not an emergency.
3. **The cost of getting it wrong is asymmetric.** Accepting a legacy signature
   costs little; rejecting a legitimate one costs a user their correspondent.

## Proposed sunset

**Stage 1 — measure (do this first, it is cheap).** Add a counter/log line for
every signature that verifies under SHA-1 but *not* SHA-256, tagged by object
type. Run it on a well-connected node for a few weeks. Until we know whether
this is 0.001% or 5% of traffic, every later step is guesswork. This is a
local, no-risk change.

**Stage 2 — narrow the window.** Restrict SHA-1 acceptance to the object types
that actually need it (in practice `pubkey` objects predating the migration,
per stage 1 data), and reject it everywhere else. Publish the measurement.

**Stage 3 — announce.** Coordinate with the other implementations and the
protocol documentation on a date after which SHA-1 signatures are rejected
outright. This is the step that cannot be taken alone.

**Stage 4 — remove.** Drop the SHA-1 branch from `verify()`, keep
`_choose_digest_alg` rejecting anything but SHA-256, and delete the
`digest_ecdsa_sha1` binding from `pyelliptic/openssl.py`.

## What to do now, regardless

- Keep the current behavior. It is correct for a client whose job is to stay
  on the network.
- Do **not** expose `digestalg` as a user-facing setting to select `sha1` for
  signing. It is read from config today; nothing in the UI sets it, and it
  should stay that way.
- The regression suite already pins both directions (see
  `tests/regression/test_crypto_golden_vectors.py` and the ECDSA cases in
  `test_crypto_highlevel.py`), so a change here will be visible.
