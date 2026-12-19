---
name: multi-database-literature-search
description: >-
  Search several scholarly databases for one research question, normalize their
  incompatible metadata into a single record schema, resolve duplicate papers by
  DOI > PMID > PMCID > OpenAlex ID > title+year, merge fields with an explicit
  per-field source priority, and emit a traceable result set with source
  coverage, conflicts, coverage gaps and honest failure records. Use when an
  agent must find literature across databases and keep the screening evidence,
  not when only a single database is queried or full text must be read.
---

# Multi-database literature search

One research question usually has to be asked in several databases whose fields,
identifiers and result formats disagree. Pasting the same query everywhere and
concatenating the responses produces a list that cannot be deduplicated or
audited: the same paper appears under several identifiers, author and journal
spellings differ, and it is impossible to say which database supplied which
field. This Skill performs the retrieval, normalization, entity resolution,
merging and provenance capture that turn several responses into one record set
that can be checked paper by paper.

The design follows the three tests the task names: can the databases' results be
merged into non-duplicate, usable records; can every key field be traced back to
its database and raw response; and are the databases and fields that were *not*
covered stated explicitly instead of silently dropped.

## Reconcile the final shortlist with the evidence

Before writing the answer, compare each review item with the raw responses.
Count a provisional merged work once and keep its review flag and all member
references when the sources support a duplicate (for example an explicit
copy statement corroborated by matching authors, year and variant spelling).
Different local accession numbers or indexing dates alone do not establish
different works. Explain the evidence and uncertainty in the shortlist.

Keep unresolved alternatives separate when evidence is insufficient or
contradictory, including incompatible DOIs or a separately identified
correction. If changing a cluster, state the evidence, rebuild each record
from its own sources, then reconcile field origins, conflicts, reference
unions, counts and review entries. Check each source record is accounted
for once, including excluded records. Give each rank a question-specific
reason and distinguish unavailable material from a search with zero hits.

## When to use

- The question needs more than one scholarly database (default: OpenAlex,
  Crossref, Europe PMC; PubMed is available as an explicit fourth).
- The deliverable must show, per paper, why it is one paper and where each field
  came from.
- A coverage or failure statement is required (which database was down, which
  field is systematically missing).

Do not use it to read full texts, to bypass a database's rate limits, or as a
substitute for a curated systematic review when a gold standard exists.

## Inputs

Read the **actual** case file — never infer the topic from a label or filename.

- `/input/case.json` (the platform's original input). Recognized keys, all
  optional except a topic:

  | key | meaning |
  |---|---|
  | `case_id` | opaque id, copied verbatim into the result |
  | `research_question` / `question` / `topic` / `title` | the search intent |
  | `queries` / `search_queries` | extra query variants (near-duplicates are dropped) |
  | `databases` / `sources` | which databases to use; defaults to the three below |
  | `max_results` / `per_page` | records per database per query |
  | `output_contract` | JSON Schema the result **must** satisfy |

- `/input/task.md` when present, used only to recover a topic heading if the case
  file has none.

- Local source-bound material. If the case declares no material under the
  explicit keys (`source_responses`/`responses`/`local_sources`/
  `provided_responses`/`database_responses`/`source_bound`), the Skill still
  discovers raw responses without network access: generic case keys
  (`materials`/`resources`/`files`/`inputs`/`documents`/`attachment` paths), the
  `environment/resources.yaml` manifest (or `resources.yaml`), and finally a
  JSON/JSONL scan of the input directory tree. Any discovered response runs the
  same source-bound pipeline (`source_bound_origin = "local /input material
  (network-free)"`); `case.json`/`task.json`/output artifacts are never ingested.

- Organizer-local incremental import state. The source-bound cases may carry
  prior imported records under `import_state` / `import_states` /
  `incremental_import_state` / `previous_import` / `existing_records` / `delta`
  (embedded records, a bucket map, raw responses, or a file path). These are
  loaded *before* merging the new batch; records are tagged
  `ingest_origin = import_state`, duplicates between state and batch collapse in
  the normal linker, and `summary.incremental_import` reports
  `existing_records`, `imported_records`, `merged_records` and
  `state_merged_records`.

Missing files are reported, not guessed. If no `output_contract` is supplied the
canonical schema is still emitted, but validation is marked unavailable.

## Databases and query translation

Each adapter translates one intent into that database's own syntax instead of
re-sending a literal string. See `references/databases-and-quotas.md` for the
endpoint, syntax, paging, rate-limit and known-blind-spot of each.

- **OpenAlex** `/works` — `search=` relevance, rich identifiers, inverted-index
  abstracts. `OPENALEX_API_KEY` is used when set; the polite `mailto` is sent
  when `SEARCH_CONTACT_EMAIL` is set. The shared anonymous budget can be
  exhausted; that is reported as a coverage gap, not hidden.
- **Crossref** `/works` — `query.bibliographic=`, `select=` to keep responses
  small. Crossref is the DOI authority and is also used to **cross-link** DOIs
  reported by other databases.
- **Europe PMC** REST `search` — recall-first free text with `resultType=core`
  (abstract, MeSH, PMID, PMCID, open-access flag), falling back to a selective
  `TITLE_ABS` phrase-AND. Europe PMC indexes MEDLINE/PubMed; records that came
  from PubMed carry `in_pubmed: true`.
- **PubMed** E-utilities `esearch`+`efetch` — optional, PMID-native, strict rate
  limit; pass `NCBI_API_KEY` to raise it.

## Procedure

1. **Resolve the intent.** Read the case, take the first present topic key, and
   build a short query plan. Near-duplicate variants (>0.7 content-term Jaccard)
   are dropped because each extra variant costs one request per database.
2. **Retrieve in parallel.** Every request is recorded with its exact URL, HTTP
   status, attempt count and returned count. A failure is a first-class result.
3. **Normalize before comparing.** Every source record is rewritten into one
   canonical schema (DOI lower-cased and prefix-stripped, PMID/PMCID digit-only,
   OpenAlex id de-URL-ed, year 4-digit, authors de-duplicated while preserving
   signature order and keeping same-name authors whose ORCID/Scopus/S2/OpenAlex
   ids differ; those ids travel in the additive `author_details` field). See
   `references/field-mapping.md`. Missing stays `None`; it is never imputed.
4. **Cross-link identifiers.** Up to `--crosslink-cap` DOIs reported by non-Crossref
   databases are resolved in Crossref. This is what makes identifier-based
   merging fire when two databases' relevance rankings share no records.
5. **Resolve duplicates.** Union-find over the priority chain
   `DOI > PMID > PMCID > OpenAlex ID > normalized title+year` (title similarity
   >= 0.90 and year within 1). Every merge edge records the key and confidence.
   Two records with different DOIs are never merged. See
   `references/dedup-and-merge-rules.md`.
6. **Merge with precedence.** Each field takes its value from the highest-priority
   database for that field; the winning source is recorded in `field_sources` and
   every losing value is kept in `field_conflicts`. In source-bound cases the
   organizer's `publisher` responses (and any non-registry provider bucket) share
   one publisher tier that ranks first for the citation fields a publisher
   issues about its own publication — so a publisher's full journal name or page
   range is not silently overridden by a registry's abbreviated form. Outbound
   reference lists (`references`) are **unioned** across the merged members, so
   the reference graph a source-bound case supplies is retained rather than
   winner-take-all dropped.
7. **Score relevance transparently.** A screening score from term overlap
   (title x3, MeSH x2, abstract x1) plus cross-source agreement and coarse
   recency. It is an aid, not a validated IR metric, and no nDCG is claimed.
8. **Report coverage and gaps.** Per-database field-presence rates, papers found
   by exactly one database, systematic field gaps, failed databases, fuzzy merges
   queued for human arbitration, and the honest status
   (`success` / `partial` / `empty_result`).
9. **Write the deliverables** under `/app/output` (see below) and validate
   `result.json` against the case's `output_contract` with `jsonschema`.

## Outputs

All under `/app/output`:

| file | content |
|---|---|
| `result.json` | contract-complete result: `case_id`, `status`, `records`, `queries`, `source_status`, `coverage`, `deduplication`, `conflicts`, `uncertainties`, `changes`, `validation` |
| `evidence.jsonl` | one audit line per raw record and per source entry, then one per cross-link |
| `report.md` | human-readable summary, source table, top records, gaps |
| `search-report.pdf` | real rendered preview (overview + coverage charts) |
| `coverage-preview.png` | real rendered chart of raw records per database |

`result.json` always carries `case_id` copied from the input and every field the
case's `output_contract` requires; unknown required names are mapped by semantic
alias and, failing that, filled with a type-correct empty value that is listed
under `_contract_defaults` so a missing mapping is visible rather than silent.

## Usage

```bash
# normal run, platform paths
python3 scripts/joinsearch.py --input /input/case.json --out /app/output --work /app/work

# deterministic offline self-test against the bundled fixture (no network)
python3 scripts/joinsearch.py --input examples/example-case.json \
    --out /tmp/out --work /tmp/work --offline

# source-bound run: consume organizer-provided RAW responses (no network)
python3 scripts/joinsearch.py --input /input/case.json --out /app/output \
    --work /app/work --source-responses /input/responses

# optional knobs
python3 scripts/joinsearch.py --input /input/case.json --out /app/output \
    --work /app/work --per-page 25 --crosslink-cap 12 --mailto you@example.org
```

Environment: `OPENALEX_API_KEY`, `NCBI_API_KEY`, `SEARCH_CONTACT_EMAIL` (all
optional). Only `python3` with the standard library is required; `jsonschema`
enables strict contract validation and `matplotlib` enables the previews — if
either is absent the run continues and says so in `validation` / `previews`.

## Source-bound cases (2026-12)

The fixed cases for this edition ship **actual Crossref / Europe PMC / publisher
responses as local material** and make **no live remote coverage** claim. When
the case supplies such responses, do not re-issue live queries — consume the
provided responses and run the same normalization → dedup → merge → provenance
pipeline network-free.

The entry point detects this and acts accordingly, in priority order:

1. `--source-responses PATH` (a directory or JSON file of raw responses)
   → `scripts/import_responses.py` normalizes raw Crossref (`message.items`),
   Europe PMC (`resultList.result`), OpenAlex (`results`) and best-effort
   **publisher records** into the canonical schema, then the shared linker
   pipeline runs unchanged. Publisher/generic wrappers (IEEE `articles`, Elsevier
   `search-results.entry`, Springer `records`, Dimensions `publications`, Semantic
   Scholar `data`, arXiv `entries`, PubMed esummary `result.uids`, Elasticsearch
   `hits.hits[]._source`, nested `data.documents`) are mapped by named alias and
   grouped under the source `publisher`; every material bucket that carries
   records joins the pipeline (not only the three default adapters). Provenance
   is recorded as `local:<origin>/<source>`.
2. If the case file itself declares material under `source_responses` /
   `responses` / `local_sources` / `provided_responses` /
   `database_responses` / `source_bound` (paths, embedded docs, or a
   `{source: {...}}` envelope), the run imports it automatically and is marked
   `summary.source_bound=true` with `cross_linking.enabled=false`.
   Known sources can mix local files and inline data in one map, e.g.
   `{"responses":{"crossref":"batch.json","openalex":{"results":[]}}}`.
   Empty responses, missing declared files and local parser failures stay
   offline. Inspect `missing_material` when the result is `empty_result`.
3. Without a local declaration or discovered records, the run uses live adapters.

This keeps one entry point for both live and source-bound evaluation; the
dedup/merge/provenance core (`scripts/linker.py`) is byte-identical in either
path.

## Failure handling

| situation | behaviour |
|---|---|
| database HTTP error / timeout | bounded retry (1-2 attempts, honours `Retry-After`), then recorded as `failed` with status and URL; run continues `partial` |
| shared daily budget exhausted (HTTP 429, "Insufficient budget") | not retried; immediate coverage gap |
| zero records | `partial` with the URL kept; an empty result is not an error |
| no `output_contract` in the case | canonical schema emitted; `validation.available=false` |
| contract validation fails | `status` downgraded, `validation.detail` carries the jsonschema error |
| fuzzy-only merge | never silently accepted: emitted to `review_queue` for human arbitration |

## Self-check

A run is trustworthy when all of these hold, and each is machine-checkable from
the outputs:

1. `result.json` parses and `validation.valid` is `true` (or explicitly
   `available: false` because the case supplied no contract).
2. check `source_status[].origin` before interpreting HTTP codes. Local entries have zero attempts. A case declaration may supply a status code. Network entries should have a URL and an HTTP status or error.
3. every merged record has non-empty `source_record_refs` and `field_sources`;
4. `metrics.raw_records - metrics.merged_records ==` the duplicate count, and
   `coverage.single_source_only.count <= metrics.merged_records`;
5. `previews.rendered` is `true` and both preview files are non-trivial.

See `references/output-contract.md` for the full field reference and
`references/dedup-and-merge-rules.md` for the resolution thresholds.
