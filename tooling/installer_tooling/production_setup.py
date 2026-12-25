"""Generate persistent trust separately from publication storage configuration.

Run once on a trusted administration machine. Root keys stay offline. The output
is deliberately separate from the checkout; only public/ is suitable for Git.
"""

import argparse
import json
from pathlib import Path
import re
import shutil

from .archival import INDEFINITE_POLICY
from .common import atomic_json, keygen, valid_manager_version
from .coordinated_release import contained, definition, RUNNERS
from .publication_storage import https_origin
from .registry import validate_registry
from .registry_updates import validate_source
from .tuf_repository import ROLES, create_root
from .root_signing import RootKeyBatch, require_production_algorithms

PRIMARY = 'https://packages.wpilib.org/installer/'
BACKUP = 'https://frcmaven.wpi.edu/installer/'
MIRRORS = [{'primary': PRIMARY, 'backup': BACKUP}]


def create_trust(root, manifest, output, *, yubikey_identity=None):
    """Create authorities and public bootstraps without any storage credentials."""
    release, composition = definition(root, manifest)
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=False, mode=0o700)
    private, public = output / 'private', output / 'public'
    private.mkdir(mode=0o700)
    secrets, roots = [], {}
    batch = RootKeyBatch()

    def key(authority, name, secret):
        directory = private / authority
        directory.mkdir(exist_ok=True, mode=0o700)
        path = directory / (name + '.pem')
        value = keygen(path)
        secrets.append(
            {
                'environment': authority,
                'name': secret,
                'file': str(path.relative_to(output)),
            }
        )
        return value, path

    def authority(environment, prefix):
        directory = private / environment
        directory.mkdir(mode=0o700)
        keys = {'root': [batch.generate(directory, 'root', yubikey_identity)]}
        for role in ROLES:
            _, path = key(environment, role, prefix + role.upper() + '_KEY')
            keys[role] = [path]
        roots[environment] = create_root(keys)

    authority('registry-authority', 'REGISTRY_TUF_')
    registry_key, _ = key('registry-authority', 'archive', 'REGISTRY_SIGNING_KEY')
    authority('client-release', 'MANAGER_TUF_')
    bundle_key, _ = key('offline-bundles', 'bundle', 'BUNDLE_SIGNING_KEY')
    publisher_keys = {}
    for publisher in composition['publishers']:
        environment = 'publisher-' + publisher
        authority(environment, 'TUF_')
        publisher_keys[publisher], _ = key(
            environment, 'archive', 'PUBLISHER_SIGNING_KEY'
        )

    def trust(environment, identity, url):
        return {'repository_id': identity, 'url': url, 'root': roots[environment]}

    for target in RUNNERS:
        scope = '/'.join((composition['season'], release['channel'], target))
        identity = 'wpilib-' + scope.replace('/', '-')
        source_path = f'deployment/registries/{target}.json'
        registry_path = f'deployment/approved-registries/{target}.json'
        source = {
            'schema': 1,
            'kind': 'registry-source',
            'registry_id': identity,
            'season': composition['season'],
            'channel': release['channel'],
            'target': target,
            'minimum_revision': 1,
            'public_key': registry_key,
            'archive_policy': dict(INDEFINITE_POLICY),
            'wpilib_year_folder': composition['wpilib_year_folder'],
            **({'robotpy_workload': True} if 'python' in composition['profiles'] else {}),
            'url': PRIMARY + scope + '/registry/registry.json',
            'tuf': trust(
                'registry-authority',
                identity + '-registry',
                PRIMARY + scope + '/registry/tuf',
            ),
            'client_updates': trust(
                'client-release',
                identity + '-manager',
                PRIMARY + scope + '/manager/tuf',
            ),
            'transport_mirrors': MIRRORS,
        }
        registry = {
            'schema': 1,
            'season': composition['season'],
            'channel': release['channel'],
            'target': target,
            'online_trust': 'tuf',
            'archive_policy': dict(INDEFINITE_POLICY),
            'bundle_public_key': bundle_key,
            'profiles': composition['profiles'],
            'repository_order': list(composition['publishers']),
            'repositories': {},
        }
        for publisher, components in composition['publishers'].items():
            location = scope + '/' + publisher
            registry['repositories'][publisher] = {
                'url': PRIMARY + location,
                'components': components,
                'public_key': publisher_keys[publisher],
                'tuf': trust(
                    'publisher-' + publisher,
                    identity + '-' + publisher,
                    PRIMARY + location + '/tuf',
                ),
            }
        editor_lock = (
            Path(root) / release['targets'][target]['recipes']['editor']['lock']
        )
        registry['repositories']['distribution']['external_origins'] = json.loads(
            editor_lock.read_text()
        )['external_origins']
        validate_registry(registry)
        validate_source(source)
        atomic_json(public / source_path, source)
        atomic_json(public / registry_path, registry)
    atomic_json(private / 'secrets.json', secrets)
    (private / 'secrets.json').chmod(0o600)
    return public


def configure(
    root,
    manifest,
    trust,
    output,
    *,
    r2_endpoint,
    staging_repository,
    bundle_version,
    version=None,
    bucket='wpilib1-enam',
):
    """Render deployment files from public trust only; never create or read keys."""
    release, composition = definition(root, manifest)
    endpoint = https_origin(r2_endpoint)
    if (
        not re.fullmatch(r'[A-Za-z][A-Za-z0-9._-]*', staging_repository)
        or staging_repository == 'installer'
    ):
        raise ValueError('Supply a distinct existing Artifactory staging repository')
    if not re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+', bundle_version):
        raise ValueError('Supply a numeric three-part macOS bundle version')
    version = version or composition['release'].removeprefix('v')
    if not valid_manager_version(version):
        raise ValueError('Invalid manager release version')

    # Validate the existing public documents before creating any output. Copy only
    # these explicit files, never an input directory that might contain PEM keys.
    public_files = {}
    for target in RUNNERS:
        source_path = f'deployment/registries/{target}.json'
        registry_path = f'deployment/approved-registries/{target}.json'
        source_file, registry_file = contained(trust, source_path), contained(
            trust, registry_path
        )
        source = json.loads(source_file.read_text())
        registry = json.loads(registry_file.read_text())
        validate_source(source)
        validate_registry(registry)
        for entry in (source['tuf'], source['client_updates'],
                      *(repo['tuf'] for repo in registry['repositories'].values())):
            require_production_algorithms(entry)
        scope = '/'.join((composition['season'], release['channel'], target))
        if (
            any(
                document[key] != expected
                for document in (source, registry)
                for key, expected in [
                    ('target', target),
                    ('season', composition['season']),
                    ('channel', release['channel']),
                ]
            )
            or source.get('wpilib_year_folder') != composition['wpilib_year_folder']
            or source.get('robotpy_workload', False) != ('python' in composition['profiles'])
            or source.get('allow_loopback_http')
            or source.get('transport_mirrors') != MIRRORS
            or source['url'] != PRIMARY + scope + '/registry/registry.json'
            or source['tuf']['url'] != PRIMARY + scope + '/registry/tuf'
            or source['client_updates']['url'] != PRIMARY + scope + '/manager/tuf'
            or registry['profiles'] != composition['profiles']
            or {
                name: repo['components']
                for name, repo in registry['repositories'].items()
            }
            != composition['publishers']
        ):
            raise ValueError('Public trust differs from the requested release scope')
        for publisher, repository in registry['repositories'].items():
            if (
                repository['url'] != PRIMARY + scope + '/' + publisher
                or repository['tuf']['url'] != repository['url'] + '/tuf'
            ):
                raise ValueError(
                    'Public publisher trust differs from the release destination'
                )
        public_files[source_path], public_files[registry_path] = (
            source_file,
            registry_file,
        )

    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=False)
    for relative, source in public_files.items():
        destination = output / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, destination)

    def destination(scope):
        return {
            'storage': {
                'type': 's3',
                'bucket': bucket,
                'prefix': 'installer/' + scope,
                'public_url': PRIMARY + scope,
                'endpoint_url': endpoint,
                'region': 'auto',
            },
            'replica_storage': {
                'type': 'artifactory',
                'api_url': 'https://frcmaven.wpi.edu/artifactory',
                'staging_repository': staging_repository,
                'release_repository': 'installer',
                'prefix': scope,
                'public_url': BACKUP + scope,
                'writer_repository': 'wpilibsuite/wpilib-installer',
            },
        }

    production = {
        'schema': 1,
        'kind': 'wpilib-production-release',
        'manifest': manifest,
        'version': version,
        'sequence': 1,
        'bundle_version': bundle_version,
        'initialize': True,
        'targets': {},
    }
    for target in RUNNERS:
        scope = '/'.join((composition['season'], release['channel'], target))
        source_path = f'deployment/registries/{target}.json'
        registry_path = f'deployment/approved-registries/{target}.json'
        for publisher in composition['publishers']:
            config = {
                'source': source_path,
                'publisher': publisher,
                **destination(scope + '/' + publisher),
            }
            atomic_json(
                output
                / release['targets'][target]['publishers'][publisher][
                    'publication_config'
                ],
                config,
            )
        configs = {}
        for kind, suffix in [
            ('registry', '/registry'),
            ('bundle', ''),
            ('manager', '/manager'),
        ]:
            config_path = f'deployment/{kind}-publications/{target}.json'
            config = {'source': source_path, **destination(scope + suffix)}
            if kind == 'registry':
                config.update(
                    approved_registry=registry_path, valid_days=7, renew_before_days=3
                )
            if kind == 'manager':
                config['release'] = {'sequence': 1, 'version': version}
            atomic_json(output / config_path, config)
            configs[kind + '_config'] = config_path
        production['targets'][target] = {'source': source_path, **configs}
    atomic_json(output / 'deployment/production-release.json', production)
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    trust = commands.add_parser(
        'trust', help='Generate keys and public trust without storage configuration'
    )
    trust.add_argument(
        '--yubikey-identity', type=Path, metavar='FILE',
        help='Encrypt only the offline roots using this age-plugin-yubikey identity',
    )
    storage = commands.add_parser(
        'configure', help='Create publication configuration using public trust files'
    )
    for command in (trust, storage):
        command.add_argument('--root', type=Path, default=Path('.'))
        command.add_argument('--manifest', default='packaging/release.json')
        command.add_argument('--output', type=Path, required=True)
    storage.add_argument(
        '--trust',
        type=Path,
        required=True,
        help='Public trust tree; private keys are not needed',
    )
    storage.add_argument('--r2-endpoint', required=True)
    storage.add_argument('--staging-repository', required=True)
    storage.add_argument('--bundle-version', required=True)
    storage.add_argument('--version')
    args = parser.parse_args()
    if args.command == 'trust':
        print(create_trust(args.root, args.manifest, args.output,
                           yubikey_identity=args.yubikey_identity))
    else:
        print(
            configure(
                args.root,
                args.manifest,
                args.trust,
                args.output,
                r2_endpoint=args.r2_endpoint,
                staging_repository=args.staging_repository,
                bundle_version=args.bundle_version,
                version=args.version,
            )
        )


if __name__ == '__main__':
    main()
