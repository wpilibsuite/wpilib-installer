"""Native fixed macOS root, legacy GradleRIO alias and interrupted alias publication."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

from installer_tooling.client_isolation import MACOS_CLIENT_OFFLINE_POLICY, verify_macos_client_isolation
from installer_tooling.common import atomic_json, digest


def app_path(root):
    return root / 'WPILib Manager.app/Contents/MacOS/wpilib-manager'


def check(args):
    verify_macos_client_isolation()
    work = args.work.resolve()
    work.mkdir(parents=True)
    download = work / 'download'
    shutil.copytree(args.app.resolve().parents[2], download / 'WPILib Manager.app')
    app = app_path(download)
    bundle = work / 'media.zip'
    shutil.copy2(args.bundle, bundle)
    application_hash = digest(app)
    year, checks = '2027', []

    def cli(name, home, command, *extra, application=None, ok=True):
        home.mkdir(parents=True, exist_ok=True)
        env = dict(os.environ, HOME=str(home), PATH='/no-external-runtimes', QT_QPA_PLATFORM='offscreen')
        result = subprocess.run([str(application or app), '--command', command, *map(str, extra)],
                                env=env, cwd=work, capture_output=True, text=True, timeout=300)
        (work / (name + '.log')).write_text(result.stdout + '\n' + result.stderr)
        value = json.loads(result.stdout)
        assert (result.returncode == 0) == ok and (value['status'] == 'ok') == ok, (name, value)
        checks.append({'name': name, 'passed': True})
        print('Passed', name, flush=True)
        return value

    select = ['--bundle', bundle, '--package', 'org.wpilib.elastic', '--accept-licenses']
    home = work / 'default-home'
    root, alias = home / 'wpilib' / year, home / '.wpilib' / year
    cli('fixed-macos-root-install', home, 'install', *select)
    assert alias.is_symlink() and alias.readlink() == root
    assert json.loads((root / '.wpilib-manager.json').read_text())['macos_compatibility_link'] == str(alias)
    custom = work / 'custom-root'
    cli('custom-root-does-not-publish-an-alias', home, 'install', '--root', custom, *select)
    assert 'macos_compatibility_link' not in json.loads((custom / '.wpilib-manager.json').read_text())
    assert alias.readlink() == root
    conflict_home = work / 'conflict-home'
    conflict_alias = conflict_home / '.wpilib' / year
    conflict_alias.parent.mkdir(parents=True)
    conflict_alias.write_text('personal file')
    failure = cli('foreign-macos-alias-is-preserved', conflict_home, 'install', *select, ok=False)
    assert 'compatibility path is already in use' in failure['message']
    assert conflict_alias.read_text() == 'personal file' and not (conflict_home / 'wpilib' / year).exists()

    fault_home = work / 'fault-home'
    fault_home.mkdir()
    fault_root, fault_alias = fault_home / 'wpilib' / year, fault_home / '.wpilib' / year
    marker = work / 'alias-checkpoint'
    env = dict(os.environ, HOME=str(fault_home), QT_QPA_PLATFORM='offscreen')
    command = [shutil.which('dotnet'), str(args.tests.resolve()), '--recovery-operation', str(args.assets.resolve()),
               str(app), 'macos-compatibility-link', str(marker), '--command', 'install', '--root', str(fault_root),
               *map(str, select)]
    with (work / 'fault.log').open('w') as log:
        process = subprocess.Popen(command, env=env, stdout=log, stderr=subprocess.STDOUT)
        try:
            deadline = time.monotonic() + 180
            while not marker.exists():
                if process.poll() is not None or time.monotonic() > deadline:
                    raise AssertionError('Fault driver did not reach macOS alias publication')
                time.sleep(0.05)
            process.kill()
            process.wait(timeout=30)
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=30)
    assert fault_alias.is_symlink() and fault_alias.readlink() == fault_root
    status = cli('published-macos-alias-can-finish', fault_home, 'recovery-status', '--root', fault_root)
    assert status['can_finish']
    fault_alias.unlink()
    foreign = work / 'foreign-target'
    foreign.mkdir()
    fault_alias.symlink_to(foreign, target_is_directory=True)
    blocked = cli('foreign-alias-blocks-recovery', fault_home, 'recovery-status', '--root', fault_root)
    assert not blocked['can_recover']
    cli('foreign-alias-is-never-replaced', fault_home, 'recover', '--root', fault_root,
        '--expected-plan', status['plan_id'], '--confirm-recovery', ok=False)
    assert fault_alias.readlink() == foreign
    fault_alias.unlink()
    fault_alias.symlink_to(fault_root, target_is_directory=True)
    inode = fault_alias.lstat().st_ino
    status = cli('intact-alias-allows-recovery', fault_home, 'recovery-status', '--root', fault_root)
    cli('recover-published-macos-alias', fault_home, 'recover', '--root', fault_root,
        '--expected-plan', status['plan_id'], '--confirm-recovery')
    assert fault_alias.lstat().st_ino == inode

    shutil.rmtree(download)
    bundle.unlink()
    retained = app_path(alias)
    (root / 'project.txt').write_text('preserved project')
    cli('retained-manager-through-macos-alias', home, 'verify', application=retained)
    cli('uninstall-preserves-macos-alias', home, 'uninstall', '--accept-licenses', application=retained)
    assert alias.is_symlink() and (root / 'project.txt').read_text() == 'preserved project'
    cli('reinstall-through-macos-alias', home, 'install', '--package', 'org.wpilib.elastic',
        '--accept-licenses', application=retained)
    atomic_json(args.report, {'schema': 1, 'status': 'passed', 'application_sha256': application_hash,
                             'isolation': 'sandbox-exec-coordinator-ipc-only', 'checks': checks})


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('app', 'bundle', 'tests', 'assets', 'work', 'report'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--worker', action='store_true')
    args = parser.parse_args()
    if sys.platform != 'darwin':
        parser.error('macOS native acceptance requires macOS')
    if args.worker:
        check(args)
    else:
        subprocess.run(['sandbox-exec', '-p', MACOS_CLIENT_OFFLINE_POLICY,
                        sys.executable, str(Path(__file__).resolve()), *sys.argv[1:], '--worker'], check=True, timeout=900)
