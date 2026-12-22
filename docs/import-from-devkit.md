# Import from devkit

This guide brings a devkit handoff repository into baton, with its ids and history, so your team's projects, work
items, plans, session logs, and lessons continue in baton.

The import only reads the repository: devkit keeps working beside baton until your team switches. Running it again
imports only what changed.

## What the import keeps

| From the handoff repository | In baton |
| --- | --- |
| Projects and their notes; initiatives and their documents | Projects with their handoff notes; initiatives |
| Work items with their history and locks | Work items with the same ids (`T-…`, `F-…`, `B-…`), their changelog, and their state |
| Plans and specs, with every committed version | Plans with the same ids (`P-…`) and every revision |
| Session logs and the operations log | Session lines of each project |
| Lessons, archived ones too | Lessons with the same ids (`L-…`); each waits for a person to confirm it before it reaches the team |
| Delivery policies | Delivery policy documents |
| The hash-chained audit trail of each machine | Audit records, after baton checks each chain with devkit's own algorithm |

It does not import the crew roster, visual captures, presence, lesson usage counts and recall rules, or the files
devkit generates (`PROJECTS.md`, `TASKS.md`, `ACTIVITY.md`); the report lists each with its reason. Secrets in
imported text become `[redacted:<rule>]` before anything leaves your machine.

## Before you begin

- Install the `baton` command with the importer next to it, from a checkout of this repository:

  ```bash
  uv tool install ./packages/cli --with ./packages/sdk --with ./packages/protocol --with ./packages/devkit-import
  ```

- Sign in with `baton login --url https://<your baton>`. You import your own data as a member; an admin imports the
  whole team's.
- Have git on the path: the import reads earlier versions of plans and policies from the repository's history. A
  copied folder without history imports too, with the current versions only.

## 1. See what the import would do

```bash
baton import devkit ~/Development/.handoff --dry-run
```

The dry run reads the repository, asks baton what it would do, and writes nothing. It prints what the repository
holds (`holds 32 records: audit record 6 · delivery policy 1 · initiative 1 · item 4 …`), the files it skips, the
audit chain breaks, the secrets it redacted, and each devkit identity (`user@machine`) with the member it maps to.
Then one line per kind of record says how many baton would create, update, keep unchanged, or skip.

## 2. Map your identity

Each devkit identity without a mapping becomes a placeholder member. Map your own to yourself, and name your device
so baton attributes your sessions to it:

```bash
baton import devkit ~/Development/.handoff --dry-run --map ana@m-a1b2c3d4=me:ana-mbp
```

The identities of other people stay placeholders. An admin merges each placeholder into the real member later, on
the console's **Members** page, with **Merge…**.

## 3. Import

```bash
baton import devkit ~/Development/.handoff --map ana@m-a1b2c3d4=me:ana-mbp
```

The command shows the same plan as the dry run and asks before it writes; `--yes` imports without asking. It ends
with `Imported imp_… in 1 batches.` and the same table of counts.

Run it again whenever devkit has new work: each record carries a stable source id and a version, so a second import
reports every record as unchanged, and a later one applies only what changed.

## Read the report

| Line | What to do |
| --- | --- |
| `lessons: 0 arrive confirmed, 3 wait for a person` | Open **Lessons to confirm** for the project and confirm the lessons the team should get |
| `unmapped identities (placeholder members an admin can merge): …` | Ask an admin to merge each placeholder on the **Members** page |
| `audit chain broken in audit/<identity>/<month>.jsonl at line 2` | baton imported only the records before the first break of that chain; check the file in the handoff repository |
| `not imported: …` | Each line names a record and why baton does not keep it yet |

The exit code tells a script how it went:

| Code | Meaning |
| --- | --- |
| 0 | Imported, or the dry run is done |
| 3 | Imported, but an audit chain broke or baton refused some records: the report lists them |
| 2 | Refused, invalid, or the importer is not installed |
| 5 | baton is unreachable |

## See also

[Command reference: baton import devkit](cli.md#baton-import-devkit) · [Console](console.md) ·
[ADR 0015: the devkit importer](adr/0015-devkit-importer-and-backend-contract.md) ·
[The importer package](../packages/devkit-import/README.md)
