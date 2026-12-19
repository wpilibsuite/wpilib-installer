"""Locked native WPILib tools: legacy imports and producer archives share one recipe.

The normalized layout preserves each upstream tool archive beneath its own
component directory. Windows runtime DLLs are private to each executable, so a
tool never depends on the Java SDK or on a machine-wide VC runtime installation.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import tarfile
import tempfile
import zipfile

from .common import atomic_json, canonical, digest, safe_path, version
from .dashboard_packages import verify_app
from .package_licenses import collect as collect_licenses
from .payload import entry, inventory, validate_ownership, validate_records
from .release_archive import extract
from .windows_dependencies import verify_private_runtime
from .sdk_packages import TARGETS, extract_artifacts, normalize_modes, release_tar, verified_archive

TOOLS = ('glass', 'outlineviewer', 'sysid', 'datalogtool', 'wpical')


def release_definition(lock_path, release, target):
    lock = json.loads(Path(lock_path).read_text())
    if lock.get('kind') != 'wpilib-native-tools-lock' or lock.get('schema') != 1 or target not in TARGETS:
        raise ValueError('Unsupported native tools lock or target')
    upstream = lock['releases'][release]
    definition = upstream['targets'][target]
    identities = {}
    for other in lock['releases'].values():
        for package in other['targets'].get(target, {}).get('packages', []):
            identity = (package['id'], package['version'])
            if identity in identities and identities[identity] != package:
                raise ValueError('Same-version tool package definition differs across releases')
            identities[identity] = package
    ids, owned, archives = set(), [], set()
    for package in definition['packages']:
        slug = package['id'].removeprefix('org.wpilib.')
        if slug not in TOOLS or package['id'] in ids or package.get('dependencies') != {}:
            raise ValueError('Invalid or dependent native tool component')
        ids.add(package['id'])
        version(package['version'])
        validate_records(package['files'])
        if any(not name.startswith(f'tools/{slug}/') for name in package['files']):
            raise ValueError('Tool owns paths outside its component directory')
        if package['executable'] not in package['files']:
            raise ValueError('Tool executable is absent from its locked payload')
        safe_path(package['archive_member'])
        archive_name = Path(package['archive_member']).name.casefold()
        if archive_name in archives:
            raise ValueError('Duplicate native tool archive filename')
        archives.add(archive_name)
        owned.extend(package['files'])
    if ids != {'org.wpilib.' + name for name in TOOLS}:
        raise ValueError('Native tools recipe must contain all five components')
    validate_ownership(owned)
    runtime = definition.get('runtime_files', {})
    validate_records(runtime)
    validate_ownership(runtime)
    if runtime and (target != 'windows-x64' or any(
            not re.fullmatch(r'tools/[a-zA-Z0-9_]+\.dll', name) for name in runtime)):
        raise ValueError('Invalid private Windows runtime inputs')
    return upstream, definition


def require_file(path, record):
    if not path.is_file() or path.is_symlink() or path.stat().st_size != record['size'] or digest(path) != record['sha256']:
        raise ValueError(f'Input differs from the locked archive: {path.name}')


def populate(definition, target, archives, tree):
    tree.mkdir()
    for package in definition['packages']:
        slug = package['id'].removeprefix('org.wpilib.')
        archive = archives / Path(package['archive_member']).name
        require_file(archive, package['archive'])
        attributes = extract(archive, tree / 'tools' / slug)
        if attributes:
            raise ValueError('Unexpected extended attributes; recipe needs a reviewed metadata adapter')
        for name, record in definition.get('runtime_files', {}).items():
            source = archives / 'runtime' / Path(name).name
            require_file(source, record)
            dest = tree / Path(package['executable']).parent / source.name
            if dest.exists():
                raise ValueError('Runtime file conflicts with upstream tool archive')
            shutil.copy2(source, dest)
    normalize_modes(tree, target)


def normalize(definition, target, archives, destination):
    """Normalize already-built archives, without requiring a legacy installer.

The producer supplies the exact filenames named by archive_member and, on
Windows, a runtime directory with the locked upstream DLLs. Unknown files are
not copied. Every installed byte is checked against the reviewed layout.
"""
    archives, destination = Path(archives), Path(destination)
    if destination.exists():
        raise ValueError('Normalized tools directory must be new')
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.tools-normalize-', dir=destination.parent) as tmp:
        tree = Path(tmp) / 'tree'
        populate(definition, target, archives, tree)
        expected = {name: record for p in definition['packages'] for name, record in p['files'].items()}
        if inventory(tree) != expected:
            raise ValueError('Normalized tools differ from the reviewed installed layout')
        tree.rename(destination)
    return destination


def import_legacy(lock_path, release, target, output, cache, *, archive=None, offline=False):
    _, definition = release_definition(lock_path, release, target)
    output = Path(output).resolve()
    if output.exists():
        raise ValueError('Tool input directory must be new')
    source = verified_archive(definition['archive'], cache, archive=archive, offline=offline)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.tools-import-', dir=output.parent) as tmp:
        tmp = Path(tmp)
        inner, archives = tmp / 'artifacts', tmp / 'archives'
        archives.mkdir()
        extract_artifacts(source, definition, inner)
        wanted = {p['archive_member']: (Path(p['archive_member']).name, p['archive']) for p in definition['packages']}
        wanted.update({name: ('runtime/' + Path(name).name, record) for name, record in definition.get('runtime_files', {}).items()})
        seen = set()

        def take(name, stream, size, regular):
            if name not in wanted:
                return
            if name in seen or not regular:
                raise ValueError('Duplicate or non-regular selected legacy member')
            seen.add(name)
            relative, record = wanted[name]
            if size != record['size']:
                raise ValueError('Selected legacy archive size differs from lock')
            dest = archives / relative
            dest.parent.mkdir(parents=True, exist_ok=True)
            with dest.open('xb') as out:
                shutil.copyfileobj(stream, out)
            require_file(dest, record)

        if definition['artifacts_member'].endswith('.zip'):
            with zipfile.ZipFile(inner) as src:
                for member in src.infolist():
                    if member.filename in wanted:
                        with src.open(member) as stream:
                            take(member.filename, stream, member.file_size,
                                 not member.is_dir() and (member.external_attr >> 16) & 0o170000 in (0, 0o100000))
        else:
            with tarfile.open(inner, 'r|gz') as src:
                for member in src:
                    if member.name in wanted:
                        if not member.isfile():
                            raise ValueError('Selected legacy member must be regular')
                        with src.extractfile(member) as stream:
                            take(member.name, stream, member.size, True)
        if seen != set(wanted):
            raise ValueError(f'Missing selected legacy inputs: {sorted(set(wanted) - seen)}')
        normalize(definition, target, archives, tmp / 'normalized')
        (tmp / 'normalized').rename(output)
    return output


def package_inputs(lock_path, release, target, inputs, output, *, revision,
                   season='2027', channel='sdk-development', source_revision=None):
    upstream, definition = release_definition(lock_path, release, target)
    if type(revision) is not int or revision < 1:
        raise ValueError('Publication revision must be positive')
    if source_revision is not None and not re.fullmatch(r'[0-9a-f]{40}|[0-9a-f]{64}', source_revision):
        raise ValueError('Producer source revision must be an immutable commit digest')
    inputs, output = Path(inputs).resolve(), Path(output).resolve()
    if output.exists() or output.is_relative_to(inputs):
        raise ValueError('Package output must be new and outside its inputs')
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.tools-package-', dir=output.parent) as tmp:
        stage = Path(tmp) / 'release'
        stage.mkdir()
        specs = []
        for package in definition['packages']:
            payload = stage / package['id']
            payload.mkdir()
            for name, expected in sorted(package['files'].items(), key=lambda row: row[1]['type'] == 'symlink'):
                if entry(inputs, name) != expected:
                    raise ValueError(f'Producer input differs from lock: {name}')
                dest = payload / name
                dest.parent.mkdir(parents=True, exist_ok=True)
                if expected['type'] == 'symlink':
                    os.symlink(expected['target'], dest)
                else:
                    shutil.copy2(inputs / name, dest)
            if inventory(payload) != package['files']:
                raise ValueError('Packaged tool inventory differs from lock')
            spec = {key: package[key] for key in ('id', 'name', 'version', 'dependencies', 'release_date')}
            spec.update(description=package['name'], payload=package['id'],
                        licenses=collect_licenses(payload, package['license_sources']),
                        upstream={'repository': upstream['source']['repository'], 'tag': release,
                                  'commit': upstream['source']['commit'], 'asset': package['archive'],
                                  'executable': package['executable']},
                        recipe_sha256=hashlib.sha256(canonical(package)).hexdigest())
            verify_app(payload, spec, target)
            if target.startswith('windows-'):
                verify_private_runtime(payload / package['executable'])
            specs.append(spec)
        atomic_json(stage / 'spec.json', {'requires_composition': True, 'publisher': 'core', 'target': target, 'season': season,
                    'channel': channel, 'revision': revision, 'archive_format': 'tar.gz', 'packages': specs})
        atomic_json(stage / 'provenance.json', {'release': release, 'source': upstream['source'],
                    'producer_revision': source_revision, 'recipe_lock_sha256': digest(lock_path), 'target': target})
        stage.rename(output)
    return output / 'spec.json'


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('action', choices=('import-legacy', 'normalize', 'package'))
    p.add_argument('--lock', type=Path, default=Path('packaging/wpilib-tools-lock.json'))
    p.add_argument('--release', required=True)
    p.add_argument('--target', required=True, choices=TARGETS)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--inputs', type=Path)
    p.add_argument('--cache', type=Path, default=Path('build/upstream-cache'))
    p.add_argument('--archive', type=Path)
    p.add_argument('--offline', action='store_true')
    p.add_argument('--revision', type=int)
    p.add_argument('--season', default='2027')
    p.add_argument('--channel', default='sdk-development')
    p.add_argument('--source-revision')
    p.add_argument('--release-tar', type=Path)
    a = p.parse_args()
    if a.action == 'import-legacy':
        print(import_legacy(a.lock, a.release, a.target, a.output, a.cache, archive=a.archive, offline=a.offline))
    elif a.inputs is None:
        p.error('normalize and package require --inputs')
    elif a.action == 'normalize':
        _, definition = release_definition(a.lock, a.release, a.target)
        print(normalize(definition, a.target, a.inputs, a.output))
    else:
        if a.revision is None:
            p.error('package requires --revision')
        spec = package_inputs(a.lock, a.release, a.target, a.inputs, a.output, revision=a.revision,
                              season=a.season, channel=a.channel, source_revision=a.source_revision)
        if a.release_tar:
            release_tar(spec, a.release_tar)
        print(spec)


if __name__ == '__main__':
    main()
