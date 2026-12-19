"""Locked user-guide and Python API sites, with local equation runtimes.

These are independent static documentation packages. They install no Python
runtime, RobotPy workload, SDK or editor dependency.
"""
import argparse
import html
import json
import os
from pathlib import Path
import re
import shutil
import tarfile
import tempfile
from urllib.parse import urlsplit, unquote

from .common import atomic_json, digest, safe_path, version
from .package_licenses import collect
from .payload import inventory, validate_records
from .release_archive import extract
from .sdk_packages import TARGETS, extract_artifacts, release_tar, verified_archive

KINDS = {'guide': ('frc-docs', 'documentation/frc-docs'),
         'python': ('robotpy', 'documentation/python/mostrobotpy')}
MATHJAX = {'guide': 'https://cdn.jsdelivr.net/npm/mathjax@3/es5/tex-mml-chtml.js',
           'python': 'https://cdn.jsdelivr.net/npm/mathjax@4/tex-mml-chtml.js'}
VIDEO = re.compile(r'<iframe\b[^>]*\bsrc="(https://www\.youtube-nocookie\.com/[^"<>]+)"[^>]*>\s*</iframe>', re.I)


def release_definition(lock_path, release, kind):
    lock = json.loads(Path(lock_path).read_text())
    if lock.get('schema') != 1 or lock.get('kind') != 'wpilib-static-documentation-lock' or kind not in KINDS:
        raise ValueError('Unsupported static documentation lock or component')
    identities = {}
    for definition in lock['releases'].values():
        if not set(definition['packages']) <= set(KINDS) or not definition['packages']:
            raise ValueError('Static documentation lock must define guide and Python sites')
        if 'artifacts_member' in definition:
            safe_path(definition['artifacts_member'])
        for component, package in definition['packages'].items():
            prefix = 'documentation/' + component + '/'
            if (package['id'] != 'org.wpilib.docs.' + component or package['publisher'] != KINDS[component][0]
                    or package['dependencies'] != {} or package['entry_point'] != prefix + 'index.html'
                    or package['entry_point'] not in package['files']):
                raise ValueError('Invalid static documentation identity, dependencies or entry point')
            version(package['version'])
            validate_records(package['files'])
            if any(not name.startswith(prefix) or record['type'] != 'file' or record['executable']
                   for name, record in package['files'].items()):
                raise ValueError('Documentation may own only static files inside its component')
            if not package['license_sources'] or any(source.get('path') not in package['files'] or 'member' in source
                                                    for source in package['license_sources']):
                raise ValueError('Documentation notices must be present in the owned payload')
            identity = (package['id'], package['version'])
            if identity in identities and identities[identity] != package:
                raise ValueError('Same-version documentation metadata differs across releases')
            identities[identity] = package
    definition = lock['releases'][release]
    return definition, definition['packages'][kind]


def _normalize(definition, kind, inputs, output, runtimes):
    """Used by lock review and the verified producer/legacy import entry points."""
    inputs, output = Path(inputs), Path(output)
    if inputs.is_symlink():
        raise ValueError('Documentation source is a link')
    # Compare resolved link destinations to the same canonical site root. macOS
    # temporary paths commonly arrive through /var -> /private/var aliases.
    inputs, output = inputs.resolve(), output.resolve()
    records = inventory(inputs)
    if any(record['type'] != 'file' for record in records.values()) or 'index.html' not in records:
        raise ValueError('Documentation requires regular files and an index page')
    site = output / 'documentation' / kind
    site.parent.mkdir(parents=True)
    shutil.copytree(inputs, site)
    if any((site / name).exists() for name in ('mathjax', 'mathjax-font', 'WPILib-Documentation-LICENSE.txt')):
        raise ValueError('Documentation input collides with normalized runtime or notices')
    runtime_key = 'mathjax3' if kind == 'guide' else 'mathjax4'
    runtime = runtimes[runtime_key]
    extract(runtime, output / 'runtime-input')
    (output / 'runtime-input/package').rename(site / 'mathjax')
    shutil.rmtree(output / 'runtime-input')
    if kind == 'python':
        extract(runtimes['mathjax4-font'], output / 'runtime-input')
        font = output / 'runtime-input/package'
        metadata = json.loads((font / 'package.json').read_text())
        if metadata.get('name') != '@mathjax/mathjax-newcm-font' or metadata.get('license') != 'Apache-2.0':
            raise ValueError('Unexpected MathJax font package or declared license')
        (site / 'mathjax-font').mkdir()
        shutil.copytree(font / 'chtml', site / 'mathjax-font/chtml')
        for name in ('chtml.js', 'package.json'):
            shutil.copy2(font / name, site / 'mathjax-font' / name)
        # The published font package declares Apache-2.0 but omits a standalone
        # license file. Retain its metadata and the matching full license text
        # distributed with MathJax, alongside all browser font bytes/notices.
        shutil.copy2(site / 'mathjax/LICENSE', site / 'mathjax-font/LICENSE')
        shutil.rmtree(output / 'runtime-input')
    (site / 'WPILib-Documentation-LICENSE.txt').write_text(definition['notices'][kind]['text'], encoding='utf-8', newline='')
    replacements = videos = rooted = versions = unavailable = 0
    for page in sorted(site.rglob('*.html')):
        if page.is_relative_to(site / 'mathjax') or page.is_relative_to(site / 'mathjax-font'):
            continue
        data = page.read_text(encoding='utf-8')
        if kind == 'guide':
            relative_home = os.path.relpath(site, page.parent).replace(os.sep, '/') + '/'
            data, changed = re.subn(r'\b(href|src)="/en/latest/([^"<>]*)"',
                                   lambda match: match.group(1) + '="' + relative_home + match.group(2) + '"', data)
            rooted += changed
            data, changed = re.subn(r'\bhref="(/en/[^"<>]*)"',
                                   lambda match: 'href="https://docs.wpilib.org' + match.group(1) + '"', data)
            versions += changed
        elif page == site / '_modules/index.html':
            # Sphinx's source index includes native extension modules for which
            # the original archive contains no Python source page. Keep the
            # module names, but do not present broken local links as available.
            def source_link(match):
                nonlocal unavailable
                location = urlsplit(html.unescape(match.group(2)))
                path = (page.parent / unquote(location.path)).resolve()
                if (not location.scheme and not location.netloc and location.path
                        and path.is_relative_to(site / '_modules') and not path.exists()):
                    unavailable += 1
                    return '<span title="Source is not included in this documentation snapshot">' + match.group(4) + '</span>'
                return match.group(0)
            data = re.sub(r'<a\b([^>]*?)href="([^"<>]+)"([^>]*)>(.*?)</a>', source_link, data, flags=re.S)
        count = data.count(MATHJAX[kind])
        replacements += count
        runtime_script = site / 'mathjax' / ('es5/tex-mml-chtml.js' if kind == 'guide' else 'tex-mml-chtml.js')
        relative = os.path.relpath(runtime_script, page.parent).replace(os.sep, '/')
        data = data.replace(MATHJAX[kind], relative)
        if kind == 'python' and count:
            font = os.path.relpath(site / 'mathjax-font', page.parent).replace(os.sep, '/')
            settings = '<script>window.MathJax = window.MathJax || {}; window.MathJax.output = Object.assign({}, window.MathJax.output, {fontPath: new URL(' + json.dumps(font) + ', document.baseURI).href});</script>\n'
            marker = '<script defer="defer" src="' + relative + '"></script>'
            if data.count(marker) != count:
                raise ValueError('Python documentation changed its MathJax loader; review normalization')
            data = data.replace(marker, settings + marker)
        # Preserve access to videos without making offline page loads contact a
        # remote iframe. External video playback remains an explicit online link.
        data, changed = VIDEO.subn(lambda match: '<p><a href="' + html.escape(html.unescape(match.group(1)), quote=True)
                                  + '">Watch this video online (internet connection required).</a></p>', data)
        videos += changed
        page.write_text(data, encoding='utf-8', newline='')
    expected = definition['normalization'][kind]
    if {'mathjax_references': replacements, 'video_links': videos,
            'rooted_links': rooted, 'online_version_links': versions, 'unavailable_source_links': unavailable} != expected:
        raise ValueError('Unexpected documentation runtime/video references; review the source snapshot')
    for path in output.rglob('*'):
        if path.is_symlink():
            raise ValueError('Normalized documentation contains a link')
        path.chmod(0o755 if path.is_dir() else 0o644)


def normalize(lock_path, release, kind, inputs, output, cache, *, runtimes=None, offline=False):
    definition, package = release_definition(lock_path, release, kind)
    output = Path(output).resolve()
    if output.exists():
        raise ValueError('Documentation output must be new')
    runtime_names = ['mathjax3'] if kind == 'guide' else ['mathjax4', 'mathjax4-font']
    archives = {name: verified_archive(definition['runtimes'][name], cache,
                archive=(runtimes or {}).get(name), offline=offline) for name in runtime_names}
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.static-docs-', dir=output.parent) as temp:
        stage = Path(temp) / 'normalized'
        _normalize(definition, kind, inputs, stage, archives)
        if inventory(stage) != package['files']:
            raise ValueError('Documentation differs from the reviewed installed layout')
        stage.rename(output)
    return output


def import_legacy(lock_path, release, kind, output, cache, *, archive=None, runtimes=None, offline=False):
    definition, _ = release_definition(lock_path, release, kind)
    source = verified_archive(definition['archive'], cache, archive=archive, offline=offline)
    output = Path(output).resolve()
    if output.exists():
        raise ValueError('Documentation output must be new')
    output.parent.mkdir(parents=True, exist_ok=True)
    prefix = KINDS[kind][1] + '/'
    with tempfile.TemporaryDirectory(prefix='.static-docs-import-', dir=output.parent) as temp:
        temp = Path(temp)
        extract_artifacts(source, definition, temp / 'artifacts.tar.gz')
        inputs = temp / 'inputs'
        inputs.mkdir()
        with tarfile.open(temp / 'artifacts.tar.gz', 'r|gz') as src:
            for member in src:
                if not member.name.startswith(prefix) or member.isdir():
                    continue
                if not member.isfile():
                    raise ValueError('Non-regular legacy documentation file')
                name = str(safe_path(member.name[len(prefix):]))
                dest = inputs / name
                dest.parent.mkdir(parents=True, exist_ok=True)
                with src.extractfile(member) as stream, dest.open('xb') as out:
                    shutil.copyfileobj(stream, out)
        normalize(lock_path, release, kind, inputs, temp / 'normalized', cache, runtimes=runtimes, offline=offline)
        (temp / 'normalized').rename(output)
    return output


def package_inputs(lock_path, release, kind, target, inputs, output, *, revision,
                   season='2027', channel='release-development', source_revision=None):
    definition, package = release_definition(lock_path, release, kind)
    if target not in TARGETS or type(revision) is not int or revision < 1:
        raise ValueError('Unsupported target or publication revision')
    if source_revision is not None and not re.fullmatch('[0-9a-f]{40}|[0-9a-f]{64}', source_revision):
        raise ValueError('Producer revision must be immutable')
    inputs, output = Path(inputs).resolve(), Path(output).resolve()
    if output.exists() or inventory(inputs) != package['files']:
        raise ValueError('Documentation input differs from lock or output already exists')
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.static-docs-package-', dir=output.parent) as temp:
        stage = Path(temp) / 'release'
        payload = stage / package['id']
        shutil.copytree(inputs, payload)
        if inventory(payload) != package['files']:
            raise ValueError('Documentation changed during packaging')
        entry = {key: package[key] for key in ('id', 'name', 'version', 'release_date', 'dependencies')}
        entry.update(payload=package['id'], licenses=collect(payload, package['license_sources']))
        atomic_json(stage / 'spec.json', {'publisher': package['publisher'], 'target': target,
                    'season': season, 'channel': channel, 'revision': revision,
                    'archive_format': 'tar.gz', 'packages': [entry]})
        atomic_json(stage / 'provenance.json', {'recipe_sha256': digest(Path(__file__)),
                    'lock_sha256': digest(Path(lock_path)), 'release': release, 'kind': kind,
                    'source_revision': source_revision, 'archive': definition.get('archive', package.get('provenance')),
                    'notices': definition['notices'][kind], 'target': target})
        stage.rename(output)
    return output / 'spec.json'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('import-legacy', 'normalize', 'package'))
    parser.add_argument('--lock', type=Path, default=Path('packaging/wpilib-static-docs-lock.json'))
    parser.add_argument('--release', required=True)
    parser.add_argument('--kind', required=True, choices=KINDS)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--cache', type=Path, default=Path('build/upstream-cache'))
    parser.add_argument('--archive', type=Path)
    parser.add_argument('--inputs', type=Path)
    parser.add_argument('--offline', action='store_true')
    parser.add_argument('--target', choices=TARGETS)
    parser.add_argument('--revision', type=int)
    parser.add_argument('--season', default='2027')
    parser.add_argument('--channel', default='release-development')
    parser.add_argument('--source-revision')
    parser.add_argument('--release-tar', type=Path)
    args = parser.parse_args()
    if args.action == 'import-legacy':
        result = import_legacy(args.lock, args.release, args.kind, args.output, args.cache,
                               archive=args.archive, offline=args.offline)
    elif args.inputs is None:
        parser.error('normalize/package require --inputs')
    elif args.action == 'normalize':
        result = normalize(args.lock, args.release, args.kind, args.inputs, args.output, args.cache, offline=args.offline)
    else:
        if args.target is None or args.revision is None:
            parser.error('package requires --target and --revision')
        result = package_inputs(args.lock, args.release, args.kind, args.target, args.inputs, args.output,
                                revision=args.revision, season=args.season, channel=args.channel,
                                source_revision=args.source_revision)
        if args.release_tar:
            release_tar(result, args.release_tar)
    print(result)


if __name__ == '__main__':
    main()
