import copy
from io import BytesIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from installer_tooling import coordinated_release, maven_inputs
from installer_tooling.recipe_inventory import bind, content_digest, verify_content

ROOT = Path(__file__).resolve().parents[1]
URL = maven_inputs.WPILIB + 'org/wpilib/demo/1.2/demo-1.2.jar'


class RecipeTests(unittest.TestCase):
    def test_ownership_and_content(self):
        record = dict(type='file', size=1, sha256='a' * 64, executable=True)
        records = {'bin/app': record, 'bin/link': dict(type='symlink', target='app')}
        package = dict(id='app', roots=['bin'], content_sha256=content_digest(records))
        other = dict(id='lib', roots=['lib'], content_source='maven')
        for key, value in [('executable', False), ('size', 2), ('sha256', 'f' * 64)]:
            with self.assertRaises(ValueError):
                verify_content(
                    package, {**records, 'bin/app': dict(record, **{key: value})}
                )
        with self.assertRaises(ValueError):
            verify_content(
                package, {**records, 'bin/link': dict(type='symlink', target='else')}
            )
        with self.assertRaises(ValueError):
            bind([other], {'lib/a': record})
        with self.assertRaisesRegex(ValueError, 'Missing package root'):
            bind(
                [dict(other, roots=['lib', 'absent'])],
                {'lib/a': record},
                maven_ids={'lib'},
            )
        for roots in [['bin/app'], ['else']]:
            with self.assertRaisesRegex(ValueError, 'ambiguous'):
                bind(
                    [copy.deepcopy(package), dict(other, roots=roots)],
                    {**records, 'lib/a': record},
                    maven_ids={'lib'},
                )
        bind([package, other], {**records, 'lib/a': record}, maven_ids={'lib'})
        self.assertEqual(package['files'], records)
        self.assertEqual(other['files'], {'lib/a': record})

    def test_production_inputs(self):
        manifest, _ = coordinated_release.definition(ROOT, 'packaging/release.json')
        for target in manifest['targets'].values():
            for recipe in target['recipes'].values():
                for source in recipe.get('sources', []):
                    if source['url'].startswith(maven_inputs.WPILIB):
                        self.assertIs(source['maven'], True)
                        self.assertNotIn('sha256', source)
                        self.assertNotIn('size', source)
                    else:
                        self.assertIn('sha256', source)
                        self.assertIn('size', source)
        for path in (ROOT / 'packaging').glob('wpilib-*-lock.json'):
            lock = json.loads(path.read_bytes())
            self.assertEqual(lock['schema'], 2)

            def check(item):
                if isinstance(item, list):
                    for child in item:
                        check(child)
                if isinstance(item, dict):
                    self.assertFalse(
                        {'files', 'artifacts_record', 'legacy_files', 'legacy_asset'}
                        & item.keys(),
                        path,
                    )
                    if 'content_source' in item:
                        self.assertEqual(item['content_source'], 'maven')
                        self.assertNotIn('content_sha256', item)
                    for child in item.values():
                        check(child)

            check(lock)

    def test_generated_wpilib_closure_and_shared_external_pins(self):
        manifest, _ = coordinated_release.definition(ROOT, 'packaging/release.json')
        pinned = set()
        for target, plan in manifest['targets'].items():
            recipes = plan['recipes']
            sdk = recipes['sdk']['sources']
            external = {
                (s['url'], s['size'], s['sha256'])
                for s in sdk
                if s['url'].startswith(tuple(maven_inputs.EXTERNAL.values()))
            }
            self.assertEqual(len(external), 120)
            if pinned:
                self.assertEqual(external, pinned)
            pinned = external
            for family, count in [
                ('sdk', 141),
                ('cpp', 66),
                ('docs', 2),
                ('tools', 5),
                ('training', 25),
            ]:
                sources = [s for s in recipes[family]['sources'] if s.get('maven')]
                runtime = target == 'windows-x64' and family in ('sdk', 'tools')
                self.assertEqual(len({s['url'] for s in sources}), count + runtime)
                self.assertEqual(
                    any('/msvc/runtime/' in s['url'] for s in sources), runtime
                )
            paths = {s['destination'] for s in sdk if 'destination' in s}
            for classifier in (maven_inputs.HOST[target], 'linuxsystemcore'):
                self.assertTrue(
                    any(path.endswith('-' + classifier + 'debug.zip') for path in paths)
                )
            self.assertTrue(any('/mrclib-cpp/2027.1.3/' in p for p in paths))
            self.assertEqual(
                {p for p in paths if p.startswith('vendordeps/')},
                {
                    'vendordeps/CommandsV2.json',
                    'vendordeps/CommandsV3.json',
                    'vendordeps/CameraServer.json',
                    'vendordeps/AprilTag.json',
                },
            )
            for module in ('apriltag', 'cscore', 'opencv'):
                for classifier in (maven_inputs.HOST[target], 'linuxsystemcore'):
                    self.assertTrue(any(
                        f'/{module}-cpp/' in p and p.endswith(f'-{classifier}.zip')
                        for p in paths
                    ))

    def test_external_maven_cannot_opt_out_of_pins(self):
        for repo, base in maven_inputs.EXTERNAL.items():
            with self.assertRaises(ValueError):
                coordinated_release.pin(
                    dict(url=URL.replace(maven_inputs.WPILIB, base), maven=True)
                )
            path = 'org/example/demo/1.2/demo-1.2.jar'
            with self.assertRaisesRegex(ValueError, 'require size'):
                maven_inputs.expand(
                    {'external_maven': {repo: {path: {'size': 12}}}},
                    'linux-x64',
                    {'sdk': {}},
                )

    def test_require_exact_coordinates(self):
        for url in [
            URL + '?a',
            URL.replace('1.2', 'LATEST'),
            URL.replace('1.2', '1-SNAPSHOT'),
            URL.replace('demo-1.2', 'demo-1.20'),
            URL.replace('org/wpilib', '../example'),
            URL.replace('frcmaven.wpi.edu', 'untrusted.example'),
        ]:
            with self.assertRaises(ValueError, msg=url):
                coordinated_release.pin(dict(maven=True, url=url))

    @patch.object(maven_inputs, 'urlopen')
    def test_online_observations_and_offline_integrity(self, fetch):
        def response(blob):
            result = BytesIO(blob)
            result.geturl = lambda: URL
            result.headers = {'Content-Length': str(len(blob))}
            return result

        fetch.side_effect = [response(b'one'), response(b'two')]
        source = dict(maven=True, url=URL, format='file', destination='maven/demo.jar')
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp)
            observations = []
            for index, offline in enumerate([False, False, True]):
                evidence = {}
                tree = coordinated_release.materialize(
                    [source],
                    cache / str(index),
                    cache,
                    offline=offline,
                    evidence=evidence,
                )
                self.assertEqual(
                    (tree / source['destination']).read_bytes(),
                    b'two' if index else b'one',
                )
                observations.append(evidence[URL])
            self.assertNotEqual(observations[0], observations[1])
            self.assertEqual(observations[1], observations[2])
            (cache / observations[2]['sha256']).write_bytes(b'bad')
            with self.assertRaisesRegex(ValueError, 'differs'):
                maven_inputs.resolve(source, cache, offline=True)
            receipt = next((cache / 'maven').glob('*.json'))
            receipt.write_text(json.dumps(dict(observations[2], sha256='../outside')))
            with self.assertRaisesRegex(ValueError, 'receipt'):
                maven_inputs.resolve(source, cache, offline=True)
            self.assertEqual(fetch.call_count, 2)
