"""Bind original IFW notices to the actual installerbase source revision.

This is a partial source/notice inventory, not complete Qt/native attribution or
a corresponding-source distribution. It never downloads during a client build.
"""
import hashlib
import json
from pathlib import Path
import platform
import re
import shutil
import subprocess
import tempfile

REPO = Path(__file__).resolve().parents[1]
NOTICES = REPO / 'client/vendor/ifw-notices'


def collect(ifw, output, *, notices=NOTICES, require_source_build=False):
    # The isolated .NET publish image only copies the already checked assets.
    from installer_tooling.repository import tool

    notices, output = Path(notices), Path(output)
    lock = json.loads((notices / 'source-lock.json').read_text(encoding='utf-8'))
    if lock.get('schema') != 1:
        raise ValueError('Unsupported IFW source notice inventory')
    source = lock.get('platform_sources', {}).get(platform.system(), lock)
    expected_version = source.get('version', lock['version'])
    native_dependencies = lock.get('native_dependencies', {}).get(platform.system(), [])
    receipt = None
    if require_source_build or (Path(ifw) / 'worker-build.json').exists():
        if __package__:
            from .worker_distribution import verify
        else:
            from worker_distribution import verify
        receipt = verify(ifw)
    executable = tool(ifw, 'installerbase')
    result = subprocess.run([executable, '--version'], check=True, capture_output=True,
                            text=True, timeout=30)
    version = result.stdout + result.stderr
    identity = re.search(r'IFW Version: ([\d.]+), built with Qt ([\d.]+)\.', version)
    commit = re.search(r'Installer Framework SHA1: ([a-f0-9]{40})', version)
    if (not identity or not commit or identity[1] != expected_version or commit[1] != source['commit']
            or identity[2] != lock['qt']['version']):
        raise ValueError('IFW worker source differs from the reviewed notice inventory: ' + version.strip()[:1024])
    for dependency in native_dependencies:
        if not re.search(r'(?<!\S)' + re.escape(dependency['reported_identity']) + r'(?!\S)', version):
            raise ValueError('IFW native dependency differs from the reviewed source notices: ' + dependency['name'])
    executable_hash = hashlib.sha256()
    with executable.open('rb') as stream:
        while chunk := stream.read(1024 * 1024):
            executable_hash.update(chunk)
    files = {}
    notices_to_copy = [*lock['notices'], *(entry for dependency in native_dependencies for entry in dependency['notices'])]
    for entry in notices_to_copy:
        name = entry['path']
        if not re.fullmatch(r'[A-Za-z0-9_.-]+\.txt', name) or name in files:
            raise ValueError('Invalid IFW source notice path')
        path = notices / name
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 1024 * 1024:
            raise ValueError('Invalid IFW source notice file')
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != entry['sha256']:
            raise ValueError('IFW source notice hash mismatch: ' + name)
        files[name] = data
    if not files:
        raise ValueError('IFW source notice inventory is empty')
    inventory = {
        'schema': 1, 'version': expected_version, 'commit': source['commit'],
        'source_archive': source['source_archive'], 'notices': notices_to_copy,
        'native_dependencies': native_dependencies,
        'complete': False, 'reported_qt_version': identity[2], 'qt': lock['qt'],
        'installerbase_sha256': executable_hash.hexdigest(),
        'installerbase_version_output': version.strip(),
        'excluded': ['Complete Qt and native dependency attribution',
                     'Corresponding source and relinking materials'],
    }
    if receipt:
        if receipt['binaries']['installerbase'] != inventory['installerbase_sha256']:
            raise ValueError('Unexpected installerbase in source build')
        inventory['source_build'] = receipt
        for name in receipt['sboms']:
            files[name] = (Path(ifw) / 'sbom' / name).read_bytes()
    # Validate every source before replacing a previous generated notice tree.
    if output.is_symlink():
        raise ValueError('IFW notice destination must not be a symlink')
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.ifw-notices-', dir=output.parent) as temporary:
        staged = Path(temporary) / 'notices'; staged.mkdir()
        for name, data in files.items():
            (staged / name).write_bytes(data)
        (staged / 'inventory.json').write_text(json.dumps(inventory, indent=2) + '\n', encoding='utf-8')
        if output.exists():
            shutil.rmtree(output)
        staged.replace(output)
    return inventory
