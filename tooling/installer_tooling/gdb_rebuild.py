"""Build a source-pinned Linux debugger without a host Python dependency."""
from __future__ import annotations

import argparse
import gzip
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
import tempfile
from urllib.parse import urlsplit
import uuid

from .common import atomic_json, digest
from .dashboard_packages import binary_architectures
from .payload import inventory
from .release_archive import extract
from .sdk_packages import verified_archive

RECIPE = Path('packaging/toolchains/linux-gdb')
GDB = 'systemcore/bin/aarch64-systemcore2027-linux-gnu-gdb'
SOURCE_BUNDLE = 'systemcore/share/sources/systemcore-gdb-17.2.tar.gz'
BUILD_INFO = 'systemcore/share/build-info/systemcore-gdb.json'
SOURCE_NAMES = frozenset(('gdb-17.2.tar.gz', 'gmp-6.3.0.tar.bz2',
                          'mpfr-4.1.0.tar.bz2', 'expat-2.8.1.tar.gz'))
RECIPE_FILES = ('source-lock.json', 'build.sh', 'Dockerfile', 'README.md')
RUNTIME_LIBRARIES = frozenset(('libstdc++.so.6', 'libm.so.6', 'libgcc_s.so.1', 'libc.so.6'))


def read_lock(path):
    """This recipe deliberately supports one reviewed source/version combination."""
    lock = json.loads(Path(path).read_text())
    if (lock.get('kind') != 'wpilib-linux-gdb-source-lock' or lock.get('schema') != 1
            or type(lock.get('source_date_epoch')) is not int
            or not 0 < lock['source_date_epoch'] < 2**32
            or not re.fullmatch(r'[a-f0-9]{40}', lock.get('upstream_commit', ''))
            or set(lock.get('sources', {})) != SOURCE_NAMES):
        raise ValueError('Unsupported debugger source lock')
    for name, record in lock['sources'].items():
        url = urlsplit(record['url'])
        if (url.scheme != 'https' or not url.hostname or url.username or url.password
                or url.query or url.fragment or not url.path.endswith('/' + name)
                or type(record.get('size')) is not int or not 0 < record['size'] < 100_000_000
                or not re.fullmatch(r'[a-f0-9]{64}', record.get('sha256', ''))):
            raise ValueError('Invalid pinned debugger source')
    return lock


def validate_runtime(configuration, dynamic):
    needed = set(re.findall(r'\(NEEDED\).*?\[([^\]]+)\]', dynamic))
    if not needed or not needed <= RUNTIME_LIBRARIES:
        raise ValueError('Debugger has an unexpected dynamic runtime dependency')
    if not re.search(r'\(FLAGS_1\).*\bPIE\b', dynamic) or re.search(r'\((?:RPATH|RUNPATH|TEXTREL)\)', dynamic):
        raise ValueError('Debugger must remain PIE without private runtime search paths or text relocations')
    if ('--without-python' not in configuration or '--with-python=' in configuration
            or '--with-expat' not in configuration):
        raise ValueError('Debugger feature configuration differs from the recipe')
    return sorted(needed)


def extract_source(archive, destination):
    """Keep upstream generated-file ordering after the hardened extraction pass.

    The payload extractor intentionally ignores timestamps. Source releases use
    them to decide whether configure/Makefile files need autotools regeneration.
    Restore metadata only after every path and link has passed that extractor.
    """
    extract(archive, destination)
    with tarfile.open(archive) as stream:
        for member in stream.getmembers():
            # Make follows the timestamp of a link's target. Do not touch link
            # metadata or request l-utimes, which Python 3.12 lacks on Windows.
            # The extractor has rejected file/symlink ancestors for these paths.
            if member.issym():
                continue
            path = Path(destination) / member.name.rstrip('/')
            os.utime(path, (member.mtime, member.mtime))


def write_tar(destination, members, *, epoch=0, compress=False):
    """Stable source handoffs exclude host paths, timestamps, owners and modes."""
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open('xb') as raw:
        from contextlib import nullcontext
        with (gzip.GzipFile(filename='', mode='wb', fileobj=raw, mtime=epoch)
              if compress else nullcontext(raw)) as stream:
            with tarfile.open(fileobj=stream, mode='w', format=tarfile.PAX_FORMAT) as tar:
                for name, (path, executable) in sorted(members.items()):
                    info = tarfile.TarInfo(name)
                    info.size, info.mtime = path.stat().st_size, epoch
                    info.mode = 0o755 if executable else 0o644
                    with path.open('rb') as source:
                        tar.addfile(info, source)


def collect_output(work, recipe, sources, output, report):
    """Only a complete, checked candidate becomes a consumable output directory."""
    lock = read_lock(recipe / 'source-lock.json')
    binary = work / 'stage/tmp/frc/bin' / Path(GDB).name
    if binary_architectures(binary) != ('linux', {'x64'}):
        raise ValueError('Debugger must be a Linux x64 executable')
    configuration = (work / 'logs/configuration.txt').read_text()
    libraries = validate_runtime(configuration, (work / 'logs/dynamic.txt').read_text())
    # Verify source files again at handoff time, after the compiler has finished.
    for name, record in lock['sources'].items():
        verified_archive(record, sources, archive=sources / name, offline=True)
    output = Path(output)
    if output.exists():
        raise ValueError('Debugger output directory must be new')
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.gdb-output-', dir=output.parent) as temporary:
        stage = Path(temporary) / 'release'
        payload = stage / 'payload'
        destination = payload / GDB
        destination.parent.mkdir(parents=True)
        shutil.copyfile(binary, destination)
        destination.chmod(0o755)
        members = {'sources/' + name: (sources / name, False) for name in lock['sources']}
        members.update({'recipe/' + name: (recipe / name, name == 'build.sh') for name in RECIPE_FILES})
        members['recipe/LICENSE.md'] = (recipe / 'LICENSE.md', False)
        write_tar(payload / SOURCE_BUNDLE, members, epoch=lock['source_date_epoch'], compress=True)
        atomic_json(payload / BUILD_INFO, {
            'kind': 'wpilib-linux-gdb-build', 'schema': 1,
            'upstream_commit': lock['upstream_commit'], 'target': 'aarch64-linux-gnu',
            'host': 'linux-x64', 'python': False, 'runtime_libraries': libraries,
            'source_lock_sha256': digest(recipe / 'source-lock.json'),
            'recipe_files': {name: digest(recipe / name) for name in (*RECIPE_FILES, 'LICENSE.md')},
            'debugger_sha256': digest(destination), 'source_bundle_sha256': digest(payload / SOURCE_BUNDLE),
        })
        records = inventory(payload)
        atomic_json(stage / 'inventory.json', records)
        atomic_json(stage / 'build-report.json', {**report, 'configuration': configuration,
                    'payload': records, 'source_lock_sha256': digest(recipe / 'source-lock.json')})
        write_tar(stage / 'debugger.tar', {name: (payload / name, record['executable'])
                                         for name, record in records.items()})
        stage.rename(output)
    return output


def build(work, output, cache, *, recipe=RECIPE, image='wpilib-gdb-builder:22.04', offline=False, jobs=4):
    if os.name != 'posix' or not 1 <= jobs <= 8:
        raise ValueError('Debugger build requires a Linux Docker host and 1–8 jobs')
    recipe = Path(recipe).resolve()
    lock = read_lock(recipe / 'source-lock.json')
    work, output = Path(work).resolve(), Path(output).resolve()
    if work.exists() or output.exists() or output.is_relative_to(work) or work.is_relative_to(output):
        raise ValueError('Debugger work and output directories must be new and separate')
    work.mkdir(parents=True)
    (work / 'home').mkdir()
    (work / 'logs').mkdir()
    sources, unpacked, copy = work / 'sources', work / 'unpacked', work / 'recipe'
    sources.mkdir()
    unpacked.mkdir()
    copy.mkdir()
    for name in RECIPE_FILES:
        shutil.copyfile(recipe / name, copy / name)
    shutil.copyfile(recipe.parents[2] / 'LICENSE.md', copy / 'LICENSE.md')
    for name, record in lock['sources'].items():
        archive = verified_archive(record, cache, offline=offline)
        shutil.copyfile(archive, sources / name)
        # Each official archive has one source directory. Reuse the same strict
        # extractor as publisher handoffs; do not relax it for source packages.
        with tempfile.TemporaryDirectory(prefix='.source-', dir=work) as temporary:
            tree = Path(temporary) / 'tree'
            extract_source(archive, tree)
            entries = list(tree.iterdir())
            expected = name.removesuffix('.tar.gz').removesuffix('.tar.bz2')
            if len(entries) != 1 or entries[0].name != expected or not entries[0].is_dir():
                raise ValueError('Unexpected debugger source directory')
            entries[0].rename(unpacked / expected)
    inspected = json.loads(subprocess.check_output(['docker', 'image', 'inspect', image], text=True, timeout=30))[0]
    if inspected['Os'] != 'linux' or inspected['Architecture'] != 'amd64':
        raise ValueError('Debugger builder must be a Linux amd64 image')
    name = 'wpilib-gdb-build-' + uuid.uuid4().hex
    try:
        with (work / 'logs/build.log').open('w') as log:
            subprocess.run(['docker', 'run', '--rm', '--pull', 'never', '--name', name,
                            '--network', 'none', '--user', f'{os.getuid()}:{os.getgid()}',
                            '-e', 'HOME=/work/home', '-v', f'{work}:/work', '-v', f'{copy}:/recipe:ro',
                            inspected['Id'], 'bash', '/recipe/build.sh', str(jobs)],
                           stdout=log, stderr=subprocess.STDOUT, check=True, timeout=3600)
    finally:
        # A killed Docker CLI does not stop its daemon-owned container.
        subprocess.run(['docker', 'rm', '-f', name], stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, timeout=30, check=False)
    return collect_output(work, copy, sources, output, {
        'builder_image': inspected['Id'], 'builder_reference': image,
        'builder_repo_digests': inspected.get('RepoDigests', []),
        'packages': (work / 'logs/build-packages.txt').read_text(),
        'network': 'none', 'jobs': jobs,
    })



def stage_candidate(sdk, debugger, output, *, lock_path='packaging/wpilib-toolchain-lock.json', release='v2027-6'):
    """Overlay only the checked debugger onto an intact locked compiler candidate.

    This deliberately emits no publisher specification. A new package lock and
    version must be reviewed before the candidate can enter a publisher feed.
    """
    from .toolchain_packages import release_definition

    sdk, debugger, output = (Path(path).resolve() for path in (sdk, debugger, output))
    if output.exists() or output.is_relative_to(sdk) or output.is_relative_to(debugger):
        raise ValueError('Debugger candidate output must be new and separate')
    from .recipe_inventory import verify_content
    _, upstream, definition = release_definition(lock_path, release, 'linux-x64')
    prefix = upstream.get('install_prefix', '')
    package = definition['package']
    expected = inventory(sdk)
    if 'content_sha256' in package:
        verify_content(package, expected)
    elif expected != package['files']:
        raise ValueError('Original compiler differs from the locked package')
    payload = debugger / 'payload'
    records = inventory(payload)
    if (set(records) != {GDB, SOURCE_BUNDLE, BUILD_INFO}
            or any(record['type'] != 'file' for record in records.values())
            or records != json.loads((debugger / 'inventory.json').read_text())):
        raise ValueError('Debugger handoff has unexpected or changed payload files')
    manifest = json.loads((payload / BUILD_INFO).read_text())
    if (manifest.get('kind') != 'wpilib-linux-gdb-build' or manifest.get('schema') != 1
            or manifest.get('host') != 'linux-x64' or manifest.get('python') is not False
            or manifest.get('debugger_sha256') != digest(payload / GDB)
            or manifest.get('source_bundle_sha256') != digest(payload / SOURCE_BUNDLE)
            or binary_architectures(payload / GDB) != ('linux', {'x64'})):
        raise ValueError('Debugger handoff identity differs from its manifest')
    if prefix + SOURCE_BUNDLE in expected or prefix + BUILD_INFO in expected or prefix + GDB not in expected:
        raise ValueError('Debugger overlay conflicts with the original package')
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.gdb-candidate-', dir=output.parent) as temporary:
        tree = Path(temporary) / 'sdk'
        shutil.copytree(sdk, tree, symlinks=True)
        for name in records:
            destination = tree / prefix / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.unlink(missing_ok=True)
            shutil.copy2(payload / name, destination)
        if inventory(tree) != expected | {prefix + name: record for name, record in records.items()}:
            raise ValueError('Compiler candidate changed outside the debugger overlay')
        tree.rename(output)
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--work', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--cache', type=Path, default=Path('build/upstream-cache'))
    parser.add_argument('--recipe', type=Path, default=RECIPE)
    parser.add_argument('--image', default='wpilib-gdb-builder:22.04')
    parser.add_argument('--offline', action='store_true')
    parser.add_argument('--jobs', type=int, choices=range(1, 9), default=4)
    args = parser.parse_args()
    print(build(args.work, args.output, args.cache, recipe=args.recipe,
                image=args.image, offline=args.offline, jobs=args.jobs))


if __name__ == '__main__':
    main()
