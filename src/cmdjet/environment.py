"""Restrict credentials inherited by local child processes."""

import os


def child_env():
    keys = (
        "PATH",
        "HOME",
        "USER",
        "LANG",
        "LC_ALL",
        "LC_CTYPE",
        "TMPDIR",
        "TEMP",
        "TMP",
        "SYSTEMROOT",
        "VIRTUAL_ENV",
        "TERM",
        "TZ",
        "CARGO_HOME",
        "RUSTUP_HOME",
    )
    return {
        **{k: os.environ[k] for k in keys if k in os.environ},
        "GIT_TERMINAL_PROMPT": "0",
        "NO_COLOR": "1",
    }


def resolve_program(argv):
    """Only launch native executables from absolute Windows PATH entries."""
    if os.name != "nt":
        return
    from pathlib import Path

    from .policy import PolicyError

    name = argv[0]
    if not name or any(c in name for c in "/\\:"):
        raise PolicyError("expected a bare program name")
    if not name.lower().endswith(".exe"):
        name += ".exe"
    for entry in os.get_exec_path():
        directory = Path(entry.strip('"'))
        if directory.is_absolute() and (directory / name).is_file():
            argv[0] = str(directory / name)
            return
    raise PolicyError(f"program {name!r} not found on PATH")
