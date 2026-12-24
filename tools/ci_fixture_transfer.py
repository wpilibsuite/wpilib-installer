"""Transfer disposable CI fixtures through age-encrypted, run-scoped artifacts.

Receiver identities remain on their runners. Only public recipients and ciphertext
leave the runners; these keys never authorize production artifacts. age supplies
the encryption format and authentication, rather than a custom crypto protocol.
"""

import argparse
import io
import json
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile
import time

# Main also schedules full-catalog and package jobs on the shared Mac runners.
# The other end of a transfer can spend over 25 minutes in the queue.
TRANSFER_TIMEOUT = 35 * 60

MEMBERS = (
    'demo', 'baseline', 'candidate', 'sidecars', 'tls', 'assets', 'download',
    'online-source.json', 'online-registry.json', 'online-fixture.json',
    'crypto', 'crypto-probe',
)


def context():
    return {name: os.environ[name] for name in (
        'GITHUB_REPOSITORY', 'GITHUB_RUN_ID', 'GITHUB_RUN_ATTEMPT', 'GITHUB_SHA',
    )}


def artifact_name(target, kind):
    return f'mac-{target}-{kind}-{os.environ["GITHUB_RUN_ATTEMPT"]}'


def wait_artifact(name, output, *, timeout=TRANSFER_TIMEOUT):
    """Read only an exact artifact from this run; bound producer/consumer waits."""
    started = time.monotonic()
    repo, run = os.environ['GITHUB_REPOSITORY'], os.environ['GITHUB_RUN_ID']
    output = Path(output)
    if output.exists():
        raise ValueError('Artifact destination must be new')
    output.parent.mkdir(parents=True, exist_ok=True)
    while time.monotonic() - started < timeout:
        try:
            result = subprocess.run([
                'gh', 'api', f'repos/{repo}/actions/runs/{run}/artifacts?name={name}',
            ], capture_output=True, text=True, timeout=45)
            if result.returncode == 0:
                artifacts = json.loads(result.stdout)['artifacts']
                matching = [a for a in artifacts if a['name'] == name and not a['expired']]
                if len(matching) > 1:
                    raise ValueError('Ambiguous current-run fixture artifact')
                if matching:
                    # A failed download must not leave partial inputs for a retry.
                    with tempfile.TemporaryDirectory(dir=output.parent) as temporary:
                        staging = Path(temporary) / 'artifact'
                        downloaded = subprocess.run([
                            'gh', 'run', 'download', run, '--repo', repo, '--name', name,
                            '--dir', str(staging),
                        ], capture_output=True, timeout=120)
                        if downloaded.returncode == 0:
                            staging.rename(output)
                            return
        except subprocess.TimeoutExpired:
            pass  # Transient GitHub/API stalls still consume the bounded wait.
        time.sleep(10)
    raise TimeoutError('Timed out waiting for current-run artifact: ' + name)


def receiver(directory):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=False)
    identity = directory / 'identity.txt'
    subprocess.run(['age-keygen', '-o', str(identity)], check=True)
    identity.chmod(0o600)
    public = subprocess.check_output(['age-keygen', '-y', str(identity)], text=True)
    (directory / 'recipient.txt').write_text(public)


PUBLIC_MEMBERS = (
    'baseline', 'candidate', 'assets', 'download', 'crypto-probe',
    'crypto/fixture.json', 'crypto/origin', 'sidecars/baseline',
    'demo/store', 'demo/long-history/origin', 'online-fixture.json',
    'online-source.json', 'online-registry.json',
    'sidecars/rejections', 'sidecars/candidate', 'sidecars/store', 'sidecars/config.json',
)


def pack(fixture, target, binding, *, public=False):
    fixture = Path(fixture).resolve()
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode='w:gz', compresslevel=1) as archive:
        record = json.dumps({'schema': 1, 'target': target, 'context': binding,
                             'original': str(fixture)}).encode()
        info = tarfile.TarInfo('transfer.json')
        info.size = len(record)
        archive.addfile(info, io.BytesIO(record))
        for name in PUBLIC_MEMBERS if public else MEMBERS:
            path = fixture / name
            if path.exists():
                if public and name == 'online-fixture.json':
                    config = json.loads(path.read_text())
                    config.pop('keys', None)
                    data = json.dumps(config).encode()
                    info = tarfile.TarInfo(name)
                    info.size = len(data)
                    archive.addfile(info, io.BytesIO(data))
                    continue
                if public:
                    for item in path.rglob('*') if path.is_dir() else [path]:
                        if item.is_file() and item.suffix in ('.json', '.pem', '.key'):
                            if b'PRIVATE KEY' in item.read_bytes():
                                raise ValueError('Private key in public fixture selection')
                archive.add(path, arcname=name)
    return buffer.getvalue()


def unpack(data, output, target, binding):
    output = Path(output).resolve()
    if output.exists():
        raise ValueError('Fixture destination must be new')
    with tarfile.open(fileobj=io.BytesIO(data), mode='r:gz') as archive:
        record = json.load(archive.extractfile('transfer.json'))
        if record['schema'] != 1 or record['target'] != target or record['context'] != binding:
            raise ValueError('Fixture run, attempt, source or target mismatch')
        # Refuse escapes, devices and links outside the fixture. Keep executable
        # modes and in-tree fixture symlinks; no filesystem writes before binding.
        for member in archive.getmembers():
            tarfile.data_filter(member, str(output))
        output.mkdir(mode=0o700, parents=True)
        archive.extractall(output, filter='data')
    original = record['original']

    def relocate(value):
        if isinstance(value, str):
            return value.replace(original, str(output))
        if isinstance(value, list):
            return [relocate(item) for item in value]
        if isinstance(value, dict):
            return {key: relocate(item) for key, item in value.items()}
        return value

    # Only unsigned harness configuration is relocated. Signed metadata and
    # manager binaries remain byte-for-byte identical to the ARM build inputs.
    for name in ('online-fixture.json', 'sidecars/config.json'):
        path = output / name
        if path.is_file():
            path.write_text(json.dumps(relocate(json.loads(path.read_text())), indent=2) + '\n')
    path = output / 'crypto/fixture.json'
    if path.exists():
        fixture = json.loads(path.read_text())
        for name in ('origin', 'state'):
            fixture[name] = relocate(fixture[name])
        fixture['trust']['url'] = relocate(fixture['trust']['url'])
        path.write_text(json.dumps(fixture, indent=2) + '\n')


def seal(fixture, output, target, recipients):
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    command = ['age', '--encrypt', '-o', str(output)]
    for path in recipients:
        command += ['-R', str(path)]
    subprocess.run(command, input=pack(fixture, target, context()), check=True)


def receive(archive, identity, output, target):
    result = subprocess.run(['age', '--decrypt', '-i', str(identity), str(archive)],
                            capture_output=True, check=True)
    unpack(result.stdout, output, target, context())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    p = sub.add_parser('receiver')
    p.add_argument('--directory', type=Path, required=True)
    p = sub.add_parser('wait')
    p.add_argument('--target', required=True)
    p.add_argument('--kind', required=True)
    p.add_argument('--output', type=Path, required=True)
    p = sub.add_parser('public-pack')
    p.add_argument('--fixture', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--target', required=True)
    p = sub.add_parser('public-receive')
    p.add_argument('--archive', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--target', required=True)
    p = sub.add_parser('seal')
    p.add_argument('--fixture', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--target', required=True)
    p.add_argument('--recipient', type=Path, action='append', required=True)
    p = sub.add_parser('receive')
    p.add_argument('--archive', type=Path, required=True)
    p.add_argument('--identity', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--target', required=True)
    args = parser.parse_args()
    if args.command == 'receiver':
        receiver(args.directory)
    elif args.command == 'wait':
        wait_artifact(artifact_name(args.target, args.kind), args.output)
    elif args.command == 'public-pack':
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_bytes(pack(args.fixture, args.target, context(), public=True))
    elif args.command == 'public-receive':
        unpack(args.archive.read_bytes(), args.output, args.target, context())
        from network_fixture import prepare_tls
        configs = [args.output / name for name in ('online-fixture.json', 'sidecars/config.json')]
        tls = None
        for config_path in configs:
            config = json.loads(config_path.read_text())
            if config.get('tls'):
                tls = tls or prepare_tls(args.output / 'tls')
                config['tls'] = tls
                config_path.write_text(json.dumps(config) + '\n')
    elif args.command == 'seal':
        seal(args.fixture, args.output, args.target, args.recipient)
    else:
        receive(args.archive, args.identity, args.output, args.target)


if __name__ == '__main__':
    main()
