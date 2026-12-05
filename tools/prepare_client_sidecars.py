"""Small genuine upstream ZIP fixtures sharing the native client's bootstrap trust."""
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import threading
import zipfile

from network_fixture import wrap_server
from sidecar_rejections import prepare_rejections
from installer_tooling.bundle import assemble
from installer_tooling.common import atomic_json, digest, keygen
from installer_tooling.payload import inventory
from installer_tooling.registry_updates import publish_registry, refresh
from installer_tooling.release_archive import extract
from installer_tooling.repository import publish
from installer_tooling.tuf_repository import demo_trust, RootUpdatePending


def prepare_sidecars(fixture, ifw):
    fixture = Path(fixture)
    config = json.loads((fixture / 'online-fixture.json').read_text())
    home = Path(config['home'])
    source = json.loads((fixture / 'online-source.json').read_text())
    work = fixture / 'sidecars'
    store = work / 'store'
    target, port = source['target'], config['port']
    scheme = 'https' if config.get('tls') else 'http'
    base = f'{scheme}://127.0.0.1:{port}/{target}'
    registry = {key: source[key] for key in ('target', 'season', 'channel', 'archive_policy')}
    registry.update(schema=1, online_trust='tuf', bundle_public_key=json.loads((fixture / 'online-registry.json').read_text())['bundle_public_key'],
                    repository_order=['editor'], profiles={'editor': ['org.example.editor'], 'tools': ['org.example.editor.tools']},
                    repositories={'editor': {'url': base + '/editor', 'components': ['org.example.editor', 'org.example.editor.tools'],
                        'public_key': keygen(work / 'keys/editor.pem'), 'external_origins': [f'{scheme}://127.0.0.1:{port}'],
                        'tuf': demo_trust(work / 'keys/editor-tuf', 'sidecar-editor-' + target, base + '/editor/tuf')}})
    shutil.copytree(home / 'store' / target / 'registry', store / target / 'registry')
    keys = {role: [Path(p) for p in values] for role, values in config['keys'].items()}
    publish_registry(registry, source, home / 'keys/registry.pem', 3, store / target / 'registry', tuf_keys=keys)
    helper = work / 'helper/tools'
    helper.mkdir(parents=True)
    (helper / 'readme.txt').write_text('Independent tools fixture\n')
    class Handler(SimpleHTTPRequestHandler):
        def log_message(self, *_args):
            pass
    server = ThreadingHTTPServer(('127.0.0.1', port), partial(Handler, directory=str(store)))
    wrap_server(server, config)
    old_ca = os.environ.get('SSL_CERT_FILE')
    if config.get('tls'):
        os.environ['SSL_CERT_FILE'] = str(Path(config['tls']) / 'ca.pem')
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        # Preserve the normal verification budget and resume only its explicit
        # pending result. Fixture chains intentionally cross that boundary.
        attempts = (config['roots'] + 1023) // 1024 + 1
        for attempt in range(attempts):
            try:
                view = refresh(source, work / 'assembly-cache')
                break
            except RootUpdatePending:
                if attempt == attempts - 1:
                    raise
        for revision in (1, 2, 3):
            archive = store / target / 'upstream' / f'editor-{revision}.zip'
            archive.parent.mkdir(parents=True, exist_ok=True)
            with zipfile.ZipFile(archive, 'w') as stream:
                for name, value in {'Distribution/version.txt': f'Editor fixture {revision}\n',
                                    ('Distribution/obsolete.txt' if revision == 1 else 'Distribution/new.txt'): 'owned data',
                                    'Distribution/bin/editor': 'fixture executable'}.items():
                    info = zipfile.ZipInfo(name)
                    info.external_attr = (0o100755 if name.endswith('/editor') else 0o100644) << 16
                    stream.writestr(info, value)
                if os.name != 'nt':
                    info = zipfile.ZipInfo('Distribution/editor-link')
                    info.external_attr = 0o120777 << 16
                    stream.writestr(info, 'bin/editor')
            payload = work / f'payload-{revision}'
            extract(archive, payload / 'editor')
            spec = {'publisher': 'editor', 'revision': revision, **{k: source[k] for k in ('target', 'season', 'channel')},
                    'packages': [{'id': 'org.example.editor', 'name': 'External editor fixture', 'version': f'{revision}.0.0',
                        'dependencies': {}, 'file_records': inventory(payload),
                        'licenses': [{'name': 'Fixture terms', 'text': 'Synthetic archive for installer testing.'}],
                        'external_archive': {'url': base + f'/upstream/editor-{revision}.zip?download=1', 'download_name': archive.name,
                            'prefix': 'editor', 'size': archive.stat().st_size, 'sha256': digest(archive)}},
                        {'id': 'org.example.editor.tools', 'name': 'Independent tools', 'version': '1.0.0', 'dependencies': {}, 'payload': 'helper'}]}
            atomic_json(work / 'spec.json', spec)
            publish(work / 'spec.json', store, work / 'keys/editor.pem', registry, ifw)
            if revision <= 2:
                assemble(registry, work / ('baseline' if revision == 1 else 'candidate'), home / 'keys/bundle.pem', work / 'assembly-cache',
                         registry_record=view.record, registry_evidence=view.tuf_evidence)
        atomic_json(work / 'config.json', {'port': port, 'target': target, 'roots': config['roots'], 'tls': config.get('tls')})
    finally:
        if old_ca is None:
            os.environ.pop('SSL_CERT_FILE', None)
        else:
            os.environ['SSL_CERT_FILE'] = old_ca
        server.shutdown()
        thread.join()
        server.server_close()
    prepare_rejections(work, work / 'rejections')
    return work
