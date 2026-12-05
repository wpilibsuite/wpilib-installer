"""Parallel lanes must retain the existing Mac native acceptance coverage."""

from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from tools.run_macos_acceptance import run


class MacAcceptanceLanesTests(unittest.TestCase):
    def test_all_native_suites_remain_and_failures_propagate(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            app = root / 'download/WPILib Manager.app/Contents/MacOS/wpilib-manager'
            app.parent.mkdir(parents=True)
            app.write_bytes(b'fixture')
            for name in ('baseline', 'candidate'):
                (root / name).mkdir()
                (root / name / 'fixture.zip').touch()
            commands = []
            with patch('tools.run_macos_acceptance.sys.platform', 'darwin'), patch('tools.run_macos_acceptance.host_target', return_value='macos-x64'), patch('tools.run_macos_acceptance.subprocess.run') as execute:
                execute.side_effect = lambda args, **kw: commands.append(args)
                for lane in ('offline', 'online', 'network', 'integration'):
                    run(lane, 'macos-x64', root, root / 'reports' / lane)
                scripts = [arg for args in commands for arg in args if arg.startswith('tools/check_')]
                self.assertCountEqual(scripts, [
                    'tools/check_client_offline.py', 'tools/check_client_palettes.py',
                    'tools/check_client_mirrors.py', 'tools/check_client_school_tls.py',
                    'tools/check_client_sidecars.py', 'tools/check_client_sidecars.py',
                    'tools/check_client_online.py', 'tools/check_manager_update.py',
                    'tools/check_worker_lease.py', 'tools/check_operation_recovery.py',
                    'tools/check_client_ax.swift',
                ])
                self.assertTrue(any(args[0].endswith('CryptoTests') for args in commands))
                execute.side_effect = subprocess.CalledProcessError(1, 'test')
                with self.assertRaises(subprocess.CalledProcessError):
                    run('online', 'macos-x64', root, root / 'reports/failure')
                self.assertIn('failed', (root / 'reports/failure/lane.json').read_text())

    def test_native_lane_rejects_architecture_mismatch(self):
        with patch('tools.run_macos_acceptance.sys.platform', 'darwin'), patch('tools.run_macos_acceptance.host_target', return_value='macos-arm64'):
            with self.assertRaisesRegex(ValueError, 'actual native target'):
                run('online', 'macos-x64', Path('unused'), Path('unused'))
