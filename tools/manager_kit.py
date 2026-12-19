"""Assemble a relinkable source kit from a native CI application and its evidence."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import tempfile
import zipfile

from installer_tooling.common import safe_path
from installer_tooling.manager_sources import source_artifacts
from tools.client_provenance import canonical, digest
from tools.collect_debian_sources import verify as verify_debian
from tools import graphics_sources
from tools.manager_native_assets import asset_identity
from tools.manager_source_archive import verify as verify_tree
from tools.prepare_manager_sources import prepare, safe_name, select_recipes, upstream_name
from tools.relink_manager import payloads
from tools.worker_distribution import validate as validate_worker

TOOLS = Path(__file__).resolve().parent
EVIDENCE = ('manager-source.tar', 'manager-provenance.json', 'manager-sbom.cdx.json')
MATERIALS = {
    'README.md': TOOLS / 'manager-kit.md',
    'relink_manager.py': TOOLS / 'relink_manager.py',
    'rebuild_ifw.py': TOOLS / 'rebuild_ifw.py',
    'ifw-rebuild.Dockerfile': TOOLS.parent / '.github/containers/ifw-rebuild.Dockerfile',
    'evidence/dependencies.json': TOOLS / 'manager-dependencies.json',
}


def package_index(bom, packages, records):
    """Account for each resolved input without claiming that all ship untrimmed."""
    expected = {(x['name'], x['version']): x['hashes'] for x in bom['components']
                if x['bom-ref'].startswith('pkg:nuget/')}
    if len(expected) != sum(x['bom-ref'].startswith('pkg:nuget/') for x in bom['components']):
        raise ValueError('Duplicate NuGet component')
    result = {}
    for p in packages:
        if p['id'] in result:
            raise ValueError('Duplicate NuGet package')
        if expected.pop((p['id'], p['version']), None) != [{'alg': 'SHA-512', 'content': p['sha512']}]:
            raise ValueError('NuGet package does not match BOM: ' + p['id'])
        if p['needs_source_notice_review'] or not (p['notice_files'] or p['source_notices']):
            raise ValueError('Missing notice for ' + p['id'])
        revision = p['repository']['commit']
        if revision not in records:
            raise ValueError('Missing source for ' + p['id'])
        result[p['id']] = {'version': p['version'], 'license': p['license'], 'archive_sha512': p['archive_sha512'],
                           'source': 'dependencies/' + records[revision]['file'],
                           'notices': 'notices/nuget-notices/' + p['path']}
    if expected:
        raise ValueError('Incomplete NuGet notice inventory')
    return result


def compiler_id(target):
    rid = target.replace('macos-', 'osx-').replace('windows-', 'win-')
    return 'runtime.' + rid + '.Microsoft.DotNet.ILCompiler'


def native_index(work, target, packages, assets):
    """Map the delivered native files to their package or build inputs."""
    index = {}
    rid = 'osx' if target.startswith('macos-') else target.replace('windows-', 'win-')
    libraries = {Path(record['member']).name: (name, record) for name, record in assets.items()
                 if record['member'].startswith('runtimes/' + rid + '/native/')}
    if not libraries:
        raise ValueError('Missing graphics asset pins')
    compiler = compiler_id(target)
    if compiler not in packages:
        raise ValueError('Missing target NativeAOT compiler')
    index['public:launcher'] = ['manager/source.tar', compiler, 'notices/nativeaot/']
    ubuntu = {}
    if target == 'linux-x64':
        for role, inventory in [('private', 'OpenSSL-source-packages.json'), ('runtime', 'source-packages.json')]:
            with zipfile.ZipFile(work / (role + '.zip')) as archive:
                for name, entry in json.loads(archive.read(inventory))['files'].items():
                    record = [entry['source_package'], entry['source_version']]
                    index[role + ':' + name] = record
                    ubuntu[entry['sha256']] = record
    with zipfile.ZipFile(work / 'worker.zip') as worker:
        for name in worker.namelist():
            if Path(name).name.lower() in ('engine', 'engine.exe'):
                index['worker:' + name] = ['evidence/ifw-inventory.json', 'notices/qt-notices/inventory.json']
    with zipfile.ZipFile(work / 'private.zip') as private:
        for name in private.namelist():
            path = Path(name)
            key = 'private:' + name
            if key in index:
                continue
            if path.stem == 'wpilib-client':
                index[key] = ['manager/source.tar', compiler, 'notices/nativeaot/', 'evidence/dependencies.json']
            elif path.stem == 'libAvaloniaNative':
                index[key] = ['notices/avalonia-notices/build-source.json']
            elif path.name in libraries:
                package, pin = libraries.pop(path.name)
                if (packages.get(package, {}).get('archive_sha512') != pin['archive_sha512']
                        or asset_identity(private.read(name), rid) != pin['identity']):
                    raise ValueError('Native payload differs from NuGet input: ' + name)
                index[key] = [package, pin['member']]
            elif name.startswith('x11-compat/'):
                index[key] = ubuntu[hashlib.sha256(private.read(name)).hexdigest()]
            elif path.suffix in ('.dll', '.exe', '.dylib', '.so') or '.so.' in path.name:
                raise ValueError('Unmapped native library: ' + name)
    if libraries:
        raise ValueError('Missing graphics libraries: ' + ', '.join(sorted(libraries)))
    return index


def release_checks(source_built):
    checks = []
    if not source_built:
        checks.append('Confirm changes and static link inputs for the prebuilt Qt/IFW worker')
    checks.extend(['Test local relinking with the final release application',
                   'Verify authenticated public delivery of the matching application and source kit on both replicas'])
    return checks


def add_materials(bundle, target, manifest, *, work, cache, bom):
    lock = TOOLS / 'manager-dependencies.json'
    dependencies = json.loads(lock.read_bytes())
    records = {r['revision']: r for r in dependencies['sources']}
    if dependencies['schema'] != 1 or len(records) != len(dependencies['sources']):
        raise ValueError('Invalid dependency source pins')
    for name, source in MATERIALS.items():
        bundle.file(name, source)
    bundle.file('evidence/bootstrap.json', work / 'bootstrap.json')
    with zipfile.ZipFile(work / 'private.zip') as archive:
        for item in archive.infolist():
            name = item.filename.removeprefix('WPILib Client.app/Contents/Resources/')
            if name.endswith(('-LICENSE.txt', '-NOTICE.txt')) or '-notices/' in name:
                safe_path(name)
                bundle.data('notices/' + name, archive.read(item))
        prefix = 'WPILib Client.app/Contents/Resources/' if target.startswith('macos-') else ''
        source_built = 'source_build' in json.loads(archive.read(prefix + 'ifw-notices/inventory.json'))
        packages = json.loads(archive.read(prefix + 'nuget-notices/inventory.json'))['packages']
        resolved = package_index(bom, packages, records)
        check_package_notices(packages, bundle.files)
        av = json.loads(archive.read(prefix + 'avalonia-notices/source-lock.json'))
        tuf = json.loads(archive.read(prefix + 'tuf-notices/source-lock.json'))
        if (any(c not in records for c in (av['commit'], *av['submodules'].values(), tuf['commit']))
                or records[tuf['commit']]['sha256'] != tuf['archive_sha256']):
            raise ValueError('Missing pinned Avalonia or TUF source')
    # The SDK restores this pack outside the project.assets.json package list.
    pack = dependencies['runtime_packs'][target]
    compiler = resolved[compiler_id(target)]
    if (compiler['version'] != pack['version']
            or compiler['source'] != 'dependencies/' + records[pack['revision']]['file']):
        raise ValueError('NativeAOT runtime and compiler differ')
    path = cache / safe_name(pack['file'])
    if path.is_symlink() or path.stat().st_size != pack['size'] or digest(path) != pack['sha256']:
        raise ValueError('Incorrect NativeAOT runtime pack')
    with zipfile.ZipFile(path) as runtime:
        for name in pack['notices']:
            bundle.data('notices/nativeaot/' + safe_name(name), runtime.read(name))
    for entry in records.values():
        if not graphics_sources.included(entry, target):
            continue
        name = safe_name(entry['file'])
        bundle.file('dependencies/' + name, cache / name, entry['sha256'], entry['size'])
        graphics_sources.add_graphics(bundle, cache, entry, records)
    if target == 'linux-x64':
        with zipfile.ZipFile(work / 'runtime.zip') as archive:
            for name in archive.namelist():
                if name.startswith('licenses/'):
                    safe_path(name)
                    bundle.data('notices/ubuntu/' + name[9:], archive.read(name))
            for info in json.loads(archive.read('source-packages.json'))['files'].values():
                package = info['binary_package'].split(':')[0]
                if 'notices/ubuntu/' + package + '.copyright' not in bundle.files:
                    raise ValueError('Missing Ubuntu notice for ' + package)
        for name, sha in dependencies['ubuntu_licenses'].items():
            bundle.file('notices/common-licenses/' + safe_name(name), cache / name, sha)
    index = {'resolved_packages': resolved,
             'native_files': native_index(work, target, resolved, dependencies['native_assets'])}
    bundle.data('evidence/attribution.json', canonical(index) + b'\n')
    manifest.update(scope='Manager source, dependency sources, original notices and local relinking tools',
                    remaining=release_checks(source_built))


def check_package_notices(packages, files):
    """Every declared package and supplemental notice must survive kit assembly."""
    for package in packages:
        base = 'notices/nuget-notices/' + package['path'] + '/'
        hashes = package['files']
        if any(name not in hashes for name in package['notice_files']):
            raise ValueError('Missing package notice hash: ' + base)
        for source in package['source_notices']:
            if hashes.get(source['path']) != source['sha256']:
                raise ValueError('Inconsistent source notice hash: ' + base + source['path'])
        for name, sha in hashes.items():
            if files.get(base + name, {}).get('sha256') != sha:
                raise ValueError('Missing or substituted package notice: ' + base + name)


def check_materials(archive, manifest, build, bom):
    """Compare kit contents to independent pins and shipped files, not just ZIP hashes."""
    files = manifest['files']

    def require(name, sha):
        if files.get(name, {}).get('sha256') != sha:
            raise ValueError('Missing or substituted source material: ' + name)

    def read(name):
        return json.loads(archive.read(name))

    for name, source in MATERIALS.items():
        require(name, digest(source))
    require('evidence/source-recipes.json', digest(TOOLS / 'manager-source-recipes.json'))
    require('evidence/bootstrap.json', next(x['digest']['sha256'] for x in build['resolvedDependencies']
                                            if x['name'] == 'bootstrap.json'))
    for item in bom['components']:
        if item['type'] != 'file':
            continue
        role, path = item['bom-ref'].split(':', 1)
        path = path.removeprefix('WPILib Client.app/Contents/Resources/')
        sha = item['hashes'][0]['content']
        if role == 'private' and (path.endswith(('-LICENSE.txt', '-NOTICE.txt')) or '-notices/' in path):
            require('notices/' + path, sha)
        if role == 'runtime' and path.startswith('licenses/'):
            require('notices/ubuntu/' + path[9:], sha)
        if path in ('OpenSSL-source-packages.json', 'source-packages.json'):
            require('evidence/' + path, sha)

    worker = read('notices/ifw-notices/inventory.json')
    require('evidence/ifw-inventory.json', files['notices/ifw-notices/inventory.json']['sha256'])
    materials = {item['name']: item['digest']['sha256'] for item in build['resolvedDependencies']}
    if 'source_build' in worker or 'ifw-inventory.json' in materials:
        receipt = worker['source_build']
        validate_worker(receipt, worker, worker['qt'], worker['native_dependencies'])
        if receipt['binaries']['installerbase'] != worker['installerbase_sha256']:
            raise ValueError('Installerbase differs from source build')
        require('evidence/ifw-inventory.json', materials['ifw-inventory.json'])
        require('rebuild_ifw.py', materials['tools/rebuild_ifw.py'])
        require('ifw-rebuild.Dockerfile', materials['.github/containers/ifw-rebuild.Dockerfile'])
        for name, sha in receipt['sboms'].items():
            require('notices/ifw-notices/' + name, sha)
        if manifest['target'] == 'linux-x64':
            bzip = read('evidence/source-packages.json')['files']['lib/libbz2.so.1']
            if (bzip['source_package'], bzip['source_version']) != ('bzip2', receipt['bzip2_source_version']):
                raise ValueError('Missing matching bzip2 sources for worker')
    for group in [worker, *worker['native_dependencies']]:
        for notice in group['notices']:
            require('notices/ifw-notices/' + notice['path'], notice['sha256'])
    qt = read('notices/qt-notices/inventory.json')
    if qt['qt'] != worker['qt']:
        raise ValueError('Inconsistent Qt attribution')
    for name, sha in qt['files'].items():
        require('notices/qt-notices/' + name, sha)
    selected = select_recipes(read('evidence/source-recipes.json'), worker, require_instructions=True)
    required = [r['source_archive'] for r in [worker, worker['qt'], *worker['native_dependencies']]]
    for entry in required + selected:
        require('upstream/' + upstream_name(entry, selected), entry['sha256'])

    lock = read('evidence/dependencies.json')
    for name, sha in lock['runtime_packs'][manifest['target']]['notices'].items():
        require('notices/nativeaot/' + name, sha)
    records = {r['revision']: r for r in lock['sources']}
    for entry in records.values():
        if not graphics_sources.included(entry, manifest['target']):
            continue
        require('dependencies/' + entry['file'], entry['sha256'])
        for _, path, sha in graphics_sources.notices(entry):
            require(path, sha)
    packages = read('notices/nuget-notices/inventory.json')['packages']
    index = read('evidence/attribution.json')
    check_package_notices(packages, files)
    if package_index(bom, packages, records) != index['resolved_packages']:
        raise ValueError('Incorrect package attribution')
    if manifest['target'] == 'linux-x64':
        for name, sha in lock['ubuntu_licenses'].items():
            require('notices/common-licenses/' + name, sha)
        ubuntu = read('ubuntu/manifest.json')
        expected = set()
        for name in ('source-packages.json', 'OpenSSL-source-packages.json'):
            for entry in read('evidence/' + name)['files'].values():
                expected.add((entry['source_package'], entry['source_version']))
        if expected != {(r['source_package'], r['source_version']) for r in ubuntu['sources']}:
            raise ValueError('Missing Ubuntu sources')
        if len(ubuntu['sources']) != len(expected) or not ubuntu['ubuntu_sources_verified']:
            raise ValueError('Invalid Ubuntu source manifest')
        for package in ubuntu['sources']:
            # Check one source at a time against the actual Debian descriptor.
            with tempfile.TemporaryDirectory() as tmp:
                for name, record in package['files'].items():
                    member = 'ubuntu/' + safe_name(package['directory']) + '/' + safe_name(name)
                    require(member, record['sha256'])
                    with archive.open(member) as source, (Path(tmp) / name).open('xb') as dest:
                        shutil.copyfileobj(source, dest)
                if verify_debian(Path(tmp), package['source_package'], package['source_version']) != package['files']:
                    raise ValueError('Incomplete Ubuntu source descriptor')
    return index


def inventories(application, assets, output):
    """Recover the exact apt source collection inputs without a second native build."""
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        if payloads(application, assets, work) != 'linux-x64':
            raise ValueError('Ubuntu source collection requires Linux')
        output.mkdir(parents=True)
        for role, name in [('private', 'OpenSSL-source-packages.json'), ('runtime', 'source-packages.json')]:
            with zipfile.ZipFile(work / (role + '.zip')) as archive:
                (output / name).write_bytes(archive.read(name))
    return {'inventories': str(output)}


def verify(application, assets, expected_sha256=None):
    statement = json.loads((assets / 'manager-provenance.json').read_bytes())
    params = statement['predicate']['buildDefinition']['externalParameters']
    subjects = {x['name']: x['digest']['sha256'] for x in statement['subject']}
    if any(subjects.get(path.name) != digest(path) for path in (application, assets / 'manager-sbom.cdx.json')):
        raise ValueError('Incorrect evidence for manager application')
    checked = source_artifacts(assets, params['source'], subjects, application, params['target'])
    if 'source_inputs' not in checked:
        raise ValueError('Missing kit')
    sha = digest(checked['source_inputs'])
    if expected_sha256 is not None and sha != expected_sha256:
        raise ValueError('Source kit differs from expected SHA-256')
    verify_tree(checked['manager_source'], params['source']['tracked_tree_sha256'])
    with zipfile.ZipFile(checked['source_inputs']) as z:
        manifest = json.loads(z.read('manifest.json'))
        if manifest['complete'] or not manifest['remaining']:
            raise ValueError('Assembly cannot grant release approval')
        bom = json.loads((assets / 'manager-sbom.cdx.json').read_bytes())
        index = check_materials(z, manifest, statement['predicate']['buildDefinition'], bom)
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            target = payloads(application, assets, work)
            assets_lock = json.loads(z.read('evidence/dependencies.json'))['native_assets']
            if index['native_files'] != native_index(work, target, index['resolved_packages'], assets_lock):
                raise ValueError('Incorrect native attribution')
        return {'target': params['target'], 'revision': params['source']['revision'],
                'application_sha256': digest(application), 'files': len(manifest['files']),
                'nuget_packages': len(index['resolved_packages']), 'native_entries': len(index['native_files']),
                'kit_sha256': sha, 'remaining': manifest['remaining']}


def assemble(application, assets, cache, output, ubuntu=None):
    if output.exists() or output.is_symlink():
        raise ValueError('Use a new output directory')
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        work = Path(tmp)
        target = payloads(application, assets, work)
        stage = work / 'kit'
        stage.mkdir()
        for name in EVIDENCE:
            shutil.copyfile(assets / name, stage / name)
        sbom = stage / 'manager-sbom.cdx.json'

        def include(bundle, platform, manifest):
            add_materials(bundle, platform, manifest, work=work, cache=cache, bom=json.loads(sbom.read_bytes()))

        prepare(application=application, provenance=stage / 'manager-provenance.json', sbom=sbom,
                manager_source=stage / 'manager-source.tar', private=work / 'private.zip',
                source_cache=cache, output=stage / 'manager-sources.zip', relink_inputs=include,
                runtime=work / 'runtime.zip' if target == 'linux-x64' else None, ubuntu_sources=ubuntu)
        result = verify(application, stage)
        (stage / 'verification.json').write_bytes(canonical(result) + b'\n')
        stage.rename(output)
        return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    create = commands.add_parser('assemble')
    create.add_argument('--source-cache', required=True, type=Path)
    create.add_argument('--ubuntu-sources', type=Path)
    create.add_argument('--output', required=True, type=Path)
    extract = commands.add_parser('inventories')
    extract.add_argument('--output', type=Path, required=True)
    validate = commands.add_parser('verify')
    validate.add_argument('--expected-sha256', help='Kit hash from an independent authenticated record')
    for sub in (create, extract, validate):
        sub.add_argument('--application', required=True, type=Path)
        sub.add_argument('--assets', required=True, type=Path)
    args = parser.parse_args()
    if args.command == 'assemble':
        report = assemble(args.application, args.assets, args.source_cache, args.output, args.ubuntu_sources)
    elif args.command == 'inventories':
        report = inventories(args.application, args.assets, args.output)
    else:
        report = verify(args.application, args.assets, args.expected_sha256)
    print(json.dumps(report, indent=2))
