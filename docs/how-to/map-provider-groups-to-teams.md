# Map provider groups to teams

This guide shows an organization's admin how to keep baton's teams in step with the groups people belong to at
the organization's provider: each mapping puts the people of one provider group into one team, as members or as
leads, every time they sign in. For example, everyone in Acme's Entra ID group `sg-payments` joins the Payments
team.

## Before you start

- The organization's provider is set up and sends groups: Microsoft Entra ID with **Security groups** or **App
  roles**, or another OpenID Connect provider with a groups claim. Google Workspace sends no groups at sign-in, so
  its teams are set in baton only.
- The teams exist in baton (**Organization**, then **Teams**).
- Saving the mappings asks you to sign in again when your last sign-in is more than 15 minutes old, and asks for a
  reason.

## What a mapping does

At each sign-in through the provider, baton compares the groups in the ID token with the mappings:

- **Joins:** the person joins every mapped team of a group they are in, as a lead when any of their groups maps
  them there as lead, otherwise as a member.
- **Leaves:** the person leaves a team that a mapping put them in once none of their groups maps to it any more.
  Their open work in the team's projects goes, as one handoff, to the team's first other lead who is an active
  person, by when they joined the team.
- **Limits:**
  - Memberships an admin or a lead set by hand never change, and neither do teams that no mapping targets.
  - The team's last lead is never taken out. A person a mapping would take out of a team with no other active lead
    stays, and the team's leads and every admin get a notice such as "A group mapping would have taken Lea Park
    out of Payments, its last lead; they stay until another lead is named."
  - When the provider sends too many groups to fit (an Entra ID overage) or no groups claim at all, nobody's teams
    change, and every admin gets one notice per person per day: "Raj Mehta signed in without a usable groups
    claim, so their mapped teams did not change."
- **Scope:** mappings put people into teams only. No group ever makes anyone an admin or an auditor of the
  organization.

Mappings apply at each person's next sign-in through the provider, not at once.

## Add the mappings

1. In the console, open **Organization**, then **Sign-in**, and go to **Teams from groups**.
2. Type the group as the provider sends it:

   | Provider | What to type | Example |
   | --- | --- | --- |
   | Entra ID, **Security groups** | The group's object ID (**Group object id**) | `2b0d4f6e-8a1c-4e3b-9d5f-7c6a8b9e0f12` |
   | Entra ID, **App roles** | The role's value (**App role value**) | `Payments.Member` |
   | Another provider | The group as its claim names it | `payments` |

3. Optionally type the name shown in baton, such as `sg-payments`, choose the **Team**, and choose **As**:
   **Member** or **Lead**. Select **Add the mapping**. Repeat for each group.
4. Select **Save the mappings**, write why, and confirm. You can have up to 200.

A test sign-in shows the groups your own account sent and the teams the saved mappings give them, so you can
check the group values before people sign in.

## Change or remove mappings

Remove a mapping with the **×** on its row, add others, then select **Save the mappings**. The page saves the whole
set at once, against the version it read. People leave a team whose mapping you removed at their next sign-in,
with the same limits.

## Where the changes are recorded

Saving journals the mappings before and after. Each team change a mapping makes at a sign-in is journaled for that
person, with `via` `mapping` and the console session of the sign-in that caused it, so a team's history shows which
changes came from groups.

## From the API

The page calls `listGroupMappings` and `putGroupMappings` of the [REST contract](../../contracts/openapi.yaml).
`putGroupMappings` replaces the whole set; it accepts only a console session signed in within 15 minutes, with its
CSRF header and the version in `If-Match`. A provider that sends no groups answers `409 transition-not-allowed`.

## See also

[Identity and sign-in](../concepts/identity-and-sign-in.md#who-joins-an-organization) ·
[Set up Microsoft Entra ID](set-up-microsoft-entra-id-sign-in.md) ·
[Take over work from someone](take-over-work.md) · [Organization: Teams](../reference/console/organization.md)
