import copy
from contextlib import ExitStack
import io
import json
import os
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from installer_tooling import coordinated_release as release, dashboard_release, sdk_packages
from installer_tooling.common import atomic_json, digest
from installer_tooling.payload import inventory
from installer_tooling.release_archive import extract

REPO = Path(__file__).resolve().parents[1]


class ProducerInputsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.cache = self.root / 'cache'
        self.cache.mkdir()

    def source(self, data, **mapping):
        path = self.root / 'download'
        path.write_bytes(data)
        record = {'url': 'https://producer.example/releases/v1/artifact?download=1',
                  'sha256': digest(path), 'size': len(data), **mapping}
        path.rename(self.cache / record['sha256'])
        return record

    @unittest.skipIf(os.name == 'nt', 'POSIX producer link/mode contract')
    def test_raw_maven_file_and_selected_archive_modes_and_links(self):
        stream = io.BytesIO()
        with tarfile.open(fileobj=stream, mode='w') as archive:
            file = tarfile.TarInfo('jdk-v1/bin/java')
            file.size, file.mode = 4, 0o755
            archive.addfile(file, io.BytesIO(b'java'))
            link = tarfile.TarInfo('jdk-v1/bin/javac')
            link.type, link.linkname = tarfile.SYMTYPE, 'java'
            archive.addfile(link)
        sources = [self.source(stream.getvalue(), format='archive', select=[{'member': 'jdk-v1', 'destination': 'jdk'}]),
                   self.source(b'<project/>', format='file', destination='maven/a/b/1/b-1.pom')]
        result = release.materialize(sources, self.root / 'inputs', self.cache, offline=True)
        records = inventory(result)
        self.assertEqual(records['jdk/bin/javac']['target'], 'java')
        self.assertTrue(records['jdk/bin/java']['executable'])
        self.assertFalse(records['maven/a/b/1/b-1.pom']['executable'])

    def test_corrupt_cache_no_network_and_no_partial_output(self):
        source = self.source(b'original', format='file', destination='library.jar')
        (self.cache / source['sha256']).write_bytes(b'corrupt!')
        with patch('installer_tooling.sdk_packages.cached_file', side_effect=AssertionError('network')):
            with self.assertRaisesRegex(ValueError, 'differs'):
                release.materialize([source], self.root / 'bad', self.cache, offline=True)
        self.assertFalse((self.root / 'bad').exists())

    def test_selected_files_replace_runtime_without_overlay(self):
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, 'w') as archive:
            archive.writestr('jdk/bin/java.exe', b'java')
            archive.writestr('jdk/bin/runtime.dll', b'old')
        source = self.source(stream.getvalue(), format='archive', select=[
            {'member':'jdk', 'destination':'jdk', 'files':['bin/java.exe']}])
        replacement = self.source(b'new', format='file', destination='jdk/bin/runtime.dll')
        tree = release.materialize([source, replacement], self.root/'selected', self.cache, offline=True)
        self.assertEqual((tree/'jdk/bin/runtime.dll').read_bytes(), b'new')
        for files in ([], ['missing'], ['bin/java.exe', 'bin/java.exe']):
            source['select'][0]['files'] = files
            with self.subTest(files=files), self.assertRaisesRegex(ValueError, 'unique files'):
                release.materialize([source], self.root/'bad', self.cache, offline=True)

    def test_explicit_redirect_exclusion_preserves_collision_rejection(self):
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, 'w') as archive:
            archive.writestr('site/page.html', b'page')
            archive.writestr('site/Page.html', b'redirect')
        source = self.source(stream.getvalue(), format='archive', select=[{'member':'site','destination':'.'}])
        with self.assertRaisesRegex(ValueError, 'Duplicate'):
            release.materialize([source], self.root/'bad', self.cache, offline=True)
        source['exclude_members'] = ['site/Page.html']
        tree = release.materialize([source], self.root/'selected', self.cache, offline=True)
        self.assertEqual(list(inventory(tree)), ['page.html'])
        for excluded in (['missing'], ['site/Page.html'] * 2, ['../escape']):
            source['exclude_members'] = excluded
            with self.subTest(excluded=excluded), self.assertRaises(ValueError):
                release.materialize([source], self.root/'bad', self.cache, offline=True)

    def test_download_preserves_pinned_url_query(self):
        source = self.source(b'original', format='file', destination='file')
        cached = self.cache / source['sha256']
        with patch.object(sdk_packages, 'cached_file', return_value=cached) as fetch:
            self.assertEqual(sdk_packages.verified_archive(source,self.cache),cached)
        self.assertEqual(fetch.call_args.kwargs['url'],source['url'])

    def test_rejects_collisions_traversal_and_remapped_escaping_links(self):
        source = self.source(b'data', format='file', destination='a')
        for destinations in [('a','A'), ('a','a/b'), ('../outside', 'ok'), ('DIR/a','dir/b')]:
            with self.subTest(destinations=destinations), self.assertRaises(ValueError):
                release.materialize([dict(source, destination=d) for d in destinations], self.root / 'bad', self.cache, offline=True)
        if os.name == 'nt':
            return  # Windows producers do not contain the following POSIX links.
        stream = io.BytesIO()
        with tarfile.open(fileobj=stream, mode='w') as archive:
            file = tarfile.TarInfo('outside'); file.size = 1
            archive.addfile(file, io.BytesIO(b'x'))
            link = tarfile.TarInfo('tree/link'); link.type = tarfile.SYMTYPE; link.linkname = '../outside'
            archive.addfile(link)
        source = self.source(stream.getvalue(), format='archive', select=[{'member':'tree','destination':'.'}])
        with self.assertRaises(ValueError):
            release.materialize([source], self.root / 'bad', self.cache, offline=True)
        self.assertFalse((self.root / 'bad').exists())

    def test_transport_pins_cannot_be_floating_or_legacy_installers(self):
        good = {'url':'https://example.com/v1/tool.zip', 'size':1, 'sha256':'a'*64}
        release.pin(good)
        for changed in ({'url':'http://example.com/a'}, {'sha256':'main'}, {'size':True},
                        {'url':'https://example.com/WPILib_Linux-x64-2027.tar.gz'},
                        {'url':'https://github.com/wpilibsuite/WPILibInstaller-Avalonia/releases/download/v1/a.zip'}):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                release.pin(good | changed)

    def test_declared_dashboard_baseline_cannot_silently_become_a_reinstall(self):
        from tools.check_dashboard_handoff import check
        input_dir = self.root / 'handoff-input'
        atomic_json(input_dir / 'spec.json', {'publisher':'elastic', 'target':'linux-x64'})
        atomic_json(input_dir / 'release-inputs.json', {'manifest':{'baseline':'v1'}})
        archive = sdk_packages.release_tar(input_dir / 'spec.json', self.root / 'handoff.tar')
        with self.assertRaisesRegex(ValueError,'baseline is missing'):
            check(archive, self.root / 'missing/spec.json', self.root / 'ifw', self.root / 'native', self.root / 'report.json')

    def test_sdk_normalization_from_original_gradle_and_maven_without_import(self):
        raw = self.root / 'raw'
        (raw / 'installUtils').mkdir(parents=True)
        with zipfile.ZipFile(raw / 'installUtils/gradle.zip', 'w') as archive:
            archive.writestr('gradle-1/lib/gradle.jar', b'gradle')
        (raw / 'maven').mkdir()
        (raw / 'maven/test.pom').write_text('<project/>')
        expected_tree = self.root / 'expected'
        (expected_tree / 'gradle/distributions/gradle-1/lib').mkdir(parents=True)
        (expected_tree / 'gradle/distributions/gradle-1/lib/gradle.jar').write_bytes(b'gradle')
        (expected_tree / 'gradle/distributions/gradle.zip').write_bytes((raw / 'installUtils/gradle.zip').read_bytes())
        (expected_tree / 'maven').mkdir()
        (expected_tree / 'maven/test.pom').write_text('<project/>')
        (expected_tree / 'NOTICE').write_bytes(b'notice\n')
        definition = {'legacy_files': inventory(raw), 'gradle': {'archive_path':'installUtils/gradle.zip','directory':'gradle-1'},
                      'texts':{'NOTICE':'notice\n'}, 'packages':[{'files':inventory(expected_tree)}]}
        with patch.object(sdk_packages, 'release_definition', return_value=({},definition)), patch.object(sdk_packages, 'import_legacy', side_effect=AssertionError('legacy import')):
            result = sdk_packages.normalize('lock', 'v1', 'linux-x64', raw, self.root / 'result')
        self.assertEqual(inventory(result), inventory(expected_tree))


class CoordinatedPlanTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        catalog = json.loads((REPO / 'packaging/release-composition.json').read_text())
        catalog['kind'] = 'wpilib-release-composition'
        catalog['release'] = 'v2027.1.1'
        self.catalog = catalog
        atomic_json(self.root / 'composition.json', catalog)
        atomic_json(self.root / 'recipe.json', {})
        source = {'url':'https://producer.example/v1/input.zip','size':1,'sha256':'a'*64,'format':'file','destination':'input'}
        self.plan = {'schema':1,'kind':'wpilib-coordinated-release','composition':'composition.json','channel':'stable',
            'targets':{t:{'recipes':{family:{'lock':'recipe.json','release':'v1','sources':[source]} for family in release.FAMILIES},
                          'publishers':{p:{'revision':3,'publication_config':f'deployment/{p}-{t}.json'} for p in catalog['publishers']}}
                       for t in release.RUNNERS}}
        for target in self.plan['targets'].values():
            for family in ('editor','elastic','advantagescope'):
                target['recipes'][family].pop('sources')
        self.save()

    def save(self):
        atomic_json(self.root / 'release.json', self.plan)

    def test_complete_matrix_and_tag_binding(self):
        matrix = release.matrix(self.root, 'release.json')
        release.definition(self.root, 'release.json', tag='v2027.1.1')
        self.assertEqual(len(matrix['build']['include']),4)
        self.assertEqual(len(matrix['publish']['include']),36)
        self.assertEqual({p['environment'] for p in matrix['publish']['include']}, {'publisher-'+p for p in self.catalog['publishers']})
        with self.assertRaisesRegex(ValueError,'tag differs'):
            release.matrix(self.root,'release.json',tag='v2027.1.2')
        with self.assertRaises(FileNotFoundError):
            release.matrix(self.root,'release.json',tag='v2027.1.1')

    def test_checked_in_producer_release_and_debugger_pins(self):
        manifest, catalog = release.definition(REPO, 'packaging/release.json')
        self.assertTrue(release.matrix(REPO, 'packaging/release.json')['debugger'])
        source = copy.deepcopy(manifest['targets']['linux-x64']['recipes']['compiler']['debugger_source'])
        source['files']['build.sh'] = '0' * 64
        with self.assertRaisesRegex(ValueError, 'differs from release manifest'):
            release.debugger_source(REPO, source)
        with self.assertRaisesRegex(ValueError, 'Supply --debugger-inputs'):
            release.prepare(REPO, 'packaging/release.json', 'linux-x64', self.root/'missing', self.root/'cache')
        self.assertFalse((self.root/'missing').exists())
        self.assertEqual(catalog['release'], 'v2027.1-1.0-beta')
        self.assertEqual(catalog['wpilib_year_folder'], '2027')
        self.assertEqual(manifest['channel'], 'beta')
        self.assertEqual(manifest['wpilib_maven']['version'], catalog['release'].removeprefix('v'))
        for target, selected in manifest['targets'].items():
            packages = []
            for family, recipe in selected['recipes'].items():
                lock = json.loads((REPO / recipe['lock']).read_bytes())
                selector = recipe['release']
                if family == 'editor':
                    self.assertEqual(catalog['editor_release'], selector)
                    self.assertIn(target, lock['versions'][selector]['targets'])
                    packages.append(dict(id='org.wpilib.vscode', version=selector, dependencies={}))
                elif family in ('elastic', 'advantagescope'):
                    publisher = lock['publishers'][family]
                    current = publisher['releases'][-1]
                    self.assertEqual(current['tag'], selector)
                    self.assertIn(target, current['assets'])
                    packages.append(dict(id=publisher['component'], version=current['version'], dependencies={}))
                else:
                    if family != 'compiler':
                        self.assertEqual(selector, catalog['release'])
                    upstream = lock['releases'][selector]
                    definition = upstream['targets'][target] if 'targets' in upstream else upstream
                    if family in ('guide', 'python'):
                        packages.append(definition['packages'][family])
                    elif family in ('compiler', 'cpp'):
                        packages.append(definition['package'])
                    else:
                        packages.extend(definition['packages'])
            self.assertCountEqual([p['id'] for p in packages], catalog['versions'][target])
            for package in packages:
                self.assertEqual(catalog['versions'][target][package['id']], package['version'])
                for dependency, constraint in package['dependencies'].items():
                    self.assertEqual(catalog['versions'][target][dependency], constraint['exact'])
            jdk = next(p for p in packages if p['id']=='org.wpilib.jdk')
            self.assertRegex(jdk['content_sha256'], r'^[0-9a-f]{64}$')
            self.assertNotIn('files', jdk)

    def test_publication_requires_matching_dual_endpoints_and_bootstrap(self):
        atomic_json(self.root/'source.json',{'target':'linux-x64','season':'2027','channel':'stable'})
        config = {'source':'source.json','publisher':'elastic',
                  'storage':{'type':'s3','public_url':'https://packages.wpilib.org/installer/2027/stable/linux-x64/elastic'},
                  'replica_storage':{'type':'artifactory','public_url':'https://frcmaven.wpi.edu/installer/2027/stable/linux-x64/elastic'}}
        atomic_json(self.root/'publication.json',config)
        release.publication(self.root,'publication.json','elastic','linux-x64','2027','stable')
        config['replica_storage']['public_url'] = config['storage']['public_url']
        atomic_json(self.root/'publication.json',config)
        with self.assertRaisesRegex(ValueError,'matching R2 and Artifactory'):
            release.publication(self.root,'publication.json','elastic','linux-x64','2027','stable')

    def test_missing_recipe_target_or_publisher_revision_blocks_whole_plan(self):
        original = copy.deepcopy(self.plan)
        for field in ('recipes','publishers','target'):
            self.plan = copy.deepcopy(original)
            if field == 'target': self.plan['targets'].pop('windows-x64')
            else: self.plan['targets']['linux-x64'][field].pop(next(iter(self.plan['targets']['linux-x64'][field])))
            self.save()
            with self.subTest(field=field), self.assertRaises(ValueError):
                release.matrix(self.root,'release.json')

    def test_cannot_escape_checkout_or_switch_dashboard_publisher(self):
        with self.assertRaises(ValueError): release.contained(self.root,'../release.json')
        for publisher in ('elastic','advantagescope'):
            manifest = f'packaging/dashboard-releases/{publisher}.json'
            matrix = dashboard_release.matrix(REPO,manifest,publisher)
            self.assertEqual(len(matrix['include']),4)
            with self.assertRaises(ValueError):
                dashboard_release.matrix(REPO,manifest,'elastic' if publisher=='advantagescope' else 'advantagescope')

    def test_dispatcher_composes_complete_snapshots_with_allocated_revisions(self):
        # Small recipe stand-ins exercise the real dispatcher, cross-publisher
        # composition and tar handoff without downloading a multi-GB SDK.
        groups = {
            'sdk': {'distribution':['jdk','gradle'], 'gradlerio':['build'], 'core':['sdk.common','java']},
            'cpp': {'core':['cpp']}, 'training': {'core':['support.romi','support.xrp']},
            'tools': {'core':['glass','outlineviewer','sysid','datalogtool','wpical']},
            'docs': {'core':['docs.java','docs.cpp']}, 'guide': {'frc-docs':['docs.guide']},
            'python': {'robotpy':['docs.python']}, 'compiler': {'toolchains':['toolchain.systemcore']},
            'extensions': {'distribution':['vscode.cpp','vscode.java'], 'vscode-wpilib':['vscode.wpilib']},
            'editor': {'distribution':['vscode']}, 'elastic': {'elastic':['elastic']},
            'advantagescope': {'advantagescope':['advantagescope']}}
        descriptor = {'url':'https://example.com/v1/editor.zip','sha256':'b'*64,'size':1}
        atomic_json(self.root / 'recipe.json', {'publishers': {p:{'releases':[{'tag':'v1',
                    'assets':{'linux-x64':descriptor}, 'license':descriptor}]} for p in ('elastic','advantagescope')}})

        def write_spec(output, publisher, components):
            output = Path(output)
            packages = []
            for component in components:
                name = 'org.wpilib.' + component
                payload = output / name
                payload.mkdir(parents=True)
                (payload / (component + '.txt')).write_text(component)
                packages.append({'id':name,'name':name,'payload':name,'dependencies':{},
                                 'version':self.catalog['versions']['linux-x64'][name]})
            path = output / 'spec.json'
            atomic_json(path, {'publisher':publisher,'target':'linux-x64','season':'2027',
                        'channel':'stable','revision':1,'archive_format':'tar.gz','packages':packages})
            return path

        def package(family):
            def invoke(*args, **kwargs):
                output = args[-1] if family not in ('elastic','advantagescope') else args[-2]
                selected = groups[family]
                if 'publisher' in kwargs:
                    p = kwargs['publisher']
                    return write_spec(output,p,selected[p])
                if family == 'extensions':
                    return {p:write_spec(Path(output)/p,p,ids) for p,ids in selected.items()}
                p, ids = next(iter(selected.items()))
                return write_spec(output,p,ids)
            return invoke

        def materialize(sources, output, cache, **kwargs):
            Path(output).mkdir(parents=True)
            return Path(output)

        with ExitStack() as stack:
            receipt = self.root / 'receipt.json'
            atomic_json(receipt, {'normalized_sha256': {}})
            stack.enter_context(patch.object(release.producer_recipe, 'generate', return_value=receipt))
            stack.enter_context(patch.object(release,'materialize',side_effect=materialize))
            for module in (release.sdk_packages, release.cpp_packages, release.training_packages,
                           release.native_tool_packages, release.documentation_packages,
                           release.static_documentation, release.extension_packages, release.toolchain_packages):
                stack.enter_context(patch.object(module,'normalize'))
            for family, module in [('sdk',release.sdk_packages),('cpp',release.cpp_packages),
                                  ('training',release.training_packages),('tools',release.native_tool_packages),
                                  ('docs',release.documentation_packages),('extensions',release.extension_packages),
                                  ('compiler',release.toolchain_packages)]:
                stack.enter_context(patch.object(module,'package_inputs',side_effect=package(family)))
            stack.enter_context(patch.object(release.static_documentation,'package_inputs',
                                side_effect=lambda *a,**k:package(a[2])(*a,**k)))
            stack.enter_context(patch.object(release.native_tool_packages,'release_definition',return_value=({},{})))
            stack.enter_context(patch.object(release.editor_packages,'definition',return_value=({}, {'external_archive':descriptor},{},{})))
            stack.enter_context(patch('installer_tooling.external_assets.acquire',return_value=self.root/'editor.zip'))
            stack.enter_context(patch.object(release.editor_packages,'package_archive',side_effect=package('editor')))
            stack.enter_context(patch.object(release.dashboard_packages,'package_release',
                                side_effect=lambda *a,**k:package(a[1])(*a,**k)))
            stack.enter_context(patch.object(release.sdk_packages,'verified_archive',return_value=self.root/'cached'))
            stack.enter_context(patch.object(release.sdk_packages,'import_legacy',side_effect=AssertionError('legacy')))
            result = release.prepare(self.root,'release.json','linux-x64',self.root/'prepared',self.root/'cache')
        self.assertEqual(len(json.loads(result.read_text())['versions']),24)
        for publisher, ids in self.catalog['publishers'].items():
            dest = self.root / 'received' / publisher
            extract(self.root/'prepared/handoffs'/publisher/'release.tar',dest)
            spec = json.loads((dest/'spec.json').read_text())
            self.assertEqual(spec['revision'],3)
            self.assertEqual({p['id'] for p in spec['packages']},set(ids))
            self.assertTrue((dest/'release-inputs.json').is_file())


if __name__ == '__main__':
    unittest.main()
