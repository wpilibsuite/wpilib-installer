"""One locked SDK recipe for legacy imports and normalized producer outputs.

This recipe supports locked Java/Systemcore closures for accepted host targets. Packaging
never resolves a floating dependency or runs the legacy installer. New releases
and platforms require reviewed input inventories and functional acceptance.
"""
import argparse
import hashlib
import json
import os
import re
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
import zipfile

from .common import atomic_json, cached_file, canonical, digest, safe_path, version
from .dashboard_packages import binary_architectures
from .payload import entry, inventory, validate_ownership, validate_records
from .package_licenses import collect as collect_licenses
from .dependencies import satisfies
from .release_archive import extract

OWNERS = {
    'org.wpilib.java': 'core',
    'org.wpilib.sdk.common': 'core',
    'org.wpilib.build': 'gradlerio',
    'org.wpilib.gradle': 'distribution',
    'org.wpilib.jdk': 'distribution',
}
PUBLISHERS = ('core', 'gradlerio', 'distribution')
TARGETS = ('linux-x64', 'windows-x64', 'macos-x64', 'macos-arm64')


def release_definition(lock_path, release, target):
    lock = json.loads(Path(lock_path).read_text())
    if lock.get('schema') != 1 or lock.get('kind') != 'wpilib-java-sdk-lock':
        raise ValueError('Unsupported SDK lock')
    definition = lock['releases'][release]['targets'][target]
    if target not in TARGETS:
        raise ValueError('SDK target has not completed recipe acceptance')
    # A lock refresh must not silently redefine an already allocated version.
    identities = {}
    for item in lock['releases'].values():
        for locked in item['targets'].get(target, {}).get('packages', []):
            identity = (locked['id'], locked['version'])
            if identity in identities and identities[identity] != locked:
                raise ValueError('Same-version SDK package definition differs across releases')
            identities[identity] = locked
    records = {}
    ids = set()
    for package in definition['packages']:
        if package['id'] in ids or OWNERS.get(package['id']) != package['publisher']:
            raise ValueError('Duplicate component or unknown SDK publisher')
        ids.add(package['id'])
        version(package['version'])
        validate_records(package['files'])
        validate_ownership(package['files'])
        records.update(package['files'])
    from .maven_artifacts import validate_claims
    validate_claims([dict(p, owned_files=list(p['files']), file_records=p['files']) for p in definition['packages']])
    versions = {p['id']: p['version'] for p in definition['packages']}
    for package in definition['packages']:
        for name, constraint in package['dependencies'].items():
            if name not in versions or not satisfies(versions[name], constraint):
                raise ValueError('Incomplete SDK dependency closure')
    dependencies = {p['id']: p['dependencies'] for p in definition['packages']}
    def visit(name, ancestors):
        if name in ancestors:
            raise ValueError('Cyclic SDK dependencies')
        for dependency in dependencies[name]:
            visit(dependency, ancestors | {name})
    for name in dependencies:
        visit(name, set())
    return lock['releases'][release], definition


def verified_archive(record, cache, *, archive=None, offline=False):
    """Verify both downloads and caller-supplied local archives before opening."""
    if archive is None:
        candidate = Path(cache) / record['sha256']
        if offline:
            archive = candidate
        else:
            base = record['url'].rsplit('/', 1)[0]
            archive = cached_file(base, 'artifact', record, cache, url=record['url'])
    archive = Path(archive)
    if not archive.is_file():
        raise ValueError(f"Missing locked input: {record['url']}")
    if archive.stat().st_size != record['size'] or digest(archive) != record['sha256']:
        raise ValueError(f"Locked input differs: {record['url']}")
    return archive


def normalize_modes(tree, target):
    """Windows payload records never claim POSIX executable bits, even on Linux CI."""
    if target == 'windows-x64':
        for path in Path(tree).rglob('*'):
            if path.is_file() and not path.is_symlink():
                path.chmod(0o644)


def extract_artifacts(source, definition, destination):
    """Read one exact member without mounting or running a legacy disk image.

Disk-image inputs require a pinned inner length/hash as well as the already
verified outer image. Bound stdout so duplicate matches or a changed extractor
cannot silently expand a different member into the staging directory.
"""
    member_name = str(safe_path(definition['artifacts_member']))
    record = definition.get('artifacts_record')
    if definition.get('container', 'tar.gz') == 'disk-image':
        if (not isinstance(record, dict) or type(record.get('size')) is not int
                or record['size'] <= 0 or not re.fullmatch(r'[0-9a-f]{64}', record.get('sha256', ''))):
            raise ValueError('Disk image requires a locked artifacts record')
        sevenzip = shutil.which('7zz') or shutil.which('7z')
        if sevenzip is None:
            raise ValueError('Legacy disk image import requires 7-Zip on the packaging host')
        with tempfile.TemporaryFile() as errors, destination.open('xb') as output:
            process = subprocess.Popen([sevenzip, 'x', '-so', '-spd', '-bso0', '-bsp0',
                                        str(Path(source).resolve()), member_name],
                                       stdout=subprocess.PIPE, stderr=errors)
            try:
                remaining = record['size']
                while data := process.stdout.read(min(1024 * 1024, remaining + 1)):
                    remaining -= len(data)
                    if remaining < 0:
                        raise ValueError('Legacy artifacts exceed the locked size')
                    output.write(data)
                if process.wait() != 0:
                    errors.seek(0)
                    detail = errors.read(4096).decode('utf-8', errors='replace')
                    raise ValueError('7-Zip could not extract the locked legacy artifacts member: ' + detail)
                if remaining:
                    raise ValueError('Legacy artifacts are shorter than the locked size')
            finally:
                if process.poll() is None:
                    process.kill()
                process.wait()
                process.stdout.close()
    elif definition.get('container', 'tar.gz') == 'tar.gz':
        found = False
        with tarfile.open(source, 'r|gz') as outer:
            for member in outer:
                if member.name != member_name:
                    continue
                if found or not member.isfile():
                    raise ValueError('Invalid legacy artifacts member')
                found = True
                if record and member.size != record['size']:
                    raise ValueError('Legacy artifacts size differs from lock')
                with outer.extractfile(member) as src, destination.open('xb') as dst:
                    shutil.copyfileobj(src, dst)
        if not found:
            raise ValueError('Legacy artifacts member is missing')
    else:
        raise ValueError('Unsupported legacy SDK container')
    if record and (destination.stat().st_size != record['size'] or digest(destination) != record['sha256']):
        raise ValueError('Legacy artifacts differ from the locked digest')


def import_legacy(lock_path, release, target, output, cache, *, archive=None, offline=False):
    """Normalize only selected, locked members; unrelated sysroots stay excluded."""
    _, definition = release_definition(lock_path, release, target)
    output = Path(output).resolve()
    if output.exists():
        raise ValueError('SDK input directory must be new')
    source = verified_archive(definition['archive'], cache, archive=archive, offline=offline)
    output.parent.mkdir(parents=True, exist_ok=True)
    # Keep staging beside the result so failures never leave a usable partial tree.
    with tempfile.TemporaryDirectory(prefix='.sdk-import-', dir=output.parent) as tmp:
        tmp = Path(tmp)
        inner = tmp / 'artifacts'
        extract_artifacts(source, definition, inner)
        selected = definition['legacy_files']
        validate_records(selected)
        validate_ownership(selected)
        seen = set()
        subset = tmp / 'selected.tar'
        with tarfile.open(subset, 'w') as dst:
            if definition['artifacts_member'].endswith('.zip'):
                with zipfile.ZipFile(inner) as src:
                    for member in src.infolist():
                        if member.filename not in selected:
                            continue
                        if member.filename in seen:
                            raise ValueError('Duplicate selected legacy member')
                        seen.add(member.filename)
                        # Windows legacy ZIPs contain ordinary files only. Never
                        # reinterpret a special entry as a regular payload file.
                        if member.is_dir() or ((member.external_attr >> 16) & 0o170000) not in (0, 0o100000):
                            raise ValueError('Selected ZIP member must be a regular file')
                        info = tarfile.TarInfo(member.filename)
                        info.size, info.mode = member.file_size, 0o644
                        with src.open(member) as stream:
                            dst.addfile(info, stream)
            else:
                with tarfile.open(inner, 'r|gz') as src:
                    for member in src:
                        if member.name not in selected:
                            continue
                        if member.name in seen:
                            raise ValueError('Duplicate selected legacy member')
                        seen.add(member.name)
                        if not (member.isfile() or member.issym()):
                            raise ValueError('Selected member must be a file or contained link')
                        dst.addfile(member, src.extractfile(member) if member.isfile() else None)
        if seen != set(selected):
            raise ValueError(f'Missing selected legacy files: {sorted(set(selected) - seen)}')
        tree = tmp / 'tree'
        extract(subset, tree)
        normalize_modes(tree, target)
        if inventory(tree) != selected:
            raise ValueError('Selected legacy contents differ from the reviewed inventory')
        gradle = definition['gradle']
        archive_path = tree / gradle['archive_path']
        extracted = tmp / 'gradle'
        extract(archive_path, extracted)
        destination = tree / 'gradle/distributions'
        destination.mkdir(parents=True)
        shutil.move(str(archive_path), destination / Path(gradle['archive_path']).name)
        shutil.move(str(extracted / gradle['directory']), destination / gradle['directory'])
        (tree / 'installUtils').rmdir()
        # License text is pinned along with every other installed byte. No network
        # lookup occurs when packaging either imported or producer-built inputs.
        for name, text in definition['texts'].items():
            path = tree / str(safe_path(name))
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding='utf-8', newline='\n')
        normalize_modes(tree, target)
        expected = {name: rec for p in definition['packages'] for name, rec in p['files'].items()}
        if inventory(tree) != expected:
            raise ValueError('Normalized legacy SDK differs from the installed-layout lock')
        tree.rename(output)
    return output


def populate(definition, inputs, tree, target):
    shutil.copytree(inputs, tree, symlinks=True)
    gradle = definition['gradle']
    archive = tree / str(safe_path(gradle['archive_path']))
    unpacked = tree.parent / 'gradle'
    extract(archive, unpacked)
    destination = tree / 'gradle/distributions'
    destination.mkdir(parents=True)
    shutil.move(str(archive), destination / archive.name)
    shutil.move(str(unpacked / str(safe_path(gradle['directory']))), destination / gradle['directory'])
    (tree / 'installUtils').rmdir()
    for name, text in definition['texts'].items():
        path = tree / str(safe_path(name))
        if path.exists() or path.is_symlink():
            raise ValueError('SDK notice collides with an input')
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8', newline='\n')
    normalize_modes(tree, target)


def normalize(lock_path, release, target, inputs, output):
    """Normalize pinned producer files in the recipe's raw input layout.

    The historical ``legacy_files`` field is an inventory, not a requirement to
    acquire the legacy installer. Maven files, JDK and Gradle can come directly
    from their original producers.
    """
    _, definition = release_definition(lock_path, release, target)
    inputs, output = Path(inputs).resolve(), Path(output).resolve()
    if output.exists() or output.is_relative_to(inputs):
        raise ValueError('SDK normalization needs a fresh output outside its inputs')
    if inventory(inputs) != definition['legacy_files']:
        raise ValueError('SDK producer files differ from the reviewed raw inventory')
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.sdk-normalize-', dir=output.parent) as tmp:
        tree = Path(tmp) / 'tree'
        populate(definition, inputs, tree, target)
        expected = {name: record for p in definition['packages'] for name, record in p['files'].items()}
        if inventory(tree) != expected:
            raise ValueError('Normalized SDK producer files differ from the installed-layout lock')
        tree.rename(output)
    return output


def package_inputs(lock_path, release, target, inputs, output, *, publisher, revision,
                   season='2027', channel='sdk-development', source_revision=None):
    """The producer entry point also consumes the legacy adapter's normalized tree.

A publisher needs only its own files, not another publisher's outputs or the old
installer. The reviewed lock describes the complete tested compatibility set.
"""
    upstream, definition = release_definition(lock_path, release, target)
    if publisher not in PUBLISHERS:
        raise ValueError('Unknown publisher or invalid publication revision')
    return package_validated(lock_path, release, target, inputs, output, upstream, definition,
                             publisher=publisher, revision=revision, season=season,
                             channel=channel, source_revision=source_revision)


def package_validated(lock_path, release, target, inputs, output, upstream, definition, *,
                      publisher, revision, season, channel, source_revision):
    if type(revision) is not int or revision < 1:
        raise ValueError('Unknown publisher or invalid publication revision')
    if source_revision is not None and not re.fullmatch(r'[0-9a-f]{40}|[0-9a-f]{64}', source_revision):
        raise ValueError('Producer source revision must be an immutable commit digest')
    inputs, output = Path(inputs).resolve(), Path(output).resolve()
    if output.exists() or output.is_relative_to(inputs):
        raise ValueError('Package output must be new and outside the inputs')
    packages = [p for p in definition['packages'] if p['publisher'] == publisher]
    if not packages:
        raise ValueError('Lock has no components for this publisher')
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.sdk-package-', dir=output.parent) as tmp:
        stage = Path(tmp) / 'release'
        stage.mkdir()
        specs = []
        for package in packages:
            payload = stage / package['id']
            payload.mkdir()
            # Copy files first and links last. Each component must be independently
            # extractable; cross-component symlinks are deliberately unsupported.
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
                raise ValueError('Packaged inventory differs from the reviewed inputs')
            if package['id'] == 'org.wpilib.jdk':
                system, arch = target.split('-')
                java = 'jdk/25/bin/java.exe' if system == 'windows' else 'jdk/25/bin/java'
                if binary_architectures(payload / java) != (system, {arch}):
                    raise ValueError('JDK architecture differs from target')
            specs.append({key: package[key] for key in ('id', 'name', 'version', 'dependencies')}
                         | {'description': package['name'], 'payload': package['id'],
                            'release_date': package['release_date'],
                            'licenses': collect_licenses(payload, package.get('license_sources', [])),
                            'sdk_provenance': {'source': package['provenance'],
                                'definition_sha256': hashlib.sha256(canonical(package)).hexdigest()}})
        atomic_json(stage / 'spec.json', {'publisher': publisher, 'target': target, 'season': season,
                    'channel': channel, 'revision': revision, 'archive_format': 'tar.gz', 'packages': specs})
        # This audit report belongs to the publication handoff, not to an
        # installed component's immutable identity. In particular a newer SDK
        # importing the same JDK does not change that JDK's component metadata.
        atomic_json(stage / 'provenance.json', {'release': release, 'source': upstream['source'],
                    'producer_revision': source_revision, 'recipe_lock_sha256': digest(lock_path),
                    'publisher': publisher, 'target': target})
        stage.rename(output)
    return output / 'spec.json'


def release_tar(spec_path, destination):
    """Preserve executable bits and links in the existing publisher-release handoff."""
    root, destination = Path(spec_path).resolve().parent, Path(destination).resolve()
    if destination.exists() or destination.is_relative_to(root):
        raise ValueError('release.tar must be new and outside its source tree')
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=destination.parent, delete=False) as temp:
        pending = Path(temp.name)
    try:
        with tarfile.open(pending, 'w', dereference=False) as stream:
            for path in sorted(root.iterdir()):
                stream.add(path, arcname=path.name)
        pending.rename(destination)
    finally:
        pending.unlink(missing_ok=True)
    return destination


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('import-legacy', 'package'))
    parser.add_argument('--lock', type=Path, default=Path('packaging/wpilib-sdk-lock.json'))
    parser.add_argument('--release', required=True)
    parser.add_argument('--target', default='linux-x64')
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--cache', type=Path, default=Path('build/upstream-cache'))
    parser.add_argument('--archive', type=Path)
    parser.add_argument('--offline', action='store_true')
    parser.add_argument('--inputs', type=Path)
    parser.add_argument('--publisher', choices=PUBLISHERS)
    parser.add_argument('--revision', type=int)
    parser.add_argument('--source-revision')
    parser.add_argument('--season', default='2027')
    parser.add_argument('--channel', default='sdk-development')
    parser.add_argument('--release-tar', type=Path)
    args = parser.parse_args()
    if args.action == 'import-legacy':
        print(import_legacy(args.lock, args.release, args.target, args.output, args.cache,
                            archive=args.archive, offline=args.offline))
    else:
        if args.inputs is None or args.publisher is None or args.revision is None:
            parser.error('package requires --inputs, --publisher and --revision')
        spec = package_inputs(args.lock, args.release, args.target, args.inputs, args.output,
                              publisher=args.publisher, revision=args.revision, season=args.season,
                              channel=args.channel, source_revision=args.source_revision)
        if args.release_tar:
            release_tar(spec, args.release_tar)
        print(spec)


if __name__ == '__main__':
    main()
