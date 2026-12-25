import json
from email.message import Message
from io import BytesIO
from pathlib import Path
import tarfile
import tempfile
import unittest
from zipfile import ZipFile

from installer_tooling import robotpy_packages as robotpy
from installer_tooling.common import digest

PACKAGING = Path(__file__).resolve().parents[1] / 'packaging'


def metadata(version, requirements=(), extras=()):
    message = Message()
    message['Version'] = version
    for requirement in requirements:
        message['Requires-Dist'] = requirement
    for extra in extras:
        message['Provides-Extra'] = extra
    return message


class RobotPyInputTests(unittest.TestCase):
    def setUp(self):
        release = json.loads((PACKAGING / 'release-composition.json').read_bytes())['release']
        self.lock = robotpy.definition(PACKAGING / 'wpilib-robotpy-lock.json', release)

    def test_beta_inputs(self):
        for target, count in [
            ('linux-x64', 49),
            ('windows-x64', 51),
            ('macos-x64', 49),
            ('macos-arm64', 49),
            ('systemcore', 32),
        ]:
            with self.subTest(target=target):
                records = robotpy.wheels(self.lock, target)
                self.assertEqual(len(records), count)
                names = {robotpy.filename(r).split('-')[0] for r in records}
                self.assertEqual(len(names), count)
                self.assertIn('robotpy_commands_v2', names)
                self.assertEqual('robotpy_installer' in names, target != 'systemcore')
                self.assertEqual('msvc_runtime' in names, target == 'windows-x64')
                self.assertIn(
                    'robotpy-2027.1.0b1-py3-none-any.whl', {robotpy.filename(r) for r in records}
                )

    def test_linux_floor_includes_native_dependencies(self):
        floor, blockers = robotpy.linux_minimum(robotpy.wheels(self.lock, 'linux-x64'))
        self.assertEqual(floor, 41)
        self.assertEqual(
            blockers, ['robotpy_native_wpihal-2027.1.0b1-py3-none-manylinux_2_41_x86_64.whl']
        )
        multi = {
            'url': 'https://example.org/pkg-1-py3-none-manylinux_2_28_x86_64.manylinux2014_x86_64.whl'
        }
        self.assertEqual(robotpy.linux_minimum([multi])[0], 17)

    def test_standalone_normalization_preserves_portable_ownership_checks(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / 'python.tar'
            destination = Path(tmp) / 'normalized'
            with tarfile.open(archive, 'w') as tar:
                for name in [
                    'python/share/terminfo/E/Eterm',
                    'python/share/terminfo/e/eterm',
                    'python/bin/python3',
                ]:
                    member = tarfile.TarInfo(name)
                    member.size = 1
                    member.mode = 0o755
                    tar.addfile(member, BytesIO(b'x'))
            robotpy.extract_linux_python(archive, destination)
            self.assertFalse((destination / 'python/share/terminfo').exists())
            self.assertEqual((destination / 'python/bin/python3').read_bytes(), b'x')
            with tarfile.open(archive, 'a') as tar:
                tar.addfile(tarfile.TarInfo('python/bin/Python3'), BytesIO())
            with self.assertRaisesRegex(ValueError, 'Duplicate release archive'):
                robotpy.extract_linux_python(archive, Path(tmp) / 'rejected')

    def test_target_markers_extras_and_transitive_constraints(self):
        packages = {
            'robotpy': metadata(
                '1',
                ['cli; platform_machine != "systemcore"', 'commands; extra == "commands2"'],
                ['commands2'],
            ),
            'commands': metadata('1', ['runtime>=2']),
            'runtime': metadata('2'),
        }
        _, robot = robotpy.environment('systemcore', '3.15.1')
        _, host = robotpy.environment('linux-x64', '3.15.3', 41)
        requirement = 'robotpy[commands2]==1'
        robotpy.check_closure(packages, robot, requirement)
        with self.assertRaisesRegex(ValueError, 'cli'):
            robotpy.check_closure(packages, host, requirement)
        with self.assertRaisesRegex(ValueError, 'Unreachable'):
            robotpy.check_closure(packages, robot, 'robotpy==1')
        packages['runtime'] = metadata('1')
        with self.assertRaisesRegex(ValueError, 'conflicts'):
            robotpy.check_closure(packages, robot, requirement)

    def test_wrong_target_and_abi(self):
        records = self.lock['wheels']['systemcore']
        for tag in [
            'cp314-cp314-linux_systemcore',
            'cp315-cp315-manylinux_2_39_aarch64',
            'cp315-cp315-win_amd64',
        ]:
            records[0]['url'] = f'https://example.org/wpilib-1-{tag}.whl'
            # Inspect only the invalid record, before any cache access.
            self.lock['wheels']['shared'] = []
            with self.assertRaisesRegex(ValueError, 'incompatible wheel'):
                robotpy.inspect_wheels(self.lock, 'systemcore', None, offline=True)

    def test_offline_missing_corrupt_and_mislabeled_wheel(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp)
            path = cache / 'fake.whl'
            with ZipFile(path, 'w') as wheel:
                wheel.writestr('other-1.dist-info/METADATA', 'Name: other\nVersion: 1\n')
            record = {
                'url': 'https://example.org/robotpy-1-py3-none-any.whl',
                'sha256': digest(path),
                'size': path.stat().st_size,
            }
            self.lock['wheels']['shared'] = [record]

            def check():
                robotpy.inspect_wheels(self.lock, 'systemcore', cache, offline=True)

            with self.assertRaisesRegex(ValueError, 'Missing locked input'):
                check()
            cached = cache / record['sha256']
            cached.write_bytes(bytes(record['size']))
            with self.assertRaisesRegex(ValueError, 'Locked input differs'):
                check()
            path.replace(cached)
            with self.assertRaisesRegex(ValueError, 'incompatible wheel metadata'):
                check()


class RobotPyReleaseTests(unittest.TestCase):
    def setUp(self):
        from installer_tooling import coordinated_release

        self.manifest, self.catalog = coordinated_release.definition(
            PACKAGING.parent, 'packaging/release-robotpy.json'
        )
        self.lock = robotpy.definition(PACKAGING / 'wpilib-robotpy-lock.json', self.catalog['release'])

    def test_expanded_catalog_uses_the_same_beta_on_every_host(self):
        from installer_tooling.first_release import PYTHON_ROOTS, ROBOTPY

        self.assertEqual(len(self.catalog['publishers']), 9)
        self.assertEqual(len(self.catalog['profiles']), 9)
        self.assertEqual(set(self.catalog['profiles']['python']), PYTHON_ROOTS)
        self.assertEqual(set(self.catalog['publishers']['robotpy']), ROBOTPY | {'org.wpilib.docs.python'})
        for target, selected in self.manifest['targets'].items():
            recipes = selected['recipes']
            self.assertEqual(recipes['robotpy']['release'], self.lock['release'])
            versions = self.catalog['versions'][target]
            self.assertEqual(len(versions), 28)
            packages = robotpy.packages(self.lock, target)
            for index, pkg in enumerate(packages):
                self.assertEqual(versions[pkg['id']], pkg['version'])
                expected = {}
                if index:
                    dep = packages[index - 1]
                    expected[dep['id']] = {'exact': dep['version']}
                self.assertEqual(pkg['dependencies'], expected)
            docs = json.loads((PACKAGING.parent / recipes['python']['lock']).read_bytes())
            api = docs['releases'][self.lock['release']]['packages']['python']
            self.assertEqual(api['provenance']['robotpy_version'], self.lock['robotpy_version'])
            self.assertEqual(api['version'], versions['org.wpilib.docs.python'])
            self.assertEqual(api['provenance']['producer_asset']['sha256'],
                             recipes['python']['sources'][0]['sha256'])

    def test_wrong_scope_and_profile_spillover_are_rejected(self):
        import copy
        from installer_tooling.first_release import definition

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'composition.json'
            for change in ('scope', 'tools', 'documentation', 'owner', 'version'):
                candidate = copy.deepcopy(self.catalog)
                if change == 'scope':
                    del candidate['scope']
                elif change == 'tools':
                    candidate['profiles']['python'].append('org.wpilib.glass')
                elif change == 'documentation':
                    candidate['profiles']['documentation'].append('org.robotpy.sdk')
                elif change == 'owner':
                    candidate['publishers']['robotpy'].remove('org.robotpy.sdk')
                    candidate['publishers']['core'].append('org.robotpy.sdk')
                else:
                    del candidate['versions']['macos-x64']['org.robotpy.sdk']
                path.write_text(json.dumps(candidate))
                with self.subTest(change=change), self.assertRaises(ValueError):
                    definition(path)

    def test_partial_runtime_or_sdk_upgrades_violate_exact_dependencies(self):
        from installer_tooling.dependencies import satisfies

        for target in self.manifest['targets']:
            runtime, sdk, deploy = robotpy.packages(self.lock, target)
            self.assertTrue(satisfies(runtime['version'], sdk['dependencies'][runtime['id']]))
            self.assertFalse(satisfies('3.15.3.2', sdk['dependencies'][runtime['id']]))
            self.assertTrue(satisfies(sdk['version'], deploy['dependencies'][sdk['id']]))
            self.assertFalse(satisfies('2027.1.0.2002', deploy['dependencies'][sdk['id']]))
