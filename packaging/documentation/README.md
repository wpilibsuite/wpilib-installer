# WPILib API documentation packages

The shared recipe packages `org.wpilib.docs.cpp` and `org.wpilib.docs.java` from
**2027.0.0-alpha-8** into the `core` publisher. Both are optional,
independent components with no SDK, compiler or JDK dependency. They own
`documentation/cpp/` and `documentation/java/`; each entry point is `index.html`.

The manifest selects platform-neutral allwpilib Maven documentation archives.
The build fetches `LICENSE.md` and `ThirdPartyNotices.txt` from the reviewed
allwpilib commit or reuses verified cached copies. The documentation recipe
checks both files against `notice_sha256` and copies their original bytes into
both API packages. The lock contains no embedded notice text.
Changing any installed byte requires a reviewed lock and component version.

The C++ snapshot referenced a floating CDN MathJax URL. Normalization replaces
that exact reference with a relative path and adds the runtime directories,
fonts and license from the pinned MathJax **2.7.9** npm archive. Its hash is locked;
no CDN access or user-side dependency installation is needed. The version matches
the upstream Doxygen configuration's MathJax 2 interface. Other HTML, styles,
search data and assets retain their upstream bytes. New producer HTML that changes
the expected references requires recipe review.

Both packages preserve the allwpilib `LICENSE.md` and `ThirdPartyNotices.txt` from
the exact source commit. Java also preserves generated Javadoc's `legal/` files;
C++ includes MathJax's license. These texts are included in signed package license
metadata. Preservation is not a substitute for the production redistribution review.

## Producer inputs

See [build-time inventories](../README.md#build-time-inventories) for the
normalization command, cache policy and generated inputs for the packaging action.

## Acceptance and remaining catalog work

Recipe tests cover real-input equivalence, target-independent payloads, locked
runtime and license verification, atomic failure, file ownership and immutable
versions. `tools/check_documentation.py` scans every generated API HTML page for
missing or escaping local references and rejects external rendering resources.
Ordinary links to external reference sites remain links and need the internet
when followed; they are not rendering dependencies.

For browser acceptance, build `tools/containers/documentation.Dockerfile` and run
its Chromium against a read-only installed tree with Docker `--network none`.
The check loads both entry points and a real C++ equation page through `file://`,
and requires MathJax-generated equation elements in the resulting DOM. Browser
packages are test infrastructure only. No server is required to read the pages.

The [real SDK workflow](../../.github/workflows/package-validation.yml) composes both
packages with the core SDK and native tools on Linux, Windows and both macOS
architectures. Its disposable registry includes an independent documentation
profile. Acceptance installs that profile without a JDK or SDK, checks both entry
points and equation rendering, upgrades the complete installed set, and repeats
the browser checks. It then removes the original installer, bundles and publisher
repositories, removes/reinstalls documentation from retained media, and verifies
the pages again before uninstalling the packages.

Enable this matrix locally with `tools/check_sdk_packages.py prepare --tools-lock
packaging/wpilib-tools-lock.json --docs-lock packaging/wpilib-docs-lock.json
--work build/sdk-check`, followed by the native build and check commands in the
[SDK guide](../sdk/README.md). Linux requires the documentation browser test image;
Windows/macOS use the runner's Chrome or Edge executable under the same outbound
network restriction as the manager. Browsers are acceptance prerequisites, not
installer dependencies. The complete SDK/tools/documentation lifecycle contains
24 checks. Browser smoke checks do not establish every search/navigation
interaction, and a passing development feed is not a production catalog release.

The [static documentation recipes](../static-documentation.md) handle local
navigation, links and search assets for the guide and Python API site.
