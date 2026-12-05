"""Public malformed bundles for native external-archive rejection checks."""

import hashlib
import json
from pathlib import Path
import zipfile

from installer_tooling.common import canonical, sign


def prepare_rejections(fixture, output):
    """Sign malformed bundles once; native rejection checks need only public bytes."""
    fixture, output = Path(fixture), Path(output)
    output.mkdir(parents=True)
    baseline, = (fixture / "baseline").glob("*.zip")
    config = json.loads((fixture / "config.json").read_text())
    upstream = fixture / "store" / config["target"] / "upstream"
    with zipfile.ZipFile(baseline) as archive:
        original = {name: archive.read(name) for name in archive.namelist()}
    manifest_name = next(name for name in original if name.endswith('/bundle-manifest.json'))
    release_name = next(name for name in original if name.endswith('/repos/editor/release.json'))
    for mutation in ('download-list', 'unapproved-origin', 'embedded-archive'):
        contents = dict(original)
        manifest = json.loads(contents[manifest_name])['signed']
        release = json.loads(contents[release_name])['signed']
        external = next(iter(release['external_files']))
        if mutation == 'download-list':
            manifest['external_downloads'][0]['sha256'] = '0' * 64
        elif mutation == 'unapproved-origin':
            release['external_files'][external]['url'] = 'https://unapproved.invalid/editor.zip'
            envelope = sign(release, fixture / 'keys/editor.pem')
            contents[release_name] = canonical(envelope)
            manifest['repositories']['editor']['sha256'] = hashlib.sha256(canonical(envelope)).hexdigest()
            manifest['external_downloads'][0]['url'] = release['external_files'][external]['url']
        else:
            contents[release_name.rsplit('/', 1)[0] + '/' + external] = (upstream / 'editor-1.zip').read_bytes()
        contents[manifest_name] = canonical(sign(manifest, fixture.parent / 'demo/keys/bundle.pem'))
        bad_bundle = output / ('bad-' + mutation + '.zip')
        with zipfile.ZipFile(bad_bundle, 'w') as archive:
            for name, content in contents.items():
                archive.writestr(name, content)

