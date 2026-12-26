# ADR 0021: Search on PostgreSQL full-text and trigram indexes

- **Status:** Accepted
- **Date:** 2026-12-21
- **Deciders:** Software architect (The Architect); approved by the tech lead (Morpheus)

## Context

v1 search covers item titles and descriptions, notes, plans, lessons and comments (the product owner moved journal
full-text to the next release), limited to what the reader may see, p95 under 1 second (NFR-1). Text is written in
several languages (the developer's items are in Spanish and English). Path lookups ("who touched `src/api`") need
substring and prefix matches over journaled paths.

## Decision

1. One `search_documents` table (organization, project, kind, record id, title, body, `tsv tsvector` generated with
   the `simple` configuration over `unaccent(title || ' ' || body)`, updated at), maintained in the transaction of
   the record's change, with a GIN index on `tsv` and a `pg_trgm` GIN index on `title`.
2. Queries use `websearch_to_tsquery('simple', unaccent(:q))`, rank with `ts_rank_cd`, and filter by the reader's
   visible projects before ranking.
3. Paths: `pg_trgm` GIN index on journaled paths (`journal_paths.path_key`) for substring search; overlap queries use
   the pattern procedure, not the index.

## Options considered

| Option | Trade-off | Verdict |
| --- | --- | --- |
| Language-specific configurations | Better stemming, but the language of each text is unknown | Rejected: `simple` plus `unaccent` |
| OpenSearch or Meilisearch | Better relevance, but a second store kept in step | Rejected for v1 |
| `ltree` for paths | Fast ancestor queries, but labels cannot hold most path characters | Rejected: prefix keys and trigrams |

## Consequences

- Extensions `pg_trgm` and `unaccent` are installed by the first migration.
