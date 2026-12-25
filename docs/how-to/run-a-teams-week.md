# Run a team's week

This guide is the routine of a team lead in baton: start the week with a plan and its people, keep the work moving
each day, and close the week with a report. The examples use the demo team that writes the EU fee report, with
research, data, writing, and one code change.

## Before you begin

- You lead a team, and its project is in baton, such as `acme/eu-fee-launch`.
- The `baton` command is signed in on your computer; see [Install the clients](install-the-clients.md). Everything
  below also works from the console or from your chat agent.

## Monday: decide who does what

1. Read what waits for you, then the board by person:

   ```bash
   baton inbox
   baton board --project acme/eu-fee-launch --by person
   ```

   The board's first line counts each column and says when one is over its limit, such as
   `In progress 4 of 3 (over its limit)`.

2. Check that your people's capacity and away days are current. Each person sets their own:

   ```bash
   baton me capacity 4
   baton me away add 2027-02-01 2027-02-05 --note "Conference week"
   ```

   These are changes only a person makes, so each command prints `Confirm in the console: <page>` and opens it;
   approve it there, and the command finishes the change.

3. Give the plan's open work out. Preview first, then apply exactly the preview:

   ```bash
   baton plan ls --project acme/eu-fee-launch
   baton plan distribute <plan id> --by capability,load
   baton plan distribute <plan id> --by capability,load --apply --reason "Source reviews go to whoever has research capacity."
   ```

   The preview lists each unit with its proposed person or agent and why, such as `has research; free capacity 2`.
   If anything changed between the preview and the apply, baton refuses and shows a fresh preview.

## Every day: keep the work moving

1. Answer requests to take work. Each one waits in your inbox and in the list of requests:

   ```bash
   baton work requests
   baton work answer <req_ id> accept
   ```

   A decline needs a reason, which the asker reads.

2. Read what happened since yesterday, per person:

   ```bash
   baton standup --project acme/eu-fee-launch
   ```

   It lists, under each person, what they started, closed, and handed over in the last 24 hours. `--since` picks
   another start, and `--tz` the time zone of day boundaries. When more than one team works in the project,
   `--team Research` keeps only that team's people, and work with no person named is left out.

   From your chat agent, ask for the same thing in words, such as "what did the Research team do in
   acme/eu-fee-launch since Friday 17:00?": it reads the standup with the `baton_standup` tool, in your time zone.

3. In the console, open **Live** to see who works now and who waits for whom, and **Work** to see what is blocked or
   overdue. Give a card to someone else with **Give to…**.

## Friday: close the week

1. Read the week's report:

   ```bash
   baton report --project acme/eu-fee-launch --days 7
   ```

   It starts with the project's health and its reason, such as
   `health off_track: 1 overdue open items and 1 blocked against 6 in progress.`, then the progress. `--markdown`
   prints it as Markdown for the project's handoff note.

2. Ask people who stop for the weekend to hand their open claims to their next session, so the parts stay theirs:
   see [Work together: hand work over](../work-together.md#hand-work-over).

## See also

[Work together](../work-together.md) · [Plans and who decides](../concepts/plans-and-who-decides.md) ·
[Work](../reference/console/work.md) · [Command reference](../cli.md)
