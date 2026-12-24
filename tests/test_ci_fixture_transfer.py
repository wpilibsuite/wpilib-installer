"""Run binding, relocation, archive safety and real encrypted CI fixture exchange."""

import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
import unittest
import zipfile
from unittest.mock import patch

from tools.ci_fixture_transfer import TRANSFER_TIMEOUT, pack, unpack, receiver, seal, receive, wait_artifact

BINDING = {'GITHUB_REPOSITORY': 'example/installer', 'GITHUB_RUN_ID': '42',
           'GITHUB_RUN_ATTEMPT': '1', 'GITHUB_SHA': 'a' * 40}


class FixtureTransferTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.fixture = self.root / 'producer'
        self.fixture.mkdir()
        (self.fixture / 'demo').mkdir()
        self.signed = b'{"signed":{"url":"file:///original/path"},"signature":"unchanged"}'
        (self.fixture / 'demo/signed.json').write_bytes(self.signed)
        (self.fixture / 'demo/key.pem').write_text('disposable-private-fixture')
        (self.fixture / 'demo/executable').write_text('test tool')
        (self.fixture / 'demo/executable').chmod(0o755)
        (self.fixture / 'aot').mkdir()
        (self.fixture / 'aot/large-intermediate').write_text('exclude me')
        (self.fixture / 'online-fixture.json').write_text(json.dumps({
            'home': str(self.fixture / 'demo'), 'keys': {'root': [str(self.fixture / 'demo/key.pem')]},
        }))

    def test_relocation_preserves_signed_bytes_and_modes(self):
        output = self.root / 'consumer'
        unpack(pack(self.fixture, 'macos-x64', BINDING), output, 'macos-x64', BINDING)
        self.assertEqual((output / 'demo/signed.json').read_bytes(), self.signed)
        if os.name != 'nt':
            self.assertTrue((output / 'demo/executable').stat().st_mode & 0o100)
        self.assertFalse((output / 'aot').exists())
        config = json.loads((output / 'online-fixture.json').read_text())
        self.assertEqual(config['home'], str(output / 'demo'))
        self.assertEqual(config['keys']['root'], [str(output / 'demo/key.pem')])

    def test_public_selection_excludes_signing_keys_and_rejects_pem_leaks(self):
        (self.fixture / 'assets').mkdir()
        (self.fixture / 'assets/bootstrap.json').write_bytes(self.signed)
        data = pack(self.fixture, 'macos-x64', BINDING, public=True)
        output = self.root / 'public'
        unpack(data, output, 'macos-x64', BINDING)
        self.assertFalse((output / 'demo/key.pem').exists())
        self.assertNotIn('keys', json.loads((output / 'online-fixture.json').read_text()))
        self.assertEqual((output / 'assets/bootstrap.json').read_bytes(), self.signed)
        (self.fixture / 'assets/unexpected.pem').write_text('-----BEGIN PRIVATE KEY-----')
        with self.assertRaisesRegex(ValueError, 'Private key'):
            pack(self.fixture, 'macos-x64', BINDING, public=True)

    def test_public_sidecar_rejections_retain_signatures_without_keys(self):
        from installer_tooling.common import canonical, digest, keygen, sign, verify
        from tools.sidecar_rejections import prepare_rejections

        sidecars = self.fixture / 'sidecars'
        bundle_key = self.fixture / 'demo/keys/bundle.pem'
        editor_key = sidecars / 'keys/editor.pem'
        bundle_public, editor_public = keygen(bundle_key), keygen(editor_key)
        upstream = sidecars / 'store/macos-x64/upstream/editor-1.zip'
        upstream.parent.mkdir(parents=True)
        upstream.write_bytes(b'upstream archive')
        release = {'external_files': {'upstream.zip': {'url': 'https://allowed.example/editor.zip'}}}
        release_bytes = canonical(sign(release, editor_key))
        manifest = {'external_downloads': [{'sha256': digest(upstream)}],
                    'repositories': {'editor': {'sha256': 'original'}}}
        baseline = sidecars / 'baseline/input.zip'
        baseline.parent.mkdir()
        with zipfile.ZipFile(baseline, 'w') as archive:
            archive.writestr('bundle/bundle-manifest.json', canonical(sign(manifest, bundle_key)))
            archive.writestr('bundle/repos/editor/release.json', release_bytes)
        (sidecars / 'config.json').write_text('{"target":"macos-x64"}')
        prepare_rejections(sidecars, sidecars / 'rejections')
        output = self.root / 'public'
        unpack(pack(self.fixture, 'macos-x64', BINDING, public=True), output, 'macos-x64', BINDING)
        self.assertFalse((output / 'sidecars/keys').exists())
        self.assertFalse((output / 'demo/keys').exists())
        for mutation in ('download-list', 'unapproved-origin', 'embedded-archive'):
            with zipfile.ZipFile(output / 'sidecars/rejections' / ('bad-' + mutation + '.zip')) as archive:
                value = verify(json.loads(archive.read('bundle/bundle-manifest.json')), bundle_public)
                published = archive.read('bundle/repos/editor/release.json')
                metadata = verify(json.loads(published), editor_public)
                if mutation == 'download-list':
                    self.assertEqual(value['external_downloads'][0]['sha256'], '0' * 64)
                elif mutation == 'unapproved-origin':
                    self.assertEqual(metadata['external_files']['upstream.zip']['url'],
                                     'https://unapproved.invalid/editor.zip')
                    import hashlib
                    self.assertEqual(value['repositories']['editor']['sha256'], hashlib.sha256(published).hexdigest())
                else:
                    self.assertEqual(archive.read('bundle/repos/editor/upstream.zip'), b'upstream archive')

    def test_mismatch_rejected_before_writing(self):
        data = pack(self.fixture, 'macos-x64', BINDING)
        for field in BINDING:
            output = self.root / field
            with self.assertRaisesRegex(ValueError, 'mismatch'):
                unpack(data, output, 'macos-x64', BINDING | {field: 'other'})
            self.assertFalse(output.exists())
        with self.assertRaisesRegex(ValueError, 'mismatch'):
            unpack(data, self.root / 'wrong-target', 'macos-arm64', BINDING)

    def test_archive_escape_rejected(self):
        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode='w:gz') as archive:
            for name, value in [('transfer.json', json.dumps({'schema': 1, 'context': BINDING,
                'target': 'macos-x64', 'original': str(self.fixture)}).encode()), ('../escape', b'bad')]:
                item = tarfile.TarInfo(name)
                item.size = len(value)
                archive.addfile(item, io.BytesIO(value))
        with self.assertRaises(tarfile.FilterError):
            unpack(buffer.getvalue(), self.root / 'consumer', 'macos-x64', BINDING)
        self.assertFalse((self.root / 'escape').exists())

    @unittest.skipUnless(shutil.which('age') and shutil.which('age-keygen'), 'age CLI required')
    def test_real_encryption_rejects_other_receiver_and_tampering(self):
        with patch.dict(os.environ, BINDING):
            first, second = self.root / 'first', self.root / 'second'
            receiver(first)
            receiver(second)
            archive = self.root / 'fixture.age'
            seal(self.fixture, archive, 'macos-x64', [first / 'recipient.txt'])
            self.assertNotIn(b'disposable-private-fixture', archive.read_bytes())
            with self.assertRaises(subprocess.CalledProcessError):
                receive(archive, second / 'identity.txt', self.root / 'denied', 'macos-x64')
            self.assertFalse((self.root / 'denied').exists())
            receive(archive, first / 'identity.txt', self.root / 'consumer', 'macos-x64')
            value = bytearray(archive.read_bytes())
            value[-1] ^= 1
            archive.write_bytes(value)
            with self.assertRaises(subprocess.CalledProcessError):
                receive(archive, first / 'identity.txt', self.root / 'tampered', 'macos-x64')
            self.assertFalse((self.root / 'tampered').exists())

    def test_receives_artifact_after_mac_runner_queue_delay(self):
        def github(command, **kwargs):
            if command[1] == 'api':
                return subprocess.CompletedProcess(command, 0, '{"artifacts":[{"name":"fixture","expired":false}]}')
            Path(command[command.index('--dir') + 1]).mkdir()
            return subprocess.CompletedProcess(command, 0)

        output = self.root / 'received'
        with patch.dict(os.environ, BINDING), \
                patch('tools.ci_fixture_transfer.time.monotonic', side_effect=[0, 25 * 60]), \
                patch('tools.ci_fixture_transfer.subprocess.run', side_effect=github):
            wait_artifact('fixture', output)
        self.assertTrue(output.is_dir())

    def test_missing_artifact_wait_is_bounded(self):
        with patch.dict(os.environ, BINDING), \
                patch('tools.ci_fixture_transfer.time.monotonic', side_effect=[0, TRANSFER_TIMEOUT]), \
                patch('tools.ci_fixture_transfer.subprocess.run') as run:
            with self.assertRaises(TimeoutError):
                wait_artifact('missing', self.root / 'missing')
            run.assert_not_called()
