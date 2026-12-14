# Static user guide and Python API documentation

The direct producer pins the December 14, 2026 Read the Docs ZIP for guide version
`2027.0.8.3`. The upstream URL tracks the latest build. If the bytes change, review
the ZIP, update its size and SHA-256 on every target, and regenerate the complete
normalized file inventory under a new component version. Keep the Python API
documentation at the alpha-8 baseline.

`wpilib-static-docs-lock.json` pins the released alpha-8 Linux installer archive,
its inner artifacts archive, source notices, local MathJax inputs and the complete
normalized file inventory. The platform-neutral payloads are identical on all four
supported native targets. They are independently published as
`org.wpilib.docs.guide` (`frc-docs`) and `org.wpilib.docs.python` (`robotpy`), with
no SDK, Python runtime or RobotPy workload dependency. Both initially use numeric
component version `2027.0.8.1`; payload or signed metadata changes require a new
component version.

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

The lock records exact replacement counts and every resulting file. Unexpected
source changes, escaping links, runtime collisions and mismatched archives fail
before promoting an output. The font package's declared Apache-2.0 metadata is
retained alongside the full Apache license text distributed with MathJax; the
published font archive itself omits a standalone license file.

```sh
python -m installer_tooling.static_documentation import-legacy \
  --release v2027.0.0-alpha-8 --kind guide --output build/guide-inputs
python -m installer_tooling.static_documentation package \
  --release v2027.0.0-alpha-8 --kind guide --target linux-x64 \
  --inputs build/guide-inputs --revision 1 --output build/guide-release \
  --release-tar build/guide-handoff/release.tar
```

Use `--kind python` for Python API docs. `--archive` accepts a local original
installer after verifying it against the lock; `--offline` requires all other
inputs in the content-addressed cache. Producer CI runs `normalize --inputs`
against the site's generated root (containing `index.html`), then uses the same
`package` command or the `package-static-documentation` composite action. Pass an
immutable `--source-revision` for producer provenance. Each handoff is a complete
independent publisher release; it is not composed into the core publisher.

`tools/check_static_documentation.py` audits local links and rendering resources,
then checks local search and equations in Chromium/Edge. Invoke it inside the
platform's offline acceptance isolation; the script does not establish isolation
itself. The SDK native workflow includes all four documentation components in
its independent documentation install, SDK upgrade, retained-cache removal and
reinstallation checks. The guide/Python sites stay at their alpha-8 versions in
both SDK bundles; this does not claim an alpha-7 guide/Python upgrade pair.

Local recipe checks cover legacy/producer equivalence and all four target specs.
Real alpha-8 import and normalization agree byte for byte. Linux browser checks
with networking disabled cover 333 guide pages and 700 Python API pages, local
search and representative equations. Eleven Linux native checks also pass with Docker networking disabled: independent
installation, browser rendering, retained-cache removal/reinstallation after
deleting original media, and uninstall preserving a personal file. Cross-platform
installation and browser acceptance must pass on the final committed code before claiming release coverage.
