import hashlib
import json
from pathlib import Path
import tempfile
import unittest
import warnings
import zipfile

from installer_tooling.common import version
from installer_tooling.producer_recipe import bind_notices, notice_texts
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

    def test_sdk_and_cpp_recipes_leave_license_lists_and_texts_to_the_build(self):
        root = Path(__file__).resolve().parents[1] / 'packaging'
        # First SDK packages with reviewed notices. A new upstream version
        # can restart the packaging revision, so compare all four parts.
        minimum_versions = {
            'org.wpilib.jdk': '25.0.4.1002',
            'org.wpilib.gradle': '9.4.1.2',
            'org.wpilib.build': '2027.0.7.2',
            'org.wpilib.sdk.common': '2027.0.7.2',
            'org.wpilib.java': '2027.0.7.2',
        }
        for family in ('cpp', 'sdk'):
            lock = json.loads((root / f'wpilib-{family}-lock.json').read_bytes())
            for release in lock['releases'].values():
                for notice in release['notice_inputs']:
                    self.assertRegex(notice['sha256'], r'^[0-9a-f]{64}$')
                    self.assertGreater(notice['size'], 0)
                for target in release['targets'].values():
                    self.assertNotIn('texts', target)
                    for package in target.get('packages') or [target['package']]:
                        self.assertNotIn('license_sources', package)
                        self.assertGreater(package['license_source_count'], 0)
                        if family == 'sdk':
                            minimum = minimum_versions[package['id']]
                            self.assertGreaterEqual(version(package['version']), version(minimum), package['id'])

    def test_generated_notices_respect_ownership_encoding_and_expected_count(self):
        archive = self.root / 'ant.jar'
        with zipfile.ZipFile(archive, 'w') as jar:
            jar.writestr('META-INF/LICENSE.txt', 'café'.encode('latin-1'))
        (self.root / 'LICENSE').write_text('unowned')
        package = {'id': 'gradle', 'files': ['ant.jar'], 'license_source_count': 1}
        override = {'path': 'ant.jar', 'member': 'META-INF/LICENSE.txt', 'encoding': 'latin-1'}
        bind_notices(self.root, [package], [override])
        self.assertEqual(package['license_sources'], [override])
        self.assertEqual(collect(self.root, package['license_sources'])[0]['text'], 'café')
        with self.assertRaisesRegex(ValueError, 'notice inventory'):
            bind_notices(self.root, [dict(package, license_source_count=2)], [])
        with self.assertRaisesRegex(ValueError, 'override'):
            bind_notices(self.root, [dict(package, license_source_count=1)], [dict(override, path='other.jar')])

    def test_shared_notice_uses_verified_cached_bytes(self):
        data = b'Example license\r\n'
        digest = hashlib.sha256(data).hexdigest()
        source = dict(url='https://example.org/LICENSE', sha256=digest, size=len(data),
                      destinations=['licenses/java/LICENSE', 'licenses/common/LICENSE'])
        path = self.root / digest
        path.write_bytes(data)
        self.assertEqual(notice_texts([source], self.root, offline=True),
                         {name: data.decode() for name in source['destinations']})
        path.write_bytes(b'!' * len(data))
        with self.assertRaisesRegex(ValueError, 'differs'):
            notice_texts([source], self.root, offline=True)


if __name__ == '__main__':
    unittest.main()
