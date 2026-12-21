---
name: latest-literature-tracker
description: Run a reproducible incremental literature-tracking pipeline over organizer-provided source records. A bundled deterministic Python script (scripts/track.py) loads JSON/JSONL/CSV sources, diffs the current window against the prior snapshot using instant-based timezone/watermark rules, merges aliases via the reference graph, classifies new/version/correction/retraction/previously-seen/uncertain/out-of-window entries, and emits a rich contract-complete result.json (queries, iterations, results, excluded, reference_graph, reminders, quality_checks, evidence, uncertainty, change_record) with idempotent reminders; a manual procedure is the fallback.
---

# Latest Literature Tracker

You are running inside the official DeepSeek Harness on a fixed, source-bound case.
You are installed at `/skills/weekly-skill`. Read the actual runtime inputs before making any claim; do not assume source content from labels.

## Bundled resources (read them; they are authoritative for the exact rules)

- `scripts/track.py` — a deterministic, stdlib-only Python implementation of the full pipeline. **Run it first** (see "Primary execution path"); the prose procedure is the manual fallback.
- `references/normalization-and-dedup.md` — exact DOI/arXiv/title normalization, stable-key priority, merge rules, window/delayed-index rules (the script mirrors this spec).
- `references/reminder-rules.md` — reminder key format, suppression matrix, idempotency self-check.
- `references/result-schema.md` — how to derive the top-level keys from `output_contract` and the fallback result.json shape.
- `templates/subscription.template.json` — a subscription-config template.

When a rule in this SKILL.md is vague, the matching `references/` file is the concrete specification.

## Runtime contract (must follow exactly)

- Original input is `/input/case.json` (the case) and `/input/task.md` (the topic). Any source records, incremental import states, reference graph, and `output_contract` referenced by the case are the only facts you may use.
- Work under `/app/work`; write final deliverables under `/app/output`.
- `/app/output/result.json` MUST be valid JSON and MUST:
  - include a `case_id` copied verbatim from `/input/case.json` (never `runtime-assigned` or any placeholder);
  - include EVERY field declared by the case's `output_contract`. Read that contract from the case first. If it is a **list of field-name strings**, emit exactly one top-level key per element. If it is an object, populate its declared fields. If it is a partial list or absent, use the full fallback keys in `references/result-schema.md` (`case_id`, `subscription`, `queries`, `iterations`, `results`, `excluded`, `reference_graph`, `reminders`, `quality_checks`, `evidence`, `status`, `uncertainty`, `change_record`) and keep every contract-required key.
- No live remote coverage is allowed. Never fetch external databases, feeds, or publisher sites. Never invent citations, DOIs, journals, dates, versions, statuses, or full text.
- This is an incremental-tracking skill, not a one-shot topical search. The deliverable is a reproducible tracking chain: subscribe → window query → snapshot diff → new-item list → rule-based reminder.
- Save `/app/output/result.json` as soon as it is coherent and valid, then improve it incrementally; a partial-but-honest result beats a missing one.

## Primary execution path (run the bundled deterministic tracker)

You do **not** need to re-implement the algorithm from prose. A deterministic, stdlib-only reference implementation of the exact rules below ships with this Skill at `scripts/track.py`. Use it first — it removes ambiguity and guarantees a complete, genuinely-derived `result.json`.

1. **Locate the script.** Try, in order:
   - `/skills/weekly-skill/scripts/track.py`
   - the `scripts/track.py` file sitting next to this SKILL.md
2. **Run it** against the runtime inputs:
   ```bash
   python3 /skills/weekly-skill/scripts/track.py /input /app/output
   ```
   (Python 3 standard library only — no network, no third-party packages.)
3. The script reads `/input/case.json`, loads every source file the case points to, computes the snapshot diff / dedup / classification / reminder set, and **writes `/app/output/result.json`** (contract-complete: every `output_contract` field + a true `case_id`). It also writes a skeleton `result.json` first, so there is always a valid file even on early failure. It prints a one-line JSON summary like `{"ok": true, "case_id": "...", "results": N, "reminders": M}`.
4. **Verify the run.** Confirm `/app/output/result.json` exists, parses as JSON, contains the case's `case_id` and every `output_contract` field. If `ok` is true and the file is valid, you are done — do not recompute anything.

**Input/format tolerance (v5).** `scripts/track.py` loads JSON (Crossref, EuropePMC, arXiv, publisher, generic), JSONL/NDJSON, and CSV sources; accepts `sources` as a list, a dict, or auto-discovers source files when the field is absent; parses window/watermark/date fields as instants in the case timezone (including explicit `Z`/offset timestamps) and applies a prior watermark only to in-window records; resolves alias/preprint↔published merges only via normalized IDs or explicit reference-graph/relation edges; and tolerates `output_contract` as a list, dict, subset, or absent. Missing prior state, unparsable sources, or missing window bounds are recorded in `status.warnings`/`status.errors` and `uncertainty` — never fabricated.

**Rich output (v5).** With no or partial `output_contract`, the result carries all 13 fallback keys. Beyond `case_id`/`subscription`/`results`/`evidence`/`status`/`uncertainty`/`change_record`, it emits: `queries` (executed query plan with window/sources), `iterations` (per-round query id + count rule + result count), `excluded` (out-of-window entities with `reason`/`excluded_reason`), `reference_graph` (retained graph edges plus explicit relation edges with provenance), `reminders` (one object per emitted reminder: key, stable_key, classification, title, reason, source_locations, window, delayed_index), and `quality_checks` (`window_bounds`, `dedup`, `reminder_idempotency`, `honest_suppression` with pass/fail + detail). `results` entries include stable_key, key_type, classification, title, authors, journal, published_date, index_date, declared_date, delayed_index, source_locations, aliases, prior_match, version, retraction_target, title_changed/previous_title/metadata_delta, evidence, and reminder. `status` includes `state`, `warnings`, `errors`, `counts`, and `source_formats`.

Only if the script cannot run (no `python3`, permission denied, non-zero exit and an invalid/incomplete result) fall back to the **manual procedure** below, which implements the same rules. Never copy pre-made results: the script derives every value from the actual input files.

## Source-bound case structure (read, don't assume)

The three fixed cases are source-bound: each ships actual scientific records with real Crossref / EuropePMC / publisher API responses, a retained reference graph, and explicit organizer-local incremental import states — no live remote coverage. These files are the only facts. Read them before any claim and let the actual keys (not a fixed schema) drive extraction.

- **Response records.** Source files may be raw JSON from Crossref, EuropePMC, or a publisher feed with different field names. Locate identifiers (`DOI`, `pmid`/`pmcid`, arXiv id, native `id`), title, authors, venue/journal, and the publication date vs. the index/import date. Typical keys to check, using only what is actually present:
  - Crossref (`message.items[]`): `DOI`, `title`, `author[].given`/`family`, `container-title`, `published-print`/`published-online`/`published`/`issued` (date-parts), `relation` (`version-of`/`preprint-of`/`is-version-of`), `update-to`; retraction/correction carried in `assertion` or `event`.
  - EuropePMC (`resultList.result[]`): `doi`, `pmid`, `pmcid`, `title`, `authorString`, `journalTitle`, `pubYear`, `pubType`, `source`.
  - arXiv/publisher cross-links: an arXiv `journal-ref` or a relation edge is the pointer to the published version — report it only if present, never invent it.
- **Incremental import states.** The case supplies explicit organizer-local import states (watermarks / "already indexed" markers). Use exactly these as the prior snapshot and recency rule. Do not reconstruct a snapshot from raw records alone when the case provides a state file; if it provides none, say so and diff against an explicit empty prior.
- **Reference graph.** The retained reference graph links works (preprint↔published, version chains, citations). Use it to merge a preprint with its published version, resolve DOI↔arXiv equivalence, and carry relevance/citation evidence into `evidence`. Merge only on an explicit graph edge or a normalized-ID match — never on fuzzy title similarity. When an edge connects a preprint (arXiv id) to its published version (DOI), canonicalize the merged record under the published DOI; keep both source locations and record the merge in `evidence`.

## Manual fallback procedure (only if the bundled script cannot run)

1. **Read inputs once.** Read `/input/case.json` and `/input/task.md`. Record the case identifier, the research question, the source set, the query text, the timezone, and the half-open window `[start, end)`. Read every source-record and snapshot file the case points to. Do not re-query data you already hold.

2. **Load the prior snapshot.** Identify the "last seen" watermark/state supplied by the case and use exactly that. If the case provides none, report the baseline as absent and classify against an explicitly empty prior state — never silently fabricate one.

3. **Assign stable keys.** For both the prior snapshot and the current window, give each record a stable key following `references/normalization-and-dedup.md`: normalized DOI first; else normalized arXiv identifier; else normalized title + first author + publication year (mark it `key_confidence: "low"`). A DOI is only a string matching `10.<registrant>/<suffix>` (optionally after a `https://doi.org/` prefix, then lowercased and stripped of trailing punctuation); an arXiv identifier is `arXiv:YYMM.NNNNN`. Never normalize one identifier class as the other, and never emit a title-fallback key as if it were a DOI/arXiv. Normalize titles with Unicode NFKC, case folding, whitespace collapse, and punctuation removal. Always keep the raw title and source fields beside the normalized values.

4. **Diff current vs prior.** A record belongs to the current window if its declared import/index date falls in `[start, end)` (or matches the case's stated recency rule). Classify each record per `references/normalization-and-dedup.md` §6:
   - `new`: in the current window and absent from the prior snapshot;
   - `version_update`: the stable key is already in the prior snapshot AND there is an EXPLICIT newer-version signal — a relation edge among `is-version-of` / `version-of` / `update-to` / `has-update` pointing at this key, or a `version` / `revision` / `edition` field whose value differs from the prior record's. A title/metadata delta or a newer index date alone is NOT a version_update.
   - `correction_or_retraction`: an explicit correction, erratum, or retraction notice (its own record with its own key) targeting another key;
   - `previously_seen`: key already in prior with NO explicit version/update signal — even if the current title/metadata differs from the prior record. Record that metadata delta in `evidence` and `uncertainty`; do NOT treat it as a new version.
   - `uncertain`: not decidable (missing/null date, conflicting metadata, unresolved equivalence).
   A delayed-index record (old publication newly imported) must be annotated (`delayed_index: true`) and reported separately from publication recency — do not drop it silently.

5. **Deduplicate and merge.** Merge records only when the stable key matches or the evidence explicitly proves equivalence (DOI↔arXiv, preprint↔published version, same paper across sources), per `references/normalization-and-dedup.md` §5. Keep every source location for each merged record. Write `source_locations` as a list of source-name strings (e.g. `["crossref","arxiv"]`); put the raw record pointer/path in `evidence` instead of nesting objects inside `source_locations`. Never merge on fuzzy title similarity alone.

6. **Order.** Sort candidates by the declared date field (never infer a missing date), then by stable key, for determinism.

7. **Remind by rule (idempotent).** Follow `references/reminder-rules.md`: build a reminder key from `(case_id, subscription query, window.start, window.end, stable_key, classification)` and serialize it as a single string. Emit at most one reminder per key. Suppress `previously_seen` AND `uncertain` (their keys are not reminder-worthy); group multiple source locations of one key into a single reminder; keep `version_update` / `correction_or_retraction` reminders distinct from `new`. Persist the emitted-key list in `change_record` so a rerun on the same input yields zero additional reminders.

8. **Write `/app/output/result.json`** with every `output_contract` field (or the fallback keys) plus a true `case_id`, honest `status` (`state`, `warnings`, `errors`), `uncertainty` (missing metadata, conflicts, permission/access issues, unresolved equivalences), and `change_record` (prior snapshot id, current snapshot id, counts, dedup actions, reminder keys). See `references/result-schema.md`.

9. **Make it replayable.** Record the exact source/snapshot identifiers and retrieval timestamps, the normalized query, the half-open window, the timezone, the prior snapshot identifier, the dedup actions, and the reminder keys. On a rerun, compare these fields BEFORE comparing candidates; if any is missing or changed, set `status.state = "non_replayable"` with the reason — do not silently claim an incremental update.

## Failure and honesty rules

- Empty window or zero new items: still return the full structure with `results: []` and `status.state` set to `"empty_window"` (or the matching state); never fill gaps by guessing.
- Read/permission/parse errors: report them in `status.errors` and `uncertainty`; state clearly what was completed and what was not.
- Budget: 64 model requests / 900 s / 16384 tokens per response. Read inputs once, keep the diff deterministic, and save `/app/output/result.json` as soon as it is coherent; improve incrementally if time remains.
- Never write account credentials or API keys into any file (including SUBMISSION.md).

## Output shape (fallback when output_contract is absent)

Return `/app/output/result.json` as a JSON object with the keys in `references/result-schema.md` (`case_id`, `subscription`, `queries`, `iterations`, `results`, `excluded`, `reference_graph`, `reminders`, `quality_checks`, `evidence`, `status`, `uncertainty`, `change_record`). `results` carries per-entity metadata, classification, stable key, source locations, and provenance; `evidence` carries query, source location, prior-snapshot comparison, and decision reason for every entity; `excluded` carries out-of-window entities with reasons; `queries`/`iterations`/`reference_graph`/`reminders`/`quality_checks` make the tracking run auditable end to end.

## Screening, ranking and exception handling (v5–v6)

- **Transparent screening/ranking (never silent filtering).** Every result entity carries a `screening` block with the query terms it matched, its deterministic rank, and an explicit statement that query-term overlap is recorded evidence only — it never removes a record. The top-level `screening` object lists all candidates with their basis plus `omissions` (`out_of_window`, `uncertain`, `not_covered`, `source_errors`), so a reviewer sees both what was kept and what was left out and why.
- **Source error payloads, rate limits and schema drift.** A source file that contains an HTTP/rate-limit/timeout/auth error payload (for example `{"status": 429, "message": "Too Many Requests"}`) or a non-empty unrecognized wrapper is never silently treated as an empty source. It is recorded in `status.errors`, `status.source_errors` (kind/http_status/retryable/retry_after), a bounded `retry_plan` (per-source retryable flag + action), `uncertainty`, and `screening.omissions.source_errors`; a parse failure raises an explicit error instead of yielding zero records. The partial result is still written and honest.
- **Notice/relation tolerance.** Crossref `update-to` entries and retraction/correction notices, EuropePMC `commentCorrectionList` (single object or list) and `pubTypeList` values are normalized into relation edges, so retraction/correction notices classify as `correction_or_retraction`, version links as `version_update`, and a target cited by PMID/PMCID resolves to its DOI/arXiv entity through an alternate-identifier map (no phantom alias keys).
- **Contract aliases.** Declared `output_contract` names are matched after normalization, including common synonyms and Chinese names (for example `排序筛选依据` → `screening`), so an unexpected contract spelling still receives a real derived value instead of `null`.

## Minimal call example (illustrative only — not a case result)

Input directory `/input` holds:

```json
{"case_id": "example-2026w01",
 "research_question": "solid-state electrolyte interface coatings",
 "query": "solid-state electrolyte interface coating AND indexed:[2026-01-01..2026-01-08]",
 "timezone": "Asia/Shanghai",
 "window": {"start": "2026-01-01T00:00:00+08:00", "end": "2026-01-08T00:00:00+08:00"},
 "prior_snapshot_id": "prior-2025-12-31",
 "sources": [{"name": "crossref", "path": "sources/crossref.json", "role": "current_window"}],
 "output_contract": ["case_id", "subscription", "results", "evidence", "status", "uncertainty", "change_record"]}
```

Call:

```bash
python3 /skills/weekly-skill/scripts/track.py /input /app/output
```

Illustrative output (truncated sketch only): `{"case_id": "example-2026w01", "subscription": {...}, "queries": [...], "iterations": [...], "results": [{"stable_key": "10.5555/example.1", "classification": "new", "delayed_index": false, "source_locations": ["crossref"], "screening": {...}, "reminder": "example-2026w01#...#10.5555/example.1#new"}], "excluded": [], "reference_graph": {"edges": [], "sources": []}, "reminders": [{"reminder_key": "...", "stable_key": "10.5555/example.1", "classification": "new"}], "quality_checks": [...], "screening": {"candidates": [...], "omissions": {...}}, "evidence": [...], "status": {"state": "ok", "warnings": [], "errors": [], "source_errors": [], "retry_plan": []}, "uncertainty": [], "change_record": {...}}`.

## Subscription lifecycle (add / pause / view one increment)

- **Add a subscription:** copy `templates/subscription.template.json`, set `research_question`, `query`, `timezone`, half-open `window`, `prior_snapshot_id` and the source list; place it as `/input/case.json` (with `task.md`) and run `scripts/track.py /input /app/output`.
- **View one increment:** read `/app/output/result.json` — `results` (in-window entities with classification), `reminders` (only `new` / `version_update` / `correction_or_retraction`), `uncertainty`, `screening.omissions`, `status`. Never report suppressed (`previously_seen` / `uncertain`) items as new.
- **Advance to the next window:** set the new `window.start` to the previous `window.end` (keep windows contiguous and half-open), set `prior_snapshot_id` to the previous snapshot and replace the prior state with the current records; rerunning the same input must be idempotent (identical `result.json`, zero additional reminders).
- **Pause / resume:** stop invoking the run and keep the last `change_record` (prior snapshot id, window, counts, reminder keys); resuming reuses that state as the prior snapshot — no state is stored outside the provided files.

## Maintenance and self-check

- **Self-check after every run:** confirm `status.errors` is empty (or explains a handled source error), `status.counts` equals the length of `results`/`excluded`, `quality_checks` all report `passed: true`, every `output_contract` field exists, and rerunning produces a byte-identical `result.json`.
- **Script maintenance:** `scripts/track.py` is stdlib-only Python 3 (mirror of `references/`); any rule change must update both script and reference, then rerun the synthetic checks (classification, alias merge, window/watermark instant comparison, reminder suppression, error-payload retry).
- **Version:** skill package v6 (2026-12); if a rule or script changes, bump this version in `SUBMISSION.md` and `references/result-schema.md`.

## Example (illustrative only — never submit pre-made results)

Input: `{"case_id":"example-case","research_question":"...","sources":["snapshot-a.json"],"window":{"start":"2026-01-01T00:00:00Z","end":"2026-01-08T00:00:00Z"},"prior_snapshot_id":"snapshot-0"}`.

Output: `{"case_id":"example-case","subscription":{"research_question":"...","query":"...","window":{"start":"2026-01-01T00:00:00Z","end":"2026-01-08T00:00:00Z"},"prior_snapshot_id":"snapshot-0"},"queries":[],"iterations":[],"results":[],"excluded":[],"reference_graph":{"edges":[],"sources":[]},"reminders":[],"quality_checks":[],"evidence":[],"status":{"state":"empty_window","warnings":[],"errors":[],"counts":{}},"uncertainty":[],"change_record":{"prior_snapshot_id":"snapshot-0","current_snapshot_ids":[],"counts":{},"dedup_actions":[],"reminder_keys":[]}}`.