"""C++ recipe boundaries: exact inputs, portable ownership and complete metadata."""
import copy
import io
import json
from pathlib import Path
import tarfile
import tempfile
import unittest
import warnings
import zipfile

from installer_tooling.common import atomic_json, digest
from installer_tooling.cpp_packages import import_legacy, normalize, package_inputs, release_definition
from installer_tooling.payload import inventory
from installer_tooling.release_archive import extract
from installer_tooling.sdk_packages import release_tar


class CppPackageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.inputs = self.root / 'inputs'
        self.name = 'maven/org/wpilib/example/1/example-1-headers.zip'
        archive = self.inputs / self.name
        archive.parent.mkdir(parents=True)
        with zipfile.ZipFile(archive, 'w') as stream:
            stream.writestr('LICENSE.txt', 'Fixture upstream license\n')
            stream.writestr('example.hpp', '#pragma once\n')
        raw = inventory(self.inputs)
        notice = 'licenses/org.wpilib.cpp/LICENSE.md'
        (self.inputs / notice).parent.mkdir(parents=True)
        (self.inputs / notice).write_text('Fixture WPILib license\n', encoding='utf-8', newline='\n')
        versions = {'org.wpilib.build': '1.0.0', 'org.wpilib.sdk.common': '1.0.0',
                    'org.wpilib.toolchain.systemcore': '14.3.0.1'}
        self.definition = {'artifacts_member': 'artifacts.tar.gz', 'legacy_files': raw,
            'texts': {notice: 'Fixture WPILib license\n'}, 'tested_dependencies': versions,
            'package': {'id': 'org.wpilib.cpp', 'publisher': 'core', 'name': 'Fixture C++ SDK',
                        'version': '1.0.0', 'release_date': '2026-11-28', 'provenance': {'fixture': True},
                        'dependencies': {key: {'exact': value} for key, value in versions.items()},
                        'files': inventory(self.inputs),
                        'license_sources': [{'path': self.name, 'member': 'LICENSE.txt'}, {'path': notice}]}}
        self.lock = self.root / 'lock.json'
        self.outer = self.root / 'legacy.tar.gz'
        self.make_archive()

    def save(self):
        atomic_json(self.lock, {'schema': 1, 'kind': 'wpilib-cpp-sdk-lock',
                    'releases': {'v1': {'source': {'fixture': True}, 'targets': {'linux-x64': self.definition}}}})

    def make_archive(self, variant=None):
        data = (self.inputs / self.name).read_bytes()
        inner = io.BytesIO()
        with tarfile.open(fileobj=inner, mode='w:gz') as stream:
            if variant != 'missing':
                info = tarfile.TarInfo(self.name)
                info.size = len(data) + (1 if variant == 'size' else 0)
                info.mode = 0o644
                if variant == 'link':
                    info.type = tarfile.SYMTYPE
                    info.linkname = '/outside'
                    info.size = 0
                stream.addfile(info, io.BytesIO(data + b'x') if info.isfile() else None)
                if variant == 'duplicate':
                    stream.addfile(info, io.BytesIO(data))
        payload = inner.getvalue()
        with tarfile.open(self.outer, 'w:gz') as stream:
            info = tarfile.TarInfo('artifacts.tar.gz')
            info.size = len(payload)
            stream.addfile(info, io.BytesIO(payload))
        self.definition['archive'] = {'url': 'https://example.test/legacy.tar.gz',
                                     'size': self.outer.stat().st_size, 'sha256': digest(self.outer)}
        self.save()

    def test_producer_and_legacy_payloads_and_handoff_match(self):
        (self.inputs / 'unselected.txt').write_text('Other producer output')
        producer = normalize(self.lock, 'v1', 'linux-x64', self.inputs, self.root / 'producer')
        legacy = import_legacy(self.lock, 'v1', 'linux-x64', self.root / 'legacy', self.root / 'cache',
                               archive=self.outer, offline=True)
        self.assertEqual(inventory(producer), inventory(legacy))
        spec = package_inputs(self.lock, 'v1', 'linux-x64', producer, self.root / 'release',
                              revision=3, source_revision='a' * 40)
        package = json.loads(spec.read_text())['packages'][0]
        self.assertEqual(package['dependencies'], self.definition['package']['dependencies'])
        self.assertEqual(len(package['licenses']), 2)
        handoff = release_tar(spec, self.root / 'handoff.tar')
        extract(handoff, self.root / 'unpacked')
        self.assertEqual(inventory(spec.parent), inventory(self.root / 'unpacked'))

    def test_changed_producer_and_extra_normalized_files_fail_atomically(self):
        normalized = normalize(self.lock, 'v1', 'linux-x64', self.inputs, self.root / 'normalized')
        (self.inputs / self.name).write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'differs from lock'):
            normalize(self.lock, 'v1', 'linux-x64', self.inputs, self.root / 'bad-normalized')
        self.assertFalse((self.root / 'bad-normalized').exists())
        (normalized / 'unexpected.txt').write_text('Unexpected owned file')
        with self.assertRaisesRegex(ValueError, 'normalized inventory'):
            package_inputs(self.lock, 'v1', 'linux-x64', normalized, self.root / 'bad-release', revision=1)
        self.assertFalse((self.root / 'bad-release').exists())

    def test_duplicate_link_resized_and_missing_legacy_members_fail(self):
        for variant in ('duplicate', 'link', 'size', 'missing'):
            with self.subTest(variant=variant):
                self.make_archive(variant)
                output = self.root / variant
                with self.assertRaises(ValueError):
                    import_legacy(self.lock, 'v1', 'linux-x64', output, self.root / 'cache',
                                  archive=self.outer, offline=True)
                self.assertFalse(output.exists())

    def test_zip_import_and_malformed_selected_members(self):
        for variant in ('valid', 'duplicate', 'link', 'missing'):
            with self.subTest(variant=variant):
                inner = io.BytesIO()
                with zipfile.ZipFile(inner, 'w') as stream:
                    if variant != 'missing':
                        info = zipfile.ZipInfo(self.name)
                        info.create_system = 3
                        info.external_attr = (0o120777 if variant == 'link' else 0o100644) << 16
                        data = (self.inputs / self.name).read_bytes()
                        stream.writestr(info, data)
                        if variant == 'duplicate':
                            with warnings.catch_warnings():
                                warnings.simplefilter('ignore', UserWarning)
                                stream.writestr(copy.copy(info), data)
                payload = inner.getvalue()
                with tarfile.open(self.outer, 'w:gz') as stream:
                    info = tarfile.TarInfo('artifacts.zip')
                    info.size = len(payload)
                    stream.addfile(info, io.BytesIO(payload))
                self.definition['artifacts_member'] = 'artifacts.zip'
                self.definition['archive'] = {'url': 'https://example.test/legacy.tar.gz',
                    'size': self.outer.stat().st_size, 'sha256': digest(self.outer)}
                self.save()
                output = self.root / ('zip-' + variant)
                if variant == 'valid':
                    import_legacy(self.lock, 'v1', 'linux-x64', output, self.root / 'cache',
                                  archive=self.outer, offline=True)
                    self.assertEqual(inventory(output), self.definition['package']['files'])
                else:
                    with self.assertRaises(ValueError):
                        import_legacy(self.lock, 'v1', 'linux-x64', output, self.root / 'cache',
                                      archive=self.outer, offline=True)
                    self.assertFalse(output.exists())

    def test_unverified_outer_archive_is_rejected(self):
        self.outer.write_bytes(b'Changed outer archive')
        with self.assertRaisesRegex(ValueError, 'Locked input differs'):
            import_legacy(self.lock, 'v1', 'linux-x64', self.root / 'result', self.root / 'cache',
                          archive=self.outer, offline=True)
        self.assertFalse((self.root / 'result').exists())

    def test_incomplete_dependencies_and_notice_mutation_are_rejected(self):
        original = copy.deepcopy(self.definition)
        del self.definition['package']['dependencies']['org.wpilib.build']
        self.save()
        with self.assertRaisesRegex(ValueError, 'dependency contract'):
            release_definition(self.lock, 'v1', 'linux-x64')
        self.definition = copy.deepcopy(original)
        self.definition['tested_dependencies']['org.wpilib.build'] = '2.0.0'
        self.save()
        with self.assertRaisesRegex(ValueError, 'incompatible'):
            release_definition(self.lock, 'v1', 'linux-x64')
        self.definition = copy.deepcopy(original)
        name = next(iter(self.definition['texts']))
        self.definition['texts'][name] = 'Changed notice'
        self.save()
        with self.assertRaisesRegex(ValueError, 'notice differs'):
            release_definition(self.lock, 'v1', 'linux-x64')

    def test_reserved_paths_and_same_version_mutation_are_rejected(self):
        original = copy.deepcopy(self.definition)
        self.definition['package']['files']['components.xml'] = next(iter(self.definition['legacy_files'].values()))
        self.save()
        with self.assertRaises(ValueError):
            release_definition(self.lock, 'v1', 'linux-x64')
        self.definition = original
        self.save()
        lock = json.loads(self.lock.read_text())
        lock['releases']['v2'] = copy.deepcopy(lock['releases']['v1'])
        lock['releases']['v2']['targets']['linux-x64']['package']['name'] = 'Changed identity'
        atomic_json(self.lock, lock)
        with self.assertRaisesRegex(ValueError, 'Same-version'):
            release_definition(self.lock, 'v1', 'linux-x64')


    def test_producer_cpp_dependencies_match_the_target_catalog(self):
        repo = Path(__file__).resolve().parents[1]
        versions = json.loads((repo / 'packaging/release-composition.json').read_bytes())['versions']
        recipes = json.loads((repo / 'packaging/wpilib-cpp-lock.json').read_bytes())['releases']
        for target, pins in versions.items():
            package = recipes['v2027.0.0-alpha-8-producer']['targets'][target]['package']
            for name, constraint in package['dependencies'].items():
                self.assertEqual(constraint, {'exact': pins[name]})


if __name__ == '__main__':
    unittest.main()
