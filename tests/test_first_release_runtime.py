from pathlib import Path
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
        root = Path('/public/wpilib/2027')
        args = SimpleNamespace(work=Path('/runner-temp/catalog-work'), fixture=Path('/runner-temp/fixture'),
                               app=Path('/build/download/manager.exe'), report=Path('/results/report.json'))
        with patch.object(acceptance, 'windows_offline') as controller, patch.object(acceptance, 'fixed_root', return_value=root):
            acceptance.windows_worker(args)
        command = controller.call_args.args[0]
        self.assertEqual(command[command.index('--work') + 1], str(args.work / 'acceptance'))
        writable = controller.call_args.kwargs['write_paths']
        self.assertIn(args.work, writable)
        self.assertNotIn(args.work.parent, writable)
        self.assertNotIn(args.fixture, writable)
        report = controller.call_args.kwargs['report']
        self.assertFalse(any(report.is_relative_to(path) for path in writable))
        self.assertEqual(controller.call_args.kwargs['timeout'], 3600)


if __name__ == '__main__':
    unittest.main()
