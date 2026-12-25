"""Compose the approved first-release component set without production credentials.

Inputs are real recipe handoffs. This gate verifies their combined ownership,
resolved dependency closure, profiles and publisher split before composing each
complete snapshot. It does not authorize a deployment or invent production keys.
"""

import argparse
import json
from pathlib import Path
import tempfile

from .common import atomic_json, digest
from .common import version
from .sdk_packages import TARGETS
from .dependencies import satisfies
from .payload import inventory
from .release_composition import compose
from .repository import validate_packages


PYTHON_ROOTS = {
    'org.robotpy.deploy', 'org.wpilib.vscode.wpilib', 'org.wpilib.vscode.python',
    'org.wpilib.docs.guide', 'org.wpilib.docs.python',
}
ROBOTPY = {'org.robotpy.python', 'org.robotpy.sdk', 'org.robotpy.deploy'}


def definition(path):
    value = json.loads(Path(path).read_text())
    from .common import safe_path

    if (value.get('kind') != 'wpilib-release-composition' or value.get('schema') != 1
            or not value.get('release') or not value.get('season')):
        raise ValueError('Unsupported release composition')
    folder = str(safe_path(value['wpilib_year_folder']))
    if '/' in folder:
        raise ValueError('Installation year folder must be a single path segment')
    ids = [name for names in value['publishers'].values() for name in names]
    scope = value.get('scope', 'first')
    if scope not in ('first', 'robotpy'):
        raise ValueError('Unknown release composition scope')
    expanded = scope == 'robotpy'
    count = 28 if expanded else 24
    if len(ids) != count or len(set(ids)) != count or len(value['publishers']) != 9:
        raise ValueError(f'Release requires exactly {count} components and 9 publishers')
    profiles = value['profiles']
    names = {
        'cpp',
        'java',
        'tools',
        'cpp-cli',
        'java-cli',
        'documentation',
        'full',
    }
    if expanded:
        names.update(('python', 'python-cli'))
        if (set(profiles.get('python', [])) != PYTHON_ROOTS
                or profiles.get('python-cli') != ['org.robotpy.deploy']
                or set(value['publishers'].get('robotpy', [])) != ROBOTPY | {'org.wpilib.docs.python'}
                or 'org.wpilib.vscode.python' not in value['publishers'].get('distribution', [])
                or set(profiles['tools']).intersection(PYTHON_ROOTS)
                or set(profiles['documentation']) & ROBOTPY):
            raise ValueError('Unexpected RobotPy publishers or profile roots')
    elif any(name.startswith('org.robotpy.') or name == 'org.wpilib.vscode.python' for name in ids):
        raise ValueError('First-release scope must exclude RobotPy workloads')
    if set(profiles) != names or set(profiles['full']) != set(ids):
        raise ValueError('Release profiles differ from the approved scope')
    for roots in value['profiles'].values():
        if not roots or len(set(roots)) != len(roots) or not set(roots) <= set(ids):
            raise ValueError('Unknown or duplicated profile root')
    if set(value['versions']) != set(TARGETS):
        raise ValueError('First-release versions must cover every supported target')
    for versions in value['versions'].values():
        if set(versions) != set(ids):
            raise ValueError(
                'Every first-release component requires a concrete version'
            )
        for actual in versions.values():
            version(actual)
    return value


def inspect(config, spec_paths):
    expected = {
        name: publisher
        for publisher, names in config['publishers'].items()
        for name in names
    }
    packages, groups, coordinates = {}, {key: [] for key in config['publishers']}, None
    for raw in spec_paths:
        path = Path(raw).resolve()
        spec = json.loads(path.read_text())
        publisher = spec['publisher']
        if publisher not in groups:
            raise ValueError('Unexpected first-release publisher: ' + publisher)
        scope = {key: spec[key] for key in ('target', 'season', 'channel')}
        if coordinates is not None and scope != coordinates:
            raise ValueError('First-release fragments have different scopes')
        coordinates = scope
        if scope['target'] not in config['versions']:
            raise ValueError('Unsupported first-release target')
        groups[publisher].append(path)
        for package in spec['packages']:
            name = package['id']
            if name in packages or expected.get(name) != publisher:
                raise ValueError('Duplicate component or wrong publisher: ' + name)
            if package['version'] != config['versions'][scope['target']][name]:
                raise ValueError(
                    'Component differs from its reviewed first-release version: ' + name
                )
            if 'external_archive' in package:
                records = package['file_records']
            else:
                from .common import safe_path

                payload = path.parent / str(safe_path(package['payload']))
                if not payload.resolve().is_relative_to(path.parent):
                    raise ValueError('Recipe payload escapes its handoff')
                records = inventory(payload)
            packages[name] = dict(
                package, file_records=records, owned_files=sorted(records)
            )
    if set(packages) != set(expected):
        raise ValueError(
            'Incomplete first-release component set: '
            + ', '.join(sorted(set(expected) - set(packages)))
        )
    if coordinates['season'] != config['season']:
        raise ValueError('First-release season differs from its configuration')
    validate_packages(list(packages.values()), set(expected))
    for package in packages.values():
        for dependency, constraint in package.get('dependencies', {}).items():
            if dependency not in packages or not satisfies(
                packages[dependency]['version'], constraint
            ):
                raise ValueError(
                    'Unresolved release dependency: '
                    + package['id']
                    + ' -> '
                    + dependency
                )

    def closure(roots):
        selected = set()

        def visit(name, ancestors):
            if name in ancestors:
                raise ValueError('Cyclic release dependency')
            if name in selected:
                return
            for dependency in packages[name].get('dependencies', {}):
                visit(dependency, ancestors | {name})
            selected.add(name)

        for name in roots:
            visit(name, set())
        return sorted(selected)

    profiles = {name: closure(roots) for name, roots in config['profiles'].items()}
    if config.get('scope') == 'robotpy':
        for component, dependency in [
            ('org.robotpy.python', None),
            ('org.robotpy.sdk', 'org.robotpy.python'),
            ('org.robotpy.deploy', 'org.robotpy.sdk'),
            ('org.wpilib.vscode.python', 'org.wpilib.vscode'),
        ]:
            expected_deps = {dependency: {'exact': packages[dependency]['version']}} if dependency else {}
            if packages[component].get('dependencies', {}) != expected_deps:
                raise ValueError('Unexpected RobotPy dependency chain: ' + component)
        python = ROBOTPY | PYTHON_ROOTS | {'org.wpilib.vscode'}
        combined = set().union(*(profiles[k] for k in ('java', 'cpp', 'python', 'tools')))
        if (set(profiles['python']) != python or set(profiles['python-cli']) != ROBOTPY
                or set(profiles['tools']) != set(config['profiles']['tools'])
                or len(python | set(profiles['tools'])) != 15
                or combined != set(packages) - {'org.wpilib.support.xrp', 'org.wpilib.support.romi'}
                or set(profiles['documentation']) != {n for n in packages if n.startswith('org.wpilib.docs.')}):
            raise ValueError('Unexpected expanded workload closure')
    # Every component must be checked for cycles even when not a workload default.
    closure(packages)
    return groups, packages, coordinates, profiles


def compose_release(config_path, spec_paths, output):
    config = definition(config_path)
    groups, packages, coordinates, profiles = inspect(config, spec_paths)
    output = Path(output).resolve()
    if output.exists() or any(
        output.is_relative_to(path.parent)
        for group in groups.values()
        for path in group
    ):
        raise ValueError('First-release output must be new and outside its inputs')
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(
        prefix='.first-release-', dir=output.parent
    ) as temporary:
        stage = Path(temporary) / 'release'
        for publisher, paths in groups.items():
            compose(paths, stage / publisher, config['publishers'][publisher])
        atomic_json(
            stage / 'catalog.json',
            {
                'schema': 1,
                'kind': 'first-release-catalog',
                **coordinates,
                'source_release': config['release'],
                'wpilib_year_folder': config['wpilib_year_folder'],
                'profiles': config['profiles'],
                'profile_closures': profiles,
                'publishers': config['publishers'],
                'versions': {
                    name: package['version'] for name, package in packages.items()
                },
                'composition_sha256': digest(config_path),
                'inputs': [
                    {'sha256': digest(path), 'publisher': publisher}
                    for publisher, paths in groups.items()
                    for path in paths
                ],
            },
        )
        stage.rename(output)
    return output / 'catalog.json'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        '--config', type=Path, default=Path('packaging/release-composition.json')
    )
    parser.add_argument('--spec', type=Path, action='append', required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    print(compose_release(args.config, args.spec, args.output))


if __name__ == '__main__':
    main()
