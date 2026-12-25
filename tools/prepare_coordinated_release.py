"""Prepare pinned producer handoffs and matching development installation media."""

import argparse
import json
from pathlib import Path
import shutil

from installer_tooling.coordinated_release import contained, definition, prepare
from installer_tooling.external_assets import acquire
from installer_tooling.offline_acceptance import host_target
from installer_tooling.archival import INDEFINITE_POLICY
from installer_tooling.bundle import assemble
from installer_tooling.common import atomic_json, digest, keygen
from installer_tooling.registry_updates import publish_registry, refresh
from installer_tooling.repository import publish
from installer_tooling.tuf_repository import demo_trust


def publish_composed(args, work, config, editor, descriptor, *, external_origins):
    target = args.target
    catalog = json.loads((work / 'catalog.json').read_text())
    keys, store = work / 'keys', work / 'store'
    registry = {
        'schema': 1,
        'target': target,
        'season': catalog['season'],
        'channel': catalog['channel'],
        'online_trust': 'tuf',
        'archive_policy': dict(INDEFINITE_POLICY),
        'profiles': config['profiles'],
        'repository_order': list(config['publishers']),
        'repositories': {},
        'bundle_public_key': keygen(keys / 'bundle.pem'),
    }
    for publisher, components in config['publishers'].items():
        url = (store / target / publisher).as_uri()
        registry['repositories'][publisher] = {
            'url': url,
            'components': components,
            'public_key': keygen(keys / (publisher + '.pem')),
            'tuf': demo_trust(
                keys / (publisher + '-tuf'),
                'first-release-' + publisher + '-' + target,
                url + '/tuf',
            ),
        }
    if 'distribution' in registry['repositories']:
        registry['repositories']['distribution']['external_origins'] = external_origins
    source_url = (store / target / 'registry/registry.json').as_uri()
    source = {
        'schema': 1,
        'kind': 'registry-source',
        'registry_id': 'first-release-acceptance-' + target,
        'target': target,
        'season': registry['season'],
        'channel': registry['channel'],
        'minimum_revision': 1,
        'archive_policy': dict(INDEFINITE_POLICY),
        'public_key': keygen(keys / 'registry.pem'),
        'url': source_url,
        'wpilib_year_folder': config['wpilib_year_folder'],
        'tuf': demo_trust(
            keys / 'registry-tuf',
            'first-release-registry-' + target,
            source_url.rsplit('/', 1)[0] + '/tuf',
        ),
    }
    if 'python' in config['profiles']:
        source['robotpy_workload'] = True
    atomic_json(work / 'registry-source.json', source)
    for publisher in config['publishers']:
        print('Publishing', publisher, flush=True)
        spec = work / 'composed' / publisher / 'spec.json'
        publish(
            spec,
            store,
            keys / (publisher + '.pem'),
            registry,
            args.ifw,
            external_inputs=(
                {descriptor['sha256']: editor} if publisher == 'distribution' else None
            ),
        )
        shutil.rmtree(spec.parent)
    publish_registry(
        registry, source, keys / 'registry.pem', 1, store / target / 'registry'
    )
    return finish_bundle(work, editor, descriptor)


def finish_bundle(work, editor, descriptor):
    source = json.loads((work / 'registry-source.json').read_text())
    view = refresh(source, work / 'assembly-cache')
    bundle = assemble(
        view.registry,
        work / 'bundle',
        work / 'keys/bundle.pem',
        work / 'assembly-cache',
        registry_record=view.record,
        registry_evidence=view.tuf_evidence,
    )
    if editor is not None:
        shutil.copyfile(editor, work / descriptor['download_name'])
    atomic_json(
        work / 'acceptance-input.json',
        {
            'schema': 1,
            'kind': 'first-release-acceptance-input',
            'bundle': str(bundle.relative_to(work)),
            'bundle_sha256': digest(bundle),
            'editor': descriptor,
            'target': source['target'],
            'catalog': 'catalog.json',
        },
    )
    shutil.rmtree(work / 'assembly-cache')
    print(work / 'registry-source.json', flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest', required=True)
    parser.add_argument('--root', type=Path, default=Path('.'))
    parser.add_argument('--target', default=host_target())
    parser.add_argument('--work', type=Path, required=True)
    parser.add_argument('--cache', type=Path, required=True)
    parser.add_argument('--ifw', type=Path, default=Path('.tools/ifw'))
    parser.add_argument('--offline', action='store_true')
    parser.add_argument('--debugger-inputs', type=Path)
    args = parser.parse_args()
    manifest, config = definition(args.root, args.manifest)
    prepare(
        args.root,
        args.manifest,
        args.target,
        args.work,
        args.cache,
        offline=args.offline,
        debugger_inputs=args.debugger_inputs,
    )
    descriptor = json.loads((args.work / 'editor.json').read_text())
    editor = acquire(
        descriptor,
        {k: descriptor[k] for k in ('size', 'sha256')},
        args.cache,
        online=not args.offline,
    )
    # Disposable trust only. Production publisher jobs consume the handoffs,
    # never these development keys, bundles or repository metadata.
    editor_lock = contained(
        args.root, manifest['targets'][args.target]['recipes']['editor']['lock']
    )
    publish_composed(
        args,
        args.work.resolve(),
        config,
        editor,
        descriptor,
        external_origins=json.loads(editor_lock.read_text())['external_origins'],
    )


if __name__ == '__main__':
    main()
