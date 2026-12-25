"""WPILib's offline RobotPy project commands. Run with the bundled Python."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import tomllib
import uuid

SDK = Path(__file__).resolve().parent
ROOT = SDK.parent
CONFIG = json.loads((SDK / 'sdk.json').read_bytes())
VENV_PYTHON = 'Scripts/python.exe' if os.name == 'nt' else 'bin/python'


def fail(message):
    raise SystemExit(message)


def verify_project():
    path = Path('pyproject.toml')
    if not path.is_file():
        fail('Open a RobotPy project or use "new DIRECTORY" to create one.')
    project = tomllib.loads(path.read_text(encoding='utf-8')).get('tool', {}).get('robotpy', {})
    if project.get('robotpy_version') != CONFIG['robotpy_version']:
        fail(f"This offline SDK provides robotpy=={CONFIG['robotpy_version']}. Check pyproject.toml.")
    missing = set(project.get('components', [])) - set(CONFIG['components'])
    missing.update(project.get('requires', []))
    if missing:
        fail('Outside the offline RobotPy package set: ' + ', '.join(sorted(missing)))


def setup(recreate):
    verify_project()
    directory = Path('.venv')
    python = directory / VENV_PYTHON
    marker = directory / 'wpilib-robotpy.json'
    expected = {
        # VS Code file URIs and cmd.exe can spell the same drive differently.
        'sdk': os.path.normcase(SDK),
        'project': os.path.normcase(Path.cwd().resolve()),
        'python': sys.version,
        'version': CONFIG['sdk_version'],
        'requirements': hashlib.sha256((SDK / 'requirements.txt').read_bytes()).hexdigest(),
    }
    backup = None
    if os.path.lexists(directory):
        if directory.is_symlink() or directory.is_junction() or not (directory / 'pyvenv.cfg').is_file():
            fail('Refusing to change an unrelated .venv directory or link.')
        if not recreate:
            stored = json.loads(marker.read_bytes()) if marker.is_file() else {}
            if stored == expected and python.is_file():
                return python
            mismatch = [key for key, value in expected.items() if stored.get(key) != value]
            reason = ', '.join(mismatch) or 'environment layout'
            fail(f'Existing .venv does not match this SDK ({reason}). '
                 'Use "setup --recreate" to keep a backup and rebuild.')
        backup = Path('.venv-' + uuid.uuid4().hex)
        directory.rename(backup)
        print('Previous environment saved at', backup)
    directory.mkdir()
    try:
        # A venv shares its base standard library. Plain Python and editor
        # tools can write __pycache__ there even when setup itself uses -B.
        # Keep that base inside the project, outside the signed installation.
        base = directory / 'base/python'
        shutil.copytree(ROOT / 'python', base, symlinks=True)
        interpreter = base / ('python.exe' if os.name == 'nt' else 'bin/python3')
        subprocess.run([interpreter, '-I', '-B', '-m', 'venv', directory], check=True)
        pip = [python, '-I', '-B', '-m', 'pip', '--isolated', '--disable-pip-version-check', '--no-cache-dir']
        subprocess.run([*pip, 'install', '--no-index', '--find-links', ROOT / 'host-wheels',
                        '--require-hashes', '--only-binary=:all:', '-r', SDK / 'requirements.txt'], check=True)
        subprocess.run([*pip, 'check'], check=True)
        marker.write_text(json.dumps(expected), encoding='utf-8')
    except BaseException:
        shutil.rmtree(directory, ignore_errors=True)
        if backup:
            backup.rename(directory)
        raise
    return python


def deployment_cache(cache):
    """Give deploy a private writable cache, even on Windows without link privileges."""
    target = ROOT / 'target/systemcore'
    if not target.is_dir():
        fail('Install RobotPy deployment support in WPILib Manager.')
    for name, expected in CONFIG['target_files'].items():
        source = target / name
        if not source.is_file():
            fail(f'Missing Systemcore input {name}. Repair RobotPy deployment support.')
        with source.open('rb') as stream:
            if hashlib.file_digest(stream, 'sha256').hexdigest() != expected:
                fail(f'Damaged Systemcore input {name}. Repair RobotPy deployment support.')
        # The installer looks up the literal URL basename of the CPython archive.
        dest = cache / (name.replace('+', '%2B') if name.startswith('pkg_cache/') else name)
        dest.parent.mkdir(exist_ok=True)
        shutil.copyfile(source, dest)


def check_cache(cache):
    from robotpy_installer import pypackages, pyproject
    from robotpy_installer.installer import RobotpyInstaller

    project = pyproject.load(Path.cwd())
    runtime = project.python_runtime
    installer = RobotpyInstaller(cache_root=cache, python_runtime=runtime)
    if not installer.is_python_downloaded() or list(runtime.version) != CONFIG['target_version']:
        fail('Systemcore Python runtime does not match this project.')
    packages = pypackages.get_pip_cache_packages(cache, runtime)
    for ok, missing in (
        project.are_local_requirements_met(),
        project.are_requirements_met(packages, pypackages.robot_env(runtime),
                                     pypackages.make_cache_extra_resolver(packages)),
    ):
        if not ok:
            fail('Missing RobotPy requirements: ' + str(missing))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='action', required=True)
    commands.add_parser('new').add_argument('directory', type=Path)
    commands.add_parser('setup').add_argument('--recreate', action='store_true')
    for action in ('test', 'sim', 'check-deploy'):
        commands.add_parser(action)
    deploy = commands.add_parser('deploy')
    address = deploy.add_mutually_exclusive_group()
    address.add_argument('--team', type=int)
    address.add_argument('--robot')
    args = parser.parse_args()
    if args.action == 'new':
        # Never merge the starter into a pre-existing project.
        if os.path.lexists(args.directory):
            fail('Choose a new directory for the RobotPy project.')
        shutil.copytree(SDK / 'starter', args.directory)
        os.chdir(args.directory)
    python = setup(getattr(args, 'recreate', False))
    if args.action in ('new', 'setup'):
        print('RobotPy interpreter:', python.absolute())
    elif args.action in ('test', 'sim'):
        subprocess.run([python, '-B', '-m', 'robotpy', args.action], check=True)
    else:
        with tempfile.TemporaryDirectory(prefix='wpilib-robotpy-') as temp:
            deployment_cache(Path(temp))
            subprocess.run([python, '-I', '-B', __file__, '_check', temp], check=True)
            if args.action == 'deploy':
                options = ['--team', str(args.team)] if args.team else []
                if args.robot:
                    options = ['--robot', args.robot]
                subprocess.run([python, '-B', '-m', 'robotpy', 'deploy', '--cache-root', temp,
                                *options], check=True)
            else:
                print('Systemcore deployment cache verified.')


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == '_check':
        check_cache(Path(sys.argv[2]))
    else:
        try:
            main()
        except subprocess.CalledProcessError as error:
            sys.exit(error.returncode)
