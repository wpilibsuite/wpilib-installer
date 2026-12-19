"""Resolve exact Maven URLs at build time. The publishing repository is trusted."""

import hashlib
import json
import os
import re
from pathlib import Path
import tempfile
from urllib.request import urlopen

from .common import atomic_json, safe_path
from .sdk_packages import verified_archive

REPOSITORIES = (
    'https://frcmaven.wpi.edu/artifactory/api/download/release/',
    'https://repo.maven.apache.org/maven2/',
    'https://plugins.gradle.org/m2/',
)
MAX_BYTES = 1024**3


def validate(source):
    url = source['url']
    for base in REPOSITORIES:
        if url.startswith(base):
            path = str(safe_path(url[len(base) :]))
            break
    else:
        raise ValueError('Unknown Maven repository')
    segments = path.split('/')
    if (
        len(segments) < 4
        or path.endswith('maven-metadata.xml')
        or segments[-2].upper() in ('LATEST', 'RELEASE')
        or segments[-2].upper().endswith('-SNAPSHOT')
        or not re.fullmatch(r'[A-Za-z0-9_./-]+', path)
        or not re.fullmatch(
            re.escape(segments[-3] + '-' + segments[-2])
            + r'(?:-[\w.-]+)?\.[a-zA-Z0-9]+',
            segments[-1],
        )
        or 'sha256' in source
        or 'size' in source
    ):
        raise ValueError('Expected an exact Maven release URL: ' + url)


def resolve(source, cache, *, offline):
    """Always fetch online. Offline, recheck a previous download by its receipt."""
    validate(source)
    url = source['url']
    cache = Path(cache)
    receipt = cache / 'maven' / (hashlib.sha256(url.encode()).hexdigest() + '.json')
    if offline:
        value = json.loads(receipt.read_bytes())
        if (
            value['url'] != url
            or not re.fullmatch('[0-9a-f]{64}', value['sha256'])
            or not 0 < value['size'] <= MAX_BYTES
        ):
            raise ValueError('Invalid Maven cache receipt')
        verified_archive(value, cache, offline=True)
        return value
    cache.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=cache) as tmp:
        artifact = Path(tmp) / 'download'
        sha, size = hashlib.sha256(), 0
        with urlopen(url, timeout=60) as response, artifact.open('xb') as output:
            if not response.geturl().startswith('https://'):
                raise ValueError('Maven download redirected away from HTTPS')
            while chunk := response.read(1024 * 1024):
                size += len(chunk)
                if size > MAX_BYTES:
                    raise ValueError('Maven artifact too large')
                sha.update(chunk)
                output.write(chunk)
            length = response.headers.get('Content-Length')
            if not size or (length is not None and size != int(length)):
                raise ValueError('Incomplete Maven download')
        result = dict(url=url, sha256=sha.hexdigest(), size=size)
        os.replace(artifact, cache / result['sha256'])
        atomic_json(receipt, result)
        return result
