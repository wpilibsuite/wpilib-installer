"""Small shared primitives. All subprocesses use argument arrays."""
from __future__ import annotations

import base64
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import tempfile
from urllib.parse import urlparse, quote
from urllib.request import HTTPRedirectHandler, build_opener

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.mldsa import MLDSA87PrivateKey, MLDSA87PublicKey

from .key_storage import write_private_key

ARCHIVE_CONTEXT = b"wpilib-archive-v3"

TARGETS = tuple(f"{os}-{arch}" for os in ("windows", "macos", "linux") for arch in ("x64", "arm64"))


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()


def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".pending-")
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(canonical(value) + b"\n")
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def safe_path(value):
    # Avoid Windows drive/ADS names and ambiguous URL escaping on every host.
    if not isinstance(value, str) or not value or any(c in value for c in "\\:%?#\x00"):
        raise ValueError(f"Unsafe relative path: {value!r}")
    p = PurePosixPath(value)
    if p.is_absolute() or any(x in ("", ".", "..") for x in value.split("/")):
        raise ValueError(f"Unsafe relative path: {value!r}")
    return p


def valid_manager_version(value):
    # Manager versions are display identities. Feed ordering uses the signed sequence.
    return (
        isinstance(value, str)
        and len(value) <= 120
        and re.fullmatch(
            r"(?:[0-9]+\.[0-9]+\.[0-9]+|[0-9]{4}\.[0-9]+-[0-9]+\.[0-9]+)(?:-[A-Za-z0-9.-]+)?", value
        ) is not None
    )


def version(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]+(?:\.[0-9]+){0,3}", value):
        raise ValueError(f"Expected numeric IFW version, got {value!r}")
    parts = tuple(map(int, value.split(".")))
    if any(part > 2147483647 for part in parts):
        raise ValueError("Package version part exceeds supported integer range")
    return parts + (0,) * (4 - len(parts))


def keygen(path, *, root=False, yubikey_identity=None):
    path = Path(path)
    if path.exists():
        raise ValueError(f"Refusing to overwrite key {path}")
    if yubikey_identity is not None and not root:
        raise ValueError("YubiKey storage is only available for offline root keys")
    if root:
        from .root_signing import generate_private_pem
        pem, public = generate_private_pem()
    else:
        key = MLDSA87PrivateKey.generate()
        pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                serialization.NoEncryption())
        public = base64.b64encode(key.public_key().public_bytes_raw()).decode()
    write_private_key(path, pem, yubikey_identity=yubikey_identity)
    return public


def sign(value, key_path):
    key = serialization.load_pem_private_key(Path(key_path).read_bytes(), password=None)
    if not isinstance(key, MLDSA87PrivateKey):
        raise ValueError("Archival signing requires an ML-DSA-87 key")
    return {"signed": value, "signature": base64.b64encode(key.sign(canonical(value), ARCHIVE_CONTEXT)).decode()}


def public_key_from_private(key_path):
    key = serialization.load_pem_private_key(Path(key_path).read_bytes(), password=None)
    if not isinstance(key, MLDSA87PrivateKey):
        raise ValueError("Archival signing requires an ML-DSA-87 key")
    return base64.b64encode(key.public_key().public_bytes_raw()).decode()


def verify(envelope, public_key):
    try:
        if set(envelope) != {"signed", "signature"}:
            raise ValueError("Invalid envelope")
        key = MLDSA87PublicKey.from_public_bytes(base64.b64decode(public_key, validate=True))
        key.verify(base64.b64decode(envelope["signature"], validate=True), canonical(envelope["signed"]), ARCHIVE_CONTEXT)
    except Exception as exc:
        raise ValueError("Invalid manifest signature") from exc
    return envelope["signed"]


def check_url(url):
    parsed = urlparse(url)
    if parsed.scheme == "https" and parsed.hostname and not parsed.username:
        return
    if parsed.scheme == "http" and parsed.hostname in ("127.0.0.1", "localhost", "::1"):
        return
    if parsed.scheme == "file" and not parsed.netloc:
        return
    raise ValueError(f"Only HTTPS, local file URLs, and loopback HTTP are allowed: {url}")


def resource_url(base, path):
    safe_path(path)
    url = base.rstrip("/") + "/" + quote(path, safe="/")
    check_url(url)
    return url


class CheckedRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        check_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def urlopen(url, timeout):
    opener = build_opener(CheckedRedirect())
    # Public release CDNs may reject urllib's generic Python user agent. Identify
    # this tooling explicitly; redirects and content verification stay unchanged.
    opener.addheaders = [("User-Agent", "WPILibInstaller-Publisher/0.1 (+https://github.com/PeterJohnson/wpilib-installer)")]
    return opener.open(url, timeout=timeout)


def read_json_url(url):
    check_url(url)
    with urlopen(url, timeout=30) as response:
        check_url(response.geturl())
        data = response.read(8 * 1024 * 1024 + 1)
    if len(data) > 8 * 1024 * 1024:
        raise ValueError("Metadata exceeds 8 MiB limit")
    return json.loads(data)


def cached_file(base, relative, record, cache, *, url=None, opener=None):
    expected, size = record["sha256"], record["size"]
    if not re.fullmatch(r"[0-9a-f]{64}", expected) or not isinstance(size, int) or size < 0:
        raise ValueError("Invalid file digest or size")
    cache = Path(cache)
    cache.mkdir(parents=True, exist_ok=True)
    dest = cache / expected
    if dest.exists():
        if dest.stat().st_size == size and digest(dest) == expected:
            return dest
        dest.unlink()
    url = resource_url(base, relative) if url is None else url
    check_url(url)
    fd, tmp = tempfile.mkstemp(dir=cache, prefix=".fetch-")
    try:
        with os.fdopen(fd, "wb") as out, (opener or urlopen)(url, timeout=60) as response:
            check_url(response.geturl())
            hasher, length = hashlib.sha256(), 0
            while chunk := response.read(min(1024 * 1024, size - length + 1)):
                length += len(chunk)
                if length > size:
                    raise ValueError(f"Length mismatch: {relative}; expected {size} bytes, received at least {length}")
                hasher.update(chunk)
                out.write(chunk)
        if length != size or hasher.hexdigest() != expected:
            raise ValueError(f"Hash/length mismatch: {relative}; expected {size} bytes / {expected}, "
                             f"received {length} bytes / {hasher.hexdigest()}")
        os.replace(tmp, dest)
    finally:
        Path(tmp).unlink(missing_ok=True)
    return dest


def run(args, **kwargs):
    env = dict(os.environ)
    env.setdefault("QT_QPA_PLATFORM", "offscreen")
    result = subprocess.run(list(map(str, args)), env=env, text=True, capture_output=True, **kwargs)
    if result.returncode:
        raise RuntimeError(f"Command failed ({result.returncode}): {args}\n{result.stdout}\n{result.stderr}")
    return result.stdout
