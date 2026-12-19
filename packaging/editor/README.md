# Managed VS Code recipe

`../wpilib-editor-lock.json` pins Microsoft downloads and normalized digests for
VS Code 1.134.0 and the 1.133.0 upgrade baseline.

The lock covers Windows x64, Linux x64 and both macOS architectures. The macOS
archive is universal and shares one normalized digest. Linux preserves the archive's
`VSCode-linux-x64` directory under `vscode/`; Windows preserves the `Code.exe`
launcher and commit-named resource directory; macOS preserves `Visual Studio
Code.app`. No executable or upstream archive is checked into this repository.

## Acquisition and handoff

Acquire the exact archive from the lock's **direct Microsoft CDN URL**, or use the
intact download supplied by a user/producer. Do not substitute a floating update
endpoint or follow an unreviewed redirect. Browser names, lengths and SHA-256
digests are locked. Packaging requires an explicit local archive and never fetches.
The publisher independently downloads and verifies that archive privately before
publishing its reference. The registry authority must authorize
`https://vscode.download.prss.microsoft.com` for the distribution publisher.

```sh
python -m installer_tooling.editor_packages package \
  --lock packaging/wpilib-editor-lock.json --release 1.134.0 --target linux-x64 \
  --archive /path/to/VSCode-1.134.0-Linux.tar.gz \
  --revision 1 --output build/editor-fragment
```

Producer CI can pass `--source-revision` to the
[package-editor action](../../.github/actions/package-editor/action.yml).

The result contains only `spec.json` and `provenance.json`. The component is
`org.wpilib.vscode`, has no SDK dependency, and uses the editor's own version.
Its `external_archive` and `file_records` bind original archive bytes and every
installed file/link/mode. The recipe checks the embedded product version, source
commit, stable channel and native architecture. A complete distribution release
must **compose this fragment with all of its other components**, including JDK,
Gradle and any distribution-owned extensions, before publication. Direct fragment
publication fails; it cannot replace that publisher's complete catalog.

The signed release and offline bundle contain metadata only. Users obtain the
matching archive directly from Microsoft, transfer it with the installer and
bundle, and import it with `--asset` or the GUI archive picker. The original
archive and extracted files must not enter release.tar, hosted repositories,
offline ZIPs, shared Actions caches or uploaded Actions artifacts. The publisher
and acceptance gate use private temporary storage that is removed on success or
failure. The archive is unchanged; Qt owns extraction and removal under `vscode/`.

## Licenses and owned state

The primary license review text was converted from the original `LICENSE.rtf`
using build-only `striprtf==0.0.29`, then compared across all three archives. The
Windows RTF has different line endings; its converted text is identical. The
original RTF, the full third-party notices, Chromium notices and bundled extension
licenses remain in the unchanged archive and signed installed-file inventory.
The inline review contains the primary Microsoft terms; it does not attempt to
inline the multi-megabyte third-party notices or replace the original documents.
The source repository's MIT license is not the license for this binary product.

This component owns immutable editor files only. It does not create editor user
data, settings, workspace files, extension installs, shortcuts, or SDK discovery
configuration. Those operations need a reviewed writable-state and lifecycle
contract; automatic editor self-update must be addressed before production use.

## Acceptance and remaining work

[editor-packages.yml](../../.github/workflows/editor-packages.yml) runs on Linux,
Windows, Intel macOS and Apple Silicon macOS. It checks the normalized digest,
creates a disposable TUF publisher and archival registry, assembles a bundle that
references the direct upstream archive, and invokes the OS-isolated publication
gate. That gate validates fresh installation, the editor-only profile, repeated
maintenance, installed-file integrity, and native architecture. On macOS it also
requires strict/deep verification of the installed `.app` code signature. Reports, logs and screenshots are uploaded; editor binaries, original archives,
private caches and installations are never uploaded.

The second gate builds the delivered C# application with disposable editor trust.
With external networking blocked, it checks missing/wrong browser downloads,
GUI prerequisite and license review, installation of Microsoft's prior 1.133.0
release, and an actual upgrade to 1.134.0. Both versions must start a native
window and report their exact version/commit. The upgrade must remove obsolete
owned files while preserving user JSONC settings. It then deletes the original installer and all input files, uses the
retained manager to remove and reinstall from verified cache, starts the editor
again, and uninstalls while preserving user files and settings. The manager runs
with an empty executable search path. Editor startup permits only the stock
Linux `bwrap` helper needed by Ubuntu 26.04 GTK image loading; it exposes no host
Node, Python or .NET runtime. A short explicit test user-data directory avoids
Unix socket path limits without shortening the installation path with spaces.

Linux runs in an offline Ubuntu 26.04 container with enforcing Docker AppArmor
and nested user namespaces enabled by relaxing Docker's outer seccomp filter.
The gate requires the editor renderer itself to have no-new-privileges, a seccomp
filter and a nested PID namespace; it does not pass sandbox-disabling editor
flags. This validates the contained desktop library closure and editor sandbox.
A pristine Ubuntu host's authorization for user namespaces at a custom install
path still needs a production integration decision and separate desktop testing.

Both pinned SDK releases use 1.134.0, so the publication gate still reports
`initial-reinstall`. The native client gate separately uses Microsoft's real
1.133.0 archives as an acceptance-only baseline. Its direct URLs, published
SHA-256 values, extracted inventories and commit are pinned in the lock; original
license bytes match 1.134.0 on every platform. This older release is not selected
by the alpha-8 catalog. The new upgrade gate requires its own successful native
matrix before it establishes acceptance. Extension activation, offline language
servers, SDK-root discovery and offline builds are covered by the combined
first-release gate. The metadata-only recipe alone is not production profile activation. See the
[editor layout contract](../../docs/package-catalog.md#editor-layout-and-activation-contract).

Linux packages declare bounded literal metadata replacements for Electron's
`desktopName` (and `linuxDesktopName` when present). The publisher verifies the
unchanged Microsoft archive, applies the same replacements in its private check,
and signs the resulting installed file hashes. Qt owns the reversible `Replace`
operations after extraction. No modified Microsoft archive is hosted.

The desktop ID includes the WPILib season and VS Code version. The manager uses
that signed identity for its desktop filename and `StartupWMClass`, so Electron
42's X11 class and Wayland app ID resolve the WPILib icon. Older bundles without
these metadata replacements retain their original editor identity; rebuilding
only the manager cannot change those immutable package records. Rebuild the
editor package/bundle to obtain this integration.
