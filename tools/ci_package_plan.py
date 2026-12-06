"""Select package validation suites using the reviewed workflow path ownership."""

import argparse
import fnmatch
import json
import os
from pathlib import Path
import re
import subprocess


def matches(path, patterns):
    selected = False
    for pattern in patterns:
        excluded = pattern.startswith('!')
        glob = pattern.lstrip('!')
        if fnmatch.fnmatchcase(path, glob) or fnmatch.fnmatchcase(
            path, glob.replace('/**/', '/')
        ):
            selected = not excluded
    return selected


def select(ownership, changed, suite='auto'):
    if suite not in {'auto', 'all', *ownership}:
        raise ValueError('Unknown package validation suite')
    common = {
        '.github/workflows/package-validation.yml',
        '.github/package-checks.json',
        'tools/ci_package_plan.py',
        '.github/workflows/package-macos.yml',
        'tools/ci_package_media.py',
        'tools/ci_release_media.py',
        'tests/test_ci_package_media.py',
        'tests/test_package_crossbuild.py',
    }
    return {
        name: suite in {'all', name}
        or suite == 'auto'
        and any(path in common or matches(path, patterns) for path in changed)
        for name, patterns in ownership.items()
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--suite', default='auto')
    parser.add_argument('--base', default='')
    args = parser.parse_args()
    if args.base and not re.fullmatch(r'[0-9a-f]{40}', args.base):
        parser.error('--base must be a full commit SHA')
    ownership = json.loads(Path('.github/package-checks.json').read_text())
    if args.base and set(args.base) != {'0'}:
        changed = subprocess.check_output(
            ['git', 'diff', '--name-only', '-z', args.base, 'HEAD', '--'], text=True
        ).split('\0')
    else:
        # New branches or explicit calls without a diff must not omit coverage.
        changed = []
        if args.suite == 'auto':
            args.suite = 'all'
    plan = select(ownership, changed, args.suite)
    with open(os.environ['GITHUB_OUTPUT'], 'a') as stream:
        for name, enabled in plan.items():
            print(f'{name}={str(enabled).lower()}', file=stream)


if __name__ == '__main__':
    main()
