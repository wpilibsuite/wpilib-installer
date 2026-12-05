"""Native external-archive installation, isolated offline maintenance and TUF updates."""
import argparse
from contextlib import nullcontext
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import xml.etree.ElementTree as ET

from check_client_offline import app_path, unpack_manifest
from installer_tooling.client_isolation import (
    MACOS_CLIENT_ISOLATION, MACOS_CLIENT_OFFLINE_POLICY, verify_macos_client_isolation,
)
from installer_tooling.common import atomic_json, digest
from installer_tooling.offline_acceptance import windows_firewall
from installer_tooling.windows_ci_firewall import windows_ci_firewall
from installer_tooling.payload import verify_installed
from installer_tooling.qt_engine import inventory
from native_process import run_bounded
from network_fixture import client_environment, wrap_server


def check(a):
    if a.isolation == MACOS_CLIENT_ISOLATION:
        verify_macos_client_isolation()
    fixture, work = a.fixture, a.work
    config = json.loads((fixture / 'config.json').read_text())
    work.mkdir(parents=True)
    download, media, root = work / 'download', work / 'usb', work / 'installation'
    if sys.platform == 'darwin':
        shutil.copytree(a.app.parents[2], download / 'WPILib Manager.app')
    else:
        download.mkdir()
        shutil.copy2(a.app, app_path(download))
    application = app_path(download)
    application_hash = digest(application)
    media.mkdir()
    bundles = []
    for name in ('baseline', 'candidate'):
        path = media / (name + '.zip')
        shutil.copyfile(next((fixture / name).glob('*.zip')), path)
        bundles.append(path)
    initial, current = map(unpack_manifest, bundles)
    upstream = fixture / 'store' / config['target'] / 'upstream'
    for revision in (1, 2):
        shutil.copyfile(upstream / f'editor-{revision}.zip', media / f'editor-{revision}.zip')
    env = {k: v for k, v in os.environ.items() if not k.startswith(('PYTHON', 'CARGO', 'RUSTUP', 'VIRTUAL_ENV', 'WPILIB_ASSET'))}
    env.pop('WAYLAND_DISPLAY', None)
    env.update(PATH=str(work / 'no-external-runtimes'), QT_QPA_PLATFORM='offscreen')
    client_environment(config, work, env)
    checks, requests = [], []
    def record(name, value):
        checks.append({'name': name, 'passed': True, 'response': value})
        atomic_json(a.report, {'schema': 1, 'phase': a.phase, 'target': config['target'], 'checks': checks,
                              'network_isolation': a.isolation, 'requests': requests, 'application_sha256': application_hash})
        print('PASS', name, flush=True)
        return value
    def cli(name, command, *extra, ok=True):
        result = run_bounded([application, '--command', command, '--root', root, *extra], env=env, cwd=work, timeout=300)
        (work / (name + '.log')).write_text(result.stdout + '\n' + result.stderr, encoding='utf-8')
        value = json.loads(result.stdout)
        assert (result.returncode == 0) == ok and (value['status'] == 'ok') == ok, (name, value, result.stderr)
        return record(name, value)
    def gui(name, command, *extra):
        report = work / (name + '.json')
        result = run_bounded([application, '--root', root, '--ui-test-report', report, '--ui-test-command', command, *extra],
                             env=env, cwd=work, timeout=300)
        (work / (name + '.log')).write_text(result.stdout + '\n' + result.stderr, encoding='utf-8')
        assert result.returncode == 0, result.stderr
        value = json.loads(report.read_text())
        assert not value.get('error'), value
        return record(name, value)
    editor, helper = 'org.example.editor', 'org.example.editor.tools'
    baseline, candidate = bundles
    cli('sidecar-catalog', 'verify', '--bundle', baseline)
    plan = cli('missing-prerequisite-preview', 'plan', '--operation', 'install', '--bundle', baseline, '--package', editor)
    assert not plan['archive_prerequisites']['ready'] and not root.exists()
    blocked = cli('missing-sidecar-rejected', 'install', '--bundle', baseline, '--package', editor, '--accept-licenses', ok=False)
    assert 'Missing offline archive' in blocked['message'] and not root.exists()
    if a.phase == 'offline':
        rejections = fixture / 'rejections'
        if not rejections.exists():
            # Support older local fixtures prepared before rejection bundles
            # moved to the producer. CI always supplies these public ZIPs.
            from sidecar_rejections import prepare_rejections
            rejections = work / 'rejections'
            prepare_rejections(fixture, rejections)
        for mutation in ('download-list', 'unapproved-origin', 'embedded-archive'):
            bad_bundle = rejections / ('bad-' + mutation + '.zip')
            rejected = cli(mutation + '-rejected', 'verify', '--bundle', bad_bundle, ok=False)
            expected = {'download-list': 'external downloads differ', 'unapproved-origin': 'not authorized',
                        'embedded-archive': 'must not be embedded'}[mutation]
            assert expected in rejected['message'] and not root.exists(), rejected
        offline_review = gui('missing-prerequisite-review', 'verify,install', '--bundle', baseline, '--package', editor,
                             '--no-download-assets', '--accept-licenses')
        assert not offline_review['download_assets']
        review = json.loads((work / 'missing-prerequisite-review.review-ui.json').read_text())
        assert not review['archives_ready'] and not review['apply_enabled'] and not root.exists()
        bad = work / 'wrong/editor-1.zip'
        bad.parent.mkdir()
        bad.write_text('wrong file')
        cli('wrong-sidecar-rejected', 'install', '--bundle', baseline, '--package', editor, '--asset', bad, '--accept-licenses', ok=False)
        assert not root.exists()
        cli('independent-tools-without-sidecar', 'install', '--bundle', baseline, '--profile', 'tools', '--accept-licenses')
        assert set(inventory(root)) == {helper}
        verify_installed(root, initial[helper])
        gui('local-archive-install', 'verify,install', '--bundle', baseline, '--package', editor,
            '--asset', media / 'editor-1.zip', '--accept-licenses')
        verify_installed(root, initial[editor])
        renamed = media / 'browser-renamed.zip'
        (media / 'editor-2.zip').rename(renamed)
        gui('local-archive-upgrade', 'verify,update', '--bundle', candidate, '--package', editor,
            '--asset', renamed, '--accept-licenses')
        verify_installed(root, current[editor])
        assert not (root / 'editor/Distribution/obsolete.txt').exists()
        shutil.rmtree(download)
        shutil.rmtree(media)
        application = app_path(root)
        cli('retained-source-verification', 'verify')
        # Simulate an older manager's inventory without flat tree locations.
        xml = ET.parse(root / 'components.xml')
        for package in xml.getroot().findall('Package'):
            for tree_name in package.findall('TreeName'):
                package.remove(tree_name)
        xml.write(root / 'components.xml', encoding='utf-8', xml_declaration=True)
        cli('retained-remove', 'remove', '--package', editor, '--accept-licenses')
        assert inventory(root) == {helper: '1.0.0'}
        verify_installed(root, initial[helper])
        cli('retained-reinstall', 'install', '--package', editor, '--accept-licenses')
        verify_installed(root, current[editor])
        state = json.loads((root / '.wpilib-manager.json').read_text())
        assert state['offline_registry']['registry_revision'] == 3
        archive_hash = digest(upstream / 'editor-2.zip')
        (work / '.installation.online/objects' / archive_hash).write_text('corrupt')
        cli('remove-with-corrupt-cache', 'remove', '--package', editor, '--accept-licenses')
        cli('corrupt-cache-reinstall-rejected', 'install', '--package', editor, '--accept-licenses', ok=False)
        assert set(inventory(root)) == {helper}
        cli('uninstall-without-media', 'uninstall', '--accept-licenses')
        assert inventory(root) == {}
    else:
        mode = {'redirect': True, 'tamper': False}
        class Handler(SimpleHTTPRequestHandler):
            def log_message(self, *_args): pass
            def do_GET(self):
                requests.append(self.path)
                if '/upstream/' in self.path and mode['redirect']:
                    self.send_response(302)
                    self.send_header('Location', '/forbidden-redirect-target')
                    self.end_headers()
                elif '/upstream/' in self.path and mode['tamper']:
                    data = (upstream / 'editor-1.zip').read_bytes()
                    self.send_response(200)
                    self.send_header('Content-Length', str(len(data)))
                    self.end_headers()
                    self.wfile.write(bytes([data[0] ^ 1]) + data[1:])
                else:
                    super().do_GET()
        server = ThreadingHTTPServer(('127.0.0.1', config['port']), partial(Handler, directory=str(fixture / 'store')))
        wrap_server(server, config)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            ready = cli('bundle-download-preview', 'plan', '--operation', 'install', '--bundle', baseline,
                        '--package', editor, '--download-assets')
            assert ready['archive_prerequisites']['ready'] and not requests and not root.exists()
            default_review = gui('bundle-download-default-review', 'verify,install', '--bundle', baseline, '--package', editor)
            assert default_review['download_assets']
            review = json.loads((work / 'bundle-download-default-review.review-ui.json').read_text())
            assert review['archives_ready'] and not requests and not root.exists()
            gui('download-progress', 'verify,download-progress-check', '--bundle', baseline, '--package', editor)
            for percent in (0, 42, 100):
                for suffix in ('', '-compact'):
                    progress = json.loads((work / f'download-progress.download-progress-{percent}{suffix}.json').read_text())
                    assert progress['progress_value'] == percent and not progress['progress_indeterminate']
                    assert progress['progress_total_bytes'] == 400 * 1024 * 1024
                    assert progress['status_visible'] and progress['actions_visible']
            assert not requests and not root.exists()
            cli('bundle-download-requires-licenses', 'install', '--bundle', baseline,
                '--package', editor, '--download-assets', ok=False)
            cli('cached-source-rejects-download-opt-in', 'plan', '--operation', 'install',
                '--cached', '--download-assets', '--package', editor, ok=False)
            bad = work / 'wrong/editor-1.zip'
            bad.parent.mkdir(); bad.write_text('wrong file')
            cli('bundle-download-rejects-wrong-local-file', 'install', '--bundle', baseline,
                '--package', editor, '--download-assets', '--asset', bad, '--accept-licenses', ok=False)
            assert not requests and not root.exists()
            cli('bundle-download-rejects-redirect', 'install', '--bundle', baseline,
                '--package', editor, '--download-assets', '--accept-licenses', ok=False)
            assert '/forbidden-redirect-target' not in requests and not root.exists()
            mode.update(redirect=False, tamper=True)
            cli('bundle-download-rejects-tampered-bytes', 'install', '--bundle', baseline,
                '--package', editor, '--download-assets', '--accept-licenses', ok=False)
            assert not root.exists()
            mode['tamper'] = False
            gui('bundle-download-default-install', 'verify,install', '--bundle', baseline,
                '--package', editor, '--accept-licenses')
            verify_installed(root, initial[editor])
            assert inventory(root) == {editor: '1.0.0'}
            assert requests and all('/upstream/editor-1.zip' in request for request in requests)
            saved_pin = json.loads((root / '.wpilib-manager.json').read_text())['offline_registry']
            shutil.rmtree(download); shutil.rmtree(media)
            application = app_path(root)
            count = len(requests)
            cli('bundle-download-retained-remove', 'remove', '--package', editor, '--accept-licenses')
            cli('bundle-download-retained-reinstall', 'install', '--package', editor,
                '--download-assets', '--accept-licenses')
            verify_installed(root, initial[editor])
            assert len(requests) == count
            mode['redirect'] = True
            if config.get('roots', 1) > 1024:
                pending = cli('root-history-pending', 'check-updates', '--online', ok=False)
                assert 'root-update-pending' in pending['message'], pending
            found = cli('online-upgrade-discovery', 'check-updates', '--online')
            assert any(p['id'] == editor and p['available'] == '3.0.0' for p in found['updates'])
            cli('upstream-redirect-rejected', 'update', '--online', '--accept-licenses', ok=False)
            assert inventory(root)[editor] == '1.0.0' and '/forbidden-redirect-target' not in requests
            mode['redirect'] = False
            # Review can reuse the verified catalog without disabling downloads
            # of the missing upstream archive required by this online upgrade.
            gui('offline-install-updated-online', 'verify,update', '--online', '--accept-licenses')
            release = json.loads((fixture / 'store' / config['target'] / 'editor/releases/3/release.json').read_text())['signed']
            verify_installed(root, next(p for p in release['packages'] if p['id'] == editor))
            assert inventory(root)[editor] == '3.0.0'
            assert json.loads((root / '.wpilib-manager.json').read_text())['offline_registry'] == saved_pin
            assert any('/upstream/editor-3.zip' in request for request in requests)
            assert not any('/editor/releases/' in request and request.split('?', 1)[0].endswith('upstream.zip') for request in requests)
        finally:
            server.shutdown(); thread.join(); server.server_close()
        count = len(requests)
        cli('online-cache-remove', 'remove', '--cached', '--package', editor, '--accept-licenses')
        cli('online-cache-reinstall', 'install', '--cached', '--package', editor, '--accept-licenses')
        assert inventory(root)[editor] == '3.0.0' and len(requests) == count
        cli('online-cache-uninstall', 'uninstall', '--accept-licenses')
    record('completed', {'status': 'passed', 'original_installer_removed': not download.exists(), 'media_removed': not media.exists()})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('app', 'fixture', 'work', 'report'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--phase', choices=('offline', 'online'), required=True)
    parser.add_argument('--worker', action='store_true')
    parser.add_argument('--isolation', default='none-online')
    a = parser.parse_args()
    for name in ('app', 'fixture', 'work', 'report'):
        setattr(a, name, getattr(a, name).resolve())
    if a.worker or a.phase == 'online':
        check(a)
        return
    args = [sys.executable, str(Path(__file__).resolve()), '--worker', '--phase', 'offline']
    for name in ('app', 'fixture', 'work', 'report'):
        args += ['--' + name, str(getattr(a, name))]
    context = nullcontext()
    if sys.platform == 'linux':
        # sudo may replace HOME; setpriv restores the user ID but not its profile.
        prefix = ['sudo', '-n', 'unshare', '-n', '--', 'setpriv', '--reuid', str(os.getuid()), '--regid', str(os.getgid()), '--init-groups', 'env',
                  f'HOME={Path.home()}',
                  *(f'{k}={os.environ[k]}' for k in ('DISPLAY', 'XAUTHORITY', 'LD_LIBRARY_PATH', 'PYTHONPATH') if k in os.environ)]
        args = [*prefix, *args, '--isolation', 'network-namespace']
    elif sys.platform == 'darwin':
        args = ['sandbox-exec', '-p', MACOS_CLIENT_OFFLINE_POLICY, *args, '--isolation', MACOS_CLIENT_ISOLATION]
    elif os.name == 'nt':
        if os.environ.get('GITHUB_ACTIONS') == 'true':
            context = windows_ci_firewall(max_seconds=900, diagnostics=a.work / 'firewall')
            args += ['--isolation', 'test-application-firewall']
        else:
            context = windows_firewall([app_path(a.work / 'download'), app_path(a.work / 'installation'),
                                       a.work / '.installation.operation/qt-worker/engine.exe', a.work / 'installation/.wpilib-engine.exe'], all_outbound=True)
            args += ['--isolation', 'all-outbound-firewall']
    else:
        raise ValueError('Unsupported platform')
    with context:
        # End a hung worker before the independent firewall watchdog expires.
        timeout = 840 if os.name == 'nt' and os.environ.get('GITHUB_ACTIONS') == 'true' else 1800
        subprocess.run(args, check=True, timeout=timeout)


if __name__ == '__main__':
    main()
