"""Build the selected NativeAOT C#/Avalonia application with a private Qt engine.
Python, .NET SDK, Docker (Linux) and IFW are build dependencies only.
"""

import argparse
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

if __package__:
    from .bootstrap_avalonia import build_environment, build_properties
    from .collect_nuget_notices import collect as collect_nuget_notices
    from .collect_ifw_notices import collect as collect_ifw_notices
    from .collect_qt_notices import collect as collect_qt_notices
    from .debian_runtime_sources import inventory as source_inventory
    from .manager_source_archive import capture as capture_source
else:
    from bootstrap_avalonia import build_environment, build_properties
    from collect_nuget_notices import collect as collect_nuget_notices
    from collect_ifw_notices import collect as collect_ifw_notices
    from collect_qt_notices import collect as collect_qt_notices
    from debian_runtime_sources import inventory as source_inventory
    from manager_source_archive import capture as capture_source

REPO = Path(__file__).resolve().parents[1]


def public_notices():
    # Keep the existing public ZIP layout accepted by installed updaters.
    vendor = REPO / 'client/vendor'
    sections = [
        REPO / 'tools/manager-source-notice.txt',
        REPO / 'LICENSE.md',
        vendor / 'ifw-notices/06-LICENSE.GPL3-EXCEPT.txt',
        vendor / 'ifw-notices/08-LICENSE.LGPL.txt',
        vendor / 'qt-notices/qtbase/LICENSES/LGPL-3.0-only.txt',
    ]
    return b'\n\n'.join(path.read_bytes() for path in sections)


def zip_tree(source, destination):
    with zipfile.ZipFile(
        destination, 'w', zipfile.ZIP_DEFLATED, compresslevel=6
    ) as archive:
        for path in sorted(source.rglob('*')):
            if (
                path.is_file()
                and path.suffix not in ('.pdb', '.dbg')
                and '.dSYM' not in str(path)
            ):
                archive.write(path, path.relative_to(source))


def build_image(dockerfile, tag):
    if os.environ.get('WPILIB_CLIENT_IMAGES_READY') == '1':
        # CI has just built these exact Dockerfiles with a persistent BuildKit cache.
        subprocess.run(
            ['docker', 'image', 'inspect', tag], check=True, stdout=subprocess.DEVNULL
        )
    else:
        subprocess.run(
            ['docker', 'build', '-f', str(REPO / dockerfile), '-t', tag, str(REPO)],
            check=True,
        )


def build_target(target=None):
    """Native by default; NativeAOT cross-compilation is enabled only on macOS."""
    # This helper also runs in the minimal Linux compiler container, which has
    # only Python's standard library (no publisher tooling dependencies).
    system = {'Linux': 'linux', 'Windows': 'windows', 'Darwin': 'macos'}[platform.system()]
    machine = platform.machine().lower()
    if machine not in ('arm64', 'aarch64', 'x86_64', 'amd64'):
        raise ValueError('Unsupported native host architecture')
    host = system + ('-arm64' if machine in ('arm64', 'aarch64') else '-x64')
    target = target or host
    supported = {'linux-x64', 'windows-x64', 'macos-x64', 'macos-arm64'}
    macos = {'macos-x64', 'macos-arm64'}
    if target not in supported or (target != host and not {host, target} <= macos):
        raise ValueError(f'Unsupported build target {target} on {host}')
    return target


def publish(assets, work, mac_signing=None, *, target=None):
    runtime_id = build_target(target).replace('macos-', 'osx-').replace('windows-', 'win-')
    env = {
        **os.environ,
        'MACOSX_DEPLOYMENT_TARGET': '14.0',
        'DOTNET_CLI_TELEMETRY_OPTOUT': '1',
        'AVALONIA_TELEMETRY_OPTOUT': '1',
    }
    env = build_environment(work, env)
    source, avalonia = build_properties(work / 'artifacts', 'Release')

    def project(name, output, property_argument):
        args = [
            'dotnet',
            'publish',
            str(REPO / 'client' / name),
            '-c',
            'Release',
            '-r',
            runtime_id,
            '-o',
            str(output),
            '--artifacts-path',
            str(work / 'artifacts'),
            property_argument,
        ]
        if name == 'app/App.csproj':
            args += avalonia
        if sys.platform == 'darwin':
            args.append('-p:AppleMinOSVersion=14.0')
            if runtime_id == 'osx-x64':
                # Xcode 16's classic linker rejects an unaligned GSS symbol in the
                # .NET 11 x64 runtime archive. Use Apple's current linker instead.
                args.append('-p:UseLdClassicXCodeLinker=false')
        subprocess.run(args, cwd=REPO / 'client', env=env, check=True)

    project('app/App.csproj', work / 'private', f'-p:ManagerAssets={assets}')
    shutil.copy2(REPO / 'LICENSE.md', work / 'private/WPILib-LICENSE.txt')
    tuf_notices = work / 'private/tuf-notices'
    tuf_notices.mkdir(exist_ok=True)
    for name in ('LICENSE.txt', 'source-lock.json', 'README.md', 'slh-dsa.patch'):
        shutil.copy2(REPO / 'client/vendor/tuf' / name, tuf_notices / name)
    notices = work / 'private/avalonia-notices'
    notices.mkdir(exist_ok=True)
    shutil.copy2(source.parent / 'source.json', notices / 'build-source.json')
    for name, original in (
        ('Avalonia-LICENSE.txt', 'licence.md'),
        ('DBus-LICENSE.txt', 'external/Avalonia.DBus/LICENSE.md'),
    ):
        shutil.copy2(source / original, notices / name)
    lock = json.loads((REPO / 'client/vendor/avalonia/source-lock.json').read_text())
    for name in ['source-lock.json', *(patch['path'] for patch in lock['patches'])]:
        shutil.copy2(REPO / 'client/vendor/avalonia' / name, notices / name)
    if sys.platform == 'linux':
        for name in ('libssl.so.3', 'libcrypto.so.3'):
            shutil.copy2(
                Path('/usr/lib/x86_64-linux-gnu') / name, work / 'private' / name
            )
        shutil.copy2(
            '/usr/share/doc/libssl3/copyright', work / 'private/OpenSSL-NOTICE.txt'
        )
        (work / 'private/OpenSSL-source-packages.json').write_text(
            json.dumps(
                source_inventory(
                    {
                        name: Path('/usr/lib/x86_64-linux-gnu') / name
                        for name in ('libssl.so.3', 'libcrypto.so.3')
                    }
                ),
                indent=2,
            )
            + '\n'
        )
        compatibility_libraries = work / 'private/x11-compat'
        compatibility_libraries.mkdir(exist_ok=True)
        with zipfile.ZipFile(assets / 'runtime.zip') as archive:
            for name in (
                'libxcb-xkb.so.1',
                'libxkbcommon.so.0',
                'libxkbcommon-x11.so.0',
            ):
                (compatibility_libraries / name).write_bytes(
                    archive.read('lib/' + name)
                )

    # Resolve the launcher before packaging so both applications' upstream notices
    # are embedded in the public executable. Restore does not consume the payload.
    subprocess.run(
        [
            'dotnet',
            'restore',
            str(REPO / 'client/launcher/Launcher.csproj'),
            '-r',
            runtime_id,
            '--artifacts-path',
            str(work / 'artifacts'),
            f'-p:Payload={work / "application.zip"}',
        ],
        cwd=REPO / 'client',
        env=env,
        check=True,
    )
    collect_nuget_notices(
        [
            work / 'artifacts/obj' / project / 'project.assets.json'
            for project in ('App', 'Launcher')
        ],
        work / 'private/nuget-notices',
    )
    for name in ('ifw-notices', 'qt-notices'):
        target = work / 'private' / name
        if target.exists():
            shutil.rmtree(target)
        shutil.copytree(assets / name, target)

    payload = work / 'private'
    if mac_signing:
        payload = work / 'macos-payload'
        mac_signing.private(work / 'private', payload)
    zip_tree(payload, work / 'application.zip')
    if mac_signing:
        mac_signing.verify_archive(work / 'application.zip')
    project(
        'launcher/Launcher.csproj',
        work / 'launcher',
        f'-p:Payload={work / "application.zip"}',
    )


def build(
    source, ifw, output, assets, *, mac_signing=None, require_release_evidence=False,
    target=None,
):
    if __package__:
        from .client_provenance import generate, source_identity
    else:
        from client_provenance import generate, source_identity
    source_record = source_identity(REPO)
    if require_release_evidence and source_record['modified']:
        raise ValueError('Release builds require a clean committed source checkout')
    from installer_tooling.qt_engine import build_installer
    from installer_tooling.registry_updates import validate_source

    source, output, assets = (Path(p).resolve() for p in (source, output, assets))
    bootstrap = json.loads(source.read_text())
    validate_source(bootstrap)
    target = build_target(target)
    if bootstrap['target'] != target:
        raise ValueError('Bootstrap must match selected build target')
    assets.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, assets / 'bootstrap.json')
    # A failed rebuild must not leave evidence describing an older application.
    for name in (
        'manager-sbom.cdx.json',
        'manager-provenance.json',
        'build-source-identity.json',
        'manager-source.tar',
    ):
        (assets / name).unlink(missing_ok=True)
    ifw_inventory = collect_ifw_notices(
        ifw, assets / 'ifw-notices', require_source_build=require_release_evidence
    )
    collect_qt_notices(ifw_inventory, assets / 'qt-notices')
    suffix = '.exe' if os.name == 'nt' else '.app' if sys.platform == 'darwin' else ''
    engine = build_installer(
        ifw, assets / ('engine' + suffix), maintenance_name='.wpilib-engine'
    )
    if mac_signing:
        mac_signing.bundle(engine, 'qt-worker', jit=True)
    with zipfile.ZipFile(
        assets / 'engine.zip', 'w', zipfile.ZIP_DEFLATED, compresslevel=1
    ) as archive:
        for path in sorted(engine.rglob('*')) if engine.is_dir() else [engine]:
            if path.is_file():
                archive.write(path, path.relative_to(assets))
    if mac_signing:
        mac_signing.verify_archive(assets / 'engine.zip')
    work = assets.parent / 'aot'
    work.mkdir(parents=True, exist_ok=True)
    if sys.platform == 'linux':
        (work / 'runtime-dir').mkdir(mode=0o700, exist_ok=True)
        # Runtime notices/dependencies come from the same minimal image as the Qt worker.
        runtime = 'wpilib-installer-linux-runtime:22.04'
        build_image('.github/containers/linux-runtime.Dockerfile', runtime)
        subprocess.run(
            [
                'docker',
                'run',
                '--rm',
                '--user',
                f'{os.getuid()}:{os.getgid()}',
                '-v',
                f'{REPO}:/work:ro',
                '-v',
                f'{assets}:/assets',
                runtime,
                'python3',
                'tools/package_linux_runtime.py',
                '--engine',
                '/assets/engine',
                '--output',
                '/assets/runtime.zip',
            ],
            check=True,
        )
        if 'source_build' in ifw_inventory:
            with zipfile.ZipFile(assets / 'runtime.zip') as archive:
                packages = json.loads(archive.read('source-packages.json'))
            bzip = packages['files']['lib/libbz2.so.1']
            if (bzip['source_package'] != 'bzip2' or bzip['source_version']
                    != ifw_inventory['source_build']['bzip2_source_version']):
                raise ValueError('Runtime sources do not cover the static worker bzip2 version')
        image = 'wpilib-installer-dotnet:22.04-11.0.100'
        build_image('.github/containers/dotnet-client.Dockerfile', image)
        nuget = Path(os.environ.get('NUGET_PACKAGES', str(work / 'nuget'))).resolve()
        nuget.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            [
                'docker',
                'run',
                '--rm',
                '--user',
                f'{os.getuid()}:{os.getgid()}',
                '-v',
                f'{REPO}:/work',
                '-v',
                f'{assets}:/assets',
                '-v',
                f'{work}:/aot',
                '-v',
                f'{nuget}:/nuget',
                '-v',
                '/etc/passwd:/etc/passwd:ro',
                '-v',
                '/etc/group:/etc/group:ro',
                '-e',
                'DOTNET_CLI_HOME=/aot/home',
                '-e',
                'NUGET_PACKAGES=/nuget',
                '-e',
                'XDG_RUNTIME_DIR=/aot/runtime-dir',
                image,
                'python3',
                '-c',
                'import sys; sys.path.insert(0,"tools"); from build_client import publish; from pathlib import Path; publish(Path("/assets"),Path("/aot"))',
            ],
            check=True,
        )
    else:
        publish(assets, work, mac_signing, target=target)
    if sys.platform == 'darwin':
        app = output / 'WPILib Manager.app'
        executable = app / 'Contents/MacOS/wpilib-manager'
        executable.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO / 'client/Info.plist', app / 'Contents/Info.plist')
        (app / 'Contents/Resources').mkdir(exist_ok=True)
        shutil.copy2(
            REPO / 'client/branding/wpilib.icns', app / 'Contents/Resources/wpilib.icns'
        )
        if mac_signing:
            (app / 'Contents/Info.plist').write_bytes(
                mac_signing.info('wpilib-manager', 'org.wpilib.manager')
            )
    else:
        executable = output / (
            'WPILibManager.exe' if os.name == 'nt' else 'wpilib-manager'
        )
        executable.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(
        work
        / 'launcher'
        / ('WPILibManager.exe' if os.name == 'nt' else 'WPILibManager'),
        executable,
    )
    (output / 'WPILib-LICENSE.txt').write_bytes(public_notices())
    if mac_signing:
        mac_signing.bundle(app, 'manager')
        mac_signing.report(assets / 'macos-signing.json')
    from audit_client_dependencies import check, pe_imports, WINDOWS_SYSTEM

    check(
        executable,
        engine,
        assets / 'dependency-audit.json',
        assets / 'runtime.json' if sys.platform == 'linux' else None,
    )
    if os.name == 'nt':
        files = [
            executable,
            *[
                path
                for path in (work / 'private').iterdir()
                if path.suffix.lower() in ('.exe', '.dll')
            ],
        ]
        private = {path.name.lower() for path in files}
        imports = {path.name: pe_imports(path) for path in files}
        unresolved = {
            name: [
                n
                for n in deps
                if n not in WINDOWS_SYSTEM
                and n not in private
                and not n.startswith(('api-ms-win-', 'ext-ms-win-'))
            ]
            for name, deps in imports.items()
        }
        (assets / 'windows-imports.json').write_text(
            json.dumps({'imports': imports, 'unresolved': unresolved}, indent=2) + '\n'
        )
        if any(unresolved.values()):
            raise ValueError(unresolved)
    zip_tree(output, output.parent / 'manager-application.zip')
    if mac_signing:
        mac_signing.verify_archive(output.parent / 'manager-application.zip')
    with (output.parent / 'manager-application.zip').open('rb') as archive:
        download_hash = hashlib.file_digest(archive, 'sha256').hexdigest()
    if mac_signing:
        report_path = assets / 'macos-signing.json'
        report = json.loads(report_path.read_text())
        report['download_zip_sha256'] = download_hash
        report_path.write_text(json.dumps(report, indent=2) + '\n')
    (assets / 'sizes.json').write_text(
        json.dumps(
            {
                'application_bytes': executable.stat().st_size,
                'download_zip_bytes': (output.parent / 'manager-application.zip')
                .stat()
                .st_size,
                'download_zip_sha256': download_hash,
                'sha256': hashlib.sha256(executable.read_bytes()).hexdigest(),
                'private_files': {
                    path.name: path.stat().st_size
                    for path in (work / 'private').iterdir()
                    if path.is_file() and path.suffix not in ('.pdb', '.dbg')
                },
            },
            indent=2,
        )
        + '\n'
    )
    if not source_record['modified']:
        capture_source(REPO, assets / 'manager-source.tar', source_record)
        generate(
            REPO, assets, work, output.parent / 'manager-application.zip', source_record
        )
        (assets / 'build-source-identity.json').write_text(
            json.dumps(source_record, indent=2) + '\n'
        )
    # Development builds may contain uncommitted inputs. Never describe them
    # as a release built from the named commit.
    print(executable, flush=True)
    return executable


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--require-release-evidence', action='store_true')
    parser.add_argument('--target', help='Defaults to the host; macOS also supports the other Mac architecture')
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--ifw', type=Path, required=True)
    parser.add_argument('--output', type=Path, default=Path('build/client/download'))
    parser.add_argument('--assets', type=Path, default=Path('build/client/assets'))
    parser.add_argument('--macos-signing-identity')
    parser.add_argument('--macos-notarization-profile')
    parser.add_argument('--macos-bundle-version')
    parser.add_argument('--macos-adhoc-signing', action='store_true')
    args = parser.parse_args()
    signing = None
    if (
        args.macos_signing_identity
        or args.macos_notarization_profile
        or args.macos_adhoc_signing
        or args.macos_bundle_version
    ):
        from macos_signing import MacSigning

        signing = MacSigning(
            args.macos_signing_identity,
            args.macos_notarization_profile,
            adhoc=args.macos_adhoc_signing,
            bundle_version=args.macos_bundle_version,
        )
    build(
        args.source,
        args.ifw,
        args.output,
        args.assets,
        mac_signing=signing,
        require_release_evidence=args.require_release_evidence,
        target=args.target,
    )
