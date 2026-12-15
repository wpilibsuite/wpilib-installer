"""Link graphics library attributions to exact NuGet archive members.

This is source attribution only. Full delivered hashes remain in the manager
BOM and the normal macOS signing checks are independently required.
"""
import argparse
import hashlib
import json
from pathlib import Path
import struct
import zipfile

from tools.collect_nuget_notices import safe_path

PACKAGES = {
    'linux-x64': ('Linux', '.so'),
    'win-x64': ('Win32', '.dll'),
    'osx': ('macOS', '.dylib'),
}


def slice_digest(data):
    """Hash every byte before the signature except the three signing-dependent sizes."""
    magic, cpu, subtype, kind, count, length = struct.unpack_from('<6I', data)
    if magic != 0xfeedfacf or kind != 6 or count > 1024 or 32 + length > len(data):
        raise ValueError('Invalid Mach-O library')
    pos = 32
    linkedit = signature = None
    for _ in range(count):
        command, size = struct.unpack_from('<II', data, pos)
        if size < 8 or pos + size > 32 + length:
            raise ValueError('Invalid Mach-O load command')
        if command == 0x19 and data[pos + 8:pos + 24].rstrip(b'\0') == b'__LINKEDIT':
            if linkedit is not None or size < 72:
                raise ValueError('Invalid link-edit segment')
            linkedit = pos
        if command == 0x1d:
            if signature is not None or size != 16:
                raise ValueError('Invalid code signature command')
            signature = pos
        pos += size
    if pos != 32 + length or linkedit is None or signature is None:
        raise ValueError('Incomplete Mach-O library')
    start, size = struct.unpack_from('<II', data, signature + 8)
    offset, length = struct.unpack_from('<QQ', data, linkedit + 40)
    if not pos <= offset <= start or start + size != len(data) or offset + length != len(data):
        raise ValueError('Inconsistent Mach-O signature extent')
    prefix = bytearray(data[:start])
    for field, width in ((linkedit + 32, 8), (linkedit + 48, 8), (signature + 12, 4)):
        prefix[field:field + width] = bytes(width)
    return cpu, subtype, hashlib.sha256(prefix).hexdigest()


def asset_identity(data, rid):
    if rid != 'osx':
        return {'sha256': hashlib.sha256(data).hexdigest()}
    # codesign replaces each slice's signature. Its size also changes where
    # the next slice starts. Compare the actual contents of both slices.
    if data[:8] != struct.pack('>II', 0xcafebabe, 2):
        raise ValueError('Expected universal macOS library')
    result = {}
    for i in range(2):
        cpu, subtype, offset, size, _ = struct.unpack_from('>5I', data, 8 + 20 * i)
        if offset < 48 or offset + size > len(data):
            raise ValueError('Truncated universal library')
        actual, kind, sha = slice_digest(data[offset:offset + size])
        if (cpu, subtype) != (actual, kind):
            raise ValueError('Incorrect Mach-O slice')
        result[cpu] = sha
    if set(result) != {0x1000007, 0x100000c}:
        raise ValueError('Missing macOS architecture')
    return {'x86_64_presign_sha256': result[0x1000007], 'arm64_presign_sha256': result[0x100000c]}


def collect(cache, packages):
    """Generate reviewed input pins from the package inventory of a real build."""
    result = {}
    records = {p['id']: p for p in packages}
    for rid, (name, extension) in PACKAGES.items():
        libraries = {'lib' + lib + extension: lib + '.NativeAssets.' + name for lib in ('SkiaSharp', 'HarfBuzzSharp')}
        if rid == 'win-x64':
            libraries['av_libglesv2.dll'] = 'Avalonia.Angle.Windows.Natives'
        for file, package in libraries.items():
            record = records[package]
            folder = cache / safe_path(record['path'])
            path, = folder.glob('*.nupkg')
            member = 'runtimes/' + rid + '/native/' + file
            with path.open('rb') as stream:
                if hashlib.file_digest(stream, 'sha512').hexdigest() != record['archive_sha512']:
                    raise ValueError('Archive does not match manager inventory: ' + package)
                stream.seek(0)
                with zipfile.ZipFile(stream) as z:
                    if z.namelist().count(member) != 1:
                        raise ValueError('Expected one native member: ' + member)
                    data = z.read(member)
            result[package] = {'member': member, 'archive_sha512': record['archive_sha512'],
                               'original_sha256': hashlib.sha256(data).hexdigest(),
                               'identity': asset_identity(data, rid)}
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('cache', type=Path)
    parser.add_argument('inventory', type=Path)
    args = parser.parse_args()
    print(json.dumps(collect(args.cache, json.loads(args.inventory.read_bytes())['packages']), indent=2))
