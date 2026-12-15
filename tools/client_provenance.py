"""Unsigned build evidence for the exact delivered manager archive.

The BOM describes resolved build inputs and shipped files. It is deliberately
marked incomplete: it is not a license clearance or a SLSA level claim.
"""
import argparse
import base64
import hashlib
import json
from pathlib import Path
import re
import subprocess
from urllib.parse import quote
import zipfile


def digest(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()


def source_identity(repo):
    def git(*args):
        return subprocess.check_output(['git', '-C', str(repo), *args])
    revision = git('rev-parse', 'HEAD').decode().strip()
    if not re.fullmatch(r'[0-9a-f]{40}|[0-9a-f]{64}', revision):
        raise ValueError('Expected an immutable source revision')
    records = {}
    for raw in git('ls-files', '-z').split(b'\0'):
        if not raw:
            continue
        name = raw.decode('utf-8')
        path = repo / name
        if path.is_symlink():
            records[name] = {'link': str(path.readlink())}
        elif path.is_file():
            records[name] = {'sha256': digest(path)}
        else:
            records[name] = {'absent': True}
    return {'revision': revision, 'tracked_tree_sha256': hashlib.sha256(canonical(records)).hexdigest(),
            'modified': bool(git('status', '--porcelain', '--untracked-files=normal'))}


def nuget_components(paths):
    result = {}
    for path in paths:
        value = json.loads(path.read_text(encoding='utf-8'))
        if value.get('version') != 4:
            raise ValueError('Unsupported NuGet asset inventory')
        for identity, package in value['libraries'].items():
            if package['type'] != 'package':
                continue
            name, version = identity.rsplit('/', 1)
            raw_hash = base64.b64decode(package['sha512'], validate=True)
            if len(raw_hash) != 64:
                raise ValueError('Invalid NuGet package digest: ' + identity)
            ref = 'pkg:nuget/' + quote(name, safe='') + '@' + quote(version, safe='')
            component = {'type': 'library', 'bom-ref': ref, 'name': name, 'version': version,
                         'purl': ref, 'hashes': [{'alg': 'SHA-512', 'content': raw_hash.hex()}],
                         'properties': [{'name': 'wpilib:inventory:scope', 'value': 'resolved build input; may be trimmed'}]}
            if ref in result and result[ref] != component:
                raise ValueError('Conflicting NuGet package digests: ' + identity)
            result[ref] = component
    return [result[key] for key in sorted(result)]


def archive_files(path, prefix):
    """Hash archive members without extracting or trusting their paths."""
    result = []
    with zipfile.ZipFile(path) as archive:
        names = set()
        for member in sorted(archive.infolist(), key=lambda item: item.filename):
            name = member.orig_filename
            if name != member.filename:
                raise ValueError('Normalized build archive member')
            if member.is_dir():
                continue
            if (name in names or name.startswith('/') or '\\' in name
                    or any(part in ('', '.', '..') for part in name.split('/'))):
                raise ValueError('Invalid build archive member')
            names.add(name)
            with archive.open(member) as stream:
                hashed = hashlib.file_digest(stream, 'sha256').hexdigest()
            result.append({'type': 'file', 'bom-ref': prefix + name, 'name': name,
                           'hashes': [{'alg': 'SHA-256', 'content': hashed}]})
    return result


def generate(repo, assets, work, archive, source_record):
    repo, assets, work, archive = map(lambda value: Path(value).resolve(), (repo, assets, work, archive))
    source = source_identity(repo)
    if source['modified'] or source != source_record:
        raise ValueError('Release evidence requires the unchanged, clean source recorded before building')
    pin = json.loads((assets / 'bootstrap.json').read_text(encoding='utf-8'))
    inputs = [work / 'artifacts/obj' / project / 'project.assets.json' for project in ('App', 'Launcher')]
    components = nuget_components(inputs)
    tuf_lock = repo / 'client/vendor/tuf/source-lock.json'
    tuf_source = json.loads(tuf_lock.read_text())
    components.append({'type': 'library', 'bom-ref': 'source:wpilib-tuf', 'name': 'Tuf (WPILib)',
                       'version': tuf_source['version'] + '-wpilib.1',
                       'hashes': [{'alg': 'SHA-256', 'content': digest(tuf_lock)}],
                       'licenses': [{'license': {'id': 'MIT'}}],
                       'externalReferences': [{'type': 'vcs', 'url': tuf_source['repository'] + '/tree/' + tuf_source['commit']}],
                       'properties': [{'name': 'wpilib:source:patch', 'value': 'client/vendor/tuf/slh-dsa.patch'}]})
    components += archive_files(work / 'application.zip', 'private:')
    components += archive_files(assets / 'engine.zip', 'worker:')
    if (assets / 'runtime.zip').is_file():
        components += archive_files(assets / 'runtime.zip', 'runtime:')
    application_hash = digest(archive)
    root_ref = 'manager:' + application_hash
    bom = {'bomFormat': 'CycloneDX', 'specVersion': '1.6', 'version': 1,
           'metadata': {'lifecycles': [{'phase': 'build'}],
                        'component': {'type': 'application', 'bom-ref': root_ref, 'name': 'WPILib Manager',
                                      'version': source['revision'],
                                      'hashes': [{'alg': 'SHA-256', 'content': application_hash}]},
                        'properties': [{'name': 'wpilib:inventory:completeness',
                                        'value': 'Resolved NuGet inputs and shipped files; upstream transitive source/license attribution remains incomplete.'}]},
           'components': components,
           'dependencies': [{'ref': root_ref, 'dependsOn': [item['bom-ref'] for item in components]}],
           'compositions': [{'aggregate': 'incomplete', 'assemblies': [root_ref]}]}
    bom_path = assets / 'manager-sbom.cdx.json'
    bom_path.write_bytes(canonical(bom) + b'\n')
    materials = []
    worker = assets / 'ifw-notices/inventory.json'
    worker_inputs = [('tools/ifw-lock.json', repo / 'tools/ifw-lock.json')]
    if worker.exists() and 'source_build' in json.loads(worker.read_bytes()):
        worker_inputs = [
            ('ifw-inventory.json', worker),
            ('tools/rebuild_ifw.py', repo / 'tools/rebuild_ifw.py'),
            ('.github/containers/ifw-rebuild.Dockerfile', repo / '.github/containers/ifw-rebuild.Dockerfile'),
        ]
    for name, path in [
        ('client/global.json', repo / 'client/global.json'),
        *worker_inputs,
        ('client/vendor/avalonia/source-lock.json', repo / 'client/vendor/avalonia/source-lock.json'),
        ('client/vendor/ifw-notices/source-lock.json', repo / 'client/vendor/ifw-notices/source-lock.json'),
        ('client/vendor/qt-notices/inventory.json', repo / 'client/vendor/qt-notices/inventory.json'),
        ('client/vendor/nuget-notices/sources.json', repo / 'client/vendor/nuget-notices/sources.json'),
        ('client/vendor/tuf/source-lock.json', tuf_lock),
        ('client/vendor/tuf/slh-dsa.patch', repo / 'client/vendor/tuf/slh-dsa.patch'),
        ('bootstrap.json', assets / 'bootstrap.json'),
        *((f'nuget/{project}/project.assets.json', path) for project, path in zip(('App', 'Launcher'), inputs)),
    ]:
        materials.append({'name': name, 'digest': {'sha256': digest(path)}})
    # No process environment, credentials, local absolute paths or private keys.
    provenance = {'_type': 'https://in-toto.io/Statement/v1',
                  'subject': [{'name': archive.name, 'digest': {'sha256': application_hash}},
                              {'name': bom_path.name, 'digest': {'sha256': digest(bom_path)}},
                              {'name': 'manager-source.tar', 'digest': {'sha256': digest(assets / 'manager-source.tar')}}],
                  'predicateType': 'https://slsa.dev/provenance/v1',
                  'predicate': {'buildDefinition': {
                      'buildType': 'urn:wpilib:installer:native-manager-build:v1',
                      'externalParameters': {'target': pin['target'], 'source': source},
                      'resolvedDependencies': materials},
                      'runDetails': {'builder': {'id': 'urn:wpilib:installer:local-build-evidence:v1'}}}}
    (assets / 'manager-provenance.json').write_bytes(canonical(provenance) + b'\n')
    return bom, provenance


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('repo', 'assets', 'work', 'archive'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--source-record', type=Path, required=True,
                        help='Clean source identity captured before the build')
    args = parser.parse_args()
    generate(args.repo, args.assets, args.work, args.archive,
             json.loads(args.source_record.read_text(encoding='utf-8')))
