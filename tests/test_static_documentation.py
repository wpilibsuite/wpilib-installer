import io
import copy
import json
from pathlib import Path
import tarfile
import tempfile
import unittest

from installer_tooling.common import atomic_json, digest
from installer_tooling.payload import inventory
from installer_tooling.producer_recipe import generate
from installer_tooling.recipe_inventory import content_digest
from installer_tooling.static_documentation import (KINDS, MATHJAX, _normalize,
    normalize, import_legacy, package_inputs, release_definition)
from tools.check_static_documentation import audit


class StaticDocumentationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.definition = {'archive': {}, 'artifacts_member': 'artifacts.tar.gz', 'notices': {},
                           'normalization': {}, 'runtimes': {}, 'packages': {}}
        self.runtimes = {}
        for name, files in {
            'mathjax3': {'package/LICENSE': 'Fixture Apache notice', 'package/es5/tex-mml-chtml.js': '// runtime'},
            'mathjax4': {'package/LICENSE': 'Fixture Apache notice', 'package/tex-mml-chtml.js': '// runtime'},
            'mathjax4-font': {'package/package.json': json.dumps({'name': '@mathjax/mathjax-newcm-font', 'license': 'Apache-2.0'}),
                             'package/chtml.js': '// font', 'package/chtml/dynamic/font.js': '// data'},
        }.items():
            path = self.root / (name + '.tgz')
            self.tar(path, files)
            self.runtimes[name] = path
            self.definition['runtimes'][name] = self.record(path)
        for kind, (publisher, _) in KINDS.items():
            inputs = self.root / ('inputs-' + kind)
            inputs.mkdir()
            (inputs / 'index.html').write_text('<html><script defer="defer" src="' + MATHJAX[kind] + '"></script>'
                + ('<iframe src="https://www.youtube-nocookie.com/embed/example"></iframe>' if kind == 'guide' else '') + '</html>')
            (inputs / 'searchindex.js').write_text('// local search')
            self.definition['notices'][kind] = {'text': 'Fixture source notice'}
            self.definition['normalization'][kind] = {'mathjax_references': 1, 'video_links': int(kind == 'guide'),
                'rooted_links': 0, 'online_version_links': 0, 'unavailable_source_links': 0}
            output = self.root / ('expected-' + kind)
            _normalize(self.definition, kind, inputs, output, self.runtimes)
            self.definition['packages'][kind] = {
                'id': 'org.wpilib.docs.' + kind, 'publisher': publisher, 'name': kind,
                'version': '1.0.0', 'release_date': '2026-11-30', 'dependencies': {},
                'entry_point': 'documentation/' + kind + '/index.html', 'files': inventory(output),
                'license_sources': [{'path': 'documentation/' + kind + '/WPILib-Documentation-LICENSE.txt'}]}
        inner = self.root / 'inner.tar.gz'
        with tarfile.open(inner, 'w:gz') as archive:
            for kind, (_, prefix) in KINDS.items():
                archive.add(self.root / ('inputs-' + kind), arcname=prefix)
        self.legacy = self.root / 'legacy.tar.gz'
        with tarfile.open(self.legacy, 'w:gz') as archive:
            archive.add(inner, arcname='artifacts.tar.gz')
        self.definition['archive'] = self.record(self.legacy)
        self.lock = self.root / 'lock.json'
        self.save()

    def tar(self, path, files):
        with tarfile.open(path, 'w:gz') as archive:
            for name, text in files.items():
                data = text.encode()
                info = tarfile.TarInfo(name)
                info.size, info.mode = len(data), 0o644
                archive.addfile(info, io.BytesIO(data))

    def record(self, path):
        return {'url': path.as_uri(), 'size': path.stat().st_size, 'sha256': digest(path)}

    def save(self):
        atomic_json(self.lock, {'schema': 1, 'kind': 'wpilib-static-documentation-lock', 'releases': {'v1': self.definition}})

    def normalize(self, kind='guide'):
        return normalize(self.lock, 'v1', kind, self.root / ('inputs-' + kind), self.root / ('actual-' + kind),
                         self.root / 'cache', runtimes=self.runtimes, offline=True)

    def test_shared_release_expands_only_the_requested_site(self):
        cache = self.root / 'cache'
        cache.mkdir()
        for runtime in self.runtimes.values():
            (cache / digest(runtime)).write_bytes(runtime.read_bytes())
        for package in self.definition['packages'].values():
            package['content_sha256'] = content_digest(package.pop('files'))
        atomic_json(self.lock, {'schema': 2, 'kind': 'wpilib-static-documentation-lock',
                                'releases': {'v1': self.definition}})
        for kind in KINDS:
            output = self.root / ('actual-' + kind)
            receipt = generate(kind, self.lock, 'v1', 'linux-x64', self.root / ('inputs-' + kind),
                               output, cache, offline=True)
            definition, package = release_definition(receipt, 'v1', kind)
            self.assertEqual(set(definition['packages']), {kind})
            self.assertEqual(package['files'], inventory(output))

    def test_legacy_producer_equivalence_and_independent_publishers_on_every_target(self):
        for kind, (publisher, _) in KINDS.items():
            producer = self.normalize(kind)
            legacy = import_legacy(self.lock, 'v1', kind, self.root / ('legacy-' + kind), self.root / 'cache',
                                   archive=self.legacy, runtimes=self.runtimes, offline=True)
            self.assertEqual(inventory(producer), inventory(legacy))
            self.assertEqual(audit(legacy, kind)['pages'], 1)
            for target in ('linux-x64', 'windows-x64', 'macos-x64', 'macos-arm64'):
                spec = package_inputs(self.lock, 'v1', kind, target, legacy, self.root / (kind + '-' + target), revision=1)
                value = json.loads(spec.read_text())
                self.assertEqual(value['publisher'], publisher)
                self.assertEqual(len(value['packages']), 1)
                self.assertFalse(value['packages'][0]['dependencies'])
                self.assertEqual(value['packages'][0]['licenses'][0]['text'], 'Fixture source notice')
            page = (producer / 'documentation' / kind / 'index.html').read_text()
            self.assertNotIn(MATHJAX[kind], page)
            self.assertNotIn('<iframe', page)
            if kind == 'python':
                self.assertIn('fontPath: new URL', page)
            else:
                self.assertIn('internet connection required', page)

    def test_modified_site_is_not_promoted(self):
        (self.root / 'inputs-guide/index.html').write_text('changed')
        with self.assertRaises(ValueError):
            self.normalize()
        self.assertFalse((self.root / 'actual-guide').exists())

    def test_legacy_site_links_are_repaired_without_hiding_available_sources(self):
        guide = self.root / 'inputs-guide'
        (guide / '404.html').write_text('<a href="/en/latest/index.html">Home</a><a href="/en/2026/">Older</a>')
        self.definition['normalization']['guide'].update(rooted_links=1, online_version_links=1)
        output = self.root / 'repaired-guide'
        _normalize(self.definition, 'guide', guide, output, self.runtimes)
        page = (output / 'documentation/guide/404.html').read_text()
        self.assertIn('href="./index.html"', page)
        self.assertIn('href="https://docs.wpilib.org/en/2026/"', page)
        self.assertEqual(audit(output, 'guide')['pages'], 2)
        modules = self.root / 'inputs-python/_modules'
        modules.mkdir()
        (modules / 'index.html').write_text('<a href="missing.html">Native</a><a href="present.html">Python</a>')
        (modules / 'present.html').write_text('<html>Source</html>')
        self.definition['normalization']['python']['unavailable_source_links'] = 1
        output = self.root / 'unresolved-parent' / '..' / 'repaired-python'
        _normalize(self.definition, 'python', modules.parent, output, self.runtimes)
        output = output.resolve()
        page = (output / 'documentation/python/_modules/index.html').read_text()
        self.assertNotIn('href="missing.html"', page)
        self.assertIn('snapshot">Native</span>', page)
        self.assertIn('href="present.html"', page)
        self.assertEqual(audit(output, 'python')['pages'], 3)

    def test_same_version_cannot_change_between_release_snapshots(self):
        value = json.loads(self.lock.read_text())
        value['releases']['v2'] = copy.deepcopy(self.definition)
        value['releases']['v2']['packages']['python']['name'] = 'Changed'
        atomic_json(self.lock, value)
        with self.assertRaisesRegex(ValueError, 'Same-version'):
            release_definition(self.lock, 'v1', 'python')

    def test_corrupt_runtime_archive_is_rejected_before_extraction(self):
        self.runtimes['mathjax4'].write_bytes(b'bad runtime')
        with self.assertRaisesRegex(ValueError, 'Locked input differs'):
            self.normalize('python')
        self.assertFalse((self.root / 'actual-python').exists())

    def test_runtime_collision_and_input_links_fail(self):
        (self.root / 'inputs-guide/mathjax').mkdir()
        with self.assertRaisesRegex(ValueError, 'collides'):
            self.normalize()
        (self.root / 'inputs-guide/mathjax').rmdir()
        try:
            (self.root / 'inputs-guide/link').symlink_to(self.root / 'inputs-guide/index.html')
        except OSError:
            self.skipTest('Host cannot create symlinks')
        with self.assertRaises(ValueError):
            self.normalize()

    def test_workload_dependencies_and_foreign_owned_paths_are_rejected(self):
        package = self.definition['packages']['python']
        package['dependencies'] = {'org.robotpy.python': '*'}
        self.save()
        with self.assertRaises(ValueError):
            release_definition(self.lock, 'v1', 'python')
        package['dependencies'] = {}
        package['files']['runtime/python.exe'] = next(iter(package['files'].values()))
        self.save()
        with self.assertRaises(ValueError):
            release_definition(self.lock, 'v1', 'python')

    def test_audit_rejects_missing_local_and_remote_rendering_resources(self):
        root = self.root / 'expected-guide'
        page = root / 'documentation/guide/index.html'
        for content in ('<img src="missing.png">', '<script src="https://remote.example/runtime.js"></script>',
                        '<img src="../../../private.txt">'):
            page.write_text(content)
            with self.assertRaises(ValueError):
                audit(root, 'guide')
        page.write_text('<link rel="canonical" href="https://docs.example/page"><a href="https://docs.example/online">Online</a>')
        self.assertEqual(audit(root, 'guide')['pages'], 1)


if __name__ == '__main__':
    unittest.main()
