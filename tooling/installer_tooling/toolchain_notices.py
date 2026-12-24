"""Preserve and index a pinned Systemcore aggregate notice file.

The upstream aggregate covers the OS, including software absent from the curated
sysroot. It is not a complete notice inventory for the host compiler. This helper
keeps every original byte and deduplicates whitespace-normalized review copies,
and exposes unavailable notices so the toolchain recipe cannot overlook them.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import tempfile

from .common import atomic_json
from .package_licenses import validate

SEPARATOR = '=' * 80
HEADER = re.compile(
    r'([A-Za-z0-9_.+-]+)( \(preinstalled package\))?\n'
    r'(?:VERSION: ([^\n]+)\n)?LICENSE: ([^\n]+)\n(?:SOURCE:  ([^\n]+)\n)?'
    r'(?:LICENSE URL: (https://\S+)\n)?'
)
PREFIX = 'systemcore/share/licenses/systemcore'


def normalize(source, destination, record, *, expected_unavailable):
    """Create immutable payload data and review text from an exact upstream input.

Missing upstream texts must match the recipe's explicit audit list. Reporting
that list does not resolve those notices or grant permission to redistribute.
The result is a notice fragment, not a publishable toolchain package.
"""
    source, destination = Path(source), Path(destination)
    if destination.exists():
        raise ValueError('Notice output must be new')
    if (source.is_symlink() or not source.is_file()
            or type(record.get('size')) is not int or not 0 < record['size'] <= 16 * 1024 * 1024
            or source.stat().st_size != record['size']):
        raise ValueError('Systemcore notices differ from the pinned source')
    with source.open('rb') as stream:
        original = stream.read(16 * 1024 * 1024 + 1)
    if len(original) != record['size'] or hashlib.sha256(original).hexdigest() != record.get('sha256'):
        raise ValueError('Systemcore notices differ from the pinned source')
    text = original.decode('utf-8')
    sections = re.split(r'(?m)^' + SEPARATOR + r'\nPACKAGE: ', text)
    if not sections[0].startswith('LIMELIGHT SYSTEMCORE') or not 1 < len(sections) <= 257:
        raise ValueError('Unrecognized Systemcore aggregate notice format')
    packages, documents, review, unavailable = [], {}, [], []
    names, reviewed = set(), set()
    for section in sections[1:]:
        header, separator, body = section.partition(SEPARATOR + '\n')
        match = HEADER.fullmatch(header)
        if not separator or match is None:
            raise ValueError('Invalid Systemcore notice header')
        name, preinstalled, version, license_name, url, license_url = match.groups()
        if name in names:
            raise ValueError('Duplicate or invalid Systemcore notice package')
        names.add(name)
        package = dict(name=name, version=version, license=license_name, source=url, documents=[])
        if preinstalled:
            package['preinstalled'] = True
        if license_url:
            package['license_url'] = license_url
        body = body.strip()
        if body == '(License file not available)':
            unavailable.append(name)
        else:
            # Upstream file headings contain a filename with no whitespace.
            # License prose can itself contain dashed section/end headings.
            chunks = re.split(r'(?m)^--- (\S+) ---\n', body)
            if chunks[0].strip() or len(chunks) < 3 or len(chunks) % 2 != 1:
                raise ValueError('Unrecognized Systemcore notice body')
            for title, content in zip(chunks[1::2], chunks[2::2]):
                content = content.strip() + '\n'
                item = {'name': 'Systemcore: ' + name + ' / ' + title, 'text': content}
                validate([item])
                checksum = hashlib.sha256(content.encode('utf-8')).hexdigest()
                path = f'{PREFIX}/texts/{checksum}.txt'
                if checksum not in documents:
                    documents[checksum] = content
                # The OS repeats licenses with different line wrapping. Preserve each
                # indexed text and show the first original formatting in the review.
                words = ' '.join(content.split())
                if words not in reviewed:
                    reviewed.add(words)
                    review.append(item)
                package['documents'].append({'name': title, 'path': path})
        packages.append(package)
    if sorted(unavailable) != sorted(expected_unavailable):
        raise ValueError('Unavailable Systemcore notices differ from the reviewed audit list')
    validate(review)  # Keep the existing client text/count/combined-size bounds.
    index = {'schema': 1, 'source': dict(record), 'packages': packages,
             'unavailable': unavailable,
             'scope': 'Upstream OS aggregate; not an inventory of the curated toolchain payload'}
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.toolchain-notices-', dir=destination.parent) as tmp:
        tree = Path(tmp) / 'tree'
        directory = tree / PREFIX
        (directory / 'texts').mkdir(parents=True)
        (directory / 'UPSTREAM-NOTICES.txt').write_bytes(original)
        for checksum, content in documents.items():
            (directory / 'texts' / (checksum + '.txt')).write_bytes(content.encode('utf-8'))
        atomic_json(directory / 'index.json', index)
        tree.rename(destination)
    return {'licenses': review, 'index': index}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--lock', type=Path, default=Path('packaging/toolchains/systemcore-notices.json'))
    parser.add_argument('--source', type=Path, help='Predownloaded, exact notice aggregate')
    parser.add_argument('--cache', type=Path, default=Path('build/upstream-cache'))
    parser.add_argument('--offline', action='store_true')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    definition = json.loads(args.lock.read_text())
    if definition.get('kind') != 'systemcore-toolchain-notices-lock' or definition.get('schema') != 1:
        raise ValueError('Unsupported Systemcore notice lock')
    from .sdk_packages import verified_archive
    source = verified_archive(definition['source'], args.cache, archive=args.source, offline=args.offline)
    normalize(source, args.output, definition['source'], expected_unavailable=definition['expected_unavailable'])
    print(args.output)


if __name__ == '__main__':
    main()
