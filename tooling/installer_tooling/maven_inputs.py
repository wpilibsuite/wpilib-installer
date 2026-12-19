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

WPILIB = 'https://frcmaven.wpi.edu/artifactory/api/download/release/'
EXTERNAL = {
    'central': 'https://repo.maven.apache.org/maven2/',
    'plugins': 'https://plugins.gradle.org/m2/',
}
HOST = {
    'linux-x64': 'linuxx86-64',
    'windows-x64': 'windowsx86-64',
    'macos-arm64': 'osxuniversal',
    'macos-x64': 'osxuniversal',
}
MAX_BYTES = 1024**3


def validate_path(path):
    safe_path(path)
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
    ):
        raise ValueError('Expected an exact Maven release path: ' + path)


def validate(source):
    url = source['url']
    if (
        not url.startswith(WPILIB + 'org/wpilib/')
        or 'sha256' in source
        or 'size' in source
    ):
        raise ValueError(
            'Only WPILib release artifacts may use build-time Maven hashes'
        )
    validate_path(url.removeprefix(WPILIB))


def wpilib_sources(plan, family, target):
    for group in plan['families'][family]:
        if 'target' in group:
            if group['target'] not in HOST:
                raise ValueError('Unknown Maven target')
            if group['target'] != target:
                continue
        version = group.get('version', plan['version'])
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*', version):
            raise ValueError('Invalid Maven version')
        for module in group['modules']:
            if not re.fullmatch(r'org\.wpilib(?:\.[\w-]+)*:[\w.-]+', module):
                raise ValueError('Expected a WPILib Maven group and artifact')
            namespace, artifact = module.split(':')
            for template in group['suffixes']:
                suffix = template.replace('{host}', HOST[target])
                if '/' in suffix or not suffix.startswith(('.', '-')):
                    raise ValueError('Invalid Maven artifact suffix')
                name = artifact + '-' + version + suffix
                path = '/'.join([namespace.replace('.', '/'), artifact, version, name])
                source = dict(url=WPILIB + path, maven=True)
                validate(source)
                if 'extract_to' in group:
                    dest = str(safe_path(group['extract_to']))
                    yield dict(
                        source,
                        format='archive',
                        select=[dict(member='.', destination=dest)],
                    )
                else:
                    dest = name if family == 'tools' else 'maven/' + path
                    yield dict(source, format='file', destination=dest)


def expand(manifest, target, recipes):
    # Generate the target's exact sources before the normal validation pass.
    plan = manifest.get('wpilib_maven')
    if plan:
        for family in plan['families']:
            if family not in {'cpp', 'sdk', 'tools', 'docs', 'training'}:
                raise ValueError('Unexpected WPILib Maven family: ' + family)
            sources = recipes[family].setdefault('sources', [])
            sources.extend(wpilib_sources(plan, family, target))
    for repository, pins in manifest.get('external_maven', {}).items():
        if repository not in EXTERNAL:
            raise ValueError('Unknown external Maven repository')
        for path, pin in pins.items():
            validate_path(path)
            if set(pin) != {'size', 'sha256'}:
                raise ValueError('External Maven artifacts require size and SHA-256')
            recipes['sdk'].setdefault('sources', []).append(
                dict(
                    pin,
                    url=EXTERNAL[repository] + path,
                    format='file',
                    destination='maven/' + path,
                )
            )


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
