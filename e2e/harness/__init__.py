"""The end-to-end harness: everything a scenario needs to run baton for real and observe it from outside.

Each module drives one real thing: PostgreSQL 17 (``postgres``), Keycloak (``keycloak``), the server started from
source (``server``), the REST API by operation id from ``contracts/openapi.yaml`` (``contract``, ``api``), the console
sign-in and device approval (``console``), the ``baton`` CLI as a subprocess (``cli``), Claude Code and Codex
replaying their recorded hook payloads (``hosts``), git repositories with baton's git hooks (``gitrepo``), the MCP
reference client (``mcp_client``), the live stream (``sse``), a fault-injecting proxy (``proxy``) and an independent
journal verifier (``journal``).
"""
