# A restore is needed

Use this runbook when the database host or its data is lost, or the data must go back to a moment before damage.

## Detection

- The incident: a lost host, a corrupted database, or a change that must be undone (journal verification failed).

## Impact

- baton is down for changes until the restore ends; the targets are a recovery point of 5 minutes and a recovery
  time of 1 hour.
- Changes after the recovery point are lost on the server; clients' buffers replay what they still hold.

## Steps

1. Keep the replicas stopped, so nothing writes to a half-restored database.
2. On a new PostgreSQL 17 host, restore the latest base backup and replay the archived WAL with your backup tool
   (pgBackRest `restore`, or WAL-G `backup-fetch` with `restore_command`), to the end of the archive or to the
   moment before the damage (`recovery_target_time`).
3. Start PostgreSQL and wait until it leaves recovery: `SELECT pg_is_in_recovery()` answers `f`.
4. Run the deployment check: `psql "host=db.example.internal dbname=baton user=postgres sslmode=verify-full" -At -f deploy/postgres/verify.sql` returns no row.
5. Apply again every member erasure recorded after the moment you restored, so erased personal data does not come
   back:
   1. On the server host (a host with the server's configuration and database credentials, where the next step
      runs), list the erasures from a database that still holds the later journal: the replaced database if it
      still runs, or, when you restored to a moment before the end of the archive and the replaced database is gone,
      a second restore of the same backup to the end of the archive on a scratch host. Never from the restored
      database alone: it has lost the erasures that matter.

      ```bash
      psql "host=old-db.example.internal dbname=baton user=postgres sslmode=verify-full" -At \
        -f deploy/postgres/erasures.sql > erasures.jsonl
      ```

      Each line holds ids only, never a name or an email, but the list still says who was erased: keep it on the
      server host only, never in a ticket, a chat, or a shared folder. After a restore to the end of the archive on a
      lost host, the restored database is that database: the list finds every erasure applied already, and an
      erasure whose approval the restore kept runs again on its own once the replicas start.
   2. On the same host, apply them to the restored database: `baton-server erasures reapply erasures.jsonl`. It
      prints one line per erasure: `re-applied`, `already erased`, or `absent` (the member joined after the restored
      moment), and exits with code `0` when none waits.
   3. A member the restored database holds as active was deactivated after the restored moment too, so the command
      deactivates them again before it erases them: `deactivated again and re-applied` when their work went to the
      successor their deactivation named, or `deactivated again with no successor and re-applied` when the restored
      database does not hold that successor as an active person. Then nothing was handed over, and every admin has
      an inbox notice to hand the member's open work to someone.
   4. Exit code `1` lists the ones that wait. Writes stay closed (step 9) while any line is `last admin` or
      `failed`; only `held` lines may wait:
      - `last admin`: the member is the only active admin of their organization in the restored database, and an
        organization never loses its last admin, so nothing of theirs changed. Agree with the organization who takes
        the admin role, find that person's id, and make them an admin; the command journals the change as `system`
        with your reason, and refuses it when the organization has another active admin, who can do it in the
        console. Then run `baton-server erasures reapply erasures.jsonl` again.

        ```bash
        psql "host=db.example.internal dbname=baton user=postgres sslmode=verify-full" -c \
          "SELECT o.slug, m.id, m.display_name, m.org_role FROM baton.members m
             JOIN baton.organizations o ON o.id = m.org_id
            WHERE m.kind = 'person' AND m.status = 'active' ORDER BY o.slug, m.display_name"
        baton-server admins add <the org_… id of that line> <the person's id> \
          --reason "the only admin was erased after the moment we restored"
        ```

      - `failed`: the server's log names the cause. Fix it, then run the command again; running it twice is safe.
      - `held`: the organization is under a legal hold. The member is deactivated already (sign-in, tokens,
        delegations and console sessions ended); only the erasure waits. Run the command again once the hold ends.
   5. Once the command exits with code `0`, delete the list from the server host: `rm erasures.jsonl`. While
      `held` lines wait, keep it there until the run after the hold exits with code `0`.
6. Apply again every revocation recorded after the moment you restored, so revoked or rotated tokens (compromised
   ones too), revoked devices and delegations, deactivations and lowered roles do not come back. Do it right after
   step 5 and before any replica starts:
   1. On the server host, read the restored moment from the restored database, then list the revocations from the
      database that holds the later journal, as for the erasures:

      ```bash
      since=$(psql "host=db.example.internal dbname=baton user=postgres sslmode=verify-full" -At \
        -c "SELECT max(recorded_at) FROM baton.journal_entries")
      psql "host=old-db.example.internal dbname=baton user=postgres sslmode=verify-full" -At -v ON_ERROR_STOP=1 \
        -v since="$since" -f deploy/postgres/revocations.sql > revocations.jsonl
      ```

      The list starts an hour before that moment, holds ids only, and stays on the server host.
   2. Apply them: `baton-server revocations reapply revocations.jsonl`. It prints one line per revocation:
      `revoked again`, `already revoked`, or `absent` (created after the restored moment), and `revoked again with no
      successor` for a member whose successor the restored database does not hold as an active person, of whom every
      admin gets an inbox notice. It never raises a role. Then it ends every console session, since sign-outs are not
      journaled: everyone signs in to the console again.
   3. Exit code `1` lists the ones that wait, and writes stay closed while any does: `last admin` is the only active
      admin of their organization, so make another active person an admin as in step 5.4, then run the command again;
      `failed` names its cause in the server's log. Running the command again is safe.
   4. When no database holds the journal after the restored moment (the replaced database is gone and the archive
      ends at the moment you restored), nothing says what was revoked after it. Then run
      `baton-server revocations reapply --all-tokens` instead: this step is required, not optional. It revokes every
      token, moves the watermark of every OAuth connector client to now and ends every console session, so every
      device, agent, runner, and service account enrolls again. Tell each organization's admins before you open writes.
   5. Once the command exits with code `0`, delete the list from the server host: `rm revocations.jsonl`.
7. Start one replica and verify each project's journal with `baton journal verify --project <key>`.
8. Verify the state against the journal as an admin or auditor: `baton verify state` exits with code 0 when every
   state table agrees with its journal's fold, and 3 with the first difference and its position. One call walks for
   at most 20 seconds and answers `503` past it; on a large organization verify one family at a time
   (`baton verify state --families claims`, then `work_items`, `handoffs` and `runs`), or one project with
   `--project <key>`. On a difference, follow [State verification disagrees](state-verification-disagrees.md) before
   you open writes.
9. Start the other replicas, then open writes: point the load balancer at them.

## Verification

1. Every project's journal verifies, `baton verify state` exits with code 0 for every family, and readiness answers
   `200` on every replica.
2. `baton-server erasures reapply erasures.jsonl` exits with code `0`: every erasure recorded after the restored
   moment is applied again, and the list is deleted from the server host. Or it exits with code `1` and every line
   it lists is `held`: those members are deactivated, and their erasures wait for the legal hold to end.
3. `baton-server revocations reapply revocations.jsonl` exits with code `0`, or `--all-tokens` did when no database
   held the later journal, and the list is deleted from the server host.
4. You recorded the recovery point (the last commit restored) and the time the restore took.
5. Practice it before each release with the restore drill, `uv run python tools/restore_drill.py`, which measures
   both against the targets and runs the state verification on the restored database.

## See also

[Back up and restore](../back-up-and-restore.md) · [Disk full on the database host](database-disk-full.md)
