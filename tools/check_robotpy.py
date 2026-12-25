"""Stage RobotPy beta inputs and check Linux compatibility without the manager."""

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import uuid
import zipfile

from packaging.version import Version

from installer_tooling import producer_recipe, robotpy_packages as recipe
from installer_tooling.common import atomic_json, digest
from installer_tooling.payload import inventory, validate_ownership

REPO = Path(__file__).resolve().parents[1]
LOCK = REPO / 'packaging/wpilib-robotpy-lock.json'
UBUNTU_BASELINE = '26.04'
LINUX_IMAGE = f'wpilib-native-tools-runtime:{UBUNTU_BASELINE}'


def linux_symbols(paths):
    """Cross-check the manylinux floor against actual undefined glibc symbols."""
    imports = {}
    with tempfile.TemporaryDirectory() as tmp:
        binary = Path(tmp) / 'object'
        for filename, path in paths.items():
            with zipfile.ZipFile(path) as wheel:
                for entry in wheel.infolist():
                    if '.so' not in entry.filename:
                        continue
                    with wheel.open(entry) as source:
                        if source.read(4) != b'\x7fELF':
                            continue
                        with binary.open('wb') as output:
                            output.write(b'\x7fELF')
                            shutil.copyfileobj(source, output)
                    symbols = subprocess.check_output(
                        ['readelf', '--wide', '--dyn-syms', binary],
                        text=True,
                        timeout=30,
                        env=dict(os.environ, LC_ALL='C'),
                    )
                    for symbol, minor in re.findall(r'UND\s+(\w+)@GLIBC_2\.(\d+)', symbols):
                        imports.setdefault(int(minor), set()).add(
                            f'{filename}/{entry.filename}: {symbol}'
                        )
    floor = max(imports)
    return {'glibc': f'2.{floor}', 'imports': sorted(imports[floor])}


def check_linux(docker, work):
    # Only the staged payload and probe are visible. The venv, project and all
    # user state are discarded when the network-disabled container exits.
    name = 'wpilib-robotpy-' + uuid.uuid4().hex
    command = [
        docker,
        'run',
        '--rm',
        '--init',
        '--name',
        name,
        '--pull=never',
        '--network=none',
        '--read-only',
        '--user',
        f'{os.getuid()}:{os.getgid()}',
        '--tmpfs',
        '/tmp:exec,size=1g',
        '-e',
        'HOME=/tmp/home',
        '-e',
        'PYTHONDONTWRITEBYTECODE=1',
        '-v',
        f'{work}/inputs:/inputs:ro',
        '-w',
        '/tmp',
        LINUX_IMAGE,
        'xvfb-run',
        '-a',
        '/inputs/payload/robotpy/python/bin/python3',
        '-I',
        '-B',
        '/inputs/robotpy_probe.py',
    ]
    log = work / f'{UBUNTU_BASELINE}.log'
    with log.open('w') as stream:
        try:
            result = subprocess.run(
                command, text=True, stdout=subprocess.PIPE, stderr=stream, timeout=240
            )
        finally:
            subprocess.run(
                [docker, 'rm', '-f', name],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=30,
            )
    if result.returncode:
        raise RuntimeError(
            f'{LINUX_IMAGE} failed: {result.stdout[-2000:]}\n{log.read_text()[-2000:]}'
        )
    return json.loads(result.stdout)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--work', required=True, type=Path)
    parser.add_argument('--cache', type=Path, default=Path('build/upstream-cache'))
    parser.add_argument('--offline', action='store_true', help='Require locally cached inputs')
    parser.add_argument(
        '--all-hosts', action='store_true', help='Also inspect Windows and Mac inputs'
    )
    parser.add_argument('--prepare-only', action='store_true', help='Skip Linux container tests')
    parser.add_argument('--docker', default='docker')
    args = parser.parse_args()
    release = json.loads((REPO / 'packaging/release-composition.json').read_bytes())['release']
    lock = recipe.definition(LOCK, release)
    work = args.work.resolve()
    inputs = work / 'inputs'
    work.mkdir(parents=True, exist_ok=False)
    inputs.mkdir()
    report = {
        'release': release,
        'robotpy_version': lock['robotpy_version'],
        'lock_sha256': digest(LOCK),
        'targets': {},
        'linux': {},
        'components': lock['components'],
    }
    paths = {}
    for name in lock['runtimes'] if args.all_hosts else ('linux-x64', 'systemcore'):
        runtime = lock['runtimes'][name]
        if name not in ('linux-x64', 'systemcore'):
            recipe.inspect_runtime(runtime, name, args.cache, offline=args.offline)
        paths[name], data = recipe.inspect_wheels(lock, name, args.cache, offline=args.offline)
        report['targets'][name] = dict(data, runtime_bytes=runtime['size'])
        print(f"{name}: CPython {data['python']}, {len(paths[name])} wheels", flush=True)
    linux = report['targets']['linux-x64']
    linux['ubuntu_baseline'] = UBUNTU_BASELINE
    linux['native_symbols'] = linux_symbols(paths['linux-x64'])
    print('Linux wheel minimum glibc', linux['minimum_glibc'], linux['native_symbols'])
    if Version(linux['native_symbols']['glibc']) > Version(linux['minimum_glibc']):
        raise ValueError('Linux wheel imports require newer glibc than declared')
    receipt = producer_recipe.generate(
        'robotpy', LOCK, release, 'linux-x64', None, inputs / 'payload',
        args.cache, offline=args.offline,
    )
    report['normalized_sha256'] = json.loads(receipt.read_bytes())['normalized_sha256']
    records = inventory(inputs / 'payload')
    validate_ownership(records)
    report['staged_files'] = len(records)
    report['staged_bytes'] = sum(record.get('size', 0) for record in records.values())
    for script in ('robotpy_probe.py', 'check_tool_windows.py'):
        shutil.copyfile(REPO / 'tools' / script, inputs / script)
    atomic_json(inputs / 'expected.json', report)
    atomic_json(work / 'report.json', report)
    if not args.prepare_only:
        result = check_linux(args.docker, work)
        report['linux'][LINUX_IMAGE] = result
        atomic_json(work / 'report.json', report)
        print(LINUX_IMAGE, result, flush=True)
        if not result['supported']:
            raise RuntimeError(f'RobotPy must run on Ubuntu {UBUNTU_BASELINE}')
    print(work / 'report.json')


if __name__ == '__main__':
    main()
