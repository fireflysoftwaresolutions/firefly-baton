# Import your team's handoff repository

This guide takes a team's devkit handoff repository into baton in one import, with every person's identity mapped,
and shows how to check the result. It is for the admin who runs the import, whatever the team's work is: research,
writing, data analysis, or code. [Import from devkit](../import-from-devkit.md) explains each line the command prints.

## Before you begin

- Install the `baton` command with its importer, as in
  [Import from devkit](../import-from-devkit.md#before-you-begin), and sign in with
  `baton login --url https://<your baton>`.
- Be an admin of the organization. Mapping other people's identities needs the admin token, which lasts one hour.
- Have the team's handoff repository on your machine, with its git history. This guide uses
  `~/Development/.handoff`.
- Tell the team when you start. An organization has one open import at a time: while yours is open, anyone else's
  import stops and names you.

## 1. List the identities in the repository

Run a dry run without any mapping. It reads the repository, asks baton what it would do, and writes nothing:

```bash
baton import devkit ~/Development/.handoff --dry-run
```

Before the counts, it lists every devkit identity, a `user@machine` string, and what it would become:

```text
identities:
ana@m-a1b2c3d4  ->  a placeholder member
ben@m-e5f6g7h8  ->  a placeholder member
```

Write down the person behind each identity. A person who used devkit on two machines has two identities.

## 2. Map everyone and check the plan

Get the admin token, then run the dry run again with one `--map` per identity. Name each person by their email, and
optionally the device's name after a colon:

```bash
baton login --admin
baton import devkit ~/Development/.handoff --dry-run \
  --map ana@m-a1b2c3d4=ana@acme.example:ana-mbp \
  --map ben@m-e5f6g7h8=ben@acme.example:ben-xps
```

Each identity now maps to a member id, and the table says what baton would create, update, or keep unchanged. Read
the lines under the table before you import:

```text
3 wait for confirmation: 3 reach only their author's agents until then.
audit records baton could not verify: 1, imported marked as not verified (--refuse-unverified refuses them)
```

With identities left unmapped, the lessons line also says how many `belong to a placeholder and reach no one yet`.

Your team's lessons wait for a person to confirm them; only lessons you recorded yourself arrive confirmed. An audit
record not verified by baton is kept as history only. To learn whether your team would rather keep such records out,
run the same dry run with `--refuse-unverified`: if it stops with `An audit record cannot be verified by baton`, an
import with the flag would stop there too. [Import from devkit](../import-from-devkit.md#read-the-report) explains
each line.

An identity you leave out becomes a placeholder member, which you can merge into the right member later. Its
machine's audit trail is not sent: the command says `the audit trail of <identity> is not sent (N records)`, and
that member's own import, or a later one of yours that maps it, brings it in.

## 3. Import

Run the same command without `--dry-run`, and answer `y` when it asks `Import it now? [y/N]`:

```bash
baton import devkit ~/Development/.handoff \
  --map ana@m-a1b2c3d4=ana@acme.example:ana-mbp \
  --map ben@m-e5f6g7h8=ben@acme.example:ben-xps
```

It prints a line for each batch of up to 500 records:

```text
  read 1132 records from the handoff repository
  batch 1 of 3: 500 records
  batch 2 of 3: 500 records
  batch 3 of 3: 132 records
```

It ends with `Imported imp_… in 3 batches.` and the table of counts.

## 4. If the import stops, run the same command

The import stops if you press Ctrl-C, the connection drops, or baton answers with an error. What its batches applied
stays in baton, and the import stays open:

```text
baton: the import imp_01mafnmbw0e3d9zvqryzb3kf24 stopped after 1 batch; what baton took stays, and the same command resumes it.
```

Run the command of step 3 again, even if devkit committed new work in the meantime. It resumes your import, and the
records already applied count as unchanged:

```text
  resuming imp_01mafnmbw0e3d9zvqryzb3kf24 (started 2026-12-22T20:03:37.482243Z, 500 records counted)
```

If the admin token expired, the command says so before it sends anything:

```text
baton: this needs an admin token, which lasts one hour: run baton login --admin, then run the command again
```

If you decide not to finish the import, end it with the id from the `resuming` line, so that the organization can
import again:

```bash
baton import abandon imp_01mafnmbw0e3d9zvqryzb3kf24
```

If someone else's import is open, your command changes nothing, and names them and the id of their import:

```text
baton: Ana María López's import is open in this organization; the member who started it or an admin can end it.
baton: nothing was imported. It must complete first, or its starter or an admin ends it with baton import abandon imp_01mafnq9aqeqr8vwk68cee34dc; then run this command again.
```

Ask them to finish it. End it yourself, with `baton import abandon <imp_ id> --admin`, only when they do not plan to
finish it.

## 5. Check the report

When the command ends, read the lines under the table of counts:

1. **Audit records baton could not verify.** The line
   `audit records baton could not verify: 1, imported marked as not verified (--refuse-unverified refuses them)`
   gives their number. Keep it with the import's id, for whoever audits the team's history later. The count belongs
   to this import: a later run reports these records as unchanged, and counts none of them again.
2. **Lessons that wait.** Each person, or any contributor of the project, confirms them in the console: open the
   project's **Project settings**, then **Agent lessons**, choose **Imported** and the author, and select
   **Confirm all**.
3. **Placeholders.** Merge each `unmapped identities` entry into its member on the console's **Members** page, with
   **Merge…**.
4. **Chain breaks and records not imported.** Each `audit chain broken in …` and `not imported: …` line names a file
   or a record; [Import from devkit](../import-from-devkit.md#read-the-report) says what to do about each.

To keep the whole report, run the import with `--json --yes` and save its standard output: the field
`report.unverified_audit_records` holds the count.

The exit code is 0 when everything was imported, and 3 when an audit chain broke or baton refused some records.

## See also

[Import from devkit](../import-from-devkit.md) · [Command reference: baton import devkit](../cli.md#baton-import-devkit)
· [baton import abandon](../cli.md#baton-import-abandon) · [Console](../console.md)
