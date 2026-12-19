"""Metadata-only VS Code recipe for pinned legacy and producer archive inputs.

Microsoft's original archive is an external asset, never publisher payload. Both
input adapters verify the same archive and installed inventory before emitting a
fragment for the distribution publisher's complete release composition.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import tempfile

from .common import atomic_json, canonical, digest, safe_path
from .dashboard_packages import binary_architectures
from .external_assets import acquire, validate_file, validate_origins, validate_source
from .package_licenses import validate as validate_licenses
from .payload import inventory, validate_ownership, validate_records
from .release_archive import extract
from .recipe_inventory import verify_content
from .sdk_packages import release_tar

COMPONENT = 'org.wpilib.vscode'
TARGETS = ('linux-x64', 'windows-x64', 'macos-x64', 'macos-arm64')


def locked_bytes(base, record):
    """Read reviewed recipe metadata, not a mutable or escaping companion file."""
    validate_file({key: record[key] for key in ('size', 'sha256')})
    path = Path(base).resolve() / str(safe_path(record['path']))
    if (path.is_symlink() or not path.resolve().is_relative_to(Path(base).resolve())
            or record['size'] > 32 * 1024 * 1024):
        raise ValueError('Editor recipe metadata must be a bounded contained file')
    with path.open('rb') as stream:
        data = stream.read(record['size'] + 1)
    if len(data) != record['size'] or hashlib.sha256(data).hexdigest() != record['sha256']:
        raise ValueError('Editor recipe metadata differs from its lock')
    return data


def definition(lock_path, release, target):
    lock_path = Path(lock_path)
    lock = json.loads(lock_path.read_text())
    if (lock.get('kind') != 'wpilib-editor-lock' or lock.get('schema') not in (1, 2)
            or target not in TARGETS or not re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+', release)):
        raise ValueError('Unsupported editor recipe or target')
    selected = lock['versions'][release]
    if not re.fullmatch(r'[0-9a-f]{40}', selected['commit']):
        raise ValueError('Editor source commit must be immutable')
    recipe = selected['targets'][target]
    archive = recipe['external_archive']
    if set(archive) != {'url', 'download_name', 'prefix', 'size', 'sha256'} or archive['prefix'] != 'vscode':
        raise ValueError('Editor archive must extract into its dedicated vscode directory')
    validate_origins(lock['external_origins'])
    if any(not origin.startswith('https://') for origin in lock['external_origins']):
        raise ValueError('Editor recipe requires direct HTTPS upstream sources')
    validate_source({key: archive[key] for key in ('url', 'download_name')}, lock)
    validate_file({key: archive[key] for key in ('size', 'sha256')})
    files = None
    if lock['schema'] == 1:
        files = json.loads(locked_bytes(lock_path.parent, recipe['inventory']))
        check_files(recipe, target, files)
    elif not re.fullmatch('[0-9a-f]{64}', recipe.get('content_sha256', '')):
        raise ValueError('Missing editor content digest')
    for field in ('executable', 'product_manifest', 'package_manifest', 'license_source', 'third_party_notices'):
        safe_path(recipe[field])
    text = locked_bytes(lock_path.parent, selected['license_text']).decode('utf-8')
    licenses = [{'name': 'Microsoft Visual Studio Code software license terms', 'text': text}]
    validate_licenses(licenses)
    return selected, recipe, files, licenses


def check_files(recipe, target, files):
    if not isinstance(files, dict) or not files:
        raise ValueError('Editor inventory must not be empty')
    validate_records(files)
    validate_ownership(files)
    if any(not name.startswith('vscode/') or record.get('xattrs') for name, record in files.items()):
        raise ValueError('Editor files must stay under vscode and cannot require attribute restoration')
    for field in ('executable', 'product_manifest', 'package_manifest', 'license_source', 'third_party_notices'):
        name = str(safe_path(recipe[field]))
        if files.get(name, {}).get('type') != 'file':
            raise ValueError(f'Editor {field} must be an owned regular file')
    if target != 'windows-x64' and not files[recipe['executable']]['executable']:
        raise ValueError('Editor native entry point must be executable')


def package_archive(lock_path, release, target, archive, output, *, revision,
                    legacy_config=None, source_revision=None, season='2027', channel='sdk-development'):
    selected, recipe, expected, licenses = definition(lock_path, release, target)
    if type(revision) is not int or revision < 1:
        raise ValueError('Publisher revision must be a positive integer')
    if legacy_config is not None:
        config = json.loads(Path(legacy_config).read_text())
        # The legacy installer downloads the editor separately. Compare only its
        # locked editor fields; VSIX lists differ by host and SDK release.
        if any(config.get(key) != value for key, value in recipe['legacy_config'].items()):
            raise ValueError('Legacy editor configuration differs from the pinned recipe')
    output = Path(output).resolve()
    if output.exists():
        raise ValueError('Editor handoff output must be new')
    source = dict(recipe['external_archive'])
    desktop_id = None
    record = {key: source[key] for key in ('size', 'sha256')}
    # An explicit input archive is required, so packaging itself cannot fetch.
    # Copy/hash before extraction; changes to a caller's input cannot race review.
    with tempfile.TemporaryDirectory(prefix='wpilib-editor-input-') as tmp:
        tmp = Path(tmp)
        verified = acquire(source, record, tmp / 'cache', local=archive)
        tree = tmp / 'tree'
        attributes = extract(verified, tree / 'vscode')
        records = inventory(tree)
        check_files(recipe, target, records)
        if attributes or (expected is not None and records != expected):
            raise ValueError('Editor archive differs from the reviewed installed layout')
        expected = records
        product = json.loads((tree / recipe['product_manifest']).read_text())
        package = json.loads((tree / recipe['package_manifest']).read_text())
        if (product.get('commit') != selected['commit'] or product.get('quality') != 'stable'
                or product.get('version') != release or package.get('version') != release):
            raise ValueError('Editor archive version or source commit differs from the recipe')
        if target.startswith('linux-'):
            if not re.fullmatch(r'[0-9]{4}', season):
                raise ValueError('Linux editor identity requires a four-digit season')
            desktop_id = 'org.wpilib.vscode-' + season + '-' + release
            manifest = tree / recipe['package_manifest']
            original = manifest.read_text(encoding='utf-8')
            # Match exactly the reviewed JSON property, preserving all other producer bytes.
            matches = re.findall(r'"desktopName"\s*:\s*"[^"\\]*"', original)
            if len(matches) != 1 or package.get('desktopName') != 'code.desktop':
                raise ValueError('Unexpected upstream Linux desktop identity')
            replacements = [{'path': recipe['package_manifest'], 'search': matches[0],
                             'replace': '"desktopName": "' + desktop_id + '.desktop"'}]
            # Prevent a system-wide Code installation from overriding the package identity.
            product_text = (tree / recipe['product_manifest']).read_text(encoding='utf-8')
            matches = re.findall(r'"linuxDesktopName"\s*:\s*"[^"\\]*"', product_text)
            if matches:
                if len(matches) != 1:
                    raise ValueError('Ambiguous upstream Linux product identity')
                replacements.append({'path': recipe['product_manifest'], 'search': matches[0],
                                     'replace': '"linuxDesktopName": "' + desktop_id + '"'})
            from .archive_replacements import apply
            apply(tree, replacements, 'vscode')
            expected = inventory(tree)
            source['text_replacements'] = replacements
        if 'content_sha256' in recipe:
            verify_content(dict(recipe, id=COMPONENT), expected)
        system, architecture = target.split('-')
        actual_system, architectures = binary_architectures(tree / recipe['executable'])
        if system != actual_system or architecture not in architectures:
            raise ValueError('Editor executable does not support the package target')
    # No archive, extracted file, or generated user configuration is copied to
    # this handoff. The publisher independently verifies the direct upstream URL.
    package = {'id': COMPONENT, 'name': 'Visual Studio Code', 'version': release,
        'description': 'Managed editor acquired directly from Microsoft; language support is separately selectable.',
        'release_date': selected['release_date'], 'dependencies': {}, 'licenses': licenses,
        'external_archive': source, 'file_records': expected,
        'upstream': {'repository': 'https://github.com/microsoft/vscode', 'tag': release,
                     'commit': selected['commit'], 'executable': recipe['executable']},
        'recipe_sha256': hashlib.sha256(canonical({'version': release, 'commit': selected['commit'],
            'license_text': selected['license_text'], 'target': recipe})).hexdigest()}
    if desktop_id is not None:
        package['upstream']['linux_desktop_id'] = desktop_id
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.editor-handoff-', dir=output.parent) as tmp:
        stage = Path(tmp) / 'release'
        atomic_json(stage / 'spec.json', {'publisher': 'distribution', 'requires_composition': True,
            'target': target, 'season': season, 'channel': channel, 'revision': revision,
            'archive_format': 'tar.gz', 'packages': [package]})
        atomic_json(stage / 'provenance.json', {'schema': 1, 'version': release, 'target': target,
            'editor_commit': selected['commit'], 'archive': source,
            'recipe_lock_sha256': digest(lock_path), 'producer_revision': source_revision,
            'input_adapter': 'legacy-config' if legacy_config is not None else 'producer-archive'})
        stage.rename(output)
    return output / 'spec.json'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('legacy', 'package'))
    parser.add_argument('--lock', type=Path, required=True)
    parser.add_argument('--release', required=True)
    parser.add_argument('--target', choices=TARGETS, required=True)
    parser.add_argument('--archive', type=Path, required=True)
    parser.add_argument('--legacy-config', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--revision', type=int, required=True)
    parser.add_argument('--source-revision')
    parser.add_argument('--season', default='2027')
    parser.add_argument('--channel', default='sdk-development')
    parser.add_argument('--release-tar', type=Path)
    args = parser.parse_args()
    if (args.command == 'legacy') != (args.legacy_config is not None):
        parser.error('Only legacy requires --legacy-config; package consumes the original producer archive')
    spec = package_archive(args.lock, args.release, args.target, args.archive, args.output,
        revision=args.revision, legacy_config=args.legacy_config, source_revision=args.source_revision,
        season=args.season, channel=args.channel)
    if args.release_tar:
        release_tar(spec, args.release_tar)
    print(spec)


if __name__ == '__main__':
    main()
