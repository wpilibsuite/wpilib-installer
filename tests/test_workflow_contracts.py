"""Check release graph boundaries, without executing remote jobs or using secrets."""

import unittest
from pathlib import Path

try:
    import yaml
except ImportError:
    yaml = None

REPO = Path(__file__).resolve().parents[1]


@unittest.skipIf(yaml is None, 'Install the ci extra for workflow contracts')
class WorkflowContracts(unittest.TestCase):
    def setUp(self):
        self.workflows = {
            p.name: yaml.load(p.read_text(), Loader=yaml.BaseLoader)
            for p in (REPO / '.github/workflows').glob('*.yml')
        }

    def test_reusable_calls_resolve_and_inputs_match(self):
        for filename, workflow in self.workflows.items():
            for name, job in workflow['jobs'].items():
                with self.subTest(workflow=filename, job=name):
                    if job.get('uses', '').startswith('./.github/workflows/'):
                        callee = self.workflows[Path(job['uses']).name]
                        self.assertIn('workflow_call', callee['on'])
                        inputs = (callee['on']['workflow_call'] or {}).get('inputs', {})
                        self.assertLessEqual(set(job.get('with', {})), set(inputs))
                        required = {
                            k for k, v in inputs.items() if v.get('required') == 'true'
                        }
                        self.assertLessEqual(required, set(job.get('with', {})))
                    dependencies = job.get('needs', [])
                    if isinstance(dependencies, str):
                        dependencies = [dependencies]
                    self.assertLessEqual(set(dependencies), set(workflow['jobs']))

    def test_production_is_after_acceptance_and_exact_artifact_publication(self):
        jobs = self.workflows['coordinated-release.yml']['jobs']
        self.assertEqual(
            set(jobs['registry']['needs']), {'plan', 'linux', 'build', 'packages', 'worker'}
        )
        for job, gate in [
            ('publish', 'registry'),
            ('bundles', 'publish'),
            ('manager', 'bundles'),
            ('publish-manager', 'manager'),
        ]:
            self.assertIn(gate, jobs[job]['needs'])
            self.assertIn("production == 'true'", jobs[job]['if'])
        manager = self.workflows['manager-release.yml']['jobs']['manager']
        self.assertIn("github.event_name == 'push'", manager['if'])
        self.assertIn("refs/tags/v", manager['if'])
        steps = manager['steps']
        acceptance = next(
            i
            for i, s in enumerate(steps)
            if 'check_first_release.py' in s.get('run', '')
        )
        upload = next(
            i
            for i, s in enumerate(steps)
            if s.get('with', {}).get('name', '').startswith('production-manager-${{')
        )
        self.assertLess(acceptance, upload)
        self.assertNotIn(
            'if', steps[upload]
        )  # Success only, never upload failed candidates for publication.
        self.assertNotIn('production-fixture', steps[upload]['with']['path'])

    def test_production_worker_is_built_without_credentials_before_publication(self):
        caller = self.workflows['coordinated-release.yml']['jobs']['worker']
        self.assertIn("production == 'true'", caller['if'])
        self.assertNotIn('secrets', caller)
        workflow = self.workflows[Path(caller['uses']).name]
        self.assertEqual(set(workflow['on']), {'workflow_call'})
        self.assertNotIn('secrets.', str(workflow))
        job = workflow['jobs']['rebuild']
        self.assertEqual(set(job['strategy']['matrix']['os']), {'ubuntu-24.04', 'macos-15', 'windows-2025'})
        self.assertNotIn('environment', job)
        self.assertNotIn('actions/cache', str(job))
        for filename, name in [('manager-release.yml', 'manager'), ('manager-macos.yml', 'build')]:
            steps = self.workflows[filename]['jobs'][name]['steps']
            self.assertNotIn('bootstrap_ifw.py', str(steps))
            download = next(i for i, s in enumerate(steps)
                            if s.get('with', {}).get('name') == 'manager-worker-${{ runner.os }}')
            verify = next(i for i, s in enumerate(steps) if 'worker_distribution' in s.get('run', ''))
            signing = next(i for i, s in enumerate(steps) if 'macos-signing' in s.get('uses', ''))
            self.assertLess(download, verify)
            self.assertLess(verify, signing)
            self.assertIn('--require-release-evidence', str(steps))

    def test_production_manager_includes_accepted_source_kit(self):
        sources = self.workflows['manager-release.yml']['jobs']['sources']
        self.assertEqual(set(sources['needs']), {'manager', 'macos'})
        self.assertNotIn('environment', sources)
        self.assertNotIn('secrets.', str(sources))
        self.assertIn("refs/tags/v", sources['if'])
        steps = sources['steps']
        download = next(i for i, s in enumerate(steps) if 'download-artifact' in s.get('uses', ''))
        assemble = next(i for i, s in enumerate(steps) if 'assemble-manager-sources.sh' in s.get('run', ''))
        upload = next(i for i, s in enumerate(steps) if 'upload-artifact' in s.get('uses', ''))
        self.assertLess(download, assemble)
        self.assertLess(assemble, upload)
        self.assertNotIn('if', steps[upload])
        self.assertEqual(steps[download]['with']['path'], 'candidate')
        self.assertEqual(steps[upload]['with']['path'], 'candidate/')
        self.assertNotEqual(steps[download]['with']['name'], steps[upload]['with']['name'])
        publication = self.workflows['coordinated-release.yml']['jobs']['publish-manager']
        self.assertEqual(publication['with']['artifact_name'],
                         steps[upload]['with']['name'].replace('inputs.target', 'matrix.target'))

    def test_main_has_one_package_orchestrator_and_shared_debugger(self):
        for name in ('editor-packages.yml', 'dashboard-releases.yml', 'sdk-native.yml'):
            self.assertEqual(set(self.workflows[name]['on']), {'workflow_call'})
        self.assertNotIn('push', self.workflows['package-validation.yml']['on'])
        job = self.workflows['coordinated-release.yml']['jobs']['packages']
        self.assertIn('debugger', job['needs'])
        self.assertIn('github.run_id', job['with']['debugger_run'])
        for deleted in (
            'first-release.yml',
            'sdk-packages.yml',
            'client-offline.yml',
            'client-online.yml',
            'client-macos-release.yml',
        ):
            self.assertNotIn(deleted, self.workflows)

    def test_normal_client_uses_parallel_mac_pipeline_without_experiment_jobs(self):
        workflow = self.workflows['client.yml']
        self.assertEqual(workflow['on']['push']['branches'], ['main'])
        self.assertNotIn('macos_crossbuild', workflow['on']['workflow_dispatch']['inputs'])
        self.assertNotIn('macos-crossbuild', workflow['jobs'])
        self.assertNotIn('macos-crossbuild.yml', self.workflows)
        self.assertEqual(workflow['jobs']['native']['uses'], './.github/workflows/client-native.yml')
        macos = self.workflows['client-macos.yml']
        self.assertEqual(set(macos['on']), {'workflow_call'})
        jobs = macos['jobs']
        self.assertEqual(set(jobs), {'build', 'online', 'offline', 'trust'})
        self.assertEqual(jobs['build']['runs-on'], 'macos-15')
        self.assertNotIn('needs', jobs['online'])
        self.assertEqual(jobs['offline']['needs'], 'build')
        self.assertEqual(jobs['offline']['strategy']['matrix']['lane'], ['offline', 'network'])
        self.assertEqual(jobs['trust']['needs'], 'build')
        self.assertEqual(jobs['trust']['runs-on'], 'macos-15')
        for job in jobs.values():
            for step in job['steps']:
                if step.get('uses', '').startswith('actions/setup-python@'):
                    self.assertEqual(step['with']['cache'], 'pip')
                if step.get('uses', '').startswith('actions/upload-artifact@'):
                    name = step['with']['name']
                    if name.startswith('test-client-'):
                        self.assertEqual(step['with']['overwrite'], 'true')
                    else:
                        self.assertIn('github.run_attempt', name)
                    paths = step['with']['path']
                    self.assertNotIn('**', paths)
                    self.assertNotIn('/identity.txt', paths)
                    self.assertNotIn('/keys', paths)
                    if 'fixture-' in step['with']['name']:
                        self.assertEqual(paths, 'build/transfer/fixture.tar.gz.age')
        native = self.workflows['client-native.yml']['jobs']
        self.assertIn("!startsWith(inputs.runner, 'macos-')", native['native']['if'])
        self.assertEqual(native['macos']['uses'], './.github/workflows/client-macos.yml')

    def test_main_and_tag_release_paths_build_mac_on_arm_then_accept_natively(self):
        coordinated = self.workflows['coordinated-release.yml']['jobs']
        self.assertEqual(coordinated['build']['uses'], './.github/workflows/first-release-native.yml')
        self.assertEqual(coordinated['manager']['uses'], './.github/workflows/manager-release.yml')
        for entry, implementation, original in (
            ('first-release-native.yml', 'first-release-macos.yml', 'full-catalog'),
            ('manager-release.yml', 'manager-macos.yml', 'manager'),
        ):
            routes = self.workflows[entry]['jobs']
            self.assertEqual(routes['macos']['uses'], './.github/workflows/' + implementation)
            self.assertIn("startsWith(inputs.runner, 'macos-')", routes['macos']['if'])
            self.assertIn("!startsWith(inputs.runner, 'macos-')", routes[original]['if'])
            workflow = self.workflows[implementation]
            self.assertEqual(set(workflow['on']), {'workflow_call'})
            build, accept = workflow['jobs']['build'], workflow['jobs']['accept']
            self.assertEqual(build['runs-on'], 'macos-15')
            self.assertEqual(accept['runs-on'], '${{ inputs.runner }}')
            self.assertEqual(accept['needs'], 'build')
            command = next(s['run'] for s in build['steps'] if 'tools/build_client.py' in s.get('run', ''))
            self.assertIn('--target "$TARGET"', command)
            steps = accept['steps']
            acceptance = next(i for i, s in enumerate(steps) if 'tools/check_first_release.py' in s.get('run', ''))
            outputs = [i for i, s in enumerate(steps) if s.get('uses') == 'actions/upload-artifact@v4' and
                       not s.get('if', '').startswith('always()')]
            self.assertTrue(outputs)
            self.assertTrue(all(i > acceptance for i in outputs))
            for s in build['steps']:
                if s.get('uses') == 'actions/upload-artifact@v4':
                    self.assertEqual(s['with']['overwrite'], 'true')
                    self.assertNotIn('github.run_attempt', s['with']['name'])
                    paths = s['with']['path']
                    self.assertNotIn('/keys', paths)
                    self.assertNotIn('/production-fixture', paths)
                    self.assertNotIn('/first-release-input/**', paths)
                    self.assertNotIn('/first-release-input/*.zip', paths)
            self.assertTrue(any('ci_release_media.py manager' in s.get('run', '') for s in steps))
        production = self.workflows['manager-macos.yml']['jobs']
        self.assertIn('refs/tags/v', production['build']['if'])
        self.assertEqual(production['build']['environment'], 'client-release')
        self.assertTrue(any(s.get('uses') == './.github/actions/macos-signing' for s in production['build']['steps']))
        self.assertFalse(any('secrets.' in str(s) for s in production['accept']['steps']))
        self.assertTrue(any('spctl --assess' in s.get('run', '') for s in production['accept']['steps']))
        development = self.workflows['first-release-macos.yml']['jobs']
        self.assertTrue(any('ci_release_media.py editor' in s.get('run', '') for s in development['accept']['steps']))
        # Candidate publisher artifacts cannot reach publication before all native gates.
        self.assertIn('build', coordinated['registry']['needs'])
        self.assertIn('manager', coordinated['publish-manager']['needs'])

    def test_package_mac_routes_build_on_arm_and_keep_native_acceptance(self):
        sdk = self.workflows['sdk-native.yml']['jobs']
        self.assertEqual(sdk['macos']['uses'], './.github/workflows/package-macos.yml')
        self.assertIn('!inputs.preflight_only', sdk['macos']['if'])
        self.assertIn('inputs.preflight_only', sdk['native-sdk']['if'])
        for name, suite, native in (('editor-packages.yml', 'editor', 'native-editor'),
                                    ('dashboard-releases.yml', 'dashboards', 'native')):
            jobs = self.workflows[name]['jobs']
            self.assertEqual(jobs['macos']['uses'], './.github/workflows/package-macos.yml')
            self.assertEqual(jobs['macos']['with']['suite'], suite)
            self.assertIn("!startsWith(inputs.platform, 'macos-')", jobs[native]['if'])
            self.assertNotIn('macos-', jobs[native]['strategy']['matrix']['os'])
        workflow = self.workflows['package-macos.yml']
        self.assertEqual(set(workflow['on']), {'workflow_call'})
        build, accept = workflow['jobs']['build'], workflow['jobs']['accept']
        self.assertEqual(build['runs-on'], 'macos-15')
        self.assertEqual(accept['runs-on'], '${{ inputs.runner }}')
        self.assertEqual(accept['needs'], 'build')
        build_commands = '\n'.join(s.get('run', '') for s in build['steps'])
        accept_commands = '\n'.join(s.get('run', '') for s in accept['steps'])
        self.assertIn('check_sdk_packages.py prepare --target "$TARGET"', build_commands)
        self.assertIn('check_editor_recipe.py --prepare-only --target "$TARGET"', build_commands)
        self.assertIn('check_dashboard_releases.py --prepare-only --target "$TARGET"', build_commands)
        self.assertIn('build_client.py --target "$TARGET"', build_commands)
        self.assertIn('check_sdk_packages.py check --target "$TARGET"', accept_commands)
        self.assertIn('check_editor_recipe.py --check-only', accept_commands)
        self.assertIn('check_editor_client.py check', accept_commands)
        self.assertIn('check_dashboard_releases.py --check-only', accept_commands)
        self.assertIn('MACOS_OFFLINE_POLICY', accept_commands)
        self.assertIn('ci_package_media.py editor-archives', accept_commands)
        for step in build['steps']:
            if step.get('uses') == 'actions/upload-artifact@v4':
                self.assertEqual(step['with']['overwrite'], 'true')
                self.assertNotIn('runner.temp', step['with']['path'])
                self.assertNotIn('/keys', step['with']['path'])
