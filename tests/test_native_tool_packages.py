"""Contract and adversarial-input checks for independent native tool packages."""
import io
import json
import os
from pathlib import Path
import shutil
import tarfile
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from installer_tooling import coordinated_release
from installer_tooling.common import digest
from installer_tooling.native_tool_packages import TOOLS, import_legacy, normalize, package_inputs, release_definition
from installer_tooling.payload import inventory
from installer_tooling.release_composition import compose
from installer_tooling.sdk_packages import release_tar
from installer_tooling.release_archive import extract
from installer_tooling.windows_dependencies import verify_private_runtime


class NativeToolsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.archives = self.root / 'archives'
        self.archives.mkdir()
        packages = []
        # Minimal ELF header is sufficient for architecture parsing; these tests
        # never execute fixtures. Real release acceptance uses upstream binaries.
        elf = bytearray(64)
        elf[:6] = b'\x7fELF\x02\x01'
        elf[18:20] = (62).to_bytes(2, 'little')
        for name in TOOLS:
            archive = self.archives / (name + '.zip')
            with zipfile.ZipFile(archive, 'w') as z:
                for path, data in [(f'linux/x86-64/{name}', elf), ('LICENSE.md', b'Fixture license')]:
                    info = zipfile.ZipInfo(path)
                    info.external_attr = 0o100644 << 16
                    z.writestr(info, data)
            raw = self.root / 'reference' / 'tools' / name
            extract(archive, raw)
            packages.append({'id': 'org.wpilib.' + name, 'name': name, 'version': '2027.0.1.1',
                'dependencies': {}, 'release_date': '2026-11-28', 'executable': f'tools/{name}/linux/x86-64/{name}',
                'archive_member': 'tools/artifacts/' + archive.name,
                'archive': {'size': archive.stat().st_size, 'sha256': digest(archive)},
                'files': {p: r for p, r in inventory(self.root / 'reference').items() if p.startswith('tools/' + name + '/')},
                'license_sources': [{'path': f'tools/{name}/LICENSE.md'}]})
        self.definition = {'packages': packages, 'artifacts_member': 'release/artifacts.tar.gz'}
        self.lock = {'kind': 'wpilib-native-tools-lock', 'schema': 1, 'releases': {'v1': {
            'source': {'repository': 'https://example.invalid/tools', 'commit': 'a' * 40},
            'targets': {'linux-x64': self.definition}}}}
        self.lock_path = self.root / 'lock.json'
        self.save()

    def save(self):
        self.lock_path.write_text(json.dumps(self.lock))

    def package(self, inputs=None, output='release'):
        return package_inputs(self.lock_path, 'v1', 'linux-x64', inputs or self.root / 'reference',
                              self.root / output, revision=1)

    def legacy(self, *, duplicate=False, missing=False, link=False):
        inner = self.root / 'inner.tar.gz'
        with tarfile.open(inner, 'w:gz') as z:
            for i, package in enumerate(self.definition['packages']):
                if missing and i == 0:
                    continue
                source = self.archives / Path(package['archive_member']).name
                if link and i == 0:
                    member = tarfile.TarInfo(package['archive_member'])
                    member.type, member.linkname = tarfile.SYMTYPE, '/outside'
                    z.addfile(member)
                else:
                    z.add(source, arcname=package['archive_member'])
                    if duplicate and i == 0:
                        z.add(source, arcname=package['archive_member'])
            # Unselected legacy files must not be extracted or executed.
            member = tarfile.TarInfo('../../not-selected')
            z.addfile(member, io.BytesIO())
        outer = self.root / 'legacy.tar.gz'
        with tarfile.open(outer, 'w:gz') as z:
            z.add(inner, arcname=self.definition['artifacts_member'])
        self.definition['archive'] = {'url': 'https://example.invalid/legacy', 'size': outer.stat().st_size, 'sha256': digest(outer)}
        self.save()
        return outer

    def test_producer_archives_and_legacy_import_have_identical_payloads(self):
        outer = self.legacy()
        imported = import_legacy(self.lock_path, 'v1', 'linux-x64', self.root / 'imported',
                                 self.root / 'cache', archive=outer, offline=True)
        normalized = normalize(self.definition, 'linux-x64', self.archives, self.root / 'normalized')
        self.assertEqual(inventory(imported), inventory(normalized))
        self.assertEqual(inventory(imported), inventory(self.root / 'reference'))
        a, b = self.package(imported), self.package(normalized, 'producer-release')
        self.assertEqual(inventory(a.parent), inventory(b.parent))
        tar = release_tar(a, self.root / 'handoff/release.tar')
        extract(tar, self.root / 'unpacked')
        self.assertEqual(inventory(a.parent), inventory(self.root / 'unpacked'))

    def test_duplicate_missing_and_link_members_fail_atomically(self):
        for flag in ('duplicate', 'missing', 'link'):
            outer = self.legacy(**{flag: True})
            with self.assertRaises(ValueError):
                import_legacy(self.lock_path, 'v1', 'linux-x64', self.root / 'imported', self.root / 'cache', archive=outer)
            self.assertFalse((self.root / 'imported').exists())

    def test_bad_producer_file_and_extra_archive_content_are_rejected(self):
        p = self.root / 'reference/tools/glass/LICENSE.md'
        p.write_bytes(b'corrupt')
        with self.assertRaisesRegex(ValueError, 'differs from lock'):
            self.package()
        self.assertFalse((self.root / 'release').exists())
        archive = self.archives / 'glass.zip'
        with zipfile.ZipFile(archive, 'a') as z:
            z.writestr('unexpected.txt', b'changed upstream')
        with self.assertRaisesRegex(ValueError, 'locked archive'):
            normalize(self.definition, 'linux-x64', self.archives, self.root / 'normalized')
        self.assertFalse((self.root / 'normalized').exists())

    def test_wrong_native_architecture_is_rejected(self):
        p = self.root / 'reference/tools/glass/linux/x86-64/glass'
        data = bytearray(p.read_bytes())
        data[18:20] = (183).to_bytes(2, 'little')
        p.write_bytes(data)
        self.definition['packages'][0]['files'] = {n: r for n, r in inventory(self.root / 'reference').items() if n.startswith('tools/glass/')}
        self.save()
        with self.assertRaisesRegex(ValueError, 'does not support'):
            self.package()
        self.assertFalse((self.root / 'release').exists())

    def test_recipe_rejects_partial_catalog_and_mutable_versions(self):
        item = self.definition['packages'].pop()
        self.save()
        with self.assertRaisesRegex(ValueError, 'all five'):
            self.package()
        self.definition['packages'].append(item)
        self.lock['releases']['v2'] = json.loads(json.dumps(self.lock['releases']['v1']))
        self.lock['releases']['v2']['targets']['linux-x64']['packages'][0]['name'] = 'Changed'
        self.save()
        with self.assertRaisesRegex(ValueError, 'Same-version'):
            self.package()

    def test_complete_composition_preserves_payloads_and_provenance(self):
        spec = self.package()
        ids = {p['id'] for p in self.definition['packages']}
        composed = compose([spec], self.root / 'complete', ids)
        expected_spec = json.loads(spec.read_text())
        expected_spec.pop('requires_composition')
        self.assertEqual(json.loads(composed.read_text()), expected_spec)
        self.assertEqual(json.loads((composed.parent / 'composition.json').read_text())['expected_components'], sorted(ids))
        with self.assertRaisesRegex(ValueError, 'complete expected'):
            compose([spec], self.root / 'incomplete', ids | {'org.wpilib.java'})
        self.assertFalse((self.root / 'incomplete').exists())
        with self.assertRaisesRegex(ValueError, 'duplicate component'):
            compose([spec, spec], self.root / 'duplicate', ids)

    def test_recipe_fragment_cannot_replace_a_publisher_catalog(self):
        from installer_tooling.repository import publish
        spec = self.package()
        with self.assertRaisesRegex(ValueError, 'requires complete publisher composition'):
            publish(spec, self.root / 'store', None, {}, None)
        self.assertFalse((self.root / 'store').exists())

    def test_composition_rejects_conflicting_paths_and_release_coordinates(self):
        spec = self.package()
        other = self.root / 'other'
        shutil.copytree(spec.parent, other)
        data = json.loads((other / 'spec.json').read_text())
        data['revision'] = 2
        (other / 'spec.json').write_text(json.dumps(data))
        ids = {p['id'] for p in self.definition['packages']}
        with self.assertRaisesRegex(ValueError, 'coordinates differ'):
            compose([spec, other / 'spec.json'], self.root / 'mixed', ids)
        data['revision'] = 1
        data['packages'] = [dict(data['packages'][0], id='org.wpilib.extra')]
        (other / 'spec.json').write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, 'Conflicting ownership'):
            compose([spec, other / 'spec.json'], self.root / 'mixed', ids | {'org.wpilib.extra'})

    def test_private_windows_runtime_checks_transitive_imports(self):
        exe, direct, indirect = [self.root / n for n in ('app.exe', 'one.dll', 'two.dll')]
        for path in (exe, direct, indirect):
            path.write_bytes(b'fixture')
        imports = {exe.name: ['kernel32.dll', 'one.dll'], direct.name: ['two.dll'], indirect.name: ['one.dll']}
        with patch('installer_tooling.windows_dependencies.pe_imports', side_effect=lambda p: imports[p.name]), patch(
                'installer_tooling.windows_dependencies.binary_architectures', return_value=('windows', {'x64'})) as architecture:
            self.assertEqual(set(verify_private_runtime(exe)), set(imports))
            architecture.side_effect = lambda p: ('windows', {'arm64' if p == indirect else 'x64'})
            with self.assertRaisesRegex(ValueError, 'architecture differs'):
                verify_private_runtime(exe)
            architecture.side_effect = None
            indirect.unlink()
            with self.assertRaisesRegex(ValueError, 'Missing private Windows runtime two.dll'):
                verify_private_runtime(exe)

    def test_all_five_native_tools_have_direct_archive_sources(self):
        repo = Path(__file__).resolve().parents[1]
        lock = json.loads((repo / 'packaging/wpilib-tools-lock.json').read_bytes())
        manifest, _ = coordinated_release.definition(repo, 'packaging/release.json')
        for target, plan in manifest['targets'].items():
            recipe = plan['recipes']['tools']
            packages = lock['releases'][recipe['release']]['targets'][target]['packages']
            self.assertEqual(len(packages), 5)
            sources = {s.get('destination') for s in recipe['sources']}
            for package in packages:
                self.assertIn(Path(package['archive_member']).name, sources)
                self.assertEqual(package['dependencies'], {})
                self.assertNotIn('files', package)


if __name__ == '__main__':
    unittest.main()
