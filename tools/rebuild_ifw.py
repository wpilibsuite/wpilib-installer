"""Build the private Qt Installer Framework tools from manager kit sources.

Run prepare once, make any local source edits, then run build. Both stages
work without network access. Requires Python 3.12+, CMake, Ninja and a native
C++ compiler. Keep the work directory short and free of spaces for qmake.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess
import tarfile

MODULES = ('qtbase', 'qtsvg', 'qtdeclarative', 'qttools', 'qttranslations', 'qt5compat')
ROOT_FILES = ('configure', 'configure.bat', 'CMakeLists.txt', 'cmake', '.gitmodules')


def digest(path):
    value = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            value.update(block)
    return value.hexdigest()


def inputs(root):
    """Resolve the release source tree, retaining the published .tag revision."""
    host = platform.system()
    if (root / 'manifest.json').exists():
        manifest = json.loads((root / 'manifest.json').read_bytes())
        expected = {'Linux': 'linux-', 'Darwin': 'macos-', 'Windows': 'windows-'}[host]
        if not manifest['target'].startswith(expected):
            raise ValueError('Run on the target operating system')
        worker = json.loads((root / 'evidence/ifw-inventory.json').read_bytes())
        qt = worker['qt']
        native = worker['native_dependencies']
    else:
        lock = json.loads((root / 'client/vendor/ifw-notices/source-lock.json').read_bytes())
        worker = lock.get('platform_sources', {}).get(host, lock)
        qt = lock['qt']
        native = lock['native_dependencies'].get(host, [])
    return worker, qt, native


def extract(archive, dest, modules=False):
    # The Qt archive contains unrelated modules and very long example paths.
    # Retain complete source trees of the six modules used by IFW.
    with tarfile.open(archive, 'r|*') as source:
        prefix = None
        for item in source:
            name, _, relative = item.name.partition('/')
            if not name or name in ('.', '..') or '\\' in name:
                raise ValueError('Unsafe archive prefix')
            if prefix is None:
                prefix = name
            if name != prefix:
                raise ValueError('Expected one source directory')
            if not relative:
                continue
            if modules:
                parts = relative.split('/')
                if parts[0] not in MODULES + ROOT_FILES or {'tests', 'examples'}.intersection(parts[:-1]):
                    continue
            source.extract(item, dest.parent, filter='data')
    (dest.parent / prefix).rename(dest)


def prepare(root, cache, work):
    worker, qt, native = inputs(root)
    archives = {}
    for key, record in [('src', qt), ('ifw', worker), *((r['name'], r) for r in native)]:
        pin = record['source_archive']
        # The original macOS codeload URL ended in a raw commit rather than a filename.
        name = ('ifw-' + worker['commit'] + '.tar.gz' if key == 'ifw' and platform.system() == 'Darwin'
                else pin['url'].rsplit('/', 1)[-1])
        path = cache / name
        if path.is_symlink() or digest(path) != pin['sha256']:
            raise ValueError('Invalid source: ' + name)
        archives[key] = path
    work.mkdir(parents=True)
    for key, path in archives.items():
        extract(path, work / key, modules=key == 'src')
    if (work / 'ifw/.tag').read_text().strip() != worker['commit']:
        raise ValueError('Unexpected IFW source revision')
    state = {'archives': {path.name: digest(path) for path in archives.values()},
             'ifw': worker['commit'], 'qt': qt['version'],
             'modules': {m: (work / 'src' / m / '.tag').read_text().strip() for m in MODULES}}
    (work / 'inputs.json').write_text(json.dumps(state, indent=2) + '\n')


def run(cwd, *args):
    print('Running', *args, flush=True)
    subprocess.run(args, cwd=cwd, check=True)


def windows_libraries(work, jobs):
    """Use the same static MSVC runtime as the worker for all three libraries."""
    opts = ['-DCMAKE_POLICY_DEFAULT_CMP0091=NEW', '-DCMAKE_MSVC_RUNTIME_LIBRARY=MultiThreaded',
            '-DCMAKE_BUILD_TYPE=Release', '-DBUILD_SHARED_LIBS=OFF']
    for directory, target, extra in [('zlib', 'zlibstatic', ['-DZLIB_BUILD_SHARED=OFF', '-DZLIB_BUILD_TESTING=OFF']),
                                     ('xz', 'liblzma', ['-DXZ_NLS=OFF'])]:
        run(work, 'cmake', '-G', 'Ninja', '-S', directory, '-B', directory + '-build', *opts, *extra)
        run(work, 'cmake', '--build', directory + '-build', '--target', target, '--parallel', jobs)
    run(work / 'bzip2', 'nmake', '-f', 'makefile.msc', 'lib', 'CFLAGS=-DWIN32 -MT -O2 -D_FILE_OFFSET_BITS=64 -nologo')
    for folder in ('xz/src/liblzma/api', 'bzip2', 'zlib', 'zlib-build'):
        os.environ['INCLUDE'] = str(work / folder) + os.pathsep + os.environ['INCLUDE']
    zlib, = (work / 'zlib-build').glob('*.lib')
    lzma, = (work / 'xz-build').glob('*.lib')
    return ['IFW_ZLIB_LIBRARY=' + zlib.as_posix(), 'IFW_LZMA_LIBRARY=' + lzma.as_posix(),
            'IFW_BZIP2_LIBRARY=' + (work / 'bzip2/libbz2.lib').as_posix()]


def qt_options(work, host):
    opts = ['-prefix', str(work / 'qt'), '-static', '-release', '-opensource', '-confirm-license',
            '-submodules', ','.join(MODULES), '-accessibility', '-qt-libpng', '-qt-libjpeg',
            '-qt-pcre', '-no-sql-sqlite', '-no-qml-debug', '-no-icu', '-nomake', 'examples',
            '-nomake', 'tests', '-qt-harfbuzz', '-qt-doubleconversion']
    cmake = ['-DFEATURE_assistant=OFF', '-DFEATURE_designer=OFF', '-DFEATURE_qdoc=OFF', '-DQT_GENERATE_SBOM=ON']
    if host == 'Linux':
        opts += ['-no-glib', '-no-cups', '-no-feature-gssapi', '-no-opengl', '-no-egl', '-no-sm',
                 '-no-libudev', '-bundled-xcb-xinput', '-system-zlib', '-openssl-runtime', '-xcb']
    elif host == 'Darwin':
        opts += ['-no-cups', '-no-freetype', '-system-zlib']
        cmake += ['-DCMAKE_OSX_ARCHITECTURES=x86_64;arm64', '-DCMAKE_OSX_DEPLOYMENT_TARGET=14.0']
    elif host == 'Windows':
        opts += ['-static-runtime', '-qt-zlib']
    else:
        raise ValueError('Unsupported host')
    return opts + ['--'] + cmake


def framework_options(work, host, jobs):
    if host == 'Windows':
        return windows_libraries(work, jobs)
    if host == 'Darwin':
        # Xcode supplies the system library, but not the headers. Avoid
        # linking the host-only Homebrew dylib into a universal executable.
        include = os.environ.get('XZ_INCLUDE_DIR')
        if not include:
            prefix = subprocess.check_output(['brew', '--prefix', 'xz'], text=True).strip()
            include = str(Path(prefix) / 'include')
        if not (Path(include) / 'lzma.h').is_file():
            raise ValueError('Install xz or set XZ_INCLUDE_DIR to the directory containing lzma.h')
        return ['QMAKE_APPLE_DEVICE_ARCHS=x86_64 arm64', 'QMAKE_MACOSX_DEPLOYMENT_TARGET=14.0',
                'INCLUDEPATH+=' + include]
    if host == 'Linux':
        # The headless worker needs no XCB cursor library. Jammy's shared
        # bzip2 SONAME differs from the one bundled for the upstream worker.
        return ['QTPLUGIN.platforms=qminimal qoffscreen',
                'IFW_BZIP2_LIBRARY=/usr/lib/x86_64-linux-gnu/libbz2.a']
    raise ValueError('Unsupported host')


def build(work, jobs, qt_only=False):
    host = platform.system()
    windows = host == 'Windows'
    suffix = '.exe' if windows else ''
    config = 'configure.bat' if windows else 'configure'
    qt = work / 'qt-build'
    qt.mkdir(exist_ok=True)
    options = qt_options(work, host)
    if (work / 'qt/build-options.json').exists() and not (qt / 'build.ninja').exists():
        if json.loads((work / 'qt/build-options.json').read_bytes()) != options:
            raise ValueError('Different Qt build settings. Use a new work directory.')
    else:
        if not (qt / 'build.ninja').exists():
            run(qt, work / 'src' / config, *options)
        run(qt, 'cmake', '--build', '.', '--parallel', jobs)
        run(qt, 'cmake', '--install', '.')
        (work / 'qt/build-options.json').write_text(json.dumps(options))
    if qt_only:
        return
    framework = work / 'ifw'
    args = framework_options(work, host, jobs)
    run(framework, work / 'qt/bin' / ('qmake' + suffix), *args)
    if windows:
        run(framework, 'nmake')
    else:
        run(framework, 'make', '-j' + jobs)
    state = json.loads((work / 'inputs.json').read_bytes())
    tools = framework / 'bin'
    output = subprocess.check_output([tools / ('installerbase' + suffix), '--version'],
                                     stderr=subprocess.STDOUT, text=True, env=dict(os.environ, QT_QPA_PLATFORM='offscreen'))
    if state['ifw'] not in output or 'Qt ' + state['qt'] not in output:
        raise ValueError('Built worker version differs from source inputs')
    if host == 'Darwin':
        run(tools, 'lipo', 'installerbase', '-verify_arch', 'arm64', 'x86_64')
    state.update(configure=options, qmake=args, version=output,
                 binaries={name: digest(tools / (name + suffix)) for name in ('installerbase', 'binarycreator', 'repogen')})
    (work / 'worker-build.json').write_text(json.dumps(state, indent=2) + '\n')
    print(output)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stage', choices=['prepare', 'qt', 'build'])
    parser.add_argument('work', type=Path)
    parser.add_argument('--cache', type=Path)
    parser.add_argument('--jobs', type=int, default=4)
    args = parser.parse_args()
    work = args.work.resolve()
    if args.jobs < 1 or any(c.isspace() for c in str(work)):
        parser.error('Use a positive job count and a path without whitespace')
    if args.stage == 'prepare':
        root = Path(__file__).resolve().parent
        if not (root / 'manifest.json').exists():
            root = root.parent
        prepare(root, args.cache or root / 'upstream', work)
    else:
        build(work, str(args.jobs), qt_only=args.stage == 'qt')
