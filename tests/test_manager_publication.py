import copy
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
import zipfile
from unittest.mock import patch

from installer_tooling.common import canonical, digest, keygen
from installer_tooling.manager_publication import prepare, publish, renew
from installer_tooling.replicated_publication import FrozenPublication, publish_generation
from installer_tooling.tuf_repository import demo_trust, origin_state
from tests.test_ci_publication import MemoryStore


class ManagerPublicationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = {'kind': 'registry-source', 'schema': 1, 'registry_id': 'test', 'season': '2027',
                       'channel': 'beta', 'target': 'linux-x64', 'archive_policy': {'name': 'wpilib-archive-v3', 'lifetime': 'indefinite'}, 'wpilib_year_folder': '2027',
                       'url': 'https://example.org/registry/registry.json',
                       'public_key': keygen(self.root / 'archive.pem'),
                       'tuf': demo_trust(self.root / 'registry', 'registry', 'https://example.org/registry/tuf'),
                       'client_updates': demo_trust(self.root / 'manager', 'manager', 'https://example.org/manager/tuf')}
        self.keys = {name: [self.root / 'manager' / (name + '.pem')] for name in ('targets', 'snapshot', 'timestamp')}
        self.artifact = self.root / 'artifact'; self.assets = self.artifact / 'assets'; self.assets.mkdir(parents=True)
        self.zip = self.artifact / 'manager-application.zip'
        self.executable = b'native fixture application'
        with zipfile.ZipFile(self.zip, 'w') as zipped:
            info = zipfile.ZipInfo('wpilib-manager'); info.external_attr = 0o100755 << 16
            zipped.writestr(info, self.executable)
            zipped.writestr('WPILib-LICENSE.txt', 'BSD license fixture')
        self.revision = 'a' * 40
        self.acceptance = {'status': 'passed', 'target': 'linux-x64', 'application_sha256': hashlib.sha256(self.executable).hexdigest(),
                           'checks': [{'name': 'native-fixture-only', 'passed': True}]}
        self.evidence()

    def evidence(self):
        (self.assets / 'bootstrap.json').write_bytes(canonical(self.source))
        self.bom = {'bomFormat': 'CycloneDX', 'specVersion': '1.6', 'metadata': {'component': {
            'hashes': [{'alg': 'SHA-256', 'content': digest(self.zip)}]}}}
        (self.assets / 'manager-sbom.cdx.json').write_bytes(canonical(self.bom))
        self.provenance = {'_type': 'https://in-toto.io/Statement/v1', 'predicateType': 'https://slsa.dev/provenance/v1',
            'subject': [{'name': self.zip.name, 'digest': {'sha256': digest(self.zip)}},
                        {'name': 'manager-sbom.cdx.json', 'digest': {'sha256': digest(self.assets / 'manager-sbom.cdx.json')}}],
            'predicate': {'buildDefinition': {'buildType': 'urn:wpilib:installer:native-manager-build:v1',
                'externalParameters': {'target': self.source['target'], 'source': {
                    'revision': self.revision, 'modified': False, 'tracked_tree_sha256': 'b' * 64}},
                'resolvedDependencies': [{'name': 'bootstrap.json', 'digest': {'sha256': digest(self.assets / 'bootstrap.json')}}]}}}
        (self.assets / 'manager-provenance.json').write_bytes(canonical(self.provenance))

    def prepare(self, **kwargs):
        return prepare(self.source, self.artifact, self.acceptance,
                       sequence=kwargs.get('sequence', 1), version=kwargs.get('version', '1.0.0'), revision=self.revision)

    def test_wpilib_manager_release_identity(self):
        version = '2027.1-1.0-beta'
        release, _ = self.prepare(version=version)
        self.assertEqual(release['version'], version)
        for bad in ('v' + version, '2027.1-1-beta', version + '/test', '1.2-3.4', None):
            with self.subTest(version=bad), self.assertRaisesRegex(ValueError, 'version'):
                self.prepare(version=bad)

    def source_inputs(self):
        snapshot = self.assets / 'manager-source.tar'
        snapshot.write_bytes(b'captured source fixture')
        self.provenance['subject'].append({'name': snapshot.name, 'digest': {'sha256': digest(snapshot)}})
        (self.assets / 'manager-provenance.json').write_bytes(canonical(self.provenance))
        contents = {'manager/source.tar': snapshot.read_bytes(),
                    'evidence/manager-provenance.json': (self.assets / 'manager-provenance.json').read_bytes(),
                    'evidence/manager-sbom.cdx.json': (self.assets / 'manager-sbom.cdx.json').read_bytes(),
                    'upstream/source.tar.xz': b'upstream source fixture'}
        manifest = {'schema': 1, 'target': self.source['target'], 'complete': False,
                    'manager_source': self.provenance['predicate']['buildDefinition']['externalParameters']['source'],
                    'application_sha256': digest(self.zip),
                    'files': {name: {'sha256': hashlib.sha256(data).hexdigest(), 'size': len(data)}
                              for name, data in contents.items()}}
        inputs = self.assets / 'manager-sources.zip'
        with zipfile.ZipFile(inputs, 'w') as archive:
            for name, data in contents.items():
                archive.writestr(name, data)
            archive.writestr('manifest.json', canonical(manifest))
        return contents, manifest

    def test_source_artifacts_are_authenticated_and_replicated_with_the_application(self):
        self.source_inputs()
        stores = [MemoryStore(), MemoryStore()]
        generation = self.root / 'source-publication'
        frozen = FrozenPublication(generation, *stores, ['primary', 'backup'])
        frozen.seal(publish(self.source, frozen, self.keys, self.artifact, self.acceptance,
                            sequence=1, version='1.0.0', revision=self.revision, initialize=True))
        publish_generation(generation, stores, ['primary', 'backup'])
        release = origin_state(stores[0], self.source['client_updates'])[3]
        for name, filename in (('manager_source', 'manager-source.tar'), ('source_inputs', 'manager-sources.zip')):
            record = release['artifacts'][name]
            self.assertEqual(stores[0].get(record['path']).data, (self.assets / filename).read_bytes())
            self.assertEqual(record['sha256'], digest(self.assets / filename))
        self.assertEqual(stores[0].objects, stores[1].objects)
        renew(self.source, stores[0], self.keys)
        self.assertEqual(origin_state(stores[0], self.source['client_updates'])[3], release)

    def test_source_input_substitution_missing_members_and_tamper_are_rejected(self):
        contents, manifest = self.source_inputs()
        inputs = self.assets / 'manager-sources.zip'
        for change in ('application', 'bytes', 'extra'):
            with self.subTest(change=change):
                candidate, data = copy.deepcopy(manifest), dict(contents)
                if change == 'application': candidate['application_sha256'] = '0' * 64
                if change == 'bytes': data['upstream/source.tar.xz'] = b'changed'
                if change == 'extra': data['unrecorded'] = b'extra'
                with zipfile.ZipFile(inputs, 'w') as archive:
                    for name, value in data.items(): archive.writestr(name, value)
                    archive.writestr('manifest.json', canonical(candidate))
                with self.assertRaises(ValueError): self.prepare()
        inputs.unlink()
        (self.assets / 'manager-source.tar').write_bytes(b'changed source')
        with self.assertRaisesRegex(ValueError, 'source archive differs'):
            self.prepare()

    def test_exact_bytes_are_replicated_before_signed_discovery(self):
        stores = [MemoryStore(), MemoryStore()]
        generation = self.root / 'generation'
        frozen = FrozenPublication(generation, *stores, ['primary', 'backup'])
        result = publish(self.source, frozen, self.keys, self.artifact, self.acceptance,
                         sequence=1, version='1.0.0', revision=self.revision, initialize=True)
        frozen.seal(result)
        self.assertFalse(any(store.writes for store in stores))
        publish_generation(generation, stores, ['primary', 'backup'])
        self.assertEqual(stores[0].objects, stores[1].objects)
        release = origin_state(stores[0], self.source['client_updates'])[3]
        self.assertEqual(release['entrypoint']['sha256'], self.acceptance['application_sha256'])
        self.assertEqual(stores[0].get(release['artifacts']['application']['path']).data, self.zip.read_bytes())
        self.assertEqual(stores[0].writes[-1], 'tuf/metadata/timestamp.json')
        for sequence, version in [(1, '2.0.0'), (2, '1.0.0')]:
            before = list(stores[0].writes)
            with self.assertRaises(ValueError):
                publish(self.source, stores[0], self.keys, self.artifact, self.acceptance,
                        sequence=sequence, version=version, revision=self.revision)
            self.assertEqual(stores[0].writes, before)

    def test_large_manager_renewal_never_uses_bounded_metadata_reader(self):
        self.executable = b'x' * (9 * 1024 * 1024)
        with zipfile.ZipFile(self.zip, 'w') as zipped:
            info = zipfile.ZipInfo('wpilib-manager'); info.external_attr = 0o100755 << 16
            zipped.writestr(info, self.executable)
            zipped.writestr('WPILib-LICENSE.txt', 'BSD license fixture')
        self.acceptance['application_sha256'] = hashlib.sha256(self.executable).hexdigest()
        self.evidence()
        stores = [MemoryStore(), MemoryStore()]
        generation = self.root / 'initial'
        frozen = FrozenPublication(generation, *stores, ['primary', 'backup'])
        result = publish(self.source, frozen, self.keys, self.artifact, self.acceptance,
                         sequence=1, version='1.0.0', revision=self.revision, initialize=True)
        frozen.seal(result)
        publish_generation(generation, stores, ['primary', 'backup'])
        original = origin_state(stores[0], self.source['client_updates'])[3]
        for store in stores:
            read = store.get
            def bounded(name, read=read):
                value = read(name)
                if value is not None and len(value.data) > 8 * 1024 * 1024:
                    raise ValueError('Origin metadata exceeds 8 MiB')
                return value
            store.get = bounded
        renewal = self.root / 'renewal'
        frozen = FrozenPublication(renewal, *stores, ['primary', 'backup'])
        frozen.seal(renew(self.source, frozen, self.keys))
        publish_generation(renewal, stores, ['primary', 'backup'])
        self.assertEqual(origin_state(stores[0], self.source['client_updates'])[3], original)
        self.assertEqual(stores[0].objects, stores[1].objects)
        # Renewal must also recheck large artifacts after preparation, before
        # committing any refreshed discovery metadata.
        retry = self.root / 'interrupted-renewal'
        frozen = FrozenPublication(retry, *stores, ['primary', 'backup'])
        frozen.seal(renew(self.source, frozen, self.keys))
        path = original['artifacts']['application']['path']
        stores[1].seed(path, b'changed during preparation')
        previous = [dict(store.objects) for store in stores]
        with self.assertRaisesRegex(ValueError, 'Origin artifact changed'):
            publish_generation(retry, stores, ['primary', 'backup'])
        self.assertEqual([store.objects for store in stores], previous)

    def test_directory_artifact_identity_matches_the_published_bytes(self):
        from installer_tooling.tuf_repository import DirectoryStore
        store = DirectoryStore(self.root / 'local-store')
        store.publish_immutable({'releases/manager.zip': self.zip})
        self.assertEqual(store.artifact_info('releases/manager.zip'),
                         {'size': self.zip.stat().st_size, 'sha256': digest(self.zip)})
        self.assertIsNone(store.artifact_info('missing.zip'))

    def test_ci_entry_point_freezes_and_replicates_with_manager_role_keys(self):
        from installer_tooling.ci_publication import main
        self.source['transport_mirrors'] = [{'primary': 'https://example.org/manager/', 'backup': 'https://backup.example.org/manager/'}]
        self.evidence()
        (self.root / 'source.json').write_bytes(canonical(self.source))
        (self.artifact / 'acceptance.json').write_bytes(canonical(self.acceptance))
        config = {'source': 'source.json', 'release': {'sequence': 1, 'version': '1.0.0'},
            'storage': {'type': 's3', 'bucket': 'test', 'prefix': 'manager', 'public_url': 'https://example.org/manager'},
            'replica_storage': {'type': 'artifactory', 'api_url': 'https://backup.example.org/artifactory',
                'release_repository': 'test', 'staging_repository': 'staging', 'prefix': 'manager',
                'public_url': 'https://backup.example.org/manager', 'writer_repository': 'owner/repo'}}
        (self.root / 'publication.json').write_bytes(canonical(config))
        stores = [MemoryStore(), MemoryStore()]
        arguments = ['publication', 'manager', '--root', str(self.root), '--config', 'publication.json',
                     '--artifact', str(self.artifact), '--acceptance', str(self.artifact / 'acceptance.json'),
                     '--generation', str(self.root / 'generation'), '--output', str(self.root / 'result.json'),
                     '--source-revision', self.revision, '--initialize']
        secrets = {'TUF_' + role.upper() + '_KEY': paths[0].read_text() for role, paths in self.keys.items()}
        with patch('sys.argv', arguments), patch.dict(os.environ, secrets), \
                patch('installer_tooling.ci_publication.storage_from_config', side_effect=stores), \
                patch('installer_tooling.replicated_publication.verify_public_generation') as public_check:
            main()
        self.assertEqual(json.loads((self.root / 'result.json').read_bytes())['sequence'], 1)
        self.assertEqual(stores[0].objects, stores[1].objects)
        self.assertEqual(public_check.call_count, 2)
        immutable, discovery = [call.args[1] for call in public_check.call_args_list]
        self.assertIn('tuf/metadata/1.root.json', immutable)
        self.assertNotIn('tuf/metadata/timestamp.json', immutable)
        self.assertEqual(set(discovery), {'tuf/metadata/timestamp.json'})
        config['release']['source_revision'] = 'b' * 40
        (self.root / 'publication.json').write_bytes(canonical(config))
        with patch('sys.argv', arguments), patch.dict(os.environ, secrets), \
                patch('installer_tooling.ci_publication.storage_from_config', side_effect=[MemoryStore(), MemoryStore()]), \
                self.assertRaisesRegex(ValueError, 'trusted build caller'):
            main()
        self.source['allow_loopback_http'] = True
        (self.root / 'source.json').write_bytes(canonical(self.source))
        with patch('sys.argv', arguments), \
                patch('installer_tooling.ci_publication.storage_from_config', side_effect=[MemoryStore(), MemoryStore()]), \
                self.assertRaisesRegex(ValueError, 'no loopback exception'):
            main()

    def test_renewal_keeps_release_identity_and_refuses_missing_payload(self):
        store = MemoryStore()
        publish(self.source, store, self.keys, self.artifact, self.acceptance,
                sequence=1, version='1.0.0', revision=self.revision, initialize=True)
        before = origin_state(store, self.source['client_updates'])[3]
        renew(self.source, store, self.keys)
        self.assertEqual(origin_state(store, self.source['client_updates'])[3], before)
        del store.objects[before['artifacts']['application']['path']]
        writes = list(store.writes)
        with self.assertRaisesRegex(ValueError, 'every exact'):
            renew(self.source, store, self.keys)
        self.assertEqual(writes, store.writes)

    def test_changed_archive_or_unsigned_acceptance_cannot_publish(self):
        for field, value in [('status', 'failed'), ('status', 'diagnostic'), ('status', 'diagnostic-failed'), ('target', 'windows-x64'), ('application_sha256', '0' * 64), ('checks', [])]:
            old = copy.deepcopy(self.acceptance)
            self.acceptance[field] = value
            with self.assertRaises(ValueError): self.prepare()
            self.acceptance = old
        with self.zip.open('ab') as stream: stream.write(b'changed trailing bytes')
        with self.assertRaisesRegex(ValueError, 'provenance'): self.prepare()

    def test_independent_trust_and_clean_source_are_required(self):
        self.source['client_updates'] = copy.deepcopy(self.source['tuf'])
        with self.assertRaisesRegex(ValueError, 'independent'): self.prepare()
        self.source['client_updates'] = demo_trust(self.root / 'other-manager', 'other-manager', 'https://example.org/manager/tuf')
        self.evidence()
        self.provenance['predicate']['buildDefinition']['externalParameters']['source']['modified'] = True
        (self.assets / 'manager-provenance.json').write_bytes(canonical(self.provenance))
        with self.assertRaisesRegex(ValueError, 'provenance'): self.prepare()

    def test_ambiguous_provenance_subjects_are_rejected(self):
        self.provenance['subject'].append(copy.deepcopy(self.provenance['subject'][0]))
        (self.assets / 'manager-provenance.json').write_bytes(canonical(self.provenance))
        with self.assertRaisesRegex(ValueError, 'provenance'): self.prepare()

    def test_archive_paths_links_and_executable_modes_are_rejected(self):
        for name, mode in [('../outside', 0o100755), ('wpilib-manager', 0o120755), ('wpilib-manager', 0o100644)]:
            with zipfile.ZipFile(self.zip, 'w') as zipped:
                info = zipfile.ZipInfo(name); info.external_attr = mode << 16
                zipped.writestr(info, self.executable)
                zipped.writestr('WPILib-LICENSE.txt', 'BSD')
            self.evidence()
            with self.assertRaises(ValueError): self.prepare()

    def test_mac_adhoc_cannot_be_a_production_release(self):
        self.source['target'] = 'macos-arm64'; self.acceptance['target'] = 'macos-arm64'
        with zipfile.ZipFile(self.zip, 'w') as zipped:
            info = zipfile.ZipInfo('WPILib Manager.app/Contents/MacOS/wpilib-manager'); info.external_attr = 0o100755 << 16
            zipped.writestr(info, self.executable); zipped.writestr('WPILib-LICENSE.txt', 'BSD')
        self.evidence()
        (self.assets / 'macos-signing.json').write_bytes(canonical({'mode': 'adhoc-acceptance', 'stages': []}))
        with self.assertRaisesRegex(ValueError, 'Developer ID'): self.prepare()


if __name__ == '__main__': unittest.main()
