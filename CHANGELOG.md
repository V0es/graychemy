# Changelog

## 0.1.0 — Unreleased

- Define typed Graylog messages using Pydantic models, mapped fields and aliases.
- Build immutable searches with filters, streams, time ranges, sorting and limits.
- Compile queries offline and stream validated models through an async HTTP client.
- Read bounded JSON results and stream larger CSV searches on Graylog Open 7.2.x.
- Report unsupported sorting, HTTP failures and record validation errors separately.
- Read independent lists of validated models with `client.batches()`.
- Export CSV and JSONL atomically with optional aliases and overwrite protection.
- Build typed server aggregations with `aggregate(Model).to(ResultModel)`, nested
  groups and count, sum, average, minimum and maximum metrics.
