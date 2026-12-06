"""Real editor recipe and isolated Qt installation gate; not extension activation.

All upstream archives, extracted editor files and installed copies are temporary
and must never be uploaded as Actions artifacts. Only reports and the metadata
handoff are suitable for retention. Disposable trust here is not release trust.
"""
import argparse
import json
import shutil
from pathlib import Path
import tempfile

from installer_tooling.archival import INDEFINITE_POLICY
from installer_tooling.bundle_publication import prepare_bundle
from installer_tooling.bundle import assemble
from installer_tooling.common import atomic_json, keygen, digest
from installer_tooling.editor_packages import COMPONENT, definition, package_archive
from installer_tooling.external_assets import acquire
from installer_tooling.offline_acceptance import check_candidate, host_target
from installer_tooling.registry_updates import publish_registry, refresh
from installer_tooling.release_composition import compose
from installer_tooling.repository import publish
from installer_tooling.tuf_repository import demo_trust


def check(lock, release, legacy_config, ifw, report, client_work=None, baseline='1.133.0', cache=None, *, prepare_only=False, target=None):
    target = target or host_target()
    if prepare_only and client_work is None:
        raise ValueError('Prepare-only requires a private client workspace')
    if not prepare_only and target != host_target():
        raise ValueError('Editor acceptance requires the native target')
    _, recipe, _, _ = definition(lock, release, target)
    report = Path(report).resolve()
    report.unlink(missing_ok=True)
    if client_work is not None:
        client_work = Path(client_work).resolve()
        if client_work.exists() or client_work.is_relative_to(Path(__file__).resolve().parents[1]):
            raise ValueError('Client inputs require a new private directory outside the repository')
    with tempfile.TemporaryDirectory(prefix='wpilib-editor-acceptance-') as tmp:
        root = Path(tmp)
        descriptor = recipe['external_archive']
        archive = acquire(descriptor, {k: descriptor[k] for k in ('size', 'sha256')},
                          cache or root / 'private-input', online=True)
        producer = package_archive(lock, release, target, archive, root / 'producer', revision=2,
                                   channel='editor-development')
        legacy = package_archive(lock, release, target, archive, root / 'legacy', revision=2,
                                 legacy_config=legacy_config, channel='editor-development')
        if json.loads(producer.read_text()) != json.loads(legacy.read_text()):
            raise ValueError('Legacy and producer editor packages differ')
        spec = compose([producer], root / 'release', [COMPONENT])
        # This fixture's complete distribution contains only the editor. A real
        # distribution feed must compose all of its JDK/Gradle/editor components.
        store = root / 'store'
        url = (store / target / 'distribution').as_uri()
        bundle_key, registry_key = root / 'keys/bundle.pem', root / 'keys/registry.pem'
        source_url = (store / target / 'registry/registry.json').as_uri()
        registry = {'schema': 1, 'target': target, 'season': '2027', 'channel': 'editor-development',
            'online_trust': 'tuf', 'archive_policy': dict(INDEFINITE_POLICY),
            'bundle_public_key': keygen(bundle_key), 'profiles': {'editor': [COMPONENT]},
            'repository_order': ['distribution'], 'repositories': {'distribution': {
                'url': url, 'components': [COMPONENT], 'minimum_revision': 1,
                'public_key': keygen(root / 'keys/distribution.pem'),
                'external_origins': json.loads(Path(lock).read_text())['external_origins'],
                'tuf': demo_trust(root / 'keys/distribution-tuf', 'editor-distribution-' + target, url + '/tuf')}}}
        source = {'kind': 'registry-source', 'schema': 1, 'registry_id': 'editor-acceptance-' + target,
            'target': target, 'season': registry['season'], 'channel': registry['channel'],
            'minimum_revision': 1, 'public_key': keygen(registry_key), 'url': source_url,
            'archive_policy': registry['archive_policy'],
            'tuf': demo_trust(root / 'keys/registry-tuf', 'editor-registry-' + target,
                             source_url.rsplit('/', 1)[0] + '/tuf')}
        source_path = root / 'registry-source.json'
        atomic_json(source_path, source)
        publish_registry(registry, source, registry_key, 1, store / target / 'registry')
        baseline_input = None
        if client_work is not None:
            if tuple(map(int, baseline.split('.'))) >= tuple(map(int, release.split('.'))):
                raise ValueError('Editor upgrade baseline must precede the candidate')
            old_selected, old_recipe, _, _ = definition(lock, baseline, target)
            old_descriptor = old_recipe['external_archive']
            old_archive = acquire(old_descriptor, {k: old_descriptor[k] for k in ('size', 'sha256')},
                                  cache or root / 'private-input', online=True)
            old_fragment = package_archive(lock, baseline, target, old_archive, root / 'old-producer',
                                           revision=1, channel='editor-development')
            old_spec = compose([old_fragment], root / 'old-release', [COMPONENT])
            publish(old_spec, store, root / 'keys/distribution.pem', registry, ifw,
                    external_inputs={old_descriptor['sha256']: old_archive})
            view = refresh(source, root / 'assembly-cache')
            old_bundle = assemble(registry, root / 'old-bundle', bundle_key, root / 'assembly-cache',
                                  registry_record=view.record, registry_evidence=view.tuf_evidence)
            baseline_input = {'release': baseline, 'commit': old_selected['commit'], 'recipe': old_recipe,
                              'bundle_sha256': digest(old_bundle), 'archive': old_descriptor['download_name']}
        publish(spec, store, root / 'keys/distribution.pem', registry, ifw,
                external_inputs={descriptor['sha256']: archive})

        class EmptyOrigin:
            def get(self, name):
                return None

        candidate = root / 'candidate'
        plan = prepare_bundle(source, EmptyOrigin(), bundle_key, root / 'assembly-cache',
                              candidate, (root / 'public').as_uri(), initialize=True)
        publication = plan['current']['publication']['signed']
        if len(publication['external_downloads']) != 1:
            raise ValueError('Real editor bundle lost its upstream archive prerequisite')
        result = {'status': 'prepared', 'target': target}
        if not prepare_only:
            result = check_candidate(candidate, source_path, ifw, root / 'native', report)
            require_recipe_acceptance(result, release, target)
        if client_work is not None:
            client_work.mkdir(parents=True)
            shutil.copyfile(source_path, client_work / 'registry-source.json')
            bundle = candidate / 'current' / (publication['id'] + '.zip')
            shutil.copyfile(bundle, client_work / 'bundle.zip')
            shutil.copyfile(archive, client_work / descriptor['download_name'])
            shutil.copyfile(old_bundle, client_work / 'baseline.zip')
            shutil.copyfile(old_archive, client_work / baseline_input['archive'])
            atomic_json(client_work / 'client-input.json', {
                'kind': 'real-editor-acceptance-input', 'schema': 2, 'target': target,
                'release': release, 'commit': json.loads(Path(lock).read_text())['versions'][release]['commit'],
                'recipe': recipe, 'bundle_sha256': digest(bundle), 'archive': descriptor['download_name'],
                'baseline': baseline_input})
        if prepare_only:
            # Candidate metadata and bundles are redistributable; Microsoft
            # archives stay private and are acquired again on the native runner.
            shutil.copytree(candidate, client_work / 'recipe-candidate')
            atomic_json(report, result)
        else:
            print(json.dumps({'target': target, 'status': result['status'], 'version': release,
                              'upgrade_mode': result['upgrade_mode'],
                              'package_validation': result['package_validation']}, indent=2))
    return result


def require_recipe_acceptance(result, release, target):
    if (result['inventory'] != {COMPONENT: release}
            or result['upgrade_mode'] != 'initial-reinstall'
            or 'native-executable' not in result['package_validation'][COMPONENT]['checks']):
        raise ValueError('Real editor recipe did not pass native initial installation and maintenance')
    if target.startswith('macos') and not result['package_validation'][COMPONENT]['native']['codesign_verified']:
        raise ValueError('Installed editor application signature was not verified')


def check_prepared(client_work, ifw, report):
    work = Path(client_work).resolve()
    config = json.loads((work / 'client-input.json').read_text())
    if config['target'] != host_target():
        raise ValueError('Editor acceptance requires the native target')
    with tempfile.TemporaryDirectory(prefix='wpilib-editor-native-') as temporary:
        result = check_candidate(work / 'recipe-candidate', work / 'registry-source.json',
                                 ifw, Path(temporary) / 'native', report)
    require_recipe_acceptance(result, config['release'], config['target'])
    # The subsequent manager gate removes every original input and requires an
    # exact file set. The separate Qt candidate has now served its purpose.
    shutil.rmtree(work / 'recipe-candidate')
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--lock', type=Path, default=Path('packaging/wpilib-editor-lock.json'))
    parser.add_argument('--release', default='1.134.0')
    parser.add_argument('--legacy-config', type=Path, default=Path('packaging/editor/legacy-v2027.0.0-alpha-8.json'))
    parser.add_argument('--ifw', type=Path, required=True)
    parser.add_argument('--report', type=Path, required=True)
    parser.add_argument('--client-work', type=Path, help='Export temporary inputs outside the repository for the C# manager gate')
    parser.add_argument('--cache', type=Path, help='Reuse verified upstream archive downloads')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--prepare-only', action='store_true')
    mode.add_argument('--check-only', action='store_true')
    parser.add_argument('--target', help='Preparation target; checks always require the native host')
    args = parser.parse_args()
    if args.check_only:
        if args.client_work is None:
            parser.error('--check-only requires --client-work')
        check_prepared(args.client_work, args.ifw.resolve(), args.report)
    else:
        check(args.lock.resolve(), args.release, args.legacy_config.resolve(), args.ifw.resolve(), args.report,
              args.client_work, cache=args.cache, prepare_only=args.prepare_only, target=args.target)


if __name__ == '__main__':
    main()
