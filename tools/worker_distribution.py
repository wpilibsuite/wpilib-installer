"""Prepare and transfer the private source-built worker between release jobs."""
import argparse
import json
from pathlib import Path
import platform
import re
import shutil

if __package__:
    from .rebuild_ifw import digest, inputs
else:
    from rebuild_ifw import digest, inputs

ROOT = Path(__file__).resolve().parents[1]
PROGRAMS = ('installerbase', 'binarycreator', 'repogen')

# Module .tag files in the reviewed Qt 6.9.3 archive.
MODULE_REVISIONS = {
    "qtbase": "be09b211db70e1b0155d05c18668ad76e7e3df51",
    "qtsvg": "84a5bad7715ac1a05043014a0f81f636117290da",
    "qtdeclarative": "557a7173ae9827db9374d586106320e2592ddf37",
    "qttools": "89031fa54058af5e4d92ee08d31642ca338e9c0c",
    "qttranslations": "59bf5e665fd9629e06564fdd9ceed5c3197c7eca",
    "qt5compat": "17b8b1fa09abc3f3c1fa8b2895d11bdb90c70d2e"
}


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
    if any(not re.fullmatch('[0-9a-f]{64}', value)
           for section in ('binaries', 'sboms') for value in receipt[section].values()):
        raise ValueError('Invalid worker output hash')
    if (receipt['modules'] != MODULE_REVISIONS
            or set(receipt['binaries']) != set(PROGRAMS)
            or set(receipt['sboms']) != {m + '-' + qt['version'] + '.spdx' for m in MODULE_REVISIONS}
            or '-static' not in receipt['configure'] or not receipt['qmake']):
        raise ValueError('Incomplete worker build evidence')


def verify(folder):
    """Verify tools before invoking any of the downloaded executables."""
    folder = Path(folder)
    receipt = json.loads((folder / 'worker-build.json').read_bytes())
    validate(receipt, *inputs(ROOT))
    if platform.system() == 'Linux' and not receipt.get('bzip2_source_version'):
        raise ValueError('Missing static bzip2 source version')
    suffix = '.exe' if platform.system() == 'Windows' else ''
    for name, sha in receipt['binaries'].items():
        if digest(folder / 'bin' / (name + suffix)) != sha:
            raise ValueError('Worker tool differs from build record: ' + name)
    for name, sha in receipt['sboms'].items():
        sbom = folder / 'sbom' / name
        if digest(sbom) != sha or ('DocumentName: ' + Path(name).stem) not in sbom.read_text(encoding='utf-8').splitlines():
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
