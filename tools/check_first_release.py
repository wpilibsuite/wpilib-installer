"""Native full-catalog, fixed-root, managed-editor and retained maintenance gate.

Run only in the disposable offline environment prepared by the orchestrator.
Reports describe automated native checks, not manual hardware acceptance.
The explicit Windows network diagnostic is never reported as release acceptance.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import time
from urllib.parse import unquote, urlsplit

from installer_tooling.common import atomic_json, digest, safe_path
from installer_tooling.offline_acceptance import host_target
from installer_tooling.payload import inventory, verify_installed
from installer_tooling.macos_ci_firewall import macos_ci_firewall

if __package__:
    from .native_process import run_bounded, WindowsOwnedProcess
    from .check_sdk_packages import verify_network_isolation
    from .check_tool_windows import linux, windows, macos, linux_screenshot, WindowUnavailable
    from .windows_resources import snapshot as resource_snapshot
    from .windows_offline import run as windows_offline
else:
    from native_process import run_bounded, WindowsOwnedProcess
    from check_sdk_packages import verify_network_isolation
    from check_tool_windows import linux, windows, macos, linux_screenshot, WindowUnavailable
    from windows_resources import snapshot as resource_snapshot
    from windows_offline import run as windows_offline

REPO = Path(__file__).resolve().parents[1]


def manager(root):
    return root / ('WPILibManager.exe' if os.name == 'nt' else
                   'WPILib Manager.app/Contents/MacOS/wpilib-manager' if sys.platform == 'darwin' else 'wpilib-manager')


def fixed_root(year_folder='2027'):
    if '/' in str(safe_path(year_folder)):
        raise ValueError('Expected one installation year folder')
    if os.name == 'nt':
        return Path(os.environ.get('PUBLIC') or 'C:/Users/Public') / 'wpilib' / year_folder
    if sys.platform == 'darwin':
        return Path.home() / 'wpilib' / year_folder
    return Path(os.environ.get('XDG_DATA_HOME') or Path.home() / '.local/share') / 'wpilib' / year_folder


def windows_resources():
    return resource_snapshot(fixed_root(), Path.cwd(), Path.home())


def prepare_windows_profile(work):
    # Use the runner's work volume for the disposable public profile. The
    # manager, VS Code and GradleRIO must all discover the same default root.
    public = work / 'Public'
    public.mkdir()
    os.environ['PUBLIC'] = str(public)


def stop_editor(pid, owned=None):
    if os.name == 'nt':
        assert owned is not None and owned.pid == pid
        owned.stop_tree()
    else:
        try:
            os.killpg(pid, signal.SIGTERM)
        except ProcessLookupError:
            return
        deadline = time.monotonic() + 15
        while True:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                break
            if time.monotonic() > deadline:
                os.killpg(pid, signal.SIGKILL)
                break
            time.sleep(.1)
        # The detached editor owns its profile's single-instance socket. Its
        # termination must finish before starting an extension-test instance.
        deadline = time.monotonic() + 10
        while True:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                break
            if time.monotonic() > deadline:
                raise AssertionError('Managed editor did not exit after termination')
            time.sleep(.1)


def run_editor_probe(arguments, env, work, output):
    # On a cold Intel Mac, Code can exit successfully before the extension
    # host starts. The probe marks its report before doing any work.
    output.unlink(missing_ok=True)
    for attempt in range(2):
        result = run_bounded(arguments, env=env, cwd=work, timeout=240)
        log = output.with_suffix('.log')
        log.write_text(result.stdout + result.stderr, encoding='utf-8')
        if result.returncode:
            raise AssertionError(f'{output.stem} exited with {result.returncode}, see {log}')
        if output.exists():
            report = json.loads(output.read_text(encoding='utf-8'))
            if report.get('status') != 'passed':
                raise AssertionError(f'{output.stem} did not pass, see {output}')
            return
        if sys.platform != 'darwin' or attempt:
            raise AssertionError(f'{output.stem} exited without starting the probe, see {log}')
        log.replace(output.with_suffix('.first-launch.log'))
        print(f'Retrying {output.stem} after Code exited before probe startup', flush=True)


def exercise(args):
    diagnostic = args.network_diagnostic
    if not diagnostic:
        verify_network_isolation(macos_sandbox=False)
    work, fixture, report = args.work.resolve(), args.fixture.resolve(), args.report.resolve()
    work.mkdir(parents=True, exist_ok=False)
    if os.name == 'nt':
        prepare_windows_profile(work)
        print('Initial Windows resources: ' + json.dumps(windows_resources()), flush=True)
    report.parent.mkdir(parents=True, exist_ok=True)
    config = json.loads((fixture / 'acceptance-input.json').read_text())
    catalog = json.loads((fixture / 'catalog.json').read_text())
    assert config['kind'] == 'first-release-acceptance-input' and config['target'] == host_target()
    robotpy = 'python' in catalog['profiles']
    assert len(catalog['publishers']) == 9
    assert (len(catalog['versions']), len(catalog['profiles'])) == ((28, 9) if robotpy else (24, 7))
    root = fixed_root(catalog['wpilib_year_folder'])
    if root.exists():
        raise ValueError('Fixed-root acceptance requires a pristine disposable user: ' + str(root))
    media = work / 'original media'; media.mkdir()
    bundle = media / 'bundle.zip'; shutil.copyfile(fixture / config['bundle'], bundle)
    assert digest(bundle) == config['bundle_sha256']
    sidecar = media / config['editor']['download_name']; shutil.copyfile(fixture / sidecar.name, sidecar)
    download = work / 'original download'
    if sys.platform == 'darwin':
        shutil.copytree(args.app.resolve().parents[2], download / 'WPILib Manager.app')
    else:
        download.mkdir(); shutil.copy2(args.app, manager(download))
    application = manager(download)
    application_hash = digest(application)
    evidence = {'schema': 1, 'status': 'running', 'target': host_target(), 'application_sha256': application_hash,
                'bundle_sha256': config['bundle_sha256'], 'network': 'enabled-diagnostic' if diagnostic else 'verified-offline', 'checks': []}
    def record(name, **details):
        if os.name == 'nt':
            details['resources'] = windows_resources()
        evidence['checks'].append({'name': name, 'passed': True, **details})
        atomic_json(report, evidence)
        print('Passed', name, flush=True)
    def cli(name, command, *extra, executable=None):
        env = dict(os.environ, PATH='/no-external-runtimes', QT_QPA_PLATFORM='offscreen')
        result = run_bounded([executable or application, '--command', command, *extra], cwd=work, env=env, timeout=1200)
        (report.parent / (name + '.log')).write_text(result.stdout + '\n' + result.stderr, encoding='utf-8')
        if result.returncode:
            raise AssertionError(name + ': ' + result.stderr[-4000:] + result.stdout[-2000:])
        value = json.loads(result.stdout)
        assert value['status'] == 'ok', value
        return value
    source = ['--bundle', bundle, '--asset', sidecar]
    for name, closure in catalog['profile_closures'].items():
        plan = cli('plan-' + name, 'plan', '--operation', 'install', '--profile', name, *source)
        assert {p['id'] for p in plan['changes']} == set(closure)
        assert plan['payload_sizes_complete'], f'Incomplete payload sizes for {name}'
        assert plan['storage']['sufficient'], (name, plan['storage'])
    record('nine-profile-closures-and-storage' if robotpy else 'seven-profile-closures-and-storage')
    profile = Path.home() / '.wpilib-manager/editor' / hashlib.sha256(str(root).encode()).hexdigest()[:24]
    projects = work / 'projects with spaces'; projects.mkdir()
    executable = root / ('vscode/Code.exe' if os.name == 'nt' else
                         'vscode/Visual Studio Code.app/Contents/MacOS/Code' if sys.platform == 'darwin' else 'vscode/VSCode-linux-x64/code')
    editor_env = dict(os.environ)
    editor_env.pop('JAVA_HOME', None)
    editor_env.pop('GRADLE_USER_HOME', None)
    editor_env.pop('QT_QPA_PLATFORM', None)
    editor_env.pop('LD_LIBRARY_PATH', None)
    def editor_probe(phase):
        output = report.parent / ('editor-' + phase + '.json')
        env = dict(editor_env, WPILIB_PROBE_PHASE=phase, WPILIB_PROBE_REPORT=str(output),
                   WPILIB_PROBE_PROJECTS=str(projects), WPILIB_EXPECTED_SDK=str(root))
        arguments = [executable, '--user-data-dir', profile / 'user-data', '--extensions-dir', profile / 'extensions',
                     '--disable-updates', '--disable-workspace-trust', '--extensionDevelopmentPath=' + str(REPO / 'tools/editor_probe'),
                     '--extensionTestsPath=' + str(REPO / 'tools/editor_probe/test.js')]
        if phase in ('java', 'cpp'): arguments.append(projects / phase)
        if phase in ('python', 'python-mixed'): arguments.append(projects / 'Python Robot')
        run_editor_probe(arguments, env, work, output)
        record('editor-' + phase)
    def launch_window(name, command):
        launch = cli('managed-' + name + '-launch', command)
        closed_by_manager = False
        pid = launch['process_id']; probe = windows if os.name == 'nt' else macos if sys.platform == 'darwin' else linux
        owned = WindowsOwnedProcess(pid, root) if os.name == 'nt' else None
        try:
            deadline = time.monotonic() + 60
            while True:
                if time.monotonic() > deadline: raise AssertionError('No stable managed application window: ' + name)
                visible = [p for p in probe(pid) if p['width'] >= 200 and p['height'] >= 150]
                if visible:
                    time.sleep(2)
                    # Tools may replace a startup window. Never reuse a window
                    # identifier or dimensions captured before the settling wait.
                    visible = [p for p in probe(pid) if p['width'] >= 200 and p['height'] >= 150]
                    if not visible:
                        continue
                    if sys.platform == 'linux':
                        try:
                            linux_screenshot(visible[0], report.parent / ('managed-' + name + '.png'))
                        except WindowUnavailable:
                            continue
                    record('manager-launched-native-' + name, windows=visible)
                    if name == 'glass':
                        env = dict(os.environ, PATH='/no-external-runtimes', QT_QPA_PLATFORM='offscreen')
                        refused = run_bounded([application, '--command', 'remove', '--package', 'org.wpilib.glass',
                                               '--accept-licenses'], cwd=work, env=env, timeout=120)
                        text = refused.stdout + refused.stderr
                        (report.parent / 'running-tool-removal.log').write_text(text, encoding='utf-8')
                        assert refused.returncode != 0 and 'Close running installed applications' in text
                        assert cli('running-tool-inventory', 'list')['inventory'] == catalog['versions']
                        assert probe(pid), 'Preflight must leave the user application running'
                        record('running-tool-blocks-removal-without-changes')
                        removal = cli('review-running-tool-removal', 'plan', '--operation', 'remove', '--package', 'org.wpilib.glass')
                        approvals = removal['running_applications']
                        assert len(approvals) == 1 and approvals[0]['pid'] == pid
                        cli('approved-running-tool-removal', 'remove', '--package', 'org.wpilib.glass',
                            '--expected-plan', removal['plan_id'], '--close-application', approvals[0]['token'], '--accept-licenses')
                        closed_by_manager = True
                        assert not probe(pid), 'Approved tool window remained open'
                        assert 'org.wpilib.glass' not in cli('after-approved-close', 'list')['inventory']
                        cli('restore-closed-tool', 'install', '--package', 'org.wpilib.glass', '--accept-licenses')
                        record('approved-running-tool-shutdown-and-removal')
                    break
                if time.monotonic() > deadline: raise AssertionError('No managed application window: ' + name)
                time.sleep(.1)
        finally:
            try:
                if not closed_by_manager:
                    stop_editor(pid, owned)
            finally:
                if owned is not None:
                    owned.close()
    if robotpy:
        python_only = cli('install-python', 'install', '--profile', 'python', *source, '--accept-licenses')
        assert set(python_only['inventory']) == set(catalog['profile_closures']['python'])
        assert len(python_only['inventory']) == 8
        python_files = inventory(root / 'robotpy')
        launch_window('python-editor', 'launch-editor')
        editor_probe('python-create')
        editor_probe('python')
        helper = root / 'robotpy/sdk' / ('robotpy.cmd' if os.name == 'nt' else 'robotpy')
        result = run_bounded([helper, 'check-deploy'], cwd=projects / 'Python Robot', env=editor_env, timeout=120)
        assert result.returncode == 0, result.stderr
        assert inventory(root / 'robotpy') == python_files
        record('python-only-project-and-deployment-cache')
    editor_env.update(JAVA_HOME=str(root / 'jdk/25'), GRADLE_USER_HOME=str(profile / 'gradle'))
    installed = cli('install-full', 'install', '--profile', 'full', *source, '--accept-licenses')
    assert installed['inventory'] == catalog['versions'] and Path(installed['installation']) == root
    state = json.loads((root / '.wpilib-manager.json').read_text())
    for package in state['packages'].values():
        verify_installed(root, package)
    record('all-28-owned-payloads-at-fixed-root' if robotpy else 'all-24-owned-payloads-at-fixed-root', state_bytes=(root / '.wpilib-manager.json').stat().st_size)
    if sys.platform == 'linux':
        state_hash = digest(root / '.wpilib-manager.json')
        policy = cli('linux-sandbox-policy', 'linux-sandbox-policy')
        assert policy['applied'] is False and policy['administrator_required_to_apply'] is True
        assert {app['executable'] for app in policy['applications']} == {
            str(root / 'vscode/VSCode-linux-x64/code'),
            str(root / 'tools/advantagescope/advantagescope-wpilib')}
        assert hashlib.sha256(policy['policy'].encode()).hexdigest() == policy['sha256']
        assert digest(root / '.wpilib-manager.json') == state_hash
        (report.parent / 'linux-sandbox.apparmor').write_text(policy['policy'], encoding='utf-8')
        record('reviewable-linux-sandbox-policy', policy_sha256=policy['sha256'], applied=False)
    shortcuts = cli('refresh-user-shortcuts', 'refresh-shortcuts')['shortcuts']
    assert shortcuts['status'] == 'ok', shortcuts
    shortcut_directory = Path(shortcuts['directory'])
    shortcut_identity = hashlib.sha256(str(root).encode()).hexdigest()[:24]
    if sys.platform == 'darwin':
        entry = shortcut_directory / ('WPILib Manager ' + catalog['wpilib_year_folder'] + ' ' + shortcut_identity + '.app')
        assert entry.is_symlink() and entry.resolve() == manager(root).parents[2]
    elif os.name == 'nt':
        entries = list(shortcut_directory.glob('*.lnk'))
        expected = {'WPILib Manager', 'WPILib VS Code', 'WPILib Documentation',
                    'Glass', 'OutlineViewer', 'SysId', 'Data Log Tool', 'WPIcal',
                    'Elastic (WPILib)', 'AdvantageScope (WPILib)'}
        assert {p.stem for p in entries} == expected, [p.name for p in entries]
        script = work / 'inspect-shortcut.ps1'
        script.write_text('param([string]$Path)\n$s=(New-Object -ComObject WScript.Shell).CreateShortcut($Path)\n'
                          '@{target=$s.TargetPath; arguments=$s.Arguments}|ConvertTo-Json -Compress\n')
        details = run_bounded(['powershell.exe', '-NoProfile', '-File', script, shortcut_directory / 'Glass.lnk'], timeout=30)
        assert details.returncode == 0, details.stderr
        link = json.loads(details.stdout)
        assert Path(link['target']) == manager(root) and '"launch-glass"' in link['arguments'] and str(root) in link['arguments']
    else:
        entries = list(shortcut_directory.glob('org.wpilib.manager-' + shortcut_identity + '-*.desktop'))
        expected = {'manager', 'documentation', 'glass', 'outlineviewer', 'sysid',
                    'datalogtool', 'wpical', 'elastic', 'advantagescope'}
        assert {p.name for p in entries} == {
            'org.wpilib.manager-' + shortcut_identity + '-' + name + '.desktop' for name in expected
        }, [p.name for p in entries]
        editor_id = state['packages']['org.wpilib.vscode']['upstream']['linux_desktop_id']
        entries.append(shortcut_directory / (editor_id + '.desktop'))
        for entry in entries:
            text = entry.read_text()
            assert str(manager(root)) in text and 'Icon=' in text and '--bundle' not in text
    record('owned-user-shortcuts-from-committed-inventory')
    if sys.platform != 'win32':
        alias = Path.home() / ('.wpilib' if sys.platform == 'darwin' else 'wpilib') / catalog['wpilib_year_folder']
        assert alias.is_symlink() and alias.resolve() == root.resolve()
        record('fixed-root-compatibility-alias')
    for name in ('glass', 'outlineviewer', 'sysid', 'datalogtool', 'wpical', 'elastic', 'advantagescope'):
        launch_window(name, 'launch-' + name)
        verify_installed(root, state['packages']['org.wpilib.' + name])
    launch_window('editor', 'launch-editor')
    if robotpy:
        editor_probe('python-mixed')
        assert inventory(root / 'robotpy') == python_files
        for component in ('org.robotpy.python', 'org.robotpy.sdk', 'org.robotpy.deploy'):
            verify_installed(root, state['packages'][component])
    editor_probe('create')
    for language in ('java', 'cpp'):
        command = [projects / language / ('gradlew.bat' if os.name == 'nt' else 'gradlew'),
                   '--offline', '--no-daemon', '--max-workers=2', 'build']
        if language == 'cpp': command.append('generateVsCodeConfig')
        result = run_bounded(command, env=editor_env, cwd=projects / language, timeout=600)
        (report.parent / (language + '-wrapper-build.log')).write_text(result.stdout + result.stderr, encoding='utf-8')
        assert result.returncode == 0 and 'BUILD SUCCESSFUL' in result.stdout, language
        record(language + '-generated-project-offline-wrapper-build')
    editor_probe('java')
    editor_probe('cpp')
    # The Java language-server import starts Gradle daemons independently of
    # the editor process. Stop only this disposable profile's build daemons
    # before exercising package replacement and removal.
    stopped = run_bounded([projects / 'java' / ('gradlew.bat' if os.name == 'nt' else 'gradlew'), '--stop'],
                          env=editor_env, cwd=projects / 'java', timeout=120)
    (report.parent / 'gradle-stop.log').write_text(stopped.stdout + stopped.stderr, encoding='utf-8')
    assert stopped.returncode == 0, 'Could not stop the acceptance profile Gradle daemons'
    shutil.rmtree(media); shutil.rmtree(download)
    application = manager(root)
    assert cli('retained-verify', 'verify')['inventory'] == catalog['versions']
    record('retained-manager-and-cache-without-original-media')
    project_hash = digest(projects / 'java/build.gradle')
    # Exercise refresh against an existing user profile, including JSONC settings
    # and an unrelated extension. These files belong to the user, not a package.
    settings = profile / 'user-data/User/settings.json'
    preferences = json.loads(settings.read_text())
    preferences['editor.fontSize'] = 17
    settings.write_text('// User preferences must survive managed refresh.\n'
                        + json.dumps(preferences, indent=2)[:-2] + ',\n}\n', encoding='utf-8')
    settings_hash = digest(settings)
    user_extension = profile / 'extensions/user-preservation'; user_extension.mkdir()
    atomic_json(user_extension / 'package.json', {
        'name': 'user-preservation', 'publisher': 'wpilib-installer-tests', 'version': '1.0.0',
        'engines': {'vscode': '^' + '.'.join(catalog['versions']['org.wpilib.vscode'].split('.')[:3])}, 'main': './extension.js'})
    (user_extension / 'extension.js').write_text(
        'exports.activate = () => ({preserved: "user-owned extension"});\n', encoding='utf-8')
    user_hashes = {path.name: digest(path) for path in user_extension.iterdir()}
    extension_list = profile / 'extensions/extensions.json'
    registrations = json.loads(extension_list.read_text())
    registrations.append({'identifier': {'id': 'wpilib-installer-tests.user-preservation'},
        'version': '1.0.0', 'location': {'scheme': 'file', 'path': unquote(urlsplit(user_extension.as_uri()).path)},
        'metadata': {'isMachineScoped': True}})
    atomic_json(extension_list, registrations)

    if robotpy:
        project = projects / 'Python Robot'
        python_hashes = {f: digest(f) for f in (project / 'robot.py', project / 'pyproject.toml',
                                               project / '.venv/wpilib-robotpy.json')}

    def preserved_profile():
        if robotpy:
            assert all(digest(f) == expected for f, expected in python_hashes.items())
        assert digest(settings) == settings_hash, 'Managed refresh changed user JSONC settings'
        assert {path.name: digest(path) for path in user_extension.iterdir()} == user_hashes
        assert digest(projects / 'java/build.gradle') == project_hash

    cpp_extension_roots = {root.joinpath(*name.split('/')[:2]) for name in
                           state['packages']['org.wpilib.vscode.cpp']['owned_files'] if name.startswith('extensions/')}
    assert cpp_extension_roots
    cli('remove-extensions', 'remove', '--package', 'org.wpilib.vscode.cpp', '--package', 'org.wpilib.vscode.java', '--accept-licenses')
    assert all(not path.exists() for path in cpp_extension_roots)
    launch_window('editor-after-removal', 'launch-editor')
    editor_probe('profile-removed')
    preserved_profile()
    cli('reinstall-extensions', 'install', '--package', 'org.wpilib.vscode.cpp', '--package', 'org.wpilib.vscode.java', '--accept-licenses')
    launch_window('editor-after-reinstall', 'launch-editor')
    editor_probe('profile-restored')
    preserved_profile()
    record('retained-extension-refresh-preserves-user-settings-extensions-and-projects')
    if robotpy:
        # Remove only the language-specific closure from the retained installation.
        closures = catalog['profile_closures']
        shared = set().union(*(closures[k] for k in ('java', 'cpp', 'tools')))
        private = set(closures['python']) - shared
        removed = cli('remove-python', 'remove',
                      *(arg for name in sorted(private) for arg in ('--package', name)),
                      '--accept-licenses')
        assert set(removed['inventory']) == set(catalog['versions']) - private
        assert not helper.exists()
        preserved_profile()
        restored = cli('reinstall-python', 'install', '--profile', 'python', '--accept-licenses')
        assert restored['inventory'] == catalog['versions']
        result = run_bounded([helper, 'test'], cwd=project, env=editor_env, timeout=180)
        assert result.returncode == 0, result.stderr
        assert inventory(root / 'robotpy') == python_files
        preserved_profile()
        record('retained-python-removal-and-reinstall-preserve-other-workloads')
    cli('uninstall-full', 'uninstall', '--accept-licenses')
    assert cli('installed-empty', 'list')['inventory'] == {}
    shortcuts = cli('refresh-empty-shortcuts', 'refresh-shortcuts')['shortcuts']
    assert shortcuts['status'] == 'ok'
    if os.name == 'nt':
        assert [p.name for p in shortcut_directory.glob('*.lnk')] == ['WPILib Manager.lnk']
    elif sys.platform != 'darwin':
        assert [p.name for p in shortcut_directory.glob('org.wpilib.manager-' + shortcut_identity + '-*.desktop')] == [
            'org.wpilib.manager-' + shortcut_identity + '-manager.desktop']
    preserved_profile()
    record('full-uninstall-preserves-user-profile-and-projects')
    evidence['status'] = 'diagnostic' if diagnostic else 'passed'; atomic_json(report, evidence)


def checked_exercise(args):
    args.report.unlink(missing_ok=True)
    try:
        exercise(args)
    except Exception as error:
        result = json.loads(args.report.read_text()) if args.report.exists() else {'schema': 1, 'checks': []}
        result.update(status='diagnostic-failed' if args.network_diagnostic else 'failed', error=str(error))
        if sys.platform == 'linux':
            running = []
            for entry in Path('/proc').iterdir():
                if not entry.name.isdigit():
                    continue
                try:
                    executable = (entry / 'exe').readlink()
                    if executable.is_relative_to(fixed_root()):
                        command = (entry / 'cmdline').read_bytes()[:16384]
                        role = next((label for marker, label in ((b'GradleDaemon', 'Gradle daemon'),
                            (b'org.eclipse.equinox.launcher', 'Java language server')) if marker in command), 'installed executable')
                        running.append({'pid': int(entry.name), 'path': str(executable.relative_to(fixed_root())), 'role': role})
                except (OSError, ValueError):
                    pass
            result['running_installed_executables'] = running
        atomic_json(args.report, result)
        raise


def windows_worker(args):
    # Grant the acceptance user its dedicated workspace, never RUNNER_TEMP itself
    # (which also contains the runner's scripts and the controller request).
    command = [sys.executable, '-u', str(Path(__file__).resolve()), '--worker',
               '--fixture', str(args.fixture), '--app', str(args.app),
               '--work', str(args.work / 'acceptance'), '--report', str(args.report)]
    windows_offline(command, cwd=REPO, read_paths=[REPO, args.fixture, args.app.parent],
                    write_paths=[args.work, args.report.parent],
                    report=args.report.parent.parent / 'first-release-isolation' / 'report.json', timeout=3600)


def linux_container(args):
    # Use disk-backed scratch on CI. RAM-backed copies of the complete catalog,
    # Qt extraction, caches and installed SDK otherwise consume tens of GB.
    import pwd
    args.work.mkdir(parents=True, exist_ok=False)
    home = args.work / 'home'; home.mkdir()
    args.report.parent.mkdir(parents=True, exist_ok=True)
    user = pwd.getpwuid(os.getuid())
    passwd = args.work / 'passwd'
    lines = Path('/etc/passwd').read_text().splitlines()
    rewritten = []
    for line in lines:
        fields = line.split(':')
        if fields[0] == user.pw_name:
            fields[5] = '/home/wpilib'
        rewritten.append(':'.join(fields))
    passwd.write_text('\n'.join(rewritten) + '\n')
    command = ['docker', 'run', '--rm', '--init', '--network', 'none', '--ulimit', 'core=0',
        '--tmpfs', f'/tmp:exec,uid={os.getuid()},gid={os.getgid()},size=512m',
        '--security-opt', 'seccomp=unconfined', '--user', f'{os.getuid()}:{os.getgid()}',
        '-v', f'{REPO}:/work:ro', '-v', f'{args.fixture}:/fixture:ro',
        '-v', f'{args.app.parent}:/application:ro', '-v', f'{home}:/home/wpilib',
        '-v', f'{passwd}:/etc/passwd:ro', '-v', '/etc/group:/etc/group:ro',
        '-v', f'{args.report.parent}:/evidence', '-e', 'HOME=/home/wpilib',
        '-e', 'PYTHONPATH=/work/tooling', '-e', 'AVALONIA_TELEMETRY_OPTOUT=1',
        '-w', '/work', 'wpilib-editor-runtime:26.04', 'dbus-run-session', '--', 'xvfb-run', '-a',
        'python3', 'tools/check_first_release.py', '--worker', '--fixture', '/fixture',
        '--app', '/application/' + args.app.name, '--work', '/home/wpilib/acceptance',
        '--report', '/evidence/' + args.report.name]
    subprocess.run(command, check=True, timeout=3600)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('work', 'fixture', 'app', 'report'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--worker', action='store_true')
    parser.add_argument('--network-diagnostic', action='store_true', help='Windows GitHub runner diagnosis only; excludes this report from release acceptance')
    args = parser.parse_args()
    if args.network_diagnostic and (os.name != 'nt' or os.environ.get('GITHUB_ACTIONS') != 'true'):
        parser.error('Network diagnostics require a disposable Windows GitHub runner')
    for name in ('work', 'fixture', 'app', 'report'):
        setattr(args, name, getattr(args, name).resolve())
    if args.worker:
        checked_exercise(args)
    elif sys.platform == 'linux':
        # Local Linux validation uses the same disposable, network-disabled
        # container; it never installs into the host's fixed release root.
        linux_container(args)
    elif os.environ.get('GITHUB_ACTIONS') != 'true':
        parser.error('Host orchestration is restricted to disposable CI; Linux runs worker inside a network-disabled container')
    elif sys.platform == 'darwin':
        with macos_ci_firewall() as prefix:
            subprocess.run([*prefix, sys.executable, str(Path(__file__).resolve()), *sys.argv[1:], '--worker'], check=True, timeout=3600)
    elif os.name == 'nt':
        if args.network_diagnostic:
            subprocess.run([sys.executable, str(Path(__file__).resolve()), *sys.argv[1:], '--worker'], check=True, timeout=3600)
        else:
            windows_worker(args)
    else:
        parser.error('Linux worker requires the network-disabled acceptance container')
