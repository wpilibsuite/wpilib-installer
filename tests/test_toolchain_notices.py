"""Source preservation, review bounds and missing-text audit for Systemcore."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from installer_tooling.toolchain_notices import PREFIX, SEPARATOR, normalize


class ToolchainNoticesTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / 'LICENSES.txt'
        self.output = self.root / 'normalized'
        self.text = 'LIMELIGHT SYSTEMCORE - OPEN SOURCE LICENSES\n\n'
        self.record = {}

    def add(self, name, text):
        self.text += (f'{SEPARATOR}\nPACKAGE: {name}\nVERSION: 1.0\nLICENSE: Example\n'
                      f'SOURCE:  https://example.invalid/{name}\n{SEPARATOR}\n\n{text}\n\n')

    def save(self):
        data = self.text.encode('utf-8')
        self.source.write_bytes(data)
        self.record = {'url': 'https://example.invalid/LICENSES.txt', 'size': len(data),
                       'sha256': hashlib.sha256(data).hexdigest()}

    def normalize(self, unavailable=()):
        return normalize(self.source, self.output, self.record, expected_unavailable=unavailable)

    def test_preserves_aggregate_and_deduplicates_identical_text(self):
        self.add('one', '--- COPYING ---\nShared terms')
        self.add('two', '--- LICENSE ---\nShared terms\n\n--- NOTICE ---\nDistinct notice')
        self.add('missing', '(License file not available)')
        self.save()
        result = self.normalize(['missing'])
        directory = self.output / PREFIX
        self.assertEqual((directory / 'UPSTREAM-NOTICES.txt').read_bytes(), self.source.read_bytes())
        self.assertEqual(len(result['licenses']), 2)
        self.assertEqual([r['text'] for r in result['licenses']], ['Shared terms\n', 'Distinct notice\n'])
        index = json.loads((directory / 'index.json').read_text())
        self.assertEqual(index['unavailable'], ['missing'])
        self.assertEqual(index['packages'][0]['documents'][0]['path'], index['packages'][1]['documents'][0]['path'])
        for package in index['packages']:
            for document in package['documents']:
                self.assertTrue((self.output / document['path']).is_file())

    def test_wrapped_licenses_share_review_but_keep_both_originals(self):
        self.add('one', '--- COPYING ---\nShared terms')
        self.add('two', '--- LICENSE ---\nShared\n  terms')
        self.save()
        result = self.normalize()
        self.assertEqual([item['text'] for item in result['licenses']], ['Shared terms\n'])
        self.assertEqual(
            [(self.output / p['documents'][0]['path']).read_text() for p in result['index']['packages']],
            ['Shared terms\n', 'Shared\n  terms\n'],
        )

    def test_preinstalled_package_keeps_license_url_and_embedded_notice(self):
        self.add('Blocks', '--- LICENSE.md ---\nOriginal terms')
        self.text = self.text.replace('PACKAGE: Blocks\n', 'PACKAGE: Blocks (preinstalled package)\n')
        self.text = self.text.replace('invalid/Blocks\n', 'invalid/Blocks\nLICENSE URL: https://example.invalid/LICENSE.md\n')
        self.save()
        result = self.normalize()
        package = result['index']['packages'][0]
        self.assertEqual(package['name'], 'Blocks')
        self.assertTrue(package['preinstalled'])
        self.assertEqual(package['license_url'], 'https://example.invalid/LICENSE.md')
        self.assertEqual(result['licenses'][0]['text'], 'Original terms\n')

    def test_changed_input_and_new_missing_notice_fail_atomically(self):
        self.add('missing', '(License file not available)')
        self.save()
        with self.assertRaisesRegex(ValueError, 'audit list'):
            self.normalize()
        self.assertFalse(self.output.exists())
        self.source.write_bytes(self.source.read_bytes() + b'changed')
        with self.assertRaisesRegex(ValueError, 'pinned source'):
            self.normalize(['missing'])
        self.assertFalse(self.output.exists())

    def test_duplicate_packages_unknown_format_and_oversized_text_fail(self):
        cases = [('one', '--- LICENSE ---\nTerms', True),
                 ('one', 'Unrecognized body', False),
                 ('one', '--- LICENSE ---\n' + 'x' * (256 * 1024 + 1), False)]
        for name, text, duplicate in cases:
            with self.subTest(duplicate=duplicate, length=len(text)):
                self.text = 'LIMELIGHT SYSTEMCORE - OPEN SOURCE LICENSES\n\n'
                self.add(name, text)
                if duplicate:
                    self.add(name, text)
                self.save()
                with self.assertRaises(ValueError):
                    self.normalize()
                self.assertFalse(self.output.exists())

    def test_unknown_version_and_source_are_preserved_as_unknown(self):
        self.add('vendor', '--- LICENSE ---\nVendor notice')
        self.text = self.text.replace('VERSION: 1.0\n', '').replace('SOURCE:  https://example.invalid/vendor\n', '')
        self.save()
        result = self.normalize()
        package = result['index']['packages'][0]
        self.assertIsNone(package['version'])
        self.assertIsNone(package['source'])
        self.assertEqual(package['license'], 'Example')

    def test_dashed_license_prose_is_not_mistaken_for_a_file_boundary(self):
        text = 'Terms\n--- Optional exception to the license ---\nException\n--- end of LICENSE.TXT ---'
        self.add('freetype', '--- LICENSE.TXT ---\n' + text)
        self.save()
        result = self.normalize()
        self.assertEqual(result['licenses'], [{'name': 'Systemcore: freetype / LICENSE.TXT', 'text': text + '\n'}])

    def test_combined_review_limit_is_not_relaxed_for_large_aggregates(self):
        for index in range(10):
            self.add('package' + str(index), '--- LICENSE ---\n' + str(index) * (230 * 1024))
        self.save()
        with self.assertRaisesRegex(ValueError, 'Combined package license'):
            self.normalize()
        self.assertFalse(self.output.exists())

    def test_existing_output_and_linked_source_are_rejected(self):
        self.add('one', '--- LICENSE ---\nTerms')
        self.save()
        self.output.mkdir()
        with self.assertRaisesRegex(ValueError, 'must be new'):
            self.normalize()
        self.output.rmdir()
        real = self.root / 'real.txt'
        self.source.rename(real)
        try:
            self.source.symlink_to(real)
        except OSError:
            self.skipTest('Symlink creation is unavailable')
        with self.assertRaisesRegex(ValueError, 'pinned source'):
            self.normalize()


if __name__ == '__main__':
    unittest.main()
