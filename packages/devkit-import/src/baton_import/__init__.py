"""Turns a devkit handoff repository into firefly baton import records (ADR 0015).

``plan_import(root)`` reads the repository and reports what it holds without a server; ``run_import(client, root,
dry_run=…, identity_map=…)`` sends it to the import API and returns the server's report.
"""

from baton_import.importer import (
    ImportOutcome,
    LocalPlan,
    batches,
    identity_map_for,
    local_machines,
    plan_import,
    run_import,
)
from baton_import.records import ImportRecord

__all__ = [
    "ImportOutcome",
    "ImportRecord",
    "LocalPlan",
    "batches",
    "identity_map_for",
    "local_machines",
    "plan_import",
    "run_import",
]
