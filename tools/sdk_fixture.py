"""Disposable SDK upgrade pair derived from current production recipes."""

import hashlib
import json
import shutil

from installer_tooling import coordinated_release, producer_recipe
from installer_tooling.common import atomic_json

CHANGED = {
    'org.wpilib.sdk.common',
    'org.wpilib.java',
    'org.wpilib.cpp',
    'org.wpilib.support.romi',
    'org.wpilib.support.xrp',
}
MARKER = b'Disposable SDK acceptance baseline\n'
OBSOLETE = 'licenses/org.wpilib.sdk.common/acceptance-baseline.txt'


def baseline(package, tree):
    """A lower package revision with one obsolete file, using today's Maven ABI."""
    if package['id'] not in CHANGED:
        return
    package['version'] = '0.0.1'
    for dependency in CHANGED.intersection(package['dependencies']):
        package['dependencies'][dependency] = {'exact': '0.0.1'}
    if package['id'] == 'org.wpilib.sdk.common':
        marker = tree / OBSOLETE
        with marker.open('xb') as stream:
            stream.write(MARKER)


def generate(args, work, repo):
    manifest, composition = coordinated_release.definition(
        repo, 'packaging/release.json'
    )
    recipes = manifest['targets'][args.target]['recipes']
    enabled = {
        'sdk': args.lock,
        'cpp': args.cpp_lock,
        'tools': args.tools_lock,
        'docs': args.docs_lock,
        'training': args.training_lock,
        'guide': args.static_docs_lock,
        'python': args.static_docs_lock,
    }
    outputs = {}
    for family, lock in enabled.items():
        if not lock:
            continue
        recipe = recipes[family]
        raw = coordinated_release.materialize(
            recipe['sources'], work / 'raw' / family, args.cache, offline=args.offline
        )
        tree = work / 'normalized' / family
        receipt = producer_recipe.generate(
            family,
            lock,
            recipe['release'],
            args.target,
            raw,
            tree,
            args.cache,
            offline=args.offline,
        )
        shutil.rmtree(raw)
        data = json.loads(receipt.read_bytes())
        upstream = data['releases'][recipe['release']]
        definition = upstream.get('targets', {}).get(args.target, upstream)
        outputs[family] = (receipt, recipe['release'], tree, definition)
        if family == 'tools':
            atomic_json(work / 'tools-lock.json', data)
    return outputs, composition['release']


def expectations(work, outputs, tag, compiler, old):
    """Transfer independent expectations for native verification with the bundles."""
    definitions = {family: item[3] for family, item in outputs.items()}
    if compiler:
        definitions['compiler'] = compiler
    if old:
        definitions['old-compiler'] = old
    atomic_json(
        work / 'sdk-expectations.json', {'release': tag, 'definitions': definitions}
    )


def publish_baseline(spec):
    data = json.loads(spec.read_bytes())
    for package in data['packages']:
        baseline(package, spec.parent / package['payload'])
    atomic_json(spec, data)


def expected_baseline(packages):
    for package in packages:
        if package['id'] in CHANGED:
            package['version'] = '0.0.1'
        if package['id'] == 'org.wpilib.sdk.common':
            data = MARKER
            package['files'][OBSOLETE] = dict(
                type='file',
                executable=False,
                size=len(data),
                sha256=hashlib.sha256(data).hexdigest(),
            )
