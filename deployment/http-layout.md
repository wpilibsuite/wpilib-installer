# Published HTTP layout

This is the common reference for package repositories, offline downloads and
manager executables. It describes the implemented object formats and the intended
production namespace; it does **not** assert that these URLs are deployed yet.
Actual public prefixes must be provisioned in the reviewed deployment configs.

## Public bases and scope

| Role | Public base |
| --- | --- |
| Primary, Cloudflare R2 | `https://packages.wpilib.org/installer/` |
| Backup, Artifactory | `https://frcmaven.wpi.edu/installer/` |

Both hosts serve identical relative paths and signed bytes. These are anonymous
HTTP download URLs, not storage upload APIs. R2 bucket names and Artifactory
staging/release repository names are backend configuration and do not appear in
the public layout. In particular, do not infer an Artifactory API endpoint from
`/installer/`.

The scope prefix is `<season>/<channel>/<target>/`, for example
`2027/stable/linux-x64/`. Supported targets are `linux-x64`, `windows-x64`,
`macos-x64` and `macos-arm64`. Channel names come from reviewed configuration;
`stable` below is illustrative, not a declaration of an existing release.

The package release preflight requires the publisher paths shown below, and the
manager deployment example uses `manager/`. Placing the offline download page at
the scope root follows the existing bundle example's per-platform prefix. Registry,
manager and bundle tooling use configured public URLs rather than hardcoding this
whole tree: configure those URLs and trusted bootstraps consistently when deploying.

```text
https://packages.wpilib.org/installer/       # same tree on frcmaven.wpi.edu
└── <season>/<channel>/<target>/
    ├── index.html                         # current offline-bundle download page
    ├── bundles/<bundle-zip-sha256>/
    │   ├── <bundle-id>.zip                 # offline package bundle, not the manager
    │   ├── bundle.json                     # signed publication details
    │   └── index.html                      # permanent page for this exact bundle
    ├── registry/
    │   ├── revisions/<registry-revision>.json
    │   └── tuf/                           # independent registry authority
    ├── <publisher>/
    │   ├── releases/<publisher-revision>/
    │   │   ├── release.json                # signed complete publisher snapshot
    │   │   ├── Updates.xml                 # Qt repository metadata
    │   │   └── <component-id>/
    │   │       └── <Qt-generated files>    # version-prefixed metadata/payload archives
    │   └── tuf/                           # independent publisher authority
    └── manager/
        ├── releases/<manager-sequence>/<manager-zip-sha256>/
        │   ├── manager-application.zip
        │   ├── bootstrap.json
        │   ├── manager-provenance.json
        │   ├── manager-sbom.cdx.json
        │   ├── acceptance.json
        │   ├── macos-signing.json          # macOS releases only
        │   ├── manager-source.tar          # when bound by build provenance
        │   └── manager-sources.zip         # required on coordinated manager tags
        └── tuf/                           # independent manager update authority
```

`<publisher>` is one of `core`, `distribution`, `gradlerio`, `toolchains`,
`vscode-wpilib`, `frc-docs`, `robotpy`, `elastic` or `advantagescope` for the first
release. The `robotpy` feed currently contains Python API documentation only.
Component ownership and the complete publisher list come from the signed registry.
There is no extra `packages/` segment before a publisher.

## Online discovery and package files

Every `tuf/` directory above has the same structure, but separate trust and keys:

```text
tuf/
├── metadata/
│   ├── <root-version>.root.json           # preserve the sequential rotation chain
│   ├── <metadata-version>.targets.json
│   ├── <metadata-version>.snapshot.json
│   ├── <metadata-version>.timestamp.json  # immutable audit copy
│   └── timestamp.json                     # mutable online discovery head
└── targets/
    └── <catalog-sha256>.catalog.json       # immutable logical target "catalog.json"
```

The registry catalog authenticates publisher URLs, component allowlists, profiles
and package/bundle trust. A publisher catalog contains up to eight complete signed
release manifests; each manifest authenticates its exact payload paths, sizes and
SHA-256 hashes. The manager catalog authenticates its release record and artifacts.
Clients start with their trusted bootstrap, refresh TUF, then follow authenticated
paths. They do not scrape directory listings or choose the largest filename.

Publisher revisions, component versions, registry revisions, manager sequences and
TUF metadata versions are distinct counters/identities. Renewal can advance TUF
metadata without changing any packages or executable. A publisher revision can
reuse unchanged component versions while changing another component in its snapshot.

Qt determines archive basenames. For example, the tested Elastic snapshot contains
`org.wpilib.elastic/2026.1.2.1meta.7z` and
`org.wpilib.elastic/2026.1.2.1tools.tar.gz`, along with other archives/checksums.
The version is concatenated directly with the archive name. Consumers must use
`release.json`'s file records rather than assume that every component has one
`data.7z` file. Qt compatibility checksums do not replace the signed SHA-256 records.

Mutable publisher `index.json` and authority `registry.json` files are legacy/local
fixture discovery forms, **not production TUF online heads**. The bootstrap's
legacy-compatible registry URL does not require serving an unsigned replacement
for TUF discovery. There is also no unversioned public `tuf/targets/catalog.json`.

## Offline bundle downloads

With the scope-root convention, the human download page is
`<base>/<season>/<channel>/<target>/index.html`. Link to `index.html` explicitly;
automatic directory-index routing is not assumed. The page selects the last
successfully published compatible bundle, with package versions, checksum/size,
permanent links, required upstream downloads and a link to the previous bundle.

The permanent ZIP path is
`bundles/<full-ZIP-SHA256>/<bundle-id>.zip`. The bundle ID has the form
`<season>-<channel>-<target>-<16-hex-selection-id>`; that short selection identity is
**not** the full ZIP hash used in the directory name. `bundle.json` is the signed
publication record, including the pinned registry and selected publisher revisions.

The ZIP contains hosted package archives and authenticated metadata, including its
internal `registry.json` and `bundle-manifest.json`. It does not contain the manager
application. VS Code's external archive bytes are also excluded from the bundle
and both package hosts; the signed download details identify the exact Microsoft
URL, filename, size and SHA-256. For offline use, transfer the manager, package ZIP
and matching Microsoft archive together. An online manager can fetch that exact
Microsoft archive while installing from the bundle.

Only the scope's `index.html` is replaced when a new bundle is advertised. The
permanent bundle page, ZIP and JSON stay immutable. There is no public mutable
`latest.json`; the assembler's local draft of that name is not uploaded. The
current bundle page does not itself provide manager-release discovery or a manager
download link; a user-facing landing page can link separately to the accepted
manager ZIP and the bundle page.

## Manager executables

The implemented HTTP delivery artifact is `manager-application.zip`, at the
immutable sequence/hash path above. The manager TUF catalog's `artifacts.application`
record supplies its relative path, size and hash. There is no generated mutable
`latest.exe`, bare Linux executable URL, DMG, or manager `index.html` in this feed.
Such additional download aliases/pages would need a separate publication step.

| Target | Executable inside `manager-application.zip` |
| --- | --- |
| `windows-x64` | `WPILibManager.exe` |
| `linux-x64` | `wpilib-manager` |
| `macos-x64`, `macos-arm64` | `WPILib Manager.app/Contents/MacOS/wpilib-manager` |

The ZIP also contains `WPILib-LICENSE.txt` with the source offer, WPILib license,
IFW exception and GPL/LGPL texts and, on macOS, the reviewed app-bundle
metadata/resources/signature files. The manager contains its private runtime
assets; users do not download a separate .NET or Qt runtime. macOS production ZIPs
contain the final Developer ID signed/notarized app; Windows Authenticode is deferred.

Adjacent bootstrap, provenance, SBOM, acceptance and source artifacts are
authenticated by the same manager catalog. Downloading `bootstrap.json` from a
server is not sufficient to establish trust in that server. Manager update trust
is pinned independently of package-publisher authority. Publishing a package or
offline bundle does not automatically publish or select a new manager executable.

## Publication, caching and retention

Immutable artifacts and versioned metadata are uploaded and verified on both
hosts before mutable discovery heads advance. Provider updates are not atomic;
a partial publication remains failed and retains its frozen generation for retry.
Automatic client availability fallback changes the transport host while preserving
the same logical repository identity, signatures and rollback history. It does
not relax verification failures or replace signed primary URLs in metadata.

The R2 publisher sets immutable objects to
`Cache-Control: public,max-age=31536000,immutable` and mutable heads to
`no-cache,max-age=0`. Configure equivalent public delivery behavior for Artifactory
and respect appropriate JSON, HTML and archive content types. Avoid long negative
caching during publication. Do not overwrite immutable paths to correct a release;
allocate a new revision/sequence. Do not delete archives simply because they have
left the current catalog; preserve files referenced by retained offline media,
permanent download pages and supported recovery histories.

Main-merge GitHub artifacts are development outputs, not objects automatically
published into this HTTP tree. They contain disposable trust and must be paired
within the same run/target. Package publication requires tag refs; production
manager and offline-bundle activation use their separate protected workflows.

See [coordinated releases](coordinated-releases.md), [TUF](tuf.md),
[offline bundle publication](offline-bundles.md), [manager delivery](manager-delivery.md)
and [replication/storage configuration](ci-signing.md) for the operational contracts.
