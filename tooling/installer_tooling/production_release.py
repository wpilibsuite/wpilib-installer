"""Validate production routing and bind native acceptance to published packages."""

import json
from pathlib import Path
import re
import shutil

from .bundle_publication import load_candidate
from .common import atomic_json, digest, valid_manager_version
from .coordinated_release import contained, definition, publication, RUNNERS
from .external_assets import acquire
from .production_setup import PRIMARY, BACKUP, MIRRORS
from .registry import validate_registry
from .registry_updates import validate_source
from .root_signing import require_production_algorithms


def validate_resume_run(run, repository, revision):
    allowed = {
        'coordinated-release.yml',
        'elastic-release.yml',
        'advantagescope-release.yml',
        'offline-bundles.yml',
        'registry-renewal.yml',
        'publication-maintenance.yml',
    }
    if (
        run.get('repository', {}).get('full_name') != repository
        or run.get('head_repository', {}).get('full_name') != repository
        or run.get('head_sha') != revision
        or run.get('status') != 'completed'
        or run.get('event')
        not in {'push', 'workflow_dispatch', 'schedule', 'repository_dispatch'}
        or run.get('path') not in {'.github/workflows/' + name for name in allowed}
    ):
        raise ValueError(
            'Resume requires a completed trusted publication run at this exact commit'
        )


def plan(root, path, manifest):
    config = json.loads(contained(root, path).read_text())
    release, composition = definition(root, manifest)
    if (
        config.get('schema') != 1
        or config.get('kind') != 'wpilib-production-release'
        or config['manifest'] != manifest
        or set(config['targets']) != set(RUNNERS)
        or type(config['initialize']) is not bool
        or type(config['sequence']) is not int
        or config['sequence'] < 1
        or not valid_manager_version(config['version'])
        or not re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+', config['bundle_version'])
    ):
        raise ValueError('Invalid production release plan')
    jobs = []
    for target, selected in config['targets'].items():
        source = json.loads(contained(root, selected['source']).read_text())
        validate_source(source)
        require_production_algorithms(source['tuf'])
        require_production_algorithms(source['client_updates'])
        scope = '/'.join((composition['season'], release['channel'], target))
        if (
            any(
                source[key] != expected
                for key, expected in [
                    ('season', composition['season']),
                    ('channel', release['channel']),
                    ('target', target),
                ]
            )
            or source.get('allow_loopback_http')
            or source.get('transport_mirrors') != MIRRORS
            or source.get('wpilib_year_folder') != composition['wpilib_year_folder']
            or source.get('robotpy_workload', False) != ('python' in composition['profiles'])
            or source['url'] != PRIMARY + scope + '/registry/registry.json'
            or source['tuf']['url'] != PRIMARY + scope + '/registry/tuf'
            or source['client_updates']['url'] != PRIMARY + scope + '/manager/tuf'
        ):
            raise ValueError(
                'Production bootstrap differs from the reviewed release scope'
            )
        for kind, suffix in [
            ('registry', '/registry'),
            ('bundle', ''),
            ('manager', '/manager'),
        ]:
            destination = json.loads(
                contained(root, selected[kind + '_config']).read_text()
            )
            if (
                destination['source'] != selected['source']
                or destination['storage']['type'] != 's3'
                or destination['replica_storage']['type'] != 'artifactory'
                or destination['storage']['public_url'].rstrip('/')
                != PRIMARY + scope + suffix
                or destination['replica_storage']['public_url'].rstrip('/')
                != BACKUP + scope + suffix
            ):
                raise ValueError(
                    'Production destinations must match both scoped endpoints'
                )
            if kind == 'manager' and any(
                destination['release'][key] != config[key]
                for key in ('sequence', 'version')
            ):
                raise ValueError('Manager identity differs from the release plan')
            if kind == 'registry':
                registry = json.loads(
                    contained(root, destination['approved_registry']).read_text()
                )
                validate_registry(registry)
                for repo in registry['repositories'].values():
                    require_production_algorithms(repo['tuf'])
                if (
                    any(
                        registry[key] != source[key]
                        for key in ('target', 'season', 'channel')
                    )
                    or registry.get('profiles') != composition['profiles']
                    or {
                        name: repo['components']
                        for name, repo in registry['repositories'].items()
                    }
                    != composition['publishers']
                ):
                    raise ValueError(
                        'Approved registry differs from the release composition'
                    )
        for publisher, publisher_config in release['targets'][target][
            'publishers'
        ].items():
            publication(
                root,
                publisher_config['publication_config'],
                publisher,
                target,
                composition['season'],
                release['channel'],
            )
            publisher_destination = json.loads(
                contained(root, publisher_config['publication_config']).read_text()
            )
            repo = registry['repositories'][publisher]
            if (
                publisher_destination['source'] != selected['source']
                or repo['url'] != PRIMARY + scope + '/' + publisher
                or repo['tuf']['url'] != repo['url'] + '/tuf'
            ):
                raise ValueError(
                    'Publisher authorization differs from the production bootstrap or destination'
                )
        jobs.append(
            {
                'target': target,
                'runner': RUNNERS[target],
                **selected,
                'bundle_artifact': 'offline-candidate-'
                + Path(selected['bundle_config']).stem,
            }
        )
    return {**config, 'matrix': {'include': jobs}}


def prepare_fixture(source_path, candidate, catalog_path, output, cache):
    """Reuse the accepted public bundle; acquire Microsoft's editor privately."""
    source = json.loads(Path(source_path).read_text())
    candidate = Path(candidate)
    accepted = load_candidate(candidate, source)
    publication = accepted['current']['publication']['signed']
    catalog = json.loads(Path(catalog_path).read_text())
    expected = {
        name: publisher
        for publisher, names in catalog['publishers'].items()
        for name in names
    }
    actual = {
        item['id']: (item['publisher'], item['version'])
        for item in publication['components']
    }
    if (
        actual
        != {
            name: (expected[name], version)
            for name, version in catalog['versions'].items()
        }
        or any(catalog[key] != source[key] for key in ('target', 'season', 'channel'))
        or catalog['wpilib_year_folder'] != source['wpilib_year_folder']
    ):
        raise ValueError('Production bundle differs from the accepted release catalog')
    downloads = publication.get('external_downloads', [])
    if len(downloads) != 1 or downloads[0]['package'] != 'org.wpilib.vscode':
        raise ValueError(
            'Full catalog requires its single locked Microsoft editor download'
        )
    editor = downloads[0]
    archive = acquire(
        editor, {key: editor[key] for key in ('size', 'sha256')}, cache, online=True
    )
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    bundle = candidate / 'current' / (publication['id'] + '.zip')
    # The fixture is private local test media, never a redistributable editor artifact.
    shutil.copyfile(archive, output / editor['download_name'])
    shutil.copyfile(bundle, output / bundle.name)
    atomic_json(output / 'catalog.json', catalog)
    atomic_json(
        output / 'acceptance-input.json',
        {
            'schema': 1,
            'kind': 'first-release-acceptance-input',
            'bundle': bundle.name,
            'bundle_sha256': digest(bundle),
            'editor': editor,
            'target': source['target'],
            'catalog': 'catalog.json',
        },
    )
    return output
