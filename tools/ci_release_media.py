"""Restore public release candidates for acceptance on the actual native target.

The same-run artifacts contain no signing keys or Microsoft editor archive.
Keep the manager ZIP unchanged: publication binds to these exact signed bytes.
"""

import argparse
import json
from pathlib import Path
import shutil
import subprocess

from installer_tooling.common import digest, safe_path
from installer_tooling.external_assets import acquire
from installer_tooling.offline_acceptance import host_target
from installer_tooling.release_archive import extract


def require_native(target):
    if target not in ('macos-arm64', 'macos-x64') or host_target() != target:
        raise ValueError('Release acceptance requires the actual native Mac target')


def restore_manager(client, target):
    require_native(target)
    client = Path(client)
    bootstrap = json.loads((client / 'assets/bootstrap.json').read_text())
    signing = json.loads((client / 'assets/macos-signing.json').read_text())
    archive = client / 'manager-application.zip'
    if bootstrap['target'] != target or digest(archive) != signing['download_zip_sha256']:
        raise ValueError('Manager archive differs from its build target or signing evidence')
    extract(archive, client / 'download')
    app = client / 'download/WPILib Manager.app'
    executable = app / 'Contents/MacOS/wpilib-manager'
    architecture = subprocess.check_output(['lipo', '-archs', str(executable)], text=True).strip()
    if architecture != {'macos-arm64': 'arm64', 'macos-x64': 'x86_64'}[target]:
        raise ValueError('Manager executable differs from the native acceptance target')
    subprocess.run(['codesign', '--verify', '--deep', '--strict', str(app)], check=True)


def acquire_editor(fixture, cache, target):
    require_native(target)
    fixture = Path(fixture).resolve()
    config = json.loads((fixture / 'acceptance-input.json').read_text())
    if config['kind'] != 'first-release-acceptance-input' or config['target'] != target:
        raise ValueError('Release fixture differs from the native acceptance target')
    bundle = fixture / safe_path(config['bundle'])
    if not bundle.resolve().is_relative_to(fixture) or digest(bundle) != config['bundle_sha256']:
        raise ValueError('Package bundle differs from the prepared release fixture')
    editor = config['editor']
    name = safe_path(editor['download_name'])
    if len(name.parts) != 1:
        raise ValueError('Editor archive must have a plain download filename')
    destination = fixture / name
    if destination.exists() or destination.is_symlink():
        raise ValueError('Editor destination must be new')
    archive = acquire(editor, {k: editor[k] for k in ('size', 'sha256')}, cache, online=True)
    shutil.copyfile(archive, destination)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    manager = commands.add_parser('manager')
    manager.add_argument('--client', type=Path, required=True)
    manager.add_argument('--target', required=True)
    editor = commands.add_parser('editor')
    editor.add_argument('--fixture', type=Path, required=True)
    editor.add_argument('--cache', type=Path, required=True)
    editor.add_argument('--target', required=True)
    args = parser.parse_args()
    if args.command == 'manager':
        restore_manager(args.client, args.target)
    else:
        acquire_editor(args.fixture, args.cache, args.target)
