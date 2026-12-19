import hashlib
import io
import json
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from tools.fetch_manager_sources import inputs, normalize_gitiles, populate
from tools.graphics_sources import check_deps
from tools.manager_kit import TOOLS, check_package_notices, compiler_id, package_index, release_checks
from tools.prepare_manager_sources import select_recipes, upstream_name
from tools.relink_manager import bootstrap_bytes, embedded, pack, payloads, unpack


def archive(**files):
    data = io.BytesIO()
    with zipfile.ZipFile(data, 'w') as z:
        for name, content in files.items():
            z.writestr(name, content)
    return data.getvalue()


def sha(data):
    return hashlib.sha256(data).hexdigest()


class RecipeTests(unittest.TestCase):
    def test_release_checks_only_prebuilt_workers_need_additional_provenance(self):
        current = release_checks(True)
        self.assertEqual(len(current), 2)
        self.assertIn('relinking', current[0])
        self.assertIn('both replicas', current[1])
        legacy = release_checks(False)
        self.assertIn('prebuilt Qt/IFW', legacy[0])
        self.assertEqual(legacy[1:], current)

    def test_kit_verifies_original_and_supplemental_notices(self):
        package = dict(path='example/1', notice_files=['LICENSE', 'THIRD-PARTY-NOTICES.txt'],
                       files={'LICENSE': 'abc', 'THIRD-PARTY-NOTICES.txt': 'def', 'upstream-source/LICENSE': 'ghi'},
                       source_notices=[dict(path='upstream-source/LICENSE', sha256='ghi')])
        files = {'notices/nuget-notices/example/1/' + name: {'sha256': digest}
                 for name, digest in package['files'].items()}
        check_package_notices([package], files)
        for name in package['files']:
            incomplete = dict(package['files'])
            del incomplete[name]
            with self.assertRaisesRegex(ValueError, 'notice hash'):
                check_package_notices([dict(package, files=incomplete)], files)
        for name in files:
            for replacement in ({}, {'sha256': 'wrong'}):
                with self.assertRaisesRegex(ValueError, 'notice'):
                    check_package_notices([package], {**files, name: replacement})

    def test_graphics_sources_resolve_and_match_platform(self):
        sources = json.loads((TOOLS / 'manager-dependencies.json').read_bytes())['sources']
        records = {entry['revision']: entry for entry in sources}
        parents = {entry['component']: entry['dependencies'] for entry in sources if 'dependencies' in entry}
        self.assertEqual(len(parents['mono/skia']), 15)
        self.assertEqual(len(parents['AvaloniaUI/angle']), 8)
        for target in ('linux-x64', 'windows-x64', 'macos-arm64', 'macos-x64'):
            available = {item['file'] for item in inputs(target)}
            for parent, deps in parents.items():
                for revision in deps.values():
                    entry = records[revision]
                    self.assertTrue(entry['notices'])
                    self.assertEqual(entry['file'] in available, target == 'windows-x64' or parent == 'mono/skia')

    def test_deps_pins_reject_changed_revisions_and_unmapped_skia_trees(self):
        rev = 'd' * 40
        skia = '  "third_party/externals/zlib" : "https://example.org/zlib@' + rev + '",'
        angle = "  'third_party/zlib': {\n    'url': Var('chromium_git') + '/zlib@" + rev + "',"
        for project, path, text in [('mono/skia', 'third_party/externals/zlib', skia),
                                    ('AvaloniaUI/angle', 'third_party/zlib', angle)]:
            check_deps(project, text, {path: rev})
            with self.assertRaises(ValueError):
                check_deps(project, text, {path: 'b' * 40})
        with self.assertRaises(ValueError):
            check_deps('mono/skia', skia, {})

    def test_gitiles_normalization_preserves_bytes_and_modes_without_download_time(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            def normalize(t, data, name='build'):
                with tarfile.open(root / 'in.gz', 'w:gz') as archive:
                    item = tarfile.TarInfo(name)
                    item.size, item.mode, item.mtime = len(data), 0o755, t
                    archive.addfile(item, io.BytesIO(data))
                normalize_gitiles(root / 'in.gz', root / 'out.tar', 10240)
                return (root / 'out.tar').read_bytes()
            first = normalize(10.11, b'original')
            self.assertEqual(first, normalize(12.22, b'original'))
            with tarfile.open(root / 'out.tar') as archive:
                self.assertEqual(archive.getmember('build').mode, 0o755)
                self.assertEqual(archive.extractfile('build').read(), b'original')
            self.assertNotEqual(first, normalize(10.11, b'changed'))
            with self.assertRaises(ValueError):
                normalize(10, b'outside', '../outside')

    def test_public_zip_offers_source_and_preserves_original_license_texts(self):
        from tools.build_client import public_notices, zip_tree

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            output = root / 'download'
            output.mkdir()
            (output / 'WPILib-LICENSE.txt').write_bytes(public_notices())
            zip_tree(output, root / 'application.zip')
            with zipfile.ZipFile(root / 'application.zip') as z:
                text = z.read('WPILib-LICENSE.txt')
            offer = text.split((TOOLS.parent / 'LICENSE.md').read_bytes(), 1)[0]
            for phrase in (b'manager-sources.zip', b'KD Tools', b'GNU Library General Public License version 2',
                           b'GNU Lesser General Public License version 3', b'relink', b'reverse engineer'):
                self.assertIn(phrase, offer)
            for file in ('LICENSE.md', 'client/vendor/ifw-notices/06-LICENSE.GPL3-EXCEPT.txt',
                         'client/vendor/ifw-notices/08-LICENSE.LGPL.txt',
                         'client/vendor/qt-notices/qtbase/LICENSES/LGPL-3.0-only.txt'):
                self.assertIn((TOOLS.parent / file).read_bytes(), text)

    def test_target_fetches_only_relevant_worker_and_platform_inputs(self):
        for target in ('windows-x64', 'linux-x64', 'macos-arm64', 'macos-x64'):
            entries = list(inputs(target))
            self.assertEqual(len([e for e in entries if e['file'].endswith('.nupkg')]), 1)
            self.assertEqual(any(e['file'].startswith('zlib-') for e in entries), target == 'windows-x64')
            self.assertEqual(any(e.get('format') == 'common-license' for e in entries), target == 'linux-x64')
            self.assertEqual(any(e.get('format') == 'git-coin-tar' for e in entries), not target.startswith('macos-'))

    def test_current_worker_revisions_have_sources_and_build_instructions(self):
        lock = json.loads((TOOLS.parent / 'client/vendor/ifw-notices/source-lock.json').read_bytes())
        recipes = json.loads((TOOLS / 'manager-source-recipes.json').read_bytes())
        for platform in ('Linux', 'Windows', 'Darwin'):
            worker = lock.get('platform_sources', {}).get(platform, lock)
            worker = dict(worker, reported_qt_version=lock['qt']['version'])
            required = select_recipes(recipes, worker, require_instructions=True)
            snapshot = 'ifw-' + worker['commit'] + '.tar.gz'
            self.assertIn(snapshot, [r['file'] for r in required])
            if platform == 'Darwin':
                old = dict(worker['source_archive'], url='https://example.org/' + worker['commit'])
                self.assertEqual(upstream_name(old, required), snapshot)
            source_only = [r for r in required if not r['file'].startswith('ifw-coin-')]
            for wrong in [source_only, required + required[:1], required[:1]]:
                with self.assertRaises(ValueError):
                    select_recipes(dict(recipes, sources=wrong), worker, require_instructions=True)

    def test_runtime_packs_and_graphics_revisions_resolve(self):
        lock = json.loads((TOOLS / 'manager-dependencies.json').read_bytes())
        sources = {s['revision']: s['component'] for s in lock['sources']}
        self.assertEqual(set(lock['runtime_packs']), {'linux-x64', 'windows-x64', 'macos-arm64', 'macos-x64'})
        for target, pack_record in lock['runtime_packs'].items():
            self.assertEqual(sources[pack_record['revision']], 'dotnet/dotnet')
            self.assertIn(pack_record['id'].split('.')[-1], compiler_id(target))
            self.assertTrue({'LICENSE.TXT', 'THIRD-PARTY-NOTICES.TXT'} <= pack_record['notices'].keys())
        for source in lock['sources']:
            if source['component'] == 'mono/SkiaSharp':
                self.assertEqual(sources[source['externals/skia']], 'mono/skia')
            if source['component'] == 'mono/skia':
                self.assertEqual(sources[source['third_party/externals/harfbuzz']], 'harfbuzz/harfbuzz')
        names = [r['file'] for r in inputs()]
        self.assertEqual(len(names), len(set(names)))

    def test_cache_rejects_substitutions_without_network(self):
        entry = dict(file='sample', sha256=sha(b'abc'), size=3)
        with tempfile.TemporaryDirectory() as tmp, patch('subprocess.run') as network:
            cache = Path(tmp)
            for content in (None, b'bad', b'abcd', b'abc'):
                if content:
                    (cache / 'sample').write_bytes(content)
                if content == b'abc':
                    populate(cache, [entry], cache, offline=True)
                else:
                    with self.assertRaises(ValueError):
                        populate(cache, [entry], cache, offline=True)
            network.assert_not_called()

    def test_attribution_requires_hash_source_and_notice(self):
        component = {'name': 'A', 'version': '1', 'bom-ref': 'pkg:nuget/A@1',
                     'hashes': [{'alg': 'SHA-512', 'content': 'abc'}]}
        package = dict(id='A', version='1', sha512='abc', archive_sha512='archive', needs_source_notice_review=False,
                       notice_files=['LICENSE'], source_notices=[], repository={'commit': 'abc'},
                       license='MIT', path='a/1')
        records = {'abc': {'file': 'a.tar'}}
        bom = {'components': [component]}
        self.assertEqual(package_index(bom, [package], records)['A']['source'], 'dependencies/a.tar')
        for packages in [[], [dict(package, sha512='def')], [dict(package, notice_files=[])],
                         [package, package], [dict(package, repository={'commit': 'def'})]]:
            with self.assertRaises(ValueError):
                package_index(bom, packages, records)


class RelinkTests(unittest.TestCase):
    def test_embedded_bootstrap_preserves_nested_json_and_native_line_endings(self):
        for ending in (b'', b'\n', b'\r\n'):
            text = json.dumps({'archive_policy': {'nested': '}'}, 'target': 'linux-x64'}, indent=2)
            original = text.encode().replace(b'\n', ending or b'\n') + ending
            app = b'other' + original + b'PK'
            self.assertEqual(bootstrap_bytes(app, sha(original)), original)
            with self.assertRaisesRegex(ValueError, 'bootstrap'):
                bootstrap_bytes(app, sha(original.replace(b'nested', b'changed')))

    def test_recovers_only_unambiguous_embedded_archives(self):
        worker = archive(engine=b'worker')
        data = b'native' + archive(other=b'other') + worker + b'suffix'
        self.assertEqual(embedded(data, 'engine'), worker)
        for wrong in [worker[:-1], data + worker, archive(other=b'worker')]:
            with self.assertRaises(ValueError):
                embedded(wrong, 'engine')

    def test_application_inventory_and_bootstrap_must_match(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bootstrap = b'{"archive_policy":{}}\n'
            client = b'client' + bootstrap + archive(**{'engine.exe': b'worker'})
            launcher = b'public' + archive(**{'wpilib-client.exe': client})
            app = root / 'manager-application.zip'
            app.write_bytes(archive(**{'WPILibManager.exe': launcher}))
            bom = root / 'manager-sbom.cdx.json'
            build = {'externalParameters': {'target': 'windows-x64'},
                     'resolvedDependencies': [{'name': 'bootstrap.json', 'digest': {'sha256': sha(bootstrap)}}]}

            def evidence(marker, registry):
                build['resolvedDependencies'][0]['digest']['sha256'] = sha(registry)
                components = [{'type': 'file', 'bom-ref': key, 'hashes': [{'content': sha(value)}]}
                              for key, value in [('private:wpilib-client.exe', client), ('worker:engine.exe', marker)]]
                bom.write_text(json.dumps({'components': components}))
                subjects = [{'name': p.name, 'digest': {'sha256': sha(p.read_bytes())}} for p in (app, bom)]
                (root / 'manager-provenance.json').write_text(json.dumps(
                    {'subject': subjects, 'predicate': {'buildDefinition': build}}))

            evidence(b'worker', bootstrap)
            self.assertEqual(payloads(app, root, root), 'windows-x64')
            self.assertEqual((root / 'bootstrap.json').read_bytes(), bootstrap)
            evidence(b'substitution', bootstrap)
            with self.assertRaisesRegex(ValueError, 'modified resource'):
                payloads(app, root, root)
            evidence(b'worker', b'other')
            with self.assertRaisesRegex(ValueError, 'bootstrap'):
                payloads(app, root, root)

    def test_kit_hash_checked_before_creating_work_tree(self):
        with tempfile.TemporaryDirectory() as tmp:
            kit = Path(tmp).resolve()
            (kit / 'item').write_bytes(b'new')
            (kit / 'manifest.json').write_text(json.dumps({'files': {'item': {'sha256': sha(b'old')}}}))
            with self.assertRaisesRegex(ValueError, 'mismatch'):
                unpack(kit, kit / 'app.zip', kit / 'work')
            self.assertFalse((kit / 'work').exists())

    def test_launcher_payload_keeps_library_replacement(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            private = work / 'private'
            private.mkdir()
            (private / 'example.so').write_bytes(b'modified')
            pack(private, work / 'application.zip')
            with zipfile.ZipFile(work / 'application.zip') as z:
                self.assertEqual(z.read('example.so'), b'modified')
