"""Compare fresh processes with the independently released Lite runtime."""

import asyncio
import hashlib
import json
import math
import os
import statistics
import sys
import tarfile
import tempfile
from pathlib import Path

from measure import sample


def metrics(rows):
    ready, command = zip(*rows, strict=True)
    return {
        "first_ready_ms": ready[0],
        "median_ready_ms": statistics.median(ready),
        "p95_ready_ms": sorted(ready)[math.ceil(0.95 * len(rows)) - 1],
        "median_command_ms": statistics.median(command),
        "samples_ready_command_ms": rows,
    }


async def run(target, baseline, output, count=21):
    ext = ".exe" if os.name == "nt" else ""
    binary = Path("native/target/release") / ("cmdjet-native" + ext)
    name = "cmdjet-lite-" + target
    archive = baseline / (name + ".tar.gz")
    report = baseline / ("startup-lite-" + target + ".json")
    checks = dict(
        reversed(line.split())
        for line in (baseline / "SHA256SUMS").read_text().splitlines()
    )
    for path in (archive, report):
        if hashlib.sha256(path.read_bytes()).hexdigest() != checks[path.name]:
            raise ValueError("baseline digest mismatch")
    results = [[], []]
    with tempfile.TemporaryDirectory() as tmp:
        with tarfile.open(archive) as tar:
            tar.extractall(tmp, filter="data")
        executables = [Path(tmp) / "bin" / ("cmdjet-lite" + ext), binary]
        for i in range(count):
            for idx in (i % 2, 1 - i % 2):
                results[idx].append(await sample(executables[idx]))
    data = {
        "target": target,
        "pairs": count,
        "lite_2_1": metrics(results[0]),
        "rust_2_2": metrics(results[1]),
        "lite_bundle_download_bytes": archive.stat().st_size,
        "lite_single_bytes": json.loads(report.read_text())["onefile"]["bytes"],
        "native_bytes": binary.stat().st_size,
        "native_sha256": hashlib.sha256(binary.read_bytes()).hexdigest(),
    }
    output.write_text(json.dumps(data, indent=2) + "\n")
    print(json.dumps(data))
    if data["native_bytes"] >= 5_000_000:
        raise ValueError("native binary exceeds size target")
    if data["rust_2_2"]["median_ready_ms"] >= 30:
        print("::warning::Median MCP startup exceeded 30 ms")


if __name__ == "__main__":
    asyncio.run(run(sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3])))
