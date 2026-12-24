"""``baton watch``: the companion that records edits in folders that are not git (ADR 0039, R47).

A member maps a folder source of their project onto a folder on this device (``baton watch add``), and a per-user
agent (``baton watch install``) runs ``baton watch run`` at sign-in. It records each save, creation, rename and
deletion with the path relative to the folder, the content hash (never the content), the time and the evidence of
who made it; it warns the editor with a desktop notification when the file is someone else's claim, and it never
claims, blocks or reverts anything. When baton is unreachable it keeps the records in the device's outage buffer and
replays them in order.

The hook never imports this package, and only :mod:`baton_cli.watch.runner` imports ``watchfiles`` (the ``watch``
extra), inside the function that watches.
"""
