import json
import hashlib
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from installer_tooling.common import atomic_json
from installer_tooling.root_signing import RootSigner
from installer_tooling.production_setup import create_trust, configure
from installer_tooling.production_release import (
    plan,
    prepare_fixture,
    validate_resume_run,
)
from tools.ci_package_plan import select
from tools.ci_release_plan import select as release_selection
from tests.test_yubikey_roots import FakeAge, identity

REPO = Path(__file__).resolve().parents[1]


class ProductionSetupTests(unittest.TestCase):
    def test_public_configuration_separates_authorities_and_matches_all_targets(self):
        with tempfile.TemporaryDirectory() as temporary:
            work = Path(temporary)
            output = work / 'provisioned'
            device = identity(work, 'ROOT')
            age = FakeAge()
            with patch('installer_tooling.key_storage.subprocess.run', age):
                trust = create_trust(REPO, 'packaging/release.json', output, yubikey_identity=device)
            roots = list((output / 'private').glob('*/root.pem.age'))
            self.assertEqual(len(roots), 11)
            self.assertEqual(age.decryptions, [(output / 'private/registry-authority/root.pem.age').read_bytes()])
            self.assertEqual({p.read_bytes() for p in roots}, set(age.keys))
            self.assertFalse(list(output.rglob('root.pem')))
            self.assertFalse(list(trust.rglob('*.age')))
            # Independently reopen each file to check it matches the in-memory
            # signer used for its authority, including the ten not test-decrypted.
            source = json.loads((trust / 'deployment/registries/linux-x64.json').read_text())
            registry = json.loads((trust / 'deployment/approved-registries/linux-x64.json').read_text())
            authorities = {
                'registry-authority': source['tuf'],
                'client-release': source['client_updates'],
                **{'publisher-' + p: repo['tuf'] for p, repo in registry['repositories'].items()},
            }
            with patch('installer_tooling.key_storage.subprocess.run', age):
                for path in roots:
                    key = RootSigner(path, yubikey_identities=[device]).public_key
                    metadata = authorities[path.parent.name]['root']['signed']
                    self.assertEqual(metadata['roles']['root']['keyids'], [key.keyid])
            public = configure(
                REPO,
                'packaging/release.json',
                trust,
                work / 'configured',
                r2_endpoint='https://account.r2.cloudflarestorage.com',
                staging_repository='installer-staging',
                bundle_version='2027.1.1',
            )
            secrets = json.loads((output / 'private/secrets.json').read_text())
            self.assertEqual(
                len(secrets), 44
            )  # 9 publishers x 4, registry x 4, manager x 3, bundle x 1.
            self.assertFalse(any(row['name'].endswith('ROOT_KEY') for row in secrets))
            self.assertFalse(list(public.rglob('*.pem')))
            for item in secrets:
                self.assertTrue((output / item['file']).is_file())
                self.assertTrue((output / item['file']).read_bytes().startswith(b'-----BEGIN PRIVATE KEY-----'))
                if os.name != 'nt':
                    self.assertEqual(
                        (output / item['file']).stat().st_mode & 0o777, 0o600
                    )
            # Validate public configuration in a checkout without changing tracked files.
            shutil.copytree(REPO / 'packaging', public / 'packaging')
            shutil.copyfile(REPO / 'LICENSE.md', public / 'LICENSE.md')
            approved = plan(
                public, 'deployment/production-release.json', 'packaging/release.json'
            )
            production = json.loads((public / 'deployment/production-release.json').read_text())
            self.assertEqual(production['version'], '2027.1-1.0-beta')
            self.assertEqual(len(approved['matrix']['include']), 4)
            sources = [
                json.loads((public / row['source']).read_text())
                for row in approved['matrix']['include']
            ]
            self.assertTrue(all(source['channel'] == 'beta' for source in sources))
            for source in sources:
                self.assertFalse(
                    set(source['tuf']['root']['signed']['keys'])
                    & set(source['client_updates']['root']['signed']['keys'])
                )
            with self.assertRaises(FileExistsError):
                create_trust(REPO, 'packaging/release.json', output)
            row = approved['matrix']['include'][0]
            path = public / row['manager_config']
            config = json.loads(path.read_text())
            config['replica_storage']['public_url'] = config['replica_storage'][
                'public_url'
            ].replace('/beta/', '/stable/')
            atomic_json(path, config)
            with self.assertRaisesRegex(ValueError, 'destinations'):
                plan(
                    public,
                    'deployment/production-release.json',
                    'packaging/release.json',
                )

    def test_invalid_storage_does_not_create_output(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / 'invalid'
            with self.assertRaisesRegex(ValueError, 'distinct'):
                configure(
                    REPO,
                    'packaging/release.json',
                    Path(temporary) / 'unused-public-trust',
                    output,
                    r2_endpoint='https://account.r2.cloudflarestorage.com',
                    staging_repository='installer',
                    bundle_version='2027.1.1',
                )
            self.assertFalse(output.exists())

    def test_storage_changes_need_only_public_files_and_preserve_trust_bytes(self):
        with tempfile.TemporaryDirectory() as temporary:
            work = Path(temporary)
            trust = create_trust(REPO, 'packaging/release.json', work / 'trust')
            original = {
                p.relative_to(trust): p.read_bytes() for p in trust.rglob('*.json')
            }
            self.assertEqual(len(original), 8)
            self.assertFalse(
                any('endpoint_url' in json.loads(value) for value in original.values())
            )
            shutil.rmtree(work / 'trust/private')
            (trust / 'unrelated.pem').write_text('This must never be copied')
            with patch(
                'installer_tooling.production_setup.keygen',
                side_effect=AssertionError('No new keys'),
            ):
                for account in ('first', 'second'):
                    output = configure(
                        REPO,
                        'packaging/release.json',
                        trust,
                        work / account,
                        r2_endpoint=f'https://{account}.r2.cloudflarestorage.com',
                        staging_repository='installer-staging',
                        bundle_version='2027.1.1',
                    )
                    for relative, value in original.items():
                        self.assertEqual((output / relative).read_bytes(), value)
                    self.assertFalse(list(output.rglob('*.pem')))
                    config = json.loads(
                        (
                            output / 'deployment/manager-publications/linux-x64.json'
                        ).read_text()
                    )
                    self.assertEqual(
                        config['storage']['endpoint_url'],
                        f'https://{account}.r2.cloudflarestorage.com',
                    )
                with self.assertRaises(FileExistsError):
                    configure(
                        REPO,
                        'packaging/release.json',
                        trust,
                        work / 'first',
                        r2_endpoint='https://first.r2.cloudflarestorage.com',
                        staging_repository='installer-staging',
                        bundle_version='2027.1.1',
                    )
            self.assertEqual(
                {p.relative_to(trust): p.read_bytes() for p in trust.rglob('*.json')},
                original,
            )

    def test_mismatched_public_scope_is_rejected_without_output(self):
        with tempfile.TemporaryDirectory() as temporary:
            work = Path(temporary)
            trust = create_trust(REPO, 'packaging/release.json', work / 'trust')
            path = trust / 'deployment/registries/linux-x64.json'
            source = json.loads(path.read_text())
            source['channel'] = 'stable'
            atomic_json(path, source)
            with self.assertRaisesRegex(ValueError, 'Public trust differs'):
                configure(
                    REPO,
                    'packaging/release.json',
                    trust,
                    work / 'configuration',
                    r2_endpoint='https://account.r2.cloudflarestorage.com',
                    staging_repository='installer-staging',
                    bundle_version='2027.1.1',
                )
            self.assertFalse((work / 'configuration').exists())


class PackageSelectionTests(unittest.TestCase):
    def test_path_ownership_and_explicit_selection(self):
        ownership = json.loads((REPO / '.github/package-checks.json').read_text())
        self.assertFalse(any(select(ownership, ['README.md']).values()))
        for shared in ('.github/workflows/package-macos.yml', 'tools/ci_package_media.py',
                       'tools/ci_release_media.py', 'tests/test_package_crossbuild.py'):
            self.assertTrue(all(select(ownership, [shared]).values()))
        self.assertFalse(select(ownership, ['client/app/Program.cs'])['sdk'])
        self.assertTrue(select(ownership, ['client/core/Request.cs'])['sdk'])
        self.assertTrue(select(ownership, ['tools/check_editor_client.py'])['editor'])
        self.assertTrue(select(ownership, ['tooling/installer_tooling/assets/robotpy/robotpy_project.py'])['robotpy'])
        self.assertTrue(select(ownership, ['packaging/release-robotpy.json'])['robotpy'])
        for path in ('tools/check_maven_resolution.py', 'tools/check_maven_plugins.py',
                     'tests/test_package_licenses.py'):
            self.assertEqual(select(ownership, [path]),
                             {'sdk': True, 'editor': False, 'dashboards': False, 'robotpy': False})
        self.assertTrue(
            all(select(ownership, ['.github/package-checks.json']).values())
        )
        self.assertEqual(
            select(ownership, [], 'editor'),
            {'sdk': False, 'editor': True, 'dashboards': False, 'robotpy': False},
        )
        with self.assertRaises(ValueError):
            select(ownership, [], 'unknown')

    def test_native_release_selection_does_not_publish_partial_runs(self):
        with patch(
            'tools.ci_release_plan.matrix',
            return_value={
                'build': {
                    'include': [
                        {'target': 'linux-x64', 'runner': 'ubuntu-24.04'},
                        {'target': 'macos-arm64', 'runner': 'macos-15'},
                    ]
                },
                'debugger': True,
            },
        ):
            selected = release_selection('manifest', 'macos-15')
            self.assertFalse(selected['linux'])
            self.assertFalse(selected['debugger'])
            self.assertEqual(len(selected['build']['include']), 1)
            with self.assertRaisesRegex(ValueError, 'all native platforms'):
                release_selection('manifest', 'macos-15', 'v1.0.0')


class ProductionAcceptanceTests(unittest.TestCase):
    def test_resume_rejects_other_code_forks_and_untrusted_events(self):
        run = {
            'repository': {'full_name': 'wpilibsuite/wpilib-installer'},
            'head_repository': {'full_name': 'wpilibsuite/wpilib-installer'},
            'head_sha': 'a' * 40,
            'status': 'completed',
            'event': 'push',
            'path': '.github/workflows/coordinated-release.yml',
        }
        validate_resume_run(run, 'wpilibsuite/wpilib-installer', 'a' * 40)
        for key, value in [
            ('head_sha', 'b' * 40),
            ('event', 'pull_request'),
            ('status', 'in_progress'),
            ('path', '.github/workflows/client.yml'),
            ('head_repository', {'full_name': 'other/fork'}),
        ]:
            with (
                self.subTest(key=key),
                self.assertRaisesRegex(ValueError, 'trusted publication'),
            ):
                validate_resume_run(
                    {**run, key: value}, 'wpilibsuite/wpilib-installer', 'a' * 40
                )

    def test_fixture_rejects_changed_package_selection_before_editor_download(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = {
                'target': 'linux-x64',
                'season': '2027',
                'channel': 'beta',
                'wpilib_year_folder': '2027',
            }
            catalog = {
                **source,
                'publishers': {'distribution': ['org.wpilib.vscode']},
                'versions': {'org.wpilib.vscode': '1.0.0'},
            }
            atomic_json(root / 'source.json', source)
            atomic_json(root / 'catalog.json', catalog)
            candidate = {
                'current': {
                    'publication': {
                        'signed': {
                            'components': [
                                {
                                    'publisher': 'distribution',
                                    'id': 'org.wpilib.vscode',
                                    'version': '2.0.0',
                                }
                            ]
                        }
                    }
                }
            }
            with (
                patch(
                    'installer_tooling.production_release.load_candidate',
                    return_value=candidate,
                ),
                patch('installer_tooling.production_release.acquire') as download,
            ):
                with self.assertRaisesRegex(ValueError, 'accepted release catalog'):
                    prepare_fixture(
                        root / 'source.json',
                        root,
                        root / 'catalog.json',
                        root / 'output',
                        root / 'cache',
                    )
                download.assert_not_called()
                self.assertFalse((root / 'output').exists())
            publication = candidate['current']['publication']['signed']
            publication['components'][0]['version'] = '1.0.0'
            publication['id'] = 'accepted-bundle'
            editor_bytes = b'cached upstream editor'
            editor_hash = hashlib.sha256(editor_bytes).hexdigest()
            publication['external_downloads'] = [
                {
                    'package': 'org.wpilib.vscode',
                    'publisher': 'distribution',
                    'url': 'https://upstream.example.org/editor.zip',
                    'download_name': 'editor.zip',
                    'size': len(editor_bytes),
                    'sha256': editor_hash,
                }
            ]
            (root / 'cache').mkdir()
            (root / 'cache' / editor_hash).write_bytes(editor_bytes)
            (root / 'current').mkdir()
            (root / 'current/accepted-bundle.zip').write_bytes(
                b'previously verified bundle'
            )
            with patch(
                'installer_tooling.production_release.load_candidate',
                return_value=candidate,
            ):
                output = prepare_fixture(
                    root / 'source.json',
                    root,
                    root / 'catalog.json',
                    root / 'output',
                    root / 'cache',
                )
            self.assertEqual((output / 'editor.zip').read_bytes(), editor_bytes)
            manifest = json.loads((output / 'acceptance-input.json').read_text())
            self.assertEqual(manifest['bundle'], 'accepted-bundle.zip')
