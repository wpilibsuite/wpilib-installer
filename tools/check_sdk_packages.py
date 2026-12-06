"""Prepare real SDK bundles and check the installed client without network access.

Linux checks use Ubuntu 26.04 containers; macOS/Windows checks use native OS
network isolation. The installer itself has broader support than this alpha SDK.
An explicit Windows network diagnostic never qualifies as offline acceptance.
"""
import argparse
import copy
import errno
import json
import os
from pathlib import Path
import shutil
import subprocess
import socket
import tempfile
import uuid
import sys
from contextlib import nullcontext

if __package__:
    from .check_maven_resolution import check as check_maven_resolution
    from .native_process import run_bounded
    from .sdk_cpp_acceptance import build_cpp, check_debugger
    from .windows_resources import snapshot as resource_snapshot
    from .windows_offline import run as windows_offline
else:
    from check_maven_resolution import check as check_maven_resolution
    from native_process import run_bounded
    from sdk_cpp_acceptance import build_cpp, check_debugger
    from windows_resources import snapshot as resource_snapshot
    from windows_offline import run as windows_offline

from installer_tooling.archival import INDEFINITE_POLICY
from installer_tooling.bundle import assemble
from installer_tooling.common import atomic_json, keygen, digest
from installer_tooling.offline_acceptance import host_target, windows_firewall
from installer_tooling.payload import inventory, verify_installed
from installer_tooling.qt_engine import inventory as installed_packages
from installer_tooling.registry_updates import publish_registry, refresh
from installer_tooling.repository import publish
from installer_tooling.sdk_packages import import_legacy, package_inputs, release_definition, release_tar
from installer_tooling import native_tool_packages, documentation_packages, static_documentation, cpp_packages, toolchain_packages, training_packages
from installer_tooling.release_composition import compose
from installer_tooling.dashboard_packages import verify_app, binary_architectures
from installer_tooling.windows_dependencies import verify_private_runtime
from installer_tooling.windows_ci_firewall import windows_ci_firewall
from installer_tooling.tuf_repository import demo_trust

REPO = Path(__file__).resolve().parents[1]

# Keep this historical upgrade regression separate from the producer release
# built by coordinated CI. Adding another pinned recipe must not change its pair.
ACCEPTANCE_RELEASES = ('v2027.0.0-alpha-7', 'v2027.0.0-alpha-8')


def acceptance_releases(lock):
    missing = set(ACCEPTANCE_RELEASES) - lock['releases'].keys()
    if missing:
        raise ValueError('Missing SDK acceptance releases: ' + ', '.join(sorted(missing)))
    return ACCEPTANCE_RELEASES

MACOS_OFFLINE_POLICY = ('(version 1) (allow default) (deny network*) '
                        '(allow network-bind (local ip "localhost:*")) '
                        '(allow network-inbound (local ip "localhost:*")) '
                        '(allow network-outbound (remote ip "localhost:*")) '
                        '(allow network-bind (local unix-socket)) '
                        '(allow network-inbound (local unix-socket)) '
                        '(allow network-outbound (remote unix-socket))')


def prepare(args):
    work = args.work.resolve()
    target = args.target
    if work.exists():
        raise ValueError('SDK acceptance workspace must be new')
    lock = json.loads(args.lock.read_text())
    releases = acceptance_releases(lock)
    _, definition = release_definition(args.lock, releases[0], target)
    tool_definition = native_tool_packages.release_definition(args.tools_lock, releases[0], target)[1] if args.tools_lock else None
    docs_definition = documentation_packages.release_definition(args.docs_lock, releases[0]) if args.docs_lock else None
    if args.static_docs_lock and not docs_definition:
        raise ValueError('Static documentation acceptance requires the API documentation lock')
    # These independently versioned sites use the released alpha-8 snapshot in
    # both bundles. The SDK/API packages still exercise alpha-7 to alpha-8.
    static_docs = {kind: static_documentation.release_definition(args.static_docs_lock, releases[-1], kind)[1]
                   for kind in static_documentation.KINDS} if args.static_docs_lock else {}
    catalog = definition['packages'] + (tool_definition['packages'] if tool_definition else []) + (docs_definition['packages'] if docs_definition else [])
    catalog += list(static_docs.values())
    training_definition = training_packages.release_definition(args.training_lock, releases[0], target)[1] if args.training_lock else None
    if training_definition:
        catalog += training_definition['packages']
    compiler_release = 'v2027-1-gdb2' if target == 'linux-x64' else 'v2027-1'
    cpp_definition = cpp_packages.release_definition(args.cpp_lock, releases[0], target)[1] if args.cpp_lock else None
    compiler_definition = None
    if args.debugger_inputs is not None and (not cpp_definition or target != 'linux-x64'):
        raise ValueError('Debugger inputs apply only to Linux C++ acceptance')
    if cpp_definition and target == 'linux-x64' and args.debugger_inputs is None:
        raise ValueError('Linux C++ acceptance requires the locked debugger payload')
    if cpp_definition:
        compiler_definition = toolchain_packages.release_definition(args.toolchain_lock, compiler_release, target)[2]
        if target == 'linux-x64' and inventory(args.debugger_inputs) != compiler_definition['debugger_files']:
            raise ValueError('Debugger acceptance inputs differ from the compiler lock')
        catalog += [cpp_definition['package'], dict(compiler_definition['package'], publisher='toolchains')]
    keys, store = work / 'keys', work / 'store'
    registry = {'schema': 1, 'target': target, 'season': '2027', 'channel': 'sdk-development',
                'online_trust': 'tuf', 'archive_policy': dict(INDEFINITE_POLICY),
                'repositories': {}, 'repository_order': ['distribution', 'gradlerio', 'core'],
                'profiles': {'java': ['org.wpilib.java']}, 'bundle_public_key': keygen(keys / 'bundle.pem')}
    if cpp_definition:
        registry['repository_order'].append('toolchains')
        registry['profiles'].update({'cpp': ['org.wpilib.cpp'],
                                     'java-and-cpp': ['org.wpilib.java', 'org.wpilib.cpp'],
                                     'compiler': ['org.wpilib.toolchain.systemcore']})
        atomic_json(work / 'cpp-lock.json', json.loads(args.cpp_lock.read_text()))
        atomic_json(work / 'toolchain-lock.json', json.loads(args.toolchain_lock.read_text()))
        atomic_json(work / 'compiler-recipe.json', {'release':compiler_release})
    registry['repository_order'].extend(package['publisher'] for package in static_docs.values())
    for publisher in registry['repository_order']:
        url = (store / target / publisher).as_uri()
        registry['repositories'][publisher] = {
            'url': url, 'components': [p['id'] for p in catalog if p.get('publisher', 'core') == publisher],
            'public_key': keygen(keys / f'{publisher}.pem'),
            'tuf': demo_trust(keys / (publisher + '-tuf'), f'sdk-{publisher}', url + '/tuf')}
    if tool_definition:
        registry['profiles']['tools'] = [p['id'] for p in tool_definition['packages']]
        registry['profiles']['java-and-tools'] = ['org.wpilib.java', *registry['profiles']['tools']]
        atomic_json(work / 'tools-lock.json', json.loads(args.tools_lock.read_text()))
    if docs_definition:
        registry['profiles']['documentation'] = [p['id'] for p in docs_definition['packages'] + list(static_docs.values())]
        atomic_json(work / 'docs-lock.json', json.loads(args.docs_lock.read_text()))
    if static_docs:
        atomic_json(work / 'static-docs-lock.json', json.loads(args.static_docs_lock.read_text()))
    if training_definition:
        registry['profiles']['training'] = [p['id'] for p in training_definition['packages']]
        atomic_json(work / 'training-lock.json', json.loads(args.training_lock.read_text()))
    source = {'kind': 'registry-source', 'schema': 1, 'registry_id': f'sdk-{target}-acceptance',
              'target': target, 'season': '2027', 'channel': 'sdk-development', 'minimum_revision': 1,
              'archive_policy': dict(INDEFINITE_POLICY), 'public_key': keygen(keys / 'registry.pem'),
              'url': (store / target / 'registry/registry.json').as_uri()}
    source['tuf'] = demo_trust(keys / 'registry-tuf', 'sdk-registry', (store / target / 'registry/tuf').as_uri())
    atomic_json(work / 'registry-source.json', source)
    def publish_handoff(spec, label, publication_registry):
        # Use the same executable-preserving producer transfer as release CI.
        out = spec.parent
        handoff = release_tar(spec, work / 'handoffs' / label / 'release.tar')
        from installer_tooling.release_archive import extract
        unpacked = work / 'unpacked' / label
        extract(handoff, unpacked)
        if inventory(out) != inventory(unpacked):
            raise AssertionError('Publisher handoff changed payload bytes or modes')
        publisher = json.loads(spec.read_text())['publisher']
        publish(unpacked / 'spec.json', store, keys / f'{publisher}.pem', publication_registry, args.ifw)
        shutil.rmtree(unpacked)
        shutil.rmtree(out)
        handoff.unlink()

    bundles = {}
    static_inputs = {kind: static_documentation.import_legacy(args.static_docs_lock, releases[-1], kind,
                         work / ('static-docs-' + kind), args.cache, offline=args.offline) for kind in static_docs}
    static_publishers = {package['publisher']: kind for kind, package in static_docs.items()}
    compiler_inputs = None
    registry_revision = 1
    if cpp_definition:
        # Exercise the real Linux compiler repair as a package-only upgrade.
        # Its old bundle has an earlier authenticated registry revision; the full
        # SDK registry then adds publishers/components without changing the app.
        if target == 'linux-x64':
            previous = copy.deepcopy(registry)
            previous['repositories'] = {'toolchains': previous['repositories']['toolchains']}
            previous['repository_order'] = ['toolchains']
            previous['profiles'] = {'compiler': ['org.wpilib.toolchain.systemcore']}
            publish_registry(previous, source, keys / 'registry.pem', 1, store / target / 'registry')
            old_view = refresh(source, work / 'cache')
            old_inputs = toolchain_packages.normalize(args.toolchain_lock, 'v2027-1', target,
                                                       work / 'old-compiler-inputs', args.cache, offline=args.offline)
            old_spec = toolchain_packages.package_inputs(args.toolchain_lock, 'v2027-1', target,
                                                         old_inputs, work / 'old-compiler-release', revision=1)
            publish_handoff(old_spec, 'old-compiler', previous)
            shutil.rmtree(old_inputs)
            bundles['old-compiler'] = str(assemble(previous, work / 'bundle-old-compiler', keys / 'bundle.pem',
                                                  work / 'cache', registry_record=old_view.record,
                                                  registry_evidence=old_view.tuf_evidence))
            registry_revision = 2
        compiler_inputs = toolchain_packages.normalize(args.toolchain_lock, compiler_release, target,
                                                       work / 'compiler-inputs', args.cache, offline=args.offline,
                                                       debugger_inputs=args.debugger_inputs if target == 'linux-x64' else None)
    publish_registry(registry, source, keys / 'registry.pem', registry_revision, store / target / 'registry')
    view = refresh(source, work / 'cache')
    for revision, (release, supplied) in enumerate(zip(releases, [args.baseline_inputs, args.candidate_inputs]), 1):
        print(f'Preparing {release}', flush=True)
        inputs = supplied or import_legacy(args.lock, release, target, work / f'inputs-{revision}',
                                           args.cache, offline=args.offline)
        publication_revision = revision + registry_revision - 1
        cpp_spec = None
        if cpp_definition:
            cpp_inputs = cpp_packages.import_legacy(args.cpp_lock, release, target, work / f'cpp-inputs-{revision}',
                                                    args.cache, offline=args.offline)
            cpp_spec = cpp_packages.package_inputs(args.cpp_lock, release, target, cpp_inputs,
                                                   work / f'cpp-release-{revision}', revision=publication_revision)
            shutil.rmtree(cpp_inputs)
        tools_spec = None
        if tool_definition:
            tool_inputs = native_tool_packages.import_legacy(args.tools_lock, release, target, work / f'tool-inputs-{revision}', args.cache, offline=args.offline)
            tools_spec = native_tool_packages.package_inputs(args.tools_lock, release, target, tool_inputs, work / f'tool-release-{revision}', revision=publication_revision)
            shutil.rmtree(tool_inputs)
        docs_spec = None
        training_spec = None
        if training_definition:
            training_inputs = training_packages.import_legacy(args.training_lock, release, target,
                               work / f'training-inputs-{revision}', args.cache, offline=args.offline)
            training_spec = training_packages.package_inputs(args.training_lock, release, target, training_inputs,
                               work / f'training-release-{revision}', revision=publication_revision)
            shutil.rmtree(training_inputs)
        if docs_definition:
            docs_inputs = documentation_packages.import_legacy(args.docs_lock, release, work / f'docs-inputs-{revision}', args.cache, offline=args.offline)
            docs_spec = documentation_packages.package_inputs(args.docs_lock, release, target, docs_inputs, work / f'docs-release-{revision}', revision=publication_revision)
            shutil.rmtree(docs_inputs)
            if args.discard_downloads:
                imported_docs = documentation_packages.release_definition(args.docs_lock, release)
                (args.cache / imported_docs['archive']['sha256']).unlink(missing_ok=True)
        if supplied is None and args.discard_downloads:
            _, imported = release_definition(args.lock, release, target)
            (args.cache / imported['archive']['sha256']).unlink(missing_ok=True)
        for publisher in registry['repository_order']:
            out = work / f'release-{revision}' / publisher
            if publisher in static_publishers:
                kind = static_publishers[publisher]
                spec = static_documentation.package_inputs(args.static_docs_lock, releases[-1], kind, target,
                         static_inputs[kind], out, revision=publication_revision, channel=registry['channel'])
            elif publisher == 'toolchains':
                spec = toolchain_packages.package_inputs(args.toolchain_lock, compiler_release, target,
                                                         compiler_inputs, out, revision=publication_revision)
            else:
                spec = package_inputs(args.lock, release, target, inputs, out,
                                      publisher=publisher, revision=publication_revision)
            fragments = [value for value in (tools_spec, docs_spec, cpp_spec, training_spec) if value is not None]
            if publisher == 'core' and fragments:
                composed = work / f'composed-{revision}'
                spec = compose([spec, *fragments], composed, registry['repositories']['core']['components'])
                shutil.rmtree(out)
                out = composed
                for fragment in fragments:
                    shutil.rmtree(fragment.parent)
            publish_handoff(spec, f'{revision}-{publisher}', registry)
        if supplied is None:
            shutil.rmtree(inputs)  # The immutable repositories now own the verified bytes.
        bundle = assemble(registry, work / f'bundle-{revision}', keys / 'bundle.pem', work / 'cache',
                          registry_record=view.record, registry_evidence=view.tuf_evidence)
        bundles['baseline' if revision == 1 else 'candidate'] = str(bundle)
    if compiler_inputs:
        shutil.rmtree(compiler_inputs)
    for inputs in static_inputs.values():
        shutil.rmtree(inputs)
    atomic_json(work / 'bundles.json', bundles)
    # These are publisher-side download/verification copies. Client acceptance
    # starts with the bundle and its own empty cache, never this assembly cache.
    shutil.rmtree(work / 'cache')
    print(work / 'registry-source.json', flush=True)


def verify_network_isolation(*, macos_sandbox=True):
    try:
        with socket.create_connection(('1.1.1.1', 443), timeout=3):
            pass
    except OSError as error:
        if sys.platform == 'darwin' and macos_sandbox and error.errno not in (errno.EPERM, errno.EACCES):
            raise ValueError('macOS outbound probe did not demonstrate sandbox denial') from error
    else:
        raise ValueError('Offline network restriction did not block outbound TCP')
    # The sandbox must permit local daemon IPC while denying external peers.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
        server.settimeout(3)
        server.bind(('127.0.0.1', 0))
        server.listen(1)
        with socket.create_connection(server.getsockname(), timeout=3):
            connection, _ = server.accept()
            connection.close()
    if sys.platform == 'darwin':
        # Chromium's singleton profile lock uses filesystem-local socket IPC.
        # Test that allowance separately from Gradle's IPv4 loopback sockets.
        with tempfile.TemporaryDirectory(prefix='wpi-') as directory:
            address = str(Path(directory) / 's')
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
                server.settimeout(3)
                server.bind(address)
                server.listen(1)
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
                    client.settimeout(3)
                    client.connect(address)
                    connection, _ = server.accept()
                    connection.close()



def worker(args):
    diagnostic = getattr(args, 'network_diagnostic', False)
    if diagnostic and (os.name != 'nt' or os.environ.get('GITHUB_ACTIONS') != 'true'):
        raise ValueError('Network diagnostics require a disposable Windows GitHub runner')
    target = args.target
    if target != host_target():
        raise ValueError('SDK native acceptance target differs from host')
    if sys.platform == 'darwin' or args.isolation == 'user-scoped-firewall':
        verify_network_isolation()
    work = args.work.resolve()
    state = work / 'native'
    state.mkdir()
    root = state / 'SDK installation'
    media = state / 'media'
    media.mkdir()
    bundles = json.loads((work / 'bundles.json').read_text())
    for name, path in bundles.items():
        destination = media / (name + '.zip')
        try:
            os.link(path, destination)
        except OSError:
            shutil.copyfile(path, destination)
    # Make file:// fixture origins unavailable before the first offline install,
    # just as HTTPS origins are unreachable on a disconnected USB installation.
    # Transferred public fixtures omit publisher origins altogether.
    if (work / 'store').exists():
        shutil.rmtree(work / 'store')
    download = state / 'download'
    if sys.platform == 'darwin':
        shutil.copytree(args.app.resolve().parents[2], download / 'WPILib Manager.app')
    else:
        download.mkdir()
        shutil.copy2(args.app, app_path(download))
    application = app_path(download)
    home = state / 'home'
    home.mkdir()
    # Python drives the test outside the delivered application. Client calls have
    # no external runtimes on PATH; Gradle runs with the installed JDK only.
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(('JAVA_', 'JDK_', 'GRADLE_', 'PYTHON', 'VIRTUAL_ENV', 'WPILIB_ASSET'))}
    env.update(HOME=str(home), QT_QPA_PLATFORM='offscreen')
    checks = []
    progress = {'status': 'diagnostic-running' if diagnostic else 'running',
                'target': target, 'network': args.isolation, 'checks': checks}

    def checkpoint(operation, stage):
        if os.name == 'nt':
            progress.update(operation=operation, stage=stage,
                            resources=resource_snapshot(state, Path.home(), tempfile.gettempdir()))
            atomic_json(work / 'sdk-progress.json', progress)
            print('Windows SDK checkpoint: ' + json.dumps(progress), flush=True)

    def run(command, values=None, *, manager=False, timeout=300, image='ubuntu:26.04'):
        values = dict(values or {})
        if manager:
            values['PATH'] = str(state / 'no-external-runtimes')
        container_name = None
        if sys.platform == 'linux':
            container_name = 'wpilib-sdk-' + uuid.uuid4().hex
            container = [shutil.which('docker') or 'docker', 'run', '--rm', '--init', '--name', container_name, '--network', 'none', '--user', f'{os.getuid()}:{os.getgid()}',
                         '-v', f'{REPO}:{REPO}', '-w', str(state), '-e', f'HOME={home}',
                         '-e', 'QT_QPA_PLATFORM=offscreen']
            for key, value in values.items():
                container += ['-e', f'{key}={value}']
            command = [*container, image, *map(str, command)]
        # Hosted Windows CI already runs this entire tree under a network-denied
        # user. Standalone Windows checks retain their per-operation policy.
        context = nullcontext()
        if os.name == 'nt' and not diagnostic and args.isolation != 'user-scoped-firewall':
            context = (windows_ci_firewall(max_seconds=timeout + 60, diagnostics=state / 'firewall') if os.environ.get('GITHUB_ACTIONS') == 'true'
                       else windows_firewall([], all_outbound=True))
        try:
            with context:
                if os.name == 'nt' and not diagnostic:
                    verify_network_isolation()
                return run_bounded(command, env=env | values, cwd=state, timeout=timeout)
        finally:
            if container_name is not None:
                # Docker containers are owned by the daemon, not the CLI process
                # group. Remove one explicitly if a timed-out client left it alive.
                subprocess.run([shutil.which('docker') or 'docker', 'rm', '-f', container_name],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)

    def cli(name, command, *extra, ok=True):
        print('Running ' + name, flush=True)
        checkpoint(name, 'starting')
        # The complete SDK includes large toolchain preimages and tens of thousands
        # of documented files. On hosted Intel macOS, authenticated staging and
        # commit verification can exceed the five-minute small-fixture budget.
        # Keep read-only checks short, but bound full mutations at fifteen minutes.
        timeout = 900 if command in {'install', 'update', 'remove', 'uninstall', 'recover'} else 300
        result = run([application, '--command', command, '--root', root, *extra], manager=True, timeout=timeout)
        (state / (name + '.log')).write_text(result.stdout + result.stderr, encoding='utf-8')
        try:
            value = json.loads(result.stdout)
        except ValueError as exc:
            raise AssertionError(f'{name}: no JSON response; inspect {state / (name + ".log")}: {result.stderr[-4000:]}') from exc
        if (result.returncode == 0) != ok or (value['status'] == 'ok') != ok:
            raise AssertionError(f'{name}: {value}')
        checks.append({'name': name, 'passed': True})
        checkpoint(name, 'completed')
        print('Passed ' + name, flush=True)
        return value

    lock = json.loads(args.lock.read_text())
    releases = acceptance_releases(lock)
    definitions = [release_definition(args.lock, tag, target)[1] for tag in releases]
    tool_lock = work / 'tools-lock.json'
    tool_definitions = [native_tool_packages.release_definition(tool_lock, tag, target)[1] for tag in releases] if tool_lock.exists() else []
    for index, tools in enumerate(tool_definitions):
        definitions[index]['packages'].extend(tools['packages'])
    training_lock = work / 'training-lock.json'
    training_definitions = [training_packages.release_definition(training_lock, tag, target)[1] for tag in releases] if training_lock.exists() else []
    for index, training in enumerate(training_definitions):
        definitions[index]['packages'].extend(training['packages'])

    docs_lock = work / 'docs-lock.json'
    docs_definitions = [documentation_packages.release_definition(docs_lock, tag) for tag in releases] if docs_lock.exists() else []
    static_docs_lock = work / 'static-docs-lock.json'
    static_kinds = list(static_documentation.KINDS) if static_docs_lock.exists() else []
    for docs in docs_definitions:
        docs['packages'].extend(static_documentation.release_definition(static_docs_lock, releases[-1], kind)[1]
                                for kind in static_kinds)
    for index, docs in enumerate(docs_definitions):
        definitions[index]['packages'].extend(docs['packages'])

    cpp_lock = work / 'cpp-lock.json'
    cpp_definitions = []
    compiler_definition = None
    compiler_lock = work / 'toolchain-lock.json'
    if cpp_lock.exists():
        compiler_release = json.loads((work / 'compiler-recipe.json').read_text())['release']
        compiler_definition = toolchain_packages.release_definition(compiler_lock, compiler_release, target)[2]
        cpp_definitions = [cpp_packages.release_definition(cpp_lock, tag, target)[1] for tag in releases]
        for index, cpp in enumerate(cpp_definitions):
            definitions[index]['packages'].extend([cpp['package'], compiler_definition['package']])

    def installed(index):
        packages = definitions[index]['packages']
        assert installed_packages(root) == {p['id']: p['version'] for p in packages}
        for package in packages:
            verify_installed(root, {'owned_files': list(package['files']), 'file_records': package['files']})
            if 'executable' in package:
                if package['id'] == toolchain_packages.COMPONENT:
                    system, architectures = binary_architectures(root / package['executable'])
                    assert system == target.split('-')[0] and target.split('-')[1] in architectures
                else:
                    verify_app(root, {'upstream': {'executable': package['executable']}}, target)
                if os.name == 'nt':
                    verify_private_runtime(root / package['executable'])

    def tool_windows(name, index):
        if not tool_definitions:
            return
        print('Running ' + name, flush=True)
        for package in tool_definitions[index]['packages']:
            verify_installed(root, {'owned_files': list(package['files']), 'file_records': package['files']})
        prefix = ['/usr/bin/xvfb-run', '-a', '/usr/bin/python3'] if sys.platform == 'linux' else [sys.executable]
        result = run([*prefix, REPO / 'tools/check_tool_windows.py', '--lock', tool_lock,
                      '--release', releases[index], '--target', target, '--root', root, '--output', state / name],
                     image='wpilib-native-tools-runtime:26.04')
        (state / (name + '.log')).write_text(result.stdout + result.stderr, encoding='utf-8')
        if result.returncode:
            raise AssertionError(f'{name}: native tool startup failed: {(result.stdout + result.stderr)[-4000:]}')
        evidence = json.loads((state / name / 'windows.json').read_text())
        assert {c['component'] for c in evidence['checks']} == {p['id'] for p in tool_definitions[index]['packages']}
        checks.append({'name': name, 'passed': True, 'windows': evidence['checks']})
        print('Passed ' + name, flush=True)

    def documentation(name, index):
        if not docs_definitions:
            return
        print('Running ' + name, flush=True)
        for package in docs_definitions[index]['packages']:
            verify_installed(root, {'owned_files': list(package['files']), 'file_records': package['files']})
        if sys.platform == 'linux':
            prefix, browser = ['/usr/bin/python3'], '/usr/bin/chromium'
        else:
            prefix = [sys.executable]
            if __package__:
                from .check_documentation import native_browser
            else:
                from check_documentation import native_browser
            browser = native_browser()
        result = run([*prefix, REPO / 'tools/check_documentation.py', '--root', root,
                      '--browser', browser, '--output', state / name],
                     image='wpilib-documentation-acceptance:12', timeout=900)
        (state / (name + '.log')).write_text(result.stdout + result.stderr, encoding='utf-8')
        if result.returncode:
            raise AssertionError(f'{name}: offline documentation failed: {(result.stdout + result.stderr)[-4000:]}')
        report = json.loads((state / name / 'documentation-report.json').read_text())
        assert len(report['browser']) == 3 and report['browser'][-1]['math_typeset'], report
        checks.append({'name': name, 'passed': True, 'documentation': report})
        for kind in static_kinds:
            evidence = state / name / kind
            result = run([*prefix, REPO / 'tools/check_static_documentation.py', '--root', root,
                          '--kind', kind, '--browser', browser, '--work', evidence,
                          '--report', evidence / 'report.json'], image='wpilib-documentation-acceptance:12', timeout=900)
            (state / (name + '-' + kind + '.log')).write_text(result.stdout + result.stderr, encoding='utf-8')
            if result.returncode:
                raise AssertionError(f'{name}/{kind}: offline documentation failed: {(result.stdout + result.stderr)[-4000:]}')
            static_report = json.loads((evidence / 'report.json').read_text())
            assert static_report['status'] == 'passed' and static_report['checks'], static_report
            checks.append({'name': name + '-' + kind, 'passed': True, 'documentation': static_report})
        print('Passed ' + name, flush=True)

    def compile_project(name, tag):
        print('Running ' + name, flush=True)
        project = state / name
        shutil.copytree(REPO / 'packaging/sdk/java', project,
                        ignore=shutil.ignore_patterns('build', '.gradle', 'closure.json'))
        gradle = root / 'gradle/distributions' / definitions[releases.index(tag)]['gradle']['directory']
        java = root / ('jdk/bin/java.exe' if os.name == 'nt' else 'jdk/bin/java')
        java_options = {}
        if __package__:
            from .training_acceptance import prepare_project
        else:
            from training_acceptance import prepare_project
        training = prepare_project(root, project, 'java')
        if training:
            java_options['TRAINING_SUPPORT'] = '1'
        if sys.platform == 'darwin':
            # Seatbelt's localhost matcher does not recognize IPv4-mapped IPv6
            # peers. Use real AF_INET sockets in every child JVM for local IPC.
            java_options['JAVA_TOOL_OPTIONS'] = '-Djava.net.preferIPv4Stack=true'
        # Invoke Gradle's actual CLI JAR with the installed Java executable. This
        # avoids relying on a host shell/JDK and exercises paths containing spaces.
        result = run([java, '-Xmx64m', '-Xms64m',
                      f'-javaagent:{gradle / "lib/agents/gradle-instrumentation-agent-9.4.1.jar"}',
                      '-Dorg.gradle.appname=gradle', '-jar', gradle / 'lib/gradle-gradle-cli-main-9.4.1.jar',
                      '-p', project, '--offline', '--no-daemon', 'test', 'sdkClosure'],
                     {'SDK_ROOT': str(root), 'SDK_VERSION': tag[1:], 'JAVA_HOME': str(root / 'jdk'),
                      'GRADLE_USER_HOME': str(project / 'gradle-home'), **java_options}, timeout=300)
        (state / (name + '.log')).write_text(result.stdout + result.stderr, encoding='utf-8')
        if result.returncode:
            raise AssertionError(f'{name}: inspect {state / (name + ".log")}: {(result.stdout + result.stderr)[-4000:]}')
        resolved = json.loads((project / 'closure.json').read_text())
        coordinates = sorted({':'.join(str(row[key] or '') for key in
                                      ('group', 'name', 'version', 'classifier', 'extension')) for row in resolved})
        expected = list(definitions[releases.index(tag)]['resolution']['artifacts'])
        if training:
            classifier = 'windowsx86-64' if target == 'windows-x64' else 'osxuniversal' if target.startswith('macos-') else 'linuxx86-64'
            expected += [f'org.wpilib.{kind}Vendordep:{kind}Vendordep-java:{tag[1:]}::jar' for kind in ('romi', 'xrp')]
            expected += [f'org.wpilib.halsim:halsim_xrp:{tag[1:]}:{classifier}{variant}:zip' for variant in ('', 'debug')]
        if coordinates != sorted(expected):
            raise AssertionError(f'{name}: resolved SDK closure differs from target lock')
        if training:
            import xml.etree.ElementTree as ET
            result = ET.parse(project / 'build/test-results/test/TEST-frc.robot.TrainingTest.xml').getroot()
            assert result.get('tests') == '1' and result.get('failures') == result.get('errors') == result.get('skipped') == '0'
            assert result.find("testcase[@name='installedTrainingApisUseTheSimulatedHal()']") is not None
        checks.append({'name': name, 'passed': True, 'training': training})
        print('Passed ' + name, flush=True)

    def cpp_project(name, index):
        if not cpp_definitions:
            return
        print('Running ' + name, flush=True)
        report = build_cpp(root, state / name, target, releases[index], definitions[index], run)
        checks.append({'name':name, 'passed':True, 'cpp':report})
        print('Passed ' + name, flush=True)

    def debugger(name):
        if compiler_definition is None:
            return
        print('Running ' + name, flush=True)
        report = check_debugger(root, state / name, target, run)
        checks.append({'name':name, 'passed':True, 'debugger':report})
        print('Passed ' + name, flush=True)

    if 'old-compiler' in bundles:
        old = toolchain_packages.release_definition(compiler_lock, 'v2027-1', target)[2]['package']
        cli('old-compiler-offline-install', 'install', '--bundle', media / 'old-compiler.zip',
            '--profile', 'compiler', '--accept-licenses')
        assert installed_packages(root) == {old['id']:old['version']}
        verify_installed(root, {'owned_files':list(old['files']), 'file_records':old['files']})
        cli('compiler-only-offline-upgrade', 'update', '--bundle', media / 'baseline.zip',
            '--package', toolchain_packages.COMPONENT, '--accept-licenses')
        current = compiler_definition['package']
        assert installed_packages(root) == {current['id']:current['version']}
        verify_installed(root, {'owned_files':list(current['files']), 'file_records':current['files']})
        debugger('upgraded-compiler-debugger')
        cli('remove-repaired-compiler', 'remove', '--package', toolchain_packages.COMPONENT, '--accept-licenses')
        assert installed_packages(root) == {}
        assert all(not (root / name).exists() for name in current['files'])

    if docs_definitions:
        cli('independent-documentation-install', 'install', '--bundle', media / 'baseline.zip', '--profile', 'documentation', '--accept-licenses')
        assert installed_packages(root) == {p['id']: p['version'] for p in docs_definitions[0]['packages']}
        assert not (root / 'jdk').exists() and not (root / 'maven').exists()
        documentation('documentation-only-browser', 0)
    if tool_definitions:
        cli('independent-tools-install', 'install', '--bundle', media / 'baseline.zip', '--profile', 'tools', '--accept-licenses')
        assert installed_packages(root) == {p['id']: p['version'] for p in tool_definitions[0]['packages'] + (docs_definitions[0]['packages'] if docs_definitions else [])}
        assert not (root / 'jdk').exists() and not (root / 'maven').exists()
        tool_windows('tools-only-windows', 0)
    if training_definitions:
        before_training = installed_packages(root)
        cli('independent-training-install', 'install', '--bundle', media / 'baseline.zip', '--profile', 'training', '--accept-licenses')
        required = [p for p in definitions[0]['packages'] if p['id'] in
                    {'org.wpilib.sdk.common', 'org.wpilib.support.romi', 'org.wpilib.support.xrp'}]
        assert installed_packages(root) == before_training | {p['id']: p['version'] for p in required}
        assert not (root / 'jdk').exists()
    if cpp_definitions:
        cli('independent-cpp-install', 'install', '--bundle', media / 'baseline.zip', '--profile', 'cpp', '--accept-licenses')
        expected = [p for p in definitions[0]['packages'] if p['id'] != 'org.wpilib.java']
        assert installed_packages(root) == {p['id']:p['version'] for p in expected}
        java_package = next(p for p in definitions[0]['packages'] if p['id'] == 'org.wpilib.java')
        assert all(not (root / name).exists() for name in java_package['files'])
        for package in expected:
            verify_installed(root, {'owned_files':list(package['files']), 'file_records':package['files']})
        cpp_project('cpp-only-baseline-build', 0)
        debugger('cpp-only-debugger')
    profile = 'java-and-cpp' if cpp_definitions else 'java'
    cli('offline-install', 'install', '--bundle', media / 'baseline.zip', '--profile', profile, '--accept-licenses')
    installed(0)
    compile_project('baseline-build', releases[0])
    check_maven_resolution(application, None, root, state / 'maven-resolution',
                           state / 'maven-resolution.json', runner=run)
    checks.append({'name': 'offline-dynamic-maven-resolution', 'passed': True})
    # The unselected Java package still requires the previous SDK/GradleRIO pair.
    # Reject a partial shared-SDK upgrade before Qt can mutate any installed file.
    blocked = cli('incompatible-partial-upgrade', 'update', '--bundle', media / 'candidate.zip',
                  '--package', 'org.wpilib.sdk.common', '--accept-licenses', ok=False)
    assert 'requires a compatible version' in blocked.get('message', '')
    installed(0)
    cli('offline-upgrade', 'update', '--bundle', media / 'candidate.zip', '--accept-licenses')
    installed(1)
    old_files = {f for p in definitions[0]['packages'] for f in p['files']}
    new_files = {f for p in definitions[1]['packages'] for f in p['files']}
    removed = old_files - new_files
    assert removed and all(not (root / f).exists() for f in removed)
    checks.append({'name': 'obsolete-release-files-removed', 'passed': True, 'files': len(removed)})
    compile_project('upgraded-build', releases[1])
    cpp_project('upgraded-cpp-build', 1)
    debugger('upgraded-sdk-debugger')
    tool_windows('upgraded-tool-windows', 1)
    documentation('upgraded-documentation-browser', 1)
    shutil.rmtree(download)
    shutil.rmtree(media)
    # Both names of each media archive disappear. Fixture origins were removed
    # before installation; maintenance now has only the installed verified cache.
    assert not (work / 'store').exists()
    for path in bundles.values():
        Path(path).unlink()
    application = app_path(root)
    cli('retained-cache-verify', 'verify')
    if training_definitions:
        selected = [value for p in training_definitions[1]['packages'] for value in ('--package', p['id'])]
        cli('remove-training-support', 'remove', *selected, '--accept-licenses')
        assert all(not (root / name).exists() for p in training_definitions[1]['packages'] for name in p['files'])
        cli('reinstall-training-support-from-cache', 'install', '--profile', 'training', '--accept-licenses')
        installed(1)
    blocked = cli('dependency-removal-blocked', 'remove', '--package', 'org.wpilib.jdk', '--accept-licenses', ok=False)
    assert blocked.get('message', '').startswith('Cannot remove dependency of installed package ')
    cli('remove-java', 'remove', '--package', 'org.wpilib.java', '--accept-licenses')
    assert 'org.wpilib.java' not in installed_packages(root)
    cli('reinstall-java-from-cache', 'install', '--package', 'org.wpilib.java', '--accept-licenses')
    installed(1)
    compile_project('retained-maintenance-build', releases[1])
    if tool_definitions:
        selected = [value for p in tool_definitions[1]['packages'] for value in ('--package', p['id'])]
        cli('remove-native-tools', 'remove', *selected, '--accept-licenses')
        assert not any(p['id'] in installed_packages(root) for p in tool_definitions[1]['packages'])
        assert all(not (root / f).exists() for p in tool_definitions[1]['packages'] for f in p['files'])
        cli('reinstall-native-tools-from-cache', 'install', '--profile', 'tools', '--accept-licenses')
        installed(1)
        tool_windows('retained-tool-windows', 1)
    if docs_definitions:
        selected = [value for p in docs_definitions[1]['packages'] for value in ('--package', p['id'])]
        cli('remove-documentation', 'remove', *selected, '--accept-licenses')
        assert all(not (root / f).exists() for p in docs_definitions[1]['packages'] for f in p['files'])
        cli('reinstall-documentation-from-cache', 'install', '--profile', 'documentation', '--accept-licenses')
        installed(1)
        documentation('retained-documentation-browser', 1)
    if cpp_definitions:
        blocked = cli('compiler-dependency-removal-blocked', 'remove', '--package', toolchain_packages.COMPONENT,
                      '--accept-licenses', ok=False)
        assert blocked.get('message', '').startswith('Cannot remove dependency of installed package ')
        cli('remove-cpp', 'remove', '--package', cpp_packages.COMPONENT, '--accept-licenses')
        cli('remove-compiler', 'remove', '--package', toolchain_packages.COMPONENT, '--accept-licenses')
        removed_packages = [cpp_definitions[1]['package'], compiler_definition['package']]
        assert all(p['id'] not in installed_packages(root) for p in removed_packages)
        assert all(not (root / name).exists() for p in removed_packages for name in p['files'])
        cli('reinstall-cpp-from-cache', 'install', '--profile', 'cpp', '--accept-licenses')
        installed(1)
        cpp_project('retained-cpp-build', 1)
        debugger('retained-compiler-debugger')
    (root / 'user-project.txt').write_text('not package owned')
    cli('uninstall', 'uninstall', '--accept-licenses')
    assert (root / 'user-project.txt').read_text() == 'not package owned'
    assert all(not (root / f).exists() for f in new_files)
    atomic_json(work / 'sdk-report.json', {'status': 'diagnostic' if diagnostic else 'passed',
                                         'target': target, 'network': args.isolation, 'checks': checks})
    print(f'{len(checks)} real SDK checks passed', flush=True)


def app_path(root):
    return root / ('WPILibManager.exe' if os.name == 'nt' else
                   'WPILib Manager.app/Contents/MacOS/wpilib-manager' if sys.platform == 'darwin' else 'wpilib-manager')


def check(args):
    if (os.name == 'nt' and os.environ.get('GITHUB_ACTIONS') == 'true'
            and not getattr(args, 'network_diagnostic', False)):
        command = [sys.executable, '-u', str(Path(__file__).resolve()), 'worker',
                   '--work', str(args.work.resolve()), '--app', str(args.app.resolve()),
                   '--lock', str(args.lock.resolve()), '--target', args.target,
                   '--isolation', 'user-scoped-firewall']
        windows_offline(command, cwd=REPO, read_paths=[REPO, args.app.resolve().parent],
                        write_paths=[args.work.resolve()],
                        report=args.work.parent / (args.work.name + '-isolation') / 'report.json', timeout=5400)
        return
    if sys.platform == 'linux' or os.name == 'nt':
        args.isolation = ('enabled-diagnostic' if getattr(args, 'network_diagnostic', False) else
                          'per-operation-test-application-firewall' if os.name == 'nt' else 'docker-network-none')
        worker(args)
        return
    command = [sys.executable, str(Path(__file__).resolve()), 'worker', '--work', str(args.work.resolve()),
               '--app', str(args.app.resolve()), '--lock', str(args.lock.resolve()), '--target', args.target]
    context = nullcontext()
    if sys.platform == 'darwin':
        # Gradle uses loopback TCP and Chromium uses Unix-domain profile sockets.
        # Both are local IPC; all external network access remains denied.
        command = ['sandbox-exec', '-p', MACOS_OFFLINE_POLICY, *command, '--isolation', 'sandbox-exec-local-ipc-only']
    else:
        raise ValueError('Unsupported native SDK acceptance host')
    with context:
        subprocess.run(command, check=True, timeout=5400)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['prepare', 'check', 'worker'])
    parser.add_argument('--lock', type=Path, default=REPO / 'packaging/wpilib-sdk-lock.json')
    parser.add_argument('--tools-lock', type=Path, help='Compose all five native tools into the same core publisher and test their lifecycle')
    parser.add_argument('--docs-lock', type=Path, help='Compose the two API documentation packages and test offline rendering through maintenance')
    parser.add_argument('--static-docs-lock', type=Path, help='Include alpha-8 user guide and Python API documentation as independent publishers')
    parser.add_argument('--training-lock', type=Path, help='Include Romi/XRP support and exercise the vendor APIs in offline Java/C++ builds')
    parser.add_argument('--cpp-lock', type=Path, help='Include C++ libraries and the Systemcore compiler in native acceptance')
    parser.add_argument('--toolchain-lock', type=Path, default=REPO / 'packaging/wpilib-toolchain-lock.json')
    parser.add_argument('--debugger-inputs', type=Path, help='Locked Linux debugger payload from the source build')
    parser.add_argument('--work', type=Path, required=True)
    parser.add_argument('--ifw', type=Path, default=REPO / '.tools/ifw')
    parser.add_argument('--cache', type=Path, default=REPO / 'build/upstream-cache')
    parser.add_argument('--offline', action='store_true')
    parser.add_argument('--network-diagnostic', action='store_true',
                        help='Windows GitHub runner diagnosis only; never offline release acceptance')
    parser.add_argument('--discard-downloads', action='store_true', help='Delete each locked cache archive after import (disposable CI caches only)')
    parser.add_argument('--target', default=host_target())
    parser.add_argument('--isolation', default='none')
    parser.add_argument('--baseline-inputs', type=Path)
    parser.add_argument('--candidate-inputs', type=Path)
    parser.add_argument('--app', type=Path)
    args = parser.parse_args()
    if args.network_diagnostic and (os.name != 'nt' or os.environ.get('GITHUB_ACTIONS') != 'true'
                                    or args.action == 'prepare'):
        parser.error('Network diagnostics require check/worker on a disposable Windows GitHub runner')
    if args.action in ('check', 'worker') and args.app is None:
        parser.error('check requires --app built with this workspace registry-source.json')
    {'prepare': prepare, 'check': check, 'worker': worker}[args.action](args)


if __name__ == '__main__':
    main()
