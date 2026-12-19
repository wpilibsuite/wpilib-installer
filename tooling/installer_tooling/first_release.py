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
    if len(ids) != 24 or len(set(ids)) != 24 or len(value['publishers']) != 9:
        raise ValueError(
            'First release requires exactly 24 components and 9 publishers'
        )
    if set(value['profiles']) != {
        'cpp',
        'java',
        'tools',
        'cpp-cli',
        'java-cli',
        'documentation',
        'full',
    }:
        raise ValueError('First-release profiles differ from the approved scope')
    if set(value['profiles']['full']) != set(ids) or any(
        name.startswith('org.robotpy.') for name in ids
    ):
        raise ValueError(
            'First-release scope must include all components and exclude RobotPy workloads'
        )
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
