"""Bounded, plain-text license metadata for authenticated package review.

No license text is fetched by the client. Recipes select texts already present
in their verified payload inputs; publishers sign them with the package record.
This preserves upstream notices and is not a determination of license compliance.
"""
import hashlib
import re
from pathlib import Path, PurePosixPath
import zipfile

from .common import safe_path

MAX_TEXT = 256 * 1024
MAX_TOTAL = 2 * 1024 * 1024
MAX_COUNT = 256


def validate(licenses):
    if not isinstance(licenses, list) or len(licenses) > MAX_COUNT:
        raise ValueError('Invalid package license list')
    total = 0
    for license in licenses:
        if not isinstance(license, dict) or set(license) != {'name', 'text'}:
            raise ValueError('License records require a name and plain text')
        name, text = license['name'], license['text']
        if (not isinstance(name, str) or not name.strip() or len(name.encode('utf-8')) > 1024
                or any(ord(c) < 32 or ord(c) == 127 for c in name)
                or not isinstance(text, str) or not text.strip()
                or any(ord(c) < 32 and c not in '\t\r\n\f' or ord(c) == 127 for c in text)):
            raise ValueError('Invalid package license text or title')
        size = len(text.encode('utf-8'))
        if size > MAX_TEXT:
            raise ValueError('Package license text exceeds limit')
        total += size
    if total > MAX_TOTAL:
        raise ValueError('Combined package license text exceeds limit')


def is_notice(name):
    path = PurePosixPath(name)
    if path.suffix.lower() in ('.class', '.java', '.json', '.js', '.py', '.jar', '.zip'):
        return False
    leaf = path.name.upper()
    named = re.match(r'^(LICENSES?|NOTICES?|COPYING|COPYRIGHT|THIRDPARTYNOTICES|THIRD_PARTY_README|ASSEMBLY_EXCEPTION|ADDITIONAL_LICENSE_INFO)(?:$|[._-])', leaf)
    legal_directory = any(part.lower() in ('legal', 'licenses') for part in path.parts[:-1])
    return bool(named) or legal_directory and path.suffix.lower() in ('', '.txt', '.md', '.html', '.htm', '.rst')


def read_source(root, source):
    """Read only an explicit file/member; never extract a nested archive."""
    root = Path(root).resolve()
    name = str(safe_path(source['path']))
    path = root / name
    if not path.resolve(strict=True).is_relative_to(root):
        raise ValueError('License input escapes its payload')
    if 'member' in source:
        member = str(safe_path(source['member']))
        with zipfile.ZipFile(path) as archive:
            matches = [info for info in archive.infolist() if info.filename == member]
            if len(matches) != 1 or matches[0].is_dir() or matches[0].file_size > MAX_TEXT:
                raise ValueError('Invalid or oversized license archive member')
            with archive.open(matches[0]) as stream:
                data = stream.read(MAX_TEXT + 1)
    else:
        with path.open('rb') as stream:
            data = stream.read(MAX_TEXT + 1)
    if len(data) > MAX_TEXT:
        raise ValueError('License input exceeds limit')
    encoding = source.get('encoding', 'utf-8-sig')
    if encoding not in ('utf-8-sig', 'latin-1'):
        raise ValueError('Unsupported locked license encoding')
    return data.decode(encoding)


def discover(root, names):
    """Enumerate notice paths and archive members for an owned file inventory."""
    result = []
    for name in sorted(names):
        safe_path(name)
        if not (Path(root) / name).resolve(strict=True).is_relative_to(Path(root).resolve()):
            raise ValueError('License discovery input escapes its payload')
        if is_notice(name):
            result.append({'path': name})
        elif name.endswith(('.jar', '.zip', '.whl')):
            with zipfile.ZipFile(Path(root) / name) as archive:
                for member in sorted(archive.namelist()):
                    if not member.endswith('/') and is_notice(member):
                        safe_path(member)
                        result.append({'path': name, 'member': member})
    return result


def collect(root, sources):
    result, seen = [], set()
    for source in sources:
        text = read_source(root, source)
        if not text.strip():
            continue
        digest = hashlib.sha256(text.encode('utf-8')).hexdigest()
        if digest in seen:
            continue
        seen.add(digest)
        title = source['path'] + ((' / ' + source['member']) if 'member' in source else '')
        result.append({'name': title, 'text': text})
    validate(result)
    return result
