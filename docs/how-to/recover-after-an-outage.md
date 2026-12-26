# Recover after an outage

This guide is for the people and agents who kept working while baton could not be reached: how to get what they did
back into baton, and how to settle the edits that crossed someone else's claim meanwhile. To bring a server back,
follow the [runbooks](../operations/runbooks/README.md) instead.

## What happened while baton was away

In a project that fails open, the default, Claude Code and Codex kept editing and said
`baton unreachable: working uncoordinated`. Each computer wrote what its hooks saw to its outage buffer: paths,
hashes, tool names, and outcomes, for up to 7 days, 10,000 events, or 20 MB. Chat apps could not call baton at all.
See [Resilience](../concepts/resilience.md).

## 1. Check the computer's state

```bash
baton status
```

The `outage` line says whether the command still treats baton as unreachable, and how many events wait in the
buffer, such as `outage       no; 0 events buffered`. The `claims` lines list the claims your sessions hold now.

## 2. Send what was buffered

The hooks send the buffer by themselves once baton answers again. To send it now:

```bash
baton replay
```

It answers how many events it sent and how many crossed a claim, such as
`Replayed 0 events (0 already recorded), 0 conflicts found after the outage.` baton records each event once, so
running it twice is safe. If the buffer filled up, baton records the gap, so the history says that something is
missing rather than hiding it.

## 3. Settle the edits that crossed a claim

An edit made during the outage on a part someone else claimed meanwhile is reported to the holder, and shows in both
inboxes. baton compares every replayed edit with the claims granted since the outage began, up to the buffer's 7
days, even when a long buffer arrives over several calls. For each one:

1. Compare the two changes with the holder, in the document or the repository.
2. Agree who keeps which change; one of you hands the part over if needed.

baton never grants or extends a claim for a replayed event, and a replayed work item change based on an old version
is not applied: it goes to your inbox as a change not applied, so you can make it again.

## 4. Pick the claims back up

A claim lasts only while its session shows signs of life, so a long outage can end your claims. The next session
start lists the claims you lost. Claim again what you still change:

- **From a chat:** ask your agent to start a new baton session and claim the parts again.
- **From Claude Code or Codex:** the hooks claim files again on the next edit; claim other parts with your agent.
- **Handoffs** that were open during the outage still wait in your inbox until their window ends.

## See also

[Resilience](../concepts/resilience.md) · [Claims](../concepts/claims.md) · [Runbooks](../operations/runbooks/README.md) ·
[The hooks contract: fail open and replay](../../contracts/hooks.md#fail-open-fail-closed-the-outage-buffer-and-replay)
