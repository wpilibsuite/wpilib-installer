"""Download and verify exact Ubuntu sources identified by shipped-file inventories.

Run in a disposable Ubuntu builder with authenticated deb-src indexes configured.
This collects upstream source plus Ubuntu packaging patches. It does not establish
complete source/relinking coverage for Qt, NuGet or the manager as a whole.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess


def digest(path):
    value = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            value.update(chunk)
    return value.hexdigest()


def verify(directory, package, version):
    descriptors = list(directory.glob('*.dsc'))
    if len(descriptors) != 1 or descriptors[0].is_symlink():
        raise ValueError('Expected one regular Debian source descriptor')
    descriptor = descriptors[0]
    text = descriptor.read_text(encoding='utf-8')
    fields = {}
    current = None
    for line in text.splitlines():
        if line.startswith('-----BEGIN PGP SIGNATURE-----'):
            break
        if line.startswith((' ', '\t')) and current:
            fields[current] += '\n' + line.strip()
        elif re.match(r'^[A-Za-z][A-Za-z0-9-]*:', line):
            current, value = line.split(':', 1)
            if current in fields:
                raise ValueError('Duplicate source descriptor field')
            fields[current] = value.strip()
        else:
            current = None
    if fields.get('Source') != package or fields.get('Version') != version:
        raise ValueError('Downloaded source differs from the shipped binary source version')
    files = {descriptor.name: {'sha256': digest(descriptor), 'size': descriptor.stat().st_size}}
    for entry in fields.get('Checksums-Sha256', '').splitlines():
        if not entry.strip():
            continue
        parts = entry.split()
        if len(parts) != 3:
            raise ValueError('Malformed source checksum')
        hashed, size, name = parts
        if (not re.fullmatch(r'[a-f0-9]{64}', hashed) or not size.isdigit()
                or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._+~-]*', name) or name in files):
            raise ValueError('Unsafe source archive descriptor')
        path = directory / name
        if path.is_symlink() or not path.is_file() or path.stat().st_size != int(size) or digest(path) != hashed:
            raise ValueError('Source archive checksum or size mismatch: ' + name)
        files[name] = {'sha256': hashed, 'size': int(size)}
    if len(files) < 2:
        raise ValueError('Source descriptor contains no SHA-256 archives')
    return files


def archive_dates(inventories):
    """Return only timestamp selectors for the fixed Ubuntu snapshot origin."""
    dates = set()
    for inventory in inventories:
        # Known Jammy source index for the original cached alpha images.
        stamp = json.loads(Path(inventory).read_bytes()).get('apt_date', '20261129T020000Z')
        if not isinstance(stamp, str) or not re.fullmatch(r'[0-9]{8}T[0-9]{6}Z', stamp):
            raise ValueError('Invalid Ubuntu archive date')
        dates.add(stamp)
    return sorted(dates)


def collect(inventories, output):
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=True)
    manifest = output / 'manifest.json'
    manifest.unlink(missing_ok=True)
    sources = set()
    inputs = []
    for path in map(Path, inventories):
        value = json.loads(path.read_text())
        if value.get('schema') != 1 or value.get('distribution') != 'Ubuntu 22.04' or not value.get('files'):
            raise ValueError('Unsupported shipped Ubuntu source inventory')
        inputs.append({'name': path.name, 'sha256': digest(path)})
        for entry in value['files'].values():
            package, version = entry['source_package'], entry['source_version']
            if (not re.fullmatch(r'[a-z0-9][a-z0-9+.-]+', package)
                    or not re.fullmatch(r'[0-9][A-Za-z0-9.+:~\-]*', version)):
                raise ValueError('Invalid exact Ubuntu source identity')
            sources.add((package, version))
    records = []
    if not sources:
        raise ValueError('No inventoried Ubuntu sources to collect')
    for package, version in sorted(sources):
        name = package + '-' + hashlib.sha256(version.encode()).hexdigest()[:16]
        directory = output / name
        if directory.is_symlink():
            raise ValueError('Source output directory must not be a symlink')
        directory.mkdir(exist_ok=True)
        subprocess.run(['apt-get', '--download-only', '--only-source', 'source', package + '=' + version],
                       cwd=directory, check=True, timeout=600)
        records.append({'source_package': package, 'source_version': version, 'directory': name,
                        'files': verify(directory, package, version)})
    result = {'schema': 1, 'scope': 'exact Ubuntu sources for inventoried shipped files',
              'inputs': inputs, 'sources': records, 'ubuntu_sources_verified': True,
              'manager_source_delivery_complete': False}
    temporary = manifest.with_suffix('.tmp')
    temporary.write_text(json.dumps(result, indent=2) + '\n')
    temporary.replace(manifest)
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--inventory', action='append', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    collect(args.inventory, args.output)
