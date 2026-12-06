"""Public, same-run package fixtures for native Mac acceptance after ARM builds."""

import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import tarfile

from installer_tooling.common import digest, safe_path
from installer_tooling.external_assets import acquire
from installer_tooling.release_archive import extract

if __package__:
    from .ci_release_media import require_native
else:
    from ci_release_media import require_native

SDK_LOCKS = ('cpp-lock.json', 'toolchain-lock.json', 'compiler-recipe.json',
             'tools-lock.json', 'docs-lock.json', 'static-docs-lock.json', 'training-lock.json')


def binding():
    # Public inputs can be reused by a failed consumer in a later attempt.
    return {name: os.environ[name] for name in ('GITHUB_REPOSITORY', 'GITHUB_RUN_ID', 'GITHUB_SHA')}


def pack(suite, fixture, output, target):
    fixture = Path(fixture).resolve()
    source = json.loads((fixture / 'registry-source.json').read_text())
    if source['target'] != target or target not in ('macos-arm64', 'macos-x64'):
        raise ValueError('Package fixture target differs from the selected Mac target')
    files = {'registry-source.json': fixture / 'registry-source.json'}
    generated = {}

    def candidate(name):
        files[name + '/candidate.json'] = fixture / name / 'candidate.json'
        for role in ('current', 'previous'):
            for path in (fixture / name / role).glob('*.zip'):
                files[path.relative_to(fixture).as_posix()] = path

    if suite == 'sdk':
        bundles = json.loads((fixture / 'bundles.json').read_text())
        if not {'baseline', 'candidate'} <= bundles.keys() or set(bundles) - {'baseline', 'candidate', 'old-compiler'}:
            raise ValueError('Unexpected SDK bundle roles')
        relative = {}
        for role, value in bundles.items():
            path = Path(value).resolve()
            if not path.is_relative_to(fixture):
                raise ValueError('SDK bundle escapes the fixture')
            name = path.relative_to(fixture).as_posix()
            files[name] = path
            relative[role] = name
        generated['bundles.json'] = json.dumps(relative).encode()
        for name in SDK_LOCKS:
            if (fixture / name).exists():
                files[name] = fixture / name
    elif suite == 'editor':
        for name in ('client-input.json', 'bundle.zip', 'baseline.zip'):
            files[name] = fixture / name
        candidate('recipe-candidate')
    elif suite == 'dashboards':
        files['provenance.json'] = fixture / 'provenance.json'
        candidate('candidate')
    else:
        raise ValueError('Unknown package suite')

    # A strict selection keeps publisher keys, upstream editor archives, caches
    # and extracted payloads off GitHub artifacts. Signed bytes are not rewritten.
    for name, path in files.items():
        safe_path(name)
        if not path.is_file() or path.is_symlink() or not path.resolve().is_relative_to(fixture):
            raise ValueError('Unsafe public package input: ' + name)
        if path.suffix == '.json' and b'PRIVATE KEY-----' in path.read_bytes():
            raise ValueError('Private key in public package metadata')
    record = {'schema': 1, 'suite': suite, 'target': target, 'binding': binding(),
              'files': {name: digest(path) for name, path in files.items()}}
    record['files'].update({name: hashlib.sha256(data).hexdigest() for name, data in generated.items()})
    generated['transfer.json'] = json.dumps(record).encode()
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(output, 'w') as archive:
        for name, path in files.items():
            archive.add(path, arcname=name, recursive=False)
        for name, data in generated.items():
            info = tarfile.TarInfo(name)
            info.size, info.mode = len(data), 0o644
            archive.addfile(info, io.BytesIO(data))


def restore(suite, archive, output, target):
    require_native(target)
    output = Path(output).resolve()
    with tarfile.open(archive) as stream:
        record = json.load(stream.extractfile('transfer.json'))
        if (record['schema'] != 1 or record['suite'] != suite or record['target'] != target
                or record['binding'] != binding()):
            raise ValueError('Package fixture run, source, suite or target mismatch')
        if set(stream.getnames()) != {*record['files'], 'transfer.json'}:
            raise ValueError('Unexpected package transfer files')
    extract(archive, output)
    for name, expected in record['files'].items():
        path = output / safe_path(name)
        if not path.is_file() or path.is_symlink() or digest(path) != expected:
            raise ValueError('Package input changed during transfer: ' + name)
    if suite == 'sdk':
        path = output / 'bundles.json'
        bundles = json.loads(path.read_text())
        # Only this unsigned harness index changes when the runner path changes.
        for name, relative in bundles.items():
            value = output / safe_path(relative)
            if not value.is_file() or not value.resolve().is_relative_to(output):
                raise ValueError('Invalid transferred SDK bundle path')
            bundles[name] = str(value)
        path.write_text(json.dumps(bundles) + '\n')
    (output / 'transfer.json').unlink()


def editor_archives(fixture, cache, target):
    require_native(target)
    fixture = Path(fixture)
    config = json.loads((fixture / 'client-input.json').read_text())
    if config['target'] != target:
        raise ValueError('Editor input target differs from native host')
    for selected in (config, config['baseline']):
        descriptor = selected['recipe']['external_archive']
        name = safe_path(selected['archive'])
        if len(name.parts) != 1 or name.name != descriptor['download_name']:
            raise ValueError('Invalid editor archive filename')
        destination = fixture / name
        if destination.exists() or destination.is_symlink():
            raise ValueError('Editor archive destination must be new')
        downloaded = acquire(descriptor, {k: descriptor[k] for k in ('size', 'sha256')}, cache, online=True)
        shutil.copyfile(downloaded, destination)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    for action in ('pack', 'restore'):
        command = commands.add_parser(action)
        command.add_argument('--suite', choices=['sdk', 'editor', 'dashboards'], required=True)
        command.add_argument('--target', required=True)
        command.add_argument('--output', type=Path, required=True)
        command.add_argument('--fixture' if action == 'pack' else '--archive', type=Path, required=True)
    command = commands.add_parser('editor-archives')
    command.add_argument('--fixture', type=Path, required=True)
    command.add_argument('--cache', type=Path, required=True)
    command.add_argument('--target', required=True)
    args = parser.parse_args()
    if args.command == 'pack':
        pack(args.suite, args.fixture, args.output, args.target)
    elif args.command == 'restore':
        restore(args.suite, args.archive, args.output, args.target)
    else:
        editor_archives(args.fixture, args.cache, args.target)
