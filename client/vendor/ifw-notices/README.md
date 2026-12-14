# Qt Installer Framework source notices

These original files come from the official IFW 4.11.1 source archive identified
by URL and SHA-256 in `source-lock.json`. Its `.tag` records the source commit.
The build checks the actual `installerbase --version` version and source commit
before using these notices, and verifies every checked-in notice's original bytes.

The locked macOS universal IFW 4.11.0 binary uses upstream commit
`e60b898e66bdf7b9668494458ebf9a8cd3d2f085`, which enables the universal macOS 14
build. `platform_sources.Darwin` binds its exact source archive separately. Every
retained notice was also verified byte-for-byte against that archive; the same
notice files apply to both pinned source trees.

All top-level source licenses, the installer distribution's combined license,
libarchive's copying notice and KDTools' license are retained. Inclusion records
the source distribution; it does not assert that every offered license applies
to every delivered file. The inventory also records the actual binary's Qt and
compression-library version output.

On Windows, the inventory additionally retains original zlib 1.4, XZ 5.8.4
and bzip2 1.0.8 notices from their hash-pinned upstream source archives. The
collector checks the actual worker's reported compression versions before using
those notices. Linux has exact Ubuntu source-package mappings for the bundled
libraries; macOS uses OS compression dylibs. These original source notices do not
establish whether the binary supplier applied additional source modifications.

This is partial attribution. The Qt framework and complete native dependency
inventory, corresponding-source distribution and any required relinking materials
remain separate release work. The original source archive is not embedded in the
manager. Do not mark the SBOM or release obligation inventory complete from these
files alone.
