import hashlib
import io
import json
from pathlib import Path
import struct
import tarfile
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from tools.manager_native_assets import asset_identity, collect
from tools.rebuild_ifw import MODULES, framework_options, prepare, qt_options


def universal(payload=b'code', signature=b'original'):
    """Two independent dylib slices with a synthetic trailing signature."""
    entries = []
    slices = []
    for cpu in (0x1000007, 0x100000c):
        header = struct.pack('<8I', 0xfeedfacf, cpu, 0, 6, 2, 88, 0, 0)
        linkedit = struct.pack('<II16sQQQQIIII', 0x19, 72, b'__LINKEDIT', 0, len(signature),
                               120 + len(payload), len(signature), 0, 0, 0, 0)
        cmd = struct.pack('<IIII', 0x1d, 16, 120 + len(payload), len(signature))
        data = header + linkedit + cmd + payload + signature
        entries.append(struct.pack('>5I', cpu, 0, 48 + sum(map(len, slices)), len(data), 0))
        slices.append(data)
    return struct.pack('>II', 0xcafebabe, 2) + b''.join(entries + slices)


class NativeLibraryTests(unittest.TestCase):
    def test_dylib_attribution_survives_signing_but_not_code_changes(self):
        a = asset_identity(universal(), 'osx')
        self.assertEqual(a, asset_identity(universal(signature=b'local signing bytes'), 'osx'))
        self.assertNotEqual(a, asset_identity(universal(payload=b'edit'), 'osx'))
        self.assertNotEqual(asset_identity(b'original', 'win-x64'), asset_identity(b'edited', 'win-x64'))

    def test_invalid_signature_extent_or_architecture_fails(self):
        for position in (4, 8, 48 + 32 + 40, 48 + 32 + 72 + 8):
            data = bytearray(universal())
            data[position] ^= 1
            with self.subTest(offset=position), self.assertRaises(ValueError):
                asset_identity(data, 'osx')

    def test_archive_must_match_the_resolved_package(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            package = root / 'pkg'
            package.mkdir()
            with zipfile.ZipFile(package / 'test.nupkg', 'w') as archive:
                archive.writestr('runtimes/linux-x64/native/libSkiaSharp.so', b'changed')
            with self.assertRaisesRegex(ValueError, 'Archive does not match'):
                collect(root, [{'id': 'SkiaSharp.NativeAssets.Linux', 'path': 'pkg', 'archive_sha512': '0' * 128}])


class WorkerBuildTests(unittest.TestCase):
    def test_macos_uses_only_xz_headers_from_the_build_host(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict('os.environ', XZ_INCLUDE_DIR=tmp):
            with self.assertRaisesRegex(ValueError, 'lzma.h'):
                framework_options(Path('work'), 'Darwin', '3')
            (Path(tmp) / 'lzma.h').touch()
            args = framework_options(Path('work'), 'Darwin', '3')
            self.assertIn('INCLUDEPATH+=' + tmp, args)
            self.assertIn('QMAKE_APPLE_DEVICE_ARCHS=x86_64 arm64', args)
            self.assertFalse(any('LIBS' in arg or '-L' in arg for arg in args))

    def test_linux_worker_uses_only_headless_plugins_and_static_bzip2(self):
        args = framework_options(Path("work"), "Linux", "4")
        self.assertIn("QTPLUGIN.platforms=qminimal qoffscreen", args)
        self.assertIn("IFW_BZIP2_LIBRARY=/usr/lib/x86_64-linux-gnu/libbz2.a", args)

    def test_qt_configuration_preserves_static_runtime_and_universal_macos(self):
        for host in ('Linux', 'Darwin', 'Windows'):
            opts = qt_options(Path('local'), host)
            self.assertIn(','.join(MODULES), opts)
            self.assertIn('-static', opts)
            self.assertIn('-DQT_GENERATE_SBOM=ON', opts)
            self.assertEqual('-static-runtime' in opts, host == 'Windows')
            self.assertEqual('-DCMAKE_OSX_ARCHITECTURES=x86_64;arm64' in opts, host == 'Darwin')

    def test_source_archives_are_pinned_before_extraction_and_revision_checked(self):
        def source(name, records):
            path = root / name
            with tarfile.open(path, 'w') as archive:
                for file, data in records.items():
                    item = tarfile.TarInfo('tree/' + file)
                    item.size = len(data)
                    archive.addfile(item, io.BytesIO(data))
            return dict(source_archive=dict(url='https://example.invalid/' + name,
                                            sha256=hashlib.sha256(path.read_bytes()).hexdigest()))

        with tempfile.TemporaryDirectory() as tmp, patch('platform.system', return_value='Linux'):
            root = Path(tmp)
            qt = source('qt.tar', {m + '/.tag': b'b' * 40 for m in MODULES})
            qt['version'] = '6.9.3'
            worker = source('ifw.tar', {'.tag': b'a' * 40})
            worker['commit'] = 'a' * 40
            with patch('tools.rebuild_ifw.inputs', return_value=(worker, qt, [])):
                prepare(root, root, root / 'work')
                self.assertEqual(json.loads((root / 'work/inputs.json').read_bytes())['ifw'], 'a' * 40)
                worker['commit'] = 'c' * 40
                with self.assertRaisesRegex(ValueError, 'revision'):
                    prepare(root, root, root / 'wrong-revision')
                (root / 'qt.tar').write_bytes(b'corrupt')
                with self.assertRaisesRegex(ValueError, 'Invalid source'):
                    prepare(root, root, root / 'bad')
                self.assertFalse((root / 'bad').exists())


class WorkerDistributionTests(unittest.TestCase):
    def test_release_cannot_use_prebuilt_ifw(self):
        from tools.collect_ifw_notices import collect as notices

        with tempfile.TemporaryDirectory() as tmp, patch('subprocess.run') as run:
            root = Path(tmp)
            with self.assertRaises(FileNotFoundError):
                notices(root, root / 'notices', require_source_build=True)
            run.assert_not_called()

    def test_transfer_binds_archives_module_tags_tools_and_sboms(self):
        from tools.worker_distribution import MODULE_REVISIONS, PROGRAMS, ROOT, inputs, stage, verify

        for system in ('Linux', 'Windows', 'Darwin'):
            with self.subTest(system=system), patch('platform.system', return_value=system), tempfile.TemporaryDirectory() as tmp:
                work = Path(tmp)
                output = work / 'transfer'
                worker, qt, native = inputs(ROOT)
                receipt = {
                    'ifw': worker['commit'], 'qt': qt['version'], 'modules': MODULE_REVISIONS,
                    'configure': ['-static'], 'qmake': ['setting'],
                    'archives': {r['source_archive']['url']: r['source_archive']['sha256']
                                 for r in [worker, qt, *native]},
                    'binaries': {},
                }
                (work / 'bzip2-version').write_text('1.0.8-5ubuntu0.1')
                (work / 'ifw/bin').mkdir(parents=True)
                (work / 'qt/sbom').mkdir(parents=True)
                for module in MODULE_REVISIONS:
                    name = module + '-' + qt['version']
                    (work / 'qt/sbom' / (name + '.spdx')).write_text('DocumentName: ' + name + '\n')
                suffix = '.exe' if system == 'Windows' else ''
                for name in PROGRAMS:
                    (work / 'ifw/bin' / (name + suffix)).write_bytes(name.encode())
                    receipt['binaries'][name] = hashlib.sha256(name.encode()).hexdigest()
                (work / 'worker-build.json').write_text(json.dumps(receipt))
                stage(work, output)
                record = verify(output)
                for field in ('modules', 'archives'):
                    wrong = {**record, field: {}}
                    (output / 'worker-build.json').write_text(json.dumps(wrong))
                    with self.assertRaises(ValueError):
                        verify(output)
                (output / 'worker-build.json').write_text(json.dumps(record))
                for path in [output / 'bin' / ('binarycreator' + suffix), next((output / 'sbom').iterdir())]:
                    original = path.read_bytes()
                    path.write_bytes(b'changed')
                    with self.assertRaisesRegex(ValueError, 'differs'):
                        verify(output)
                    path.write_bytes(original)
