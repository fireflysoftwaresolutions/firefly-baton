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
5. Apply again every revocation and legal hold change recorded after the moment you restored, so revoked or rotated
   tokens (compromised ones too), revoked devices and delegations, deactivations, lowered roles, sign-in changes and
   disabled service accounts do not come back, and the erasures of step 6 see the legal hold as it was last set. Do it
   before step 6 and before any replica starts:
   1. On the server host (a host with the server's configuration and database credentials, where the commands run),
      read the restored moment from the restored database, then list the revocations from a database that still
      holds the later journal: the replaced database if it still runs, or, when you restored to a moment before the
      end of the archive and the replaced database is gone, a second restore of the same backup to the end of the
      archive on a scratch host. Never from the restored database alone: it has lost the revocations that matter.
      Write the list with `umask 077`, so only you can read it:

      ```bash
      since=$(psql "host=db.example.internal dbname=baton user=postgres sslmode=verify-full" -At \
        -c "SELECT max(recorded_at) FROM baton.journal_entries")
      (umask 077; psql "host=old-db.example.internal dbname=baton user=postgres sslmode=verify-full" -At \
        -v ON_ERROR_STOP=1 -v since="$since" -f deploy/postgres/revocations.sql > revocations.jsonl)
      ```

      The list starts an hour before that moment and holds ids only, never a name or an email, but it still says who
      was deactivated: keep it on the server host only, never in a ticket, a chat, or a shared folder. To write no
      file at all, pipe the same `psql` command into `baton-server revocations reapply -`.

      Before you apply the list, check each legal hold release in it against the database it came from: a release
      applied again lets step 6 erase the members the hold was keeping. Print the release lines, then every legal hold
      change of that database from the same hour on:

      ```bash
      grep -F '"legal_hold" : false' revocations.jsonl
      psql "host=old-db.example.internal dbname=baton user=postgres sslmode=verify-full" -At \
        -v ON_ERROR_STOP=1 -v since="$since" <<'SQL'
      SELECT e.org_id, e.seq, e.type, e.recorded_at, e.trust, e.member_id, m.org_role
        FROM baton.organizations o
       CROSS JOIN LATERAL (SELECT x.org_id, x.seq, x.type, x.recorded_at, x.trust, x.member_id
                             FROM baton.journal_entries x
                            WHERE x.org_id = o.id AND x.type IN ('org.legal_hold_set', 'org.legal_hold_released')
                              AND x.recorded_at >= (:'since')::timestamptz - interval '1 hour') e
        LEFT JOIN baton.members m ON m.org_id = e.org_id AND m.id = e.member_id
       ORDER BY e.org_id, e.recorded_at, e.seq;
      SQL
      ```

      Each release line must be its organization's last row there: `org.legal_hold_released`, with the line's `seq`,
      made by a member whose role is `admin`, or by `system` when an earlier restore released it again. When a line
      does not match, or the organization's admins say the hold must stay, delete that line from the list before step
      5.2: the hold then stays as the restored database holds it. The command tells every active admin of each
      release it applies again.
   2. Apply them: `baton-server revocations reapply revocations.jsonl`. It prints one line per revocation: `revoked
      again`, `already revoked`, or `absent` (created after the restored moment); `revoked again with no successor`
      for a member whose successor the restored database does not hold as an active person, of whom every admin gets
      an inbox notice and whose chat connectors lose their sign-ins; and `applied again` or `already applied` for a
      legal hold, and `; released: every admin was told` after a release applied again. It applies, as `system`, sign-in providers turned off or removed, identity links revoked, verified
      domains removed and service accounts disabled, and it never turns anything on or raises a role: a provider
      turned on again after the restored moment has no line, and a service account enabled again after its disable
      comes back disabled (enabling one is not journaled), so its admin enables it again. Then it ends every console
      session, since sign-outs are not journaled: everyone signs in to the console again.
   3. `still required` is a sign-in provider turned off after the restored moment that its organization still
      requires in the restored database. It stays on, since lifting the requirement would open the deployment
      provider's sign-in again, and every admin of the organization has an inbox notice to check the sign-in
      settings. Tell the organization's admins before you open writes; the line does not block them.
   4. Exit code `1` lists the ones that wait, and writes stay closed (step 9) while any does:
      - `last admin`: the member is the only active admin of their organization in the restored database, and an
        organization never loses its last admin, so nothing of theirs changed. Agree with the organization who takes
        the admin role, find that person's id with the organization's UUID the line names, and make them an admin
        under your incident or change ticket. The command journals the change as `system` with a fixed reason and the
        ticket, never free text, and tells every active admin of the organization; it refuses when the organization
        has another active admin, who can do it in the console. Then run the reapply command again.

        ```bash
        psql "host=db.example.internal dbname=baton user=postgres sslmode=verify-full" -At \
          -v org=<the organization's UUID the line names> <<'SQL'
        SELECT m.id, m.display_name FROM baton.members m
         WHERE m.org_id = :'org' AND m.kind = 'person' AND m.status = 'active' ORDER BY m.display_name;
        SQL
        baton-server admins add <the org_… id of that line> <the person's id> --ticket <INC-4711>
        ```

      - `failed`: the server's log names the error's class and SQLSTATE. Fix the cause, then run the command again;
        running it twice is safe.
   5. When no database holds the journal after the restored moment (the replaced database is gone and the archive
      ends at the moment you restored), nothing says what was revoked after it. Then run
      `baton-server revocations reapply --all-tokens` instead: this step is required, not optional. It revokes every
      token, moves the watermark of every OAuth connector client to now and ends every console session, so every
      device, agent, runner, and service account enrolls again. Nothing says which sign-in changes or legal hold
      changes came after that moment either: before you open writes, tell each organization's admins to check their
      sign-in settings (providers, identity links, verified domains and service accounts) and their legal hold.
   6. Project grants removed or lowered, and team members removed or made viewers, after the restored moment are not on
      the list yet: the restored database holds the earlier grants and memberships. List those changes, ids only, from
      the same database as in step 5.1, and send each organization's admins the lines of their organization to check
      and change again in the console once writes open:

      ```bash
      (umask 077; psql "host=old-db.example.internal dbname=baton user=postgres sslmode=verify-full" -At \
        -v ON_ERROR_STOP=1 -v since="$since" > access-changes.txt) <<'SQL'
      SELECT e.org_id, e.type, e.subject_id, e.payload ->> 'member', e.payload ->> 'role',
             e.payload ->> 'previous_role', e.recorded_at
        FROM baton.organizations o
       CROSS JOIN LATERAL (SELECT x.org_id, x.type, x.subject_id, x.payload, x.recorded_at
                             FROM baton.journal_entries x
                            WHERE x.org_id = o.id
                              AND x.type IN ('project.grant_set', 'project.grant_removed', 'team.member_removed',
                                             'team.role_changed')
                              AND x.recorded_at >= (:'since')::timestamptz - interval '1 hour') e
       ORDER BY e.org_id, e.recorded_at;
      SQL
      ```

      Each line is the organization, the change, the project or team, the member, the role it set (empty for a
      removal), the role before (grants only) and when it was made. Delete the file once the admins have the lines:
      `rm access-changes.txt`.
   7. Once the command exits with code `0`, delete the list from the server host: `rm revocations.jsonl`.
6. Apply again every member erasure recorded after the moment you restored, so erased personal data does not come
   back:
   1. On the server host, list the erasures from the same database as in step 5.1, with the same `since`, and write
      the list with `umask 077`, or pipe it into `baton-server erasures reapply -`:

      ```bash
      (umask 077; psql "host=old-db.example.internal dbname=baton user=postgres sslmode=verify-full" -At \
        -v ON_ERROR_STOP=1 -v since="$since" -f deploy/postgres/erasures.sql > erasures.jsonl)
      ```

      The list starts an hour before the restored moment and holds ids only, but it still says who was erased: keep
      it on the server host only. After a restore to the end of the archive on a lost host, the restored database is
      that database: the list finds every erasure applied already, and an erasure whose approval the restore kept
      runs again on its own once the replicas start.
   2. Apply them to the restored database: `baton-server erasures reapply erasures.jsonl`. It prints one line per
      erasure: `re-applied`, `already erased`, or `absent` (the member joined after the restored moment). A member's
      erasure request that the restored database holds, approved or still waiting for its answer, completes as
      `system`, its text citing the replaced database's journal entry the line names.
   3. A member the restored database holds as active was deactivated after the restored moment too, so the command
      deactivates them again before it erases them: `deactivated again and re-applied` when their work went to the
      successor their deactivation named, or `deactivated again with no successor and re-applied` when the restored
      database does not hold that successor as an active person. Then nothing was handed over, every admin has an
      inbox notice to hand the member's open work to someone, and the member's chat connectors lose their sign-ins.
   4. `held`: the organization is under a legal hold in the restored database, as step 5 left it. The member is
      deactivated already (sign-in, tokens, delegations and console sessions ended), and their erasure request is
      approved by `system` ("approved before the restore; waits for the legal hold"), created when the restored
      database lost it, so the data request job erases them once the hold ends. Nothing is run again for it.
   5. Exit code `1` lists the ones that wait, and writes stay closed while any does: `last admin`, as in step 5.4, then
      run the command again; `failed`, whose error's class and SQLSTATE the server's log names. Running it twice is
      safe.
   6. Once the command exits with code `0`, `held` lines included, delete the list from the server host:
      `rm erasures.jsonl`.
   7. Data requests asked after the restored moment are lost with it: the members' exports and erasures are not in
      the restored database. List them, ids only, from the same database as in step 5.1, and send each organization's
      admins the lines of their organization:

      ```bash
      (umask 077; psql "host=old-db.example.internal dbname=baton user=postgres sslmode=verify-full" -At \
        -v ON_ERROR_STOP=1 -v since="$since" > data-requests.txt) <<'SQL'
      SELECT e.org_id, e.subject_id, e.payload ->> 'kind', e.payload ->> 'member', e.recorded_at,
             e.recorded_at + CASE WHEN e.payload ->> 'kind' = 'erasure' THEN interval '30 days'
                                  ELSE interval '1 hour' END
        FROM baton.organizations o
       CROSS JOIN LATERAL (SELECT x.org_id, x.subject_id, x.payload, x.recorded_at FROM baton.journal_entries x
                            WHERE x.org_id = o.id AND x.type = 'data_request.created'
                              AND x.recorded_at >= (:'since')::timestamptz - interval '1 hour') e
       ORDER BY e.org_id, e.recorded_at;
      SQL
      ```

      Each line is the organization, the request, its kind, the member, when it was asked and its deadline. A request
      the restored database holds already (`SELECT id FROM baton.data_requests WHERE id = '<request>'` answers a row)
      needs nothing. For each other one, an admin of the organization asks again for the member, in the console, and
      keeps the original deadline: the new request shows a later one, and the member's 30 days run from the first
      time they asked. A request whose member was erased in step 6 is done. Delete the file once the admins have the
      lines: `rm data-requests.txt`.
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
2. `baton-server revocations reapply revocations.jsonl` exits with code `0`, or `--all-tokens` did when no database
   held the later journal and each organization's admins were told to check their sign-in settings and legal hold;
   the admins of an organization with a `still required` line were told before writes opened; the list is deleted
   from the server host.
3. `baton-server erasures reapply erasures.jsonl` exits with code `0`: every erasure recorded after the restored
   moment is applied again, or waits for a legal hold with its request approved (`held`), and the list is deleted
   from the server host.
4. Each organization's admins have the data requests asked after the restored moment, with their deadlines, and the
   project grant and team changes made after it; `data-requests.txt` and `access-changes.txt` are deleted from the
   server host.
5. You recorded the recovery point (the last commit restored) and the time the restore took.
6. Practice it before each release with the restore drill, `uv run python tools/restore_drill.py`, which measures
   both against the targets and runs the state verification on the restored database.

## See also

[Back up and restore](../back-up-and-restore.md) · [Disk full on the database host](database-disk-full.md)
