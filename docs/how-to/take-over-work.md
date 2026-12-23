# Take over work from someone

This guide shows how to continue work someone else started, in the three cases you meet: they handed it to you,
they are away while holding it, or they left the organization.

## They handed it to you

1. Find the handoff in your inbox, or list the ones that wait for you:

   ```bash
   baton handoff ls
   baton handoff show <hof_ id>
   ```

   `show` prints what it carries and the sender's notes: the current state, the next steps, decisions, open
   questions, and gotchas.

2. Accept it into the session that continues the work, or park its claims for your next session in the project:

   ```bash
   baton handoff accept <hof_ id> --session <ses_ id>
   baton handoff accept <hof_ id> --park
   ```

   From a chat, ask your agent to accept the handoff in its session. In the console, open it in your **Inbox** and
   select **Accept**. The items come to you, and the claims come with new tokens, so the sender's old session can no
   longer change those parts.

3. If you cannot take it, decline it with a reason the sender reads:

   ```bash
   baton handoff decline <hof_ id> --reason "I am on the pricing review until Friday."
   ```

## They are away, and still hold it

1. Ask them for it. In the console, open **Live**, then **In use**, find the part, and select **Ask for a handoff**;
   from a chat, your agent calls `baton_request_handoff`. Their inbox gets the request, and their next session's
   briefing names it.
2. Ask for the work item too. Take it, or ask to take it:

   ```bash
   baton work take <item id> --note "Ana is away until Monday; I finish the interview notes."
   ```

   When the item is someone else's, the request goes to its accountable person, who decides.
3. If the work cannot wait, a maintainer of the project, or an admin, can free the part: **Break claim…** in
   **Live** with a reason of 10 to 500 characters that the holder reads. A lead can also give the item to you with
   **Give to…** and a reason.

Claims end by themselves too: a claim lasts only while its session shows signs of life, and never past the
project's maximum hold, 8 hours by default.

## They left the organization

When an admin removes a member, the admin names who takes their open work. baton hands it over as one accepted
handoff: their items, their runs, and their claims, which park for the successor when the successor has no session
in the project. Look for it in your inbox.

When a member loses the right to work in one project, whoever changes their role names who takes their work in that
project, the same way.

## See also

[Handoffs](../concepts/handoffs.md) · [Claims](../concepts/claims.md) ·
[Work together](../work-together.md#hand-work-over) · [Live](../reference/console/live.md)
