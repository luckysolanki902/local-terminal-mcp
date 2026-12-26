"""Regenerate compact help from the canonical validation models."""

import json
from pathlib import Path

from cmdjet.compact import Execute, Manage, Observe, Plan
from cmdjet.policy import DEFAULT_ALLOWED_COMMANDS

schemas = {
    topic: model.model_json_schema()
    for topic, model in [
        ("execute", Execute),
        ("observe", Observe),
        ("manage", Manage),
        ("plan", Plan),
    ]
}
m = schemas["manage"]["properties"]["op"]
m["enum"] = [
    "list",
    "cancel",
    "plan",
    "stop_plan",
    "reserve",
    "release",
    "leases",
    "watch",
    "forget",
]
schemas["execute"]["properties"]["interactive"] = {"const": False, "default": False}
Path("native/src/schemas.json").write_text(
    json.dumps(schemas, sort_keys=True, indent=2) + "\n", encoding="utf8"
)

Path("native/src/default_commands.txt").write_text(
    ",".join(sorted(DEFAULT_ALLOWED_COMMANDS)) + "\n"
)
