"""Split preparation must preserve the existing native package acceptance gates."""

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tools import check_editor_recipe as editor
from tools import check_dashboard_releases as dashboards


class PackageCrossbuildTests(unittest.TestCase):
    def test_editor_native_gate_keeps_inventory_maintenance_and_signature_checks(self):
        with tempfile.TemporaryDirectory() as temporary:
            # Match the harness's canonical path, including macOS /var aliases
            # and Windows short temporary-directory names.
            root = Path(temporary).resolve()
            (root / 'client-input.json').write_text('{"target":"macos-x64","release":"1.134.0"}')
            candidate = root / 'recipe-candidate'
            candidate.mkdir()
            result = {'inventory': {editor.COMPONENT: '1.134.0'}, 'upgrade_mode': 'initial-reinstall',
                      'package_validation': {editor.COMPONENT: {'checks': ['native-executable'],
                                                               'native': {'codesign_verified': False}}}}
            with patch.object(editor, 'host_target', return_value='macos-x64'), patch.object(editor, 'check_candidate', return_value=result) as check:
                with self.assertRaisesRegex(ValueError, 'signature'):
                    editor.check_prepared(root, root / 'ifw', root / 'report.json')
                self.assertTrue(candidate.exists())
                result['package_validation'][editor.COMPONENT]['native']['codesign_verified'] = True
                editor.check_prepared(root, root / 'ifw', root / 'report.json')
                self.assertEqual(check.call_args.args[0], candidate)
                self.assertFalse(candidate.exists())

    def test_editor_refuses_cross_target_acceptance_before_preparation(self):
        with patch.object(editor, 'host_target', return_value='macos-arm64'):
            with self.assertRaisesRegex(ValueError, 'native target'):
                editor.check(None, None, None, None, None, target='macos-x64')

    def test_dashboard_native_gate_checks_actual_current_release_inventory(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            lock = root / 'lock.json'
            lock.write_text(json.dumps({'publishers': {'fixture': {'component': 'org.example.tool',
                'releases': [{'version': '1.0'}, {'version': '2.0'}]}}}))
            (root / 'provenance.json').write_text('{"target":"macos-x64"}')
            result = {'inventory': {'org.example.tool': '1.0'}, 'upstream_releases': ['release']}
            with patch.object(dashboards, 'host_target', return_value='macos-x64'), patch.object(dashboards, 'check_candidate', return_value=result) as check:
                with self.assertRaisesRegex(ValueError, 'pinned current'):
                    dashboards.check_prepared(lock, root / 'ifw', root, root / 'report.json')
                result['inventory']['org.example.tool'] = '2.0'
                self.assertEqual(dashboards.check_prepared(lock, root / 'ifw', root, root / 'report.json'), result)
                self.assertEqual(check.call_args.args[0], root / 'candidate')
            with patch.object(dashboards, 'host_target', return_value='macos-arm64'), patch.object(dashboards, 'check_candidate') as check:
                with self.assertRaisesRegex(ValueError, 'native target'):
                    dashboards.check_prepared(lock, root / 'ifw', root, root / 'report.json')
                check.assert_not_called()
