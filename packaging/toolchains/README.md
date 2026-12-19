# Systemcore toolchain packaging

The shared `installer_tooling.toolchain_packages` recipe packages
`org.wpilib.toolchain.systemcore` from OpenSDK `v2027-1`. The lock pins archives,
notice sources and a normalized content digest for each target and version.
The compiler is independent of Java,
Gradle and the WPILib libraries; it owns `systemcore/`.

The recipe is implemented; native compiler installation/upgrade checks and
integration into complete toolchains publisher releases remain work. It is not
an enabled production component or a complete C++ SDK. Version `14.3.0.1` names
the GCC 14.3.0 payload and first installer recipe revision. Linux recipe
`v2027-1-gdb2` produces version `14.3.0.2`, replacing only GDB and adding its
corresponding sources and build metadata. The original `v2027-1` definition
remains intact for upgrade acceptance. Windows and both macOS targets retain
`14.3.0.1`.

## Runtime acceptance still required

The normalized Linux compiler can compile and link the C++20 probe in an offline
Ubuntu 26.04 container. This does not establish that every tool is self-contained:
the upstream Linux GDB requires `libpython3.10.so.1.0`, which is absent from both
the archive and that clean container, and `gdb --version` fails there. The
[Linux debugger source recipe](linux-gdb/README.md) fixes this by using
GDB’s supported `--without-python` configure option, matching the existing
Windows/macOS feature baseline. Its isolated build and real CLI/GDB-MI remote
target acceptance run in a dedicated workflow. The resulting candidate includes
corresponding sources. Its exact three-file inventory is pinned in `14.3.0.2`;
normalization verifies the complete original archive before applying this
restricted replacement. Installed-client lifecycle acceptance is still required
before production activation.
All 46 Windows executables currently import only
inbox DLLs; native startup and debugger operation still need acceptance on each
platform. Neither observation is a substitute for installed-client lifecycle
tests.

## Producer inputs

```sh
python -m installer_tooling.toolchain_packages normalize \
  --release v2027-1 --target linux-x64 --output build/compiler-inputs
python -m installer_tooling.toolchain_packages package \
  --release v2027-1 --target linux-x64 --inputs build/compiler-inputs \
  --revision 1 --output build/compiler-recipe
```

For the corrected Linux compiler, build the [debugger source recipe](linux-gdb/README.md)
(or receive its executable-preserving CI handoff) and pass its payload explicitly:

```sh
python -m installer_tooling.toolchain_packages normalize \
  --release v2027-1-gdb2 --target linux-x64 \
  --debugger-inputs build/gdb-release/payload --output build/compiler-inputs-gdb2
python -m installer_tooling.toolchain_packages package \
  --release v2027-1-gdb2 --target linux-x64 --inputs build/compiler-inputs-gdb2 \
  --revision 2 --output build/compiler-release-gdb2
```

The three replacement records pin bytes, lengths and executable modes. Missing,
extra or modified inputs fail; a debugger cannot replace the compiler or mask a
corrupt original archive. Rebuilding with a different builder can change bytes;
the recipe rejects those bytes until a new reviewed package version is allocated.
No expiring CI artifact URL is used as an upstream release identity.
Use `--archive PATH --offline` with a local archive and verified notices.
Missing, extra, duplicate or changed
compiler files fail before a usable output tree is produced. Packaging rechecks
the complete normalized inventory and native executable architecture.

The [producer action](../../.github/actions/package-toolchain/action.yml) accepts
the same normalized tree and emits the compiler specification. The `toolchains`
feed initially owns this one component; JDK and Gradle belong to the separate
`distribution` feed. If more compiler components join `toolchains`, compose their
recipe outputs using `installer_tooling.release_composition`, explicitly listing
the complete expected publisher catalog, before creating the publisher handoff.
Producer integrations
must pin the action to a reviewed immutable revision and allocate a new package
version whenever the locked installed content changes.

## Portable sysroot policy

The upstream firewall headers and extensions include filenames that differ only
by case. The normalizer preserves these subsystems in the deterministic
`systemcore/share/wpilib/firewall-sysroot-files.tar.gz`, retaining each original
path and byte. They are absent from the default extracted sysroot. This avoids
silently overwriting files on Windows and ordinary macOS filesystems. The
remaining sysroot keeps its original layout and contents. The archive can be
extracted into a toolchain on a case-sensitive filesystem for specialized
firewall development; ordinary robot C++ builds do not need those files.
Global case-collision and path validation remain enforced. Changes to the
reviewed archived file set fail normalization.

## Pinned OS notices

`systemcore-notices.json` pins the upstream release-10 `LICENSES.txt` by its
published SHA-256 and length. The aggregate covers the OS, including software
that is absent from the curated sysroot. Its package list is not a claim about
which binaries the installer ships.

```sh
python -m installer_tooling.toolchain_notices \
  --output build/systemcore-notices --cache build/upstream-cache
```

Use `--source /path/to/LICENSES.txt --offline` for a predownloaded file, or
`--offline` with a populated verified cache. The compiler recipe uses this fragment during normalization.

The output owns `systemcore/share/licenses/systemcore/`. It preserves the
original aggregate byte-for-byte, writes each distinct notice text once, and
records every package/version/source association in `index.json`. Review copies trim outer blank space and add a final newline. The normalizer
returns each distinct review text once to its caller; all package associations
remain in the index.
Dashed prose headings inside notices are preserved. Unknown versions or source
URLs remain explicitly unknown. The existing client limits on individual text,
combined text size and document count are enforced.

The source explicitly marks notices for `linux-headers`, `llcodeserver` and
`quiccomm` unavailable. This list is locked and any change fails normalization.
The compiler recipe supplements the Linux header notices from the exact kernel
commit referenced by the OS aggregate, and adds pinned OpenSDK, GCC runtime and
Expat texts. The full original OS aggregate remains intact; its unavailable-text
entries are not rewritten as if upstream supplied them. The compiler payload
inventory contains no `llcodeserver` or `quiccomm` paths. Notice preservation does
not replace the source/relinking and redistribution review in the production
client delivery gate. The standalone notice helper emits no publisher spec;
the compiler recipe includes bounded review text in its recipe fragment.
