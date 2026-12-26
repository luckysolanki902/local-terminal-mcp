"""Prepare npm packages, standalone bundles and usage measurements."""

import importlib.metadata
import json
import os
import platform
import shutil
import sys
import sysconfig
import tarfile
import tomllib
from pathlib import Path

project = tomllib.loads(Path("pyproject.toml").read_text())["project"]
server = json.loads(Path("server.json").read_text())
version = project["version"]
assert version == server["version"] == server["packages"][0]["version"]
assert os.environ.get("RELEASE_TAG", "v" + version) == "v" + version
targets = ["linux-x64", "linux-arm64", "darwin-x64", "darwin-arm64"]
prefix = "@luckysolanki902/cmdjet-"
meta = dict(
    version=version,
    license="MIT",
    homepage=project["urls"]["Homepage"],
    repository={"type": "git", "url": "git+" + project["urls"]["Homepage"] + ".git"},
    bugs=project["urls"]["Issues"],
    description=project["description"],
)
out = Path("dist/package")
out.mkdir(exist_ok=True, parents=True)
assets = Path("dist/assets")
assets.mkdir(exist_ok=True, parents=True)
shutil.copy("LICENSE", out)
if sys.argv[1] == "wrapper":
    meta.update(
        name="cmdjet",
        bin={"cmdjet": "cmdjet.cjs"},
        engines={"node": ">=18"},
        os=["darwin", "linux"],
        cpu=["arm64", "x64"],
        mcpName=server["name"],
        keywords=project["keywords"],
        optionalDependencies={prefix + t: version for t in targets},
    )
    shutil.copy("README.md", out)
    shutil.copy("release/npm/cmdjet.cjs", out)
else:
    from bundle import licenses as rust_licenses

    target = sys.argv[1]
    assert target in [*targets, "win32-x64"]
    system, arch = target.split("-")
    assert sys.platform == system
    assert platform.machine().lower() in (
        ["x86_64", "amd64"] if arch == "x64" else ["aarch64", "arm64"]
    )
    meta.update(
        name=prefix + target,
        os=[system],
        cpu=[arch],
        bin={"cmdjet-native": "bin/cmdjet"},
        description=f"CmdJet runtime for {target}. Install cmdjet.",
    )
    if system == "linux":
        meta["libc"] = ["glibc"]
    root = Path("dist/onedir/cmdjet")
    shutil.copytree(root, out / "bin")
    license_path = Path(sysconfig.get_path("stdlib")) / "LICENSE.txt"
    if not license_path.exists():
        license_path = Path(sys.base_prefix) / "LICENSE.txt"
    licenses = [
        *rust_licenses(),
        Path("THIRD_PARTY_NOTICES.md").read_text(),
        license_path.read_text(encoding="utf-8"),
    ]
    for dist in sorted(
        importlib.metadata.distributions(), key=lambda d: d.name.lower()
    ):
        for file in dist.files or []:
            if ".dist-info/" in str(file) and file.name.lower().startswith(
                ("license", "copying", "notice")
            ):
                licenses.append(
                    f"{dist.name} {dist.version}\n"
                    + file.locate().read_text(errors="replace")
                )
    (out / "THIRD_PARTY.txt").write_text("\n\n".join(licenses), encoding="utf-8")
    (out / "README.md").write_text(
        f"# CmdJet for {target}\n\nInstall with `npm install -g cmdjet`.\n"
    )
    shutil.copy(out / "THIRD_PARTY.txt", assets / f"licenses-{target}.txt")
    suffix = ".exe" if system == "win32" else ""
    shutil.copy(
        Path("native/target/release") / ("cmdjet-native" + suffix),
        assets / ("cmdjet-native-" + target + suffix),
    )
    for flavor in ("", "-lite"):
        program = "cmdjet" + flavor
        key = program + "-" + target
        base = Path("dist/onedir") / program
        archive = assets / (key + ".tar.gz")
        with tarfile.open(archive, "w:gz") as tar:
            tar.add(base, arcname="bin")
            for f in ("LICENSE", "THIRD_PARTY.txt"):
                tar.add(out / f, arcname=f)
        shutil.copy(Path("dist/onefile") / (program + suffix), assets / (key + suffix))
        stats = {
            kind: json.loads(Path(f"dist/{kind}{flavor}.json").read_text())
            for kind in ("onefile", "onedir")
        }
        stats["unpacked_bytes"] = sum(
            f.stat().st_size for f in base.rglob("*") if f.is_file()
        )
        stats["archive_bytes"] = archive.stat().st_size
        report = assets / f"startup{flavor}-{target}.json"
        report.write_text(json.dumps(stats, indent=2) + "\n")
(out / "package.json").write_text(json.dumps(meta, indent=2) + "\n")
