"""Turn one compact producer recipe into a verified build-local publisher input."""

import json
from pathlib import Path
import tempfile

from . import (
    cpp_packages,
    documentation_packages,
    extension_packages,
    native_tool_packages,
    package_licenses,
    robotpy_packages,
    sdk_packages,
    static_documentation,
    training_packages,
)
from .common import atomic_json, digest, safe_path
from .payload import inventory
from .recipe_inventory import bind, content_digest

MODULES = {
    'cpp': cpp_packages,
    'training': training_packages,
    'extensions': extension_packages,
    'tools': native_tool_packages,
    'sdk': sdk_packages,
    'robotpy': robotpy_packages,
    'docs': documentation_packages,
    'guide': static_documentation,
    'python': static_documentation,
}


def expand_sdk(upstream, definition):
    """Apply shared ownership and the reviewed Gradle closure to one host."""
    for package in definition['packages']:
        package['roots'] = upstream['roots'][package['id']]
    host = definition.pop('host_classifier')
    resolution = upstream['resolution']
    definition['resolution'] = dict(
        resolution,
        artifacts=sorted(
            name.replace('{host}', host) for name in resolution['artifacts']
        ),
    )


def notice_texts(inputs, cache, *, offline):
    texts = {}
    for source in inputs:
        if (
            not source['url'].startswith('https://')
            or not 0 < source['size'] <= package_licenses.MAX_TEXT
        ):
            raise ValueError('Invalid upstream notice input')
        archive = sdk_packages.verified_archive(source, cache, offline=offline)
        text = archive.read_bytes().decode('utf-8')
        for name in source['destinations']:
            safe_path(name)
            if not name.startswith('licenses/') or name in texts:
                raise ValueError('Unexpected or duplicate upstream notice: ' + name)
            texts[name] = text
    return texts


def bind_notices(tree, packages, encodings):
    """Discover only owned notices, preserving reviewed decoding exceptions."""
    overrides = {
        (item['path'], item.get('member')): item['encoding'] for item in encodings
    }
    for package in packages:
        sources = package_licenses.discover(tree, package['files'])
        if not sources or len(sources) != package.pop('license_source_count'):
            raise ValueError(
                f"Review changed notice inventory for {package['id']}: found {len(sources)}"
            )
        for source in sources:
            key = source['path'], source.get('member')
            if key in overrides:
                source['encoding'] = overrides.pop(key)
        package['license_sources'] = sources
    if overrides:
        raise ValueError('License encoding override has no matching notice')


def populate(family, definition, raw, tree, target, cache, offline):
    if family == 'sdk':
        sdk_packages.normalize_modes(raw, target)
        sdk_packages.populate(definition, raw, tree, target)
    elif family in ('cpp', 'training', 'extensions'):
        records = inventory(raw)
        if any(v['type'] != 'file' for v in records.values()):
            raise ValueError('Expected regular producer inputs')
        definition['legacy_files'] = records
        if family == 'extensions':
            for extension in definition['extensions']:
                safe_path(extension['archive'])
                safe_path(extension_packages.extension_root(extension))
            extension_packages.populate(definition, raw, tree)
        else:
            for name in definition['texts']:
                safe_path(name)
                if name in records:
                    raise ValueError('Notice collides with producer input')
            MODULES[family]._normalize(definition, raw, tree)
    elif family == 'tools':
        if 'runtime_names' in definition:
            runtime = {
                'tools/' + name: record
                for name, record in inventory(raw / 'runtime').items()
            }
            if sorted(runtime) != definition.pop('runtime_names') or any(
                record['type'] != 'file' for record in runtime.values()
            ):
                raise ValueError('Unexpected Windows runtime files')
            definition['runtime_files'] = runtime
        for package in definition['packages']:
            safe_path(package['id'].removeprefix('org.wpilib.'))
            safe_path(package['executable'])
            archive = raw / Path(package['archive_member']).name
            package['archive'] = {
                'size': archive.stat().st_size,
                'sha256': digest(archive),
            }
        native_tool_packages.populate(definition, target, raw, tree)
    elif family == 'docs':
        runtime = sdk_packages.verified_archive(
            definition['mathjax'], cache, offline=offline
        )
        documentation_packages._normalize(definition, raw, tree, runtime)
    else:
        names = ['mathjax3'] if family == 'guide' else ['mathjax4', 'mathjax4-font']
        archives = {
            name: sdk_packages.verified_archive(
                definition['runtimes'][name], cache, offline=offline
            )
            for name in names
        }
        static_documentation._normalize(definition, family, raw, tree, archives)


def generate(family, lock, release, target, raw, output, cache, *, offline=False):
    """Only promote the tree after ownership, content, license and dependency checks."""
    if family == 'robotpy':
        return generate_robotpy(lock, release, target, output, cache, offline=offline)
    data = json.loads(Path(lock).read_bytes())
    if data['schema'] != 2:
        raise ValueError('Expected compact producer recipe')
    upstream = data['releases'][release]
    if 'targets' in upstream:
        upstream['targets'] = {target: upstream['targets'][target]}
        definition = upstream['targets'][target]
    else:
        definition = upstream
    if family == 'sdk':
        expand_sdk(upstream, definition)
    if family in ('sdk', 'cpp'):
        definition['texts'] = notice_texts(
            upstream['notice_inputs'], cache, offline=offline
        )
    if family == 'cpp':
        packages = [definition['package']]
    elif family in ('guide', 'python'):
        # Only the selected site has a normalized inventory in this handoff.
        definition['packages'] = {family: definition['packages'][family]}
        packages = [definition['packages'][family]]
    else:
        packages = definition['packages']
    maven_ids = set()
    for package in packages:
        maven = family in ('cpp', 'training', 'tools', 'docs') or (
            family == 'sdk'
            and package['id'] not in ('org.wpilib.jdk', 'org.wpilib.gradle')
        )
        if maven:
            maven_ids.add(package['id'])
        if maven != (package.get('content_source') == 'maven'):
            raise ValueError('Unexpected package content source: ' + package['id'])
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists() or output.resolve().is_relative_to(Path(raw).resolve()):
        raise ValueError('Expected fresh normalized producer directory')
    receipt = output.with_suffix('.json')
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        tree = Path(tmp) / 'tree'
        populate(family, definition, raw, tree, target, cache, offline)
        bind(packages, inventory(tree), maven_ids=maven_ids)
        if family in ('sdk', 'cpp'):
            bind_notices(tree, packages, upstream.get('license_encodings', []))
        # Publisher adapters consume the same expanded records as the signed handoff.
        data.update(
            schema=1,
            releases={release: upstream},
            normalized_sha256={p['id']: content_digest(p['files']) for p in packages},
        )
        staged = Path(tmp) / 'inventory.json'
        atomic_json(staged, data)
        args = (
            ()
            if family == 'docs'
            else (family if family in ('guide', 'python') else target,)
        )
        MODULES[family].release_definition(staged, release, *args)
        staged.replace(receipt)
        tree.rename(output)
    return receipt


def generate_robotpy(lock, release, target, output, cache, *, offline):
    inputs = robotpy_packages.definition(lock, release)
    packages = robotpy_packages.packages(inputs, target)
    output = Path(output)
    receipt = output.with_suffix('.json')
    if output.exists() or receipt.exists():
        raise ValueError('Expected a fresh RobotPy output directory and receipt')
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        tree = Path(tmp) / 'tree'
        robotpy_packages.populate(inputs, target, tree, cache, offline=offline)
        bind(packages, inventory(tree))
        bind_notices(tree, packages, [])
        for package in packages:
            if not package_licenses.collect(tree, package['license_sources']):
                raise ValueError('Missing RobotPy package notices')
        staged = Path(tmp) / 'inventory.json'
        atomic_json(staged, {
            'kind': 'wpilib-robotpy-receipt', 'schema': 1, 'inputs': inputs, 'target': target,
            'packages': packages,
            'normalized_sha256': {p['id']: content_digest(p['files']) for p in packages},
        })
        robotpy_packages.release_definition(staged, release, target)
        staged.replace(receipt)
        tree.rename(output)
    return receipt
