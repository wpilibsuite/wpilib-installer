"""Turn one compact producer recipe into a verified build-local publisher input."""

import json
from pathlib import Path
import tempfile

from . import (
    cpp_packages,
    documentation_packages,
    extension_packages,
    native_tool_packages,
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
    'docs': documentation_packages,
    'guide': static_documentation,
    'python': static_documentation,
}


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
    data = json.loads(Path(lock).read_bytes())
    if data['schema'] != 2:
        raise ValueError('Expected compact producer recipe')
    upstream = data['releases'][release]
    if 'targets' in upstream:
        upstream['targets'] = {target: upstream['targets'][target]}
        definition = upstream['targets'][target]
    else:
        definition = upstream
    if family == 'cpp':
        packages = [definition['package']]
    elif family in ('guide', 'python'):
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
