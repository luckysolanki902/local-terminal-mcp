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
    target = sys.argv[1]
    assert target in targets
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
    licenses = [
        Path("THIRD_PARTY_NOTICES.md").read_text(),
        (Path(sysconfig.get_path("stdlib")) / "LICENSE.txt").read_text(),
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
    (out / "THIRD_PARTY.txt").write_text("\n\n".join(licenses))
    (out / "README.md").write_text(
        f"# CmdJet for {target}\n\nInstall with `npm install -g cmdjet`.\n"
    )
    with tarfile.open(assets / f"cmdjet-{target}.tar.gz", "w:gz") as tar:
        for f in ("bin", "LICENSE", "THIRD_PARTY.txt"):
            tar.add(out / f, arcname=f)
    shutil.copy("dist/onefile/cmdjet", assets / f"cmdjet-{target}")
    shutil.copy(out / "THIRD_PARTY.txt", assets / f"licenses-{target}.txt")
    stats = {
        kind: json.loads(Path(f"dist/{kind}.json").read_text())
        for kind in ("onefile", "onedir")
    }
    stats["unpacked_bytes"] = sum(
        f.stat().st_size for f in (out / "bin").rglob("*") if f.is_file()
    )
    stats["archive_bytes"] = (assets / f"cmdjet-{target}.tar.gz").stat().st_size
    (assets / f"startup-{target}.json").write_text(json.dumps(stats, indent=2) + "\n")
(out / "package.json").write_text(json.dumps(meta, indent=2) + "\n")
