# Package trust algorithms

The algorithm definitions are [NIST FIPS 205](https://csrc.nist.gov/pubs/fips/205/final)
and [NIST FIPS 204](https://csrc.nist.gov/pubs/fips/204/final). The online TUF
framing follows [TAP 21 v1](https://github.com/theupdateframework/taps/blob/master/tap21.md).

| Authority | Algorithm | Wire format |
| --- | --- | --- |
| Offline TUF roots | SLH-DSA-SHA2-256s (FIPS 205) | `keytype: slh-dsa`, `scheme: wpilib-slh-dsa-sha2-256s/1`, SPKI public PEM, hex signature |
| Online TUF targets, snapshot, timestamp | ML-DSA-87 (FIPS 204) | `keytype: ml-dsa`, `scheme: ml-dsa-87/1`, SPKI public PEM, hex signature; TAP 21 v1 framing |
| Archival publisher and registry records, bundle manifests and publication plans | ML-DSA-87 | Base64 raw 2,592-byte public key, base64 4,627-byte signature; archival policy `wpilib-archive-v3` |

Each authority and role retains an independent key. Provisioning selects the
algorithms listed above. Production configuration validation
rejects other root/online role algorithms. The generic TUF engine retains its
existing algorithms for authenticated trust transitions and synthetic stress
tests; that does not change the generated production policy.

SLH-DSA-SHA2-256s and ML-DSA-87 both target NIST category 5. The `s` root variant
favors smaller signatures over fast signing: its raw public key is 64 bytes and
its signature is 29,792 bytes. Root operations are infrequent. No signing
algorithm change alters artifact hashes: SHA-256 remains the content-integrity
hash, so this is not a claim that every part of the system has category-5
security. HTTPS still provides ordinary platform/server-negotiated TLS. Package
payloads are not encrypted. Apple code signing/notarization is separate;
Windows Authenticode remains deferred.

## Exact signed bytes

The root scheme is a **WPILib extension**, not an assigned TUF scheme. It signs
canonical TUF JSON directly with pure FIPS 205 SLH-DSA and the ASCII context
`wpilib-tuf-root-v1`. It does not use the draft/bare SPHINCS+ API or HashSLH-DSA.
Keys use the standard SLH-DSA-SHA2-256s OID `2.16.840.1.101.3.4.3.24`.

Online metadata uses securesystemslib's TAP 21 v1 scheme: pure ML-DSA-87 with an
empty context signs `b"tuf\x01" + SHA512(canonical TUF JSON)`. This is distinct
from HashML-DSA. TAP 21 integration remains an evolving TUF ecosystem interface.

Archival envelopes retain the two fields `signed` and `signature`. Pure ML-DSA-87
signs this project's canonical ASCII JSON with context `wpilib-archive-v3`.
Unknown contexts, wrong parameter sets, invalid key lengths, altered metadata and
insufficient root thresholds fail verification. Private keys use PKCS#8 PEM.
[Optional YubiKey storage](yubikey-roots.md) encrypts offline root PEMs with
age. This protection has its own cryptographic properties and leaves the
signatures and public formats unchanged. Online keys are seed-form ML-DSA
PKCS#8, kept in the existing Actions secret names. Root files never go to release CI.

Signatures are randomized. Sign each publication generation once and replicate
its exact frozen bytes to R2 and Artifactory. Recovery uploads those same bytes,
without re-signing. Bundle reassembly in the same destination verifies and reuses
the existing manifest signature only for identical content, then compares the
entire rebuilt ZIP. Preserve accepted ZIPs and publication plans across jobs;
independent fresh assemblies are not byte-for-byte reproducible.

## Implementations and acceptance

Python uses cryptography/OpenSSL for ML-DSA, securesystemslib 1.6.0 for TAP 21,
and the pinned `SLH-DSA==0.2.5` library for root cryptography. The root adapter uses
securesystemslib's supported Key/Signer extension interface. The SLH-DSA Python
dependency is LGPL-3.0-or-later build/publication tooling; it is not shipped in
the manager. Its pure FIPS 205 API is tested against OpenSSL where 3.5+ is present.

The manager uses BouncyCastle.Cryptography 2.7.0 for both algorithms. Tuf 1.1.1
is [vendored with one recorded verifier patch](../client/vendor/tuf/README.md)
because the NuGet package has no SLH-DSA verifier hook. Threshold, expiry,
rollback, rotation and cache processing remain the upstream TUF implementation.
The manager includes the TUF license and source/patch provenance. These are
implementations of the standards, not a claim of FIPS module certification.

`tests.test_post_quantum` covers framing, malformed signatures, thresholds,
rotation, algorithm policy and source integrity. `tools/check_post_quantum.py`
uses Python-generated signatures with the real .NET historical and online
verifiers; the native client CI matrix publishes a small NativeAOT probe and
runs this check on every selected platform. It needs no production keys or SDK.
Long-history stress fixtures use ML-DSA roots to test thousands of transitions
without thousands of slow SLH signatures; dedicated tests use SLH roots,
including both old and new threshold verification during rotation.

## Key provisioning

Generate persistent production trust with the [provisioning tooling](production-setup.md).
Keep root keys offline and configure the online signing keys in the documented
GitHub Actions secrets. Build managers and offline bundles from matching reviewed
public trust.
