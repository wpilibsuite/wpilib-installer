import hashlib
import json
import os
import platform
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from tools.collect_ifw_notices import collect, NOTICES


class IfwNoticesTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.notices = self.root / 'sources'
        shutil.copytree(NOTICES, self.notices)
        self.lock = json.loads((self.notices / 'source-lock.json').read_text())
        self.source = self.lock.get('platform_sources', {}).get(platform.system(), self.lock)
        self.ifw = self.root / 'ifw'; self.ifw.mkdir()
        (self.ifw / ('installerbase.exe' if os.name == 'nt' else 'installerbase')).write_bytes(b'fixture')
        self.output = self.root / 'output'
        self.version = (f'IFW Version: {self.source["version"]}, built with Qt 6.9.3.\n'
                        f'Installer Framework SHA1: {self.source["commit"]}\n'
                        'Libarchive version: libarchive 3.8.11 zlib/1.4 liblzma/5.8.4 bz2lib/1.0.8 cng/1.0 libb2/bundled\n')

    def collect(self, version=None):
        with patch('tools.collect_ifw_notices.subprocess.run', return_value=
                   subprocess.CompletedProcess([], 0, version or self.version, '')):
            return collect(self.ifw, self.output, notices=self.notices)

    def test_original_checked_in_notices_are_pinned_and_preserved(self):
        result = self.collect()
        self.assertFalse(result['complete'])
        self.assertEqual(result['reported_qt_version'], '6.9.3')
        self.assertEqual(result['qt'], self.lock['qt'])
        self.assertEqual(result['installerbase_sha256'], hashlib.sha256(b'fixture').hexdigest())
        self.assertEqual(len(result['notices']), 8 + sum(len(d['notices']) for d in result['native_dependencies']))
        for entry in result['notices']:
            data = (self.output / entry['path']).read_bytes()
            self.assertEqual(data, (NOTICES / entry['path']).read_bytes())
            self.assertEqual(hashlib.sha256(data).hexdigest(), entry['sha256'])
        self.assertNotIn(str(self.root), (self.output / 'inventory.json').read_text())
        (self.output / 'stale.txt').write_text('stale notice')
        self.collect()
        self.assertFalse((self.output / 'stale.txt').exists())

    def test_wrong_binary_version_or_source_commit_preserves_previous_output(self):
        self.collect()
        before = (self.output / 'inventory.json').read_bytes()
        for version in ('no identity', self.version.replace(self.source['version'], '4.12.0'),
                        self.version.replace('6.9.3', '6.9.4'),
                        self.version.replace(self.source['commit'], 'a' * 40)):
            with self.subTest(version=version), self.assertRaisesRegex(ValueError, 'worker source'):
                self.collect(version)
            self.assertEqual((self.output / 'inventory.json').read_bytes(), before)

    def test_universal_macos_source_is_bound_separately(self):
        source = self.lock['platform_sources']['Darwin']
        version = self.version.replace(self.source['commit'], source['commit']).replace(
            self.source['version'], source['version'])
        with patch('tools.collect_ifw_notices.platform.system', return_value='Darwin'):
            result = self.collect(version)
            self.assertEqual(result['version'], source['version'])
            self.assertEqual(result['commit'], source['commit'])
            self.assertEqual(result['source_archive'], source['source_archive'])
            for key in ('commit', 'version'):
                with self.assertRaisesRegex(ValueError, 'worker source'):
                    self.collect(version.replace(source[key], self.lock[key]))

    def test_windows_compression_notices_require_exact_reported_versions(self):
        version = self.version.replace(self.source['commit'], self.lock['commit']).replace(
            self.source['version'], self.lock['version'])
        with patch('tools.collect_ifw_notices.platform.system', return_value='Windows'):
            result = self.collect(version)
            self.assertEqual([v['name'] for v in result['native_dependencies']], ['zlib', 'xz', 'bzip2'])
            self.assertEqual(len(result['notices']), 16)
            for old, new in [('liblzma/5.8.4', 'liblzma/5.6.5'), ('bz2lib/1.0.8', 'bz2lib/1.0.80'), ('zlib/1.4', '')]:
                with self.subTest(old=old), self.assertRaisesRegex(ValueError, 'native dependency differs'):
                    self.collect(version.replace(old, new))

    def test_modified_notice_fails_before_replacing_output(self):
        self.collect()
        before = (self.output / 'inventory.json').read_bytes()
        (self.notices / self.lock['notices'][0]['path']).write_bytes(b'modified')
        with self.assertRaisesRegex(ValueError, 'hash mismatch'):
            self.collect()
        self.assertEqual((self.output / 'inventory.json').read_bytes(), before)

    def test_unsafe_notice_path_is_rejected(self):
        for name in ('../outside.txt', 'dir/notice.txt', r'dir\notice.txt', '/absolute.txt'):
            self.lock['notices'][0]['path'] = name
            (self.notices / 'source-lock.json').write_text(json.dumps(self.lock))
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, 'notice path'):
                self.collect()
            self.assertFalse(self.output.exists())


if __name__ == '__main__':
    unittest.main()
