# Static user guide and Python API documentation

The direct producer pins the December 24, 2026 Read the Docs ZIP for guide version
`2027.1.1.0`. The upstream URL tracks the latest build. If the bytes change, review
the ZIP, update its size and SHA-256 on every target, and regenerate the complete
normalized file inventory under a new component version. The unchanged Python API
documentation retains package version `2027.0.8.1`.

`wpilib-static-docs-lock.json` pins site provenance, notices, MathJax inputs
and normalized content digests. The platform-neutral payloads are identical on all four
supported native targets. They are independently published as
`org.wpilib.docs.guide` (`frc-docs`) and `org.wpilib.docs.python` (`robotpy`), with
no SDK, Python runtime or RobotPy workload dependency. Changes to payloads
or signed metadata require a new component version.

The recipe imports the original guide and Python API sites into
`documentation/guide/` and `documentation/python/`. It retains the source HTML,
images, local search data and notices, with these reviewed changes:

- Replace CDN equation loaders with hash-pinned local MathJax 3 (guide) and
  MathJax 4 plus its local font assets (Python API).
- Replace embedded remote videos with explicit online links.
- Repair the guide's server-root links for local browsing; older online guide
  versions remain explicit external links.
- Keep the names of native Python extension modules whose source pages were
  absent from the archive, while removing their broken source links.

The lock records exact replacement counts and normalized digests. Unexpected
source changes, escaping links, runtime collisions and mismatched archives fail
before promoting an output. The font package's declared Apache-2.0 metadata is
retained alongside the full Apache license text distributed with MathJax; the
published font archive itself omits a standalone license file.

See [build-time inventories](README.md#build-time-inventories) for the
normalization command, cache policy and generated inputs for the packaging action.

Use `--family guide` or `--family python` for the two independent publishers.

`tools/check_static_documentation.py` audits local links and rendering resources,
then checks local search and equations in Chromium/Edge. Invoke it inside the
platform's offline acceptance isolation; the script does not establish isolation
itself. The SDK native workflow includes all four documentation components in
its independent documentation install, SDK upgrade, retained-cache removal and
reinstallation checks. The guide/Python sites retain their selected versions in
both SDK bundles.

Local recipe checks cover producer normalization and all four target specs.
Historical alpha-8 import and normalization agree byte for byte. Linux browser checks
with networking disabled cover 333 guide pages and 700 Python API pages, local
search and representative equations. Eleven Linux native checks also pass with Docker networking disabled: independent
installation, browser rendering, retained-cache removal/reinstallation after
deleting original media, and uninstall preserving a personal file. Cross-platform
installation and browser acceptance must pass on the final committed code before claiming release coverage.
