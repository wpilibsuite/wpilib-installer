"""Native fixed-root and compatibility-alias acceptance in network-disabled Linux containers."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import time
import uuid

from installer_tooling.common import atomic_json, digest


def check(args):
    work = args.work.resolve()
    work.mkdir(parents=True, exist_ok=False)
    app = work / 'download/wpilib-manager'
    app.parent.mkdir()
    shutil.copy2(args.app, app)
    bundle = work / 'media.zip'
    shutil.copy2(args.bundle, bundle)
    application_hash = digest(app)
    checks = []
    year = '2027'  # Released beta 1 fixture's actual folder setting.

    def cli(name, home, command, *extra, data=None, application=None, ok=True):
        home.mkdir(parents=True, exist_ok=True)
        container = ['docker', 'run', '--rm', '--init', '--network', 'none',
                     '--user', f'{os.getuid()}:{os.getgid()}', '-v', f'{work}:{work}',
                     '-w', str(work), '-e', f'HOME={home}', '-e', 'PATH=/no-external-runtimes',
                     '-e', 'QT_QPA_PLATFORM=offscreen']
        if data is not None:
            container += ['-e', f'XDG_DATA_HOME={data}']
        result = subprocess.run([*container, 'ubuntu:26.04', str(application or app),
                                 '--command', command, *map(str, extra)], capture_output=True, text=True, timeout=300)
        (work / (name + '.log')).write_text(result.stdout + '\n' + result.stderr, encoding='utf-8')
        value = json.loads(result.stdout)
        assert (result.returncode == 0) == ok and (value['status'] == 'ok') == ok, (name, value)
        checks.append({'name': name, 'passed': True})
        print('Passed', name, flush=True)
        return value

    select = ['--bundle', bundle, '--package', 'org.wpilib.elastic', '--accept-licenses']
    home = work / 'default-home'
    root = home / '.local/share/wpilib' / year
    alias = home / 'wpilib' / year
    cli('fixed-default-root-install', home, 'install', *select)
    assert alias.is_symlink() and alias.readlink() == root
    state = json.loads((root / '.wpilib-manager.json').read_text())
    assert state['linux_compatibility_link'] == str(alias)
    custom = work / 'custom-installation'
    cli('explicit-fixture-root-has-no-alias-receipt', home, 'install', '--root', custom, *select)
    assert 'linux_compatibility_link' not in json.loads((custom / '.wpilib-manager.json').read_text())
    assert alias.readlink() == root

    xdg_home, data = work / 'xdg-home', work / 'xdg-data'
    xdg_root = data / 'wpilib' / year
    xdg_alias = xdg_home / 'wpilib' / year
    xdg_alias.parent.mkdir(parents=True)
    xdg_alias.write_text('personal file')
    failure = cli('conflicting-alias-stops-before-mutation', xdg_home, 'install', *select, data=data, ok=False)
    assert 'compatibility path is already in use' in failure['message']
    assert xdg_alias.read_text() == 'personal file' and not xdg_root.exists()
    xdg_alias.unlink()
    legacy = xdg_root / 'installUtils/original.txt'
    legacy.parent.mkdir(parents=True)
    legacy.write_text('legacy install')
    failure = cli('legacy-fixed-root-requires-removal', xdg_home, 'install', *select, data=data, ok=False)
    assert 'Remove the previous installation' in failure['message'] and legacy.read_text() == 'legacy install'
    shutil.rmtree(xdg_root)  # Simulate the explicitly required prior uninstall.
    cli('fixed-xdg-root-install-after-removal', xdg_home, 'install', *select, data=data)
    assert xdg_alias.is_symlink() and xdg_alias.readlink() == xdg_root

    shared_home = work / 'home-is-data'
    cli('matching-data-and-home-root-avoids-self-link', shared_home, 'install', *select, data=shared_home)
    shared_root = shared_home / 'wpilib' / year
    assert shared_root.is_dir() and not shared_root.is_symlink()
    assert 'linux_compatibility_link' not in json.loads((shared_root / '.wpilib-manager.json').read_text())

    linked_home = work / 'linked-parent-home'
    linked_parent = linked_home / 'wpilib'
    linked_destination = linked_home / '.local/share/wpilib'
    linked_destination.mkdir(parents=True)
    linked_parent.symlink_to('.local/share/wpilib', target_is_directory=True)
    linked_inode = linked_parent.lstat().st_ino
    linked_root = linked_destination / year
    cli('existing-parent-alias-install', linked_home, 'install', *select)
    assert linked_parent.lstat().st_ino == linked_inode
    assert linked_parent.readlink() == Path('.local/share/wpilib')
    assert linked_root.is_dir() and not linked_root.is_symlink()
    assert json.loads((linked_root / '.wpilib-manager.json').read_text())['linux_compatibility_link'] == str(linked_parent / year)

    if args.tests:
        # Terminate only this owned development driver after the durable link
        # barrier, then finish with the delivered native manager. No fault hook
        # is shipped in the public application.
        fault_home = work / 'interrupted-home'
        fault_home.mkdir()
        fault_root = fault_home / '.local/share/wpilib' / year
        fault_alias = fault_home / 'wpilib' / year
        marker = work / 'link-checkpoint'
        tests, assets = args.tests.resolve(), args.assets.resolve()
        container_name = 'wpilib-alias-recovery-' + uuid.uuid4().hex
        command = ['docker', 'run', '--rm', '--name', container_name, '--network', 'none',
                   '--user', f'{os.getuid()}:{os.getgid()}', '-v', f'{work}:{work}',
                   '-v', f'{tests.parent}:/tests:ro', '-v', f'{assets}:/assets:ro',
                   '-e', f'HOME={fault_home}', '-e', 'QT_QPA_PLATFORM=offscreen',
                   'wpilib-installer-dotnet:22.04-11.0.100', '/dotnet/dotnet', '/tests/' + tests.name,
                   '--recovery-operation', '/assets', str(app), 'linux-compatibility-link', str(marker),
                   '--command', 'install', *map(str, select)]
        with (work / 'interrupted-link.log').open('wb') as log:
            process = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT)
            try:
                deadline = time.monotonic() + 180
                while not marker.exists():
                    assert process.poll() is None and time.monotonic() < deadline, 'Link checkpoint not reached'
                    time.sleep(.05)
            finally:
                subprocess.run(['docker', 'kill', container_name], capture_output=True, timeout=30)
                process.wait(timeout=30)
        assert fault_alias.readlink() == fault_root and not (fault_root / '.wpilib-manager.json').exists()
        status = cli('interrupted-alias-publication-can-finish', fault_home, 'recovery-status')
        assert status['can_finish']
        fault_alias.unlink()
        fault_alias.symlink_to(work / 'foreign-destination', target_is_directory=True)
        blocked = cli('foreign-alias-blocks-recovery', fault_home, 'recovery-status')
        assert not blocked['can_recover']
        cli('foreign-alias-is-never-replaced', fault_home, 'recover', '--expected-plan', status['plan_id'],
            '--confirm-recovery', ok=False)
        assert fault_alias.readlink() == work / 'foreign-destination'
        fault_alias.unlink()
        fault_alias.symlink_to(fault_root, target_is_directory=True)
        inode = fault_alias.lstat().st_ino
        cli('finish-interrupted-alias-publication', fault_home, 'recover', '--expected-plan', status['plan_id'],
            '--confirm-recovery')
        assert fault_alias.lstat().st_ino == inode
        assert json.loads((fault_root / '.wpilib-manager.json').read_text())['linux_compatibility_link'] == str(fault_alias)

    # Only installed manager/cache remain available for these operations.
    shutil.rmtree(app.parent)
    bundle.unlink()
    retained = root / 'wpilib-manager'
    cli('retained-manager-keeps-fixed-root', home, 'verify', application=retained)
    cli('alias-launch-discovers-owned-root', home, 'verify', application=alias / 'wpilib-manager')
    cli('retained-uninstall-keeps-maintenance-alias', home, 'uninstall', '--accept-licenses', application=retained)
    assert alias.is_symlink() and alias.readlink() == root and retained.is_file()
    cli('retained-reinstall-keeps-alias', home, 'install', '--package', 'org.wpilib.elastic', '--accept-licenses', application=retained)
    assert alias.readlink() == root
    linked_manager = linked_parent / year / 'wpilib-manager'
    cli('parent-alias-launch-discovers-owned-root', linked_home, 'verify', application=linked_manager)
    cli('parent-alias-retained-uninstall', linked_home, 'uninstall', '--accept-licenses', application=linked_manager)
    cli('parent-alias-retained-reinstall', linked_home, 'install', '--package', 'org.wpilib.elastic',
        '--accept-licenses', application=linked_manager)
    assert linked_parent.lstat().st_ino == linked_inode
    assert linked_parent.readlink() == Path('.local/share/wpilib') and not linked_root.is_symlink()
    atomic_json(args.report, {'status': 'passed', 'isolation': 'docker-network-none',
                             'application_sha256': application_hash, 'checks': checks})


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('app', 'bundle', 'work', 'report'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--tests', type=Path, help='Development fault driver for the journal publication boundary')
    parser.add_argument('--assets', type=Path, help='Matching native application assets for the fault driver')
    args = parser.parse_args()
    if bool(args.tests) != bool(args.assets):
        parser.error('--tests and --assets must be supplied together')
    check(args)
