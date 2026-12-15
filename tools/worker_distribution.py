"""Prepare and transfer the private source-built worker between release jobs."""
import argparse
import json
from pathlib import Path
import platform
import shutil

if __package__:
    from .rebuild_ifw import MODULES, digest, inputs
else:
    from rebuild_ifw import MODULES, digest, inputs

ROOT = Path(__file__).resolve().parents[1]
PROGRAMS = ('installerbase', 'binarycreator', 'repogen')


def fetch(work):
    from tools.fetch_manager_sources import inputs as sources, populate
    from tools.rebuild_ifw import prepare

    worker, qt, native = inputs(ROOT)
    required = {r['source_archive']['sha256'] for r in [worker, qt, *native]}
    cache = work.parent / 'worker-source-cache'
    populate(cache, [r for r in sources() if r['sha256'] in required], None)
    prepare(ROOT, cache, work)


def validate(receipt, worker, qt, native):
    """Check source and output identities separately from IFW's version banner."""
    expected = [r['source_archive']['sha256'] for r in [worker, qt, *native]]
    if (receipt['ifw'] != worker['commit'] or receipt['qt'] != qt['version']
            or sorted(receipt['archives'].values()) != sorted(expected)):
        raise ValueError('Worker build differs from pinned sources')
    if (set(receipt['modules']) != set(MODULES)
            or set(receipt['binaries']) != set(PROGRAMS)
            or set(receipt['sboms']) != {m + '-' + qt['version'] + '.spdx' for m in MODULES}
            or '-static' not in receipt['configure'] or not receipt['qmake']):
        raise ValueError('Incomplete worker build evidence')


def verify(folder):
    """Verify tools before invoking any of the downloaded executables."""
    folder = Path(folder)
    receipt = json.loads((folder / 'worker-build.json').read_bytes())
    validate(receipt, *inputs(ROOT))
    suffix = '.exe' if platform.system() == 'Windows' else ''
    for name, sha in receipt['binaries'].items():
        if digest(folder / 'bin' / (name + suffix)) != sha:
            raise ValueError('Worker tool differs from build record: ' + name)
    for name, sha in receipt['sboms'].items():
        if digest(folder / 'sbom' / name) != sha:
            raise ValueError('Qt SBOM differs from build record: ' + name)
    return receipt


def stage(work, output):
    receipt = json.loads((work / 'worker-build.json').read_bytes())
    receipt['sboms'] = {p.name: digest(p) for p in (work / 'qt/sbom').glob('*.spdx')}
    if platform.system() == 'Linux':
        receipt['bzip2_source_version'] = (work / 'bzip2-version').read_text().strip()
    validate(receipt, *inputs(ROOT))
    suffix = '.exe' if platform.system() == 'Windows' else ''
    (output / 'bin').mkdir(parents=True)
    (output / 'sbom').mkdir()
    for name in PROGRAMS:
        shutil.copy2(work / 'ifw/bin' / (name + suffix), output / 'bin')
    for name in receipt['sboms']:
        shutil.copy2(work / 'qt/sbom' / name, output / 'sbom')
    (output / 'worker-build.json').write_text(json.dumps(receipt, indent=2) + '\n')
    verify(output)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['fetch', 'stage'])
    parser.add_argument('work', type=Path)
    parser.add_argument('--output', type=Path, default=Path('worker'))
    args = parser.parse_args()
    if args.action == 'fetch':
        fetch(args.work)
    else:
        stage(args.work, args.output)
