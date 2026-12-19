import json
from pathlib import Path
import tempfile
import unittest
import warnings
import zipfile

from installer_tooling.package_licenses import MAX_TEXT, collect, discover, validate


class PackageLicenseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_discovers_notices_without_treating_class_files_as_text(self):
        jar = self.root / 'runtime.jar'
        with zipfile.ZipFile(jar, 'w') as archive:
            archive.writestr('META-INF/LICENSE.txt', 'License terms')
            archive.writestr('org/example/License.class', b'\xca\xfe\xba\xbe')
            archive.writestr('META-INF/licenses/component.md', 'Third-party notice')
        sources = discover(self.root, ['runtime.jar'])
        result = collect(self.root, sources)
        self.assertEqual({x['text'] for x in result}, {'License terms', 'Third-party notice'})

    def test_duplicate_texts_are_shown_once_and_bytes_are_not_modified(self):
        (self.root / 'LICENSE').write_bytes(b'Copyright\r\nTerms\r\n')
        (self.root / 'NOTICE').write_bytes(b'Copyright\r\nTerms\r\n')
        result = collect(self.root, [{'path': 'LICENSE'}, {'path': 'NOTICE'}])
        self.assertEqual(result, [{'name': 'LICENSE', 'text': 'Copyright\r\nTerms\r\n'}])
        self.assertEqual((self.root / 'LICENSE').read_bytes(), b'Copyright\r\nTerms\r\n')

    def test_non_utf8_text_requires_an_explicit_locked_encoding(self):
        (self.root / 'LICENSE').write_bytes(b'Registered \xae')
        with self.assertRaises(UnicodeError):
            collect(self.root, [{'path': 'LICENSE'}])
        self.assertEqual(collect(self.root, [{'path': 'LICENSE', 'encoding': 'latin-1'}])[0]['text'], 'Registered ®')
        with self.assertRaisesRegex(ValueError, 'encoding'):
            collect(self.root, [{'path': 'LICENSE', 'encoding': 'unicode_escape'}])

    def test_metadata_limits_and_shapes_fail_closed(self):
        cases = [None, {}, [{'name': 'Name', 'text': ''}], [{'name': 'Name', 'text': 'x', 'html': True}],
                 [{'name': 'Name', 'text': 'x' * (MAX_TEXT + 1)}], [{'name': 'Name', 'text': '\x00terms'}],
                 [{'name': 'Name', 'text': 'ok'}] * 257,
                 [{'name': 'Name', 'text': 'x' * MAX_TEXT}] * 9]
        for case in cases:
            with self.subTest(case=str(case)[:80]), self.assertRaises(ValueError):
                validate(case)
        validate([])  # Historical catalogs can explicitly have no inline text.
        validate([{'name': 'Terms', 'text': '<not-executable>\nLiteral text\twith formatting\fand a page break'}])

    def test_archive_member_is_bounded_unambiguous_and_contained(self):
        jar = self.root / 'runtime.jar'
        with warnings.catch_warnings():
            warnings.simplefilter('ignore', UserWarning)
            with zipfile.ZipFile(jar, 'w') as archive:
                archive.writestr('LICENSE', 'one')
                archive.writestr('LICENSE', 'two')
                archive.writestr('NOTICE', 'x' * (MAX_TEXT + 1))
        for source in [{'path': '../outside'}, {'path': 'runtime.jar', 'member': '../LICENSE'},
                       {'path': 'runtime.jar', 'member': 'LICENSE'}, {'path': 'runtime.jar', 'member': 'NOTICE'}]:
            with self.subTest(source=source), self.assertRaises(ValueError):
                collect(self.root, [source])

    def test_real_sdk_lock_declares_notice_sources_and_new_packaging_versions(self):
        lock = json.loads((Path(__file__).resolve().parents[1] / 'packaging/wpilib-sdk-lock.json').read_text())
        for release in lock['releases'].values():
            for package in release['targets']['linux-x64']['packages']:
                self.assertTrue(package['license_sources'])
                self.assertTrue(all(any(source['path'].startswith(root + '/') for root in package['roots'])
                                    for source in package['license_sources']))
                self.assertGreaterEqual(int(package['version'].split('.')[-1]),
                                        1002 if package['id'] == 'org.wpilib.jdk' else 2)


if __name__ == '__main__':
    unittest.main()
