"""Persistence shared by every context: the unit of work on pyfly transactions, the transaction settings row-level
security trusts, advisory locks, the retry policy, the idempotency store, the live event writer, NOTIFY, the
database clock and the scheduled maintenance of partitions and short-lived rows.

SQL lives here, in each context's ``adapters/persistence`` and in ``packages/server/migrations`` only (layout.md
rule 9). docs/architecture/data-model.md is the contract for every statement.
"""
