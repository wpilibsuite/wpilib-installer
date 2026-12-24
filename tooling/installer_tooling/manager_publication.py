"""Bind exact manager downloads and acceptance to an independent TUF release feed.

This module prepares public artifacts. Deployment protection and the producing
build's trust remain the caller's responsibility; local provenance is not a
third-party attestation. Replication uses the shared frozen-generation protocol.
"""
import hashlib
import json
from pathlib import Path
import re
import stat
import zipfile

from .common import canonical, digest, safe_path, valid_manager_version
from .publication_storage import content_info
from .registry_updates import validate_source
from .manager_sources import source_artifacts
from .tuf_repository import origin_state, publish_catalog

SUPPORTED = {'linux-x64', 'windows-x64', 'macos-x64', 'macos-arm64'}
MAX_DOWNLOAD = 1024 * 1024 * 1024


def named_digests(rows):
    result = {}
    for item in rows:
        name, sha256 = item['name'], item['digest']['sha256']
        if name in result or not re.fullmatch(r'[0-9a-f]{64}', sha256):
            raise ValueError('Ambiguous or invalid manager provenance digest')
        result[name] = sha256
    return result


def entrypoint(target):
    return ('WPILibManager.exe' if target == 'windows-x64' else
            'WPILib Manager.app/Contents/MacOS/wpilib-manager' if target.startswith('macos-') else 'wpilib-manager')


def application_record(archive, target):
    """Review the public download layout without extracting or executing it."""
    main = entrypoint(target)
    permitted = {main, 'WPILib-LICENSE.txt'}
    if target.startswith('macos-'):
        permitted |= {'WPILib Manager.app/Contents/' + name for name in (
            'Info.plist', 'Resources/wpilib.icns', '_CodeSignature/CodeResources', 'CodeResources')}
    with zipfile.ZipFile(archive) as zipped:
        entries = zipped.infolist()
        names = [str(safe_path(item.filename)) for item in entries]
        if (len(names) != len(set(names)) or not set(names) <= permitted
                or main not in names or 'WPILib-LICENSE.txt' not in names
                or sum(item.file_size for item in entries) > MAX_DOWNLOAD):
            raise ValueError('Unreviewed public manager archive layout')
        for item in entries:
            mode = item.external_attr >> 16
            if (item.is_dir() or stat.S_IFMT(mode) not in (0, stat.S_IFREG)
                    or mode & 0o7000 or item.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)):
                raise ValueError('Manager archive contains an unsupported file type or mode')
        member = zipped.getinfo(main)
        if target != 'windows-x64' and not (member.external_attr >> 16) & 0o111:
            raise ValueError('Manager entry point is not executable')
        with zipped.open(member) as stream:
            return {'path': main, 'size': member.file_size,
                    'sha256': hashlib.file_digest(stream, 'sha256').hexdigest()}


def prepare(source, artifact, acceptance, *, sequence, version, revision):
    validate_source(source)
    if source['target'] not in SUPPORTED or 'client_updates' not in source:
        raise ValueError('Manager delivery requires a supported target and independent update trust')
    if (type(sequence) is not int or not 1 <= sequence <= 2**53 - 1
            or not valid_manager_version(version)
            or not re.fullmatch(r'[0-9a-f]{40}', revision)):
        raise ValueError('Explicit manager sequence, version and reviewed source revision are required')
    artifact = Path(artifact)
    archive, assets = artifact / 'manager-application.zip', artifact / 'assets'
    paths = {'application': archive, 'provenance': assets / 'manager-provenance.json',
             'sbom': assets / 'manager-sbom.cdx.json', 'bootstrap': assets / 'bootstrap.json'}
    if artifact.is_symlink() or assets.is_symlink():
        raise ValueError('Manager artifact directories must not be symbolic links')
    for path in paths.values():
        limit = MAX_DOWNLOAD if path == archive else 8 * 1024 * 1024
        if path.is_symlink() or not path.is_file() or path.stat().st_size > limit:
            raise ValueError('Missing, linked or oversized manager release input')
    bootstrap = json.loads(paths['bootstrap'].read_bytes())
    if bootstrap != source:
        raise ValueError('Manager build bootstrap differs from the approved publication scope')
    compiled = application_record(archive, source['target'])
    if (acceptance.get('status') != 'passed' or acceptance.get('target') != source['target']
            or acceptance.get('application_sha256') != compiled['sha256']
            or not acceptance.get('checks') or not all(item.get('passed') is True for item in acceptance['checks'])):
        raise ValueError('Passing native acceptance must bind the exact delivered executable')
    provenance = json.loads(paths['provenance'].read_bytes())
    definition = provenance['predicate']['buildDefinition']
    identity = definition['externalParameters']['source']
    subjects = named_digests(provenance['subject'])
    materials = named_digests(definition['resolvedDependencies'])
    if (provenance.get('_type') != 'https://in-toto.io/Statement/v1'
            or provenance.get('predicateType') != 'https://slsa.dev/provenance/v1'
            or definition.get('buildType') != 'urn:wpilib:installer:native-manager-build:v1'
            or definition['externalParameters']['target'] != source['target']
            or identity.get('modified') is not False or identity.get('revision') != revision
            or not re.fullmatch(r'[0-9a-f]{64}', identity.get('tracked_tree_sha256', ''))
            or subjects.get(archive.name) != digest(archive)
            or subjects.get(paths['sbom'].name) != digest(paths['sbom'])
            or materials.get('bootstrap.json') != digest(paths['bootstrap'])):
        raise ValueError('Manager provenance does not bind the approved clean source and final artifacts')
    bom = json.loads(paths['sbom'].read_bytes())
    if (bom.get('bomFormat') != 'CycloneDX' or bom.get('specVersion') != '1.6'
            or {'alg': 'SHA-256', 'content': digest(archive)} not in bom.get('metadata', {}).get('component', {}).get('hashes', [])):
        raise ValueError('Manager SBOM does not bind the final archive')
    signing = 'windows-authenticode-deferred' if source['target'] == 'windows-x64' else 'not-applicable'
    if source['target'].startswith('macos-'):
        path = assets / 'macos-signing.json'
        if path.is_symlink() or path.stat().st_size > 128 * 1024:
            raise ValueError('Invalid macOS signing report')
        report = json.loads(path.read_bytes())
        stages = {item['stage']: item for item in report.get('stages', [])}
        if (report.get('mode') != 'developer-id-notarized' or report.get('download_zip_sha256') != digest(archive)
                or any(stages.get(name, {}).get('notarization') != 'Accepted'
                       for name in ('qt-worker', 'private-application', 'manager'))):
            raise ValueError('Production macOS delivery requires the final Developer ID/notarized artifact')
        paths['macos_signing'] = path
        signing = 'developer-id-notarized'
    paths.update(source_artifacts(assets, identity, subjects, archive, source['target']))
    prefix = f'releases/{sequence}/{digest(archive)}'
    files = {prefix + '/' + path.name: path for path in paths.values()}
    acceptance_bytes = canonical(acceptance)
    files[prefix + '/acceptance.json'] = acceptance_bytes
    records = {name: {'path': prefix + '/' + path.name, **content_info(path)} for name, path in paths.items()}
    records['acceptance'] = {'path': prefix + '/acceptance.json', **content_info(acceptance_bytes)}
    release = {'kind': 'manager-release', 'schema': 1, 'sequence': sequence, 'version': version,
               'target': source['target'], 'season': source['season'], 'channel': source['channel'],
               'bootstrap_sha256': hashlib.sha256(canonical(source)).hexdigest(),
               'source_revision': revision, 'entrypoint': compiled, 'platform_signing': signing,
               'artifacts': records}
    return release, files


def publish(source, store, keys, artifact, acceptance, *, sequence, version, revision, initialize=False):
    release, files = prepare(source, artifact, acceptance, sequence=sequence, version=version, revision=revision)
    trust = source['client_updates']
    _, _, _, previous = origin_state(store, trust)
    if previous is not None:
        if (previous.get('kind') != 'manager-release' or previous.get('schema') != 1
                or any(previous.get(key) != release[key] for key in ('target', 'season', 'channel', 'bootstrap_sha256'))
                or type(previous.get('sequence')) is not int or sequence <= previous['sequence']
                or version == previous.get('version')):
            raise ValueError('Manager release must retain its scope and use a higher sequence and distinct version')
    elif not initialize:
        raise ValueError('Initialize manager delivery explicitly')
    store.publish_immutable(files)
    store.verify_immutable(files)
    result = publish_catalog(store, trust, keys, release, initialize=initialize)
    return {**result, 'sequence': sequence, 'version': version, 'application_sha256': release['entrypoint']['sha256']}


def renew(source, store, keys):
    """Refresh TUF expiry without changing a release or accepting missing bytes."""
    validate_source(source)
    trust = source['client_updates']
    _, _, _, release = origin_state(store, trust)
    if (not release or release.get('kind') != 'manager-release' or release.get('schema') != 1
            or any(release.get(key) != source[key] for key in ('target', 'season', 'channel'))
            or release.get('bootstrap_sha256') != hashlib.sha256(canonical(source)).hexdigest()):
        raise ValueError('Manager renewal scope differs from the approved bootstrap')
    for record in release['artifacts'].values():
        path = str(safe_path(record['path']))
        if store.artifact_info(path) != {key: record[key] for key in ('size', 'sha256')}:
            raise ValueError('Manager renewal requires every exact published artifact')
    result = publish_catalog(store, trust, keys)
    return {**result, 'sequence': release['sequence'], 'version': release['version']}
