import copy
import json
from pathlib import Path
import tarfile
import tempfile
import unittest

from installer_tooling.common import atomic_json, digest
from installer_tooling.payload import inventory
from installer_tooling.producer_recipe import generate
from installer_tooling.recipe_inventory import content_digest
from installer_tooling.training_packages import import_legacy, normalize, package_inputs, release_definition
from installer_tooling.release_archive import extract
from installer_tooling.sdk_packages import release_tar


class TrainingPackageTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.inputs = self.root / 'inputs'
        self.definition = {'artifacts_member': 'artifacts.tar.gz', 'shared_sdk_version': '1.0.0',
                           'legacy_files': {}, 'texts': {}, 'packages': []}
        for kind, title in [('romi', 'Romi'), ('xrp', 'XRP')]:
            component = 'org.wpilib.support.' + kind
            names = [f'maven/org/wpilib/{kind}Vendordep/example/1/example-1.pom', f'vendordeps/{title}Vendordep.json']
            for name in names:
                path = self.inputs / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text('fixture payload', encoding='utf-8')
                path.chmod(0o644)
            records = inventory(self.inputs)
            raw = {name: records[name] for name in names}
            self.definition['legacy_files'].update(raw)
            notice = 'licenses/' + component + '/LICENSE.md'
            path = self.inputs / notice
            path.parent.mkdir(parents=True)
            path.write_text('fixture notice\n', encoding='utf-8', newline='\n')
            path.chmod(0o644)
            self.definition['texts'][notice] = 'fixture notice\n'
            self.definition['packages'].append({'id': component, 'publisher': 'core', 'name': title,
                'version': '1.0.0', 'release_date': '2026-11-30', 'dependencies': {'org.wpilib.sdk.common': {'exact': '1.0.0'}},
                'files': raw | {notice: inventory(self.inputs)[notice]}, 'license_sources': [{'path': notice}]})
        inner = self.root / 'inner.tar.gz'
        with tarfile.open(inner, 'w:gz') as archive:
            for name in self.definition['legacy_files']:
                archive.add(self.inputs / name, arcname=name)
        self.archive = self.root / 'legacy.tar.gz'
        with tarfile.open(self.archive, 'w:gz') as archive:
            archive.add(inner, arcname='artifacts.tar.gz')
        self.definition['archive'] = {'url': self.archive.as_uri(), 'size': self.archive.stat().st_size, 'sha256': digest(self.archive)}
        self.lock = self.root / 'lock.json'
        self.save()

    def save(self):
        atomic_json(self.lock, {'schema': 1, 'kind': 'wpilib-training-support-lock',
            'releases': {'v1': {'source': {'fixture': True}, 'targets': {target: self.definition for target in
                ('linux-x64', 'windows-x64', 'macos-x64', 'macos-arm64')}}}})

    def test_compact_recipe_generates_publishable_inventory_and_binds_observed_bytes(self):
        recipe = json.loads(self.lock.read_bytes())
        recipe['schema'] = 2
        targets = recipe['releases']['v1']['targets']
        definition = targets['linux-x64']
        recipe['releases']['v1']['targets'] = {'linux-x64': definition}
        for key in ('archive', 'legacy_files', 'artifacts_member'):
            del definition[key]
        for package in definition['packages']:
            package.update(content_source='maven', roots=sorted(package.pop('files')))
        for notice in definition['texts']:
            (self.inputs / notice).unlink()
        atomic_json(self.lock, recipe)
        tree = self.root / 'training'
        receipt = generate('training', self.lock, 'v1', 'linux-x64', self.inputs, tree, self.root, offline=True)
        self.assertEqual(json.loads(self.lock.read_bytes()), recipe)
        observed = json.loads(receipt.read_bytes())['normalized_sha256']
        self.assertEqual(observed, {p['id']: content_digest(p['files']) for p in self.definition['packages']})
        package_inputs(receipt, 'v1', 'linux-x64', tree, self.root / 'good', revision=1)
        (tree / next(iter(self.definition['legacy_files']))).write_bytes(b'changed')
        with self.assertRaises(ValueError):
            package_inputs(receipt, 'v1', 'linux-x64', tree, self.root / 'bad', revision=1)
        self.assertFalse((self.root / 'bad').exists())

    def test_legacy_producer_equivalence_and_portable_complete_core_fragment(self):
        (self.inputs / 'unselected.txt').write_text('preserved producer output')
        producer = normalize(self.lock, 'v1', 'linux-x64', self.inputs, self.root / 'producer')
        legacy = import_legacy(self.lock, 'v1', 'linux-x64', self.root / 'legacy', self.root / 'cache', archive=self.archive, offline=True)
        self.assertEqual(inventory(producer), inventory(legacy))
        for target in ('linux-x64', 'windows-x64', 'macos-x64', 'macos-arm64'):
            spec = package_inputs(self.lock, 'v1', target, producer, self.root / target, revision=1, source_revision='a' * 40)
            value = json.loads(spec.read_text())
            self.assertEqual(value['publisher'], 'core')
            self.assertEqual({p['id'] for p in value['packages']}, {'org.wpilib.support.romi', 'org.wpilib.support.xrp'})
            self.assertTrue(all(p['licenses'][0]['text'] == 'fixture notice\n' for p in value['packages']))
            self.assertTrue(all(set(p['dependencies']) == {'org.wpilib.sdk.common'} for p in value['packages']))
        archive = release_tar(spec, self.root / 'handoff.tar')
        extract(archive, self.root / 'handoff')
        self.assertEqual(inventory(spec.parent), inventory(self.root / 'handoff'))

    def test_modified_inputs_and_notices_fail_before_promotion(self):
        name = next(iter(self.definition['legacy_files']))
        (self.inputs / name).write_text('changed')
        with self.assertRaisesRegex(ValueError, 'differs from lock'):
            normalize(self.lock, 'v1', 'linux-x64', self.inputs, self.root / 'bad')
        self.assertFalse((self.root / 'bad').exists())
        self.definition['texts'][next(iter(self.definition['texts']))] = 'changed'
        self.save()
        with self.assertRaisesRegex(ValueError, 'notice differs'):
            release_definition(self.lock, 'v1', 'linux-x64')

    def test_dependencies_ownership_and_version_identity_fail_closed(self):
        original = copy.deepcopy(self.definition)
        self.definition['packages'][0]['dependencies']['org.wpilib.sdk.common'] = {'exact': '2.0.0'}
        self.save()
        with self.assertRaisesRegex(ValueError, 'tested SDK'):
            release_definition(self.lock, 'v1', 'linux-x64')
        self.definition = copy.deepcopy(original)
        self.definition['packages'][0]['files']['maven/org/wpilib/unrelated/file'] = next(iter(original['legacy_files'].values()))
        self.save()
        with self.assertRaisesRegex(ValueError, 'invalid or overlapping'):
            release_definition(self.lock, 'v1', 'linux-x64')
        self.definition = original
        self.save()
        lock = json.loads(self.lock.read_text())
        lock['releases']['v2'] = copy.deepcopy(lock['releases']['v1'])
        lock['releases']['v2']['targets']['linux-x64']['packages'][0]['name'] = 'different'
        atomic_json(self.lock, lock)
        with self.assertRaisesRegex(ValueError, 'Same-version'):
            release_definition(self.lock, 'v1', 'linux-x64')

    def test_mutated_normalized_tree_and_outer_archive_fail(self):
        normalized = normalize(self.lock, 'v1', 'linux-x64', self.inputs, self.root / 'normalized')
        (normalized / 'extra.txt').write_text('unexpected')
        with self.assertRaises(ValueError):
            package_inputs(self.lock, 'v1', 'linux-x64', normalized, self.root / 'bad-package', revision=1)
        self.assertFalse((self.root / 'bad-package').exists())
        self.archive.write_bytes(b'corrupt')
        with self.assertRaisesRegex(ValueError, 'Locked input differs'):
            import_legacy(self.lock, 'v1', 'linux-x64', self.root / 'bad-import', self.root / 'cache', archive=self.archive, offline=True)
        self.assertFalse((self.root / 'bad-import').exists())


if __name__ == '__main__':
    unittest.main()
