# Import from devkit

This guide brings a devkit handoff repository into baton, with its ids and history, so your team's projects, work
items, plans, session logs, and lessons continue in baton. To import a whole team's repository as an admin, follow
[Import your team's handoff repository](how-to/import-a-teams-handoff-repository.md), which uses the same commands.

The import only reads the repository: devkit keeps working beside baton until your team switches. Running it again
imports only what changed.

## What the import keeps

| From the handoff repository | In baton |
| --- | --- |
| Projects and their notes; initiatives and their documents | Projects with their handoff notes; initiatives |
| Work items with their history and locks | Work items with the same ids (`T-…`, `F-…`, `B-…`), their changelog, and their state |
| Plans and specs, with every committed version | Plans with the same ids (`P-…`) and every revision; an approved plan keeps the approval of the member its changelog's approval entry names, and one whose changelog names nobody arrives as a draft |
| Session logs and the operations log | Session lines of each project |
| Lessons, archived ones too | Lessons with the same ids (`L-…`); [your own arrive confirmed](#which-lessons-arrive-confirmed), and the others wait for a person to confirm them |
| Delivery policies | Delivery policy documents |
| The hash-chained audit trail of each machine | Audit records of the machines mapped to you, after baton checks each chain with devkit's own algorithm; a record it could not check arrives [not verified by baton](#audit-records-baton-could-not-verify) |

It does not import the crew roster, visual captures, presence, lesson usage counts and recall rules, or the files
devkit generates (`PROJECTS.md`, `TASKS.md`, `ACTIVITY.md`); the report lists each with its reason. Secrets in
imported text become `[redacted:<rule>]` before anything leaves your machine.

## Before you begin

- Install the `baton` command as [Install the clients](how-to/install-the-clients.md) shows; every install includes
  the importer. On macOS or Linux:

  ```bash
  curl --proto '=https' --tlsv1.2 -fsSL https://github.com/fireflysoftwaresolutions/firefly-baton/releases/latest/download/install.sh | sh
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

The machine you run the import on maps to you without `--map`: every name devkit gave it, its machine id
(`ana@m-a1b2c3d4`) and the hostnames it carried, as devkit's `~/.local/state/devkit/machine.json` keeps them. Use
`--map` for any other identity, such as another machine of yours (`--map ana@m-s9jn9xnz=me`), and to name your
device so baton attributes your sessions to it:

```bash
baton import devkit ~/Development/.handoff --dry-run --map ana@m-a1b2c3d4=me:ana-mbp
```

Each other devkit identity without a mapping becomes a placeholder member. An admin merges each placeholder into the
real member later, on the console's **Members** page, with **Merge…**.

A shared handoff repository holds the audit trail of every machine of the team. baton imports a trail only for the
member mapped to its machine, so the import leaves every other trail out and says so:

```text
the audit trail of ben@m-e5f6g7h8 is not sent (1 record): the identity map names no member for it; its member's own import sends it, or an admin's that maps it
```

A break in a trail left out does not make the import exit 3. An admin who imports for the team maps each member's
machines to that member, and each trail is imported for its member; the journal names the admin as the one who
imported them.

## 3. Import

```bash
baton import devkit ~/Development/.handoff --map ana@m-a1b2c3d4=me:ana-mbp
```

The command shows the same plan as the dry run and asks before it writes; `--yes` imports without asking. While it
runs, it prints one line per batch of up to 500 records (`batch 1 of 3: 500 records`). It ends with
`Imported imp_… in 3 batches.` and the same table of counts.

Run it again whenever devkit has new work: each record carries a stable source id and a version, so a second import
reports every record as unchanged, and a later one applies only what changed.

## If the import stops

An import that stops part way stays open, and what its batches applied stays in baton. It stops when you press
Ctrl-C, when the connection drops, or when baton answers with an error. After Ctrl-C, the command exits with code 130
and says how far it got:

```text
baton: the import imp_01mafnmbw0e3d9zvqryzb3kf24 stopped after 1 batch; what baton took stays, and the same command resumes it.
```

Run the same command again: it resumes that import, even after devkit has committed new work to the repository since.

```text
  read 1132 records from the handoff repository
  resuming imp_01mafnmbw0e3d9zvqryzb3kf24 (started 2026-12-22T20:03:37.482243Z, 500 records counted)
  batch 1 of 3: 500 records
```

The records the stopped run already applied count as unchanged, and the final report counts the records of both
runs. A dry run keeps nothing to resume from, so the
command ends a stopped dry run of yours and starts a new one; it says `abandoning the stopped dry run imp_…`.

A resumed import keeps the identity map it opened with. If the new run maps a trail the first did not, baton stops
it with `409 import-chain-broken`: "the machine it comes from is not in the identity map." End it with
`baton import abandon <imp_ id>`, then run the command again.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="images/diagrams/import-lifecycle-dark.svg">
  <img src="images/diagrams/import-lifecycle-light.svg" alt="baton import devkit opens an import, one per organization. A run that stops leaves it open with what it applied, and the same command resumes it. It ends completed when every batch is sent, or abandoned when its starter or an admin runs baton import abandon." width="100%">
</picture>

### When someone else's import is open

An organization has one open import at a time. While another member's import is open, your command changes nothing
and exits with code 3:

```text
baton: Ana María López's import is open in this organization; the member who started it or an admin can end it.
baton: nothing was imported. It must complete first, or its starter or an admin ends it with baton import abandon <its imp_ id>; then run this command again.
```

Who learns what about the open import:

| You are | You see |
| --- | --- |
| Any member who runs an import | Who started the open import, and whether it is a dry run |
| The member who started it, or an admin | Also its id, in the second line: `baton import abandon imp_01mafnq9aqeqr8vwk68cee34dc` |

Ask the member who started it to finish it with their own command, or to end it.

### End an import nobody finishes

End an import you do not plan to finish, such as one started from the wrong folder, so that the organization can
import again:

```bash
baton import abandon imp_01mafnq9aqeqr8vwk68cee34dc
```

```text
Abandoned imp_01mafnq9aqeqr8vwk68cee34dc: what its batches applied stays, and a new import can open.
```

What its batches applied stays in baton, and its report is kept. You end your own imports with this command. An
admin ends another member's import with the admin token, which lasts one hour:

```bash
baton login --admin
baton import abandon imp_01mafnq9aqeqr8vwk68cee34dc --admin
```

| Code | Meaning |
| --- | --- |
| 0 | Ended |
| 3 | The import had already ended, completed or abandoned; nothing changed |
| 4 | No open import with that id that you started: the line names the admin command |

## Which lessons arrive confirmed

A lesson reaches the team's agents only after a person confirms it. The import confirms one kind for you, the lessons
you recorded yourself:

| Lesson in the handoff repository | After the import |
| --- | --- |
| Recorded by you: its devkit author maps to you | Confirmed by you, and shared at once |
| Recorded by an agent for you: devkit names a role before your identity, as in `Senior engineer (Neo) · claude:1a2b3c4d-5e6 · ana@m-a1b2c3d4` | Recorded by you, and waits for a person to confirm it |
| Recorded by anyone else, or by an identity that stays a placeholder | Waits for a person to confirm it |

The report says whom they reach:

```text
1 lesson arrives confirmed: the agents of everyone in Billing (5 people) get it when their work matches.
2 wait for confirmation: 1 reaches only its author's agents until then, and 1 belongs to a placeholder and reaches no one yet.
```

With `--json`, `report.lessons` holds the same counts: `confirmed`, `reach` (`people`, `projects`, `organization`),
and `waiting` (`author_only`, `placeholder`). Lessons an agent recorded wait so that a person reads them before they
reach colleagues. You confirm them all at once in the console: open the project's
**Project settings**, then **Agent lessons**, choose **Imported** and yourself as the author, and select
**Confirm all**. Contributors and maintainers of the project can confirm.

## Audit records baton could not verify

devkit keeps a hash-chained audit trail on each machine. baton checks each audit record again as it arrives: it
computes the record's hash, and it checks the link to the record before it. A record that fails a check is never
imported: the importer sends no record past a chain break it finds, and the report names the break; baton refuses
any batch with a record that fails its own check. A record whose check baton could not make is imported marked
**not verified by baton**:

- **Its hash:** devkit cleaned the record when it published it, for example to remove a secret, so the record's hash
  covers the copy on its machine, not the one in the repository.
- **Its link:** the record comes after a day devkit held back, devkit itself could not check the link, or the import
  holds no record before it in its chain.

A record not verified by baton is kept as history only. Its journal entry, `imported.audit_record`, has
`hash_checked` or `link_checked` set to false, its trust stays `imported`, and baton never uses it as the source of a
lesson or a decision. The report counts the records of this run:

```text
audit records baton could not verify: 1, imported marked as not verified (--refuse-unverified refuses them)
```

A dry run counts these records too, so you can decide before you import. To keep them out of baton instead, add
`--refuse-unverified`: baton then refuses the batch that holds the first one, and the command stops with code 3:

```text
baton: Conflict: An audit record cannot be verified by baton, and this import refuses unverified records (import imp_01mafnmbw0e3d9zvqryzb3kf24).
baton: the import imp_01mafnmbw0e3d9zvqryzb3kf24 stopped after 1 batch and stays open, and the same command would meet the same record. Run baton import abandon imp_01mafnmbw0e3d9zvqryzb3kf24 to end it, then run this command again without --refuse-unverified.
```

The refused import stays open with what its earlier batches applied, so end it by the id these lines name before you
import again. `--json` gives the same id as `import_id`.

Try the flag with `--dry-run` first. A dry run with the flag stops where the import would, and the next run ends that
stopped dry run for you.

## Read the report

| Line | What to do |
| --- | --- |
| `1 lesson arrives confirmed: …` and `2 wait for confirmation: …` | Confirm the waiting lessons in the console; see [Which lessons arrive confirmed](#which-lessons-arrive-confirmed) |
| `the audit trail of <identity> is not sent (N records): …` | A colleague's machine: nothing to do; their own import, or an admin's whose map names them, sends it. Another machine of yours: run the import there too, or add `--map <identity>=me` |
| `unmapped identities (placeholder members an admin can merge): …` | Ask an admin to merge each placeholder on the **Members** page |
| `secrets redacted: 3`, then `github-pat in projects/globex/billing.md (note:globex/billing): redacted on this machine, never sent` | Nothing to do: the importer replaced the token with `[redacted:github-pat]` before it sent the note, so only the rule's name reached baton |
| `… baton found it and stored it redacted, but it left this machine: replace it` | Replace that secret where it was issued (revoke the token, rotate the key): baton stored only the rule's name, but the value reached it |
| `2 more the report does not name` | The report names the first 2000 secrets; `report.secrets_redacted` in `--json` counts every one |
| `audit records baton could not verify: 1, …` | Read [Audit records baton could not verify](#audit-records-baton-could-not-verify), and keep the count with your import's records |
| `audit chain broken in audit/<identity>/<month>.jsonl at line 2` | baton imported only the records before the first break of that chain; check the file in the handoff repository |
| `P-…: imported as a draft: devkit names nobody who approved version 2` | The plan was imported; devkit's changelog names nobody who approved that version, so approve it again in baton |
| `not imported: …` | Each line names a record and why baton does not keep it yet |

With `--json`, the command prints the report's fields, such as `report.unverified_audit_records`, or
`report.secrets`, which names the file, record, rule and side of each secret and never its value.

The exit code tells a script how it went:

| Code | Meaning |
| --- | --- |
| 0 | Imported, or the dry run is done |
| 3 | Imported, but an audit chain broke or baton refused some records, and the report lists them; or another import is open, and nothing was imported |
| 2 | Refused, invalid, or the importer is not installed |
| 5 | baton is unreachable |
| 130 | You pressed Ctrl-C; the same command resumes the import |

## See also

[Import your team's handoff repository](how-to/import-a-teams-handoff-repository.md) ·
[Command reference: baton import devkit](cli.md#baton-import-devkit) ·
[baton import abandon](cli.md#baton-import-abandon) · [Console](console.md) ·
[ADR 0015: the devkit importer](adr/0015-devkit-importer-and-backend-contract.md) ·
[ADR 0030: imported lessons](adr/0030-console-only-flows-and-imported-lesson-confirmation.md) ·
[The importer package](../packages/devkit-import/README.md)
