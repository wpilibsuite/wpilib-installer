"""Export the IFW build instructions excluded by git archive export-ignore."""
import argparse
import hashlib
import io
import json
from pathlib import Path
import subprocess
import tarfile


def instructions(repo, revision):
    def git(*args):
        return subprocess.check_output(['git', '-C', str(repo), *args])

    if git('rev-parse', '--verify', revision + '^{commit}').decode().strip() != revision:
        raise ValueError('Expected a complete IFW commit identifier')
    paths = git('ls-tree', '-r', '--name-only', '-z', revision, 'coin').decode().split('\0')
    if 'coin/module_config.yaml' not in paths:
        raise ValueError('Missing IFW build instructions')
    result = io.BytesIO()
    with tarfile.open(fileobj=result, mode='w', format=tarfile.USTAR_FORMAT) as archive:
        for name in sorted(filter(None, paths)):
            data = git('show', revision + ':' + name)
            entry = tarfile.TarInfo(name)
            entry.size = len(data)
            archive.addfile(entry, io.BytesIO(data))
    return result.getvalue()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('repo', type=Path)
    parser.add_argument('cache', type=Path)
    args = parser.parse_args()
    records = json.loads(Path(__file__).with_name('manager-source-recipes.json').read_bytes())
    for record in records['sources']:
        if record.get('format') == 'git-coin-tar':
            content = instructions(args.repo, record['revision'])
            if hashlib.sha256(content).hexdigest() != record['sha256']:
                raise ValueError('IFW build instruction hash mismatch')
            (args.cache / record['file']).write_bytes(content)
