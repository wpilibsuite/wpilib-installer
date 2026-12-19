"""Locked Romi/XRP support fragments for the complete core publisher release."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import tempfile

from .common import atomic_json, canonical, digest, safe_path, version
from .dependencies import bounds, satisfies
from .legacy_payload import select_legacy_files
from .package_licenses import collect
from .payload import entry, inventory, validate_ownership, validate_records
from .sdk_packages import TARGETS, extract_artifacts, release_tar, verified_archive

KINDS = ('romi', 'xrp')


def prefixes(kind):
    return (f'maven/org/wpilib/{kind}Vendordep/',
            *(['maven/org/wpilib/halsim/halsim_xrp/'] if kind == 'xrp' else []),
            'vendordeps/' + ('Romi' if kind == 'romi' else 'XRP') + 'Vendordep.json',
            'licenses/org.wpilib.support.' + kind + '/')


def release_definition(lock_path, release, target):
    lock = json.loads(Path(lock_path).read_text())
    if lock.get('schema') != 1 or lock.get('kind') != 'wpilib-training-support-lock' or target not in TARGETS:
        raise ValueError('Unsupported training support lock or target')
    identities = {}
    for upstream in lock['releases'].values():
        definition = upstream['targets'][target]
        expected, ids = {}, set()
        for package in definition['packages']:
            kind = package['id'].removeprefix('org.wpilib.support.')
            if kind not in KINDS or package['id'] in ids or package['publisher'] != 'core':
                raise ValueError('Invalid training support component')
            ids.add(package['id'])
            version(package['version'])
            if set(package['dependencies']) != {'org.wpilib.sdk.common'}:
                raise ValueError('Training support requires the matching shared SDK only')
            constraint = package['dependencies']['org.wpilib.sdk.common']
            bounds(constraint)
            if not satisfies(definition['shared_sdk_version'], constraint):
                raise ValueError('Training support dependency does not match the tested SDK')
            validate_records(package['files'])
            for name, record in package['files'].items():
                allowed = prefixes(kind)
                if (name in expected or record['type'] != 'file' or record['executable']
                        or not (name == allowed[-2] or name.startswith(tuple(p for p in allowed if p.endswith('/'))))):
                    raise ValueError('Training support owns an invalid or overlapping path')
                expected[name] = record
            if not package['license_sources'] or any(source.get('path') not in package['files'] for source in package['license_sources']):
                raise ValueError('Training notices must belong to the component')
            identity = (package['id'], package['version'])
            if identity in identities and identities[identity] != package:
                raise ValueError('Same-version training metadata differs across releases')
            identities[identity] = package
        if ids != {'org.wpilib.support.' + kind for kind in KINDS}:
            raise ValueError('Training recipe must define both Romi and XRP')
        validate_ownership(expected)
        raw, texts = definition['legacy_files'], definition['texts']
        validate_records(raw)
        if not raw or set(raw) & set(texts) or set(expected) != set(raw) | set(texts):
            raise ValueError('Training normalization must account for every owned file')
        if any(expected.get(name) != record or not name.startswith(('maven/', 'vendordeps/')) for name, record in raw.items()):
            raise ValueError('Training legacy inventory differs from installed payload')
        for name, text in texts.items():
            data = text.encode('utf-8')
            if not name.startswith('licenses/org.wpilib.support.') or expected[name] != {
                    'type': 'file', 'size': len(data), 'sha256': hashlib.sha256(data).hexdigest(), 'executable': False}:
                raise ValueError('Training notice differs from the reviewed payload')
        if 'artifacts_member' in definition:
            safe_path(definition['artifacts_member'])
    return lock['releases'][release], lock['releases'][release]['targets'][target]


def _normalize(definition, inputs, output):
    output.mkdir()
    for name, expected in definition['legacy_files'].items():
        if entry(inputs, name) != expected:
            raise ValueError('Training producer input differs from lock: ' + name)
        destination = output / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(Path(inputs) / name, destination)
        destination.chmod(0o644)
    for name, text in definition['texts'].items():
        destination = output / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(text, encoding='utf-8', newline='\n')
        destination.chmod(0o644)
    if 'files' in definition['packages'][0] and inventory(output) != {name: record for p in definition['packages'] for name, record in p['files'].items()}:
        raise ValueError('Training normalization differs from reviewed layout')


def normalize(lock_path, release, target, inputs, output):
    _, definition = release_definition(lock_path, release, target)
    inputs, output = Path(inputs).resolve(), Path(output).resolve()
    if output.exists() or output.is_relative_to(inputs):
        raise ValueError('Training output must be new and outside inputs')
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.training-', dir=output.parent) as temp:
        stage = Path(temp) / 'normalized'
        _normalize(definition, inputs, stage)
        stage.rename(output)
    return output


def import_legacy(lock_path, release, target, output, cache, *, archive=None, offline=False):
    _, definition = release_definition(lock_path, release, target)
    output = Path(output).resolve()
    if output.exists():
        raise ValueError('Training output must be new')
    source = verified_archive(definition['archive'], cache, archive=archive, offline=offline)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.training-import-', dir=output.parent) as temp:
        temp = Path(temp)
        extract_artifacts(source, definition, temp / 'artifacts')
        select_legacy_files(temp / 'artifacts', definition, temp / 'selected')
        _normalize(definition, temp / 'selected', temp / 'normalized')
        (temp / 'normalized').rename(output)
    return output


def package_inputs(lock_path, release, target, inputs, output, *, revision,
                   season='2027', channel='sdk-development', source_revision=None):
    upstream, definition = release_definition(lock_path, release, target)
    if type(revision) is not int or revision < 1:
        raise ValueError('Publication revision must be positive')
    if source_revision is not None and not re.fullmatch('[0-9a-f]{40}|[0-9a-f]{64}', source_revision):
        raise ValueError('Producer revision must be immutable')
    inputs, output = Path(inputs).resolve(), Path(output).resolve()
    expected = {name: record for p in definition['packages'] for name, record in p['files'].items()}
    if output.exists() or output.is_relative_to(inputs) or inventory(inputs) != expected:
        raise ValueError('Training input differs from lock or output is not new')
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.training-package-', dir=output.parent) as temp:
        stage = Path(temp) / 'release'
        specs = []
        for package in definition['packages']:
            payload = stage / package['id']
            for name in package['files']:
                dest = payload / name
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(inputs / name, dest)
            if inventory(payload) != package['files']:
                raise ValueError('Training payload changed during packaging')
            spec = {key: package[key] for key in ('id', 'name', 'version', 'dependencies', 'release_date')}
            spec.update(payload=package['id'], licenses=collect(payload, package['license_sources']),
                        sdk_provenance={'source': upstream['source'], 'definition_sha256': hashlib.sha256(canonical(package)).hexdigest()})
            specs.append(spec)
        atomic_json(stage / 'spec.json', {'publisher': 'core', 'target': target, 'season': season,
                    'channel': channel, 'revision': revision, 'archive_format': 'tar.gz', 'packages': specs})
        atomic_json(stage / 'provenance.json', {'release': release, 'source': upstream['source'],
                    'producer_revision': source_revision, 'recipe_lock_sha256': digest(lock_path), 'target': target})
        stage.rename(output)
    return output / 'spec.json'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('normalize', 'import-legacy', 'package'))
    parser.add_argument('--lock', type=Path, default=Path('packaging/wpilib-training-lock.json'))
    parser.add_argument('--release', required=True)
    parser.add_argument('--target', required=True, choices=TARGETS)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--inputs', type=Path)
    parser.add_argument('--cache', type=Path, default=Path('build/upstream-cache'))
    parser.add_argument('--archive', type=Path)
    parser.add_argument('--offline', action='store_true')
    parser.add_argument('--revision', type=int)
    parser.add_argument('--season', default='2027')
    parser.add_argument('--channel', default='sdk-development')
    parser.add_argument('--source-revision')
    parser.add_argument('--release-tar', type=Path)
    args = parser.parse_args()
    if args.action == 'import-legacy':
        result = import_legacy(args.lock, args.release, args.target, args.output, args.cache, archive=args.archive, offline=args.offline)
    elif args.inputs is None:
        parser.error('normalize/package require --inputs')
    elif args.action == 'normalize':
        result = normalize(args.lock, args.release, args.target, args.inputs, args.output)
    elif args.revision is None:
        parser.error('package requires --revision')
    else:
        result = package_inputs(args.lock, args.release, args.target, args.inputs, args.output,
                                revision=args.revision, season=args.season, channel=args.channel, source_revision=args.source_revision)
        if args.release_tar:
            release_tar(result, args.release_tar)
    print(result)


if __name__ == '__main__':
    main()
