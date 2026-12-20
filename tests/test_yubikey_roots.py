import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from installer_tooling.common import atomic_json, keygen
from installer_tooling.root_signing import RootKeyBatch, RootSigner, copy_root
from installer_tooling.tuf_repository import ROLES, next_root, validate_trust
from tools import tuf_admin


def identity(directory, name):
    path = directory / f"{name} identity.txt"
    path.write_text(f"# Test device\nAGE-PLUGIN-YUBIKEY-1{name}\n")
    return path


class FakeAge:
    """Stand in for the external process. Keep all disposable PEMs in memory."""

    def __init__(self):
        self.keys = {}
        self.decryptions = []

    def __call__(self, command, *, input, stdout, env):
        assert command[0] == "age" and stdout == subprocess.PIPE
        assert "AGEDEBUG" not in env
        assert command[2::2] == ["--identity"] * len(command[3::2])
        identities = [Path(arg) for arg in command[3::2]]
        if command[1] == "--encrypt":
            assert len(identities) == 1 and input.startswith(b"-----BEGIN PRIVATE KEY-----")
            ciphertext = b"age-encryption.org/v1\n" + os.urandom(32)
            self.keys[ciphertext] = (identities[0], input)
            return subprocess.CompletedProcess(command, 0, ciphertext)
        assert command[1] == "--decrypt"
        self.decryptions.append(input)
        if input not in self.keys or self.keys[input][0] not in identities:
            return subprocess.CompletedProcess(command, 1, b"sensitive partial output")
        return subprocess.CompletedProcess(command, 0, self.keys[input][1])


class YubiKeyRootTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.work = Path(temporary.name).resolve()
        self.sender = identity(self.work, "SENDER")
        self.recipient = identity(self.work, "RECIPIENT")
        self.output = self.work / "recipient.pem.age"
        self.age = FakeAge()
        self.enterContext(patch.dict(os.environ, AGEDEBUG="plugin"))
        self.enterContext(patch("installer_tooling.key_storage.subprocess.run", self.age))

    def admin(self, *args):
        with (
            patch("sys.argv", ["tuf_admin.py", *map(str, args)]),
            patch("sys.stdout", io.StringIO()) as out,
        ):
            tuf_admin.main()
            return out.getvalue()

    def test_threshold_init_handoff_and_rotation(self):
        devices = [self.sender, identity(self.work, "SECOND"), identity(self.work, "THIRD")]
        home = self.work / "trust"
        self.admin(
            "init",
            "--repository-id",
            "example",
            "--url",
            "https://example.org/tuf",
            "--output",
            home,
            *[arg for device in devices for arg in ("--yubikey-identity", device)],
        )
        root = validate_trust(json.loads((home / "trust.json").read_text()))
        self.assertEqual(root.signed.roles["root"].threshold, 2)
        keys = home / "keys"
        sources = sorted(keys.glob("root-*.pem.age"))
        self.assertEqual([self.age.keys[p.read_bytes()][0] for p in sources], devices)
        self.assertEqual(len(self.age.decryptions), 3)
        self.assertEqual({p.name for p in keys.glob("*.pem")}, {f"{r}-1.pem" for r in ROLES})

        source = sources[0]
        original = source.read_bytes()
        keyid = RootSigner(source, yubikey_identities=[self.sender]).public_key.keyid
        self.assertIn(keyid, root.signed.roles["root"].keyids)
        message = self.admin(
            "copy-root",
            "--source",
            source,
            "--source-identity",
            self.sender,
            "--recipient-identity",
            self.recipient,
            "--output",
            self.output,
            "--expected-keyid",
            keyid,
        )
        self.assertEqual(message, f"Verified root key ID {keyid}\n")
        self.assertEqual(
            self.admin("key-id", "--source", self.output, "--yubikey-identity", self.recipient),
            keyid + "\n",
        )
        self.assertEqual(source.read_bytes(), original)
        self.assertNotEqual(self.output.read_bytes(), original)
        if os.name != "nt":
            self.assertEqual(self.output.stat().st_mode & 0o777, 0o600)
        with self.assertRaisesRegex(ValueError, "decrypt"):
            RootSigner(self.output, yubikey_identities=[self.sender])

        rotation = {role: [str(keys / f"{role}-1.pem")] for role in ROLES}
        rotation.update(
            root=[str(p) for p in sources[1:]], old_root=[str(self.output), str(sources[1])]
        )
        atomic_json(home / "keys.json", rotation)
        self.age.decryptions.clear()
        rotated = home / "2.root.json"
        self.admin(
            "rotate",
            "--previous",
            home / "1.root.json",
            "--keys",
            home / "keys.json",
            "--output",
            rotated,
            "--yubikey-identity",
            self.recipient,
            "--yubikey-identity",
            devices[1],
            "--yubikey-identity",
            devices[2],
        )
        replacement = next_root(root, rotated.read_bytes())
        self.assertIn(keyid, replacement.signatures)
        self.assertNotIn(keyid, replacement.signed.roles["root"].keyids)
        self.assertEqual(len(self.age.decryptions), 3)

    def test_migration_keeps_original_and_checks_identity_before_handoff(self):
        source = self.work / "root.pem"
        keygen(source, root=True)
        keyid = RootSigner(source).public_key.keyid
        with self.assertRaisesRegex(ValueError, "expected TUF"):
            copy_root(
                source, self.output, recipient_identity=self.recipient, expected_keyid="wrong"
            )
        self.assertFalse(self.age.keys)
        self.assertFalse(self.output.exists())
        self.assertEqual(copy_root(source, self.output, recipient_identity=self.recipient), keyid)
        self.assertEqual(self.age.keys[self.output.read_bytes()][1], source.read_bytes())
        with self.assertRaisesRegex(ValueError, "new .age"):
            copy_root(source, self.output, recipient_identity=self.recipient)

    def test_generation_checks_recovery_once_per_identity_and_per_run(self):
        batch = RootKeyBatch()
        first = batch.generate(self.work, "first", self.sender)
        second = batch.generate(self.work, "second", self.sender)
        self.assertNotEqual(first.public_key.keyid, second.public_key.keyid)
        self.assertEqual(len(self.age.keys), 2)
        self.assertEqual(len(self.age.decryptions), 1)
        RootKeyBatch().generate(self.work, "third", self.sender)
        self.assertEqual(len(self.age.decryptions), 2)
        self.sender.write_bytes(self.recipient.read_bytes())
        with self.assertRaisesRegex(ValueError, "identity changed"):
            batch.generate(self.work, "fourth", self.sender)
        self.assertFalse((self.work / "fourth.pem.age").exists())

    def test_failed_first_unlock_stops_generation(self):
        def reject_unlock(command, **kwargs):
            if command[1] == "--decrypt":
                return subprocess.CompletedProcess(command, 1, b"")
            return self.age(command, **kwargs)

        home = self.work / "failed"
        with patch("installer_tooling.key_storage.subprocess.run", reject_unlock):
            with self.assertRaisesRegex(ValueError, "decrypt"):
                self.admin("init", "--repository-id", "example", "--url", "https://example.org/tuf",
                           "--output", home, "--yubikey-identity", self.sender)
        self.assertEqual(len(self.age.keys), 1)
        self.assertFalse(home.exists())

    def test_wrong_device_tampering_and_unverified_copies_fail_closed(self):
        source = self.work / "root.pem.age"
        keyid = self.admin("generate-root", "--output", source, "--yubikey-identity", self.sender)
        self.assertEqual(
            keyid, self.admin("key-id", "--source", source, "--yubikey-identity", self.sender)
        )
        with self.assertRaisesRegex(ValueError, "--yubikey-identity"):
            RootSigner(source)
        with self.assertRaisesRegex(ValueError, "different"):
            copy_root(
                source, self.output, source_identity=self.sender, recipient_identity=self.sender
            )
        with self.assertRaisesRegex(ValueError, "decrypt") as error:
            RootSigner(source, yubikey_identities=[self.recipient])
        self.assertNotIn("sensitive", str(error.exception))

        def wrong_result(command, **kwargs):
            result = self.age(command, **kwargs)
            if command[1] == "--decrypt" and command[-1] == str(self.recipient):
                result.stdout = b"different key"
            return result

        with patch("installer_tooling.key_storage.subprocess.run", wrong_result):
            with self.assertRaisesRegex(ValueError, "same root"):
                copy_root(
                    source,
                    self.output,
                    source_identity=self.sender,
                    recipient_identity=self.recipient,
                )
        source.write_bytes(source.read_bytes()[:-1])
        with self.assertRaisesRegex(ValueError, "decrypt"):
            copy_root(
                source, self.output, source_identity=self.sender, recipient_identity=self.recipient
            )
        self.assertFalse(self.output.exists())

    def test_no_plaintext_fallback_or_child_key_encryption(self):
        plain = self.work / "root.pem"
        keygen(plain, root=True)
        with self.assertRaisesRegex(ValueError, "encrypted .age"):
            self.admin("key-id", "--source", plain, "--yubikey-identity", self.sender)
        with self.assertRaisesRegex(ValueError, "YubiKey identity"):
            keygen(self.output, root=True)
        with self.assertRaisesRegex(ValueError, "only available"):
            keygen(self.output, yubikey_identity=self.sender)
        for value in (
            b"AGE-SECRET-KEY-1SOFTWARE",
            self.sender.read_bytes() + self.recipient.read_bytes(),
        ):
            bad = self.work / "bad.txt"
            bad.write_bytes(value)
            with self.assertRaisesRegex(ValueError, "single"):
                keygen(self.output, root=True, yubikey_identity=bad)
        with patch("installer_tooling.key_storage.subprocess.run", side_effect=FileNotFoundError):
            with self.assertRaisesRegex(ValueError, "Install age"):
                keygen(self.output, root=True, yubikey_identity=self.sender)
        for code in (0, 1):
            with patch(
                "installer_tooling.key_storage.subprocess.run",
                return_value=subprocess.CompletedProcess([], code, b"-----BEGIN PRIVATE KEY-----"),
            ):
                with self.assertRaises(ValueError):
                    keygen(self.output, root=True, yubikey_identity=self.sender)
        self.assertFalse(self.output.exists())
