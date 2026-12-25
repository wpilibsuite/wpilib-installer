"""Assemble complete publisher handoffs from reviewed, pinned producer artifacts.

There is deliberately no legacy-installer import or floating dependency resolver
in this entry point. Maven downloads are recorded at build time. Other inputs carry archive pins
and reviewed normalized package digests. Preparation never receives production secrets.
"""

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
from urllib.parse import urlsplit

from . import (
    cpp_packages,
    dashboard_packages,
    documentation_packages,
    editor_packages,
    extension_packages,
    first_release,
    native_tool_packages,
    robotpy_packages,
    sdk_packages,
    static_documentation,
    toolchain_packages,
    training_packages,
)
from . import maven_inputs, producer_recipe
from .common import atomic_json, digest, safe_path
from .payload import inventory
from .release_archive import extract

FAMILIES = {
    'sdk',
    'cpp',
    'training',
    'tools',
    'docs',
    'guide',
    'python',
    'extensions',
    'compiler',
    'editor',
    'elastic',
    'advantagescope',
}
RUNNERS = {
    'linux-x64': 'ubuntu-24.04',
    'windows-x64': 'windows-2025',
    'macos-x64': 'macos-15-intel',
    'macos-arm64': 'macos-15',
}
PUBLISHERS = {
    'distribution',
    'gradlerio',
    'core',
    'toolchains',
    'vscode-wpilib',
    'frc-docs',
    'robotpy',
    'elastic',
    'advantagescope',
}


def contained(root, name):
    if not isinstance(name, str) or any(ord(c) < 32 for c in name):
        raise ValueError('Release paths cannot contain control characters')
    root = Path(root).resolve()
    path = root / str(safe_path(name))
    if not path.resolve().is_relative_to(root) or path.is_symlink():
        raise ValueError('Release input escapes its checkout')
    return path


def pin(value):
    if value.get('maven') is True:
        maven_inputs.validate(value)
        return
    parsed = urlsplit(value['url'])
    if (
        parsed.scheme != 'https'
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.fragment
        or type(value['size']) is not int
        or value['size'] <= 0
        or not re.fullmatch('[0-9a-f]{64}', value['sha256'])
    ):
        raise ValueError(
            'Producer artifacts require HTTPS, positive size and SHA-256 pins'
        )
    if re.search(
        r'(wpilibinstaller|/WPILib_(?:Linux|Windows|macOS))', parsed.path, re.I
    ):
        raise ValueError('Use producer artifacts, not a legacy installer distribution')


def materialize(sources, output, cache, *, offline=False, evidence=None):
    """Map regular objects or selected archive subtrees into a recipe input tree.

    Each mapping is explicit. No overlay wins, archive scripts are never run, and
    links must still be contained after remapping. ZIP/TAR extraction uses the
    same defensive reader as publisher handoffs.
    """
    output = Path(output)
    if output.exists() or not sources:
        raise ValueError('Producer input tree must be new and have pinned sources')
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(
        prefix='.producer-inputs-', dir=output.parent
    ) as tmp:
        tmp = Path(tmp)
        stage = tmp / 'tree'
        stage.mkdir()
        namespace = {}
        directories = {}

        def copy(source, name):
            name = str(safe_path(name))
            folded = name.casefold()
            if folded in namespace:
                raise ValueError('Duplicate producer destination: ' + name)
            # Explicit parent/child collisions must fail on every host filesystem.
            if folded in directories:
                raise ValueError('Overlapping producer destinations: ' + name)
            parts = name.split('/')
            for length in range(1, len(parts)):
                parent = '/'.join(parts[:length])
                if parent.casefold() in namespace:
                    raise ValueError('Overlapping producer destinations: ' + name)
                if directories.setdefault(parent.casefold(), parent) != parent:
                    raise ValueError('Ambiguous producer directory casing: ' + name)
            namespace[folded] = name
            dest = stage / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            if source.is_symlink():
                os.symlink(os.readlink(source), dest)
            else:
                shutil.copy2(source, dest)

        for index, record in enumerate(sources):
            pin(record)
            if record.get('maven') is True:
                resolved = maven_inputs.resolve(record, cache, offline=offline)
                if evidence is not None:
                    if evidence.setdefault(record['url'], resolved) != resolved:
                        raise ValueError(
                            'Maven artifact changed during build: ' + record['url']
                        )
                archive = Path(cache) / resolved['sha256']
            else:
                archive = sdk_packages.verified_archive(record, cache, offline=offline)
            if record['format'] == 'file':
                copy(archive, record['destination'])
                (stage / record['destination']).chmod(
                    0o755 if record.get('executable', False) else 0o644
                )
            elif record['format'] == 'archive':
                unpacked = tmp / str(index)
                if extract(
                    archive, unpacked, exclude_members=record.get('exclude_members', ())
                ):
                    raise ValueError(
                        'Producer metadata needs a recipe-specific adapter'
                    )
                for selection in record['select']:
                    member, destination = selection['member'], selection['destination']
                    source = unpacked if member == '.' else contained(unpacked, member)
                    if source.is_dir():
                        records = inventory(source)
                        selected = selection.get('files', list(records))
                        if (
                            not selected
                            or len(set(selected)) != len(selected)
                            or not set(selected) <= set(records)
                        ):
                            raise ValueError(
                                'Archive selection must name existing, unique files'
                            )
                        for name in sorted(
                            selected, key=lambda n: (source / n).is_symlink()
                        ):
                            copy(
                                source / name,
                                (
                                    name
                                    if destination == '.'
                                    else destination + '/' + name
                                ),
                            )
                    elif source.is_file() and not source.is_symlink():
                        copy(source, destination)
                    else:
                        raise ValueError(
                            'Missing or linked archive selection: ' + member
                        )
            else:
                raise ValueError('Producer artifact format must be file or archive')
        inventory(stage)
        stage.rename(output)
    return output


def definition(root, manifest, *, tag=None):
    path = contained(root, manifest)
    value = json.loads(path.read_text())
    # Reuse the exact reviewed first-release sources without duplicating their pins.
    if value.get('kind') == 'wpilib-robotpy-release':
        overlay = value
        base = contained(root, overlay['base'])
        if overlay.get('schema') != 1 or digest(base) != overlay['base_sha256']:
            raise ValueError('RobotPy release requires the reviewed base manifest')
        value = json.loads(base.read_bytes())
        value['composition'] = overlay['composition']
        for selected in value['targets'].values():
            recipes = selected['recipes']
            recipes['robotpy'] = overlay['robotpy']
            recipes['python'] = overlay['python']
            recipes['extensions']['lock'] = overlay['extension_lock']
            recipes['extensions']['sources'].extend(overlay['extension_sources'])
            for publisher in ('distribution', 'robotpy', 'vscode-wpilib'):
                selected['publishers'][publisher]['revision'] += 1
    if value.get('schema') != 1 or value.get('kind') != 'wpilib-coordinated-release':
        raise ValueError('Unsupported coordinated release manifest')
    catalog = first_release.definition(contained(root, value['composition']))
    if catalog['kind'] != 'wpilib-release-composition':
        raise ValueError('Coordinated releases require a producer release composition')
    if set(catalog['publishers']) != PUBLISHERS:
        raise ValueError(
            'Coordinated release differs from the approved publisher split'
        )
    if tag is not None and catalog['release'] != tag:
        raise ValueError('Installer tag differs from the reviewed composition release')
    if not re.fullmatch('[a-zA-Z0-9][a-zA-Z0-9._-]*', value['channel']):
        raise ValueError('Invalid release channel')
    if set(value['targets']) != set(RUNNERS):
        raise ValueError('Coordinated releases must define all four targets')
    for target, selected in value['targets'].items():
        expanded = catalog.get('scope') == 'robotpy'
        if set(selected['recipes']) != FAMILIES | ({'robotpy'} if expanded else set()):
            raise ValueError('Coordinated release must supply every recipe family')
        if expanded:
            recipes = selected['recipes']
            release = catalog['release']
            inputs = robotpy_packages.definition(contained(root, recipes['robotpy']['lock']), release)
            docs = json.loads(contained(root, recipes['python']['lock']).read_bytes())
            api = docs['releases'][release]['packages']['python']
            if (recipes['robotpy']['release'] != release or recipes['python']['release'] != release
                    or api['provenance']['robotpy_version'] != inputs['robotpy_version']
                    or api['provenance']['producer_asset']['sha256'] != recipes['python']['sources'][0]['sha256']
                    or any(catalog['versions'][target][pkg['id']] != pkg['version']
                           for pkg in robotpy_packages.packages(inputs, target))):
                raise ValueError('RobotPy packages, bindings and API documentation must match')
        if set(selected['publishers']) != set(catalog['publishers']):
            raise ValueError(
                'Coordinated release must allocate every publisher revision'
            )
        for publisher, config in selected['publishers'].items():
            if type(config['revision']) is not int or config['revision'] < 1:
                raise ValueError('Publisher revisions must be positive integers')
            # Paths are reviewed with the release; do not require secrets/configs
            # to exist just to build a development bundle.
            safe_path(config['publication_config'])
            if type(config.get('initialize', False)) is not bool:
                raise ValueError('Publisher initialization must be an explicit boolean')
        maven_inputs.expand(value, target, selected['recipes'])
        for family, recipe in selected['recipes'].items():
            _validate_recipe(root, target, family, recipe)
    return value, catalog


def _validate_recipe(root, target, family, recipe):
    """Check source declarations before any recipe downloads or build work."""
    contained(root, recipe['lock']).read_bytes()
    if not isinstance(recipe['release'], str) or not recipe['release']:
        raise ValueError('Every recipe needs an exact release selector')
    for source in recipe.get('sources', []):
        pin(source)
    if family not in {
        'compiler',
        'robotpy',
        'editor',
        'elastic',
        'advantagescope',
    } and not recipe.get('sources'):
        raise ValueError('Missing pinned producer artifacts: ' + family)
    if family in {'editor', 'elastic', 'advantagescope', 'robotpy'} and recipe.get('sources'):
        raise ValueError('This recipe uses artifact pins from its lock: ' + family)
    if 'debugger_source' in recipe:
        if family != 'compiler' or target != 'linux-x64' or recipe.get('sources'):
            raise ValueError(
                'A source-built debugger is supported only for the Linux compiler recipe'
            )
        debugger_source(root, recipe['debugger_source'])


def debugger_source(root, source):
    from .gdb_rebuild import RECIPE_FILES

    if source.get('recipe') != 'packaging/toolchains/linux-gdb' or set(
        source['files']
    ) != set((*RECIPE_FILES, 'LICENSE.md')):
        raise ValueError('Unsupported debugger source recipe')
    for name, expected in source['files'].items():
        path = name if name == 'LICENSE.md' else source['recipe'] + '/' + name
        if digest(contained(root, path)) != expected:
            raise ValueError(
                'Debugger source recipe differs from release manifest: ' + name
            )


def matrix(root, manifest, *, tag=None):
    """Build CI jobs from the reviewed scope; tag jobs also need live-feed configs."""
    release, composition = definition(root, manifest, tag=tag)
    if tag is not None:
        for target, selected in release['targets'].items():
            for publisher, config in selected['publishers'].items():
                publication(
                    root,
                    config['publication_config'],
                    publisher,
                    target,
                    composition['season'],
                    release['channel'],
                )

    build_jobs = [
        {'target': target, 'runner': runner} for target, runner in RUNNERS.items()
    ]
    publish_jobs = []
    for target, selected in release['targets'].items():
        for publisher, config in selected['publishers'].items():
            publish_jobs.append(
                {
                    'target': target,
                    'publisher': publisher,
                    'artifact': f'publisher-{target}-{publisher}',
                    'environment': f'publisher-{publisher}',
                    'initialize': config.get('initialize', False),
                    'publication_config': config['publication_config'],
                }
            )
    linux_compiler = release['targets']['linux-x64']['recipes']['compiler']
    return {
        'build': {'include': build_jobs},
        'publish': {'include': publish_jobs},
        'release': composition['release'],
        'debugger': 'debugger_source' in linux_compiler,
    }


def publication(root, config_path, publisher, target, season, channel):
    """Fail before secret-bearing jobs if a release would omit either replica."""
    config = json.loads(contained(root, config_path).read_text())
    suffix = '/'.join((season, channel, target, publisher))
    primary, backup = config['storage'], config['replica_storage']
    if (
        config['publisher'] != publisher
        or primary['type'] != 's3'
        or backup['type'] != 'artifactory'
        or primary['public_url'].rstrip('/')
        != 'https://packages.wpilib.org/installer/' + suffix
        or backup['public_url'].rstrip('/')
        != 'https://frcmaven.wpi.edu/installer/' + suffix
    ):
        raise ValueError(
            'Release publication must use its matching R2 and Artifactory feeds'
        )
    source = json.loads(contained(root, config['source']).read_text())
    if (source['target'], source['season'], source['channel']) != (
        target,
        season,
        channel,
    ):
        raise ValueError(
            'Release publication bootstrap scope differs from its packages'
        )


def prepare(
    root, manifest, target, output, cache, *, offline=False, debugger_inputs=None
):
    release_plan, composition = definition(root, manifest)
    output, cache = Path(output).resolve(), Path(cache).resolve()
    if output.exists():
        raise ValueError('Release workspace must be new')
    target_plan = release_plan['targets'][target]
    source_debugger = target_plan['recipes']['compiler'].get('debugger_source')
    if bool(source_debugger) != (debugger_inputs is not None):
        raise ValueError(
            'Supply --debugger-inputs exactly when the manifest declares a source-built debugger'
        )
    revisions = {
        publisher: config['revision']
        for publisher, config in target_plan['publishers'].items()
    }
    fragments = []
    maven_artifacts = {}
    package_digests = {}
    output.mkdir(parents=True)
    package_scope = {
        'season': composition['season'],
        'channel': release_plan['channel'],
    }
    for family, recipe in target_plan['recipes'].items():
        lock, release = contained(root, recipe['lock']), recipe['release']
        fragment = output / 'fragments' / family
        package_options = {**package_scope, 'revision': 1}
        raw = (
            materialize(
                recipe['sources'],
                output / 'raw' / family,
                cache,
                offline=offline,
                evidence=maven_artifacts,
            )
            if recipe.get('sources')
            else None
        )
        normalized = output / 'normalized' / family
        if family in producer_recipe.MODULES:
            lock = producer_recipe.generate(
                family, lock, release, target, raw, normalized, cache, offline=offline
            )
            package_digests.update(json.loads(lock.read_bytes())['normalized_sha256'])
        if family == 'sdk':
            specs = [
                sdk_packages.package_inputs(
                    lock,
                    release,
                    target,
                    normalized,
                    fragment / publisher,
                    publisher=publisher,
                    **package_options,
                )
                for publisher in sdk_packages.PUBLISHERS
            ]
        elif family in {'cpp', 'training', 'extensions', 'robotpy'}:
            module = {
                'cpp': cpp_packages,
                'robotpy': robotpy_packages,
                'training': training_packages,
                'extensions': extension_packages,
            }[family]
            result = module.package_inputs(
                lock, release, target, normalized, fragment, **package_options
            )
            specs = list(result.values()) if family == 'extensions' else [result]
        elif family == 'tools':
            specs = [
                native_tool_packages.package_inputs(
                    lock, release, target, normalized, fragment, **package_options
                )
            ]
        elif family == 'docs':
            specs = [
                documentation_packages.package_inputs(
                    lock, release, target, normalized, fragment, **package_options
                )
            ]
        elif family in {'guide', 'python'}:
            specs = [
                static_documentation.package_inputs(
                    lock,
                    release,
                    family,
                    target,
                    normalized,
                    fragment,
                    **package_options,
                )
            ]
        elif family == 'compiler':
            # The normalizer checks all three debugger output files against the
            # installed-layout lock, in addition to the source recipe pins above.
            toolchain_packages.normalize(
                lock,
                release,
                target,
                normalized,
                cache,
                offline=offline,
                debugger_inputs=debugger_inputs if source_debugger else raw,
            )
            specs = [
                toolchain_packages.package_inputs(
                    lock, release, target, normalized, fragment, **package_options
                )
            ]
        elif family == 'editor':
            from .external_assets import acquire

            _, editor_recipe, _, _ = editor_packages.definition(lock, release, target)
            descriptor = editor_recipe['external_archive']
            editor = acquire(
                descriptor,
                {k: descriptor[k] for k in ('size', 'sha256')},
                cache,
                online=not offline,
            )
            specs = [
                editor_packages.package_archive(
                    lock, release, target, editor, fragment, **package_options
                )
            ]
            atomic_json(output / 'editor.json', descriptor)
        else:
            # download() rechecks pinned bytes even on cache hits. Precheck cache
            # explicitly in offline mode, including the license object.
            locked = json.loads(lock.read_text())['publishers'][family]
            pinned = next(
                recipe for recipe in locked['releases'] if recipe['tag'] == release
            )
            for record in (pinned['assets'][target], pinned['license']):
                pin(record)
                sdk_packages.verified_archive(record, cache, offline=offline)
            specs = [
                dashboard_packages.package_release(
                    lock, family, target, release, fragment, cache, **package_options
                )
            ]
        for spec in specs:
            data = json.loads(spec.read_text())
            for package in data['packages']:
                if package['id'] not in package_digests:
                    records = package.get('file_records') or inventory(
                        spec.parent / package['payload']
                    )
                    package_digests[package['id']] = producer_recipe.content_digest(
                        records
                    )
            data['revision'] = revisions[data['publisher']]
            atomic_json(spec, data)
            fragments.append(spec)
        if raw:
            shutil.rmtree(raw)
        if normalized.exists():
            shutil.rmtree(normalized)
    catalog_path = first_release.compose_release(
        contained(root, release_plan['composition']), fragments, output / 'composed'
    )
    shutil.copyfile(catalog_path, output / 'catalog.json')
    for publisher in composition['publishers']:
        spec = output / 'composed' / publisher / 'spec.json'
        atomic_json(
            spec.parent / 'release-inputs.json',
            {
                'manifest_sha256': digest(contained(root, manifest)),
                'manifest': json.loads(contained(root, manifest).read_bytes()),
                'resolved_recipes': target_plan['recipes'],
                'maven_artifacts': maven_artifacts,
                'normalized_sha256': package_digests,
                'composition_sha256': digest(
                    contained(root, release_plan['composition'])
                ),
                'recipe_locks': {
                    recipe['lock']: digest(contained(root, recipe['lock']))
                    for recipe in target_plan['recipes'].values()
                },
            },
        )
        sdk_packages.release_tar(spec, output / 'handoffs' / publisher / 'release.tar')
    shutil.rmtree(output / 'fragments')
    return catalog_path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('matrix', 'prepare', 'normalize'))
    parser.add_argument('--root', type=Path, default=Path('.'))
    parser.add_argument('--manifest', required=True)
    parser.add_argument('--tag')
    parser.add_argument('--family', choices=tuple(producer_recipe.MODULES))
    parser.add_argument('--target', choices=tuple(RUNNERS))
    parser.add_argument('--output', type=Path)
    parser.add_argument('--cache', type=Path, default=Path('build/upstream-cache'))
    parser.add_argument('--offline', action='store_true')
    parser.add_argument('--debugger-inputs', type=Path)
    args = parser.parse_args()
    if args.action == 'matrix':
        print(json.dumps(matrix(args.root, args.manifest, tag=args.tag)))
    elif args.action == 'normalize':
        if not args.family or not args.target or not args.output:
            parser.error('normalize requires --family, --target and --output')
        manifest, _ = definition(args.root, args.manifest, tag=args.tag)
        recipe = manifest['targets'][args.target]['recipes'][args.family]
        args.output.mkdir(parents=True)
        evidence = {}
        with tempfile.TemporaryDirectory(dir=args.output) as tmp:
            raw = materialize(
                recipe['sources'],
                Path(tmp) / 'raw',
                args.cache,
                offline=args.offline,
                evidence=evidence,
            ) if recipe.get('sources') else None
            receipt = producer_recipe.generate(
                args.family,
                contained(args.root, recipe['lock']),
                recipe['release'],
                args.target,
                raw,
                args.output / args.family,
                args.cache,
                offline=args.offline,
            )
        atomic_json(args.output / 'maven-artifacts.json', evidence)
        print(receipt)
    else:
        if not args.target or not args.output:
            parser.error('prepare requires --target and --output')
        print(
            prepare(
                args.root,
                args.manifest,
                args.target,
                args.output,
                args.cache,
                offline=args.offline,
                debugger_inputs=args.debugger_inputs,
            )
        )


if __name__ == '__main__':
    main()
