"""Build and verify the locked host and Systemcore RobotPy packages.

The controller has its own Python, wheel tags and environment markers. Never
resolve against the Python running this tool or execute downloaded code here.
"""

from email.parser import BytesParser
from itertools import chain
import json
from pathlib import Path
import re
import shutil
import tarfile
import tempfile
from urllib.parse import unquote, urlsplit
import zipfile

from packaging.requirements import Requirement
from packaging.specifiers import SpecifierSet
from packaging.tags import compatible_tags, cpython_tags, mac_platforms
from packaging.utils import canonicalize_name, parse_wheel_filename
from packaging.version import Version

from .common import safe_path
from .dashboard_packages import binary_architectures
from .release_archive import extract
from .sdk_packages import TARGETS, verified_archive


def definition(path, release):
    lock = json.loads(Path(path).read_bytes())
    targets = {*TARGETS, 'systemcore'}
    if (
        lock['kind'] != 'wpilib-robotpy-inputs'
        or lock['schema'] != 2
        or lock['release'] != release
        or set(lock['runtimes']) != targets
        or set(lock['wheels']) != targets | {'shared', 'hosts', 'macos'}
        or lock['components'] != ['commands2', 'sim']
        or set(lock['targets']) != set(TARGETS)
        or set(lock['versions']) != set(COMPONENTS)
    ):
        raise ValueError('Unexpected RobotPy release, targets or starter components')
    Version(lock['robotpy_version'])
    for record in chain(lock['runtimes'].values(), *lock['wheels'].values()):
        url = urlsplit(record['url'])
        if (
            url.scheme != 'https'
            or not url.hostname
            or url.username is not None
            or url.fragment
            or url.query
            or type(record['size']) is not int
            or record['size'] <= 0
            or not re.fullmatch('[a-f0-9]{64}', record['sha256'])
        ):
            raise ValueError('Invalid RobotPy input pin')
    return lock


def filename(record):
    name = unquote(urlsplit(record['url']).path.rsplit('/', 1)[-1])
    if len(safe_path(name).parts) != 1 or any(c.isspace() for c in name):
        raise ValueError('Expected one RobotPy asset filename')
    return name


def wheels(lock, target):
    groups = ['shared', target]
    if target != 'systemcore':
        groups.append('hosts')
    if target.startswith('macos-'):
        groups.append('macos')
    return [record for group in groups for record in lock['wheels'][group]]


def linux_minimum(records):
    """Use the least restrictive compatible tag per wheel, then the strictest wheel."""
    floors = {}
    for record in records:
        name = filename(record)
        _, _, _, tags = parse_wheel_filename(name)
        choices = []
        for tag in tags:
            if tag.platform == 'any':
                choices.append(0)
            elif tag.platform == 'manylinux2014_x86_64':
                choices.append(17)
            elif match := re.fullmatch(r'manylinux_2_(\d+)_x86_64', tag.platform):
                choices.append(int(match[1]))
        if not choices:
            raise ValueError(f'No Linux x64 manylinux tag for {name}')
        floors[name] = min(choices)
    floor = max(floors.values())
    return floor, sorted(name for name, value in floors.items() if value == floor)


def environment(target, version, linux_floor=None):
    machine, system, platform = {
        'linux-x64': ('x86_64', 'Linux', 'linux'),
        'windows-x64': ('AMD64', 'Windows', 'win32'),
        'macos-x64': ('x86_64', 'Darwin', 'darwin'),
        'macos-arm64': ('arm64', 'Darwin', 'darwin'),
        'systemcore': ('systemcore', 'Linux', 'linux'),
    }[target]
    if platform == 'win32':
        platforms = ['win_amd64']
    elif platform == 'darwin':
        platforms = list(mac_platforms((14, 0), machine))
    else:
        # Match robotpy-installer 2027.1.0b1's _pipstub for the robot.
        robot = target == 'systemcore'
        maximum, arch = (38, 'aarch64') if robot else (linux_floor, 'x86_64')
        platforms = [f'manylinux_2_{i}_{arch}' for i in range(maximum, 16, -1)]
        platforms.append(f'manylinux2014_{arch}')
        if robot:
            platforms.extend(['linux_systemcore', 'linux_aarch64'])
    python = Version(version).release[:2]
    abi = 'cp' + ''.join(map(str, python))
    tags = set(cpython_tags(python, [abi], platforms))
    tags.update(compatible_tags(python, abi, platforms))
    markers = {
        'implementation_name': 'cpython',
        'implementation_version': version,
        'python_full_version': version,
        'python_version': '.'.join(map(str, python)),
        'platform_machine': machine,
        'platform_system': system,
        'platform_python_implementation': 'CPython',
        'sys_platform': platform,
        'os_name': 'nt' if platform == 'win32' else 'posix',
        'platform_release': '',
        'platform_version': '',
    }
    return tags, markers


def check_closure(metadata, markers, requirement):
    """Walk PEP 508 edges, including extras, using only the locked versions."""
    todo = [Requirement(requirement)]
    visited = set()
    while todo:
        req = todo.pop()
        name = canonicalize_name(req.name)
        if req.url or name not in metadata:
            raise ValueError(f'Unresolved offline requirement: {req}')
        msg = metadata[name]
        if not req.specifier.contains(msg['Version'], prereleases=True):
            raise ValueError(f"{req} conflicts with locked {msg['Version']}")
        key = (name, frozenset(req.extras))
        if key in visited:
            continue
        visited.add(key)
        if not req.extras <= set(msg.get_all('Provides-Extra', [])):
            raise ValueError(f'Unknown locked extra for {req}')
        for value in msg.get_all('Requires-Dist', []):
            dep = Requirement(value)
            if dep.marker is None or any(
                dep.marker.evaluate({**markers, 'extra': extra}) for extra in req.extras or {''}
            ):
                todo.append(dep)
    unused = set(metadata) - {name for name, _ in visited}
    if unused:
        raise ValueError(f'Unreachable RobotPy wheels: {sorted(unused)}')


def inspect_wheels(lock, target, cache, *, offline=False):
    records = wheels(lock, target)
    version = lock['runtimes'][target]['version']
    evidence = {'python': version, 'wheel_bytes': sum(r['size'] for r in records)}
    floor = None
    if target == 'linux-x64':
        floor, blockers = linux_minimum(records)
        evidence.update(minimum_glibc=f'2.{floor}', limiting_wheels=blockers)
    supported, markers = environment(target, version, floor)
    metadata, paths = {}, {}
    for record in records:
        file = filename(record)
        name, wheel_version, _, tags = parse_wheel_filename(file)
        if name in metadata or not supported.intersection(tags):
            raise ValueError(f'{target}: duplicate or incompatible wheel {file}')
        path = verified_archive(record, cache, offline=offline)
        with zipfile.ZipFile(path) as wheel:
            entries = [n for n in wheel.namelist() if n.endswith('.dist-info/METADATA')]
            if len(entries) != 1:
                raise ValueError(f'Expected one wheel metadata record in {file}')
            msg = BytesParser().parsebytes(wheel.read(entries[0]), headersonly=True)
        if (
            canonicalize_name(msg['Name']) != name
            or Version(msg['Version']) != wheel_version
            or not SpecifierSet(msg.get('Requires-Python', '')).contains(version)
        ):
            raise ValueError(f'{target}: incompatible wheel metadata in {file}')
        metadata[name] = msg
        paths[file] = path
    extras = ','.join(lock['components'])
    check_closure(metadata, markers, f"robotpy[{extras}]=={lock['robotpy_version']}")
    evidence['packages'] = {name: msg['Version'] for name, msg in metadata.items()}
    return paths, evidence


def inspect_runtime(record, target, cache, *, offline=False):
    archive = verified_archive(record, cache, offline=offline)
    system, arch = ('linux-arm64' if target == 'systemcore' else target).split('-')
    version = Version(record['version'])
    member = (
        'python/python.exe'
        if system == 'windows'
        else f'python/bin/python{version.major}.{version.minor}'
    )
    if not filename(record).startswith(f'cpython-{version}+'):
        raise ValueError(f'{target}: unexpected CPython version')
    with tarfile.open(archive) as tar, tempfile.TemporaryDirectory() as tmp:
        executable = tar.getmember(member)
        if not executable.isfile():
            raise ValueError(f'{target}: missing standalone interpreter')
        binary = Path(tmp) / 'interpreter'
        with tar.extractfile(executable) as src, binary.open('xb') as dst:
            shutil.copyfileobj(src, dst)
        actual, architectures = binary_architectures(binary)
        if actual != system or arch not in architectures:
            raise ValueError(f'{target}: incompatible standalone interpreter')
    return archive


def extract_linux_python(archive, destination):
    # The standalone Linux terminfo tree contains case-colliding aliases.
    # Drop only that tree before the normal portable archive/ownership checks.
    with tempfile.TemporaryDirectory(dir=destination.parent) as tmp:
        filtered = Path(tmp) / 'python.tar'
        with tarfile.open(archive) as src, tarfile.open(filtered, 'w') as out:
            for member in src:
                if member.name.startswith('python/share/terminfo/'):
                    continue
                out.addfile(member, src.extractfile(member) if member.isfile() else None)
        extract(filtered, destination)


def stage_inputs(lock, host, paths, runtimes, destination):
    """Stage only the two runtimes and their separate immutable wheel sets."""
    unpack = extract_linux_python if host == 'linux-x64' else extract
    unpack(runtimes[host], destination)
    target = destination / 'target/systemcore'
    for name, directory in [
        (host, destination / 'host-wheels'),
        ('systemcore', target / 'pip_cache'),
    ]:
        directory.mkdir(parents=True)
        for file, path in paths[name].items():
            shutil.copyfile(path, directory / file)
    (target / 'pkg_cache').mkdir()
    shutil.copyfile(
        runtimes['systemcore'], target / 'pkg_cache' / filename(lock['runtimes']['systemcore'])
    )
    lines = []
    for record in wheels(lock, host):
        name, version, _, _ = parse_wheel_filename(filename(record))
        if name == 'robotpy':
            name += '[' + ','.join(lock['components']) + ']'
        lines.append(f"{name}=={version} --hash=sha256:{record['sha256']}")
    (destination / 'sdk').mkdir()
    (destination / 'sdk/requirements.txt').write_bytes(('\n'.join(sorted(lines)) + '\n').encode())


COMPONENTS = {
    'python': ('RobotPy Python runtime', ['robotpy/python']),
    'sdk': ('RobotPy SDK', ['robotpy/host-wheels', 'robotpy/sdk']),
    'deploy': ('RobotPy Systemcore deployment', ['robotpy/target']),
}
ASSETS = Path(__file__).with_name('assets') / 'robotpy'


def packages(lock, target):
    from .common import version

    previous = {}
    result = []
    for key, (name, roots) in COMPONENTS.items():
        component = 'org.robotpy.' + key
        number = lock['versions'][key]
        version(number)
        pin = lock['targets'][target][key]
        if (set(pin) != {'content_sha256', 'license_source_count'}
                or type(pin['license_source_count']) is not int or pin['license_source_count'] <= 0):
            raise ValueError('Invalid RobotPy component pin: ' + key)
        result.append({
            'id': component, 'publisher': 'robotpy', 'name': name, 'version': number,
            'dependencies': previous, 'release_date': lock['release_date'],
            'provenance': {'robotpy': lock['robotpy_version'], 'release': lock['release']},
            'roots': roots, **pin,
        })
        previous = {component: {'exact': number}}
    return result


def populate(lock, target, tree, cache, *, offline):
    """Build an immutable payload. Only a user-requested project setup runs pip."""
    from .common import atomic_json

    root = tree / 'robotpy'
    tree.mkdir()
    runtimes, paths = {}, {}
    for name in (target, 'systemcore'):
        runtimes[name] = inspect_runtime(lock['runtimes'][name], name, cache, offline=offline)
        paths[name], _ = inspect_wheels(lock, name, cache, offline=offline)
    stage_inputs(lock, target, paths, runtimes, root)
    sdk = root / 'sdk'
    windows = target == 'windows-x64'
    script = 'robotpy.cmd' if windows else 'robotpy'
    for name in (script, 'robotpy_project.py', 'starter/robot.py', 'starter/tests/test_robot.py'):
        output = sdk / name
        output.parent.mkdir(exist_ok=True, parents=True)
        text = (ASSETS / name).read_text(encoding='utf-8')
        output.write_text(text, encoding='utf-8', newline='\r\n' if name.endswith('.cmd') else '\n')
    if not windows:
        (sdk / script).chmod(0o755)
    (sdk / 'starter/.gitignore').write_bytes(b'.venv*/\n__pycache__/\n.pytest_cache/\n*.wpilog\n')
    starter = {key: lock[key] for key in ('robotpy_version', 'components')}
    (sdk / 'starter/pyproject.toml').write_bytes((
        '[tool.robotpy]\n' + ''.join(f'{key} = {json.dumps(v)}\n' for key, v in starter.items())
        + 'requires = []\n'
    ).encode())
    runtime = lock['runtimes']['systemcore']
    atomic_json(sdk / 'sdk.json', {
        **starter, 'sdk_version': lock['versions']['sdk'],
        'target_version': list(Version(runtime['version']).release),
        'target_files': {
            'pkg_cache/' + filename(runtime): runtime['sha256'],
            **{'pip_cache/' + filename(w): w['sha256'] for w in wheels(lock, 'systemcore')},
        },
    })
    deploy = root / 'target/systemcore'
    for directory in (sdk, deploy):
        for name, notice in lock['notices'].items():
            safe_path(name)
            (directory / f'LICENSE-{name}.txt').write_bytes(notice['text'].encode())
    with tarfile.open(runtimes['systemcore']) as tar:
        member = 'python/lib/python' + '.'.join(runtime['version'].split('.')[:2]) + '/LICENSE.txt'
        with tar.extractfile(member) as license_file:
            (deploy / 'LICENSE-python.txt').write_bytes(license_file.read())
    if windows:
        # Windows file inventories carry no POSIX executable bits, even in cross-builds.
        for path in root.rglob('*'):
            if path.is_file():
                path.chmod(0o644)


def release_definition(path, release, target):
    from .payload import validate_records, validate_ownership
    from .recipe_inventory import verify_content

    data = json.loads(Path(path).read_bytes())
    if data['kind'] != 'wpilib-robotpy-receipt' or data['schema'] != 1:
        raise ValueError('Expected a normalized RobotPy receipt')
    lock = data['inputs']
    if lock['release'] != release or target != data['target']:
        raise ValueError('Wrong RobotPy release or host')
    expected = packages(lock, target)
    if len(data['packages']) != len(expected):
        raise ValueError('Incomplete RobotPy package chain')
    names = []
    for package, pin in zip(data['packages'], expected):
        records = package['files']
        validate_records(records)
        verify_content(pin, records)
        roots = pin.pop('roots')
        pin.pop('content_sha256')
        count = pin.pop('license_source_count')
        if (any(package[k] != v for k, v in pin.items())
                or any(not any(n.startswith(r + '/') for r in roots) for n in records)
                or len(package['license_sources']) != count
                or any(s['path'] not in records for s in package['license_sources'])):
            raise ValueError('RobotPy dependencies, notices or ownership differ from the lock')
        names.extend(records)
    validate_ownership(names)
    return {'source': release}, data


def package_inputs(lock_path, release, target, inputs, output, *, revision,
                   season='2027', channel='sdk-development'):
    from .sdk_packages import package_validated

    upstream, data = release_definition(lock_path, release, target)
    return package_validated(lock_path, release, target, inputs, output, upstream, data,
                             publisher='robotpy', revision=revision, season=season,
                             channel=channel, source_revision=None)
