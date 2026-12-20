"""Private key file I/O and optional YubiKey protection for offline roots."""

from hmac import compare_digest
import os
from pathlib import Path
import re
import subprocess


def yubikey_stub(path):
    # age also accepts software keys and lists of recipients. A handoff
    # must target only the selected YubiKey slot.
    entries = [
        line for line in Path(path).read_bytes().splitlines() if line and not line.startswith(b"#")
    ]
    if len(entries) != 1 or not re.fullmatch(rb"AGE-PLUGIN-YUBIKEY-1[A-Z02-9]+", entries[0]):
        raise ValueError("Expected a single age-plugin-yubikey identity per file")
    return entries[0]


def _age(mode, data, identities):
    if not identities:
        raise ValueError("Encrypted roots require --yubikey-identity")
    command = ["age", "--" + mode]
    for identity in identities:
        path = Path(identity).resolve(strict=True)
        yubikey_stub(path)
        command.extend(["--identity", str(path)])
    # Keep PIN/touch prompts available on the terminal. Never trace the plugin
    # protocol, which carries PINs and file keys, or log captured stdout.
    env = os.environ.copy()
    env.pop("AGEDEBUG", None)
    try:
        result = subprocess.run(command, input=data, stdout=subprocess.PIPE, env=env)
    except FileNotFoundError:
        raise ValueError("Install age and age-plugin-yubikey for encrypted roots") from None
    if result.returncode:
        raise ValueError(f"Could not {mode} root key with age and age-plugin-yubikey")
    return result.stdout


def read_root_pem(path, identities):
    path = Path(path)
    data = path.read_bytes()
    if path.suffix == ".age":
        return _age("decrypt", data, identities)
    if identities:
        raise ValueError("Expected an encrypted .age root key")
    return data


def write_private_key(path, data, *, yubikey_identity=None, verify=False):
    path = Path(path)
    if (path.suffix == ".age") != (yubikey_identity is not None):
        raise ValueError("Use a .age path and a YubiKey identity together for encrypted roots")
    if yubikey_identity is not None:
        ciphertext = _age("encrypt", data, [yubikey_identity])
        if not ciphertext.startswith(b"age-encryption.org/v1\n"):
            raise ValueError("Expected an age-encrypted root key")
        if verify and not compare_digest(_age("decrypt", ciphertext, [yubikey_identity]), data):
            raise ValueError("Recipient could not recover the same root key")
        data = ciphertext
    path.parent.mkdir(parents=True, exist_ok=True)
    # Set permissions at creation, including before any private bytes are written.
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as stream:
        stream.write(data)
    path.chmod(0o600)
    if yubikey_identity is not None and path.read_bytes() != data:
        raise ValueError("Stored root key differs from the age encryption output")
