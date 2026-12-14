"""Native HTTP/TUF and offline-to-online lifecycle acceptance. Python is test tooling only."""
import argparse
from datetime import datetime, timedelta, timezone
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time

from check_client_offline import app_path, unpack_manifest
from network_fixture import authenticated_proxy, client_environment, load_certificate, wrap_server
from installer_tooling.common import atomic_json, digest
from installer_tooling.qt_engine import inventory
from installer_tooling.payload import verify_installed
from installer_tooling.tuf_repository import DirectoryStore, ROLES, publish_catalog
from installer_tooling.repository import publisher_catalog


def check(a):
    fixture = a.fixture.resolve()
    config = json.loads((fixture / 'online-fixture.json').read_text())
    home = Path(config['home'])
    source = json.loads((fixture / 'online-source.json').read_text())
    registry = json.loads((fixture / 'online-registry.json').read_text())
    origin = home / 'store' / source['target']
    def bundle_for(name):
        directory = fixture / name
        if config['real']:
            directory /= 'current'
        bundles = list(directory.glob('*.zip'))
        assert len(bundles) == 1, (name, bundles)
        return bundles[0]

    baseline, candidate = bundle_for('baseline'), bundle_for('candidate')
    initial, current = unpack_manifest(baseline), unpack_manifest(candidate)
    primary = next(k for k in initial if k.endswith('.elastic'))
    secondary = next(k for k in initial if k.endswith('.advantagescope'))
    work = a.work.resolve()
    work.mkdir(parents=True)
    root = work / 'installation'
    download = work / 'download'
    if sys.platform == 'darwin':
        shutil.copytree(a.app.resolve().parents[2], download / 'WPILib Manager.app')
    else:
        download.mkdir()
        shutil.copy2(a.app, app_path(download))
    application = app_path(download)
    env = {k: v for k, v in os.environ.items() if not k.startswith(('PYTHON', 'CARGO', 'RUSTUP', 'VIRTUAL_ENV', 'WPILIB_ASSET'))}
    env.pop('WAYLAND_DISPLAY', None)
    env.update(PATH=str(work / 'no-runtimes'), QT_QPA_PLATFORM='offscreen')
    network_settings = client_environment(config, work, env)
    checks, requests = [], []
    leaked_credentials = []
    mode = {'status': None, 'path': None}
    transfer = {'path': None, 'cut': 0, 'interrupted': False, 'ranges': []}

    class Handler(SimpleHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'
        # Headers and small metadata bodies are separate writes. Avoid delayed
        # ACK stalls on every root-history response over persistent connections.
        disable_nagle_algorithm = True

        def log_message(self, *args):
            pass

        def handle(self):
            try:
                super().handle()
            except (ConnectionResetError, BrokenPipeError):
                pass  # Native process exit/cancellation closes persistent TLS streams.

        def do_GET(self):
            requests.append(self.path)
            if self.headers.get('Authorization') or self.headers.get('Proxy-Authorization'):
                leaked_credentials.append(self.path)
            if mode['status'] and (mode['path'] is None or mode['path'] in self.path):
                self.send_error(mode['status'])
            elif self.path == transfer['path']:
                payload_file = Path(self.translate_path(self.path))
                size, cut = payload_file.stat().st_size, transfer['cut']
                transfer['ranges'].append(self.headers.get('Range'))
                if not transfer['interrupted']:
                    transfer['interrupted'] = True
                    self.send_response(200)
                    self.send_header('Content-Length', str(size))
                    self.end_headers()
                    with payload_file.open('rb') as stream:
                        self.wfile.write(stream.read(cut))
                    self.wfile.flush()
                    self.close_connection = True  # Deliberately truncate the response.
                elif self.headers.get('Range') == f'bytes={cut}-':
                    self.send_response(206)
                    self.send_header('Content-Length', str(size - cut))
                    self.send_header('Content-Range', f'bytes {cut}-{size - 1}/{size}')
                    self.end_headers()
                    with payload_file.open('rb') as stream:
                        stream.seek(cut)
                        shutil.copyfileobj(stream, self.wfile)
                else:
                    self.send_error(416)
            else:
                super().do_GET()

    class Server(ThreadingHTTPServer):
        # Publisher and payload transfers are concurrent. Allow queued loopback
        # connections while macOS schedules handler threads during short bursts.
        request_queue_size = 64

    server = wrap_server(Server(('127.0.0.1', config['port']), partial(Handler, directory=str(home / 'store'))), config)
    thread = threading.Thread(target=server.serve_forever, daemon=True)

    def report():
        atomic_json(a.report, {'schema': 1, 'target': source['target'], 'real_packages': config['real'],
                              'checks': checks, 'requests': requests, 'external_runtime_path': env['PATH'],
                              'application_sha256': digest(application), 'root_history': config['roots'], 'tls': bool(config.get('tls'))})

    def record(name, response):
        checks.append({'name': name, 'passed': True, 'response': response})
        report()
        print('PASS', name, flush=True)
        return response

    last_cli_seconds = 0.0

    def cli(name, command='verify', *extra, ok=True, install_root=None, implicit=False):
        nonlocal last_cli_seconds
        started = time.monotonic()
        args = [str(application), '--command', command]
        if not implicit:
            args += ['--root', str(install_root or root)]
        p = subprocess.run([*args, *map(str, extra)], env=env, cwd=work, capture_output=True, text=True, timeout=900)
        last_cli_seconds = time.monotonic() - started
        (work / (name + '.log')).write_text(p.stdout + '\n' + p.stderr, encoding='utf-8')
        try:
            value = json.loads(p.stdout)
        except ValueError as e:
            raise AssertionError(f'{name}: {p.returncode}: {p.stdout}\n{p.stderr}') from e
        assert (p.returncode == 0) == ok and (value['status'] == 'ok') == ok, (name, value, p.stderr)
        record(name, value)
        checks[-1]['wall_seconds'] = round(last_cli_seconds, 3)
        report()
        return value

    def gui(name, command, *extra, ok=True):
        path = work / (name + '.json')
        p = subprocess.run([str(application), '--root', str(root), '--ui-test-report', str(path),
                            '--ui-test-command', command, *map(str, extra)], env=env, cwd=work,
                           capture_output=True, text=True, timeout=900)
        (work / (name + '.log')).write_text(p.stdout + '\n' + p.stderr, encoding='utf-8')
        assert p.returncode == 0, (name, p.stderr)
        startup = json.loads(path.with_suffix('.startup.json').read_text())
        final = json.loads(path.read_text())
        assert startup['native_window'] and startup['elapsed_ms'] < 10000, startup
        assert Path(startup['screenshot']).stat().st_size > 5000
        if not ok:
            assert final['error'] and 'Choose an offline bundle ZIP' in final['error'], final
            return record(name, {'error': final['error']})
        assert final['error'] is None and final['result']['status'] == 'ok', final
        return record(name, {'startup_frame_ms': startup['elapsed_ms'], 'result': final['result']})

    registry_dir = origin / 'registry'
    keys = {role: list(map(Path, paths)) for role, paths in config['keys'].items()}
    good_record = json.loads((registry_dir / 'registry.json').read_text())

    def renew(record_value=None, **kw):
        return publish_catalog(DirectoryStore(registry_dir), source['tuf'], keys,
                               good_record if record_value is None else record_value, **kw)

    def changed(path, mutation, name, *, cached=False):
        old = path.read_bytes()
        try:
            modified = mutation(old)
            assert modified != old, f'{name}: negative test did not change the fixture'
            path.write_bytes(modified)
            value = cli(name, 'verify', '--cached' if cached else '--online', ok=False)
            assert 'root-update-pending' not in value['message'], value
        finally:
            path.write_bytes(old)

    try:
        env['WPILIB_NETWORK_CONFIG'] = str(work / 'missing-network.json')
        cli('offline-verification-without-network-settings', 'verify', '--bundle', baseline)
        env['WPILIB_NETWORK_CONFIG'] = str(network_settings)
        gui('offline-install-no-server', 'install', '--bundle', baseline,
            '--package', primary, '--package', secondary, '--accept-licenses')
        assert not requests
        saved_settings = network_settings.read_bytes()
        gui('network-settings-review-without-saving', 'network-settings')
        settings_ui = json.loads((work / 'network-settings-review-without-saving.network-settings-ui.json').read_text())
        assert settings_ui['footer_visible'] and settings_ui['password_masked'] and not settings_ui['configuration_saved']
        assert settings_ui['password_accessibility_protected']
        assert network_settings.read_bytes() == saved_settings
        for component in inventory(root):
            verify_installed(root, initial[component])
        archived_state = json.loads((root / '.wpilib-manager.json').read_text())
        shutil.rmtree(download)
        application = app_path(root)
        thread.start()
        if config.get('tls'):
            saved_settings = network_settings.read_bytes()
            atomic_json(network_settings, {'schema': 1, 'proxy_mode': 'direct'})
            rejected = cli('untrusted-tls-root-rejected', 'verify', '--online', ok=False)
            assert 'SSL connection' in rejected['message'], rejected
            network_settings.write_bytes(saved_settings)
        # Root catch-up is bounded per operation, resumable across processes.
        gui('root-history-ui-retry', 'verify,retry', '--online')
        pending = json.loads((work / 'root-history-ui-retry.retry-available.json').read_text())
        assert pending['error'] == 'root-update-pending' and pending['retry_visible'], pending
        assert 'Package source verification needs another step.' in pending['status_text'], pending
        assert pending['accessible_status'] == pending['status_text'] and pending['status_visible']
        completed = json.loads((work / 'root-history-ui-retry.json').read_text())
        assert completed['retry_attempts'] == 1 and completed['error'] is None, completed
        record('long-root-history-pending', {'message': pending['error'], 'guidance': pending['status_text']})
        found = cli('installed-default-root-after-history-retry', 'check-updates', '--online', implicit=True)
        assert found['registry']['registry_revision'] == 2
        assert found['registry']['repositories'][0]['root_version'] == config['roots']
        assert {v['id'] for v in found['updates']} == {p for p in inventory(root) if initial[p]['version'] != current[p]['version']}
        assert all(p.endswith(('Updates.xml', 'release.json')) for p in requests if '/releases/' in p), requests
        if not config['real']:
            assert found['profiles']['community'] == ['org.community.example']
            assert 'org.community.example' in found['packages']
        count = len(requests)
        cli('warm-online-catalog-refresh', 'verify', '--online')
        warm_requests = requests[count:]
        assert not any('/tuf/targets/' in p for p in warm_requests), warm_requests
        assert sum(p.endswith('/timestamp.json') for p in warm_requests) == len(registry['repositories']) + 1
        assert sum(p.endswith('.root.json') for p in warm_requests) == len(registry['repositories']) + 1
        assert len(warm_requests) == 2 * (len(registry['repositories']) + 1), warm_requests
        count = len(requests)
        before_review = (root / '.wpilib-manager.json').read_bytes()
        reviewed = gui('online-review-reuses-verified-catalog', 'verify,install', '--online', '--package', primary)
        assert reviewed['result']['cancelled'], reviewed
        assert sorted(requests[count:]) == sorted(warm_requests), requests[count:]
        assert (root / '.wpilib-manager.json').read_bytes() == before_review
        record('online-metadata-request-budget', {
            'repositories': len(registry['repositories']) + 1,
            'warm_refresh_requests': len(warm_requests),
            'review_additional_requests': 0,
        })
        # Release inventories are fetched through TUF-authenticated hash/length
        # references, then independently signature-checked and cached. No archive
        # bytes are needed for discovery or catalog format migration.
        publisher_dir = origin / 'elastic'
        manifest_path = publisher_dir / 'releases/2/release.json'
        original_manifest = manifest_path.read_bytes()
        manifest_cache = work / '.installation.online/objects' / digest(manifest_path)
        before_manifest_checks = inventory(root)
        changed(manifest_cache, lambda b: b'X' + b[1:], 'corrupt-publisher-manifest-cache', cached=True)
        manifest_cache.unlink()
        changed(manifest_path, lambda b: b'X' + b[1:], 'publisher-manifest-hash-rejected')
        cli('publisher-manifest-cache-recovered', 'verify', '--online')
        assert manifest_cache.read_bytes() == original_manifest and inventory(root) == before_manifest_checks
        publisher_keys = {role: [home / 'keys/elastic-tuf' / (role + '.pem')] for role in ROLES}
        publisher_store = DirectoryStore(publisher_dir)
        publisher_trust = registry['repositories']['elastic']['tuf']
        envelopes = [json.loads((publisher_dir / f'releases/{revision}/release.json').read_text()) for revision in (1, 2)]
        references = publisher_catalog(registry, 'elastic', envelopes)
        publish_catalog(publisher_store, publisher_trust, publisher_keys,
                        references | {'schema': 1, 'releases': envelopes})
        cli('inline-publisher-catalog-compatible', 'verify', '--online')
        publish_catalog(publisher_store, publisher_trust, publisher_keys, references)
        cli('referenced-publisher-catalog-compatible', 'verify', '--online')
        publish_catalog(publisher_store, publisher_trust, publisher_keys,
                        references | {'releases': references['releases'][:1]})
        cli('referenced-publisher-rollback-rejected', 'verify', '--online', ok=False)
        publish_catalog(publisher_store, publisher_trust, publisher_keys, references)
        cli('referenced-publisher-rollback-recovered', 'verify', '--online')
        assert inventory(root) == before_manifest_checks
        gui('online-gui-discovery', 'verify', '--online')
        before_cancel = (root / '.wpilib-manager.json').read_bytes()
        canceled = gui('cancel-online-refresh', 'verify', '--online', '--ui-test-cancel-on', 'Refreshing ')
        assert canceled['result']['cancelled'] and (root / '.wpilib-manager.json').read_bytes() == before_cancel
        canceled_ui = json.loads((work / 'cancel-online-refresh.json').read_text())
        assert canceled_ui['cancellation_test_triggered']
        assert 'transport unavailable' not in (work / 'cancel-online-refresh.log').read_text()

        # Same process-independent high water survives key rotation and restarts.
        timestamp = registry_dir / 'tuf/metadata/timestamp.json'
        old_timestamp = timestamp.read_bytes()
        renew()
        cli('renewed-metadata-accepted', 'verify', '--online')
        # Renew the same catalog repeatedly. Only one replayable chain should
        # remain after acceptance, irrespective of the number of renewals.
        for iteration in range(4):
            renew()
            cli(f'bounded-renewal-{iteration}', 'verify', '--online')
            pointers = list((work / '.installation.online/tuf').glob('*/current.json'))
            assert pointers
            for pointer in pointers:
                directory = pointer.parent
                head = json.loads(pointer.read_text())
                assert head == json.loads((directory / 'accepted.json').read_text())
                proof = directory / 'generations' / head['generation'] / head['proof']
                files = [p for p in (directory / 'generations').rglob('*') if p.is_file()]
                assert len(files) == 4 and all(p.is_relative_to(proof) for p in files), files
        cli('cached-after-renewals', 'verify', '--cached')
        changed(timestamp, lambda _: old_timestamp, 'timestamp-rollback-after-key-rotation')
        def invalid_signature(data):
            # Fixture reuse/renewal advances versions. Always change the actual
            # signed version, rather than silently testing an unchanged timestamp.
            value = json.loads(data)
            value['signed']['version'] += 1
            return json.dumps(value).encode()
        changed(timestamp, invalid_signature, 'invalid-signature-no-fallback')
        changed(origin / 'elastic/tuf/metadata/timestamp.json', lambda _: timestamp.read_bytes(),
                'independent-publisher-signature-rejected')
        # A valid new timestamp referencing an unavailable snapshot establishes a
        # durable floor even though the refresh cannot complete.
        prior = timestamp.read_bytes()
        meta = renew()
        snapshot = registry_dir / f'tuf/metadata/{meta["tuf_revision"]}.snapshot.json'
        missing = snapshot.with_suffix('.saved')
        snapshot.rename(missing)
        try:
            cli('partial-refresh-missing-snapshot', 'verify', '--online', ok=False)
            changed(timestamp, lambda _: prior, 'partial-refresh-floor-retained')
        finally:
            missing.rename(snapshot)
        cli('partial-refresh-recovered', 'verify', '--online')
        # A newer TUF envelope may not lower the application registry revision.
        lower = json.loads(json.dumps(good_record))
        lower['signed']['revision'] = 1
        renew(lower)
        cli('authenticated-registry-rollback', 'verify', '--online', ok=False)
        mutated = json.loads(json.dumps(good_record))
        mutated['signed']['registry']['profiles']['unexpected'] = []
        renew(mutated)
        cli('same-registry-revision-mutation', 'verify', '--online', ok=False)
        renew()
        cli('registry-recovered', 'verify', '--online')
        # Payload integrity is checked before Qt can change the installation.
        repo = origin / 'elastic'
        release = json.loads((repo / 'releases/2/release.json').read_text())
        payload = next(name for name in release['signed']['files'] if name.startswith(primary + '/') and name.endswith(('.7z', '.tar.gz')) and not name.endswith('meta.7z'))
        file = repo / 'releases/2' / payload
        before = inventory(root)
        original = file.read_bytes()
        try:
            file.write_bytes(b'X' + original[1:])
            cli('bad-download-before-mutation', 'update', '--online', '--package', primary, '--accept-licenses', ok=False)
            assert inventory(root) == before
        finally:
            file.write_bytes(original)
        requests.clear()
        online_plan = cli('preview-online-upgrade', 'plan', '--operation', 'update', '--online')
        assert inventory(root) == before
        assert all(p.endswith(('Updates.xml', 'release.json')) for p in requests if '/releases/' in p), requests
        cached_plan = cli('preview-cached-upgrade', 'plan', '--operation', 'update', '--cached')
        assert online_plan['plan_id'] == cached_plan['plan_id'], 'Cache diagnostics must not invalidate approval'
        prior_timestamp = timestamp.read_bytes()
        count = len(requests)
        try:
            timestamp.write_bytes(invalid_signature(prior_timestamp))
            cli('approved-apply-still-refreshes-trust', 'update', '--online',
                '--expected-plan', cached_plan['plan_id'], '--accept-licenses', ok=False)
            assert any(p.endswith('/timestamp.json') for p in requests[count:])
            assert inventory(root) == before
        finally:
            timestamp.write_bytes(prior_timestamp)
        transfer.update(path='/' + file.relative_to(home / 'store').as_posix(),
                        cut=max(1, min(32768, len(original) // 2)))
        cli('interrupted-payload-before-mutation', 'update', '--online', '--package', primary, '--accept-licenses', ok=False)
        assert inventory(root) == before
        payload_hash = release['signed']['files'][payload]['sha256']
        payload_cache = work / '.installation.online/objects' / payload_hash
        partial_payload = payload_cache.with_name(payload_cache.name + '.partial')
        assert not payload_cache.exists() and partial_payload.stat().st_size == transfer['cut']
        count = len(requests)
        cli('partial-payload-not-verified-cache', 'install', '--cached', '--package', primary, '--accept-licenses', ok=False)
        assert len(requests) == count and inventory(root) == before
        gui('offline-to-online-upgrade', 'update', '--online', '--expected-plan', online_plan['plan_id'], '--accept-licenses')
        assert transfer['ranges'] == [None, f"bytes={transfer['cut']}-"], transfer
        assert not partial_payload.exists() and digest(payload_cache) == payload_hash
        transfer['path'] = None
        record('interrupted-payload-resumed-and-verified', {'prefix_bytes': transfer['cut'], 'sha256': payload_hash})
        for component in inventory(root):
            verify_installed(root, current[component])
        assert not any('/robotpy/' in p and p.endswith('.7z') and not p.endswith('meta.7z') for p in requests)
        state = json.loads((root / '.wpilib-manager.json').read_text())
        assert state['bundle_sha256'] == archived_state['bundle_sha256']
        assert state['offline_registry'] == archived_state['registry']
        assert state['registry']['registry_revision'] == 2 and state['last_source'] == 'online'
        cli('installed-default-online-source', 'check-updates', implicit=True)
        if config.get('tls'):
            # A populated, valid cache must not hide TLS verification failures.
            for variant in ('wrong-host', 'expired'):
                load_certificate(server.socket.context, config, variant)
                try:
                    rejected = cli('tls-' + variant + '-not-cache-fallback', 'verify', '--online', ok=False)
                    assert 'SSL connection' in rejected['message'], rejected
                finally:
                    load_certificate(server.socket.context, config)
            saved_settings = network_settings.read_bytes()
            try:
                atomic_json(network_settings, {'schema': 1, 'proxy_mode': 'direct'})
                rejected = cli('untrusted-tls-root-not-cache-fallback', 'verify', '--online', ok=False)
                assert 'SSL connection' in rejected['message'], rejected
                atomic_json(network_settings, {'schema': 1, 'proxy_mode': 'direct',
                                               'extra_ca_file': str(work / 'missing-ca.pem')})
                cli('cached-verification-without-network-settings', 'verify', '--cached')
            finally:
                network_settings.write_bytes(saved_settings)
        # Only availability failures permit current-clock verified fallback.
        mode['status'] = 503
        fallback = cli('http-503-verified-cache', 'verify', '--online')
        assert fallback['registry']['status'] == 'verified-cache'
        mode.update(status=404, path='timestamp.json')
        cli('http-404-not-cache-fallback', 'verify', '--online', ok=False)
        mode.update(status=None, path=None)
        # Actual expired cached timestamp, followed by renewal from its historical floor.
        # A fresh timestamp must survive the measured root replay on slower native
        # runners. Still use the real clock and wait past its signed expiry.
        expires = datetime.now(timezone.utc) + timedelta(seconds=max(18, math.ceil(last_cli_seconds * 3 + 5)))
        renew(now=expires - timedelta(days=1), timestamp_days=1)
        cli('short-lived-cache-populated', 'verify', '--online')
        time.sleep(max(0, (expires - datetime.now(timezone.utc)).total_seconds()) + 1)
        cli('expired-cache-rejected', 'verify', '--cached', ok=False)
        count = len(requests)
        cli('expired-review-cache-rejected', 'plan', '--operation', 'update', '--cached', ok=False)
        assert len(requests) == count
        renew()
        cli('expired-history-renewed', 'verify', '--online')
        cache = work / '.installation.online'
        tuf_dir = next(p.parent for p in (cache / 'tuf').glob('*/checkpoint.json')
                       if json.loads(p.read_text())['root.json']['signed']['version'] == config['roots'])
        changed(tuf_dir / 'roots/257.root.json', lambda b: b.replace(b'"version":257', b'"version":999'), 'poisoned-root-cache', cached=True)
        changed(tuf_dir / 'checkpoint.json', lambda b: b.replace(b'"version":1030', b'"version":1031'), 'poisoned-checkpoint', cached=True)
        head = json.loads((tuf_dir / 'current.json').read_text())
        proof = tuf_dir / 'generations' / head['generation'] / head['proof']
        changed(proof / 'metadata/timestamp.json', lambda b: b + b' ', 'poisoned-metadata-cache', cached=True)
        payload_hash = release['signed']['files'][payload]['sha256']
        payload_cache = cache / 'objects' / payload_hash
        # Metadata-only verification intentionally does not read all payloads.
        saved = payload_cache.read_bytes()
        try:
            payload_cache.write_bytes(b'X' + saved[1:])
            count = len(requests)
            assert not cli('repeat-cached-no-payload', 'install', '--cached', '--package', primary)['changed']
            assert len(requests) == count
            cli('remove-before-corrupt-payload', 'remove', '--package', primary, '--accept-licenses')
            cli('corrupt-payload-cache-rejected', 'install', '--cached', '--package', primary, '--accept-licenses', ok=False)
        finally:
            payload_cache.write_bytes(saved)
        cli('restore-after-corrupt-payload', 'install', '--cached', '--package', primary, '--accept-licenses')
        count = len(requests)
        cli('explicit-empty-bundle-rejected', 'verify', '--bundle', '', ok=False)
        gui('explicit-empty-bundle-ui', 'verify', '--bundle', '', ok=False)
        assert len(requests) == count
        if not config['real']:
            cli('uncached-payload-fails-before-mutation', 'install', '--cached', '--profile', 'community', '--accept-licenses', ok=False)
            assert 'org.community.example' not in inventory(root)
            cli('dynamic-publisher-profile', 'install', '--online', '--profile', 'community', '--accept-licenses')
            assert (root / 'community.txt').read_text().startswith('Dynamically')
            from installer_tooling.registry_updates import publish_registry
            retired = json.loads(json.dumps(registry))
            del retired['repositories']['community']
            retired['repository_order'].remove('community')
            del retired['profiles']['community']
            publish_registry(retired, source, home / 'keys/renewed-archive.pem', 3, registry_dir, tuf_keys=keys)
            cli('retired-publisher-remove-other', 'remove', '--package', secondary, '--accept-licenses')
            kept = inventory(root)
            result = cli('retired-publisher-install-other', 'install', '--online', '--package', secondary, '--accept-licenses')
            assert 'org.community.example' not in result['packages']
            assert result['inventory'] == {**kept, secondary: current[secondary]['version']}
            assert (root / 'community.txt').read_text().startswith('Dynamically')
            cli('retired-component-unavailable', 'install', '--cached', '--package', 'org.community.example', ok=False)
        # A fresh online installation also works from the same single executable.
        fresh = work / 'fresh-online'
        r = cli('fresh-online-root-catchup', 'install', '--online', '--package', primary, '--accept-licenses', install_root=fresh, ok=False)
        assert 'root-update-pending' in r['message']
        cli('fresh-online-installation', 'install', '--online', '--package', primary, '--accept-licenses', install_root=fresh)
        verify_installed(fresh, current[primary])
        server.shutdown()
        thread.join()
        server.server_close()
        refused = cli('connection-refused-verified-cache', 'verify', '--online')
        assert refused['registry']['status'] == 'verified-cache'
        gui('verified-cache-remove', 'remove', '--cached', '--package', primary, '--accept-licenses')
        cli('verified-cache-reinstall', 'install', '--cached', '--package', primary, '--accept-licenses')
        verify_installed(root, current[primary])
        # Archived media remains independently usable and cannot reset online floors.
        cli('archival-verification-after-online', 'verify', '--bundle', baseline)
        cli('online-floor-after-archival-use', 'verify', '--cached')
        before = inventory(root)
        sentinel = root / 'user-project.txt'
        sentinel.write_text('Preserved after uninstall')
        gui('online-installation-uninstall-offline', 'uninstall', '--accept-licenses')
        assert not inventory(root) and sentinel.read_text() == 'Preserved after uninstall'
        for component in before:
            package = current.get(component)
            if package:
                for name in package['owned_files']: assert not (root / name).exists(), name
        cli('reinstall-online-cache-after-uninstall', 'install', '--cached', '--package', primary, '--accept-licenses')
        verify_installed(root, current[primary])
        # Clearing payloads must retain the authenticated root chain, checkpoints
        # and rollback floors. Online installation can fetch the payloads again.
        trust_files = {p: p.read_bytes() for p in cache.rglob('*')
                       if p.is_file() and 'objects' not in p.relative_to(cache).parts}
        saved_state = (root / '.wpilib-manager.json').read_bytes()
        before = inventory(root)
        plan = cli('online-cache-cleanup-plan', 'plan', '--operation', 'clean-cache')
        assert plan['files'] and trust_files
        cli('online-cache-cleanup-server-off', 'clean-cache', '--expected-plan', plan['plan_id'], '--confirm-cache-cleanup')
        assert all(not Path(f['path']).exists() for f in plan['files'])
        assert all(p.read_bytes() == data for p, data in trust_files.items())
        assert inventory(root) == before and (root / '.wpilib-manager.json').read_bytes() == saved_state
        verify_installed(root, current[primary])
        cli('selected-removal-after-online-cache-cleanup', 'remove', '--package', primary, '--accept-licenses')
        assert inventory(root) == {k: v for k, v in before.items() if k != primary}
        cli('uninstall-after-online-cache-cleanup', 'uninstall', '--accept-licenses')
        assert not inventory(root)
        server = wrap_server(Server(('127.0.0.1', config['port']), partial(Handler, directory=str(home / 'store'))), config)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        requests.clear()
        cli('online-redownload-after-cache-cleanup', 'install', '--online', '--package', primary, '--accept-licenses')
        verify_installed(root, current[primary])
        assert any('/releases/' in p and p.endswith('.7z') and not p.endswith('meta.7z') for p in requests)
        assert all(p.is_file() for p in trust_files)
        if config.get('tls'):
            # Remove and clear payloads so a successful proxy run must fetch both
            # signed metadata and verified package bytes through the real app.
            cli('proxy-remove-before-download', 'remove', '--package', primary, '--accept-licenses')
            plan = cli('proxy-cache-cleanup-plan', 'plan', '--operation', 'clean-cache')
            cli('proxy-cache-cleanup', 'clean-cache', '--expected-plan', plan['plan_id'], '--confirm-cache-cleanup')
            with authenticated_proxy(config['port']) as (url, user, password, counters):
                atomic_json(network_settings, {'schema': 1, 'proxy_mode': 'manual', 'proxy_url': url,
                                               'extra_ca_file': str(Path(config['tls']) / 'ca.pem')})
                env.update(WPILIB_PROXY_USER=user, WPILIB_PROXY_PASSWORD='incorrect-fixture-password')
                before_proxy = inventory(root)
                rejected = cli('proxy-authentication-required', 'install', '--online', '--package', primary, '--accept-licenses', ok=False)
                assert '407' in rejected['message'] and inventory(root) == before_proxy, rejected
                env['WPILIB_PROXY_PASSWORD'] = password
                requests.clear()
                cli('authenticated-proxy-metadata-and-payload', 'install', '--online', '--package', primary, '--accept-licenses')
                verify_installed(root, current[primary])
                assert counters['challenges'] > 0 and counters['tunnels'] >= 2, counters
                assert any('/releases/' in path and path.endswith('.7z') and not path.endswith('meta.7z') for path in requests)
                assert not leaked_credentials, leaked_credentials
                assert user not in network_settings.read_text() and password not in network_settings.read_text()
                record('proxy-credentials-isolated-from-origin-and-settings', counters)
            client_environment(config, work, env)

    finally:
        if thread.is_alive():
            server.shutdown()
            thread.join()
        server.server_close()
        report()
    print(f'Passed {len(checks)} native online checks', flush=True)


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    for name in ['app', 'fixture', 'work', 'report']:
        p.add_argument('--' + name, type=Path, required=True)
    check(p.parse_args())
