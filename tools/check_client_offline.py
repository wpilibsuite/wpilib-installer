"""Native GUI startup and NativeAOT/private-Qt offline lifecycle acceptance.
The Python driver is test tooling; every client operation launches the packaged
application in a separate directory with no Python/.NET/IFW on its PATH.
"""
import argparse
from contextlib import nullcontext
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import zipfile
import xml.etree.ElementTree as ET

from installer_tooling.client_isolation import (
    MACOS_CLIENT_ISOLATION, MACOS_CLIENT_OFFLINE_POLICY, verify_macos_client_isolation,
)
from installer_tooling.common import digest
from installer_tooling.qt_engine import executable, inventory
from installer_tooling.offline_acceptance import windows_firewall
from installer_tooling.windows_ci_firewall import windows_ci_firewall
from installer_tooling.payload import verify_installed


def app_path(root):
    return root / ('WPILibManager.exe' if os.name == 'nt' else 'WPILib Manager.app/Contents/MacOS/wpilib-manager' if sys.platform == 'darwin' else 'wpilib-manager')


def unpack_manifest(bundle):
    with zipfile.ZipFile(bundle) as archive:
        return {p['id']: p for name in archive.namelist() if name.endswith('/release.json')
                for p in json.loads(archive.read(name))['signed']['packages']}


def worker(a):
    if a.isolation == MACOS_CLIENT_ISOLATION:
        verify_macos_client_isolation()
    work = a.work.resolve()
    work.mkdir(parents=True)
    root = work / 'installation'
    initial, current = unpack_manifest(a.baseline), unpack_manifest(a.candidate)
    real = any(p.get('upstream') for p in current.values())
    primary = next(k for k in initial if k.endswith('.elastic'))
    secondary = next(k for k in initial if k.endswith('.advantagescope'))
    # Copy only the delivered app and browser ZIPs into an isolated user workspace.
    download = work / 'download'
    if sys.platform == 'darwin':
        shutil.copytree(a.app.resolve().parents[2], download / 'WPILib Manager.app')
    else:
        download.mkdir()
        shutil.copy2(a.app, app_path(download))
    media = work / 'usb'
    media.mkdir()
    baseline = media / 'baseline.zip'
    candidate = media / 'candidate.zip'
    shutil.copyfile(a.baseline, baseline)
    shutil.copyfile(a.candidate, candidate)
    application = app_path(download)
    signed_mac = sys.platform == 'darwin' and (download / 'WPILib Manager.app/Contents/_CodeSignature/CodeResources').is_file()
    notarized_mac = signed_mac and (download / 'WPILib Manager.app/Contents/CodeResources').is_file()
    # Reject accidental calls to python, cargo, binarycreator, repogen, etc.
    env = {k: v for k, v in os.environ.items() if not k.startswith(('PYTHON', 'CARGO', 'RUSTUP', 'VIRTUAL_ENV', 'WPILIB_ASSET'))}
    if sys.platform == 'linux':
        env.pop('WAYLAND_DISPLAY', None)  # native X11/Xvfb acceptance surface
    env['PATH'] = str(work / 'no-external-runtimes')
    env['QT_QPA_PLATFORM'] = 'offscreen'  # affects private Qt only; Avalonia uses native windowing
    checks = []

    def retained_signature(name):
        if signed_mac:
            bundle = root / 'WPILib Manager.app'
            subprocess.run(['/usr/bin/codesign', '--verify', '--strict', '--deep', str(bundle)], check=True, timeout=60)
            if notarized_mac:
                subprocess.run(['/usr/bin/xcrun', 'stapler', 'validate', str(bundle)], check=True, timeout=60)
            checks.append({'name': name, 'passed': True, 'notarized': notarized_mac})

    metadata_fixture = any('/metadata-demo/' in n for n in initial[primary]['owned_files'])

    def maven_indexes(location, outcome):
        if not metadata_fixture:
            return
        if 'maven_metadata' not in outcome:
            return
        assert outcome['maven_metadata']['status'] == 'ok', outcome
        state = json.loads((location / '.wpilib-manager.json').read_text())
        claims = {n: r for p in state['packages'].values() for n, r in p['file_records'].items()
                  if n.startswith('maven/org/wpilib/fixture/shared-dependency/')}
        for name, record in claims.items():
            assert digest(location / name) == record['sha256'], name
        for version in ('1.0', '2.0'):
            name = f'maven/org/wpilib/fixture/shared-dependency/{version}/shared-dependency-{version}.pom'
            assert (location / name).exists() == (name in claims), name

        module = location / 'maven/org/wpilib/fixture/metadata-demo'
        expected = {p.parent.name for p in module.glob('*/*.pom')}
        index = module / 'maven-metadata.xml'
        if expected:
            assert {e.text for e in ET.parse(index).findall('./versioning/versions/version')} == expected
            assert index.with_name(index.name + '.sha256').read_text().strip() == digest(index)
        else:
            assert not index.exists()

    def cli(name, command, *extra, ok=True):
        result = subprocess.run([str(application), '--command', command, '--root', str(root), *map(str, extra)],
                                env=env, cwd=work, capture_output=True, text=True, timeout=900)
        (work / (name + '.log')).write_text(result.stderr, encoding='utf-8')
        try:
            value = json.loads(result.stdout)
        except ValueError:
            raise AssertionError(f'{name}: no JSON response ({result.returncode}): {result.stdout}\n{result.stderr}')
        if (result.returncode == 0) != ok or (value['status'] == 'ok') != ok:
            raise AssertionError(f'{name}: {value}\n{result.stderr}')
        if ok:
            if metadata_fixture and command in ('install', 'update', 'remove', 'uninstall', 'recover') and value.get('changed'):
                assert 'maven_metadata' in value, value
            location = Path(extra[extra.index('--root') + 1]) if '--root' in extra else root
            maven_indexes(location, value)
        checks.append({'name': name, 'passed': True, 'response': value})
        return value

    def gui(name, command=None, *extra, ok=True):
        report = work / (name + '.json')
        args = [str(application), '--root', str(root), '--ui-test-report', str(report)]
        if command:
            args += ['--ui-test-command', command]
        started = time.monotonic()
        with subprocess.Popen([*args, *map(str, extra)], env=env, cwd=work,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as process:
            while not report.with_suffix('.startup.json').exists() and process.poll() is None:
                if time.monotonic() - started > 60:
                    process.kill()
                    raise AssertionError(f'{name}: no rendered startup report within 60 seconds')
                time.sleep(0.02)
            startup_wall_ms = round((time.monotonic() - started) * 1000)
            stdout, stderr = process.communicate(timeout=900)
            result = subprocess.CompletedProcess(args, process.returncode, stdout, stderr)
        (work / (name + '.log')).write_text(result.stdout + result.stderr, encoding='utf-8')
        if result.returncode:
            raise AssertionError(f'{name}: GUI exited {result.returncode}: {result.stderr}')
        first = json.loads(report.with_suffix('.startup.json').read_text())
        final = json.loads(report.read_text())
        assert first['native_window'] and first['elapsed_ms'] < 10000, first
        assert first['size'][0] >= 640 and Path(first['screenshot']).stat().st_size > 5000
        assert final['native_window'] and (final['error'] is None) == ok, final
        for frame in (first, final, json.loads(report.with_suffix('.compact.json').read_text()),
                      json.loads(report.with_suffix('.compact-details.json').read_text())):
            assert frame['status_visible'] and frame['actions_visible'], frame
            if frame['details_expanded']:
                assert frame['details_visible'], frame
        if not ok:
            assert final['status_text'].startswith('Unable to complete: '), final
        if command and ok:
            assert final['result']['status'] == 'ok', final
        if ok:
            location = Path(extra[extra.index('--root') + 1]) if '--root' in extra else root
            maven_indexes(location, final.get('result') or {})
        checks.append({'name': name, 'passed': True, 'startup_frame_ms': first['elapsed_ms'], 'startup_process_wall_ms': startup_wall_ms, 'final': final})
        return final

    startup = gui('startup')
    if not real and startup.get('wizard'):
        assert startup['workloads'] == {'java': True, 'cpp': True, 'python': True, 'tools': True}
        assert not startup['advanced_selection_expanded']
        wizard = gui('workload-wizard', 'verify,wizard-check', '--bundle', baseline)
        assert wizard['result']['wizard_combinations'] == 16
        assert wizard['result']['customization_preserved']

        legacy = work / 'legacy-same-root'
        (legacy / 'installUtils').mkdir(parents=True)
        marker = legacy / 'installUtils/legacy.txt'
        marker.write_text('Original legacy files')
        project = legacy / 'my-project.txt'
        project.write_text('User data')
        for destination in [legacy, *( [work / 'legacy-alias'] if os.name != 'nt' else [] )]:
            if destination != legacy:
                destination.symlink_to(legacy, target_is_directory=True)
            blocked = cli('legacy-blocked-' + destination.name, 'install', '--root', destination,
                          '--bundle', baseline, '--package', primary, '--accept-licenses', ok=False)
            assert 'Remove the previous installation' in blocked['message'], blocked
        guidance = gui('legacy-guidance', 'verify', '--root', legacy, '--bundle', baseline, ok=False)
        assert 'Remove the previous installation' in guidance['status_text'], guidance
        assert marker.read_text() == 'Original legacy files' and project.read_text() == 'User data'
        assert not (legacy / '.wpilib-manager.json').exists()
        shutil.rmtree(legacy / 'installUtils')
        # Removal is a user prerequisite, not automatic migration. Preserve their
        # project outside the destination before satisfying the empty-root policy.
        preserved = work / 'preserved-project.txt'
        project.rename(preserved)
        fresh = cli('legacy-removed-fresh-plan', 'plan', '--root', legacy, '--bundle', baseline,
                    '--package', primary)
        cli('legacy-removed-fresh-install', 'install', '--root', legacy, '--bundle', baseline,
            '--package', primary, '--expected-plan', fresh['plan_id'], '--accept-licenses')
        verify_installed(legacy, initial[primary])
        cli('legacy-removed-fresh-uninstall', 'uninstall', '--root', legacy, '--accept-licenses')
        assert preserved.read_text() == 'User data'
    if not real:
        mixed = work / 'mixed'
        base_args = ['--root', mixed, '--package', primary, '--package', 'org.wpilib.java']
        cli('mixed-baseline', 'install', *base_args, '--bundle', baseline, '--accept-licenses')
        previous = inventory(mixed)
        changes = [*base_args, '--bundle', candidate, '--package', secondary]
        plan = cli('mixed-plan', 'plan', '--operation', 'install', *changes)
        actions = {item['id']: item['action'] for item in plan['changes']}
        assert actions[primary] == 'update' and actions[secondary] == 'install'
        assert actions['org.wpilib.java'] == 'keep'
        cli('mixed-no-consent', 'install', *changes, '--expected-plan', plan['plan_id'], ok=False)
        assert inventory(mixed) == previous
        result = cli('mixed-apply', 'install', *changes, '--expected-plan', plan['plan_id'], '--accept-licenses')
        expected = {name: current[name]['version'] for name in previous.keys() | {secondary}}
        assert result['inventory'] == inventory(mixed) == expected
        for name in expected:
            verify_installed(mixed, current[name])
        saved = (mixed / '.wpilib-manager.json').read_bytes()
        repeat = cli('repeat-preview', 'plan', '--operation', 'install', *changes)
        assert not repeat['changed'] and not repeat['licenses'] and not repeat['selected_payload_bytes']
        cli('repeat-stale', 'install', *changes, '--expected-plan', plan['plan_id'], ok=False)
        unchanged = cli('repeat-install', 'install', *changes, '--expected-plan', repeat['plan_id'])
        assert not unchanged['changed'] and inventory(mixed) == expected
        assert (mixed / '.wpilib-manager.json').read_bytes() == saved
        assert not (work / '.mixed.operation').exists()
        log = (work / 'repeat-install.log').read_text()
        assert all(marker not in log for marker in ('Applying ', 'Copying offline bundle', 'Staging interrupted'))
        empty = gui('mixed-local-uninstall', 'list,uninstall', '--root', mixed, '--accept-licenses')
        assert not empty['package_labels'] and not any(empty['workloads'].values())
        assert not empty['selection']['checked'] and not empty['selection']['available_profiles']
    failed = gui('invalid-media', 'verify,retry', '--bundle', media / 'missing.zip', ok=False)
    assert failed['retry_attempts'] == 1 and failed['retry_visible'] and failed['retry_command'] == 'verify'
    if not real:
        gui('profile-selection', 'verify', '--bundle', baseline, '--profile', 'python')
        shown = json.loads((work / 'profile-selection.json').read_text())['selection']
        assert set(shown['roots']) == {'org.robotpy.sdk', 'org.robotpy.deploy'}, shown
        assert set(shown['required']) == {'org.robotpy.python', 'org.wpilib.runtime'}, shown
        assert set(shown['checked']) == set(shown['roots']) | set(shown['required']), shown
        assert shown['required_disabled'] and shown['profile'] == 'python', shown
        assert not root.exists(), 'Selecting a profile must not create an installation'

    install_plan = cli('preview-install', 'plan', '--operation', 'install', '--bundle', baseline, '--package', primary)
    assert not root.exists(), 'Preview must not create an installation'
    assert {p['id'] for p in install_plan['changes']} >= {primary}
    assert install_plan['payload_sizes_complete'] and install_plan['selected_payload_bytes'] > 0
    assert install_plan['storage']['sufficient'] and install_plan['storage']['filesystems']
    for volume in install_plan['storage']['filesystems']:
        assert volume['required_bytes'] > volume['additional_bytes'] > 0
        assert volume['available_bytes'] >= volume['required_bytes']
    rejected = cli('changed-plan-rejected', 'install', '--bundle', candidate, '--package', primary,
                   '--expected-plan', install_plan['plan_id'], '--accept-licenses', ok=False)
    assert 'Review a new plan' in rejected['message'] and not root.exists()
    gui('cancelled-bundle-copy', 'verify', '--bundle', baseline,
        '--ui-test-cancel-on', 'Copying offline bundle')
    copying = json.loads((work / 'cancelled-bundle-copy.cancel-ready.json').read_text())
    assert copying['operation_stage'] == 'CopyingBundle' and copying['progress_total_bytes'] > 0
    assert not copying['progress_indeterminate'] and copying['progress_value'] == 0
    assert copying['status_text'].startswith('Copying offline bundle:') and copying['cancel_enabled']
    assert not root.exists(), 'Cancelling the copy must not create an installation'
    gui('cancelled-verification', 'verify', '--bundle', baseline,
        '--ui-test-cancel-on', 'Verifying offline bundle')
    canceled = json.loads((work / 'cancelled-verification.json').read_text())
    assert canceled['cancellation_test_triggered'] and canceled['result']['cancelled'] and not root.exists()
    ready = json.loads((work / 'cancelled-verification.cancel-ready.json').read_text())
    requested = json.loads((work / 'cancelled-verification.cancel-requested.json').read_text())
    assert ready['cancel_visible'] and ready['cancel_enabled']
    compact_cancel = json.loads((work / 'cancelled-verification.cancel-ready-compact.json').read_text())
    assert compact_cancel['cancel_visible'] and compact_cancel['status_visible'] and compact_cancel['actions_visible']
    assert requested['cancel_visible'] and not requested['cancel_enabled']
    retried = gui('retry-cancelled-install', 'verify,install,retry', '--bundle', baseline,
                  '--package', primary, '--accept-licenses',
                  '--ui-test-cancel-on', 'Verifying offline bundle metadata')
    assert retried['retry_attempts'] == 1 and retried['result']['cancelled'] and not root.exists()
    retry_review = json.loads((work / 'retry-cancelled-install.review-ui.json').read_text())
    assert retry_review['license_text_loaded'] and not retry_review['apply_enabled']
    retry_ready = json.loads((work / 'retry-cancelled-install.retry-available.json').read_text())
    assert retry_ready['retry_visible'] and retry_ready['retry_command'] == 'install'
    gui('cancelled-install-review', 'install', '--bundle', baseline, '--package', primary)
    cancelled = json.loads((work / 'cancelled-install-review.json').read_text())
    assert cancelled['result']['cancelled'] and not root.exists()
    assert (work / 'cancelled-install-review.review.png').stat().st_size > 5000
    # GUI event-loop automation invokes the same background handler as the buttons.
    installed_view = gui('offline-install', 'verify,install', '--bundle', baseline, '--package', primary, '--expected-plan', install_plan['plan_id'], '--accept-licenses', '--ui-test-cancel-on', 'Applying install:')
    assert installed_view['cancellation_test_triggered'] and not installed_view['result'].get('cancelled', False)
    applying = json.loads((work / 'offline-install.cancel-requested.json').read_text())
    assert applying['cancel_visible'] and not applying['cancel_enabled']
    assert '; installed ' + initial[primary]['version'] in installed_view['package_labels'][primary]
    assert '; not installed' in installed_view['package_labels'][secondary]
    shown_plan = json.loads((work / 'offline-install.review.json').read_text())
    assert shown_plan['plan_id'] == install_plan['plan_id']
    if not real:
        assert all(item['available'] for item in shown_plan['licenses'])
        assert any('Synthetic test payload' in item['text'] for item in shown_plan['licenses'])
    review_ui = json.loads((work / 'offline-install.review-ui.json').read_text())
    assert review_ui['license_text_loaded'] and review_ui['storage_sufficient'] and review_ui['apply_enabled']
    assert (work / 'offline-install.review-licenses.png').stat().st_size > 5000
    assert (work / 'offline-install.review.png').stat().st_size > 5000
    assert root.joinpath('.wpilib-manager.json').exists()
    for p in inventory(root):
        verify_installed(root, initial[p])
    assert primary in inventory(root) and secondary not in inventory(root)
    if metadata_fixture:
        # External installation/removal is intentionally outside the manager's package inventory.
        external = root / 'maven/org/wpilib/fixture/metadata-demo/9.0'
        external.mkdir()
        (external / 'metadata-demo-9.0.pom').write_text('<project><groupId>org.wpilib.fixture</groupId><artifactId>metadata-demo</artifactId><version>9.0</version></project>')
        refreshed = cli('refresh-external-maven-artifact', 'refresh-maven-metadata')
        assert refreshed['artifacts'] >= 1
        assert '9.0' in (external.parent / 'maven-metadata.xml').read_text()
        shutil.rmtree(external)
        cli('refresh-removed-external-maven-artifact', 'refresh-maven-metadata')
        cli('install-shared-maven-consumer', 'install', '--package', 'org.wpilib.java', '--accept-licenses')
        shared = root / 'maven/org/wpilib/fixture/shared-dependency/1.0/shared-dependency-1.0.pom'
        original_shared = shared.read_bytes()
        cli('remove-original-maven-owner', 'remove', '--package', primary, '--accept-licenses')
        assert shared.read_bytes() == original_shared
        cli('reinstall-original-maven-owner', 'install', '--package', primary, '--accept-licenses')
        assert shared.read_bytes() == original_shared

        assert '9.0' not in (external.parent / 'maven-metadata.xml').read_text()
    retained_signature('installed-manager-signature')
    # Delete both original application and baseline media. Maintenance must be self-contained.
    shutil.rmtree(download)
    baseline.unlink()
    application = app_path(root)
    gui('installed-startup')
    cli('cached-verification', 'verify')
    collision = root / initial[secondary]['owned_files'][0]
    collision.parent.mkdir(parents=True, exist_ok=True)
    collision.write_text('User content must not be replaced')
    before_collision = inventory(root)
    blocked = cli('user-file-collision-rejected', 'install', '--package', secondary, '--accept-licenses', ok=False)
    assert 'user-owned path' in blocked['message'], blocked
    assert collision.read_text() == 'User content must not be replaced' and inventory(root) == before_collision
    collision.unlink()
    cli('baseline-cache-add', 'install', '--package', secondary, '--accept-licenses')
    verify_installed(root, initial[secondary])
    result = cli('discover-updates', 'check-updates', '--bundle', candidate)
    expected_updates = {name for name in inventory(root) if current[name]['version'] != initial[name]['version']}
    assert {u['id'] for u in result['updates']} == expected_updates, result
    updated_view = gui('offline-upgrade', 'verify,update', '--bundle', candidate, '--accept-licenses')
    assert updated_view['result']['updates'] == [], updated_view
    assert '; installed ' + current[primary]['version'] in updated_view['package_labels'][primary]
    for p in inventory(root):
        verify_installed(root, current[p])
    upgraded = inventory(root)
    assert upgraded[primary] == current[primary]['version'] != initial[primary]['version']
    candidate.unlink()
    retained_signature('upgraded-manager-signature')
    verify_installed(root, current[secondary])
    # Remove a leaf and put it back using retained media, no original application or ZIPs.
    removed_view = gui('cached-remove', 'verify,remove', '--package', secondary, '--accept-licenses')
    assert '; not installed' in removed_view['package_labels'][secondary]
    assert '; installed ' + current[primary]['version'] in removed_view['package_labels'][primary]
    assert secondary not in inventory(root)
    for name in current[secondary]['owned_files']:
        assert not (root / name).exists(), name
    cli('cached-reinstall', 'install', '--package', secondary, '--accept-licenses')
    verify_installed(root, current[secondary])
    if not real:
        cli('dependency-removal-rejected', 'remove', '--package', 'org.wpilib.runtime', '--accept-licenses', ok=False)
        cli('robotpy-profile', 'install', '--profile', 'python', '--accept-licenses')
        for name in ['org.robotpy.python', 'org.robotpy.sdk', 'org.robotpy.deploy']:
            verify_installed(root, current[name])
    saved_state = (root / '.wpilib-manager.json').read_bytes()
    cli('old-media-no-downgrade', 'update', '--bundle', a.baseline, '--accept-licenses')
    assert inventory(root)[primary] == current[primary]['version']
    assert (root / '.wpilib-manager.json').read_bytes() == saved_state
    cli('old-media-install-rejected', 'install', '--bundle', a.baseline, '--package', primary, '--accept-licenses', ok=False)
    # Cache is verified every time. An edited cache must not change Qt inventory or state.
    state = json.loads(saved_state)
    cache = root / '.wpilib-manager' / (state['bundle_sha256'] + '.zip')
    before = inventory(root)
    with cache.open('r+b') as f:
        original = f.read(1); f.seek(0); f.write(b'X')
    cli('corrupt-cache-rejected', 'verify', ok=False)
    with cache.open('r+b') as f:
        f.write(original)
    assert inventory(root) == before
    # A malicious outer archive must never escape its extraction directory.
    bad = work / 'bad.zip'
    with zipfile.ZipFile(bad, 'w') as z:
        z.writestr('../escaped', 'rejected')
    cli('zip-traversal-rejected', 'verify', '--bundle', bad, ok=False)
    # Signature rejection using a structurally intact bundle with one edited envelope.
    with zipfile.ZipFile(a.candidate) as src, zipfile.ZipFile(bad, 'w', zipfile.ZIP_STORED) as dst:
        for name in src.namelist():
            data = src.read(name)
            if name.endswith('/registry.json'):
                envelope = json.loads(data)
                envelope['signed']['revision'] += 1
                data = json.dumps(envelope).encode()
            dst.writestr(name, data)
    cli('invalid-registry-signature', 'verify', '--bundle', bad, ok=False)
    bad.unlink()
    assert inventory(root) == before and (root / '.wpilib-manager.json').read_bytes() == saved_state
    cli('final-cached-verification', 'verify')
    # All-package uninstall uses only installed records, not repository metadata.
    sentinel = root / 'user-project.txt'
    sentinel.write_text('User files survive package removal')
    nested_sentinel = (root / current[primary]['owned_files'][0]).parent / 'user-notes-not-package-owned.txt'
    assert nested_sentinel.relative_to(root).as_posix() not in current[primary]['owned_files']
    nested_sentinel.write_text('Nested user file survives too')
    before = inventory(root)
    cli('uninstall-confirmation-required', 'uninstall', ok=False)
    assert inventory(root) == before
    uninstall_plan = cli('preview-uninstall', 'plan', '--operation', 'uninstall')
    assert {p['id'] for p in uninstall_plan['changes']} == set(before)
    assert all(p['action'] == 'remove' for p in uninstall_plan['changes'])
    assert inventory(root) == before
    empty_view = gui('uninstall-all-offline', 'verify,uninstall', '--expected-plan', uninstall_plan['plan_id'], '--accept-licenses')
    assert empty_view['package_labels'] and all('; not installed' in label for label in empty_view['package_labels'].values())
    assert not inventory(root) and sentinel.read_text() == 'User files survive package removal'
    assert nested_sentinel.read_text() == 'Nested user file survives too'
    for component in before:
        for name in current[component]['owned_files']:
            assert not (root / name).exists(), name
    assert application.is_file() and cache.is_file()
    empty_state = (root / '.wpilib-manager.json').read_bytes()
    empty_plan = cli('preview-empty-uninstall', 'plan', '--operation', 'uninstall')
    assert not empty_plan['changes'] and not empty_plan['changed']
    cli('stale-empty-uninstall-rejected', 'uninstall', '--expected-plan', uninstall_plan['plan_id'], ok=False)
    assert not cli('empty-uninstall-idempotent', 'uninstall', '--expected-plan', empty_plan['plan_id'])['changed']
    empty_repeat = gui('empty-uninstall-gui', 'list,uninstall')
    assert not empty_repeat['result']['changed'] and not empty_repeat['result']['inventory']
    assert empty_repeat['status_text'] == 'No package changes were needed.'
    assert not (work / 'empty-uninstall-gui.review.json').exists()
    assert (root / '.wpilib-manager.json').read_bytes() == empty_state
    assert not (work / '.installation.operation').exists()
    assert sentinel.read_text() == 'User files survive package removal'
    cli('reinstall-after-uninstall', 'install', '--package', primary, '--accept-licenses')
    verify_installed(root, current[primary])
    # Cleanup needs its own reviewed approval; licenses are not consent to delete
    # cached media. Run entirely offline using only the retained application.
    objects = work / '.installation.online/objects'
    objects.mkdir(parents=True, exist_ok=True)
    partial = objects / ('a' * 64 + '.partial')
    partial.write_bytes(b'interrupted download')
    unknown = objects / 'user-notes.txt'
    unknown.write_text('Not a reserved cache file')
    trust = work / '.installation.online/tuf/cleanup-sentinel.json'
    trust.parent.mkdir(parents=True, exist_ok=True)
    trust.write_text('Trust history is never a cleanup candidate')
    saved_state = (root / '.wpilib-manager.json').read_bytes()
    before = inventory(root)
    plan = cli('preview-cache-cleanup', 'plan', '--operation', 'clean-cache')
    paths = [Path(f['path']) for f in plan['files']]
    assert cache in paths and partial in paths and unknown not in paths and trust not in paths
    cli('cache-cleanup-distinct-consent', 'clean-cache', '--expected-plan', plan['plan_id'], '--accept-licenses', ok=False)
    cli('cache-cleanup-stale-plan', 'clean-cache', '--expected-plan', '0' * 64, '--confirm-cache-cleanup', ok=False)
    assert all(p.is_file() for p in paths)
    canceled = gui('cancel-cache-cleanup', 'clean-cache', '--accept-licenses')
    assert canceled['result']['cancelled'] and all(p.is_file() for p in paths)
    review = json.loads((work / 'cancel-cache-cleanup.cleanup-review-ui.json').read_text())
    assert not review['apply_enabled'] and not review['confirmed'] and review['footer_visible']
    cleaned = gui('clean-download-cache', 'clean-cache', '--expected-plan', plan['plan_id'], '--confirm-cache-cleanup')
    assert cleaned['result']['removed_files'] == len(paths) and all(not p.exists() for p in paths)
    assert inventory(root) == before and (root / '.wpilib-manager.json').read_bytes() == saved_state
    assert application.is_file() and sentinel.is_file() and nested_sentinel.is_file()
    assert unknown.read_text() == 'Not a reserved cache file'
    assert trust.read_text() == 'Trust history is never a cleanup candidate'
    verify_installed(root, current[primary])
    empty = cli('empty-cache-cleanup-plan', 'plan', '--operation', 'clean-cache')
    assert not empty['files']
    cli('empty-cache-cleanup-idempotent', 'clean-cache', '--expected-plan', empty['plan_id'], '--confirm-cache-cleanup')
    # Selected removal also uses only installed records: even an explicitly
    # missing source must not prevent maintenance after cache cleanup.
    if not real:
        blocked = cli('dependency-removal-after-cache-cleanup', 'remove', '--package', 'org.wpilib.runtime',
                      '--accept-licenses', ok=False)
        assert blocked['message'].startswith('Cannot remove dependency of installed package ')
    removal = cli('preview-local-removal-after-cleanup', 'plan', '--operation', 'remove',
                  '--package', primary, '--bundle', media / 'missing.zip')
    assert {p['id'] for p in removal['changes']} == {primary}
    cli('local-removal-confirmation-required', 'remove', '--package', primary, ok=False)
    cli('local-removal-stale-plan-rejected', 'remove', '--package', primary,
        '--expected-plan', '0' * 64, '--accept-licenses', ok=False)
    assert inventory(root) == before
    local = gui('local-package-removal-after-cleanup', 'list,remove', '--package', primary,
                '--bundle', media / 'missing.zip', '--expected-plan', removal['plan_id'], '--accept-licenses')
    assert local['catalog_kind'] == 'installed' and primary not in local['package_labels']
    assert set(local['package_labels']) == set(inventory(root))
    assert set(local['selection']['roots']) == set(inventory(root))
    assert 'tools' not in local['selection']['available_profiles']
    assert all('available ' not in label for label in local['package_labels'].values())
    assert inventory(root) == {k: v for k, v in before.items() if k != primary}
    assert all(not (root / name).exists() for name in current[primary]['owned_files'])
    assert sentinel.is_file() and trust.is_file() and unknown.is_file()
    cli('uninstall-after-cache-cleanup', 'uninstall', '--accept-licenses')
    assert not inventory(root) and sentinel.is_file()
    cli('reinstall-with-new-media-after-cleanup', 'install', '--bundle', a.candidate, '--package', primary, '--accept-licenses')
    retained_signature('retained-manager-signature-after-maintenance')
    verify_installed(root, current[primary])
    result = {'schema': 1, 'target': sys.platform, 'isolation': a.isolation, 'payload_kind': 'upstream-releases' if real else 'prototype-fixtures',
              'application_sha256': digest(application), 'checks': checks, 'inventory': inventory(root),
              'original_application_deleted': not download.exists(), 'original_media_deleted': not any(media.iterdir()),
              'external_runtime_path': env['PATH']}
    a.report.parent.mkdir(parents=True, exist_ok=True)
    a.report.write_text(json.dumps(result, indent=2), encoding='utf-8')
    print(f"Passed {len(checks)} native manager checks ({a.isolation})", flush=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for name in ['app', 'baseline', 'candidate', 'work', 'report']:
        p.add_argument('--' + name, type=Path, required=True)
    p.add_argument('--worker', action='store_true')
    p.add_argument('--isolation', default='none-local-development')
    p.add_argument('--no-isolation', action='store_true')
    a = p.parse_args()
    for name in ['app', 'baseline', 'candidate', 'work', 'report']:
        setattr(a, name, getattr(a, name).resolve())
    if a.worker or a.no_isolation:
        worker(a)
        return
    args = [sys.executable, str(Path(__file__).resolve()), '--worker']
    for name in ['app', 'baseline', 'candidate', 'work', 'report']:
        args += ['--' + name, str(getattr(a, name).resolve())]
    context = nullcontext()
    if sys.platform == 'linux':
        # sudo can set HOME=/root; setpriv changes UID without restoring HOME.
        # Keep the invoking user's profile available to native shortcut setup.
        prefix = ['sudo', '-n', 'unshare', '-n', '--', 'setpriv', '--reuid', str(os.getuid()), '--regid', str(os.getgid()), '--init-groups', 'env',
                  f'HOME={Path.home()}',
                  *(f'{k}={os.environ[k]}' for k in ['DISPLAY', 'XAUTHORITY', 'LD_LIBRARY_PATH', 'PYTHONPATH'] if k in os.environ)]
        args = [*prefix, *args, '--isolation', 'network-namespace']
    elif sys.platform == 'darwin':
        args = ['sandbox-exec', '-p', MACOS_CLIENT_OFFLINE_POLICY, *args, '--isolation', MACOS_CLIENT_ISOLATION]
    elif os.name == 'nt':
        w = a.work.resolve()
        programs = [app_path(w / 'download'), app_path(w / 'installation'),
                    w / '.installation.operation/qt-worker/engine.exe', w / 'installation/.wpilib-engine.exe']
        if os.environ.get('GITHUB_ACTIONS') == 'true':
            # Keep runner heartbeats reachable while denying every test executable,
            # including private coordinator copies whose paths are generated at launch.
            context = windows_ci_firewall(max_seconds=900, diagnostics=a.work / 'firewall')
            args += ['--isolation', 'test-application-firewall']
        else:
            context = windows_firewall(programs, all_outbound=True)
            args += ['--isolation', 'all-outbound-firewall']
    else:
        raise ValueError('Unsupported platform')
    with context:
        # End a hung worker before the independent firewall watchdog expires.
        timeout = 840 if os.name == 'nt' and os.environ.get('GITHUB_ACTIONS') == 'true' else 3600
        subprocess.run(args, check=True, timeout=timeout)


if __name__ == '__main__':
    main()
