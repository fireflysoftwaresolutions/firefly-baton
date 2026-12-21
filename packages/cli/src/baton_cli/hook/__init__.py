"""The hook start path: everything a host hook runs before it reaches the network.

Only the standard library, ``baton_protocol`` and ``baton_cli.hook`` load here at module level (lint-imports
rule 6); everything else is imported inside the function that needs it, so that a hook starts in under 100 ms.
"""
