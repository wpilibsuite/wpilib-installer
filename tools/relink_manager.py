"""Unpack a verified manager for local modification, then rebuild its NativeAOT layers."""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import tarfile
import zipfile


def digest(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def embedded(data, marker):
    """NativeAOT embeds ordinary, non-ZIP64 resource archives, not a trailing ZIP."""
    matches = []
    for end in re.finditer(rb'PK\x05\x06', data):
        pos = end.start()
        if pos + 22 > len(data):
            continue
        length, offset, comment = struct.unpack_from('<IIH', data, pos + 12)
        start = pos - length - offset
        if start < 0 or data[start:start + 4] != b'PK\x03\x04' or pos + 22 + comment > len(data):
            continue
        resource = data[start:pos + 22 + comment]
        with zipfile.ZipFile(io.BytesIO(resource)) as archive:
            if marker in archive.namelist():
                matches.append(resource)
    if len(matches) != 1:
        raise ValueError('Expected exactly one embedded archive containing ' + marker)
    return matches[0]


def bootstrap_bytes(app, expected):
    """Recover the original UTF-8 bytes, including indentation and line endings."""
    # A legal JSON prefix is only a locator. The provenance digest determines
    # the exact resource boundary, including any final newline. Hash each byte
    # once per candidate instead of rehashing every nested object.
    for match in re.finditer(rb'\{\s*"archive_policy"\s*:', app):
        start = offset = match.start()
        limit = min(start + 4 * 1024**2, len(app))
        hashed = hashlib.sha256()
        for end in re.compile(rb'[}\n]').finditer(app, offset, limit):
            hashed.update(app[offset:end.end()])
            offset = end.end()
            if hashed.hexdigest() == expected:
                return app[start:offset]
    raise ValueError('Could not recover provenance-bound public bootstrap')


def payloads(application, assets, destination):
    """Recover archive bytes from the public delivery and match every member to the BOM."""
    statement = json.loads((assets / 'manager-provenance.json').read_bytes())
    bom = assets / 'manager-sbom.cdx.json'
    subjects = {x['name']: x['digest']['sha256'] for x in statement['subject']}
    for path in (application, bom):
        if subjects.get(path.name) != digest(path):
            raise ValueError('Mismatched application or BOM')
    build = statement['predicate']['buildDefinition']
    target = build['externalParameters']['target']
    mac = target.startswith('macos-')
    suffix = '.exe' if target == 'windows-x64' else ''
    public = 'WPILib Manager.app/Contents/MacOS/wpilib-manager' if mac else (
        'WPILibManager.exe' if suffix else 'wpilib-manager')
    client = ('WPILib Client.app/Contents/MacOS/' if mac else '') + 'wpilib-client' + suffix
    engine = ('engine.app/Contents/MacOS/' if mac else '') + 'engine' + suffix
    files = {x['bom-ref']: x['hashes'][0]['content'] for x in json.loads(bom.read_bytes())['components']
             if x['type'] == 'file'}
    with zipfile.ZipFile(application) as archive:
        private = embedded(archive.read(public), client)
    with zipfile.ZipFile(io.BytesIO(private)) as archive:
        app = archive.read(client)
    resources = {'private': private, 'worker': embedded(app, engine)}
    if target == 'linux-x64':
        resources['runtime'] = embedded(app, 'source-packages.json')
    for role, data in resources.items():
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            for item in archive.infolist():
                if item.is_dir():
                    continue
                with archive.open(item) as stream:
                    if files.pop(role + ':' + item.filename, None) != hashlib.file_digest(stream, 'sha256').hexdigest():
                        raise ValueError('Unrecognized or modified resource: ' + item.filename)
        (destination / (role + '.zip')).write_bytes(data)
    if files:
        raise ValueError('Missing files listed in manager BOM')
    expected = next(x['digest']['sha256'] for x in build['resolvedDependencies'] if x['name'] == 'bootstrap.json')
    (destination / 'bootstrap.json').write_bytes(bootstrap_bytes(app, expected))
    return target


def unpack(kit, application, work):
    manifest = json.loads((kit / 'manifest.json').read_bytes())
    for name, record in manifest['files'].items():
        path = (kit / name).resolve()
        if not path.is_relative_to(kit) or digest(path) != record['sha256']:
            raise ValueError('Source kit file mismatch: ' + name)
    work.mkdir(parents=True)
    target = payloads(application, kit / 'evidence', work)
    if target != manifest['target'] or digest(application) != manifest['application_sha256']:
        raise ValueError('Wrong target or application')
    with tarfile.open(kit / 'manager/source.tar') as tar:
        tar.extractall(work / 'source', filter='data')
    # Use the actual supplied sources. No GitHub checkout or immutable
    # developer cache is required to modify the UI or its XAML compiler.
    vendor = work / 'source/client/vendor/avalonia'
    lock = json.loads((vendor / 'source-lock.json').read_bytes())
    avalonia = work / 'Avalonia'
    for directory, commit in {'': lock['commit'], **lock['submodules']}.items():
        archive, = (kit / 'dependencies').glob('*-' + commit + '.tar.gz')
        with tarfile.open(archive) as tar:
            prefix = tar.next().name
            if '/' in prefix or prefix in ('.', '..'):
                raise ValueError('Invalid dependency archive root')
            tar.extractall(work / 'extract', filter='data')
        dest = avalonia / directory
        if dest.is_dir():
            dest.rmdir()
        (work / 'extract' / prefix).rename(dest)
    subprocess.run(['git', 'init', '-q'], cwd=avalonia, check=True)
    for patch in lock['patches']:
        subprocess.run(['git', 'apply', vendor / patch['path']], cwd=avalonia, check=True)
    settings = json.loads((avalonia / 'global.json').read_bytes())
    settings['sdk'] = json.loads((work / 'source/client/global.json').read_bytes())['sdk']
    (avalonia / 'global.json').write_text(json.dumps(settings))
    for role in ('private', 'worker', 'runtime'):
        archive = work / (role + '.zip')
        if archive.exists():
            with zipfile.ZipFile(archive) as z:
                z.extractall(work / role)
                for item in z.infolist():
                    if item.external_attr >> 16 & 0o111 and not item.is_dir():
                        (work / role / item.filename).chmod(0o755)
    (work / 'target').write_text(target)


def pack(tree, output):
    with zipfile.ZipFile(output, 'w', zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(tree.rglob('*')):
            if path.is_symlink():
                raise ValueError('Unexpected symlink: ' + str(path))
            if path.is_file():
                archive.write(path, path.relative_to(tree))


def rebuild(work, rebuild_client):
    target = (work / 'target').read_text()
    rid = target.replace('macos-', 'osx-').replace('windows-', 'win-')
    client = work / 'source/client'
    mac = target.startswith('macos-')
    suffix = '.exe' if target == 'windows-x64' else ''
    env = dict(os.environ, MACOSX_DEPLOYMENT_TARGET='14.0', AVALONIA_TELEMETRY_OPTOUT='1')
    artifacts = work / 'artifacts'
    sys.path.insert(0, str(work / 'source/tools'))
    if mac:
        from macos_signing import MacSigning
        signing = MacSigning(None, None, adhoc=True)

    def publish(project, *options):
        args = ['dotnet', 'publish', project, '-r', rid, '-c', 'Release',
                '--artifacts-path', artifacts, '-o', work / 'published', *options]
        if mac:
            args.append('-p:AppleMinOSVersion=14.0')
            if rid == 'osx-x64':
                args.append('-p:UseLdClassicXCodeLinker=false')
        subprocess.run(args, cwd=client, env=env, check=True)

    if rebuild_client:
        if mac:
            signing.bundle(work / 'worker/engine.app', 'local-worker')
        pack(work / 'worker', work / 'engine.zip')
        if target == 'linux-x64':
            pack(work / 'runtime', work / 'runtime.zip')
        source = work / 'Avalonia'
        subprocess.run(['dotnet', 'build', 'src/Avalonia.Build.Tasks/Avalonia.Build.Tasks.csproj',
                        '-c', 'Release', '--artifacts-path', artifacts], cwd=source, env=env, check=True)
        compiler = artifacts / 'bin/Avalonia.Build.Tasks/release/Avalonia.Build.Tasks.dll'
        publish('app/App.csproj', f'-p:ManagerAssets={work}', f'-p:AvaloniaSource={source}',
                '-p:AvsSkipBuildingLegacyTargetFrameworks=True', f'-p:AvaloniaBuildTasksLocation={compiler}')
        executable = 'wpilib-client' + suffix
        folder = work / 'private'
        if mac:
            folder /= 'WPILib Client.app/Contents/MacOS'
        shutil.copy2(work / 'published' / executable, folder / executable)
    if mac:
        signing.bundle(work / 'private/WPILib Client.app', 'local-client')
    pack(work / 'private', work / 'application.zip')
    publish('launcher/Launcher.csproj', f'-p:Payload={work / "application.zip"}')
    output = work / 'local'
    output.mkdir(exist_ok=True)
    launcher = work / 'published' / ('WPILibManager' + suffix)
    if mac:
        bundle = output / 'WPILib Manager.app'
        shutil.copytree(work / 'public/WPILib Manager.app', bundle, dirs_exist_ok=True)
        shutil.copy2(launcher, bundle / 'Contents/MacOS/wpilib-manager')
        signing.bundle(bundle, 'local-manager')
    else:
        shutil.copy2(launcher, output / ('WPILibManager.exe' if suffix else 'wpilib-manager'))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(required=True, dest='command')
    extract = commands.add_parser('unpack')
    extract.add_argument('application', type=Path)
    build = commands.add_parser('build')
    build.add_argument('--rebuild-client', action='store_true')
    for command in (extract, build):
        command.add_argument('work', type=Path)
    args = parser.parse_args()
    if args.command == 'unpack':
        unpack(Path(__file__).resolve().parent, args.application, args.work.resolve())
        if (args.work / 'target').read_text().startswith('macos-'):
            with zipfile.ZipFile(args.application) as distribution:
                distribution.extractall(args.work / 'public')
    else:
        rebuild(args.work.resolve(), args.rebuild_client)
