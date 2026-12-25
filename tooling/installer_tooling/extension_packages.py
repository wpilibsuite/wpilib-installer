"""Pinned beta 1 editor extension fragments with a versioned fixed-root adapter."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import tempfile

from .common import atomic_json, canonical, digest, safe_path, version
from .dependencies import bounds, satisfies
from .legacy_payload import select_legacy_files
from .package_licenses import collect
from .payload import entry, inventory, validate_ownership, validate_records
from .release_archive import extract
from .sdk_packages import TARGETS, extract_artifacts, release_tar, verified_archive


GROUPS = {
    'org.wpilib.vscode.wpilib': ('vscode-wpilib', {'wpilibsuite.vscode-wpilib'}),
    'org.wpilib.vscode.cpp': ('distribution', {'ms-vscode.cpptools'}),
    'org.wpilib.vscode.java': ('distribution', {'redhat.java', 'vscjava.vscode-java-debug', 'vscjava.vscode-java-dependency'}),
}
PYTHON_EXTENSIONS = {
    'ms-python.python': '2026.14.0',
    'ms-python.debugpy': '2026.6.0',
    'detachhead.basedpyright': '1.40.3',
}
PYTHON_COMMANDS = {
    'new': 'New RobotPy Project',
    'setup': 'Set Up RobotPy Environment',
    'interpreter': 'Select Python Interpreter',
    'test': 'Test RobotPy Project',
    'sim': 'Simulate RobotPy Project',
    'debug': 'Debug RobotPy Simulation',
    'deploy': 'Deploy RobotPy Project',
}
MAC_ROOT_BEFORE = 'return path.join(homeDir, ".wpilib", year);'
MAC_ROOT_AFTER = 'return path.join(homeDir, "wpilib", year);'
MAC_SETTINGS = 'def homeRoot = new File(userFolder, "wpilib")'
EDITOR_ADAPTER = Path(__file__).with_name('assets') / 'wpilib_editor_adapter.js'


def extension_root(extension):
    return 'extensions/' + extension['id'] + '-' + extension['installed_version']


def release_definition(lock_path, release, target):
    lock = json.loads(Path(lock_path).read_text())
    if lock.get('schema') != 1 or lock.get('kind') != 'wpilib-editor-extensions-lock' or target not in TARGETS:
        raise ValueError('Unsupported editor extension lock or target')
    identities = {}
    for upstream in lock['releases'].values():
        definition = upstream['targets'][target]
        if definition['wpilib_year_folder'] != '2027':
            raise ValueError('The beta 1 root adapter requires its reviewed release folder')
        groups = dict(GROUPS)
        if definition.get('robotpy'):
            groups['org.wpilib.vscode.python'] = ('distribution', set(PYTHON_EXTENSIONS))
        validate_records(definition['legacy_files'])
        extensions = {}
        for extension in definition['extensions']:
            identity = extension['id']
            if identity in extensions or identity not in set.union(*(value[1] for value in groups.values())):
                raise ValueError('Unexpected or duplicate editor extension')
            safe_path(extension_root(extension))
            archive = extension['archive']
            if (not archive.startswith('vsCodeExtensions/') or not archive.endswith('.vsix')
                    or archive not in definition['legacy_files']):
                raise ValueError('Extension archive is not a locked legacy VSIX')
            for executable in extension['executables']:
                safe_path(executable)
            if target == 'windows-x64' and extension['executables']:
                raise ValueError('Windows extensions cannot declare POSIX executable modes')
            extensions[identity] = extension
        if set(definition['legacy_files']) != {value['archive'] for value in extensions.values()}:
            raise ValueError('Unaccounted extension archive input')
        all_files, components = {}, set()
        for package in definition['packages']:
            component = package['id']
            if component not in groups or component in components:
                raise ValueError('Invalid extension component')
            components.add(component)
            publisher, expected_ids = groups[component]
            if package['publisher'] != publisher or set(package['extensions']) != expected_ids:
                raise ValueError('Wrong extension publisher or incomplete extension set')
            version(package['version'])
            dependencies = package['dependencies']
            expected_dependencies = {'org.wpilib.vscode'} | ({'org.wpilib.jdk'} if component.endswith('.java') else set())
            if set(dependencies) != expected_dependencies:
                raise ValueError('Extensions require their tested editor and Java runtime closure')
            for name, constraint in dependencies.items():
                bounds(constraint)
                if not satisfies(definition['dependency_versions'][name], constraint):
                    raise ValueError('Extension dependency differs from tested closure')
            validate_records(package['files'])
            for name, record in package['files'].items():
                owned = [extensions[item] for item in expected_ids]
                if (name in all_files or record['type'] != 'file' or
                        not any(name == item['archive'] or name.startswith(extension_root(item) + '/') for item in owned)):
                    raise ValueError('Invalid or overlapping extension payload ownership')
                all_files[name] = record
            if not package['license_sources'] or any(source['path'] not in package['files'] for source in package['license_sources']):
                raise ValueError('Extension notices must be retained in their own component')
            identity = (component, package['version'])
            if identity in identities and identities[identity] != package:
                raise ValueError('Same-version extension metadata differs across releases')
            identities[identity] = package
        if components != set(groups) or set(extensions) != set.union(*(v[1] for v in groups.values())):
            raise ValueError('Extension recipe must define all components for this scope')
        validate_ownership(all_files)
    return lock['releases'][release], lock['releases'][release]['targets'][target]


def populate(definition, inputs, output):
    """Lock-authoring primitive; production entry points also compare full inventories."""
    inputs, output = Path(inputs), Path(output)
    output.mkdir()
    for extension in definition['extensions']:
        name = extension['archive']
        if entry(inputs, name) != definition['legacy_files'][name]:
            raise ValueError('Extension VSIX differs from the locked input: ' + name)
        archive = inputs / name
        destination = output / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(archive, destination)
        destination.chmod(0o644)
        with tempfile.TemporaryDirectory(prefix='.vsix-', dir=output.parent) as temporary:
            unpacked = Path(temporary) / 'unpacked'
            extract(archive, unpacked)
            source = unpacked / 'extension'
            if any(record['type'] != 'file' for record in inventory(source).values()):
                raise ValueError('Extension payload contains a link')
            manifest_path = source / 'package.json'
            manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
            if extension['id'] in PYTHON_EXTENSIONS:
                if not definition.get('robotpy') or extension['version'] != PYTHON_EXTENSIONS[extension['id']]:
                    raise ValueError('Unexpected Python editor release')
                if extension['id'] == 'ms-python.python':
                    # Keep the original VSIX. Do not ask the editor to acquire optional
                    # extensions online. The offline package supplies its own providers.
                    if manifest.pop('extensionPack', None) != [
                        'ms-python.vscode-pylance', 'ms-python.debugpy', 'ms-python.vscode-python-envs'
                    ]:
                        raise ValueError('Python extension pack changed')
                    manifest_path.write_bytes(canonical(manifest))
            expected_dependencies = ['ms-python.python'] if extension['id'] == 'ms-python.debugpy' else []
            if (manifest['publisher'] + '.' + manifest['name'] != extension['id']
                    or manifest['version'] != extension['version']
                    or manifest.get('extensionDependencies', []) != expected_dependencies or manifest.get('extensionPack')):
                raise ValueError('Extension identity or dependency closure changed')
            if extension['id'] == 'wpilibsuite.vscode-wpilib':
                if manifest.get('main') != './out/extension':
                    raise ValueError('WPILib activation entry differs from the reviewed beta 1 extension')
                script = source / 'out/extension.js'
                text = script.read_text(encoding='utf-8')
                if text.count(MAC_ROOT_BEFORE) != 1:
                    raise ValueError('WPILib root adapter no longer matches the reviewed beta 1 extension')
                script.write_text(text.replace(MAC_ROOT_BEFORE, MAC_ROOT_AFTER), encoding='utf-8', newline='')
                settings = source / 'resources/gradle/shared/settings.gradle'
                text = settings.read_text(encoding='utf-8')
                # Beta 1's Gradle template already uses the public macOS root.
                if text.count(MAC_SETTINGS) != 1 or "String wpilibYear = '2027'" not in text:
                    raise ValueError('WPILib project template no longer matches the reviewed root adapter')
                manifest['version'] = extension['installed_version']
                manifest['main'] = './installer-integration.js'
                commands = manifest['contributes']['commands']
                if any(item['command'] == 'wpilibcore.startTool' for item in commands):
                    raise ValueError('WPILib already contributes the managed tool command')
                commands.append({'command': 'wpilibcore.startTool', 'category': 'WPILib',
                                 'title': 'Start Tool', 'enablement': 'isWorkspaceTrusted'})
                adapter = EDITOR_ADAPTER.read_bytes()
                if definition.get('robotpy'):
                    commands.extend({
                        'command': 'wpilibcore.robotpy.' + action, 'category': 'WPILib',
                        'title': title, 'enablement': 'isWorkspaceTrusted',
                    } for action, title in PYTHON_COMMANDS.items())
                    hook = b'  const manager = path.join(root,'
                    if adapter.count(hook) != 1:
                        raise ValueError('Unexpected WPILib editor adapter')
                    adapter = adapter.replace(hook, b"  require('./robotpy.js')(context, root, packages);\n" + hook)
                    (source / 'robotpy.js').write_bytes(EDITOR_ADAPTER.with_name('robotpy_editor_adapter.js').read_bytes())
                (source / 'installer-integration.js').write_bytes(adapter)
                manifest['wpilibInstallerIntegration'] = {'revision': 4 if definition.get('robotpy') else 3, 'sourceVersion': extension['version'],
                                                          'sdkFolder': definition['wpilib_year_folder']}
                manifest_path.write_bytes(canonical(manifest))
            elif extension['installed_version'] != extension['version']:
                raise ValueError('Third-party extension versions must remain unchanged')
            for file in source.rglob('*'):
                if file.is_file():
                    file.chmod(0o755 if file.relative_to(source).as_posix() in extension['executables'] else 0o644)
            for name in extension['executables']:
                if not (source / name).is_file():
                    raise ValueError('Locked extension executable is absent')
            target = output / extension_root(extension)
            target.parent.mkdir(parents=True, exist_ok=True)
            source.rename(target)


def normalize(lock_path, release, target, inputs, output):
    _, definition = release_definition(lock_path, release, target)
    inputs, output = Path(inputs).resolve(), Path(output).resolve()
    if output.exists() or output.is_relative_to(inputs):
        raise ValueError('Extension output must be new and outside inputs')
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.extensions-', dir=output.parent) as temporary:
        stage = Path(temporary) / 'normalized'
        populate(definition, inputs, stage)
        if inventory(stage) != {name: record for package in definition['packages'] for name, record in package['files'].items()}:
            raise ValueError('Normalized extension payload differs from its lock')
        stage.rename(output)
    return output


def import_legacy(lock_path, release, target, output, cache, *, archive=None, offline=False):
    _, definition = release_definition(lock_path, release, target)
    output = Path(output).resolve()
    if output.exists():
        raise ValueError('Extension output must be new')
    source = verified_archive(definition['archive'], cache, archive=archive, offline=offline)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.extension-import-', dir=output.parent) as temporary:
        temporary = Path(temporary)
        extract_artifacts(source, definition, temporary / 'artifacts')
        select_legacy_files(temporary / 'artifacts', definition, temporary / 'selected')
        normalize(lock_path, release, target, temporary / 'selected', temporary / 'normalized')
        (temporary / 'normalized').rename(output)
    return output


def package_inputs(lock_path, release, target, inputs, output, *, revision,
                   season='2027', channel='sdk-development', source_revision=None):
    upstream, definition = release_definition(lock_path, release, target)
    if type(revision) is not int or revision < 1:
        raise ValueError('Publication revision must be positive')
    if source_revision is not None and not re.fullmatch('[0-9a-f]{40}|[0-9a-f]{64}', source_revision):
        raise ValueError('Producer revision must be immutable')
    inputs, output = Path(inputs).resolve(), Path(output).resolve()
    expected = {name: record for package in definition['packages'] for name, record in package['files'].items()}
    if output.exists() or output.is_relative_to(inputs) or inventory(inputs) != expected:
        raise ValueError('Extension inputs differ from the lock or output is not new')
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.extension-package-', dir=output.parent) as temporary:
        stage = Path(temporary) / 'release'
        specs = {publisher: [] for publisher, _ in GROUPS.values()}
        for package in definition['packages']:
            payload = stage / package['publisher'] / package['id']
            for name in package['files']:
                destination = payload / name
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(inputs / name, destination)
            if inventory(payload) != package['files']:
                raise ValueError('Extension payload changed during packaging')
            spec = {key: package[key] for key in ('id', 'name', 'version', 'dependencies', 'release_date')}
            spec.update(payload=package['id'], licenses=collect(payload, package['license_sources']),
                        sdk_provenance={'source': upstream['source'], 'definition_sha256': hashlib.sha256(canonical(package)).hexdigest()})
            specs[package['publisher']].append(spec)
        for publisher, packages in specs.items():
            atomic_json(stage / publisher / 'spec.json', {'publisher': publisher, 'target': target, 'season': season,
                        'channel': channel, 'revision': revision, 'archive_format': 'tar.gz', 'packages': packages,
                        'requires_composition': publisher == 'distribution'})
        atomic_json(stage / 'provenance.json', {'release': release, 'source': upstream['source'],
                    'producer_revision': source_revision, 'recipe_lock_sha256': digest(lock_path), 'target': target})
        stage.rename(output)
    return {publisher: output / publisher / 'spec.json' for publisher in specs}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('normalize', 'import-legacy', 'package'))
    parser.add_argument('--lock', type=Path, default=Path('packaging/wpilib-extensions-lock.json'))
    parser.add_argument('--release', required=True)
    parser.add_argument('--target', required=True, choices=TARGETS)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--inputs', type=Path)
    parser.add_argument('--cache', type=Path, default=Path('build/upstream-cache'))
    parser.add_argument('--archive', type=Path)
    parser.add_argument('--offline', action='store_true')
    parser.add_argument('--revision', type=int)
    parser.add_argument('--season', default='2027')
    parser.add_argument('--channel', default='sdk-development')
    parser.add_argument('--source-revision')
    parser.add_argument('--release-tars', action='store_true')
    args = parser.parse_args()
    if args.action == 'import-legacy':
        print(import_legacy(args.lock, args.release, args.target, args.output, args.cache, archive=args.archive, offline=args.offline))
    elif args.inputs is None:
        parser.error('normalize/package require --inputs')
    elif args.action == 'normalize':
        print(normalize(args.lock, args.release, args.target, args.inputs, args.output))
    elif args.revision is None:
        parser.error('package requires --revision')
    else:
        specs = package_inputs(args.lock, args.release, args.target, args.inputs, args.output,
                               revision=args.revision, season=args.season, channel=args.channel, source_revision=args.source_revision)
        for publisher, spec in specs.items():
            if args.release_tars:
                release_tar(spec, args.output / publisher / 'release.tar')
            print(spec)


if __name__ == '__main__':
    main()
