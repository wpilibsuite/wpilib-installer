"""Pinned Systemcore compiler packages from producer or legacy archives."""
from __future__ import annotations

import argparse
import copy
import gzip
import hashlib
import json
from pathlib import Path
import re
import shutil
import tarfile
import tempfile
import zipfile

from .recipe_inventory import bind, validate_pin
from .common import atomic_json, canonical, digest, safe_path, version
from .dashboard_packages import binary_architectures
from .gdb_rebuild import GDB, SOURCE_BUNDLE, BUILD_INFO
from .package_licenses import read_source, validate as validate_licenses
from .payload import inventory, validate_ownership, validate_records
from .sdk_packages import TARGETS, extract_artifacts, release_tar, verified_archive
from .toolchain_notices import PREFIX as NOTICE_PREFIX, normalize as normalize_notices

COMPONENT = 'org.wpilib.toolchain.systemcore'
FIREWALL_PREFIXES = ('systemcore/aarch64-linux-gnu/sysroot/usr/include/linux/netfilter',
                     'systemcore/aarch64-linux-gnu/sysroot/lib64/xtables/')
FIREWALL_ARCHIVE = 'systemcore/share/wpilib/firewall-sysroot-files.tar.gz'


def release_definition(lock_path, release, target):
    lock = json.loads(Path(lock_path).read_text())
    if lock.get('kind') != 'wpilib-systemcore-toolchain-lock' or lock.get('schema') not in (1, 2) or target not in TARGETS:
        raise ValueError('Unsupported Systemcore toolchain lock or target')
    if lock['schema'] == 2:
        upstream = lock['releases'][release]
        definition = upstream['targets'][target]
        package = definition['package']
        validate_pin(package)
        version(package['version'])
        prefix = upstream.get('install_prefix', '')
        if prefix and not re.fullmatch(r'toolchain/[0-9]{4}-[0-9]+/', prefix):
            raise ValueError('Invalid OpenSDK installation prefix')
        if package['id'] != COMPONENT or package['dependencies'] or not package['executable'].startswith(prefix + 'systemcore/'):
            raise ValueError('Invalid compiler component')
        safe_path(package['executable'])
        debugger = definition.get('debugger_files', {})
        validate_records(debugger)
        if debugger and (target != 'linux-x64' or set(debugger) != {GDB, SOURCE_BUNDLE, BUILD_INFO}
                         or any(r['type'] != 'file' or r['executable'] != (n == GDB) for n,r in debugger.items())):
            raise ValueError('Invalid Linux debugger replacement')
        return lock, upstream, definition
    identities = {}
    result = None
    for tag, upstream in lock['releases'].items():
        if target not in upstream['targets']:
            continue
        definition = copy.deepcopy(upstream['targets'][target])
        raw, package = definition['upstream_files'], definition['package']
        validate_records(raw)
        if any(not n.startswith('systemcore/') or r['type'] != 'file' for n, r in raw.items()):
            raise ValueError('Toolchain input must contain regular files under systemcore/')
        excluded = sorted(n for n in raw if n.startswith(FIREWALL_PREFIXES))
        if excluded != sorted(definition['archived_files']) or len(excluded) != len(definition['archived_files']):
            raise ValueError('Toolchain archive policy differs from the reviewed file set')
        archived = set(excluded)
        selected = {n: r for n, r in raw.items() if n not in archived}
        additions = definition['additional_files']
        if any(not n.startswith('systemcore/share/licenses/') and n != FIREWALL_ARCHIVE for n in additions):
            raise ValueError('Unexpected toolchain normalization output')
        validate_ownership([*selected, *additions])
        debugger = definition.get('debugger_files', {})
        if debugger:
            validate_records(debugger)
            if (target != 'linux-x64' or set(debugger) != {GDB, SOURCE_BUNDLE, BUILD_INFO}
                    or GDB not in selected or set(debugger) & set(selected) != {GDB}
                    or set(debugger) & set(additions)
                    or any(record['type'] != 'file' for record in debugger.values())
                    or debugger[GDB]['executable'] != raw[GDB]['executable']
                    or debugger[SOURCE_BUNDLE]['executable'] or debugger[BUILD_INFO]['executable']):
                raise ValueError('Invalid locked Linux debugger replacement')
            validate_ownership([*(name for name in selected if name != GDB), *additions, *debugger])
        package['files'] = selected | additions | debugger
        validate_records(package['files'])
        if (package['id'] != COMPONENT or package['dependencies'] != {}
                or package['executable'] not in selected):
            raise ValueError('Invalid Systemcore compiler component')
        version(package['version'])
        identity = (package['id'], package['version'])
        content = {'package': package, 'source': upstream['source'], 'archive': definition['archive'],
                   'notices': lock['notices']}
        if identity in identities and identities[identity] != content:
            raise ValueError('Same-version toolchain definition differs across releases')
        identities[identity] = content
        if tag == release:
            result = (upstream, definition)
    if result is None:
        raise ValueError('Toolchain release/target is not locked')
    return lock, *result


def prepare_notices(notices, output, cache, *, offline=False):
    """Return a preserved payload tree and bounded, deduplicated review text."""
    aggregate = notices['systemcore']
    source = verified_archive(aggregate['source'], cache, offline=offline)
    result = normalize_notices(source, output, aggregate['source'],
                               expected_unavailable=aggregate['expected_unavailable'])
    review = []
    for name, record in notices['supplemental'].items():
        name = str(safe_path(name))
        source = verified_archive(record, cache, offline=offline)
        destination = Path(output) / 'systemcore/share/licenses' / name
        if destination.exists():
            raise ValueError('Supplemental notice conflicts with the OS notice tree')
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, destination)
        review.append({'name': 'OpenSDK toolchain: ' + name,
                       'text': read_source(output, {'path': destination.relative_to(output).as_posix()}).strip() + '\n'})
    review.extend(result['licenses'])
    unique = {}
    for item in review:
        unique.setdefault(hashlib.sha256(item['text'].encode()).hexdigest(), item)
    licenses = list(unique.values())
    validate_licenses(licenses)
    return licenses


def _copy_member(stream, size, executable, expected, destination):
    if expected is not None and (size != expected['size'] or executable != expected['executable']):
        raise ValueError('Toolchain member size/mode differs from lock')
    checksum = hashlib.sha256()
    remaining = size
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open('wb') as out:
        while chunk := stream.read(min(1024 * 1024, remaining + 1)):
            remaining -= len(chunk)
            if remaining < 0:
                raise ValueError('Toolchain member exceeds its locked size')
            checksum.update(chunk)
            out.write(chunk)
    if remaining or (expected is not None and checksum.hexdigest() != expected['sha256']):
        raise ValueError('Toolchain member content differs from lock')
    destination.chmod(0o755 if executable else 0o644)


def _normalize_archive(archive, definition, target, destination, *, legacy=False):
    """Never extract colliding names, even on a case-sensitive packaging host."""
    raw = definition.get('upstream_files')
    archived = {}
    portable = set()
    destination.mkdir()
    with tempfile.TemporaryDirectory(prefix='.toolchain-archived-', dir=destination.parent) as tmp:
        tmp = Path(tmp)
        seen = set()
        def consume(name, size, executable, stream):
            name = name.removeprefix('./')
            if legacy and not name.startswith('systemcore/'):
                return
            safe_path(name)
            if (not name.startswith('systemcore/') or name in seen
                    or raw is not None and name not in raw):
                raise ValueError('Unexpected or duplicate toolchain member: ' + name)
            seen.add(name)
            # Keep case-colliding firewall headers off the destination filesystem.
            if name.startswith(FIREWALL_PREFIXES):
                output = tmp / str(len(archived))
                archived[name] = (output, size, executable)
            else:
                if name.casefold() in portable:
                    raise ValueError('Conflicting toolchain paths')
                portable.add(name.casefold())
                output = destination / name
            _copy_member(stream, size, executable, raw[name] if raw is not None else None, output)
        if str(archive).endswith('.zip'):
            with zipfile.ZipFile(archive) as src:
                for member in src.infolist():
                    if member.is_dir() or legacy and not member.filename.removeprefix('./').startswith('systemcore/'):
                        continue
                    if ((member.external_attr >> 16) & 0o170000) not in (0, 0o100000):
                        raise ValueError('Toolchain ZIP member must be a regular file')
                    with src.open(member) as stream:
                        consume(member.filename, member.file_size, False, stream)
        else:
            with tarfile.open(archive, 'r|gz') as src:
                for member in src:
                    if member.isdir() or legacy and not member.name.removeprefix('./').startswith('systemcore/'):
                        continue
                    if not member.isfile():
                        raise ValueError('Toolchain TAR member must be a regular file')
                    with src.extractfile(member) as stream:
                        consume(member.name, member.size, target != 'windows-x64' and bool(member.mode & 0o111), stream)
        if raw is not None and seen != set(raw):
            raise ValueError('Toolchain archive omits locked files')
        output = destination / FIREWALL_ARCHIVE
        output.parent.mkdir(parents=True, exist_ok=True)
        with output.open('xb') as out, gzip.GzipFile(filename='', mode='wb', fileobj=out, mtime=0) as zipped:
            with tarfile.open(fileobj=zipped, mode='w', format=tarfile.PAX_FORMAT) as tar:
                for name in sorted(archived):
                    path, size, executable = archived[name]
                    info = tarfile.TarInfo(name)
                    info.size, info.mode = size, 0o755 if executable else 0o644
                    with path.open('rb') as stream:
                        tar.addfile(info, stream)


def normalize(lock_path, release, target, output, cache, *, archive=None, offline=False, legacy_release=None, debugger_inputs=None):
    lock, upstream, definition = release_definition(lock_path, release, target)
    debugger = definition.get('debugger_files', {})
    if bool(debugger) != (debugger_inputs is not None):
        raise ValueError('Supply debugger inputs exactly when the selected recipe requires them')
    if debugger and inventory(debugger_inputs) != debugger:
        raise ValueError('Debugger inputs differ from the locked replacement')
    output = Path(output).resolve()
    if output.exists():
        raise ValueError('Normalized toolchain directory must be new')
    legacy = definition.get('legacy_sources', {}).get(legacy_release) if legacy_release else None
    if legacy_release and legacy is None:
        raise ValueError('Legacy toolchain release is not locked')
    source = verified_archive((legacy or definition)['archive'], cache, archive=archive, offline=offline)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.toolchain-normalize-', dir=output.parent) as tmp:
        tmp = Path(tmp)
        if legacy:
            inner = tmp / ('artifacts.zip' if legacy['artifacts_member'].endswith('.zip') else 'artifacts.tar.gz')
            extract_artifacts(source, legacy, inner)
            source = inner
        tree = tmp / 'tree'
        _normalize_archive(source, definition, target, tree, legacy=bool(legacy))
        notices = tmp / 'notices'
        prepare_notices(lock['notices'], notices, cache, offline=offline)
        for name in inventory(notices):
            dest = tree / name
            if dest.exists():
                raise ValueError('Toolchain payload conflicts with required notices')
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(notices / name, dest)
        # Validate the complete original archive before replacing its debugger;
        # a correct replacement must never hide corrupt upstream compiler bytes.
        if debugger and (not (tree / GDB).is_file() or (tree / BUILD_INFO).exists() or (tree / SOURCE_BUNDLE).exists()):
            raise ValueError('Unexpected original debugger layout')
        for name in debugger:
            dest = tree / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.unlink(missing_ok=True)
            shutil.copy2(Path(debugger_inputs) / name, dest)
        if lock['schema'] == 2:
            # OpenSDK archives and the debugger handoff both start at systemcore/.
            # GradleRIO discovers the installed tree under the OpenSDK tag.
            if prefix := upstream.get('install_prefix'):
                (tree / prefix).mkdir(parents=True)
                (tree / 'systemcore').rename(tree / prefix / 'systemcore')
            bind([definition['package']], inventory(tree))
        elif inventory(tree) != definition['package']['files']:
            raise ValueError('Normalized toolchain differs from the installed-layout lock')
        tree.rename(output)
    return output


def package_inputs(lock_path, release, target, inputs, output, *, revision, season='2027', channel='sdk-development', source_revision=None):
    lock, upstream, definition = release_definition(lock_path, release, target)
    package = definition['package']
    if type(revision) is not int or revision < 1:
        raise ValueError('Publication revision must be positive')
    if source_revision is not None and not re.fullmatch(r'[0-9a-f]{40}|[0-9a-f]{64}', source_revision):
        raise ValueError('Producer source revision must be an immutable commit digest')
    inputs, output = Path(inputs).resolve(), Path(output).resolve()
    if output.exists() or output.is_relative_to(inputs):
        raise ValueError('Package output must be new and outside inputs')
    if lock['schema'] == 2:
        bind([package], inventory(inputs))
    elif inventory(inputs) != package['files']:
        raise ValueError('Producer toolchain inputs differ from the lock')
    system, architecture = binary_architectures(inputs / package['executable'])
    if system != target.split('-')[0] or target.split('-')[1] not in architecture:
        raise ValueError('Toolchain compiler architecture differs from target')
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.toolchain-package-', dir=output.parent) as tmp:
        stage = Path(tmp) / 'release'
        payload = stage / COMPONENT
        shutil.copytree(inputs, payload)
        if inventory(payload) != package['files']:
            raise ValueError('Packaged toolchain differs from lock')
        # Rebuild review text from already verified local notice inputs. No source
        # URLs are contacted in the producer packaging step.
        notice_cache = Path(tmp) / 'notice-cache'
        notice_cache.mkdir()
        aggregate = lock['notices']['systemcore']['source']
        installed = payload / upstream.get('install_prefix', '')
        shutil.copyfile(installed / NOTICE_PREFIX / 'UPSTREAM-NOTICES.txt', notice_cache / aggregate['sha256'])
        for name, record in lock['notices']['supplemental'].items():
            shutil.copyfile(installed / 'systemcore/share/licenses' / str(safe_path(name)), notice_cache / record['sha256'])
        licenses = prepare_notices(lock['notices'], Path(tmp) / 'notices', notice_cache, offline=True)
        spec = {k: package[k] for k in ('id', 'name', 'version', 'dependencies', 'release_date')}
        spec.update(description=package['name'], payload=COMPONENT, licenses=licenses,
                    upstream={**upstream['source'], 'tag': upstream['source'].get('tag', release), 'asset': definition['archive'],
                              'executable': package['executable']},
                    recipe_sha256=hashlib.sha256(canonical(package)).hexdigest())
        if definition.get('debugger_files'):
            spec['upstream']['debugger_files'] = definition['debugger_files']
        atomic_json(stage / 'spec.json', {'publisher':'toolchains', 'target':target, 'season':season,
                    'channel':channel, 'revision':revision, 'archive_format':'tar.gz', 'packages':[spec]})
        atomic_json(stage / 'provenance.json', {'release':release, 'source':upstream['source'],
                    'producer_revision':source_revision, 'recipe_lock_sha256':digest(lock_path), 'target':target})
        stage.rename(output)
    return output / 'spec.json'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('normalize', 'import-legacy', 'package'))
    parser.add_argument('--lock', type=Path, default=Path('packaging/wpilib-toolchain-lock.json'))
    parser.add_argument('--release', default='v2027-6')
    parser.add_argument('--legacy-release')
    parser.add_argument('--target', choices=TARGETS, required=True)
    parser.add_argument('--inputs', type=Path)
    parser.add_argument('--archive', type=Path)
    parser.add_argument('--debugger-inputs', type=Path, help='Exact locked Linux debugger replacement payload')
    parser.add_argument('--cache', type=Path, default=Path('build/upstream-cache'))
    parser.add_argument('--offline', action='store_true')
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--revision', type=int)
    parser.add_argument('--source-revision')
    parser.add_argument('--release-tar', type=Path)
    parser.add_argument('--season', default='2027')
    parser.add_argument('--channel', default='sdk-development')
    args = parser.parse_args()
    if args.action == 'package':
        if args.inputs is None or args.revision is None:
            parser.error('package requires --inputs and --revision')
        spec = package_inputs(args.lock, args.release, args.target, args.inputs, args.output,
                              revision=args.revision, season=args.season, channel=args.channel, source_revision=args.source_revision)
        if args.release_tar:
            release_tar(spec, args.release_tar)
        print(spec)
    else:
        if args.action == 'import-legacy' and not args.legacy_release:
            parser.error('import-legacy requires --legacy-release')
        if args.action == 'normalize' and args.legacy_release:
            parser.error('--legacy-release requires import-legacy')
        print(normalize(args.lock, args.release, args.target, args.output, args.cache,
                        archive=args.archive, offline=args.offline, legacy_release=args.legacy_release,
                        debugger_inputs=args.debugger_inputs))


if __name__ == '__main__':
    main()
