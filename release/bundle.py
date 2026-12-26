"""Stage a Rust launcher and its private Python fallback for distribution."""

import json
import os
import shutil
import subprocess
from pathlib import Path


def install(directory):
    suffix = ".exe" if os.name == "nt" else ""
    launcher = directory / ("cmdjet" + suffix)
    private = directory / ("cmdjet-python" + suffix)
    if private.exists():
        raise FileExistsError(private)
    launcher.rename(private)
    shutil.copy2(Path("native/target/release") / launcher.name, launcher)


def licenses():
    info = subprocess.check_output(["rustc", "-vV"], text=True)  # noqa: S603,S607
    host = next(
        line.split()[1] for line in info.splitlines() if line.startswith("host:")
    )
    result = subprocess.check_output(  # noqa: S603
        [  # noqa: S607
            "cargo",
            "metadata",
            "--filter-platform",
            host,
            "--locked",
            "--offline",
            "--format-version",
            "1",
        ],
        cwd="native",
    )
    for package in json.loads(result)["packages"]:
        if not package["source"]:
            continue
        root = Path(package["manifest_path"]).parent
        files = sorted(root.glob("LICENSE*"))
        if not files:
            raise ValueError(f"Missing license for {package['name']}")
        for path in files:
            if path.is_file():
                yield (
                    package["name"]
                    + " "
                    + package["version"]
                    + "\n"
                    + path.read_text(encoding="utf-8", errors="replace")
                )


if __name__ == "__main__":
    install(Path("dist/onedir/cmdjet"))
