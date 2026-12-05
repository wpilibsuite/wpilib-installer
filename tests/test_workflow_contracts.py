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
            set(jobs['registry']['needs']), {'plan', 'linux', 'build', 'packages'}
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

    def test_mac_experiment_cannot_start_other_client_jobs(self):
        workflow = self.workflows['client.yml']
        self.assertEqual(workflow['on']['push']['branches'], ['main'])
        jobs = workflow['jobs']
        for name, job in jobs.items():
            with self.subTest(job=name):
                if name == 'macos-crossbuild':
                    self.assertIn("github.event_name == 'workflow_dispatch'", job['if'])
                    self.assertIn('&& inputs.macos_crossbuild', job['if'])
                else:
                    self.assertTrue(job['if'].startswith('${{ !inputs.macos_crossbuild && ('))
        experiment = self.workflows['macos-crossbuild.yml']
        self.assertEqual(set(experiment['on']), {'workflow_call'})
        self.assertEqual(set(experiment['jobs']), {'macos'})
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
