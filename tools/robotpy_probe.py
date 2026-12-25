"""Inside check_robotpy's disposable Linux container. Never contacts a robot."""

import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import time

INPUTS = Path('/inputs')
SDK = INPUTS / 'payload/robotpy'
HELPER = SDK / 'sdk/robotpy'
PROJECT = Path('/tmp/RobotPy project')
PYTHON = PROJECT / '.venv/bin/python'
EXPECTED = json.loads((INPUTS / 'expected.json').read_bytes())


def run(*args, env=None):
    subprocess.run(args, check=True, stdout=sys.stderr, timeout=90, env=env)


def deploy_check():
    # Run under the newly created venv, using the same APIs as deploy.
    from robotpy_installer import pypackages, pyproject
    from robotpy_installer.installer import (
        RobotpyInstaller,
        _ROBOTPY_MANYLINUX_MIN,
        _ROBOTPY_MANYLINUX_MAX,
    )

    project = pyproject.load(PROJECT)
    sys.path.insert(0, str(SDK / 'sdk'))
    from robotpy_project import deployment_cache
    cache = Path('/tmp/robot-cache')
    cache.mkdir()
    deployment_cache(cache)
    installer = RobotpyInstaller(cache_root=cache, python_runtime=project.python_runtime)
    version = EXPECTED['targets']['systemcore']['python']
    if not installer.is_python_downloaded() or version != '.'.join(
        map(str, project.python_runtime.version)
    ):
        raise RuntimeError('Systemcore Python archive does not match the deployer')
    available = pypackages.get_pip_cache_packages(cache, project.python_runtime)
    wanted = EXPECTED['targets']['systemcore']['packages']
    if {name: list(map(str, versions)) for name, versions in available.items()} != {
        name: [version] for name, version in wanted.items()
    }:
        raise RuntimeError('Deployer rejected locked Systemcore wheels')
    for ok, errors in (
        project.are_local_requirements_met(),
        project.are_requirements_met(
            available,
            pypackages.robot_env(project.python_runtime),
            pypackages.make_cache_extra_resolver(available),
        ),
    ):
        if not ok:
            raise RuntimeError(str(errors))

    # Also resolve transitive dependencies using the deployer's pip markers.
    # Only read target wheels, never import them on the host.
    platforms = ['linux_systemcore', 'linux_aarch64', 'manylinux2014_aarch64']
    platforms += [
        f'manylinux_2_{i}_aarch64'
        for i in range(_ROBOTPY_MANYLINUX_MIN, _ROBOTPY_MANYLINUX_MAX + 1)
    ]
    run(
        PYTHON,
        '-m',
        'robotpy_installer._pipstub',
        '--isolated',
        '--disable-pip-version-check',
        '--no-cache-dir',
        'install',
        '--dry-run',
        '--ignore-installed',
        '--no-index',
        '--only-binary=:all:',
        '--find-links',
        installer.pip_cache,
        '--python-version',
        project.python_runtime.version_num,
        '--abi',
        'cp' + project.python_runtime.version_num,
        *(f'--platform={p}' for p in platforms),
        *project.get_deploy_list(available),
        env=dict(os.environ, ROBOTPY_PYTHON_VERSION=version),
    )


def simulate():
    sys.path.insert(0, str(INPUTS))
    from check_tool_windows import linux

    sim = subprocess.Popen([PYTHON, '-m', 'robotpy', 'sim'], stdout=sys.stderr)
    try:
        deadline = time.monotonic() + 45
        while sim.poll() is None and time.monotonic() < deadline:
            for window in linux(sim.pid):
                if window['width'] >= 200 and window['height'] >= 150 and Path('running').exists():
                    return window['title']
            time.sleep(0.2)
        raise RuntimeError('No visible simulator window with a running robot')
    finally:
        if sim.poll() is None:
            sim.terminate()
            sim.wait(timeout=10)


def main():
    host = EXPECTED['targets']['linux-x64']
    release = platform.freedesktop_os_release()
    if release['ID'] != 'ubuntu' or release.get('VERSION_ID') != host['ubuntu_baseline']:
        raise RuntimeError(
            f"Expected Ubuntu {host['ubuntu_baseline']}, found {release['PRETTY_NAME']}"
        )
    if platform.python_version() != host['python'] or platform.machine() != 'x86_64':
        raise RuntimeError('Unexpected Linux Python runtime')
    glibc = os.confstr('CS_GNU_LIBC_VERSION').split()[1]
    if tuple(map(int, glibc.split('.'))) < tuple(map(int, host['minimum_glibc'].split('.'))):
        raise RuntimeError(f"RobotPy wheels require glibc {host['minimum_glibc']}, found {glibc}")
    if os.listdir('/sys/class/net') != ['lo']:
        raise RuntimeError('Expected a network-isolated container')
    evidence = {
        'ubuntu': release['VERSION_ID'],
        'glibc': glibc,
        'python': host['python'],
        'network': 'loopback only',
    }
    Path.home().mkdir()
    run(HELPER, 'new', PROJECT)
    os.chdir(PROJECT)
    run(HELPER, 'check-deploy')
    # Observe the real starter running in simulation without changing package files.
    with Path('robot.py').open('a') as source:
        source.write("\n        if self.ticks == 25:\n            open('running', 'w').close()\n")
    run(PYTHON, '-I', __file__, 'deploy-check')
    run(PYTHON, '-m', 'robotpy', 'test', '-j', '1')
    Path('running').unlink(missing_ok=True)
    return dict(
        evidence, supported=True, deployment_cache=True, robot_test=True, simulator=simulate()
    )


if __name__ == '__main__':
    if sys.argv[1:] == ['deploy-check']:
        deploy_check()
    else:
        print(json.dumps(main()))
