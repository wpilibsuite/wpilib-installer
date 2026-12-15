"""Bind shipped Ubuntu files to their installed binary and source package versions.

This inventory is input to corresponding-source collection, not a claim that
source archives or relinking materials have already been delivered.
"""
import hashlib
from pathlib import Path
import subprocess


def query(*arguments):
    return subprocess.check_output(['dpkg-query', *arguments], text=True, stderr=subprocess.PIPE).strip()


def owner(path):
    path = Path(path).resolve(strict=True)
    # dpkg retains pre-/usr-merge names for some packages even when the host
    # resolves /lib to /usr/lib. Match an exact recorded pathname, never a glob.
    candidates = [path]
    if str(path).startswith('/usr/lib/'):
        candidates.append(Path(str(path)[4:]))
    for candidate in candidates:
        try:
            records = query('--search', str(candidate)).splitlines()
        except subprocess.CalledProcessError:
            continue
        packages = {line.rsplit(': ', 1)[0] for line in records
                    if ': ' in line and line.rsplit(': ', 1)[1] == str(candidate)}
        if len(packages) != 1:
            raise ValueError('Ambiguous Ubuntu package ownership: ' + str(candidate))
        identity = packages.pop()
        fields = query('--show', '--showformat=${binary:Package}\t${Version}\t${source:Package}\t${source:Version}\t${Architecture}', identity).split('\t')
        if len(fields) != 5 or not all(fields) or fields[0] != identity:
            raise ValueError('Incomplete Ubuntu source identity: ' + identity)
        return dict(zip(('binary_package', 'binary_version', 'source_package', 'source_version', 'architecture'), fields))
    raise ValueError('Shipped file is not owned by an installed Ubuntu package: ' + str(path))


def inventory(files):
    entries = {}
    for name, source in sorted(files.items()):
        if name.startswith('/') or '\\' in name or any(p in ('', '.', '..') for p in name.split('/')):
            raise ValueError('Unsafe shipped runtime path')
        source = Path(source).resolve(strict=True)
        identity = owner(source)
        digest = hashlib.sha256()
        with source.open('rb') as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b''):
                digest.update(chunk)
        hashed = digest.hexdigest()
        entries[name] = {**identity, 'sha256': hashed, 'size': source.stat().st_size}
    if not entries:
        raise ValueError('Empty shipped Ubuntu runtime inventory')
    # The two Docker layers can be cached on different dates. This is a
    # lookup hint only. APT still authenticates the archive and exact version.
    date = Path('/etc/wpilib-apt-date')
    return {'schema': 1, 'distribution': 'Ubuntu 22.04', 'files': entries,
            **({'apt_date': date.read_text().strip()} if date.exists() else {}),
            'source_delivery_complete': False,
            'remaining': ['Collect exact source archives and packaging patches',
                          'Include rebuild/relinking instructions and source delivery artifacts']}
