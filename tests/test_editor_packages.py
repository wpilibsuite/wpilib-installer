"""Editor recipes cannot turn upstream binaries into a hosted publisher handoff."""
import io
import json
from pathlib import Path
import struct
import tarfile
import tempfile
import unittest
from unittest.mock import patch

from installer_tooling.common import atomic_json, digest
from installer_tooling.editor_packages import COMPONENT, definition, package_archive
from installer_tooling.offline_acceptance import host_target
from installer_tooling.payload import inventory
from installer_tooling.release_archive import extract
from installer_tooling.release_composition import compose
from installer_tooling.sdk_packages import release_tar


class EditorRecipeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.target = host_target()
        self.commit = 'a' * 40
        if self.target.startswith('linux'):
            binary = bytearray(64)
            binary[:6] = b'\x7fELF\x02\x01'
            struct.pack_into('<H', binary, 18, 62)
        elif self.target.startswith('windows'):
            binary = bytearray(134)
            binary[:2] = b'MZ'
            struct.pack_into('<I', binary, 60, 128)
            binary[128:] = b'PE\0\0\x64\x86'
        else:
            cpu = 0x100000c if self.target.endswith('arm64') else 0x1000007
            binary = b'\xcf\xfa\xed\xfe' + struct.pack('<I', cpu) + bytes(56)
        self.contents = {'editor': bytes(binary), 'LICENSE.rtf': b'{\\rtf1 Fixture terms}',
            'ThirdPartyNotices.txt': b'Fixture dependency notices',
            'product.json': json.dumps({'version': '1.0.0', 'quality': 'stable', 'commit': self.commit}).encode(),
            'package.json': b'{"version":"1.0.0","desktopName":"code.desktop"}'}
        self.archive = self.root / 'renamed browser download.tar.gz'
        self.lock = self.root / 'lock.json'
        self.rebuild()

    def record(self, path):
        return {'path': path.relative_to(self.root).as_posix(), 'size': path.stat().st_size, 'sha256': digest(path)}

    def rebuild(self):
        with tarfile.open(self.archive, 'w:gz') as stream:
            for name, content in self.contents.items():
                item = tarfile.TarInfo(name)
                item.mode = 0o755 if name == 'editor' else 0o644
                item.size = len(content)
                stream.addfile(item, io.BytesIO(content))
        with tempfile.TemporaryDirectory(dir=self.root) as temp:
            extract(self.archive, Path(temp) / 'tree/vscode')
            files = inventory(Path(temp) / 'tree')
        manifest = self.root / 'files.json'
        atomic_json(manifest, files)
        license = self.root / 'license.txt'
        license.write_text('Fixture terms\n')
        recipe = {'external_archive': {'url': 'https://downloads.example.test/editor.tar.gz',
            'download_name': 'editor.tar.gz', 'prefix': 'vscode', 'size': self.archive.stat().st_size,
            'sha256': digest(self.archive)}, 'inventory': self.record(manifest),
            'executable': 'vscode/editor', 'product_manifest': 'vscode/product.json',
            'package_manifest': 'vscode/package.json', 'license_source': 'vscode/LICENSE.rtf',
            'third_party_notices': 'vscode/ThirdPartyNotices.txt',
            'legacy_config': {'VsCodeVersion': '1.0.0', 'VsCodeLinuxHash': digest(self.archive)}}
        atomic_json(self.lock, {'kind': 'wpilib-editor-lock', 'schema': 1,
            'external_origins': ['https://downloads.example.test'],
            'versions': {'1.0.0': {'commit': self.commit, 'release_date': '2026-01-01',
                'license_text': self.record(license), 'targets': {self.target: recipe}}}})
        atomic_json(self.root / 'legacy.json', recipe['legacy_config'])

    def package(self, name='result', **kwargs):
        return package_archive(self.lock, '1.0.0', self.target, self.archive,
                               self.root / name, revision=1, **kwargs)

    def test_legacy_and_producer_emit_identical_metadata_only_packages_without_network(self):
        with patch('installer_tooling.external_assets.open_direct', side_effect=AssertionError('Unexpected fetch')):
            producer = self.package('producer', source_revision='producer-commit')
            legacy = self.package('legacy', legacy_config=self.root / 'legacy.json')
            self.assertEqual(json.loads(producer.read_text()), json.loads(legacy.read_text()))
            for spec in (producer, legacy):
                self.assertEqual({p.name for p in spec.parent.iterdir()}, {'spec.json', 'provenance.json'})
                package = json.loads(spec.read_text())['packages'][0]
                self.assertEqual(package['id'], COMPONENT)
                self.assertFalse({'payload', 'data_archive'} & package.keys())
                self.assertEqual(package['external_archive']['sha256'], digest(self.archive))
            composed = compose([producer], self.root / 'composed', [COMPONENT])
            handoff = release_tar(composed, self.root / 'handoff.tar')
            with tarfile.open(handoff) as stream:
                self.assertEqual(set(stream.getnames()), {'spec.json', 'composition.json'})
            self.assertEqual(set(json.loads(composed.read_text())['packages'][0]['file_records']),
                             {'vscode/' + name for name in self.contents})

    @unittest.skipUnless(__import__('sys').platform == 'linux', 'Linux editor branding')
    def test_linux_identity_is_a_verified_qt_owned_transform(self):
        from installer_tooling.archive_replacements import apply, script
        from installer_tooling.external_assets import stage
        package = json.loads(self.package().read_text())['packages'][0]
        descriptor = package['external_archive']
        self.assertEqual(package['upstream']['linux_desktop_id'], 'org.wpilib.vscode-2027-1.0.0')
        destination = self.root / 'staged'
        archived = stage(descriptor, package['file_records'],
                         {'external_origins': ['https://downloads.example.test']}, destination, local=self.archive)
        self.assertEqual(digest(archived), digest(self.archive))
        tree = self.root / 'installed'
        extract(archived, tree / 'vscode')
        apply(tree, descriptor['text_replacements'], 'vscode')
        self.assertEqual(inventory(tree), package['file_records'])
        self.assertEqual(json.loads((tree / 'vscode/package.json').read_text())['desktopName'],
                         'org.wpilib.vscode-2027-1.0.0.desktop')
        self.assertIn('component.addOperation("Replace"', script(descriptor['text_replacements'], 'vscode'))
        with self.assertRaisesRegex(ValueError, 'exactly once'):
            apply(tree, descriptor['text_replacements'], 'vscode')
        with self.assertRaisesRegex(ValueError, 'Qt variables'):
            script([dict(descriptor['text_replacements'][0], replace='@HomeDir@')], 'vscode')
        with self.assertRaises(ValueError):
            script([dict(descriptor['text_replacements'][0], path='../outside')], 'vscode')

    def test_bad_input_archive_or_legacy_config_leaves_no_handoff(self):
        self.archive.write_bytes(b'corrupt browser file')
        with self.assertRaisesRegex(ValueError, 'digest/length'):
            self.package()
        self.assertFalse((self.root / 'result').exists())
        self.rebuild()
        atomic_json(self.root / 'legacy.json', {'VsCodeVersion': 'another'})
        with self.assertRaisesRegex(ValueError, 'Legacy editor configuration'):
            self.package(legacy_config=self.root / 'legacy.json')
        self.assertFalse((self.root / 'result').exists())

    def test_companion_metadata_cannot_change_escape_or_drop_owned_notices(self):
        (self.root / 'license.txt').write_text('Unreviewed terms')
        with self.assertRaisesRegex(ValueError, 'differs from its lock'):
            self.package()
        self.rebuild()
        lock = json.loads(self.lock.read_text())
        recipe = lock['versions']['1.0.0']['targets'][self.target]
        recipe['third_party_notices'] = 'elsewhere.txt'
        atomic_json(self.lock, lock)
        with self.assertRaisesRegex(ValueError, 'owned regular file'):
            self.package()
        recipe['third_party_notices'] = 'vscode/ThirdPartyNotices.txt'
        recipe['inventory']['path'] = '../outside.json'
        atomic_json(self.lock, lock)
        with self.assertRaises(ValueError):
            self.package()

    def test_archive_product_identity_and_architecture_are_verified(self):
        for field in ('commit', 'version', 'quality'):
            with self.subTest(field=field):
                value = {'commit': self.commit, 'version': '1.0.0', 'quality': 'stable', field: 'wrong'}
                self.contents['product.json'] = json.dumps(value).encode()
                self.rebuild()
                with self.assertRaisesRegex(ValueError, 'version or source commit'):
                    self.package()
        self.contents['product.json'] = json.dumps({'commit': self.commit, 'version': '1.0.0', 'quality': 'stable'}).encode()
        self.contents['editor'] = b'not a native executable'
        self.rebuild()
        with self.assertRaisesRegex(ValueError, 'Unsupported native executable'):
            self.package()
        self.assertFalse((self.root / 'result').exists())

    def test_archive_must_match_reviewed_inventory_not_just_outer_hash(self):
        self.contents['unreviewed.txt'] = b'additional data'
        self.rebuild()
        updated = json.loads(self.lock.read_text())
        # Keep the current archive hash but remove a file from the reviewed tree.
        files = json.loads((self.root / 'files.json').read_text())
        del files['vscode/unreviewed.txt']
        atomic_json(self.root / 'files.json', files)
        updated['versions']['1.0.0']['targets'][self.target]['inventory'] = self.record(self.root / 'files.json')
        atomic_json(self.lock, updated)
        with self.assertRaisesRegex(ValueError, 'reviewed installed layout'):
            self.package()
        self.assertFalse((self.root / 'result').exists())

    def test_real_lock_covers_four_targets_with_original_archive_and_license_identities(self):
        lock = Path(__file__).resolve().parents[1] / 'packaging/wpilib-editor-lock.json'
        expected = {'linux-x64': 2372, 'windows-x64': 2430, 'macos-x64': 2746, 'macos-arm64': 2746}
        for target, count in expected.items():
            selected, recipe, records, licenses = definition(lock, '1.134.0', target)
            self.assertIsNone(records)
            self.assertRegex(recipe['content_sha256'], r'^[a-f0-9]{64}$')
            self.assertEqual(selected['commit'], '110a328ea54b42367b803ec53ee0bf52ef26b419')
            self.assertTrue(recipe['external_archive']['url'].startswith('https://vscode.download.prss.microsoft.com/'))
            self.assertIn('MICROSOFT SOFTWARE LICENSE TERMS', licenses[0]['text'])
            self.assertIn('share, publish, rent or lease', licenses[0]['text'])
            self.assertNotIn('inventory', recipe)

    def test_upgrade_baseline_is_a_distinct_original_release_on_every_target(self):
        lock = Path(__file__).resolve().parents[1] / 'packaging/wpilib-editor-lock.json'
        for target in ('linux-x64', 'windows-x64', 'macos-x64', 'macos-arm64'):
            old, recipe, records, _ = definition(lock, '1.133.0', target)
            current, next_recipe, next_records, _ = definition(lock, '1.134.0', target)
            self.assertNotEqual(old['commit'], current['commit'])
            self.assertNotEqual(recipe['external_archive']['sha256'], next_recipe['external_archive']['sha256'])
            self.assertNotEqual(recipe['content_sha256'], next_recipe['content_sha256'])
            self.assertNotIn('legacy_config', recipe)
            self.assertEqual(old['license_text'], current['license_text'])


if __name__ == '__main__':
    unittest.main()
