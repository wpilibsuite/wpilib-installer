"""Release handoffs preserve signed bytes and require native target acceptance."""

import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from installer_tooling.common import digest
from tools.ci_release_media import acquire_editor, restore_manager


class ReleaseMediaTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def manager(self):
        root = self.root
        (root / 'assets').mkdir()
        (root / 'assets/bootstrap.json').write_text('{"target":"macos-x64"}')
        archive = root / 'manager-application.zip'
        with zipfile.ZipFile(archive, 'w') as stream:
            member = zipfile.ZipInfo('WPILib Manager.app/Contents/MacOS/wpilib-manager')
            member.external_attr = 0o100755 << 16
            stream.writestr(member, b'exact signed executable')
        (root / 'assets/macos-signing.json').write_text(json.dumps({'download_zip_sha256': digest(archive)}))
        return archive

    def test_manager_round_trip_preserves_archive_and_requires_signature_and_architecture(self):
        archive = self.manager()
        before = archive.read_bytes()
        with patch('tools.ci_release_media.host_target', return_value='macos-x64'), patch('tools.ci_release_media.subprocess.check_output', return_value='x86_64\n'), patch('tools.ci_release_media.subprocess.run') as verify:
            restore_manager(self.root, 'macos-x64')
        self.assertEqual(archive.read_bytes(), before)
        executable = self.root / 'download/WPILib Manager.app/Contents/MacOS/wpilib-manager'
        self.assertEqual(executable.read_bytes(), b'exact signed executable')
        if os.name != "nt":
            self.assertTrue(executable.stat().st_mode & 0o100)
        self.assertEqual(verify.call_args.args[0][:4], ['codesign', '--verify', '--deep', '--strict'])
        self.assertTrue(verify.call_args.kwargs['check'])

    def test_manager_rejects_wrong_host_or_changed_archive_before_extraction(self):
        archive = self.manager()
        with patch('tools.ci_release_media.host_target', return_value='macos-arm64'):
            with self.assertRaisesRegex(ValueError, 'actual native'):
                restore_manager(self.root, 'macos-x64')
        archive.write_bytes(archive.read_bytes() + b'changed')
        with patch('tools.ci_release_media.host_target', return_value='macos-x64'):
            with self.assertRaisesRegex(ValueError, 'signing evidence'):
                restore_manager(self.root, 'macos-x64')
        self.assertFalse((self.root / 'download').exists())

    def test_manager_rejects_wrong_binary_architecture(self):
        self.manager()
        with patch('tools.ci_release_media.host_target', return_value='macos-x64'), patch('tools.ci_release_media.subprocess.check_output', return_value='arm64\n'), patch('tools.ci_release_media.subprocess.run') as verify:
            with self.assertRaisesRegex(ValueError, 'executable differs'):
                restore_manager(self.root, 'macos-x64')
            verify.assert_not_called()

    def test_editor_is_acquired_privately_only_after_bundle_validation(self):
        bundle = self.root / 'bundle.zip'
        bundle.write_bytes(b'accepted bundle')
        upstream = self.root / 'private-cache'
        upstream.write_bytes(b'upstream editor')
        config = {'kind': 'first-release-acceptance-input', 'target': 'macos-x64',
                  'bundle': bundle.name, 'bundle_sha256': digest(bundle),
                  'editor': {'download_name': 'editor.zip', 'url': 'https://example.org/editor.zip',
                             'sha256': digest(upstream), 'size': upstream.stat().st_size}}
        path = self.root / 'acceptance-input.json'
        path.write_text(json.dumps(config))
        with patch('tools.ci_release_media.host_target', return_value='macos-x64'), patch('tools.ci_release_media.acquire', return_value=upstream) as acquire:
            acquire_editor(self.root, self.root / 'cache', 'macos-x64')
            self.assertTrue(acquire.call_args.kwargs['online'])
            self.assertEqual((self.root / 'editor.zip').read_bytes(), upstream.read_bytes())
            acquire.reset_mock()
            bundle.write_bytes(b'corrupt')
            with self.assertRaisesRegex(ValueError, 'bundle differs'):
                acquire_editor(self.root, self.root / 'cache', 'macos-x64')
            acquire.assert_not_called()

    def test_editor_rejects_escaping_bundle_before_download(self):
        (self.root / 'acceptance-input.json').write_text(json.dumps({
            'kind': 'first-release-acceptance-input', 'target': 'macos-x64', 'bundle': '../outside',
        }))
        with patch('tools.ci_release_media.host_target', return_value='macos-x64'), patch('tools.ci_release_media.acquire') as acquire:
            with self.assertRaises(ValueError):
                acquire_editor(self.root, self.root / 'cache', 'macos-x64')
            acquire.assert_not_called()
