"""Platform-neutral API documentation, normalized identically for legacy and producer inputs.

The source HTML and assets remain intact except for the reviewed MathJax URL
replacement. A pinned local runtime makes C++ equations available without a CDN.
Core documentation is a publisher fragment and must be composed before release.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import tarfile
import tempfile

from .common import atomic_json, canonical, digest, safe_path, version
from .package_licenses import collect as collect_licenses
from .payload import entry, inventory, validate_ownership, validate_records
from .release_archive import extract
from .sdk_packages import TARGETS, extract_artifacts, release_tar, verified_archive

KINDS = ('cpp', 'java')
MATHJAX_URL = b'https://cdn.jsdelivr.net/npm/mathjax@2/MathJax.js'
RUNTIME_PARTS = {'MathJax.js', 'config', 'extensions', 'jax', 'localization', 'fonts', 'LICENSE'}


def release_definition(lock_path, release):
    lock = json.loads(Path(lock_path).read_text())
    if lock.get('schema') != 1 or lock.get('kind') != 'wpilib-api-documentation-lock':
        raise ValueError('Unsupported documentation lock')
    identities = {}
    for item in lock['releases'].values():
        ids, owned = set(), []
        for package in item['packages']:
            kind = package['id'].removeprefix('org.wpilib.docs.')
            if kind not in KINDS or package['id'] in ids or package['dependencies'] != {}:
                raise ValueError('Invalid API documentation component')
            ids.add(package['id'])
            version(package['version'])
            validate_records(package['files'])
            if any(not name.startswith(f'documentation/{kind}/') or record['type'] != 'file'
                   or record['executable'] for name, record in package['files'].items()):
                raise ValueError('Documentation must own only static files under its directory')
            if package['entry_point'] != f'documentation/{kind}/index.html' or package['entry_point'] not in package['files']:
                raise ValueError('Documentation entry point missing')
            if any(source.get('path') not in package['files'] or 'member' in source for source in package['license_sources']):
                raise ValueError('Documentation license outside its owned files')
            owned.extend(package['files'])
            identity = (package['id'], package['version'])
            if identity in identities and identities[identity] != package:
                raise ValueError('Same-version documentation metadata differs across releases')
            identities[identity] = package
        if ids != {'org.wpilib.docs.' + kind for kind in KINDS}:
            raise ValueError('Recipe must include both API documentation components')
        validate_ownership(owned)
        if 'artifacts_member' in item:
            safe_path(item['artifacts_member'])
    return lock['releases'][release]


def _normalize(definition, inputs, destination, mathjax_archive):
    """Inputs are documentation/{cpp,java}, LICENSE.md and ThirdPartyNotices.txt.

This internal helper also serves lock review. The public entry point checks its
entire result against the reviewed installed-file inventory before promotion.
"""
    inputs, destination = Path(inputs), Path(destination)
    destination.mkdir()
    for kind in KINDS:
        source = inputs / 'documentation' / kind
        if source.is_symlink() or not source.resolve().is_relative_to(inputs.resolve()):
            raise ValueError('Documentation input directory escapes the producer tree')
        # Inventory rejects escaping links and ambiguous/case-colliding names;
        # documentation additionally rejects all links and executable files.
        records = inventory(source)
        if any(record['type'] != 'file' for record in records.values()):
            raise ValueError('Documentation input must contain regular files only')
        target = destination / 'documentation' / kind
        shutil.copytree(source, target)
        if (target / 'mathjax').exists():
            raise ValueError('Producer documentation collides with the private MathJax runtime')
        for name in ('LICENSE.md', 'ThirdPartyNotices.txt'):
            data = (inputs / name).read_bytes()
            if 'notice_sha256' in definition:
                matches = hashlib.sha256(data).hexdigest() == definition['notice_sha256'][name]
            else:
                matches = data.decode('utf-8') == definition['texts'][name]
            if not matches:
                raise ValueError('Producer license differs from the locked source revision')
            dest = target / ('WPILib-' + name if name == 'LICENSE.md' else name)
            if dest.exists():
                raise ValueError('Producer documentation collides with the added license files')
            dest.write_bytes(data)
    with tempfile.TemporaryDirectory(prefix='.mathjax-', dir=destination.parent) as tmp:
        extract(mathjax_archive, Path(tmp) / 'unpacked')
        runtime = Path(tmp) / 'unpacked/package'
        if not RUNTIME_PARTS <= {p.name for p in runtime.iterdir()}:
            raise ValueError('Incomplete MathJax runtime')
        for name in sorted(RUNTIME_PARTS):
            source = runtime / name
            dest = destination / 'documentation/cpp/mathjax' / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            if source.is_dir(): shutil.copytree(source, dest)
            else: shutil.copy2(source, dest)
    cpp = destination / 'documentation/cpp'
    replacements = 0
    for page in cpp.rglob('*.html'):
        if page.is_relative_to(cpp / 'mathjax'): continue
        data = page.read_bytes()
        relative = os.path.relpath(cpp / 'mathjax/MathJax.js', page.parent).replace(os.sep, '/')
        replacements += data.count(MATHJAX_URL)
        page.write_bytes(data.replace(MATHJAX_URL, relative.encode()))
    if replacements != definition['mathjax_references']:
        raise ValueError('Unexpected MathJax references; review the producer HTML recipe')
    for path in destination.rglob('*'):
        if path.is_symlink(): raise ValueError('Unexpected link in documentation payload')
        path.chmod(0o755 if path.is_dir() else 0o644)


def normalize(lock_path, release, inputs, output, cache, *, mathjax_archive=None, offline=False):
    definition = release_definition(lock_path, release)
    output = Path(output).resolve()
    if output.exists(): raise ValueError('Documentation output must be new')
    runtime = verified_archive(definition['mathjax'], cache, archive=mathjax_archive, offline=offline)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.docs-normalize-', dir=output.parent) as tmp:
        tree = Path(tmp) / 'tree'
        _normalize(definition, inputs, tree, runtime)
        expected = {name: record for p in definition['packages'] for name, record in p['files'].items()}
        if inventory(tree) != expected:
            raise ValueError('Documentation differs from the reviewed installed layout')
        tree.rename(output)
    return output


def import_legacy(lock_path, release, output, cache, *, archive=None, mathjax_archive=None, offline=False):
    definition = release_definition(lock_path, release)
    output = Path(output).resolve()
    if output.exists(): raise ValueError('Documentation output must be new')
    source = verified_archive(definition['archive'], cache, archive=archive, offline=offline)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.docs-import-', dir=output.parent) as tmp:
        tmp = Path(tmp); inputs = tmp / 'inputs'; inputs.mkdir()
        inner = tmp / 'artifacts.tar.gz'
        extract_artifacts(source, definition, inner)
        seen = set()
        with tarfile.open(inner, 'r|gz') as src:
            for member in src:
                if not any(member.name.startswith(f'documentation/{kind}/') for kind in KINDS) or member.isdir():
                    continue
                name = str(safe_path(member.name))
                if name in seen or not member.isfile():
                    raise ValueError('Duplicate or non-regular documentation input')
                seen.add(name)
                dest = inputs / name; dest.parent.mkdir(parents=True, exist_ok=True)
                with src.extractfile(member) as stream, dest.open('xb') as out:
                    shutil.copyfileobj(stream, out)
        for name, text in definition['texts'].items():
            if name not in ('LICENSE.md', 'ThirdPartyNotices.txt'):
                raise ValueError('Unknown documentation text input')
            (inputs / name).write_text(text, encoding='utf-8', newline='')
        normalize(lock_path, release, inputs, tmp / 'normalized', cache,
                  mathjax_archive=mathjax_archive, offline=offline)
        (tmp / 'normalized').rename(output)
    return output


def package_inputs(lock_path, release, target, inputs, output, *, revision,
                   season='2027', channel='sdk-development', source_revision=None):
    definition = release_definition(lock_path, release)
    if target not in TARGETS or type(revision) is not int or revision < 1:
        raise ValueError('Unsupported target or publication revision')
    if source_revision is not None and not re.fullmatch(r'[0-9a-f]{40}|[0-9a-f]{64}', source_revision):
        raise ValueError('Producer revision must be an immutable commit digest')
    inputs, output = Path(inputs).resolve(), Path(output).resolve()
    if output.exists(): raise ValueError('Documentation release directory must be new')
    expected = {name: record for p in definition['packages'] for name, record in p['files'].items()}
    if inventory(inputs) != expected:
        raise ValueError('Normalized documentation differs from the lock')
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.docs-release-', dir=output.parent) as tmp:
        stage = Path(tmp) / 'release'; stage.mkdir(); specs = []
        for package in definition['packages']:
            payload = stage / package['id']
            for name, record in package['files'].items():
                if entry(inputs, name) != record: raise ValueError('Documentation changed during packaging')
                dest = payload / name; dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(inputs / name, dest)
            if inventory(payload) != package['files']: raise ValueError('Packaged documentation differs from lock')
            spec = {key: package[key] for key in ('id', 'name', 'version', 'dependencies', 'release_date')}
            spec.update(description=package['name'], payload=package['id'],
                        licenses=collect_licenses(payload, package['license_sources']),
                        upstream={**definition['source'], 'tag': release, 'entry_point': package['entry_point']},
                        recipe_sha256=hashlib.sha256(canonical(package)).hexdigest())
            specs.append(spec)
        atomic_json(stage / 'spec.json', {'publisher': 'core', 'requires_composition': True,
                    'target': target, 'season': season, 'channel': channel, 'revision': revision,
                    'archive_format': 'tar.gz', 'packages': specs})
        atomic_json(stage / 'provenance.json', {'release': release, 'source': definition['source'],
                    'producer_revision': source_revision, 'recipe_lock_sha256': digest(lock_path),
                    'mathjax': definition['mathjax'], 'target': target})
        stage.rename(output)
    return output / 'spec.json'


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('action', choices=('import-legacy', 'normalize', 'package'))
    p.add_argument('--lock', type=Path, default=Path('packaging/wpilib-docs-lock.json'))
    p.add_argument('--release', required=True)
    p.add_argument('--target', choices=TARGETS)
    p.add_argument('--inputs', type=Path)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--cache', type=Path, default=Path('build/upstream-cache'))
    p.add_argument('--archive', type=Path)
    p.add_argument('--mathjax-archive', type=Path)
    p.add_argument('--offline', action='store_true')
    p.add_argument('--revision', type=int)
    p.add_argument('--season', default='2027')
    p.add_argument('--channel', default='sdk-development')
    p.add_argument('--source-revision')
    p.add_argument('--release-tar', type=Path)
    a = p.parse_args()
    if a.action == 'import-legacy':
        result = import_legacy(a.lock, a.release, a.output, a.cache, archive=a.archive,
                               mathjax_archive=a.mathjax_archive, offline=a.offline)
    elif a.inputs is None: p.error('normalize/package require --inputs')
    elif a.action == 'normalize':
        result = normalize(a.lock, a.release, a.inputs, a.output, a.cache,
                           mathjax_archive=a.mathjax_archive, offline=a.offline)
    else:
        if a.target is None or a.revision is None: p.error('package requires --target and --revision')
        result = package_inputs(a.lock, a.release, a.target, a.inputs, a.output, revision=a.revision,
                                season=a.season, channel=a.channel, source_revision=a.source_revision)
        if a.release_tar: release_tar(result, a.release_tar)
    print(result)


if __name__ == '__main__': main()
