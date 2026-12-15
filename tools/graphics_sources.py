"""Cross-check native build recipes without evaluating upstream DEPS code."""
import re
import tarfile

from installer_tooling.common import safe_path


def included(entry, target):
    # All restores reference the ANGLE NuGet package. Only Windows ships
    # the DLL, so only its kit needs the additional native build trees.
    return target in (None, 'windows-x64') or not entry['component'].startswith('angle/')


def check_deps(component, text, expected):
    if component == 'mono/skia':
        # Only the active, literal third_party/externals pins in this release.
        pairs = re.findall(r'^  "(third_party/externals/[^"]+)" +: "[^"\n]+@([a-f0-9]{40})"', text, re.M)
        if len(pairs) != len(expected) or dict(pairs) != expected:
            raise ValueError('Skia external source revisions differ from DEPS')
    elif component == 'AvaloniaUI/angle':
        # ANGLE uses conditional dictionaries. Check only the selected paths.
        for path, revision in expected.items():
            pattern = (r"^  '" + re.escape(path) + r"': \{\s+'url': [^\n]+@([a-f0-9]{40})',")
            if re.findall(pattern, text, re.M) != [revision]:
                raise ValueError('ANGLE source differs from DEPS: ' + path)
    else:
        raise ValueError('Unexpected external source mapping')


def notices(entry):
    for name, sha in entry.get('notices', {}).items():
        path = 'notices/graphics/' + entry['component'] + '/' + name
        safe_path(path)
        yield name, path, sha


def add_graphics(bundle, cache, entry, records):
    if not entry.get('notices'):
        return
    expected = entry.get('dependencies')
    with tarfile.open(cache / entry['file']) as source:
        if expected:
            root = entry['file'].removesuffix('.tar.gz')
            text = source.extractfile(root + '/DEPS').read().decode()
            check_deps(entry['component'], text, expected)
            for revision in expected.values():
                if not records.get(revision, {}).get('notices'):
                    raise ValueError('Missing graphics dependency or notice: ' + revision)
        for name, path, sha in notices(entry):
            member = source.getmember(name)
            if not member.isfile():
                raise ValueError('Expected a regular graphics notice')
            bundle.add(path, source.extractfile(member), sha)
