import copy
import json
from pathlib import Path
import tarfile
import tempfile
import unittest
import zipfile

from installer_tooling.common import atomic_json, digest
from installer_tooling.extension_packages import (GROUPS, MAC_ROOT_BEFORE, MAC_ROOT_AFTER,
    MAC_SETTINGS, extension_root, import_legacy, normalize, package_inputs, populate, release_definition)
from installer_tooling.payload import entry, inventory


class ExtensionPackageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.inputs = self.root / 'inputs'
        (self.inputs / 'vsCodeExtensions').mkdir(parents=True)
        self.definition = {'artifacts_member': 'artifacts.tar.gz', 'wpilib_year_folder': '2027',
                           'dependency_versions': {'org.wpilib.vscode': '1.151.1', 'org.wpilib.jdk': '25.0.5.1001'},
                           'legacy_files': {}, 'extensions': [], 'packages': []}
        for identity in sorted(set.union(*(value[1] for value in GROUPS.values()))):
            publisher, name = identity.split('.', 1)
            path = 'vsCodeExtensions/' + identity + '.vsix'
            manifest = {'publisher': publisher, 'name': name, 'version': '1.0.0', 'main': './out/extension',
                        'contributes': {'commands': []}}
            with zipfile.ZipFile(self.inputs / path, 'w') as zipped:
                zipped.writestr('extension/package.json', json.dumps(manifest))
                zipped.writestr('extension/LICENSE.txt', identity + ' fixture notice')
                zipped.writestr('extension/out/extension.js', 'function root(t,n){' + MAC_ROOT_BEFORE + '}')
                zipped.writestr('extension/resources/gradle/shared/settings.gradle',
                                "String wpilibYear = '2027'\n" + MAC_SETTINGS)
            self.definition['legacy_files'][path] = entry(self.inputs, path)
            self.definition['extensions'].append({'id': identity, 'version': '1.0.0',
                'installed_version': '1.0.0.installer.3' if identity == 'wpilibsuite.vscode-wpilib' else '1.0.0',
                'archive': path, 'executables': []})
        reviewed = self.root / 'reviewed'
        populate(self.definition, self.inputs, reviewed)
        records = inventory(reviewed)
        for component, (publisher, ids) in GROUPS.items():
            extensions = [item for item in self.definition['extensions'] if item['id'] in ids]
            dependencies = {'org.wpilib.vscode': {'exact': '1.151.1'}}
            if component.endswith('.java'):
                dependencies['org.wpilib.jdk'] = {'exact': '25.0.5.1001'}
            self.definition['packages'].append({'id': component, 'publisher': publisher, 'name': component,
                'version': '1.0.0', 'release_date': '2026-11-30', 'extensions': sorted(ids), 'dependencies': dependencies,
                'files': {name: record for name, record in records.items() if any(
                    name == item['archive'] or name.startswith(extension_root(item) + '/') for item in extensions)},
                'license_sources': [{'path': extension_root(item) + '/LICENSE.txt'} for item in extensions]})
        inner = self.root / 'artifacts.tar.gz'
        with tarfile.open(inner, 'w:gz') as archive:
            for name in self.definition['legacy_files']:
                archive.add(self.inputs / name, arcname=name)
        outer = self.root / 'legacy.tar.gz'
        with tarfile.open(outer, 'w:gz') as archive:
            archive.add(inner, arcname=inner.name)
        self.definition['archive'] = {'url': outer.as_uri(), 'sha256': digest(outer), 'size': outer.stat().st_size}
        self.lock = self.root / 'lock.json'
        self.save()

    def save(self):
        atomic_json(self.lock, {'schema': 1, 'kind': 'wpilib-editor-extensions-lock', 'releases': {
            'v1': {'source': {'fixture': True}, 'targets': {target: self.definition for target in
                   ('linux-x64', 'windows-x64', 'macos-x64', 'macos-arm64')}}}})

    def test_legacy_and_producer_outputs_match_all_targets_and_split_publishers(self):
        for target in ('linux-x64', 'windows-x64', 'macos-x64', 'macos-arm64'):
            producer = normalize(self.lock, 'v1', target, self.inputs, self.root / ('normalized-' + target))
            legacy = import_legacy(self.lock, 'v1', target, self.root / ('legacy-' + target), self.root / 'cache',
                                   archive=self.root / 'legacy.tar.gz', offline=True)
            self.assertEqual(inventory(producer), inventory(legacy))
            specs = package_inputs(self.lock, 'v1', target, producer, self.root / ('packages-' + target), revision=1)
            self.assertEqual(set(specs), {'distribution', 'vscode-wpilib'})
            self.assertEqual(len(json.loads(specs['distribution'].read_text())['packages']), 2)
            self.assertEqual(len(json.loads(specs['vscode-wpilib'].read_text())['packages']), 1)
            extension = next(item for item in self.definition['extensions'] if item['id'] == 'wpilibsuite.vscode-wpilib')
            patched = producer / extension_root(extension)
            self.assertIn(MAC_ROOT_AFTER, (patched / 'out/extension.js').read_text())
            self.assertEqual((patched / 'resources/gradle/shared/settings.gradle').read_text(),
                             "String wpilibYear = '2027'\n" + MAC_SETTINGS)
            manifest = json.loads((patched / 'package.json').read_text())
            self.assertEqual(manifest['version'], '1.0.0.installer.3')
            self.assertEqual(manifest['main'], './installer-integration.js')
            self.assertEqual(manifest['wpilibInstallerIntegration']['revision'], 3)
            self.assertEqual(manifest['contributes']['commands'], [{
                'command': 'wpilibcore.startTool', 'category': 'WPILib',
                'title': 'Start Tool', 'enablement': 'isWorkspaceTrusted',
            }])
            self.assertTrue((patched / 'installer-integration.js').is_file())
            self.assertEqual((producer / extension['archive']).read_bytes(), (self.inputs / extension['archive']).read_bytes())

    def test_changed_vsix_fails_before_promoting_normalized_output(self):
        name = next(iter(self.definition['legacy_files']))
        (self.inputs / name).write_bytes(b'corrupt')
        output = self.root / 'rejected'
        with self.assertRaises(ValueError):
            normalize(self.lock, 'v1', 'linux-x64', self.inputs, output)
        self.assertFalse(output.exists())

    def test_changed_expanded_payload_cannot_be_packaged(self):
        output = normalize(self.lock, 'v1', 'linux-x64', self.inputs, self.root / 'normalized')
        (output / extension_root(self.definition['extensions'][0]) / 'LICENSE.txt').write_text('changed')
        with self.assertRaises(ValueError):
            package_inputs(self.lock, 'v1', 'linux-x64', output, self.root / 'packages', revision=1)
        self.assertFalse((self.root / 'packages').exists())

    def test_incomplete_sets_foreign_ownership_and_dependencies_are_rejected(self):
        original = copy.deepcopy(self.definition)
        for change in ('set', 'publisher', 'dependency', 'ownership'):
            self.definition = copy.deepcopy(original)
            package = self.definition['packages'][0]
            if change == 'set':
                package['extensions'] = []
            elif change == 'publisher':
                package['publisher'] = 'unrelated'
            elif change == 'dependency':
                package['dependencies']['org.wpilib.vscode'] = {'exact': '0.0.1'}
            else:
                package['files']['vscode/bin/code'] = next(iter(package['files'].values()))
            self.save()
            with self.subTest(change=change), self.assertRaises(ValueError):
                release_definition(self.lock, 'v1', 'linux-x64')

    def test_same_version_definition_cannot_change_between_releases(self):
        value = json.loads(self.lock.read_text())
        value['releases']['v2'] = copy.deepcopy(value['releases']['v1'])
        value['releases']['v2']['targets']['linux-x64']['packages'][0]['name'] = 'changed'
        atomic_json(self.lock, value)
        with self.assertRaisesRegex(ValueError, 'Same-version'):
            release_definition(self.lock, 'v1', 'linux-x64')


if __name__ == '__main__':
    unittest.main()
