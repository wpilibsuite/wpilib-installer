"""Functional C++ and debugger checks shared by installed SDK lifecycle tests."""
from contextlib import nullcontext
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile

from installer_tooling.common import atomic_json, digest, safe_path
from installer_tooling.dashboard_packages import binary_architectures

REPO = Path(__file__).resolve().parents[1]


def build_cpp(root, project, target, release, definition, run):
    """Build with a fresh Gradle cache, then run both native HAL test variants."""
    # MSVC cannot open every Gradle-transformed header under a deeply nested CI
    # workspace (the Catch2 stringify header reaches MAX_PATH). Keep the SDK and
    # project locations intact, but use a fresh short cache for each Windows phase.
    # This is a development-tool constraint, not an installed-manager dependency.
    context = tempfile.TemporaryDirectory(prefix='wpi-cpp-') if os.name == 'nt' else nullcontext(None)
    with context as temporary:
        gradle_home = Path(temporary) if temporary else project / 'gradle-home'
        print('C++ Gradle cache: ' + str(gradle_home), flush=True)
        return _build_cpp(root, project, target, release, definition, run, gradle_home)


def _build_cpp(root, project, target, release, definition, run, gradle_home):
    shutil.copytree(REPO / 'packaging/cpp/acceptance', project,
                    ignore=shutil.ignore_patterns('build', '.gradle', 'closure.json'))
    if __package__:
        from .training_acceptance import prepare_project
    else:
        from training_acceptance import prepare_project
    training = prepare_project(root, project, 'cpp')
    (project / 'home').mkdir()
    gradle = root / 'gradle/distributions' / definition['gradle']['directory']
    java = root / ('jdk/25/bin/java.exe' if os.name == 'nt' else 'jdk/25/bin/java')
    path = '/usr/bin:/bin' if sys.platform == 'linux' else os.environ['PATH']
    values = {'SDK_ROOT':str(root), 'SDK_VERSION':release[1:], 'JAVA_HOME':str(root / 'jdk/25'),
              'GRADLE_USER_HOME':str(gradle_home),
              'PATH':str(root / 'toolchain/2027-6/systemcore/bin') + os.pathsep + path}
    if training:
        values['TRAINING_SUPPORT'] = '1'
    if sys.platform == 'darwin':
        values['JAVA_TOOL_OPTIONS'] = '-Djava.net.preferIPv4Stack=true'
    result = run([java, '-Xmx256m', f'-Duser.home={project / "home"}',
                  f'-javaagent:{gradle / "lib/agents/gradle-instrumentation-agent-9.4.1.jar"}',
                  '-jar', gradle / 'lib/gradle-gradle-cli-main-9.4.1.jar', '-p', project,
                  '--offline', '--no-daemon', '--max-workers=2', 'cppAcceptance', 'cppClosure'],
                 values, timeout=600, image='wpilib-cpp-build:26.04')
    (project / 'build.log').write_text(result.stdout + result.stderr, encoding='utf-8')
    if result.returncode:
        raise AssertionError(f'C++ build failed: {(result.stdout + result.stderr)[-5000:]}')

    layout = json.loads((project / 'native-layout.json').read_text())
    desktop = str(safe_path(layout['desktop']))
    controller = str(safe_path(layout['systemcore']))
    if '/' in desktop or controller != 'linuxsystemcore':
        raise AssertionError('Unexpected GradleRIO acceptance platform')
    records = {name:record for package in definition['packages'] for name,record in package['files'].items()}
    resolved = json.loads((project / 'closure.json').read_text())
    for artifact in resolved:
        classifier = '-' + artifact['classifier'] if artifact['classifier'] else ''
        name = (f"maven/{artifact['group'].replace('.', '/')}/{artifact['name']}/{artifact['version']}/"
                f"{artifact['name']}-{artifact['version']}{classifier}.{artifact['extension']}")
        if name not in records or digest(artifact['file']) != records[name]['sha256']:
            raise AssertionError('Resolved C++ artifact is not part of the installed, locked SDK: ' + name)
    if not {'GradleRIO', 'wpilibc-cpp', 'commandsv2-cpp', 'catch2-cpp'} <= {row['name'] for row in resolved}:
        raise AssertionError('C++ acceptance did not resolve its required framework and native tests')

    if training and not {'romiVendordep-cpp', 'xrpVendordep-cpp'} <= {row['name'] for row in resolved}:
        raise AssertionError('Training C++ vendor libraries were not resolved')
    checks = []
    for variant in ('debug', 'release'):
        target_binary = project / f'build/exe/wpilibUserProgram/{controller}/{variant}/wpilibUserProgram'
        if binary_architectures(target_binary) != ('linux', {'arm64'}):
            raise AssertionError('Controller executable is not AArch64 ELF')
        libraries = project / f'build/install/wpilibUserProgram/{desktop}/{variant}/lib'
        native_binary = libraries / ('wpilibUserProgram.exe' if os.name == 'nt' else 'wpilibUserProgram')
        system, architectures = binary_architectures(native_binary)
        expected_system, expected_architecture = target.split('-')
        if system != expected_system or expected_architecture not in architectures:
            raise AssertionError('Desktop executable does not match the acceptance host')
        # The build container has a desktop compiler. Runtime acceptance uses the
        # base image, so that compiler cannot supply missing runtime libraries.
        result = run([native_binary, '--sdk-test'], {'LD_LIBRARY_PATH':str(libraries),
                      'DYLD_LIBRARY_PATH':str(libraries)}, timeout=60)
        (project / f'{variant}-runtime.log').write_text(result.stdout + result.stderr, encoding='utf-8')
        if result.returncode or 'All tests passed' not in result.stdout:
            raise AssertionError('Native C++ HAL/command-scheduler test failed: ' + result.stdout + result.stderr)
        # The fixture has one base-SDK case and one optional training case. Do
        # not accept a successful build that compiled the training case away.
        if training and 'in 2 test cases' not in result.stdout:
            raise AssertionError('The native Romi/XRP simulated-HAL case did not execute')
        checks.append({'variant':variant, 'desktop_architectures':sorted(architectures),
                       'desktop_sha256':digest(native_binary), 'controller_sha256':digest(target_binary),
                       'controller_architecture':'arm64', 'native_hal':True})
    report = {'resolved_artifacts':len(resolved), 'training':training, 'variants':checks}
    atomic_json(project / 'cpp-report.json', report)
    # Each phase has already executed its binaries and recorded their hashes.
    # Retain logs/closure/report, not several GiB of disposable Gradle extracts.
    # Later phases must resolve into their own empty cache again.
    for name in ('build', '.gradle', 'gradle-home'):
        path = project / name
        if path.exists():
            shutil.rmtree(path)
    return report


def check_debugger(root, work, target, run):
    if sys.platform == 'linux':
        if __package__:
            from .check_linux_debugger import DebuggerCheck
        else:
            from check_linux_debugger import DebuggerCheck
        return DebuggerCheck(root / 'toolchain/2027-6/systemcore', work, 'wpilib-gdb-runtime:26.04').check()
    work.mkdir()
    executable = root / 'toolchain/2027-6/systemcore/bin' / ('aarch64-systemcore2027-linux-gnu-gdb.exe'
                                           if os.name == 'nt' else 'aarch64-systemcore2027-linux-gnu-gdb')
    result = run([executable, '--nx', '--nh', '--configuration'], timeout=60)
    (work / 'configuration.log').write_text(result.stdout + result.stderr, encoding='utf-8')
    if result.returncode or '--without-python' not in result.stdout:
        raise AssertionError('Native debugger did not start with the expected Python-free configuration')
    result = run([executable, '--nx', '--nh', '--batch', '-ex', 'show sysroot', '-ex', 'show data-directory'], timeout=60)
    (work / 'relocation.log').write_text(result.stdout + result.stderr, encoding='utf-8')
    # GDB uses forward slashes on Windows as well as Unix. Accept its escaped
    # backslash spelling too, without accepting the original /tmp/frc prefix.
    paths = result.stdout.replace('\\\\', '/').replace('\\', '/')
    expected = str(root / 'toolchain/2027-6/systemcore').replace('\\', '/')
    if os.name == 'nt':
        paths, expected = paths.casefold(), expected.casefold()
    if result.returncode or expected + '/aarch64-linux-gnu/sysroot' not in paths or expected + '/share/gdb' not in paths:
        raise AssertionError('Native debugger did not relocate with the installed compiler')
    report = {'startup':True, 'relocation':True, 'python_enabled':False, 'target':target}
    atomic_json(work / 'runtime-report.json', report)
    return report
