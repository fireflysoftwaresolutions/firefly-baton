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
    me = "mbr_…"  # the member running the import: this machine's devkit identities map to them
    dry = run_import(client, root, dry_run=True, member=me)
    done = run_import(client, root, dry_run=False, member=me)
```

`identity_map` maps any other identity, such as `{"ben@m-e5f6g7h8": {"member": "mbr_…"}}`; a map that names
another member needs an admin token with a recent sign-in. The CLI wraps it: `baton import devkit <path> [--dry-run]`.

- **Idempotent.** Each record has a stable source id (a devkit id, a project key, an initiative slug, the digest of
  an immutable log line, an audit record's hash) and a version, so a second import changes nothing and a later one
  applies only what changed.
- **Verified.** Each machine's audit chain is checked with devkit's own algorithm first; only the records before a
  chain's first break are sent, and the server checks them again.
- **Each member's own audit trail.** A shared handoff repository keeps each machine's audit trail in its own folder,
  `audit/<user>@<machine>`, and baton imports a trail only for the member the identity map names for that folder: a
  batch that holds any other trail is refused whole. The importer sends only the trails of the folders the map
  names. With `member`, every name devkit gave the machine the import runs on maps to that member: its machine id and
  the hostnames it carried, read from devkit's `~/.local/state/devkit/machine.json` (`local_machines()`). Every other
  trail is left out, with a progress line and an entry of `outcome.local["audit_trails_not_sent"]`:

  ```text
  the audit trail of ben@m-e5f6g7h8 is not sent (1 record): the identity map names no member for it; its member's own import sends it, or an admin's that maps it
  ```

- **Redacted.** Secrets in imported text become `[redacted:<rule>]` before anything leaves the machine.
- **Not imported**, each reported with its reason: the crew roster (D14), visual captures, presence, lesson usage
  counts and recall rules, and the files devkit generates (`PROJECTS.md`, `TASKS.md`, `ACTIVITY.md`).

## When an audit trail is left out

| You see | What to do |
| --- | --- |
| `the audit trail of <you>@<another machine> is not sent` | Run the import on that machine too, or map it to yourself: `identity_map={"<you>@<machine>": {"member": me}}` (`--map <you>@<machine>=me`) |
| `the audit trail of <a colleague's machine> is not sent` | Nothing: it is your colleague's to import, or an admin's, whose map names them |
| `409 import-chain-broken`: "the machine it comes from is not in the identity map" | A run resumed an open import that opened with another map, which it keeps. End it with `baton import abandon <imp_ id>`, then run the import again |

## Tests

`uv run pytest packages/devkit-import`. The fixture repository under `tests/fixtures/handoff` is written by
`tests/fixtures/make_handoff.py`; its people, projects and text are invented.

## See also

[The devkit importer (ADR 0015)](https://github.com/fireflysoftwaresolutions/firefly-baton/blob/main/docs/adr/0015-devkit-importer-and-backend-contract.md) ·
[Repository layout](https://github.com/fireflysoftwaresolutions/firefly-baton/blob/main/docs/architecture/layout.md)
