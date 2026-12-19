import copy
import json
from pathlib import Path
import tempfile
import unittest

from installer_tooling.common import atomic_json
from installer_tooling.first_release import compose_release, definition, inspect

CONFIG = Path(__file__).resolve().parents[1] / 'packaging/release-composition.json'


class FirstReleaseTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.config = definition(CONFIG)
        for versions in self.config['versions'].values():
            versions.update({name: '1.0' for name in versions})
        self.config_path = self.root / 'config.json'
        atomic_json(self.config_path, self.config)
        self.specs = []
        self.values = {}
        for publisher, ids in self.config['publishers'].items():
            spec = {'publisher': publisher, 'target': 'linux-x64', 'season': '2027',
                    'channel': 'release-development', 'revision': 1, 'archive_format': 'tar.gz', 'packages': []}
            for name in ids:
                payload = self.root / publisher / name
                payload.mkdir(parents=True)
                (payload / (name + '.txt')).write_text(name)
                spec['packages'].append({'id': name, 'version': '1.0', 'name': name, 'payload': name,
                                         'dependencies': {}})
            if publisher == 'elastic':
                spec['packages'][0].pop('dependencies')
            path = self.root / publisher / 'spec.json'
            self.values[publisher] = spec
            atomic_json(path, spec)
            self.specs.append(path)

    def test_complete_catalog_composes_all_publishers_and_seven_profiles(self):
        result = compose_release(self.config_path, self.specs, self.root / 'complete')
        catalog = json.loads(result.read_text())
        self.assertEqual(len(catalog['versions']), 24)
        self.assertEqual(len(catalog['profiles']), 7)
        self.assertEqual(catalog['wpilib_year_folder'], '2027_alpha7')
        self.assertEqual(set(catalog['profiles']['full']), set(catalog['versions']))
        self.assertIn('org.wpilib.docs.python', catalog['versions'])
        self.assertFalse(any(name.startswith('org.robotpy.') for name in catalog['versions']))
        self.assertEqual(len(list(result.parent.glob('*/spec.json'))), 9)

    def test_missing_component_publisher_and_version_closure_fail_before_output(self):
        path = self.root / 'core/spec.json'
        original = self.values['core']
        for case in ('missing', 'publisher', 'dependency', 'cycle'):
            changed = copy.deepcopy(original)
            if case == 'missing': changed['packages'].pop()
            elif case == 'publisher': changed['publisher'] = 'distribution'
            elif case == 'dependency': changed['packages'][0]['dependencies'] = {'org.wpilib.jdk': {'exact': '2.0'}}
            else: changed['packages'][0]['dependencies'] = {changed['packages'][0]['id']: '1.0'}
            atomic_json(path, changed)
            output = self.root / case
            with self.subTest(case=case), self.assertRaises(ValueError):
                compose_release(self.config_path, self.specs, output)
            self.assertFalse(output.exists())
        atomic_json(path, original)

    def test_cross_publisher_payload_conflict_is_rejected(self):
        source = self.root / 'distribution/org.wpilib.jdk'
        (source / 'org.wpilib.jdk.txt').rename(source / 'org.wpilib.java.txt')
        with self.assertRaisesRegex(ValueError, 'Conflicting ownership'):
            inspect(self.config, self.specs)

    def test_profile_closure_includes_dependencies_without_changing_default_roots(self):
        path = self.root / 'core/spec.json'
        spec = self.values['core']
        package = next(p for p in spec['packages'] if p['id'] == 'org.wpilib.java')
        package['dependencies'] = {'org.wpilib.jdk': {'exact': '1.0'}}
        atomic_json(path, spec)
        _, _, _, profiles = inspect(self.config, self.specs)
        self.assertEqual(profiles['java-cli'], ['org.wpilib.java', 'org.wpilib.jdk'])
        self.assertEqual(self.config['profiles']['java-cli'], ['org.wpilib.java'])


if __name__ == '__main__':
    unittest.main()
