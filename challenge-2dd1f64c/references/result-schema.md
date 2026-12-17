# `result.json` schema and contract handling

`scripts/run.py` writes `/app/output/result.json` twice: first a contract-complete
skeleton before screening, then the full result. The file is always valid JSON
after either write.

## 1. Resolving `output_contract`

`scripts/contract_parse.py` resolves the runtime `output_contract` in this
first-match order:

1. `list[str]` → each string is a top-level field name;
2. object with `required` and/or `fields` → those strings plus any
   `properties` keys (schema shape);
3. object whose values are strings → the keys are field names (path-map shape);
4. anything else → no field names, with a warning (unknown shape).

Absent contract → shape `missing`. JSON-Schema structural keywords such as
`type`, `properties`, `required`, `items` are never emitted as field names.

The resolved list is copied into `_contract` and used to fill the result.
`case_id` is always copied byte-for-byte from the input and is never replaced by
a placeholder; on unreadable input the result uses `case_id: "input_error"`.

## 2. Top-level keys

The full result always contains these canonical keys, plus every resolved
contract field:

| Key | Content |
|---|---|
| `case_id` | input `case_id` (or `input_error`) |
| `status` | `ok`, `ok_no_keep`, `empty_input`, `partial_contract`, or `input_error` |
| `topic` | first resolved query text, or the case title, or `unknown` |
| `queries` | de-duplicated query-like texts resolved from the case |
| `screening` / `records` | every screened record (same list; synonym aliases) |
| `ranked` | every canonical record in final rank order, each with `rank` |
| `ranking` | `k_kept`, `n_canonical`, `tie_break`, adjacent-tie count, note |
| `evidence` | flattened evidence rows (`record_id`, `decision`, `source_locator`, span fields) |
| `conflicts` | near-duplicate metadata disagreements for human review |
| `deduplication` | counts, merge rule, merge records with `decision_variants` |
| `coverage` | input/canonical counts, `by_decision`, missing-metadata list |
| `validation` | boolean self-checks and contract metadata (see below) |
| `uncertainty` | explicit limitations, missing fields, unresolved query, custom fields |
| `sources` | runtime input provenance (`case.json`, record and query counts) |
| `changes` | run timestamp, engine path, rubric query terms |
| `_contract` | resolved contract summary for audit |

A declared field whose name matches a canonical key is filled with that key's
content. For other names the engine looks for a synonym (`FIELD_SYNONYMS` in
`screen_rank.py`, for example `decisions` → `screening`, `justifications` →
`evidence`, `search_queries` → `queries`, `order` → `ranked`). If no synonym
matches, it emits a labelled structured summary (`note`, counts, `see` pointers)
and records the field name in `validation.custom_fields` and in `uncertainty`.
A field is never silently dropped.

## 3. Screened record fields

Each entry in `screening` contains: `record_id`, `index`, `title`,
`abstract_present`, `year`, `venue`, `doi`, `authors`, `decision`,
`rubric_conditions`, `relevance_proxy`, `confidence`, `reason`, `evidence`
(list of `{field, locator, term, snippet}`), `source_locator`, `ambiguity`, and
`field_map`. Canonical records add `duplicate_group`.

## 4. Validation

`validation` is finalized only after all contract fields have been filled, so a
custom field cannot leave a stale `pass` flag. Boolean checks:

- `all_records_screened`;
- `every_decision_has_locator`;
- `every_decision_has_reason`;
- `k_le_n`;
- `case_id_present`;
- `all_contract_fields_present`.

Non-boolean audit fields: `contract_shape`, `contract_fields`, `custom_fields`.
`validation.pass` is true only when every boolean check is true.

## 5. Failure behaviour

| Situation | Status | Result |
|---|---|---|
| unreadable or malformed JSON | `input_error` | minimal parseable JSON with the exception text in `uncertainty` |
| empty candidate list | `empty_input` | contract-complete result with zero records |
| missing/unknown contract shape | `partial_contract` | warning in `uncertainty`, records still screened |
| query text absent | `ok` / `ok_no_keep` / `empty_input` | decisions default to `uncertain`/`exclude` and `reason` says so |
| no keep records | `ok_no_keep` | full ranked list still returned |

The engine never writes an official score, a fabricated score, or a fabricated
human-review result into `result.json`.
