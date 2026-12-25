from __future__ import annotations

from .allowlist import DynamicAllowlist
from .approvals import (
    Approver,
    AutoDenyApprover,
    FileApprovalQueue,
    TTYApprover,
)
from .config import ServerConfig


def build_store(config: ServerConfig) -> DynamicAllowlist | None:
    """The persistent allowlist that 'always allow' appends to, if configured."""
    if config.allowlist_file:
        return DynamicAllowlist(config.allowlist_file)
    return None


def build_approver(config: ServerConfig) -> Approver:
    """Build the approver for commands not on the allowlist."""
    if config.approval_mode == "tty":
        return TTYApprover()
    if config.approval_mode == "file":
        assert config.approvals_dir is not None  # ensured by config.validate()
        return FileApprovalQueue(config.approvals_dir, config.approval_timeout)
    return AutoDenyApprover()
