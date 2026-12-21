# `firefly-baton-devkit-import`

`firefly-baton-devkit-import` reads a devkit handoff repository and turns it into import records for the firefly baton
import API, so a team can move its devkit history into baton without losing it. It imports:

- projects and their notes, initiatives and their documents;
- work items with their history and locks;
- plans and specs, with every committed version;
- session logs, the operations log, and lessons (archived ones too);
- delivery policies and the hash-chained audit trail.

It only reads the repository; devkit keeps working beside baton until the team switches.

## Requirements

- Python 3.11 or later, on macOS, Windows, and Linux.
- `firefly-baton-sdk` and `firefly-baton-protocol`.
- git, to read earlier versions of plans and policies (optional: a copied folder imports without them).

## Use

```python
from pathlib import Path

from baton_import import plan_import, run_import
from baton_sdk import BatonClient

root = Path("~/Development/.handoff").expanduser()
plan = plan_import(root)  # no server: what the files hold
print(plan.summary())  # records per kind, skipped files, chain breaks, identities

with BatonClient("https://baton.example.com", token) as client:
    dry = run_import(client, root, dry_run=True, identity_map={"ana@m-a1b2c3d4": {"member": "mbr_…"}})
    done = run_import(client, root, dry_run=False, identity_map={"ana@m-a1b2c3d4": {"member": "mbr_…"}})
```

The CLI wraps it: `baton import devkit <path> [--dry-run]`.

- **Idempotent.** Each record has a stable source id (a devkit id, a project key, an initiative slug, the digest of
  an immutable log line, an audit record's hash) and a version, so a second import changes nothing and a later one
  applies only what changed.
- **Verified.** Each machine's audit chain is checked with devkit's own algorithm first; only the records before a
  chain's first break are sent, and the server checks them again.
- **Redacted.** Secrets in imported text become `[redacted:<rule>]` before anything leaves the machine.
- **Not imported**, each reported with its reason: the crew roster (D14), visual captures, presence, lesson usage
  counts and recall rules, and the files devkit generates (`PROJECTS.md`, `TASKS.md`, `ACTIVITY.md`).

## Tests

`uv run pytest packages/devkit-import`. The fixture repository under `tests/fixtures/handoff` is written by
`tests/fixtures/make_handoff.py`; its people, projects and text are invented.

## See also

[The devkit importer (ADR 0015)](https://github.com/fireflysoftwaresolutions/firefly-baton/blob/main/docs/adr/0015-devkit-importer-and-backend-contract.md) ·
[Repository layout](https://github.com/fireflysoftwaresolutions/firefly-baton/blob/main/docs/architecture/layout.md)
