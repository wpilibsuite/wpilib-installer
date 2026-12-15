"""Build evidence binds exact outputs and refuses stale/dirty source identities."""
import base64
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from tools.client_provenance import archive_files, digest, generate, nuget_components


class ClientProvenanceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.assets, self.work = self.root / 'assets', self.root / 'work'
        self.assets.mkdir(); self.work.mkdir()
        self.source = {'revision': 'a' * 40, 'tracked_tree_sha256': 'b' * 64, 'modified': False}
        self.identity = patch('tools.client_provenance.source_identity', return_value=self.source)
        self.identity.start(); self.addCleanup(self.identity.stop)
        for name in ('client/global.json', 'tools/ifw-lock.json', 'client/vendor/avalonia/source-lock.json',
                     'client/vendor/ifw-notices/source-lock.json', 'client/vendor/qt-notices/inventory.json',
                     'client/vendor/nuget-notices/sources.json'):
            path = self.root / name; path.parent.mkdir(parents=True, exist_ok=True); path.write_text('{}')
        (self.assets / 'bootstrap.json').write_text('{"target":"linux-x64"}')
        tuf = self.root / 'client/vendor/tuf'
        tuf.mkdir(parents=True)
        (tuf / 'source-lock.json').write_text(json.dumps({'version': '1.1.1',
            'repository': 'https://github.com/mitchdenny/sigstore-dotnet', 'commit': 'c' * 40}))
        (tuf / 'slh-dsa.patch').write_text('fixture patch')
        (self.assets / 'manager-source.tar').write_bytes(b'verified source archive fixture')
        self.inputs = []
        for name in ('App', 'Launcher'):
            path = self.work / 'artifacts/obj' / name / 'project.assets.json'
            path.parent.mkdir(parents=True)
            path.write_text(json.dumps({'version': 4, 'libraries': {
                'Example/1.2.3': {'type': 'package', 'sha512': base64.b64encode(b'a' * 64).decode()},
                'Core/1.0.0': {'type': 'project'}}}))
            self.inputs.append(path)
        self.archive = self.root / 'manager-application.zip'
        for path, name in ((self.archive, 'wpilib-manager'), (self.work / 'application.zip', 'wpilib-client'),
                           (self.assets / 'engine.zip', 'engine'), (self.assets / 'runtime.zip', 'lib/library.so')):
            with zipfile.ZipFile(path, 'w') as archive:
                archive.writestr(name, b'fixture')

    def generate(self):
        return generate(self.root, self.assets, self.work, self.archive, self.source)

    def test_source_worker_records_actual_builder_instead_of_binary_download(self):
        paths = {
            'ifw-inventory.json': self.assets / 'ifw-notices/inventory.json',
            'tools/rebuild_ifw.py': self.root / 'tools/rebuild_ifw.py',
            '.github/containers/ifw-rebuild.Dockerfile': self.root / '.github/containers/ifw-rebuild.Dockerfile',
        }
        for path in paths.values():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('{"source_build":{}}')
        _, statement = self.generate()
        items = statement['predicate']['buildDefinition']['resolvedDependencies']
        materials = {item['name']: item['digest']['sha256'] for item in items}
        self.assertNotIn('tools/ifw-lock.json', materials)
        for name, path in paths.items():
            self.assertEqual(materials[name], digest(path))

    def test_exact_output_digests_and_explicit_incomplete_inventory(self):
        bom, provenance = self.generate()
        self.assertEqual(bom['compositions'][0]['aggregate'], 'incomplete')
        self.assertEqual(len(bom['components']), 5)
        tuf = next(component for component in bom['components'] if component['bom-ref'] == 'source:wpilib-tuf')
        self.assertEqual(tuf['version'], '1.1.1-wpilib.1')
        self.assertEqual(tuf['licenses'], [{'license': {'id': 'MIT'}}])
        self.assertEqual(provenance['subject'][0]['digest']['sha256'], digest(self.archive))
        self.assertEqual(provenance['subject'][1]['digest']['sha256'], digest(self.assets / 'manager-sbom.cdx.json'))
        self.assertEqual(provenance['subject'][2]['digest']['sha256'], digest(self.assets / 'manager-source.tar'))
        self.assertNotIn(str(self.root), json.dumps(provenance))
        first = digest(self.assets / 'manager-provenance.json')
        self.generate()
        self.assertEqual(first, digest(self.assets / 'manager-provenance.json'))
        with self.archive.open('ab') as stream:
            stream.write(b'changed delivered bytes')
        _, changed = self.generate()
        self.assertNotEqual(changed['subject'][0], provenance['subject'][0])

    def test_dirty_or_changed_source_cannot_receive_release_evidence(self):
        for change in ({'modified': True}, {'revision': 'c' * 40}, {'tracked_tree_sha256': 'd' * 64}):
            with self.subTest(change=change), patch('tools.client_provenance.source_identity', return_value={**self.source, **change}):
                with self.assertRaisesRegex(ValueError, 'unchanged, clean source'):
                    self.generate()
        self.assertFalse((self.assets / 'manager-provenance.json').exists())

    def test_conflicting_or_invalid_nuget_digests_fail(self):
        for hashed in (base64.b64encode(b'b' * 64).decode(), base64.b64encode(b'a').decode(), 'not base64'):
            self.inputs[1].write_text(json.dumps({'version': 4, 'libraries': {
                'Example/1.2.3': {'type': 'package', 'sha512': hashed}}}))
            with self.subTest(hashed=hashed), self.assertRaises(ValueError):
                nuget_components(self.inputs)

    def test_release_build_refuses_uncommitted_inputs_before_qt(self):
        from tools.build_client import build
        with patch('tools.client_provenance.source_identity', return_value={**self.source, 'modified': True}):
            with self.assertRaisesRegex(ValueError, 'clean committed source'):
                build('absent-bootstrap', 'absent-ifw', self.root / 'download', self.assets,
                      require_release_evidence=True)

    def test_archive_validation_precedes_windows_name_normalization(self):
        with zipfile.ZipFile(self.archive, 'w') as archive:
            member = zipfile.ZipInfo('placeholder')
            member.filename = 'unsafe\\member'
            archive.writestr(member, 'untrusted path')
        # Exercise Python's Windows reader normalization even on a Linux host.
        with patch.object(zipfile.os, 'sep', '\\'):
            with zipfile.ZipFile(self.archive) as archive:
                self.assertEqual(archive.infolist()[0].filename, 'unsafe/member')
            with self.assertRaisesRegex(ValueError, 'Normalized build archive member'):
                archive_files(self.archive, 'test:')

    def test_archive_paths_are_checked_without_extraction(self):
        for name in ('../escape', '/absolute', 'a\\b', 'a/./b'):
            with zipfile.ZipFile(self.archive, 'w') as archive:
                # ZipInfo normalizes host separators on Windows. Set the raw
                # member name afterwards so every host tests the same bad ZIP.
                member = zipfile.ZipInfo('placeholder')
                member.filename = name
                archive.writestr(member, 'untrusted path')
            with self.subTest(name=name), self.assertRaises(ValueError):
                archive_files(self.archive, 'test:')
        self.assertFalse((self.root / 'escape').exists())
