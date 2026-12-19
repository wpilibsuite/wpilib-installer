"""Documentation recipe security and producer/legacy equivalence contracts."""
import io
import json
from pathlib import Path
import tarfile
import tempfile
import unittest

from installer_tooling.common import atomic_json, digest
from installer_tooling.documentation_packages import (
    KINDS, RUNTIME_PARTS, MATHJAX_URL, _normalize, import_legacy, normalize,
    package_inputs, release_definition,
)
from installer_tooling.payload import inventory
from installer_tooling.release_archive import extract
from installer_tooling.sdk_packages import release_tar


class DocumentationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name); self.inputs = self.root / 'inputs'; self.inputs.mkdir()
        self.runtime = self.root / 'mathjax.tgz'
        with tarfile.open(self.runtime, 'w:gz') as tar:
            for name in sorted(RUNTIME_PARTS):
                leaf = name if name in ('LICENSE', 'MathJax.js') else name + '/fixture.txt'
                data = b'Test runtime notice' if name == 'LICENSE' else b'Fixture runtime'
                info = tarfile.TarInfo('package/' + leaf); info.size = len(data); info.mode = 0o644
                tar.addfile(info, io.BytesIO(data))
        for kind in KINDS:
            directory = self.inputs / 'documentation' / kind; directory.mkdir(parents=True)
            (directory / 'index.html').write_bytes(b'<html><script src="' + MATHJAX_URL + b'"></script></html>' if kind == 'cpp' else b'<html>Java API</html>')
        texts = {'LICENSE.md': 'Fixture license\n', 'ThirdPartyNotices.txt': 'Fixture notice\n'}
        for name, text in texts.items(): (self.inputs / name).write_bytes(text.encode())
        definition = {'source': {'repository': 'https://example.test/source', 'commit': 'a'*40},
                      'texts': texts, 'mathjax': self.record(self.runtime), 'mathjax_references': 1,
                      'archive': {}, 'artifacts_member': 'artifacts.tar.gz', 'packages': []}
        self.normalized = self.root / 'expected'
        _normalize(definition, self.inputs, self.normalized, self.runtime)
        files = inventory(self.normalized)
        for kind in KINDS:
            prefix = f'documentation/{kind}/'
            definition['packages'].append({'id': 'org.wpilib.docs.' + kind, 'name': kind + ' API',
                'version': '1.0.0', 'release_date': '2026-01-01', 'dependencies': {},
                'entry_point': prefix + 'index.html', 'license_sources': [{'path': prefix + 'WPILib-LICENSE.md'}],
                'files': {n:r for n,r in files.items() if n.startswith(prefix)}})
        inner = self.root / 'artifacts.tar.gz'
        with tarfile.open(inner, 'w:gz') as tar:
            tar.add(self.inputs / 'documentation', arcname='documentation')
        self.legacy = self.root / 'legacy.tar.gz'
        with tarfile.open(self.legacy, 'w:gz') as tar: tar.add(inner, arcname='artifacts.tar.gz')
        definition['archive'] = self.record(self.legacy)
        self.definition = definition
        self.lock = self.root / 'lock.json'; self.cache = self.root / 'cache'
        self.save()

    def record(self, path):
        return {'url': path.as_uri(), 'size': path.stat().st_size, 'sha256': digest(path)}

    def save(self):
        atomic_json(self.lock, {'schema': 1, 'kind': 'wpilib-api-documentation-lock', 'releases': {'v1': self.definition}})

    def normalize(self, output='actual'):
        return normalize(self.lock, 'v1', self.inputs, self.root / output, self.cache,
                         mathjax_archive=self.runtime, offline=True)

    def test_legacy_matches_producer_and_handoff(self):
        producer = self.normalize()
        imported = import_legacy(self.lock, 'v1', self.root / 'legacy-inputs', self.cache,
                                 archive=self.legacy, mathjax_archive=self.runtime, offline=True)
        self.assertEqual(inventory(producer), inventory(imported))
        self.assertNotIn(MATHJAX_URL, (producer / 'documentation/cpp/index.html').read_bytes())
        self.assertIn(b'mathjax/MathJax.js', (producer / 'documentation/cpp/index.html').read_bytes())
        # Identical neutral payloads can populate any supported platform feed.
        for target in ('linux-x64', 'windows-x64', 'macos-x64', 'macos-arm64'):
            spec = package_inputs(self.lock, 'v1', target, imported, self.root / target, revision=1)
            result = json.loads(spec.read_text()); self.assertTrue(result['requires_composition'])
            self.assertTrue(all(not p['dependencies'] and p['licenses'] for p in result['packages']))
        spec = self.root / 'linux-x64/spec.json'
        extract(release_tar(spec, self.root / 'release.tar'), self.root / 'handoff')
        self.assertEqual(inventory(spec.parent), inventory(self.root / 'handoff'))

    def test_changed_html_is_not_promoted(self):
        (self.inputs / 'documentation/java/index.html').write_text('changed')
        with self.assertRaisesRegex(ValueError, 'reviewed installed layout'): self.normalize()
        self.assertFalse((self.root / 'actual').exists())

    def test_unknown_mathjax_url_needs_review(self):
        (self.inputs / 'documentation/cpp/index.html').write_bytes(b'<script src="https://new.example/MathJax.js"></script>')
        with self.assertRaisesRegex(ValueError, 'MathJax references'): self.normalize()
        self.assertFalse((self.root / 'actual').exists())

    def test_downloaded_notices_match_both_documentation_payloads(self):
        self.definition['notice_sha256'] = {
            name: digest(self.inputs / name) for name in self.definition.pop('texts')
        }
        self.save()
        self.assertEqual(inventory(self.normalize()), inventory(self.normalized))
        (self.inputs / 'ThirdPartyNotices.txt').write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'license differs'):
            self.normalize('bad')
        self.assertFalse((self.root / 'bad').exists())

    def test_runtime_and_license_are_verified(self):
        original = self.runtime.read_bytes(); self.runtime.write_bytes(original + b'changed')
        with self.assertRaises(ValueError): self.normalize()
        self.runtime.write_bytes(original)
        (self.inputs / 'LICENSE.md').write_text('changed terms')
        with self.assertRaisesRegex(ValueError, 'license differs'): self.normalize()
        self.assertFalse((self.root / 'actual').exists())

    def test_unexpected_files_and_links_are_rejected(self):
        path = self.inputs / 'documentation/cpp/extra.txt'; path.write_text('extra')
        with self.assertRaises(ValueError): self.normalize()
        path.unlink()
        if not hasattr(Path, 'symlink_to'): return
        try: path.symlink_to(self.inputs / 'LICENSE.md')
        except OSError: return  # Windows may require developer privileges.
        with self.assertRaises(ValueError): self.normalize()

    def test_reserved_ownership_and_same_version_mutation_fail(self):
        self.definition['packages'][0]['files']['.wpilib-manager.json'] = next(iter(self.definition['packages'][0]['files'].values()))
        self.save()
        with self.assertRaises(ValueError): release_definition(self.lock, 'v1')
        del self.definition['packages'][0]['files']['.wpilib-manager.json']; self.save()
        lock = json.loads(self.lock.read_text()); lock['releases']['v2'] = json.loads(json.dumps(self.definition))
        lock['releases']['v2']['packages'][0]['name'] = 'Mutated metadata'
        atomic_json(self.lock, lock)
        with self.assertRaisesRegex(ValueError, 'Same-version'): release_definition(self.lock, 'v2')

    def test_modified_normalized_payload_never_creates_release(self):
        (self.normalized / 'documentation/java/index.html').write_text('modified after normalize')
        with self.assertRaises(ValueError):
            package_inputs(self.lock, 'v1', 'linux-x64', self.normalized, self.root / 'release', revision=1)
        self.assertFalse((self.root / 'release').exists())

    def test_offline_audit_rejects_missing_and_external_rendering_assets(self):
        from tools.check_documentation import audit
        self.assertEqual(len(audit(self.normalized)), 2)
        page = self.normalized / 'documentation/java/index.html'
        for text in ('<script src="https://example.test/runtime.js"></script>',
                     '<img src="missing.png">', '<a href="../../outside.txt">escape</a>'):
            page.write_text(text)
            with self.assertRaises(ValueError): audit(self.normalized)
        page.write_text('<a href="https://example.test/reference">Optional reference</a>')
        self.assertEqual(len(audit(self.normalized)), 2)

    def test_audit_rechecks_repeated_references_after_payload_changes(self):
        from tools.check_documentation import audit
        page = self.normalized / 'documentation/java/index.html'
        asset = page.parent / 'local.css'
        asset.write_text('body {}')
        page.write_text('<link href="local.css">' * 5)
        report = audit(self.normalized)
        self.assertEqual(report[1]['local_references'], 5)
        asset.unlink()
        with self.assertRaisesRegex(ValueError, 'Unavailable local reference'):
            audit(self.normalized)

    def test_invalid_target_or_producer_revision(self):
        for target, revision, source in [('linux-arm64', 1, None), ('linux-x64', 0, None), ('linux-x64', 1, 'main')]:
            with self.assertRaises(ValueError):
                package_inputs(self.lock, 'v1', target, self.normalized, self.root / 'release', revision=revision, source_revision=source)


if __name__ == '__main__': unittest.main()
