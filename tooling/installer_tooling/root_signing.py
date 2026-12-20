"""SLH-DSA root adapter for securesystemslib's public Key/Signer extension API.

This is a WPILib TUF scheme, not an assigned TUF TAP scheme. It uses FIPS 205
pure SLH-DSA-SHA2-256s with a fixed context, SPKI public PEM and PKCS#8 private
PEM. Cryptographic operations belong to the pinned SLH-DSA library.
"""

import base64
from pathlib import Path

from securesystemslib.exceptions import UnverifiedSignatureError
from securesystemslib.signer import KEY_FOR_TYPE_AND_SCHEME, Signature, Signer, SSlibKey
from securesystemslib.signer._key import compute_default_keyid
from slhdsa import KeyPair, PublicKey, SecretKey, sha2_256s
from slhdsa.asn import BitString, OctetString
from slhdsa.slhdsa import AlgorithmIdentifier, PrivateKeyInfo, PublicKeyInfo

from .key_storage import read_root_pem, write_private_key, yubikey_stub

KEY_TYPE = "slh-dsa"
SCHEME = "wpilib-slh-dsa-sha2-256s/1"
CONTEXT = b"wpilib-tuf-root-v1"
SIGNATURE_SIZE = 29792


def pem(label, der):
    body = base64.b64encode(der).decode("ascii")
    return (
        f"-----BEGIN {label}-----\n"
        + "\n".join(body[i : i + 64] for i in range(0, len(body), 64))
        + f"\n-----END {label}-----\n"
    ).encode("ascii")


def der(label, value):
    lines = value.splitlines()
    if (
        len(lines) < 3
        or lines[0] != f"-----BEGIN {label}-----"
        or lines[-1] != f"-----END {label}-----"
    ):
        raise ValueError("Invalid root key PEM")
    return base64.b64decode("".join(lines[1:-1]), validate=True)


def public_pem(key):
    return pem(
        "PUBLIC KEY",
        PublicKeyInfo(
            algorithm=AlgorithmIdentifier(oid=sha2_256s.objectid),
            public_key=BitString(key.digest()),
        ).dumps(),
    ).decode("ascii")


def generate_private_pem():
    key = KeyPair.gen(sha2_256s)
    private = PrivateKeyInfo(
        version=0,
        algorithm=AlgorithmIdentifier(oid=sha2_256s.objectid),
        private_key=OctetString(key.sec.digest()),
    )
    return pem("PRIVATE KEY", private.dumps()), public_pem(key.pub)


def _parse_private(pem):
    raw = der("PRIVATE KEY", pem.decode("ascii"))
    value = PrivateKeyInfo.loads(raw)
    if (
        value.version != 0
        or value.algorithm.oid != sha2_256s.objectid
        or value.dumps() != raw
    ):
        raise ValueError("Expected SLH-DSA-SHA2-256s PKCS#8 root key")
    return SecretKey.from_digest(bytes(value.private_key), sha2_256s)


def load_private(path, *, yubikey_identities=()):
    return _parse_private(read_root_pem(path, yubikey_identities))


class RootKey(SSlibKey):
    def verify_signature(self, signature, data):
        try:
            if (
                self.keytype != KEY_TYPE
                or self.scheme != SCHEME
                or signature.keyid != self.keyid
            ):
                raise ValueError("Root signature scheme/key mismatch")
            raw = der("PUBLIC KEY", self.keyval["public"])
            value = PublicKeyInfo.loads(raw)
            if value.algorithm.oid != sha2_256s.objectid or value.dumps() != raw:
                raise ValueError("Expected SLH-DSA-SHA2-256s public key")
            key = PublicKey.from_digest(bytes(value.public_key), sha2_256s)
            sig = bytes.fromhex(signature.signature)
            if len(sig) != SIGNATURE_SIZE or not key.verify_pure(
                data, sig, ctx=CONTEXT
            ):
                raise ValueError("Invalid root signature")
        except Exception as exc:
            raise UnverifiedSignatureError("Invalid SLH-DSA root signature") from exc


def _root_key(private):
    value = {"public": public_pem(private.pubkey)}
    return RootKey(compute_default_keyid(KEY_TYPE, SCHEME, value), KEY_TYPE, SCHEME, value)


def copy_root(source, output, *, source_identity=None, recipient_identity, expected_keyid=None):
    """Rewrap one offline root and verify recipient access before saving it."""
    source, output = Path(source), Path(output)
    if output.exists() or output.suffix != ".age":
        raise ValueError("Root copy requires a new .age output file")
    if (source.suffix == ".age") != (source_identity is not None):
        raise ValueError("An encrypted .age source requires --source-identity. Omit it for plaintext PEM.")
    if source_identity is not None and yubikey_stub(source_identity) == yubikey_stub(recipient_identity):
        raise ValueError("Choose different sender and recipient YubiKey identities")
    pem = read_root_pem(source, [source_identity] if source_identity is not None else [])
    key = _root_key(_parse_private(pem))
    if expected_keyid is not None and key.keyid != expected_keyid:
        raise ValueError("Source does not match the expected TUF root key ID")
    write_private_key(output, pem, yubikey_identity=recipient_identity, verify=True)
    return key.keyid


class RootSigner(Signer):
    def __init__(self, path, *, yubikey_identities=()):
        self._private = (
            path if isinstance(path, SecretKey)
            else load_private(path, yubikey_identities=yubikey_identities)
        )
        self._public = _root_key(self._private)

    @property
    def public_key(self):
        return self._public

    def sign(self, payload):
        signature = self._private.sign_pure(payload, randomize=True, ctx=CONTEXT)
        return Signature(self.public_key.keyid, signature.hex())

    @classmethod
    def from_priv_key_uri(cls, priv_key_uri, public_key, secrets_handler=None):
        raise ValueError("Root keys must be loaded from explicit offline paths")


class RootKeyBatch:
    """Generate initial signers, checking recovery once per identity in this run."""

    def __init__(self):
        # Only public device references survive between authorities.
        self._verified = {}

    def generate(self, directory, name, identity=None):
        path = Path(directory) / (name + (".pem.age" if identity is not None else ".pem"))
        if path.exists():
            raise ValueError(f"Refusing to overwrite key {path}")
        verify = False
        if identity is not None:
            identity = Path(identity)
            stub = yubikey_stub(identity)
            if identity in self._verified and self._verified[identity] != stub:
                raise ValueError("YubiKey identity changed during root generation")
            verify = stub not in self._verified.values()

        pem, _ = generate_private_pem()
        write_private_key(path, pem, yubikey_identity=identity, verify=verify)
        if identity is not None:
            self._verified[identity] = stub
        return RootSigner(_parse_private(pem))


KEY_FOR_TYPE_AND_SCHEME[(KEY_TYPE, SCHEME)] = RootKey


def require_production_algorithms(trust):
    """Provisioning/release policy; the generic TUF engine also supports rotations."""
    root = trust['root']['signed']
    for role, definition in root['roles'].items():
        expected = (KEY_TYPE, SCHEME) if role == 'root' else ('ml-dsa', 'ml-dsa-87/1')
        for keyid in definition['keyids']:
            key = root['keys'][keyid]
            if (key['keytype'], key['scheme']) != expected:
                raise ValueError(
                    'Production trust requires SLH-DSA roots and ML-DSA-87 online keys'
                )
