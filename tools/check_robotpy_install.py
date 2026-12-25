"""Prepare signed RobotPy media or exercise the native manager in a disposable root."""
import argparse
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import tempfile
from threading import Thread

from installer_tooling import producer_recipe, robotpy_packages
from installer_tooling.common import atomic_json, digest
from installer_tooling.offline_acceptance import host_target
from installer_tooling.payload import inventory
from installer_tooling.registry_updates import publish_registry, refresh
from installer_tooling.repository import publish

if __package__:
    from .prepare_coordinated_release import publish_composed
else:
    from prepare_coordinated_release import publish_composed

REPO = Path(__file__).resolve().parents[1]
LOCK = REPO / 'packaging/wpilib-robotpy-lock.json'


def prepare(args):
    work = args.work.resolve()
    work.mkdir(parents=True)
    base = json.loads((REPO / 'packaging/release-composition.json').read_bytes())
    release = base['release']
    payload = work / 'normalized/robotpy'
    receipt = producer_recipe.generate(
        'robotpy', LOCK, release, args.target, None, payload, args.cache, offline=args.offline
    )
    spec = robotpy_packages.package_inputs(
        receipt, release, args.target, payload, work / 'composed/robotpy', revision=1
    )
    data = json.loads(spec.read_bytes())
    versions = {p['id']: p['version'] for p in data['packages']}
    catalog = {
        'season': data['season'], 'channel': data['channel'], 'target': args.target,
        'versions': versions, 'wpilib_year_folder': base['wpilib_year_folder'],
        'publishers': {'robotpy': list(versions)},
        'profiles': {'python-cli': ['org.robotpy.deploy']},
    }
    atomic_json(work / 'catalog.json', catalog)
    publish_composed(args, work, catalog, None, None, external_origins=[])
    prepare_update(work, args.ifw)


def prepare_update(work, ifw):
    """A second disposable revision exercises the actual exact-version edges."""
    source = json.loads((work / 'registry-source.json').read_bytes())
    registry = refresh(source, work / 'update-cache').registry
    target = source['target']
    payload = work / 'normalized/robotpy'
    spec = robotpy_packages.package_inputs(
        payload.with_suffix('.json'), json.loads(LOCK.read_bytes())['release'], target,
        payload, work / 'candidate', revision=2,
    )
    data = json.loads(spec.read_bytes())
    versions = {}
    for pkg in data['packages']:
        base, revision = pkg['version'].rsplit('.', 1)
        versions[pkg['id']] = pkg['version'] = f'{base}.{int(revision) + 1}'
        for dep in pkg['dependencies']:
            pkg['dependencies'][dep] = {'exact': versions[dep]}
    settings = spec.parent / 'org.robotpy.sdk/robotpy/sdk/sdk.json'
    atomic_json(settings, dict(json.loads(settings.read_bytes()), sdk_version=versions['org.robotpy.sdk']))
    atomic_json(spec, data)
    publish(spec, work / 'store', work / 'keys/robotpy.pem', registry, ifw)
    atomic_json(work / 'candidate-versions.json', versions)
    prepare_online(work, registry, source)


def prepare_online(work, registry, source):
    # Use the existing development-only loopback policy. No server is needed for install.
    target = source['target']
    origin = work / 'store' / target / 'registry'
    timestamp = origin / 'tuf/metadata/timestamp.json'
    (work / 'previous-timestamp.json').write_bytes(timestamp.read_bytes())
    base = f'http://127.0.0.1:18769/{target}'
    source.update(url=base + '/registry/registry.json', allow_loopback_http=True)
    source['tuf']['url'] = base + '/registry/tuf'
    repo = registry['repositories']['robotpy']
    repo['url'] = base + '/robotpy'
    repo['tuf']['url'] = repo['url'] + '/tuf'
    publish_registry(registry, source, work / 'keys/registry.pem', 2, origin)
    atomic_json(work / 'registry-source.json', source)


def exercise(args):
    work = args.work.resolve()
    media = json.loads((work / 'acceptance-input.json').read_bytes())
    catalog = json.loads((work / 'catalog.json').read_bytes())
    bundle = work / media['bundle']
    if digest(bundle) != media['bundle_sha256'] or media['target'] != host_target():
        raise ValueError('Wrong RobotPy acceptance media')
    run = Path(tempfile.mkdtemp(prefix='acceptance-', dir=work))
    (work / 'report.json').unlink(missing_ok=True)
    home = run / 'home'
    home.mkdir()
    root = run / 'WPILib installation'
    env = dict(os.environ, HOME=str(home), XDG_DATA_HOME=str(home / 'data'),
               XDG_CONFIG_HOME=str(home / 'config'), XDG_CACHE_HOME=str(home / 'cache'),
               QT_QPA_PLATFORM='offscreen')
    env.pop('PYTHONDONTWRITEBYTECODE', None)
    env.pop('PYTHONPYCACHEPREFIX', None)
    if os.name == 'nt':
        env.update(USERPROFILE=str(home), APPDATA=str(home / 'AppData/Roaming'),
                   LOCALAPPDATA=str(home / 'AppData/Local'))
    app = args.app.resolve()

    def cli(command, *options, reject=False):
        result = subprocess.run([app, '--root', root, '--command', command, *options],
                                cwd=run, env=env, text=True, capture_output=True, timeout=600)
        if reject:
            assert result.returncode, (command, result.stdout)
            return result.stdout + result.stderr
        if result.returncode:
            raise RuntimeError(result.stderr[-3000:] + result.stdout[-1000:])
        return json.loads(result.stdout)

    profile = ['--profile', 'python-cli']
    plan = cli('plan', '--operation', 'install', '--bundle', bundle, *profile)
    assert {p['id'] for p in plan['changes']} == set(catalog['versions'])
    assert plan['payload_sizes_complete'] and plan['storage']['sufficient']
    installed = cli('install', '--bundle', bundle, *profile, '--accept-licenses')
    assert installed['inventory'] == catalog['versions']
    sdk = root / 'robotpy'
    files = inventory(sdk)
    helper = sdk / 'sdk' / ('robotpy.cmd' if os.name == 'nt' else 'robotpy')
    project = run / 'My Robot'
    subprocess.run([helper, 'new', project], env=env, cwd=run, check=True, timeout=240)
    if os.name == 'nt':
        # Reopen an editor-created project through a different drive-letter spelling.
        alternate = str(project)[0].swapcase() + str(project)[1:]
        subprocess.run([helper, 'setup'], env=env, cwd=alternate, check=True, timeout=60)
    interpreter = project / '.venv' / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
    subprocess.run([interpreter, '-m', 'robotpy', 'test', '-j', '1'],
                   env=env, cwd=project, check=True, timeout=180)
    for action in ('test', 'check-deploy'):
        subprocess.run([helper, action], env=env, cwd=project, check=True, timeout=180)
    assert inventory(sdk) == files, 'Running RobotPy modified installed files'
    marker = project / '.venv/wpilib-robotpy.json'
    before = (digest(project / 'robot.py'), digest(marker))
    app = root / ('WPILibManager.exe' if os.name == 'nt' else 'wpilib-manager')
    if args.target.startswith('macos-'):
        app = root / 'WPILib Manager.app/Contents/MacOS/wpilib-manager'
    upgraded = json.loads((work / 'candidate-versions.json').read_bytes())
    handler = partial(SimpleHTTPRequestHandler, directory=str(work / 'store'))
    with ThreadingHTTPServer(('127.0.0.1', 18769), handler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            verify_updates(cli, work, media, sdk, files, upgraded, catalog)
        finally:
            server.shutdown()
            thread.join()
    upgraded_files = inventory(sdk)
    assert upgraded_files != files
    cli('remove', '--package', 'org.robotpy.python', '--accept-licenses', reject=True)
    assert cli('list')['inventory'] == upgraded
    # The remaining lifecycle has neither the original media nor a running origin.
    refused = subprocess.run([helper, 'setup'], cwd=project, env=env, capture_output=True, text=True)
    assert refused.returncode and '--recreate' in refused.stderr
    assert (digest(project / 'robot.py'), digest(marker)) == before
    subprocess.run([helper, 'setup', '--recreate'], cwd=project, env=env, check=True, timeout=240)
    backup, = project.glob('.venv-*/wpilib-robotpy.json')
    assert digest(backup) == before[1]
    before = (before[0], digest(marker))
    assert inventory(sdk) == upgraded_files
    hidden = bundle.with_suffix('.unavailable')
    bundle.rename(hidden)
    try:
        cli('remove', '--package', 'org.robotpy.deploy', '--accept-licenses')
        assert not (sdk / 'target/systemcore/pkg_cache').exists()
        assert cli('install', *profile, '--accept-licenses')['inventory'] == upgraded
        assert inventory(sdk) == upgraded_files
        cleanup = cli('plan', '--operation', 'clean-cache')
        cli('clean-cache', '--expected-plan', cleanup['plan_id'], '--confirm-cache-cleanup')
        cli('remove', '--package', 'org.robotpy.deploy', '--accept-licenses')
        assert 'org.robotpy.deploy' not in cli('list')['inventory']
        cli('uninstall', '--accept-licenses')
        assert not cli('list')['inventory']
        assert (digest(project / 'robot.py'), digest(marker)) == before
    finally:
        hidden.rename(bundle)
    atomic_json(work / 'report.json', {'target': args.target, 'versions': catalog['versions'],
                'upgraded': upgraded, 'owned_files': len(files), 'storage': plan['storage'], 'status': 'passed'})


def verify_updates(cli, work, media, sdk, files, upgraded, catalog):
    refused = cli('update', '--online', '--package', 'org.robotpy.python',
                  '--accept-licenses', reject=True)
    assert 'requires a compatible version' in refused, refused
    assert cli('list')['inventory'] == catalog['versions'] and inventory(sdk) == files
    assert cli('update', '--online', '--accept-licenses')['inventory'] == upgraded
    timestamp = work / 'store' / media['target'] / 'registry/tuf/metadata/timestamp.json'
    current = timestamp.read_bytes()
    try:
        timestamp.write_bytes((work / 'previous-timestamp.json').read_bytes())
        cli('verify', '--online', reject=True)
        assert cli('list')['inventory'] == upgraded
    finally:
        timestamp.write_bytes(current)
    cli('remove', '--package', 'org.robotpy.deploy', '--accept-licenses')
    assert cli('install', '--online', '--profile', 'python-cli', '--accept-licenses')['inventory'] == upgraded


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--work', type=Path, required=True)
    parser.add_argument('--target', default=host_target())
    parser.add_argument('--ifw', type=Path, default=Path('.tools/ifw'))
    parser.add_argument('--cache', type=Path, default=Path('build/upstream-cache'))
    parser.add_argument('--offline', action='store_true')
    parser.add_argument('--app', type=Path, help='Exercise already prepared media with this manager')
    args = parser.parse_args()
    if args.app:
        exercise(args)
    else:
        prepare(args)
