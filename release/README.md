# Releasing CmdJet

Use a clean checkout and Python 3.13. The CLI, project, server descriptor,
registry package and Git tag must refer to one release. Update the example
versions in README.md and examples/isolated.sh as well.

1. Review the changes and run CI. The Release workflow can be dispatched
   from a branch to build and test without publishing.
2. Tag the tested commit with a version like `v2.0.0` and push that tag.
   [Release](../.github/workflows/release.yml) builds Python, npm, standalone
   executables and compressed runtimes. Linux x64 uses Ubuntu 22.04 and ARM64
   uses Ubuntu 24.04. macOS 15 runners build on both architectures.
   Windows Server 2025 builds x64 standalone executables and bundles.
   npm and Homebrew continue to target Unix.
3. The release waits for the CI matrix and all package jobs. GitHub hosts
   SHA256SUMS and startup JSON. The container job pushes both Linux architectures
   to GHCR. For the first push confirm the package is publicly readable.
4. Configure a PyPI trusted publisher for luckysolanki902/cmdjet,
   release.yml and environment pypi. Enable PYPI_ENABLED in repository variables.
   Successful PyPI publication triggers the official MCP Registry job via GitHub OIDC.
5. To bootstrap npm, verify SHA256SUMS and publish the four platform tarballs
   before cmdjet. Each package needs the release.yml GitHub trusted publisher for
   luckysolanki902/cmdjet. Enable NPM_ENABLED once all five are configured.
   The workflow uses short-lived OIDC credentials. No long-lived tokens are required.
6. The [tap](https://github.com/luckysolanki902/homebrew-tap) checks for
   new releases daily. Run its update workflow to refresh immediately.

## Reproduce native timing

Run on the target OS and architecture. Each result includes process creation,
stdio transport setup and MCP initialization. The second timestamp includes
tools/list and terminal_execute. These fresh-process measurements allow warm
filesystem caches. The first-run value is reported separately.

```sh
python3.13 -m venv .venv
. .venv/bin/activate
pip install . pyinstaller==6.22.3 pyinstaller-hooks-contrib==2026.11
cargo fetch --manifest-path native/Cargo.toml --locked
cargo build --manifest-path native/Cargo.toml --release --locked
release/build.sh onefile
release/build.sh onedir
python release/bundle.py
python release/measure.py dist/onefile/cmdjet dist/onefile.json
python release/measure.py dist/onedir/cmdjet/cmdjet dist/onedir.json
release/build-lite.sh onefile
release/build-lite.sh onedir
python release/measure.py dist/onefile/cmdjet-lite dist/onefile-lite.json
python release/measure.py dist/onedir/cmdjet-lite/cmdjet-lite dist/onedir-lite.json
# Set the matching target, e.g. linux-x64, linux-arm64, darwin-arm64 or darwin-x64.
python release/pack.py linux-x64
```

Keep the unpacked runtime beside the executable. GitHub raw executables
may require `chmod +x` on Unix. Verify checksums against the release before use.
