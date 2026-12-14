"""Terminate an owned managed operation at journal boundaries, then recover with
its matching packaged application and exercise retained offline maintenance.

The fault hook lives only in the development contract executable. Qt and package
archives are real; this is process-termination acceptance, not power-loss testing.
"""
import argparse
import ctypes
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import xml.etree.ElementTree as ET

from installer_tooling.common import atomic_json, digest


def executable(root):
    return root / ('WPILibManager.exe' if os.name == 'nt' else
                   'WPILib Manager.app/Contents/MacOS/wpilib-manager'
                   if sys.platform == 'darwin' else 'wpilib-manager')


def review(application, root, report):
    """Review without applying; assert the actual native window and its controls."""
    result = subprocess.run([str(application), '--root', str(root),
                             '--ui-test-command', 'recover', '--ui-test-report', str(report)],
                            capture_output=True, text=True, timeout=60)
    report.with_suffix('.log').write_text(result.stdout + '\n' + result.stderr, encoding='utf-8')
    assert result.returncode == 0, result.stderr
    for suffix in ('json', 'compact.json', 'compact-details.json'):
        state = json.loads(report.with_suffix('.' + suffix).read_text())
        assert state['error'] is None and state['native_window'], state
        assert state['actions_visible'] and state['result']['pending'], state
    controls = json.loads(report.with_suffix('.recovery-review-ui.json').read_text())
    assert controls['apply_enabled'] and controls['footer_visible'], controls
    for direction in ('forward', 'backward'):
        assert controls['keyboard_accessibility'][direction]['required_reached'] == 3, controls


def check(a):
    work = a.work.resolve()
    work.mkdir(parents=True)
    app, tests, assets = a.app.resolve(), a.tests.resolve(), a.assets.resolve()
    dotnet = shutil.which('dotnet')
    assert dotnet, 'Development fault injection requires the pinned .NET SDK'
    report = {'schema': 1, 'status': 'failed', 'platform': sys.platform,
              'application_sha256': digest(app), 'core_sha256': digest(tests.parent / 'Core.dll'),
              'scope': 'owned managed process termination; actual Qt; ' +
                       ('managed recovery' if a.managed_recovery else 'packaged recovery and retained maintenance'),
              'checks': []}
    sequence = 0

    def invoke(application, root, arguments, label, expect=True):
        nonlocal sequence
        sequence += 1
        if a.managed_recovery:
            prefix = [dotnet, str(tests), '--recovery-operation', str(assets),
                      str(application), 'none', 'unused']
        else:
            prefix = [str(application)]
        result = subprocess.run([*prefix, '--root', str(root), *arguments],
                                capture_output=True, text=True, timeout=180)
        (work / f'{sequence:02d}-{label}.log').write_text(
            result.stdout + '\n' + result.stderr, encoding='utf-8')
        assert (result.returncode == 0) == expect, (label, result.stdout, result.stderr)
        if not expect:
            return None
        value = json.loads(result.stdout.strip().splitlines()[-1])
        if arguments[arguments.index('--command') + 1] == 'recover':
            assert value['maven_metadata']['status'] == 'ok', value
            module = root / 'maven/org/wpilib/fixture/metadata-demo'
            versions = {p.parent.name for p in module.glob('*/*.pom')}
            index = module / 'maven-metadata.xml'
            if versions:
                assert {e.text for e in ET.parse(index).findall('./versioning/versions/version')} == versions
                assert index.with_name(index.name + '.sha256').read_text().strip() == digest(index)
            else:
                assert not index.exists()
        return value

    def reject_changed_maintenance(root, original_status, label):
        """Check delivered recovery against changes outside the package payload."""
        candidates = [root / '.wpilib-engine.ini', root / 'network.xml',
                      next(p for p in (root / 'installerResources').rglob('*') if p.is_file()),
                      root / '.wpilib-engine.dat']
        for index, path in enumerate(candidates):
            original = path.read_bytes()
            name = f'{label}-maintenance-tamper-{index}'
            try:
                path.write_bytes(original + b'fixture modification')
                status = invoke(app, root, ['--command', 'recovery-status'], name)
                assert status['pending'] and not status['can_recover'], status
                invoke(app, root, ['--command', 'recover', '--expected-plan', original_status['plan_id'],
                                  '--confirm-recovery'], name + '-apply', expect=False)
                assert not (root / '.wpilib-manager.json').exists()
            finally:
                path.write_bytes(original)
            restored = invoke(app, root, ['--command', 'recovery-status'], name + '-restored')
            assert restored['can_finish'] and restored['plan_id'] == original_status['plan_id'], restored
        report['maintenance_tamper_rejections'] = len(candidates)

    def registration_path(root):
        """Use only this owned scenario's reserved, per-user GUID."""
        if os.name != 'nt':
            return None
        import uuid
        intent_path = root.parent / ('.' + root.name + '.operation') / 'intent.json'
        if intent_path.is_file():
            intent = json.loads(intent_path.read_text())['body']
            assert intent['proof_version'] == 10, intent['proof_version']
            assert Path(intent['root']) == root, intent['root']
            record = intent['before_registration']
            assert record['hive'] == 'HKCU' and record['view'] == 64
        else:
            identity = subprocess.run([dotnet, str(tests), '--recovery-registration-identity', str(root)],
                                      check=True, capture_output=True, text=True, timeout=30)
            record = json.loads(identity.stdout)
            assert record['all_users'] is False, record
        product = '{' + str(uuid.UUID(record['product_uuid'])) + '}'
        return r'Software\Microsoft\Windows\CurrentVersion\Uninstall' + '\\' + product

    def reject_changed_registration(root, original_status, label, path):
        if path is None:
            return
        import winreg
        try:
            key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, path, 0,
                                 winreg.KEY_READ | winreg.KEY_SET_VALUE | winreg.KEY_WOW64_64KEY)
            created = False
        except FileNotFoundError:
            key = winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, path, 0,
                                    winreg.KEY_READ | winreg.KEY_SET_VALUE | winreg.KEY_WOW64_64KEY)
            created = True
        try:
            if not created:
                assert Path(winreg.QueryValueEx(key, 'InstallLocation')[0]) == root
            try:
                winreg.QueryValueEx(key, 'WPILibRecoveryFixture')
                raise AssertionError('Unexpected fixture value already exists')
            except FileNotFoundError:
                pass
            winreg.SetValueEx(key, 'WPILibRecoveryFixture', 0, winreg.REG_BINARY, b'changed after capture')
            status = invoke(app, root, ['--command', 'recovery-status'], label + '-registry-changed')
            assert status['pending'], status
            if label.endswith('-started'):
                assert status['can_recover'] and status['action'] == 'rollback', status
                assert status['plan_id'] != original_status['plan_id'], status
            else:
                assert not status['can_recover'], status
            invoke(app, root, ['--command', 'recover', '--expected-plan', original_status['plan_id'],
                              '--confirm-recovery'], label + '-registry-apply', expect=False)
        finally:
            if not created:
                winreg.DeleteValue(key, 'WPILibRecoveryFixture')
            key.Close()
            if created:
                winreg.DeleteKeyEx(winreg.HKEY_CURRENT_USER, path, winreg.KEY_WOW64_64KEY)
        restored = invoke(app, root, ['--command', 'recovery-status'], label + '-registry-restored')
        assert restored['can_recover'] and restored['plan_id'] == original_status['plan_id'], restored
        report['registration_tamper_rejections'] = report.get('registration_tamper_rejections', 0) + 1

    def cleanup_registration(root, path, published=True):
        if path is None:
            return
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path, 0,
                                winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
                assert Path(winreg.QueryValueEx(key, 'InstallLocation')[0]) == root
                expected = (f'"{root / "WPILibManager.exe"}" --maintenance-action uninstall --root "{root}"'
                            if published else f'"{root / ".wpilib-engine.exe"}" --start-uninstaller')
                assert winreg.QueryValueEx(key, 'UninstallString')[0] == expected
        except FileNotFoundError:
            return
        # No recursion: successful fixtures own only this flat, verified key.
        winreg.DeleteKeyEx(winreg.HKEY_CURRENT_USER, path, winreg.KEY_WOW64_64KEY)

    def maintenance_entries(root, registration, empty=False):
        """Launch actual registered commands on Windows; review must not apply."""
        state_path = root / '.wpilib-manager.json'
        original = state_path.read_bytes()
        for action in (('uninstall',) if empty else ('modify', 'uninstall')):
            output = work / ('maintenance-' + action + ('-empty' if empty else '') + '.json')
            command = [str(executable(root)), '--maintenance-action', action, '--root', str(root),
                       '--ui-test-report', str(output)]
            if os.name == 'nt':
                import winreg
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, registration, 0,
                                    winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
                    entry = winreg.QueryValueEx(key, 'ModifyPath' if action == 'modify' else 'UninstallString')[0]
                    expected = f'"{executable(root)}" --maintenance-action {action} --root "{root}"'
                    assert entry == expected, entry
                    assert winreg.QueryValueEx(key, 'NoModify')[0] == 0
                # Use the command exactly as stored, with report-only instrumentation.
                command = entry + ' ' + subprocess.list2cmdline(['--ui-test-report', str(output)])
            result = subprocess.run(command, capture_output=True, text=True, timeout=90)
            output.with_suffix('.log').write_text(result.stdout + '\n' + result.stderr, encoding='utf-8')
            assert result.returncode == 0, result.stderr
            for suffix in ('json', 'compact.json', 'compact-details.json'):
                view = json.loads(output.with_suffix('.' + suffix).read_text())
                assert view['error'] is None and view['native_window'], view
                assert view['actions_visible'] and view['status_visible'], view
                if empty:
                    assert view['result']['packages'] == {}, view
                elif action == 'uninstall':
                    assert view['result']['cancelled'] and not view['result']['changed'], view
            if action == 'uninstall' and not empty:
                controls = json.loads(output.with_suffix('.review-ui.json').read_text())
                assert controls['apply_enabled'] and controls['storage_sufficient'], controls
                assert json.loads(output.with_suffix('.review.json').read_text())['operation'] == 'uninstall'
            assert state_path.read_bytes() == original, 'Maintenance entry applied changes without consent'
        report['public_maintenance_entry_checks'] = 3 if empty else 2

    def reject_changed_snapshot(root, original_status, label):
        """The delivered client must reject a damaged pre-operation backup."""
        directory = root.parent / ('.' + root.name + '.operation')
        manifest = json.loads((directory / 'snapshot.json').read_text())
        entries = manifest['entries']
        before = json.loads((directory / 'before.json').read_text())
        selected_payload = next(name for package in before['packages'].values()
                                for name in package['owned_files']
                                if entries.get(name, {}).get('kind') == 'file')
        for index, name in enumerate((selected_payload, '.wpilib-engine.ini')):
            entry = entries[name]
            path = directory / 'snapshot-data' / hashlib.sha256(name.encode()).hexdigest()
            assert digest(path) == entry['record']['sha256'], name
            original, metadata = path.read_bytes(), path.stat()
            try:
                path.write_bytes(original + b'changed recovery backup')
                status = invoke(app, root, ['--command', 'recovery-status'], label + f'-backup-{index}')
                assert status['pending'] and not status['can_recover'], status
                invoke(app, root, ['--command', 'recover', '--expected-plan', original_status['plan_id'],
                                  '--confirm-recovery'], label + f'-backup-{index}-apply', expect=False)
            finally:
                path.write_bytes(original)
                os.utime(path, ns=(metadata.st_atime_ns, metadata.st_mtime_ns))
            restored = invoke(app, root, ['--command', 'recovery-status'], label + f'-backup-{index}-restored')
            assert restored['can_finish'] and restored['plan_id'] == original_status['plan_id'], restored
        report['snapshot_tamper_rejections'] = 2

    def reject_changed_directory_metadata(root, original_status, label):
        """Prepared recovery must bind both root and nested directory metadata."""
        directory = root.parent / ('.' + root.name + '.operation')
        manifest = json.loads((directory / 'snapshot.json').read_text())
        assert manifest['schema'] == 2 and manifest['root']['kind'] == 'directory'
        assert manifest['entries']['installerResources']['kind'] == 'directory'
        for index, path in enumerate((root, root / 'installerResources')):
            original = path.stat()
            name = label + f'-directory-metadata-{index}'
            try:
                os.utime(path, ns=(original.st_atime_ns, original.st_mtime_ns + 1000000000))
                changed = invoke(app, root, ['--command', 'recovery-status'], name)
                assert changed['pending'] and not changed['can_recover'], changed
                invoke(app, root, ['--command', 'recover', '--expected-plan', original_status['plan_id'],
                                  '--confirm-recovery'], name + '-apply', expect=False)
            finally:
                os.utime(path, ns=(original.st_atime_ns, original.st_mtime_ns))
            restored = invoke(app, root, ['--command', 'recovery-status'], name + '-restored')
            assert restored['can_recover'] and restored['action'] == 'discard', restored
            assert restored['plan_id'] == original_status['plan_id'], restored
        report['directory_metadata_tamper_rejections'] = 2

    def reject_changed_macos_metadata(root, original_status, label):
        if sys.platform != 'darwin':
            return
        # Read the owned fault fixture's approved state; no journal is altered.
        after = json.loads((root.parent / ('.' + root.name + '.operation') / 'after.json').read_text())
        package = after['packages']['org.wpilib.elastic']
        name, record = next((name, record) for name, record in package['file_records'].items() if record.get('xattrs'))
        path = root / name
        attribute, expected = next(iter(record['xattrs'].items()))
        libc = ctypes.CDLL(None, use_errno=True)
        get = libc.getxattr
        get.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint32, ctypes.c_int]
        get.restype = ctypes.c_ssize_t
        put = libc.setxattr
        put.argtypes = get.argtypes
        put.restype = ctypes.c_int
        remove = libc.removexattr
        remove.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_int]
        remove.restype = ctypes.c_int
        encoded_path, encoded_name = os.fsencode(path), attribute.encode()
        data = ctypes.create_string_buffer(expected['size'])
        assert get(encoded_path, encoded_name, data, len(data), 0, 1) == len(data)
        original = data.raw
        for action in ('modified', 'missing'):
            try:
                if action == 'modified':
                    changed = bytes([original[0] ^ 1]) + original[1:]
                    assert put(encoded_path, encoded_name, changed, len(changed), 0, 1) == 0
                else:
                    assert remove(encoded_path, encoded_name, 1) == 0
                status = invoke(app, root, ['--command', 'recovery-status'], label + '-xattr-' + action)
                assert not status['can_recover'], status
                invoke(app, root, ['--command', 'recover', '--expected-plan', original_status['plan_id'],
                                  '--confirm-recovery'], label + '-xattr-' + action + '-apply', expect=False)
            finally:
                assert put(encoded_path, encoded_name, original, len(original), 0, 1) == 0
            status = invoke(app, root, ['--command', 'recovery-status'], label + '-xattr-restored-' + action)
            assert status['can_finish'] and status['plan_id'] == original_status['plan_id'], status
        unrelated = b'org.wpilib.installer.fixture'
        try:
            assert put(encoded_path, unrelated, b'test', 4, 0, 1) == 0
            status = invoke(app, root, ['--command', 'recovery-status'], label + '-unrelated-xattr')
            assert status['can_finish'], status
        finally:
            assert remove(encoded_path, unrelated, 1) == 0
        report['macos_metadata_tamper_rejections'] = report.get('macos_metadata_tamper_rejections', 0) + 2

    def verify_payloads(root):
        state = json.loads((root / '.wpilib-manager.json').read_text())
        for package in state['packages'].values():
            for name, record in package['file_records'].items():
                path = root / name
                if record['type'] == 'symlink':
                    assert path.is_symlink() and os.readlink(path) == record['target'], name
                else:
                    assert not path.is_symlink() and path.stat().st_size == record['size'], name
                    assert digest(path) == record['sha256'], name
                    if record.get('xattrs'):
                        from installer_tooling.macos_metadata import verify
                        verify(path, record['xattrs'])
        return state

    try:
        scenarios = [
            ('install', 'between-qt-operations'), ('install', 'prepared'), ('install', 'started'), ('install', 'worker-unrecorded'),
            ('install', 'completed'), ('install', 'saved-application'),
            ('update', 'prepared'), ('update', 'started'), ('update', 'completed'),
            ('remove', 'completed'), ('remove', 'maven-reconciled'), ('uninstall', 'state-saved'),
            *[(operation, 'qt-partial') for operation in ('install', 'update', 'remove', 'uninstall')],
        ]
        if os.name == 'nt':
            scenarios += [('install', 'registration-' + name) for name in
                          ('UninstallString', 'ModifyPath', 'DisplayIcon', 'NoModify', 'saved')]
        selected = getattr(a, 'scenario', None)
        if selected:
            known = {operation + '-' + checkpoint for operation, checkpoint in scenarios}
            assert set(selected) <= known, ('Unknown recovery scenario', selected)
            scenarios = [(operation, checkpoint) for operation, checkpoint in scenarios
                         if operation + '-' + checkpoint in selected]
            report['selected_scenarios'] = selected
        attempts = [(operation, checkpoint, 1) for operation, checkpoint in scenarios]
        for operation, checkpoint, attempt in attempts:
            scenario = operation + '-' + checkpoint
            label = scenario + (f'-attempt-{attempt}' if attempt > 1 else '')
            data = work / label
            data.mkdir()
            root = data / 'installation with spaces'
            download = data / 'download'
            local_app = executable(download)
            if sys.platform == 'darwin':
                shutil.copytree(app.parents[2], local_app.parents[2])
            else:
                local_app.parent.mkdir(parents=True)
                shutil.copy2(app, local_app)
            bundle = data / 'bundle.zip'
            mixed = checkpoint == 'between-qt-operations'
            shutil.copy2(a.candidate if mixed or operation == 'update' else a.baseline, bundle)
            before = None
            if operation != 'install' or mixed:
                # Language workloads no longer implicitly select desktop tools.
                # The candidate fixture upgrades Elastic, so update interruption
                # scenarios must explicitly install that component first.
                upgrade_component = ['--package', 'org.wpilib.elastic', '--package', 'org.wpilib.java'] if mixed or operation == 'update' or checkpoint == 'maven-reconciled' else []
                invoke(local_app, root, ['--command', 'install', '--bundle', str(a.baseline.resolve()),
                                       '--profile', 'cpp', *upgrade_component, '--accept-licenses'], label + '-baseline')
                before = verify_payloads(root)
            arguments = ['--command', operation, '--accept-licenses']
            if operation in ('install', 'update'):
                arguments += ['--bundle', str(bundle)]
                if operation == 'install':
                    # Elastic also owns the synthetic macOS signature metadata
                    # exercised after a completed fresh install.
                    arguments += ['--profile', 'cpp', '--package', 'org.wpilib.elastic']
            elif operation == 'remove':
                arguments += ['--package', 'org.wpilib.elastic' if checkpoint == 'maven-reconciled' else 'org.wpilib.cpp']
            if mixed:
                arguments += ['--package', 'org.wpilib.advantagescope']
            marker = data / 'checkpoint'
            missed = marker.with_suffix('.missed.json')
            with (work / (label + '-fault.log')).open('wb') as log:
                process = subprocess.Popen([
                    dotnet, str(tests), '--recovery-operation', str(assets), str(local_app),
                    checkpoint, str(marker), '--root', str(root), *arguments,
                ], stdout=log, stderr=subprocess.STDOUT)
                try:
                    deadline = time.monotonic() + 180
                    while not marker.exists() and not missed.exists():
                        assert process.poll() is None, f'{label}: exited before checkpoint; see fault log'
                        assert time.monotonic() < deadline, f'{label}: checkpoint timeout'
                        time.sleep(.05)
                    if not missed.exists():
                        assert marker.read_text() == checkpoint
                finally:
                    if process.poll() is None:
                        process.kill()  # This Popen owns the child; no persisted PID is trusted.
                    process.wait(timeout=15)
            if missed.exists():
                observation = json.loads(missed.read_text())
                assert checkpoint == 'qt-partial' and observation['worker_finished'], observation
                report.setdefault('missed_termination_windows', []).append(
                    {'scenario': scenario, 'attempt': attempt, **observation})
                # Keep this attempt's evidence, media and owned fixture. A completed
                # worker is not partial-mutation acceptance. Retry only this known
                # timing miss with a fresh installation, at most five times.
                assert attempt < 5, f'{scenario}: no partial termination in five attempts'
                attempts.append((operation, checkpoint, attempt + 1))
                continue
            local_app.unlink()
            bundle.unlink()
            status = invoke(app, root, ['--command', 'recovery-status'], label + '-status')
            assert status['pending']
            registration = registration_path(root)
            invoke(app, root, ['--command', 'list'], label + '-guard', expect=False)
            if checkpoint in ('between-qt-operations', 'worker-unrecorded', 'qt-partial', 'maven-reconciled'):
                assert status['can_recover'] and status['action'] == 'rollback' and not status['can_finish'], status
                if checkpoint == 'qt-partial':
                    partial = json.loads(marker.with_suffix('.partial.json').read_text())
                    assert partial['worker_was_running'] and partial['worker_exit_code'] != 0, partial
                    report.setdefault('partial_qt_mutations', []).append({'operation': operation, **partial})
                user = root / 'user-project.txt'
                root.mkdir(exist_ok=True)
                user.write_text('Unowned work created after interruption', encoding='utf-8')
                status = invoke(app, root, ['--command', 'recovery-status'], label + '-review')
                if operation == 'install' and not a.managed_recovery:
                    review(app, root, work / (label + '-review.json'))
                invoke(app, root, ['--command', 'recover', '--expected-plan', status['plan_id']], label + '-no-consent', expect=False)
                invoke(app, root, ['--command', 'recover', '--expected-plan', 'stale', '--confirm-recovery'], label + '-stale', expect=False)
                result = invoke(app, root, ['--command', 'recover', '--expected-plan', status['plan_id'], '--confirm-recovery'], label + '-rollback')
                assert result['action'] == 'rollback' and result['recovered'], result
                archive = Path(result['recovery_archive'])
                assert archive.parent == root.parent and archive.is_dir(), result
                assert (archive / 'snapshot.json').is_file() and list(archive.glob('rollback-*/snapshot.json'))
                assert user.read_text() == 'Unowned work created after interruption'
                assert not invoke(app, root, ['--command', 'recovery-status'], label + '-clear')['pending']
                if before is None:
                    assert not (root / '.wpilib-manager.json').exists()
                    assert invoke(app, root, ['--command', 'list'], label + '-empty')['inventory'] == {}
                    invoke(app, root, ['--command', 'install', '--bundle', str(a.baseline.resolve()), '--profile', 'cpp', '--accept-licenses'], label + '-retry-install')
                else:
                    assert verify_payloads(root) == before, 'Rollback did not restore original manager state and payloads'
                retained = executable(root)
                assert retained.is_file()
                invoke(retained, root, ['--command', 'list'], label + '-retained-list')
                invoke(retained, root, ['--command', 'uninstall', '--accept-licenses'], label + '-retained-uninstall')
                assert not verify_payloads(root)['packages'] and user.read_text() == 'Unowned work created after interruption'
                # A fresh retry reserves a new identity after rollback removes
                # the old key. Decode only this fixture's committed Qt settings.
                registration = registration_path(root)
            else:
                assert status['can_recover']
                if checkpoint == 'started':
                    assert status['phase'] == 'original-intact' and status['action'] == 'discard'
                    if operation == 'install' and not a.managed_recovery:
                        review(app, root, work / 'original-state-review.json')
                if operation in ('install', 'update') and checkpoint in ('prepared', 'started', 'completed'):
                    reject_changed_registration(root, status, label, registration)
                if operation in ('install', 'update') and checkpoint == 'completed':
                    reject_changed_macos_metadata(root, status, label)
                if operation == 'update' and checkpoint == 'prepared':
                    reject_changed_directory_metadata(root, status, label)
                if operation == 'update' and checkpoint == 'completed':
                    reject_changed_snapshot(root, status, label)
                if operation == 'install' and checkpoint == 'completed':
                    reject_changed_maintenance(root, status, label)
                    if not a.managed_recovery:
                        review(app, root, work / 'recovery-review.json')
                invoke(app, root, ['--command', 'recover', '--expected-plan', status['plan_id']],
                       label + '-no-consent', expect=False)
                invoke(app, root, ['--command', 'recover', '--expected-plan', 'stale',
                                  '--confirm-recovery'], label + '-stale', expect=False)
                result = invoke(app, root, ['--command', 'recover', '--expected-plan', status['plan_id'],
                                           '--confirm-recovery'], label + '-recover')
                assert result['recovered']
                assert not invoke(app, root, ['--command', 'recovery-status'], label + '-clear')['pending']
                if checkpoint in ('prepared', 'started') and operation == 'install':
                    assert not root.exists(), 'Preparation recovery created an installation'
                else:
                    state = verify_payloads(root)
                    if before:
                        assert state['offline_registry'] == before['offline_registry']
                    if checkpoint in ('prepared', 'started'):
                        assert state == before, 'Discarding update preparation changed manager state'
                    if operation == 'uninstall':
                        assert not state['packages']
                    retained = executable(root)
                    assert retained.is_file()
                    invoke(retained, root, ['--command', 'list'], label + '-retained-list')
                    if label == 'install-completed' and not a.managed_recovery:
                        maintenance_entries(root, registration)
                    invoke(retained, root, ['--command', 'uninstall', '--accept-licenses'],
                           label + '-retained-uninstall')
                    assert not verify_payloads(root)['packages']
                    if label == 'install-completed' and not a.managed_recovery:
                        maintenance_entries(root, registration, empty=True)
            report['checks'].append({'name': scenario, 'passed': True, 'attempt': attempt,
                                     'recovery_action': status['action']})
            cleanup_registration(root, registration, published=True)
            shutil.rmtree(data)  # Only this successful scenario's disposable files.
        report['status'] = 'passed'
    finally:
        atomic_json(a.report, report)
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('tests', 'assets', 'app', 'baseline', 'candidate', 'work', 'report'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--managed-recovery', action='store_true',
                        help='Local development only; does not establish packaged recovery acceptance')
    parser.add_argument('--scenario', action='append',
                        help='Run only this named scenario (repeatable); default runs all scenarios')
    check(parser.parse_args())
