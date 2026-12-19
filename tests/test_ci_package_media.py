"""Cross-run, target and private-file boundaries for public package fixtures."""

import json
import os
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest.mock import patch

from tools.ci_package_media import pack, restore, editor_archives

BINDING = {'GITHUB_REPOSITORY': 'test/installer', 'GITHUB_RUN_ID': '42', 'GITHUB_SHA': 'a' * 40}


class PackageMediaTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.fixture = self.root / 'producer'
        self.fixture.mkdir()
        self.source = b'{"target":"macos-x64","signed_url":"file:///original/path"}'
        (self.fixture / 'registry-source.json').write_bytes(self.source)
        (self.fixture / 'keys').mkdir()
        (self.fixture / 'keys/secret.pem').write_text('PRIVATE KEY')
        (self.fixture / 'editor-upstream.zip').write_bytes(b'Microsoft archive must stay private')
        env = patch.dict(os.environ, BINDING)
        env.start()
        self.addCleanup(env.stop)

    def sdk(self):
        bundles = {}
        for role in ('baseline', 'candidate'):
            path = self.fixture / ('bundle-' + role) / 'bundle.zip'
            path.parent.mkdir()
            path.write_bytes(role.encode())
            bundles[role] = str(path)
        (self.fixture / 'bundles.json').write_text(json.dumps(bundles))
        (self.fixture / 'sdk-expectations.json').write_text('{"fixture":"lock"}')
        return bundles

    def test_sdk_relocates_only_unsigned_index_and_excludes_private_inputs(self):
        self.sdk()
        archive, output = self.root / 'inputs.tar', self.root / 'consumer'
        pack('sdk', self.fixture, archive, 'macos-x64')
        with patch('tools.ci_release_media.host_target', return_value='macos-x64'):
            restore('sdk', archive, output, 'macos-x64')
        bundles = json.loads((output / 'bundles.json').read_text())
        self.assertEqual(json.loads((output / 'sdk-expectations.json').read_bytes()), {'fixture': 'lock'})
        self.assertEqual(Path(bundles['baseline']).read_bytes(), b'baseline')
        self.assertTrue(Path(bundles['candidate']).is_relative_to(output))
        self.assertEqual((output / 'registry-source.json').read_bytes(), self.source)
        self.assertFalse((output / 'keys').exists())
        self.assertFalse((output / 'editor-upstream.zip').exists())
        self.assertFalse((output / 'store').exists())
        self.assertFalse((output / 'transfer.json').exists())

    def test_public_candidates_include_bundles_but_not_adjacent_private_files(self):
        for suite, candidate in (('editor', 'recipe-candidate'), ('dashboards', 'candidate')):
            for name in ('client-input.json', 'bundle.zip', 'baseline.zip', 'provenance.json'):
                (self.fixture / name).write_text('{}')
            directory = self.fixture / candidate
            (directory / 'current').mkdir(parents=True)
            (directory / 'candidate.json').write_text('{"signed":"unchanged"}')
            (directory / 'current/bundle.zip').write_bytes(b'public')
            (directory / 'private.pem').write_bytes(b'private')
            archive = self.root / (suite + '.tar')
            pack(suite, self.fixture, archive, 'macos-x64')
            with tarfile.open(archive) as stream:
                names = stream.getnames()
                self.assertIn(candidate + '/current/bundle.zip', names)
                self.assertFalse(any('private' in n or 'keys/' in n or 'editor-upstream' in n for n in names))

    def test_wrong_run_suite_or_native_host_fails_before_extraction(self):
        self.sdk()
        archive, output = self.root / 'inputs.tar', self.root / 'consumer'
        pack('sdk', self.fixture, archive, 'macos-x64')
        with patch('tools.ci_release_media.host_target', return_value='macos-arm64'):
            with self.assertRaisesRegex(ValueError, 'actual native'):
                restore('sdk', archive, output, 'macos-x64')
        with patch('tools.ci_release_media.host_target', return_value='macos-x64'):
            with self.assertRaisesRegex(ValueError, 'mismatch'):
                restore('editor', archive, output, 'macos-x64')
            with patch.dict(os.environ, {'GITHUB_RUN_ID': '43'}):
                with self.assertRaisesRegex(ValueError, 'mismatch'):
                    restore('sdk', archive, output, 'macos-x64')
        self.assertFalse(output.exists())

    def test_sdk_bundle_outside_fixture_is_not_uploaded(self):
        bundles = self.sdk()
        bundles['baseline'] = str(self.root / 'outside.zip')
        (self.fixture / 'bundles.json').write_text(json.dumps(bundles))
        with self.assertRaisesRegex(ValueError, 'escapes'):
            pack('sdk', self.fixture, self.root / 'inputs.tar', 'macos-x64')

    def test_changed_bundle_bytes_are_rejected_before_acceptance(self):
        self.sdk()
        archive = self.root / 'inputs.tar'
        pack('sdk', self.fixture, archive, 'macos-x64')
        with tarfile.open(archive) as stream:
            offset = stream.getmember('bundle-baseline/bundle.zip').offset_data
        with archive.open('r+b') as stream:
            stream.seek(offset)
            stream.write(b'X')
        with patch('tools.ci_release_media.host_target', return_value='macos-x64'):
            with self.assertRaisesRegex(ValueError, 'changed during transfer'):
                restore('sdk', archive, self.root / 'consumer', 'macos-x64')

    def test_native_editor_downloads_both_pinned_versions_privately(self):
        config = {'target': 'macos-x64'}
        for name, selected in (('current.zip', config), ('old.zip', config.setdefault('baseline', {}))):
            selected.update(archive=name, recipe={'external_archive': {
                'download_name': name, 'url': 'https://example.org/' + name, 'sha256': 'a' * 64, 'size': 5}})
        (self.fixture / 'client-input.json').write_text(json.dumps(config))
        downloaded = self.root / 'cached'
        downloaded.write_bytes(b'bytes')
        with patch('tools.ci_release_media.host_target', return_value='macos-x64'), patch('tools.ci_package_media.acquire', return_value=downloaded) as acquire:
            editor_archives(self.fixture, self.root / 'cache', 'macos-x64')
        self.assertEqual(acquire.call_count, 2)
        self.assertTrue(all(call.kwargs['online'] for call in acquire.call_args_list))
        self.assertEqual((self.fixture / 'current.zip').read_bytes(), b'bytes')
        self.assertEqual((self.fixture / 'old.zip').read_bytes(), b'bytes')
