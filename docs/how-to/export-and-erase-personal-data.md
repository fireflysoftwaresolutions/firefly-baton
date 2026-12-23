# Export and erase personal data

This guide shows how a person gets a copy of the personal data baton holds about them, how they ask for its
erasure, and how an admin answers that request.

A request is always one member's own, about their own data, and only that member downloads their copy. Admins see
the member and when they asked, and answer erasures; they never see the export itself.

## Get a copy of your data

1. In the console, open the person menu and select **Your data**. **What baton holds about you** lists the kinds of
   records that name you.
2. Select **Download a copy of my data**. baton prepares the export as JSON within an hour, and the request shows
   under **Your requests** as **A copy of my data**.
3. When it is ready, your inbox says "Your copy of your data is ready: download it from Your data within 24 hours."
   On **Your data**, select **Download once**. The download works once, with your own sign-in, for 24 hours after
   the export completed; after that, ask for a new copy.

If baton cannot prepare the copy, it tries again on its next passes. After 5 failed tries in a row the request ends
as failed, and your inbox tells you; ask for a new copy then. The journal records only that an export of yours
failed, never what it held or why.

The export holds every category of record that names you, and a `processing` section that says, for each category,
where it comes from and how long baton keeps it, as the
[processing notice](../compliance/processing-notice.md#how-long-baton-keeps-it) does.

## Ask for the erasure of your data

1. On **Your data**, select **Ask to erase my personal data…**, and say why if you want to.
2. The request waits for an admin's approval under **Your requests**. The admin's answer reaches your inbox, such as "An
   admin approved your request to erase your personal data; baton erases it within 30 days." A refusal carries the
   admin's reason.

An erasure keeps the records of the work, so the history of what the team did stays whole, and removes who you
were: your name becomes **former member N**, your email and sign-in identity are cleared, your devices become
**former device N**, and the free text you wrote (reasons, notes, comments) is deleted. The journal still verifies,
because its hashes never covered that text. See [Privacy and retention](../concepts/privacy-and-retention.md).

## Answer an erasure request (admins)

1. Open **Organization**, then **Data requests**. **Requests to approve** lists each erasure that waits: the member
   ("Ana Ruiz asks to erase their data"), when they asked, and when it is due.
2. Select **Approve…**, then **Approve the erasure**; or **Refuse…**, then **Refuse the erasure**, with a reason the
   person reads in their inbox.

An erasure is done within 30 days after the retention its security purpose needs. During a legal hold, records the
hold keeps cannot be removed yet, and the answer says so (`legal-hold`).

Backups keep erased data for at most 30 days, and a restore applies again every erasure recorded since the backup;
see [Back up and restore](../operations/back-up-and-restore.md).

## See also

[Privacy and retention](../concepts/privacy-and-retention.md) · [Processing notice](../compliance/processing-notice.md) ·
[You: Your data](../reference/console/you.md#your-data) · [Organization](../reference/console/organization.md)
