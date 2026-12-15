import hashlib
from pathlib import Path
import tempfile
import unittest

from tools.collect_debian_sources import verify


class DebianSourcesTests(unittest.TestCase):
    def test_exact_source_version_and_bytes_are_required(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            source = root / 'example_1.2.orig.tar.xz'; source.write_bytes(b'source')
            patches = root / 'example_1.2-3.debian.tar.xz'; patches.write_bytes(b'packaging patches')
            text = 'Format: 3.0 (quilt)\nSource: example\nVersion: 1:1.2-3\nChecksums-Sha256:\n'
            for path in (source, patches):
                text += f' {hashlib.sha256(path.read_bytes()).hexdigest()} {path.stat().st_size} {path.name}\n'
            descriptor = root / 'example_1.2-3.dsc'
            descriptor.write_text('-----BEGIN PGP SIGNED MESSAGE-----\nHash: SHA512\n\n' + text + '\n-----BEGIN PGP SIGNATURE-----\nfixture\n')
            self.assertEqual(len(verify(root, 'example', '1:1.2-3')), 3)
            with self.assertRaisesRegex(ValueError, 'source version'):
                verify(root, 'example', '1:1.2-4')
            source.write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError, 'checksum or size'):
                verify(root, 'example', '1:1.2-3')

    def test_missing_checksums_and_unsafe_paths_fail(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work); descriptor = root / 'example.dsc'
            for checksum in ('', '\n ' + 'a' * 64 + ' 1 ../outside'):
                descriptor.write_text('Source: example\nVersion: 1\nChecksums-Sha256:' + checksum + '\n')
                with self.subTest(checksum=checksum), self.assertRaises(ValueError):
                    verify(root, 'example', '1')

    def test_snapshot_hints_are_validated_and_include_legacy_builds(self):
        from tools.collect_debian_sources import archive_dates
        import json
        with tempfile.TemporaryDirectory() as tmp:
            first, second = Path(tmp) / 'runtime.json', Path(tmp) / 'openssl.json'
            first.write_text('{}')
            second.write_text('{"apt_date":"20261215T120000Z"}')
            self.assertEqual(archive_dates([second, first, second]), ['20261129T020000Z', '20261215T120000Z'])
            for value in ['https://example.com', '20261129T020000Z/../', '20261129T020000Z\n', 42]:
                second.write_text(json.dumps({'apt_date': value}))
                with self.assertRaises(ValueError):
                    archive_dates([first, second])
