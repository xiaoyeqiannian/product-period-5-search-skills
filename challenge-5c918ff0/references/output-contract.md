# result.json field reference

`result.json` is always written, even on failure, and always contains `case_id`.
When the case supplies `output_contract`, every required field is present; the
canonical fields below are additionally emitted so the evidence survives whatever
the contract happens to name things.

## Top level

| field | type | meaning |
|---|---|---|
| `case_id` | string | copied verbatim from `/input/case.json`; never a placeholder |
| `status` | string | `success` / `partial` / `empty_result` / `contract_invalid` / `failed` |
| `topic` | string | the resolved research intent actually searched |
| `summary` | object | counts, requested vs responded databases, timestamps |
| `records` | array | merged unique papers, ranked (see below) |
| `queries` | array | one row per source entry: origin, source, query, URL, status, returned |
| `query_log` | array | same entries with attempt count and report notes |
| `source_status` | array | per-entry audit incl. `http_status`, `error`, `reported_hits` |
| `coverage` | object | per-source field-presence rates, single-source-only, gaps |
| `deduplication` | object | strategy, keys, counts, every merge edge, review queue |
| `conflicts` | array | records whose merged fields had disagreeing sources |
| `uncertainties` | array | typed honesty list (see below) |
| `missing_material` | array | databases that failed, with their error |
| `gaps` | array | every non-`ok` source status |
| `review_queue` | array | fuzzy-only merges awaiting human arbitration |
| `metrics` | object | flat counts for quick checking |
| `changes` | array | ordered change log of what the run did |
| `cross_linking` | object | whether/how DOI cross-linking ran |
| `limitations` | array | explicit scope limits |
| `previews` | object | `pdf`, `png`, `rendered` |
| `artifacts` | object | absolute paths of every produced file |
| `run` | object | timestamps, budget and contract source |
| `validation` | object | jsonschema outcome against the case contract |
| `_contract_defaults` | array | required names that fell back to an empty value (should normally be absent) |

## A merged record

| field | meaning |
|---|---|
| `rank`, `record_id` | position by relevance; stable id |
| `title`, `authors`, `journal`, `year`, `doi`, `pmid`, `pmcid`, `openalex_id`, `type`, `volume`, `issue`, `pages`, `abstract`, `mesh` | merged values |
| `references` | outbound citation/reference list, unioned across the merged members |
| `sources` | databases that returned this paper |
| `source_record_refs` | unique raw record pointers |
| `source_snapshots` | SHA-256 digests per pointer, excluding run time, query and import origin. Legacy state lacks original content and counts once per pointer as `legacy`. A new observation cannot be compared to that unknown version. |
| `source_queries` | exact queries that produced the members |
| `duplicate_count` | number of distinct normalized source snapshots for this paper |
| `identity_key` | e.g. `exact_doi`, `exact_pmid+fuzzy_title_year`, `singleton` |
| `identity_confidence` | `high` (strong identifier) or `medium` (fuzzy only) |
| `field_sources` | `{field: winning database}` — the per-field audit trail |
| `field_conflicts` | non-winning distinct values with their source |
| `only_in_one_source` | true when a single database returned it |
| `relevance` | transparent screening score plus its components and method note |

## Uncertainty kinds

`source_unavailable`, `systematic_field_gap`, `merge_needs_review`,
`contract_missing` — each names the affected source/field and the impact.

## Contract shapes

Three `output_contract` forms are accepted, because case files have arrived in
more than one shape:

| shape | example | handling |
|---|---|---|
| JSON Schema | `{"type":"object","required":[...],"properties":{...}}` | every required name present; unknown names filled with a type-correct empty value; strict `jsonschema` validation |
| flat field map | `{"case_id":"string","records":"array"}` | keys are field names, values are type hints; presence checked (not a JSON Schema, so no strict validation) |
| name list | `["case_id","records"]` | presence checked |

Unknown required names are mapped through a semantic alias table (e.g.
`papers`/`candidates`/`results` -> `records`, `databases` -> `source_status`).
A name that cannot be mapped is filled with a type-correct empty value **and
listed under `_contract_defaults`**, so a missing mapping is visible in the
output rather than silently wrong.

## Validation semantics

- `validation.available: true, valid: true` — the contract was checked with
  `jsonschema` and passed.
- `available: true, valid: false` — the contract was checked and failed; the
  jsonschema error is in `validation.detail` and `status` is not `success`.
- `available: false` — no contract was supplied (or `jsonschema` is missing, in
  which case required-key presence is still checked).

## Search audit

`summary.search_network_attempts` sums adapter-reported attempts, excluding DOI enrichment.
The query on a local row describes the plan. Its `origin` is `local_import`,
`local_missing`, or `case_declaration`. Only the last can carry a declared HTTP
code. Live rows distinguish `network` from `unattempted`. In evidence.jsonl
network entries use type `request` and other audit entries use their origin.
