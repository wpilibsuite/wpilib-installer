# Modify a WPILib Manager locally

Use this kit with the exact manager-application.zip identified by manifest.json.
Authenticate both downloads through the distributor before running code. The
manifest hashes detect mismatches, not publisher identity. Keep the originals.
This kit concerns the manager, including its private Qt worker. SDK packages
and separately downloaded editors have their own distributions.

## Source and licenses for the embedded worker

This distribution includes Qt Installer Framework (GPL version 3 with the
Qt Company exception), Qt 6.9.3 and libraries licensed under the GNU LGPL.
The IFW source, build instructions and Qt sources are in upstream/. See
notices/ifw-notices/06-LICENSE.GPL3-EXCEPT.txt and 08-LICENSE.LGPL.txt
(KD Tools), notices/qt-notices/qtbase/LICENSES and the license files for
each module. The application-specific controller and generation scripts
are in manager/source.tar. See below for how to change the worker.

## Rights and notices

Retain the original copyright notices and licenses when redistributing. The
manager source includes its BSD license. See notices/ for the delivered TUF,
Avalonia, NuGet, Qt and platform notices and evidence/attribution.json for
the mapping from native files and resolved packages to inputs. Resolved build
tools need not be present in the final binary. See dependencies/ for source
archives including .NET and graphics dependencies, upstream/ for IFW and Qt,
and the individual source trees for additional third-party terms. On Linux
consult ubuntu/manifest.json, notices/ubuntu and notices/common-licenses.

For the NativeAOT runtime see notices/nativeaot, including the MIT license,
third-party terms and package specification. Its repository revision in
evidence/dependencies.json identifies the dotnet source archive. That file
also maps SkiaSharp releases to their Skia submodule and HarfBuzz revisions.
For the graphics libraries see the matching NativeAssets package notices
and the original THIRD-PARTY-NOTICES files. Keep these with the MIT
licenses for the bindings, the HarfBuzz permission notice and the BSD
conditions and disclaimers for Skia and ANGLE when redistributing. Cross-target restore includes
packages for other platforms. Check native_files in evidence/attribution.json
to see which files were actually packaged.

The native Skia checkout declares its external projects in DEPS. Under
evidence/dependencies.json follow the NativeAssets repository revision to
the matching SkiaSharp source, then `externals/skia` to the Skia source.
For HarfBuzzSharp use that tree's `third_party/externals/harfbuzz` revision.
The SkiaSharp renderer and Windows ANGLE records map additional source
directories to revisions under `dependencies`. For each revision, find the
record with that `revision` and unpack its `file` from dependencies/ at the
mapped directory. Strip one top-level directory from GitHub archives.
The plain Gitiles tar files already start at the repository root. See
notices/graphics/ for the corresponding license and attribution files.
The Windows kit includes selected ANGLE externals. These mappings describe
source inputs, including optional libraries, and cannot prove which objects
were linked into a prebuilt DLL. See the platform recipes in SkiaSharp's
native/ directory and ANGLE's .github/workflows/build.yml.

The Qt Installer Framework is a separate executable. Read its GPL and Qt
exception texts and the licenses of the individual Qt modules and bundled
libraries before redistribution. The exception is specific to its terms.
You may modify and relink covered libraries and reverse engineer for debugging
those modifications. No WPILib signing key or publisher account is required.
For applicable source and installation obligations see
[GPLv3 section 6](https://doc.qt.io/qt-6/gpl.html) and
[LGPLv3 section 4](https://doc.qt.io/qt-6/lgpl.html).
See manifest.json for limitations of the collected evidence.

## Unpack and run

Use a native build host matching the target with Python 3.12+, Git, .NET SDK
11.0.100, the NativeAOT compiler prerequisites (Clang and zlib headers on
Linux, Xcode on macOS, Visual Studio C++ tools and Windows SDK on Windows).
Use a short new work path. Run from this extracted kit, substituting your paths.

    python relink_manager.py unpack /path/to/manager-application.zip /path/to/work

This checks the kit, extracts manager/source.tar, applies the shipped Avalonia
patches to the supplied sources and recovers the private files, worker and
public registry bootstrap from the matching application. The following
commands restore build packages from NuGet unless cached. Preserve the
original filenames, architecture, ABI, permissions and directory structure.

* Replace a shared library under work/private (on macOS inside the client
  app's Contents/MacOS directory). Run
  `python relink_manager.py build /path/to/work` to rebuild the launcher.
* For changes to work/source/client, work/Avalonia, work/runtime or work/worker
  run `python relink_manager.py build /path/to/work --rebuild-client`.
  This also recompiles the client and embeds your worker and Linux runtime.
  For modified managed packages build a replacement NuGet package from the
  mapped source, use a local feed and update the reference in the work tree.

On macOS, if you changed the native Objective-C++ Avalonia sources, copy
work/published/libAvaloniaNative.dylib from the client rebuild into the
private app alongside wpilib-client and rerun the launcher-only build. This
explicit step preserves any direct library replacements during client builds.

Run the result under work/local in an isolated test account. macOS builds
use ad hoc signing. These are local builds with a new identity. Do not replace
an installed maintenance record or expect production update signatures.
The manager still checks package signatures.

### Check a local rebuild

To verify that the public launcher runs your changed client, insert this
line at the start of `Main` in work/source/client/app/Program.cs.

    if (args is ["--local-relink-test"]) { Console.WriteLine("local rebuild"); return 0; }

Run the build command with `--rebuild-client`. Invoke work/local/wpilib-manager
with `--local-relink-test` from a terminal. On Windows use WPILibManager.exe
and on macOS use the executable inside WPILib Manager.app/Contents/MacOS.
Check for `local rebuild` on standard output. This probe only checks the
client and launcher. To exercise a modified worker, run a test installation
in an isolated account with the rebuilt manager and the matching bundle.

## Replace the Qt worker

Use a new short work path without spaces. Install a native C++ compiler,
CMake, Ninja, Perl and Python 3.12 or later. For Windows run from a Visual
Studio x64 developer prompt. For macOS install Xcode and its command-line
tools and XZ headers (`brew install xz`, or set `XZ_INCLUDE_DIR` to the
directory containing lzma.h). Linux build prerequisites are listed in ifw-rebuild.Dockerfile.

    python rebuild_ifw.py prepare /path/to/worker-build
    # Optionally edit worker-build/src (Qt) or worker-build/ifw (IFW).
    python rebuild_ifw.py build /path/to/worker-build --jobs 4

Preparation verifies source archives against the IFW inventory and extracts
the six relevant Qt modules, excluding example and test directories. The
build compiles static Qt, builds the IFW tools and records the input hashes,
module revisions, configuration and output hashes in worker-build.json.
The input hashes describe the original archives before local edits. Keep
your patches with that record. Use worker-build/ifw as the IFW directory
below. Budget space for object files and precompiled headers as well as
the installation. The Linux build can use over 12 GiB.

For managers built with the source worker, compare your configuration and
module revisions with `source_build` in evidence/ifw-inventory.json. The
six original Qt SPDX documents are under notices/ifw-notices/. Older
supplier-built workers have no such record. For these, the scripts describe
how to build a compatible replacement from the public sources.

For an isolated Ubuntu 22.04 Linux build, run preparation on the host, then
run these commands from the kit root with the prepared directory mounted
as /work. The first command requires network access to install build tools.

    docker build -t local-ifw-build - < ifw-rebuild.Dockerfile
    docker run --rm --network none --user "$(id -u):$(id -g)" -e HOME=/work \
      -v /path/to/worker-build:/work -v "$PWD/rebuild_ifw.py:/build.py:ro" \
      local-ifw-build python3 /build.py build /work --jobs 4

### Manual build and upstream settings

The automated build uses the official IFW source release on Linux and Windows
and the exact commit archive on macOS. To compare upstream instructions,
extract the matching ifw-<commit>.tar.gz and overlay the ifw-coin-<commit>
archive at its root, keeping coin/. See evidence/ifw-inventory.json for the
reported revision and Qt version. Extract qt-everywhere-src and consult the
qt5 supermodule archive for the Qt build configuration under coin/. Follow
IFW's INSTALL for platform prerequisites and configure flags. In a separate
build directory run Qt configure (configure.bat on Windows) with the listed
static release flags and a writable absolute prefix, then
`cmake --build . --parallel` and `cmake --install .`. In the IFW source
directory use that prefix's bin/qmake and make (nmake on Windows). Keep
binarycreator and installerbase together under bin in the new IFW tree.
On Windows, build zlib, XZ (liblzma) and bzip2 from upstream/ with matching
MSVC static release runtime flags. Pass IFW_ZLIB_LIBRARY, IFW_LZMA_LIBRARY
and IFW_BZIP2_LIBRARY to qmake with the absolute paths of the libraries.
Linux x86-64 uses Ubuntu 22.04 libraries. Pass both
`QTPLUGIN.platforms=qminimal qoffscreen` (one argument) and
`IFW_BZIP2_LIBRARY=/usr/lib/x86_64-linux-gnu/libbz2.a` to qmake to avoid
extra shared libraries. The bzip2 sources are under ubuntu/.
On macOS see INSTALL for iconv and
compression dependencies.

From work/source, with the Python tooling dependencies installed as described
in CONTRIBUTING.md, generate a replacement in an empty directory using

    python -c "from installer_tooling.qt_engine import build_installer; build_installer('/path/to/ifw', '/path/to/new/engine', maintenance_name='.wpilib-engine')"

Use engine.exe on Windows and engine.app on macOS as the output path.
Replace the matching engine, engine.exe or engine.app in work/worker and use
the client rebuild above. The controller and configuration generator are in
tooling/installer_tooling. Supplier build recipes are evidence of upstream
settings, not a guarantee of byte-identical output.

## Replace Linux libraries

Match the source package and version in the inventories under evidence/ to
the files in ubuntu/. On Ubuntu 22.04 amd64 use `dpkg-source -x path/to/file.dsc`
with the adjacent tarballs, install the package build dependencies, modify
the extracted source and run `dpkg-buildpackage -b -us -uc` there. Extract
the resulting binary package with `dpkg-deb -x package.deb destination`.
Copy actual library bytes under the original SONAME into work/runtime/lib
and any matching copies in work/private/x11-compat or work/private for
OpenSSL. Use the client rebuild above when modifying the runtime.
