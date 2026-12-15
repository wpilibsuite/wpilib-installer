import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
import zipfile

from tools.client_provenance import source_identity
from tools.collect_debian_sources import digest, verify
from tools.prepare_manager_sources import prepare
from tools.manager_source_archive import capture, verify as verify_source_archive


class ManagerSourcesTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.repo = self.root / 'repo'; self.repo.mkdir()
        self.cache = self.root / 'cache'; self.cache.mkdir()
        self.ubuntu = self.root / 'ubuntu'; self.ubuntu.mkdir()
        self.args = {name: self.root / (name + '.json') for name in ('provenance', 'sbom', 'recipes')}
        self.args.update({name: self.root / (name + '.zip') for name in ('application', 'private', 'runtime', 'output')})
        self.args.update(repo=self.repo, source_cache=self.cache, ubuntu_sources=self.ubuntu)
        self.args['application'].write_bytes(b'built application')
        ifw_source = self.upstream('ifw.tar.xz', b'ifw source')
        qt_source = self.upstream('qt.tar.xz', b'qt source')
        self.lock = {'commit': 'a' * 40, 'source_archive': ifw_source,
                     'qt': {'version': '6.9.3', 'source_archive': qt_source}}
        lock_path = self.repo / 'client/vendor/ifw-notices/source-lock.json'
        lock_path.parent.mkdir(parents=True)
        self.write(lock_path, self.lock)
        (self.repo / 'README.md').write_text('committed manager source\n')
        subprocess.run(['git', 'init', '-q', str(self.repo)], check=True)
        subprocess.run(['git', '-C', str(self.repo), 'add', '.'], check=True)
        subprocess.run(['git', '-C', str(self.repo), '-c', 'user.name=Source Test',
                        '-c', 'user.email=source@example.invalid', '-c', 'commit.gpgsign=false',
                        'commit', '-qm', 'source fixture'], check=True)
        self.source = source_identity(self.repo)
        recipes = []
        for component, revision in (('ifw', self.lock['commit']), ('qt', '6.9.3')):
            name = component + '-recipes.tar.gz'
            recipes.append(dict(self.upstream(name, (component + ' recipes').encode()),
                                file=name, component=component, revision=revision))
        self.write(self.args['recipes'], {'schema': 1, 'sources': recipes})
        components, inputs = [], []
        for kind, name, file in (('private', 'OpenSSL-source-packages.json', 'libssl.so.3'),
                                 ('runtime', 'source-packages.json', 'lib/libexample.so.1')):
            hashed = hashlib.sha256(file.encode()).hexdigest()
            inventory = {'schema': 1, 'distribution': 'Ubuntu 22.04', 'files': {
                file: {'sha256': hashed, 'source_package': 'example', 'source_version': '1.2-3'}}}
            data = json.dumps(inventory).encode()
            inputs.append({'name': name, 'sha256': hashlib.sha256(data).hexdigest()})
            with zipfile.ZipFile(self.args[kind], 'w') as archive:
                archive.writestr(name, data)
                components.extend([self.component(kind + ':' + name, hashlib.sha256(data).hexdigest()),
                                   self.component(kind + ':' + file, hashed)])
                if kind == 'private':
                    ifw = json.dumps(dict(self.lock, reported_qt_version='6.9.3')).encode()
                    archive.writestr('ifw-notices/inventory.json', ifw)
                    components.append(self.component('private:ifw-notices/inventory.json', hashlib.sha256(ifw).hexdigest()))
        self.write(self.args['sbom'], {'components': components})
        self.provenance = {'subject': [
            {'name': self.args[name].name, 'digest': {'sha256': digest(self.args[name])}}
            for name in ('application', 'sbom')], 'predicate': {'buildDefinition': {
                'externalParameters': {'target': 'linux-x64', 'source': self.source}}}}
        self.write(self.args['provenance'], self.provenance)
        directory = self.ubuntu / 'example'; directory.mkdir()
        original = directory / 'example.orig.tar.gz'; original.write_bytes(b'original source')
        descriptor = directory / 'example.dsc'
        descriptor.write_text('Source: example\nVersion: 1.2-3\nChecksums-Sha256:\n '
                              + digest(original) + ' 15 example.orig.tar.gz\n')
        self.write(self.ubuntu / 'manifest.json', {'schema': 1, 'ubuntu_sources_verified': True,
                   'inputs': inputs, 'sources': [{'source_package': 'example', 'source_version': '1.2-3',
                      'directory': 'example', 'files': verify(directory, 'example', '1.2-3')}]})

    def upstream(self, name, data):
        path = self.cache / name; path.write_bytes(data)
        return {'url': 'https://source.example.invalid/' + name, 'sha256': digest(path)}

    @staticmethod
    def write(path, value):
        path.write_text(json.dumps(value), encoding='utf-8')

    @staticmethod
    def component(name, hashed):
        return {'type': 'file', 'bom-ref': name, 'hashes': [{'alg': 'SHA-256', 'content': hashed}]}

    def test_verified_inputs_and_committed_source_are_preserved(self):
        # Assembly can run after later work: the built revision, not the working
        # checkout or its untracked files, supplies the manager sources.
        (self.repo / 'README.md').write_text('later changes')
        (self.repo / 'untracked-secret').write_text('must never be included')
        manifest = prepare(**self.args)
        self.assertFalse(manifest['complete'])
        self.assertEqual(manifest['manager_source'], self.source)
        with zipfile.ZipFile(self.args['output']) as archive:
            for name, record in manifest['files'].items():
                data = archive.read(name)
                self.assertEqual(hashlib.sha256(data).hexdigest(), record['sha256'])
                self.assertEqual(len(data), record['size'])
            self.assertNotIn(b'must never be included', archive.read('manager/source.tar'))
            self.assertIn(b'committed manager source', archive.read('manager/source.tar'))
        with self.assertRaisesRegex(ValueError, 'already exists'):
            prepare(**self.args)

    def test_changed_source_bytes_never_publish_a_partial_archive(self):
        (self.cache / 'qt.tar.xz').write_bytes(b'changed source')
        with self.assertRaisesRegex(ValueError, 'checksum or size'):
            prepare(**self.args)
        self.assertFalse(self.args['output'].exists())

    def test_different_application_and_tree_are_rejected(self):
        self.args['application'].write_bytes(b'different manager')
        with self.assertRaisesRegex(ValueError, 'build provenance'):
            prepare(**self.args)
        self.args['application'].write_bytes(b'built application')
        self.provenance['predicate']['buildDefinition']['externalParameters']['source']['tracked_tree_sha256'] = '0' * 64
        self.write(self.args['provenance'], self.provenance)
        with self.assertRaisesRegex(ValueError, 'source tree'):
            prepare(**self.args)
        self.assertFalse(self.args['output'].exists())

    def test_wrong_ubuntu_version_and_parent_paths_are_rejected(self):
        path = self.ubuntu / 'manifest.json'
        manifest = json.loads(path.read_bytes())
        manifest['sources'][0]['source_version'] = '1.2-4'
        self.write(path, manifest)
        with self.assertRaisesRegex(ValueError, 'shipped inventory'):
            prepare(**self.args)
        manifest['sources'][0]['source_version'] = '1.2-3'
        manifest['sources'][0]['directory'] = '../outside'
        self.write(path, manifest)
        with self.assertRaisesRegex(ValueError, 'Unsafe source filename'):
            prepare(**self.args)
        self.assertFalse(self.args['output'].exists())

    def test_substituted_private_inventory_is_rejected(self):
        with zipfile.ZipFile(self.args['private'], 'w') as archive:
            archive.writestr('OpenSSL-source-packages.json', '{}')
        with self.assertRaisesRegex(ValueError, 'differs from the built manager'):
            prepare(**self.args)

    def test_exact_checkout_capture_preserves_crlf_and_binds_assembly(self):
        (self.repo / '.gitattributes').write_text('*.md text eol=crlf\n')
        subprocess.run(['git', '-C', str(self.repo), 'add', '.gitattributes'], check=True)
        subprocess.run(['git', '-C', str(self.repo), '-c', 'user.name=Source Test',
                        '-c', 'user.email=source@example.invalid', '-c', 'commit.gpgsign=false',
                        'commit', '-qm', 'source line endings'], check=True)
        (self.repo / 'README.md').write_bytes(b'committed manager source\r\n')
        subprocess.run(['git', '-C', str(self.repo), 'add', 'README.md'], check=True)
        subprocess.run(['git', '-C', str(self.repo), '-c', 'user.name=Source Test',
                        '-c', 'user.email=source@example.invalid', '-c', 'commit.gpgsign=false',
                        'commit', '--allow-empty', '-qm', 'normalized source index'], check=True)
        identity = source_identity(self.repo)
        self.assertFalse(identity['modified'])
        archive = self.root / 'manager-source.tar'
        capture(self.repo, archive, identity)
        verify_source_archive(archive, identity['tracked_tree_sha256'])
        self.provenance['predicate']['buildDefinition']['externalParameters']['source'] = identity
        self.provenance['subject'].append({'name': archive.name, 'digest': {'sha256': digest(archive)}})
        self.write(self.args['provenance'], self.provenance)
        result = prepare(**self.args, manager_source=archive)
        self.assertEqual(result['manager_source'], identity)
        self.args['output'] = self.root / 'other-output.zip'
        archive.write_bytes(b'substituted source archive')
        with self.assertRaisesRegex(ValueError, 'source archive differs from build provenance'):
            prepare(**self.args, manager_source=archive)
        self.assertFalse(self.args['output'].exists())

    def test_changed_checkout_cannot_replace_captured_source(self):
        archive = self.root / 'manager-source.tar'
        capture(self.repo, archive, self.source)
        before = archive.read_bytes()
        (self.repo / 'README.md').write_text('different source')
        with self.assertRaisesRegex(ValueError, 'unchanged clean build tree'):
            capture(self.repo, archive, self.source)
        self.assertEqual(archive.read_bytes(), before)

    def bind_platform(self, target, worker, native):
        self.write(self.repo / 'client/vendor/ifw-notices/source-lock.json', self.lock)
        subprocess.run(['git', '-C', str(self.repo), 'add', '.'], check=True)
        subprocess.run(['git', '-C', str(self.repo), '-c', 'user.name=Source Test',
                        '-c', 'user.email=source@example.invalid', '-c', 'commit.gpgsign=false',
                        'commit', '--allow-empty', '-qm', target], check=True)
        ifw = json.dumps(dict(worker, qt=self.lock['qt'], reported_qt_version='6.9.3',
                              native_dependencies=native)).encode()
        with zipfile.ZipFile(self.args['private']) as archive:
            contents = {name: archive.read(name) for name in archive.namelist()}
        contents['ifw-notices/inventory.json'] = ifw
        if target.startswith('macos-'):
            contents.pop('ifw-notices/inventory.json')
            contents['WPILib Client.app/Contents/Resources/ifw-notices/inventory.json'] = ifw
        with zipfile.ZipFile(self.args['private'], 'w') as archive:
            for name, data in contents.items():
                archive.writestr(name, data)
        bom = json.loads(self.args['sbom'].read_bytes())
        for component in bom['components']:
            if component['bom-ref'].endswith(':ifw-notices/inventory.json') or component['bom-ref'].endswith('/ifw-notices/inventory.json'):
                component['hashes'][0]['content'] = hashlib.sha256(ifw).hexdigest()
                if target.startswith('macos-'):
                    component['bom-ref'] = 'private:WPILib Client.app/Contents/Resources/ifw-notices/inventory.json'
        self.write(self.args['sbom'], bom)
        self.provenance['subject'][1]['digest']['sha256'] = digest(self.args['sbom'])
        self.provenance['predicate']['buildDefinition']['externalParameters'] = {
            'target': target, 'source': source_identity(self.repo)}
        self.write(self.args['provenance'], self.provenance)
        self.args.update(runtime=None, ubuntu_sources=None, output=self.root / (target + '.zip'))

    def test_windows_sources_include_each_reviewed_compression_input(self):
        native = [{'name': name, 'version': '1', 'source_archive': self.upstream(name + '.tar.gz', name.encode())}
                  for name in ('zlib', 'xz', 'bzip2')]
        self.lock['native_dependencies'] = {'Windows': native}
        self.bind_platform('windows-x64', self.lock, native)
        result = prepare(**self.args)
        self.assertEqual(result['target'], 'windows-x64')
        for entry in native:
            self.assertIn('upstream/' + entry['name'] + '.tar.gz', result['files'])
        self.assertNotIn('ubuntu/manifest.json', result['files'])

    def test_mac_source_and_separate_build_recipes_are_bound(self):
        source = self.upstream('mac-ifw.tar.gz', b'mac source')
        coin = self.upstream('mac-ifw-coin.tar.gz', b'universal build recipes')
        worker = {'commit': 'd' * 40, 'source_archive': source}
        self.lock['platform_sources'] = {'Darwin': worker}
        recipes = json.loads(self.args['recipes'].read_bytes())
        recipes['sources'].append(dict(source, component='ifw', revision=worker['commit'], file='mac-ifw.tar.gz'))
        recipes['sources'].append(dict(coin, component='ifw', revision=worker['commit'], file='mac-ifw-coin.tar.gz'))
        self.write(self.args['recipes'], recipes)
        for target in ('macos-x64', 'macos-arm64'):
            with self.subTest(target=target):
                self.bind_platform(target, worker, [])
                result = prepare(**self.args)
                self.assertEqual(result['target'], target)
                self.assertIn('upstream/mac-ifw.tar.gz', result['files'])
                self.assertEqual(result['files']['upstream/mac-ifw-coin.tar.gz']['sha256'], coin['sha256'])
                self.assertNotIn('upstream/ifw.tar.xz', result['files'])

    def test_windows_sources_without_compression_mapping_are_rejected(self):
        self.bind_platform('windows-x64', self.lock, [])
        with self.assertRaisesRegex(ValueError, 'compression source mappings'):
            prepare(**self.args)
        self.assertFalse(self.args['output'].exists())
