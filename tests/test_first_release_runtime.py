from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tools import check_first_release as acceptance


class FirstReleaseRuntimeTests(unittest.TestCase):
    def test_release_year_folder_keeps_fixed_platform_parent(self):
        for platform in ('linux', 'darwin'):
            with patch.object(acceptance.sys, 'platform', platform):
                old = acceptance.fixed_root('2027_alpha7')
                new = acceptance.fixed_root()
                self.assertEqual(new.parent, old.parent)
                self.assertEqual(new.name, '2027')
        for folder in ('../2027', 'wpilib/2027', '/2027'):
            with self.subTest(folder=folder), self.assertRaises(ValueError):
                acceptance.fixed_root(folder)

    def test_windows_account_gets_a_dedicated_workspace_not_the_runner_parent(self):
        args = SimpleNamespace(work=Path('/runner-temp/catalog-work'), fixture=Path('/runner-temp/fixture'),
                               app=Path('/build/download/manager.exe'), report=Path('/results/report.json'))
        with patch.object(acceptance, 'windows_offline') as controller:
            acceptance.windows_worker(args)
        command = controller.call_args.args[0]
        self.assertEqual(command[command.index('--work') + 1], str(args.work / 'acceptance'))
        writable = controller.call_args.kwargs['write_paths']
        self.assertEqual(writable, [args.work, args.report.parent])
        self.assertNotIn(args.work.parent, writable)
        self.assertNotIn(args.fixture, writable)
        report = controller.call_args.kwargs['report']
        self.assertFalse(any(report.is_relative_to(path) for path in writable))
        self.assertEqual(controller.call_args.kwargs['timeout'], 3600)

    def test_windows_worker_uses_work_volume_for_public_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp).resolve()
            windows = SimpleNamespace(name='nt', environ={'PUBLIC': 'C:/Users/Public'})
            with patch.object(acceptance, 'os', windows):
                acceptance.prepare_windows_profile(work)
                self.assertEqual(acceptance.fixed_root(), work / 'Public/wpilib/2027')
                self.assertTrue(Path(windows.environ['PUBLIC']).is_dir())

    def test_mac_editor_retries_only_before_probe_starts(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(acceptance.sys, 'platform', 'darwin'):
            work = Path(tmp)
            output = work / 'editor-create.json'
            def launch(*args, **kwargs):
                if run.call_count == 2:
                    output.write_text('{"status":"passed"}')
                return SimpleNamespace(returncode=0, stdout=str(run.call_count), stderr='')
            with patch.object(acceptance, 'run_bounded', side_effect=launch) as run:
                acceptance.run_editor_probe([], {}, work, output)
                self.assertEqual(run.call_count, 2)
            self.assertEqual(output.with_suffix('.first-launch.log').read_text(), '1')
            self.assertEqual(output.with_suffix('.log').read_text(), '2')

    def test_editor_never_accepts_missing_stale_partial_or_failed_results(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            output = work / 'editor-create.json'
            for platform, status, code, attempts in [
                ('darwin', None, 0, 2), ('linux', None, 0, 1), ('darwin', None, 1, 1),
                ('darwin', 'running', 0, 1), ('darwin', 'failed', 0, 1),
            ]:
                output.write_text('{"status":"passed"}')
                def launch(*args, **kwargs):
                    if status:
                        output.write_text('{"status":"' + status + '"}')
                    return SimpleNamespace(returncode=code, stdout='', stderr='')
                with self.subTest(platform=platform, status=status, code=code), \
                        patch.object(acceptance.sys, 'platform', platform), \
                        patch.object(acceptance, 'run_bounded', side_effect=launch) as run:
                    with self.assertRaises(AssertionError):
                        acceptance.run_editor_probe([], {}, work, output)
                    self.assertEqual(run.call_count, attempts)


if __name__ == '__main__':
    unittest.main()
