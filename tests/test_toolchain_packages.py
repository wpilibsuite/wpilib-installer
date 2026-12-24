"""Portable compiler normalization must preserve bytes and reject changed inputs."""
import copy
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import tarfile
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from installer_tooling.common import digest
from installer_tooling.gdb_rebuild import GDB, SOURCE_BUNDLE, BUILD_INFO
from installer_tooling.payload import inventory
from installer_tooling.recipe_inventory import content_digest
from installer_tooling.toolchain_notices import SEPARATOR
from installer_tooling.toolchain_packages import (
    COMPONENT, FIREWALL_ARCHIVE, FIREWALL_PREFIXES, _normalize_archive,
    normalize, package_inputs, prepare_notices, release_definition,
)


class ToolchainPackageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.cache = self.root / 'cache'
        self.cache.mkdir()
        # Deliberately store case-colliding names only inside archives, so this
        # fixture exercises the same path on case-insensitive Windows/macOS.
        header = bytearray(64)
        header[:6] = b'\x7fELF\x02\x01'
        header[18:20] = (62).to_bytes(2, 'little')
        self.compiler = 'systemcore/bin/aarch64-systemcore2027-linux-gnu-g++'
        self.files = {
            self.compiler: bytes(header),
            FIREWALL_PREFIXES[0] + '/xt_MARK.h': b'upper case',
            FIREWALL_PREFIXES[0] + '/xt_mark.h': b'lower case',
            'systemcore/include/stdio.h': b'standard headers',
        }
        self.raw = {n: {'type':'file', 'size':len(data), 'sha256':hashlib.sha256(data).hexdigest(),
                        'executable': n == self.compiler and os.name != 'nt'} for n,data in self.files.items()}
        self.archive = self.root / 'upstream.tgz'
        self.write_archive(self.archive)
        record = self.pin(self.archive)
        self.definition = {'archive':record, 'upstream_files':self.raw,
            'archived_files':sorted(n for n in self.files if n.startswith(FIREWALL_PREFIXES)),
            'additional_files':{}, 'legacy_sources':{},
            'package':{'id':COMPONENT, 'name':'Systemcore compiler', 'version':'14.3.0.1',
                       'dependencies':{}, 'release_date':'2026-11-28', 'executable':self.compiler}}
        aggregate = self.root / 'LICENSES.txt'
        aggregate.write_bytes(('LIMELIGHT SYSTEMCORE - OPEN SOURCE LICENSES\n\n'
            + SEPARATOR + '\nPACKAGE: sample\nVERSION: 1\nLICENSE: Example\n'
            + SEPARATOR + '\n\n--- LICENSE ---\nExample terms\n').encode('utf-8'))
        notice_record = self.pin(aggregate)
        supplemental = self.root / 'COPYING'
        supplemental.write_text('Additional compiler terms\n')
        self.notices = {'systemcore':{'source':notice_record, 'expected_unavailable':[]},
                        'supplemental':{'compiler/COPYING':self.pin(supplemental)}}
        notices = self.root / 'notices'
        prepare_notices(self.notices, notices, self.cache, offline=True)
        stage = self.root / 'staged'
        _normalize_archive(self.archive, self.definition, 'linux-x64', stage)
        self.definition['additional_files'] = inventory(notices) | {FIREWALL_ARCHIVE: inventory(stage)[FIREWALL_ARCHIVE]}
        self.lock = {'kind':'wpilib-systemcore-toolchain-lock', 'schema':1, 'notices':self.notices,
                     'releases':{'v1':{'source':{'commit':'a'*40}, 'targets':{'linux-x64':self.definition}}}}
        self.lock_path = self.root / 'lock.json'
        self.save()

    def pin(self, path):
        record = {'url':'https://example.invalid/' + path.name, 'size':path.stat().st_size, 'sha256':digest(path)}
        shutil.copyfile(path, self.cache / record['sha256'])
        return record

    def save(self):
        self.lock_path.write_text(json.dumps(self.lock))

    def write_archive(self, path, *, extra=None, changed=None, link=False, omit=None):
        with tarfile.open(path, 'w:gz') as tar:
            for name, data in self.files.items():
                if name == omit:
                    continue
                if name == changed:
                    data = b'X' * len(data)
                item = tarfile.TarInfo('./' + name)
                item.size = len(data)
                item.mode = 0o755 if self.raw[name]['executable'] else 0o644
                tar.addfile(item, io.BytesIO(data))
            if extra:
                item = tarfile.TarInfo(extra)
                if link:
                    item.type, item.linkname = tarfile.SYMTYPE, '../../outside'
                tar.addfile(item, io.BytesIO())

    def test_preserves_case_collisions_and_producer_handoff_without_network(self):
        output = self.root / 'normalized'
        with patch('installer_tooling.sdk_packages.cached_file', side_effect=AssertionError('network used')):
            normalize(self.lock_path, 'v1', 'linux-x64', output, self.cache, offline=True)
            spec = package_inputs(self.lock_path, 'v1', 'linux-x64', output, self.root / 'release', revision=1)
        definition = release_definition(self.lock_path, 'v1', 'linux-x64')[2]
        self.assertEqual(inventory(output), definition['package']['files'])
        with tarfile.open(output / FIREWALL_ARCHIVE) as tar:
            self.assertEqual(tar.getnames(), self.definition['archived_files'])
            for member in tar:
                self.assertEqual(tar.extractfile(member).read(), self.files[member.name])
                self.assertEqual((member.uid, member.gid, member.mtime), (0, 0, 0))
        data = json.loads(spec.read_text())
        self.assertEqual(data['publisher'], 'toolchains')
        self.assertEqual(data['packages'][0]['dependencies'], {})
        self.assertEqual(len(data['packages'][0]['licenses']), 2)
        self.assertEqual(inventory(spec.parent / COMPONENT), inventory(output))

    def test_versioned_installation_prefix_includes_compiler_and_notices(self):
        prefix = 'toolchain/2027-6/'
        files = release_definition(self.lock_path, 'v1', 'linux-x64')[2]['package']['files']
        expected = {prefix + name: record for name, record in files.items()}
        self.lock['schema'] = 2
        upstream = self.lock['releases']['v1']
        upstream['install_prefix'] = prefix
        self.definition['package'].update(
            executable=prefix + self.compiler, content_sha256=content_digest(expected)
        )
        self.save()
        output = normalize(self.lock_path, 'v1', 'linux-x64', self.root / 'normalized',
                           self.cache, offline=True)
        spec = package_inputs(self.lock_path, 'v1', 'linux-x64', output, self.root / 'release', revision=1)
        self.assertEqual(inventory(spec.parent / COMPONENT), expected)
        self.assertEqual(len(json.loads(spec.read_text())['packages'][0]['licenses']), 2)
        for invalid in ('../', 'toolchain/2027-6', 'toolchain/2027-6/../'):
            upstream['install_prefix'] = invalid
            self.save()
            with self.subTest(prefix=invalid), self.assertRaisesRegex(ValueError, 'prefix'):
                release_definition(self.lock_path, 'v1', 'linux-x64')

    def test_unexpected_duplicate_link_missing_and_changed_members_fail(self):
        for index, args in enumerate(({'extra':'systemcore/unexpected'}, {'extra':self.compiler},
                                     {'extra':'systemcore/link', 'link':True}, {'omit':self.compiler},
                                     {'changed':self.compiler}, {'extra':'../escape'})):
            with self.subTest(args=args):
                archive = self.root / f'bad-{index}.tgz'
                self.write_archive(archive, **args)
                self.definition['archive'] = self.pin(archive)
                self.save()
                output = self.root / f'bad-output-{index}'
                with self.assertRaises(ValueError):
                    normalize(self.lock_path, 'v1', 'linux-x64', output, self.cache, offline=True)
                self.assertFalse(output.exists())
        self.assertFalse((self.root / 'escape').exists())

    def test_case_collisions_outside_reviewed_archive_policy_fail(self):
        self.raw['systemcore/include/STDIO.h'] = dict(self.raw['systemcore/include/stdio.h'])
        self.save()
        with self.assertRaisesRegex(ValueError, 'Conflicting ownership'):
            release_definition(self.lock_path, 'v1', 'linux-x64')

    def test_changed_archive_policy_or_same_version_definition_fails(self):
        self.definition['archived_files'].pop()
        self.save()
        with self.assertRaisesRegex(ValueError, 'archive policy'):
            release_definition(self.lock_path, 'v1', 'linux-x64')
        self.definition['archived_files'] = sorted(n for n in self.files if n.startswith(FIREWALL_PREFIXES))
        self.lock['releases']['v2'] = copy.deepcopy(self.lock['releases']['v1'])
        self.lock['releases']['v2']['source']['commit'] = 'b'*40
        self.save()
        with self.assertRaisesRegex(ValueError, 'Same-version'):
            release_definition(self.lock_path, 'v1', 'linux-x64')

    def test_changed_producer_payload_is_never_packaged(self):
        output = self.root / 'normalized'
        normalize(self.lock_path, 'v1', 'linux-x64', output, self.cache, offline=True)
        (output / self.compiler).write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'differ from the lock'):
            package_inputs(self.lock_path, 'v1', 'linux-x64', output, self.root / 'release', revision=1)
        self.assertFalse((self.root / 'release').exists())

    def test_legacy_zip_uses_same_portable_normalization(self):
        archive = self.root / 'artifacts.zip'
        with zipfile.ZipFile(archive, 'w') as output:
            for name, data in self.files.items():
                output.writestr(name, data)
            output.writestr('unrelated/java.jar', b'not owned')
        definition = copy.deepcopy(self.definition)
        for record in definition['upstream_files'].values():
            record['executable'] = False
        output = self.root / 'windows'
        _normalize_archive(archive, definition, 'windows-x64', output, legacy=True)
        self.assertEqual((output / self.compiler).read_bytes(), self.files[self.compiler])
        self.assertFalse((output / 'unrelated').exists())
        with tarfile.open(output / FIREWALL_ARCHIVE) as tar:
            self.assertEqual(tar.getnames(), definition['archived_files'])


    def debugger_fixture(self):
        self.files[GDB] = b'original debugger'
        self.raw[GDB] = {'type':'file', 'size':len(self.files[GDB]),
                         'sha256':hashlib.sha256(self.files[GDB]).hexdigest(),
                         'executable':os.name != 'nt'}
        self.write_archive(self.archive)
        self.definition['archive'] = self.pin(self.archive)
        # Preserve the original version alongside the new recipe.
        replacement = copy.deepcopy(self.definition)
        replacement['package']['version'] = '14.3.0.2'
        payload = self.root / 'debugger'
        for name, content in ((GDB, b'corrected debugger'), (SOURCE_BUNDLE, b'corresponding sources'),
                              (BUILD_INFO, b'build provenance')):
            path = payload / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
            path.chmod(0o755 if name == GDB else 0o644)
        replacement['debugger_files'] = inventory(payload)
        self.lock['releases']['v2'] = {'source':{'commit':'a'*40, 'tag':'v1'},
                                      'targets':{'linux-x64':replacement}}
        self.save()
        return payload, replacement

    def test_locked_debugger_producer_and_legacy_paths_match(self):
        payload, replacement = self.debugger_fixture()
        outer = self.root / 'legacy.tar.gz'
        with tarfile.open(outer, 'w:gz') as stream:
            member = tarfile.TarInfo('artifacts.tar.gz')
            member.size = self.archive.stat().st_size
            with self.archive.open('rb') as source:
                stream.addfile(member, source)
        replacement['legacy_sources']['legacy'] = {'archive':self.pin(outer), 'artifacts_member':'artifacts.tar.gz'}
        self.save()
        with patch('installer_tooling.sdk_packages.cached_file', side_effect=AssertionError('network used')):
            producer = normalize(self.lock_path, 'v2', 'linux-x64', self.root / 'producer', self.cache,
                                 offline=True, debugger_inputs=payload)
            legacy = normalize(self.lock_path, 'v2', 'linux-x64', self.root / 'legacy', self.cache,
                               offline=True, debugger_inputs=payload, legacy_release='legacy')
            spec = package_inputs(self.lock_path, 'v2', 'linux-x64', producer, self.root / 'release', revision=2)
        self.assertEqual(inventory(producer), inventory(legacy))
        self.assertEqual((producer / GDB).read_bytes(), b'corrected debugger')
        self.assertEqual((producer / self.compiler).read_bytes(), self.files[self.compiler])
        package = json.loads(spec.read_text())['packages'][0]
        self.assertEqual(package['version'], '14.3.0.2')
        self.assertEqual(package['upstream']['tag'], 'v1')
        self.assertEqual(package['upstream']['debugger_files'], inventory(payload))
        original = release_definition(self.lock_path, 'v1', 'linux-x64')[2]['package']
        self.assertEqual(original['version'], '14.3.0.1')
        self.assertEqual(original['files'][GDB], self.raw[GDB])

    def test_debugger_inputs_are_required_exactly_and_reverified(self):
        payload, _ = self.debugger_fixture()
        for tag, supplied in (('v2', None), ('v1', payload)):
            with self.subTest(tag=tag), self.assertRaisesRegex(ValueError, 'exactly when'):
                normalize(self.lock_path, tag, 'linux-x64', self.root / 'rejected', self.cache,
                          offline=True, debugger_inputs=supplied)
        (payload / GDB).write_bytes(b'changed debugger')
        with self.assertRaisesRegex(ValueError, 'locked replacement'):
            normalize(self.lock_path, 'v2', 'linux-x64', self.root / 'rejected', self.cache,
                      offline=True, debugger_inputs=payload)
        self.assertFalse((self.root / 'rejected').exists())

    def test_debugger_cannot_hide_corrupt_upstream_or_replace_compiler(self):
        payload, replacement = self.debugger_fixture()
        self.write_archive(self.archive, changed=GDB)
        replacement['archive'] = self.pin(self.archive)
        self.save()
        with self.assertRaisesRegex(ValueError, 'member content differs'):
            normalize(self.lock_path, 'v2', 'linux-x64', self.root / 'rejected', self.cache,
                      offline=True, debugger_inputs=payload)
        self.assertFalse((self.root / 'rejected').exists())
        replacement['debugger_files'][self.compiler] = replacement['debugger_files'].pop(GDB)
        self.save()
        with self.assertRaisesRegex(ValueError, 'Invalid locked Linux debugger'):
            release_definition(self.lock_path, 'v2', 'linux-x64')

    def test_debugger_revision_cannot_redefine_original_version(self):
        _, replacement = self.debugger_fixture()
        replacement['package']['version'] = '14.3.0.1'
        self.save()
        with self.assertRaisesRegex(ValueError, 'Same-version'):
            release_definition(self.lock_path, 'v2', 'linux-x64')


if __name__ == '__main__':
    unittest.main()
