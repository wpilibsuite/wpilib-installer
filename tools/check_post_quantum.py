"""Generate disposable Python signatures and check the actual .NET verifier.

Pass --app for the NativeAOT CryptoTests executable, or --managed for Tests.dll.
This tests the trust protocol without rebuilding Qt, SDK or editor packages.
"""

import argparse
import base64
import copy
import json
from pathlib import Path
import subprocess

from cryptography.hazmat.primitives.serialization import load_pem_private_key
from tuf.api.metadata import Metadata

from installer_tooling.common import atomic_json, canonical, keygen, sign
from installer_tooling.root_signing import load_private
from installer_tooling.tuf_repository import (
    DirectoryStore,
    ROLES,
    create_root,
    publish_catalog,
    signer,
)


def prepare(work):
    work = Path(work).resolve()
    work.mkdir(parents=True, exist_ok=False)
    keys = {role: [work / 'keys' / (role + '.pem')] for role in ROLES}
    keys['root'] = [work / 'keys' / f'root-{i}.pem' for i in range(2)]
    for role, paths in keys.items():
        for path in paths:
            keygen(path, root=role == 'root')
    root = create_root(keys, root_threshold=2)
    new_path = work / 'keys/new-root.pem'
    keygen(new_path, root=True)
    replacement = {
        **keys,
        'root': [new_path, keys['root'][1]],
        'old_root': [keys['root'][0]],
    }
    rotated = create_root(replacement, previous=root, version=2, root_threshold=2)
    store = DirectoryStore(work / 'origin')
    store.publish_immutable(
        {
            'tuf/metadata/1.root.json': canonical(root),
            'tuf/metadata/2.root.json': canonical(rotated),
        }
    )
    trust = {
        'repository_id': 'post-quantum',
        'url': (work / 'origin/tuf').as_uri(),
        'root': root,
    }
    publish_catalog(
        store, trust, keys, {'revision': 1, 'name': 'Robôt 🤖'}, initialize=True
    )

    cases = []

    def tuf_case(name, envelope, authority=root, role='root', valid=False):
        cases.append(
            {
                'name': name,
                'kind': 'tuf',
                'envelope': copy.deepcopy(envelope),
                'root': authority,
                'role': role,
                'valid': valid,
            }
        )

    tuf_case('SLH root threshold', root, valid=True)
    tuf_case('rotation old threshold', rotated, valid=True)
    tuf_case('rotation new threshold', rotated, rotated, valid=True)
    bad = copy.deepcopy(root)
    bad['signatures'] = bad['signatures'][:1]
    tuf_case('missing threshold signature', bad)
    bad['signatures'] *= 2
    tuf_case('duplicate signature cannot meet threshold', bad)
    bad = copy.deepcopy(root)
    bad['signed']['version'] += 1
    tuf_case('tampered root', bad)
    bad = copy.deepcopy(root)
    bad['signatures'][0]['sig'] = bad['signatures'][0]['sig'][:-2]
    tuf_case('truncated SLH signature', bad)
    for field, value in [('scheme', 'slh-dsa-sha2-256s'), ('keytype', 'ed25519')]:
        authority = copy.deepcopy(root)
        for key in authority['signed']['keys'].values():
            if key['keytype'] == 'slh-dsa':
                key[field] = value
        tuf_case('wrong root ' + field, root, authority)
    bad = copy.deepcopy(root)
    data = Metadata.from_dict(copy.deepcopy(root)).signed_bytes
    first = signer(keys['root'][0]).public_key.keyid
    for signature in bad['signatures']:
        if signature['keyid'] == first:
            signature['sig'] = load_private(keys['root'][0]).sign_pure(data).hex()
    tuf_case('wrong SLH context', bad)
    timestamp = json.loads((work / 'origin/tuf/metadata/timestamp.json').read_bytes())
    tuf_case('ML-DSA-87 timestamp', timestamp, rotated, 'timestamp', True)
    bad = copy.deepcopy(timestamp)
    raw_key = load_pem_private_key(keys['timestamp'][0].read_bytes(), None)
    bad['signatures'][0]['sig'] = raw_key.sign(
        Metadata.from_dict(copy.deepcopy(timestamp)).signed_bytes
    ).hex()
    tuf_case('ML-DSA without TAP 21 framing', bad, rotated, 'timestamp')

    archive_key = work / 'keys/archive.pem'
    public = keygen(archive_key)
    envelope = sign({'message': 'Robôt 🤖', 'revision': 1}, archive_key)
    cases.append(
        {
            'name': 'ML-DSA archive',
            'kind': 'archive',
            'envelope': envelope,
            'key': public,
            'valid': True,
        }
    )
    bad = copy.deepcopy(envelope)
    bad['signed']['revision'] = 2
    cases.append(
        {
            'name': 'tampered archive',
            'kind': 'archive',
            'envelope': bad,
            'key': public,
            'valid': False,
        }
    )
    bad = copy.deepcopy(envelope)
    private = load_pem_private_key(archive_key.read_bytes(), None)
    bad['signature'] = base64.b64encode(private.sign(canonical(bad['signed']))).decode()
    cases.append(
        {
            'name': 'wrong archive context',
            'kind': 'archive',
            'envelope': bad,
            'key': public,
            'valid': False,
        }
    )
    cases.append(
        {
            'name': 'old Ed25519 key rejected',
            'kind': 'archive',
            'envelope': envelope,
            'key': base64.b64encode(bytes(32)).decode(),
            'valid': False,
        }
    )
    fixture = work / 'fixture.json'
    atomic_json(
        fixture,
        {
            'cases': cases,
            'trust': trust,
            'origin': str(work / 'origin/tuf'),
            'state': str(work / 'client-state'),
        },
    )
    return fixture


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--work', type=Path, required=True)
    runner = parser.add_mutually_exclusive_group(required=True)
    runner.add_argument('--app', type=Path)
    runner.add_argument('--managed', type=Path)
    runner.add_argument('--prepare-only', action='store_true')
    args = parser.parse_args()
    fixture = prepare(args.work)
    if args.prepare_only:
        return
    command = (
        [str(args.app.resolve())]
        if args.app
        else ['dotnet', str(args.managed.resolve()), '--post-quantum-tests']
    )
    subprocess.run([*command, str(fixture)], check=True)


if __name__ == '__main__':
    main()
