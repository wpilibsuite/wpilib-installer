"""The debugger handoff must bind binary, source, recipe and executable modes."""
import copy
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
import unittest
from unittest.mock import patch

from installer_tooling.common import digest
from installer_tooling.gdb_rebuild import (
    BUILD_INFO, GDB, RECIPE, RECIPE_FILES, SOURCE_BUNDLE, SOURCE_NAMES,
    build, collect_output, extract_source, read_lock, stage_candidate, validate_runtime,
)
from installer_tooling.payload import inventory
from installer_tooling.release_archive import extract


class DebuggerRebuildTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.recipe = self.root / 'packaging/toolchains/linux-gdb'
        self.recipe.mkdir(parents=True)
        self.sources = self.root / 'sources'
        self.sources.mkdir()
        self.lock = read_lock(RECIPE / 'source-lock.json')
        for name in SOURCE_NAMES:
            archive = self.sources / name
            with tarfile.open(archive, 'w') as stream:
                directory = name.removesuffix('.tar.gz').removesuffix('.tar.bz2')
                member = tarfile.TarInfo(directory + '/configure')
                member.size, member.mode = 6, 0o755
                stream.addfile(member, io.BytesIO(b'source'))
            self.lock['sources'][name] = {'url':'https://example.invalid/' + name,
                                         'size':archive.stat().st_size, 'sha256':digest(archive)}
        self.save_lock()
        for name in RECIPE_FILES[1:]:
            (self.recipe / name).write_text(name + '\n')
        (self.recipe / 'LICENSE.md').write_text('Recipe terms\n')
        (self.root / 'LICENSE.md').write_text('Recipe terms\n')
        self.work = self.root / 'work'
        (self.work / 'logs').mkdir(parents=True)
        (self.work / 'logs/configuration.txt').write_text('--without-python\n--with-expat\n')
        (self.work / 'logs/dynamic.txt').write_text('0x01 (NEEDED) Shared library: [libc.so.6]\n(FLAGS_1) Flags: NOW PIE\n')
        self.binary = self.work / 'stage/tmp/frc/bin' / Path(GDB).name
        self.binary.parent.mkdir(parents=True)
        header = bytearray(64)
        header[:6] = b'\x7fELF\x02\x01'
        header[18:20] = (62).to_bytes(2, 'little')
        self.binary.write_bytes(header)

    def save_lock(self):
        (self.recipe / 'source-lock.json').write_text(json.dumps(self.lock))

    def collect(self, name='release'):
        return collect_output(self.work, self.recipe, self.sources, self.root / name,
                              {'builder_image':'sha256:example'})

    def test_handoff_binds_source_binary_and_recipe_and_preserves_modes(self):
        release = self.collect()
        payload = release / 'payload'
        records = inventory(payload)
        self.assertEqual(set(records), {GDB, SOURCE_BUNDLE, BUILD_INFO})
        manifest = json.loads((payload / BUILD_INFO).read_text())
        self.assertEqual(manifest['debugger_sha256'], digest(payload / GDB))
        self.assertEqual(manifest['source_bundle_sha256'], digest(payload / SOURCE_BUNDLE))
        self.assertNotIn('builder_image', manifest)
        self.assertEqual(manifest['recipe_files']['build.sh'], digest(self.recipe / 'build.sh'))
        extract(release / 'debugger.tar', self.root / 'received')
        self.assertEqual(records, inventory(self.root / 'received'))
        with tarfile.open(payload / SOURCE_BUNDLE) as stream:
            self.assertEqual(set(stream.getnames()), {'sources/' + name for name in SOURCE_NAMES}
                             | {'recipe/' + name for name in (*RECIPE_FILES, 'LICENSE.md')})
            for member in stream:
                self.assertEqual((member.uid, member.gid, member.mtime),
                                 (0, 0, self.lock['source_date_epoch']))
        if os.name != 'nt':
            self.assertTrue(records[GDB]['executable'])

    def test_source_and_payload_handoffs_ignore_host_timestamps(self):
        first = self.collect('first')
        for path in self.sources.iterdir():
            os.utime(path, (100, 100))
        second = self.collect('second')
        self.assertEqual(inventory(first / 'payload'), inventory(second / 'payload'))
        self.assertEqual(digest(first / 'debugger.tar'), digest(second / 'debugger.tar'))

    def test_changed_source_and_unexpected_runtime_never_create_output(self):
        source = next(self.sources.iterdir())
        content = source.read_bytes()
        source.write_bytes(b'X' * len(content))
        with self.assertRaisesRegex(ValueError, 'Locked input differs'):
            self.collect()
        self.assertFalse((self.root / 'release').exists())
        source.write_bytes(content)
        (self.work / 'logs/dynamic.txt').write_text('(NEEDED) Shared library: [libpython3.10.so.1.0]')
        with self.assertRaisesRegex(ValueError, 'runtime dependency'):
            self.collect()
        self.assertFalse((self.root / 'release').exists())

    def test_feature_and_library_validation_fails_closed(self):
        good = '(NEEDED) Shared library: [libc.so.6]\n(FLAGS_1) Flags: NOW PIE'
        for config, dynamic in (('--with-python=/usr --with-expat', good),
                                ('--without-python', good),
                                ('--without-python --with-expat', ''),
                                ('--without-python --with-expat', good.replace('PIE', '')),
                                ('--without-python --with-expat', good + '\n(RUNPATH) [/work/deps]'),
                                ('--without-python --with-expat', good + '\n(NEEDED) [libexpat.so.1]')):
            with self.subTest(config=config, dynamic=dynamic), self.assertRaises(ValueError):
                validate_runtime(config, dynamic)

    def test_lock_rejects_extra_sources_http_bad_hash_and_boolean_epoch(self):
        original = copy.deepcopy(self.lock)
        for change in ('extra', 'http', 'hash', 'epoch'):
            self.lock = copy.deepcopy(original)
            record = self.lock['sources']['gdb-17.2.tar.gz']
            if change == 'extra':
                self.lock['sources']['../extra'] = record
            elif change == 'http':
                record['url'] = record['url'].replace('https:', 'http:')
            elif change == 'hash':
                record['sha256'] = 'x' * 64
            else:
                self.lock['source_date_epoch'] = True
            self.save_lock()
            with self.subTest(change=change), self.assertRaises(ValueError):
                read_lock(self.recipe / 'source-lock.json')

    @unittest.skipIf(os.name == 'nt', 'Docker build orchestration runs on Linux')
    def test_failed_build_cleans_daemon_container_and_leaves_no_release(self):
        cache = self.root / 'cache'
        cache.mkdir()
        for name, record in self.lock['sources'].items():
            shutil.copyfile(self.sources / name, cache / record['sha256'])
        def runner(command, **kwargs):
            if command[:2] == ['docker', 'run']:
                self.assertIn('none', command)
                self.assertIn('never', command)
                raise subprocess.TimeoutExpired(command, 3600)
            return subprocess.CompletedProcess(command, 0)
        with patch('installer_tooling.gdb_rebuild.subprocess.check_output',
                   return_value=json.dumps([{'Id':'sha256:test', 'Os':'linux', 'Architecture':'amd64'}])), \
                patch('installer_tooling.gdb_rebuild.subprocess.run', side_effect=runner) as run:
            with self.assertRaises(subprocess.TimeoutExpired):
                build(self.root / 'build-failed', self.root / 'release', cache,
                      recipe=self.recipe, offline=True)
            self.assertEqual(run.call_args.args[0][:3], ['docker', 'rm', '-f'])
        self.assertFalse((self.root / 'release').exists())
        self.assertTrue((self.root / 'build-failed/logs/build.log').exists())

    def test_failed_handoff_does_not_replace_previous_success(self):
        release = self.collect()
        before = inventory(release)
        self.binary.write_bytes(b'not a binary')
        with self.assertRaises(ValueError):
            self.collect()
        self.assertEqual(before, inventory(release))

    def test_candidate_changes_only_debugger_and_never_mutates_original(self):
        debugger = self.collect()
        sdk = self.root / 'original-sdk'
        prefix = 'toolchain/2027-6/'
        original = sdk / prefix / GDB
        original.parent.mkdir(parents=True)
        original.write_bytes(b'original debugger')
        (sdk / prefix / 'systemcore/compiler').write_bytes(b'original compiler')
        expected = inventory(sdk)
        with patch('installer_tooling.toolchain_packages.release_definition',
                   return_value=(None, {'install_prefix': prefix}, {'package': {'files': expected}})):
            candidate = stage_candidate(sdk, debugger, self.root / 'candidate')
            overlay = {prefix + name: record for name, record in inventory(debugger / 'payload').items()}
            self.assertEqual(inventory(candidate), expected | overlay)
            self.assertEqual(inventory(sdk), expected)
            self.assertEqual((candidate / prefix / GDB).read_bytes(), self.binary.read_bytes())
            # A handoff cannot gain arbitrary compiler files, even if its local
            # inventory is rewritten to describe them.
            (debugger / 'payload/systemcore/compiler').write_bytes(b'changed compiler')
            (debugger / 'inventory.json').write_text(json.dumps(inventory(debugger / 'payload')))
            with self.assertRaisesRegex(ValueError, 'unexpected or changed'):
                stage_candidate(sdk, debugger, self.root / 'rejected')
        self.assertFalse((self.root / 'rejected').exists())
        self.assertEqual(inventory(sdk), expected)

    def test_candidate_rejects_changed_original_and_forged_manifest(self):
        debugger = self.collect()
        sdk = self.root / 'original-sdk'
        (sdk / GDB).parent.mkdir(parents=True)
        (sdk / GDB).write_bytes(b'original debugger')
        expected = inventory(sdk)
        with patch('installer_tooling.toolchain_packages.release_definition',
                   return_value=(None, {}, {'package': {'files': expected}})):
            (sdk / GDB).write_bytes(b'changed debugger')
            with self.assertRaisesRegex(ValueError, 'Original compiler differs'):
                stage_candidate(sdk, debugger, self.root / 'rejected')
            (sdk / GDB).write_bytes(b'original debugger')
            path = debugger / 'payload' / BUILD_INFO
            info = json.loads(path.read_text())
            info['debugger_sha256'] = '0' * 64
            path.write_text(json.dumps(info))
            (debugger / 'inventory.json').write_text(json.dumps(inventory(debugger / 'payload')))
            with self.assertRaisesRegex(ValueError, 'identity differs'):
                stage_candidate(sdk, debugger, self.root / 'rejected')
        self.assertFalse((self.root / 'rejected').exists())

    def test_source_extraction_preserves_generated_file_timestamps(self):
        archive = self.sources / 'gdb-17.2.tar.gz'
        destination = self.root / 'source-extraction'
        utime = os.utime
        def windows_utime(path, times, **kwargs):
            if 'follow_symlinks' in kwargs:
                raise NotImplementedError('Windows Python 3.12 has no l-utimes')
            return utime(path, times)
        with patch('installer_tooling.gdb_rebuild.os.utime', side_effect=windows_utime):
            extract_source(archive, destination)
        self.assertEqual((destination / 'gdb-17.2/configure').stat().st_mtime, 0)
        self.assertEqual((destination / 'gdb-17.2/configure').read_bytes(), b'source')

    @unittest.skipIf(os.name == 'nt', 'POSIX source symlink contract')
    def test_source_link_timestamp_never_overwrites_target_timestamp(self):
        archive = self.root / 'source-with-link.tar'
        with tarfile.open(archive, 'w') as stream:
            target = tarfile.TarInfo('source/target')
            target.size, target.mtime = 6, 123
            stream.addfile(target, io.BytesIO(b'source'))
            link = tarfile.TarInfo('source/link')
            link.type, link.linkname, link.mtime = tarfile.SYMTYPE, 'target', 999
            stream.addfile(link)
        destination = self.root / 'source-with-link'
        extract_source(archive, destination)
        self.assertEqual((destination / 'source/target').stat().st_mtime, 123)
        self.assertTrue((destination / 'source/link').is_symlink())
