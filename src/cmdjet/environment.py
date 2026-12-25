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
