"""Populate the manager source cache. Offline assembly checks all pins again."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
from urllib.parse import urlparse

from tools.client_provenance import digest
from tools.ifw_recipe import instructions
from tools.prepare_manager_sources import safe_name

TOOLS = Path(__file__).resolve().parent


# From the signed Jammy updates Sources index. Common-license text can
# differ even between Ubuntu releases with identically named license files.
BASE_FILES = {
    'file': 'base-files_12ubuntu4.7.tar.xz',
    'url': 'https://snapshot.ubuntu.com/ubuntu/20261129T020000Z/pool/main/b/base-files/base-files_12ubuntu4.7.tar.xz',
    'size': 81888,
    'sha256': '000a3d5f46f1e1cc5379a8cb1b6461cff55f150b4847576d4f1f6e4ad628fdce',
}


def inputs(target=None):
    lock = json.loads((TOOLS.parent / 'client/vendor/ifw-notices/source-lock.json').read_bytes())
    recipes = json.loads((TOOLS / 'manager-source-recipes.json').read_bytes())['sources']
    dependencies = json.loads((TOOLS / 'manager-dependencies.json').read_bytes())
    packs = dependencies['runtime_packs']
    if target and target not in packs:
        raise ValueError('Unsupported manager target')
    workers = [lock, lock['platform_sources']['Darwin']]
    if target:
        workers = [workers[1] if target.startswith('macos-') else lock]
    commits = {worker['commit'] for worker in workers}
    yield from (r for r in recipes if r['component'] == 'qt' or r['revision'] in commits)
    yield from dependencies['sources']
    yield from (pack for platform, pack in packs.items() if not target or platform == target)
    native = lock['native_dependencies']['Windows'] if target in (None, 'windows-x64') else []
    for source in (lock['qt'], *workers, *native):
        entry = source['source_archive']
        if not any(r['sha256'] == entry['sha256'] for r in recipes):
            yield dict(entry, file=Path(urlparse(entry['url']).path).name)
    if target in (None, 'linux-x64'):
        for name, sha in dependencies['ubuntu_licenses'].items():
            yield dict(file=name, sha256=sha, format='common-license')


def check(path, entry):
    if (path.is_symlink() or not path.is_file() or
            ('size' in entry and path.stat().st_size != entry['size']) or digest(path) != entry['sha256']):
        raise ValueError('Incorrect source cache input: ' + entry['file'])


def populate(cache, entries, licenses, offline=False):
    cache.mkdir(parents=True, exist_ok=True)
    for entry in entries:
        path = cache / safe_name(entry['file'])
        if offline or path.exists() or path.is_symlink():
            check(path, entry)
            continue
        with tempfile.TemporaryDirectory(dir=cache) as directory:
            tmp = Path(directory) / path.name
            if entry.get('format') == 'common-license':
                if licenses:
                    shutil.copyfile(licenses / path.name, tmp)
                else:
                    populate(cache, [BASE_FILES], None)
                    with tarfile.open(cache / BASE_FILES['file']) as archive:
                        member = 'base-files-12ubuntu4.7/licenses/' + path.name
                        tmp.write_bytes(archive.extractfile(member).read())
            elif entry.get('format') == 'git-coin-tar':
                subprocess.run(['git', 'init', '-q', directory], check=True)
                subprocess.run(['git', '-C', directory, 'fetch', '--depth=1',
                                entry['url'], entry['revision']], check=True)
                tmp.write_bytes(instructions(directory, entry['revision']))
            else:
                subprocess.run(['curl', '--proto', '=https', '-fsSL', '--retry', '3',
                                '-o', tmp, entry['url']], check=True)
            check(tmp, entry)
            tmp.rename(path)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('cache', type=Path)
    parser.add_argument('--target', help='Limit downloads to one manager target')
    parser.add_argument('--common-licenses', type=Path, help='Use a local copy of Jammy license texts')
    parser.add_argument('--offline', action='store_true', help='Check only, never fetch missing inputs')
    args = parser.parse_args()
    populate(args.cache, inputs(args.target), args.common_licenses, args.offline)
