"""Select coordinated build jobs; only tag pushes may prepare production jobs."""

import json
import os
from installer_tooling.coordinated_release import RUNNERS, matrix
from installer_tooling.production_release import plan as production_plan


def select(manifest, platform, tag=None):
    if platform not in {'all', *RUNNERS.values()}:
        raise ValueError('Unknown native platform')
    release = matrix('.', manifest, tag=tag)
    selected = [
        row for row in release['build']['include'] if platform in ('all', row['runner'])
    ]
    release['linux'] = any(row['target'] == 'linux-x64' for row in selected)
    release['build']['include'] = [
        row for row in selected if row['target'] != 'linux-x64'
    ]
    release['debugger'] = release['linux'] and release['debugger']
    if tag and platform != 'all':
        raise ValueError('Production requires all native platforms')
    return release


def main():
    manifest = os.environ.get('MANIFEST') or 'packaging/release.json'
    production = (
        os.environ.get('EVENT') == 'push' and os.environ.get('REF_TYPE') == 'tag'
    )
    platform = os.environ.get('PLATFORM') or 'all'
    if os.environ.get('NETWORK_DIAGNOSTIC') == 'true' and platform != 'windows-2025':
        raise ValueError('Network diagnostics require selecting only windows-2025')
    tag = os.environ['REF_NAME'] if production else None
    release = select(manifest, platform, tag)
    deployment = (
        production_plan('.', 'deployment/production-release.json', manifest)
        if production
        else None
    )
    if deployment and deployment['initialize']:
        for item in release['publish']['include']:
            item['initialize'] = True
    outputs = {
        'manifest': manifest,
        'build_matrix': release['build'],
        'publish_matrix': release['publish'],
        'linux': release['linux'],
        'nonlinux': bool(release['build']['include']),
        'debugger': release['debugger'],
        'production': production,
        'production_matrix': deployment['matrix'] if deployment else {'include': []},
        'initialize': deployment['initialize'] if deployment else False,
        'bundle_version': deployment['bundle_version'] if deployment else '',
    }
    with open(os.environ['GITHUB_OUTPUT'], 'a') as stream:
        for name, value in outputs.items():
            print(
                name + '=' + (value if isinstance(value, str) else json.dumps(value)),
                file=stream,
            )


if __name__ == '__main__':
    main()
