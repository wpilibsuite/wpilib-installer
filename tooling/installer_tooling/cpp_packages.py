"""Locked C++ SDK payload shared by legacy imports and producer CI.

This emits a core publisher fragment. Compose it with every other current core
component before publication; a fragment is not a replacement publisher catalog.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import tempfile

from .common import atomic_json, canonical, digest, safe_path, version
from .dependencies import bounds, satisfies
from .package_licenses import collect as collect_licenses
from .legacy_payload import select_legacy_files
from .payload import entry, inventory, validate_ownership, validate_records
from .sdk_packages import TARGETS, extract_artifacts, release_tar, verified_archive

COMPONENT = 'org.wpilib.cpp'
DEPENDENCIES = {'org.wpilib.build', 'org.wpilib.sdk.common', 'org.wpilib.toolchain.systemcore'}
LICENSE_PREFIX = 'licenses/' + COMPONENT + '/'


def release_definition(lock_path, release, target):
    lock = json.loads(Path(lock_path).read_text())
    if lock.get('schema') != 1 or lock.get('kind') != 'wpilib-cpp-sdk-lock' or target not in TARGETS:
        raise ValueError('Unsupported C++ SDK lock or target')
    identities = {}
    for upstream in lock['releases'].values():
        definition = upstream['targets'][target]
        package = definition['package']
        if package['id'] != COMPONENT or package['publisher'] != 'core':
            raise ValueError('Invalid C++ SDK component or publisher')
        version(package['version'])
        if set(package['dependencies']) != DEPENDENCIES or set(definition['tested_dependencies']) != DEPENDENCIES:
            raise ValueError('Incomplete C++ SDK dependency contract')
        for name, constraint in package['dependencies'].items():
            bounds(constraint)
            if not satisfies(definition['tested_dependencies'][name], constraint):
                raise ValueError('Tested C++ dependency version is incompatible')
        files = package['files']
        validate_records(files)
        validate_ownership(files)
        if any(record['type'] != 'file' or record['executable'] or
               not name.startswith(('maven/', LICENSE_PREFIX)) for name, record in files.items()):
            raise ValueError('C++ SDK must own only static Maven inputs and its notices')
        raw = definition['legacy_files']
        validate_records(raw)
        if not raw or any(not name.startswith('maven/') or files.get(name) != record for name, record in raw.items()):
            raise ValueError('C++ legacy files differ from the installed Maven payload')
        texts = definition['texts']
        if set(files) != set(raw) | set(texts) or set(raw) & set(texts):
            raise ValueError('C++ normalization must account for every installed file')
        for name, text in texts.items():
            if not name.startswith(LICENSE_PREFIX):
                raise ValueError('C++ notice outside the component license directory')
            data = text.encode('utf-8')
            expected = {'type': 'file', 'size': len(data), 'sha256': hashlib.sha256(data).hexdigest(), 'executable': False}
            if files.get(name) != expected:
                raise ValueError('C++ notice differs from installed inventory')
        if not package['license_sources'] or any(source.get('path') not in files for source in package['license_sources']):
            raise ValueError('C++ review notices must come from owned files')
        if 'artifacts_member' in definition:
            safe_path(definition['artifacts_member'])
        identity = package['version']
        if identity in identities and identities[identity] != package:
            raise ValueError('Same-version C++ metadata differs across releases')
        identities[identity] = package
    return lock['releases'][release], lock['releases'][release]['targets'][target]


def _normalize(definition, inputs, output):
    """Select only the locked C++ ownership from a producer's larger Maven tree."""
    inputs = Path(inputs).resolve()
    output.mkdir()
    for name, expected in definition['legacy_files'].items():
        if entry(inputs, name) != expected:
            raise ValueError(f'C++ producer input differs from lock: {name}')
        destination = output / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(inputs / name, destination)
        destination.chmod(0o644)
    for name, text in definition['texts'].items():
        destination = output / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(text, encoding='utf-8', newline='\n')
        destination.chmod(0o644)
    if 'files' in definition['package'] and inventory(output) != definition['package']['files']:
        raise ValueError('Normalized C++ payload differs from the lock')


def normalize(lock_path, release, target, inputs, output):
    _, definition = release_definition(lock_path, release, target)
    inputs, output = Path(inputs).resolve(), Path(output).resolve()
    if output.exists() or output.is_relative_to(inputs):
        raise ValueError('C++ output must be new and outside the inputs')
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.cpp-normalize-', dir=output.parent) as tmp:
        tree = Path(tmp) / 'tree'
        _normalize(definition, inputs, tree)
        tree.rename(output)
    return output


def import_legacy(lock_path, release, target, output, cache, *, archive=None, offline=False):
    _, definition = release_definition(lock_path, release, target)
    output = Path(output).resolve()
    if output.exists():
        raise ValueError('C++ output must be new')
    source = verified_archive(definition['archive'], cache, archive=archive, offline=offline)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.cpp-import-', dir=output.parent) as tmp:
        tmp = Path(tmp)
        inner = tmp / 'artifacts'
        extract_artifacts(source, definition, inner)
        selected = tmp / 'selected'
        select_legacy_files(inner, definition, selected)
        tree = tmp / 'tree'
        _normalize(definition, selected, tree)
        tree.rename(output)
    return output


def package_inputs(lock_path, release, target, inputs, output, *, revision,
                   season='2027', channel='sdk-development', source_revision=None):
    upstream, definition = release_definition(lock_path, release, target)
    if type(revision) is not int or revision < 1:
        raise ValueError('Publication revision must be positive')
    if source_revision is not None and not re.fullmatch(r'[0-9a-f]{40}|[0-9a-f]{64}', source_revision):
        raise ValueError('Producer revision must be an immutable commit digest')
    inputs, output = Path(inputs).resolve(), Path(output).resolve()
    if output.exists() or output.is_relative_to(inputs):
        raise ValueError('C++ package output must be new and outside its inputs')
    package = definition['package']
    if inventory(inputs) != package['files']:
        raise ValueError('C++ package inputs differ from normalized inventory')
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.cpp-package-', dir=output.parent) as tmp:
        stage = Path(tmp) / 'release'
        payload = stage / COMPONENT
        shutil.copytree(inputs, payload)
        if inventory(payload) != package['files']:
            raise ValueError('C++ payload changed during packaging')
        spec = {key: package[key] for key in ('id', 'name', 'version', 'dependencies', 'release_date')}
        spec.update(description=package['name'], payload=COMPONENT,
                    licenses=collect_licenses(payload, package['license_sources']),
                    sdk_provenance={'source': package['provenance'],
                                    'definition_sha256': hashlib.sha256(canonical(package)).hexdigest()})
        atomic_json(stage / 'spec.json', {'publisher': 'core', 'target': target, 'season': season,
                    'channel': channel, 'revision': revision, 'archive_format': 'tar.gz', 'packages': [spec]})
        atomic_json(stage / 'provenance.json', {'release': release, 'source': upstream['source'],
                    'producer_revision': source_revision, 'recipe_lock_sha256': digest(lock_path),
                    'publisher': 'core', 'target': target})
        stage.rename(output)
    return output / 'spec.json'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('normalize', 'import-legacy', 'package'))
    parser.add_argument('--lock', type=Path, default=Path('packaging/wpilib-cpp-lock.json'))
    parser.add_argument('--release', required=True)
    parser.add_argument('--target', required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--inputs', type=Path)
    parser.add_argument('--cache', type=Path, default=Path('build/upstream-cache'))
    parser.add_argument('--archive', type=Path)
    parser.add_argument('--offline', action='store_true')
    parser.add_argument('--revision', type=int)
    parser.add_argument('--source-revision')
    parser.add_argument('--season', default='2027')
    parser.add_argument('--channel', default='sdk-development')
    parser.add_argument('--release-tar', type=Path)
    args = parser.parse_args()
    if args.action == 'import-legacy':
        print(import_legacy(args.lock, args.release, args.target, args.output, args.cache,
                            archive=args.archive, offline=args.offline))
    elif args.action == 'normalize':
        if args.inputs is None:
            parser.error('normalize requires --inputs')
        print(normalize(args.lock, args.release, args.target, args.inputs, args.output))
    else:
        if args.inputs is None or args.revision is None:
            parser.error('package requires --inputs and --revision')
        spec = package_inputs(args.lock, args.release, args.target, args.inputs, args.output,
                              revision=args.revision, season=args.season, channel=args.channel,
                              source_revision=args.source_revision)
        if args.release_tar:
            release_tar(spec, args.release_tar)
        print(spec)


if __name__ == '__main__':
    main()
