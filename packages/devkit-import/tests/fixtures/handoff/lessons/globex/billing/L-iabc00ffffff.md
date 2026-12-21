---
id: L-iabc00ffffff
title: Run the migration before the tests
scope: globex/billing
kind: mistake
severity: medium
status: open
occurrences: 2
prevention: rule
prevention_ref:
retire_when:
task_ref:
bug_ref:
quarantine:
superseded_by:
tags: [db]
files: [migrations/**]
commands: [uv run pytest]
activities: [database]
errors: [relation does not exist]
stack: [python, postgres]
first_seen: 2026-11-15
last_seen: 2026-11-18
version: 2
author: Senior engineer (Neo) · claude:1a2b3c4d-5e6 · ana@m-a1b2c3d4
created_by: ana@m-a1b2c3d4
updated: 2026-11-18T10:00:00Z
updated_by: ana@m-a1b2c3d4
---
# Run the migration before the tests

## What happened

The tests failed on a missing table.

## Root cause

The migration had not run.

## Fix

_—_

## Prevention

Run `uv run alembic upgrade head` first.

```text
## Fix
not a section
```

## Detection

_—_

## Evidence

_—_

## Changelog

- v2 · 2026-11-18T10:00:00Z · ana@m-a1b2c3d4 (claude:1a2b3c4d-5e6) · happened again (#2)
- v1 · 2026-11-15T10:00:00Z · ana@m-a1b2c3d4 (claude:1a2b3c4d-5e6) · recorded
