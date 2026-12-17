---
name: literature-screening-ranking
version: 0.3.0
description: Screen and rank a fixed set of literature candidates against a research question, with every keep/uncertain/exclude decision backed by a source locator and a quoted evidence span. Parses the runtime output_contract at run time (never hardcodes field names), writes a contract-complete /app/output/result.json before doing any work, screens every record with no truncation, collapses preprint/published duplicates with a stated merge rule, escalates genuine conflicts, then ranks the kept set with an explicit tie-break and reports k. Use when a finite candidate snapshot must be screened against a research question and delivered as a reviewable ranked result.
---

# Literature screening and intelligent ranking

Turns a fixed candidate snapshot into an auditable screening result: every
candidate gets a relevance decision with a reason and a quoted evidence span, the
kept set gets a stable rank order with an explicit tie-break, and duplicates /
version variants / conflicting metadata at the input are handled as **input
fixtures**, never fabricated as answers.

This Skill is an *auditable deterministic baseline*, not a black-box ranker: the
same `case.json` always yields the same `result.json`, and every number can be
traced to a matched term in a real field.

## Hard rules

1. Only material supplied under `/input`. The snapshot is finite; never claim
   live-database recall. `search09` duplicate exports / conflicting opinions are
   labelled **input fixtures**, not expected answers.
2. Never hardcode contract field names. Resolve `output_contract` at run time
   with `scripts/contract_parse.py` (handles all four documented shapes plus the
   real `properties`-only shape).
3. `result.json` always carries `case_id` (byte-for-byte from the input, never a
   placeholder) plus **every** resolved contract field. It exists from the first
   step and is rewritten after each object; it is never left unparseable.
4. Every judgement carries a `source_locator` (record id / file / field) and, for
   non-excluded records, at least one `evidence` span quoting the matched text.
   No locator, no claim. Never fill a gap with `0`; use `"unknown"` and say so.
5. Screen **all** records (no truncation at the screening stage). Report `k` as
   the size of the keep tier, not a silent cut.
6. Handle empty candidate sets, missing abstract/year, duplicate/version
   variants, mass ties, and broken input explicitly in `status` / `uncertainty`.

## Fixed opening

**Step 1 — read the contract.** Read `/input/case.json` and `/input/task.md`.
Resolve the field list:
```
python3 scripts/contract_parse.py /input/case.json
```
Copy `case_id` exactly.

**Step 2 — write the skeleton now.**
```
python3 scripts/run.py --case /input/case.json --out /app/output/result.json
```
This writes a contract-complete skeleton first, then the full result; if step 1
fails it still writes a parseable file with `status:"input_error"`.

## Procedure

The engine `scripts/screen_rank.py` implements Steps 3–6. It discovers the
candidate list and the title/abstract/year/venue/doi fields from common aliases
and from nested containers, so it does not assume a fixed `case.json` schema.

**Step 3 — inventory the candidate set.** `discover_records()` finds the record
list (keys `candidates`, `records`, `papers`, `articles`, … anywhere up to 4
levels deep, including under `input`/`data`/`materials`). Every record is
enumerated; nothing is skipped silently.

**Step 4 — screen every record.** For each record the engine builds a rubric from
the query text (`query`/`queries`/`research_question`/`question`/`topic`) and
tests term overlap in the title (weight 2) and abstract (weight 1). Decision:
- `keep` — distinct query-term coverage ≥ 0.34 (or ≥ max(2, ceil(0.34·n))),
- `uncertain` — at least one term but below the keep bar, or a title-only keep
  that cannot be verified (downgraded and flagged),
- `exclude` — no query term occurs in title or abstract.

Each decision records `rubric_conditions` (object / method / design / population
hits), a `relevance_proxy`, a confidence, a human-readable `reason`, quoted
`evidence` spans and a `source_locator`. Evidence spans are located with the same
light stemmer used by the rubric (so `therapies` is locatable for the stem
`therapy`), and `reason` lists every distinct matched term rather than a
truncated prefix.

**Step 5 — deduplicate and resolve conflicts.** Titles are normalized (lowercase,
version words such as `preprint`/`v2`/`erratum` stripped) and grouped. The
canonical variant is chosen by the stated merge rule *published venue > field
completeness > decision tier > first index*. Near-duplicates that disagree on
year / DOI / venue are written to `conflicts` for human review instead of being
guessed away.

**Step 6 — rank the kept set.** One ordered list with the explicit tie-break
*decision tier (`keep` < `uncertain` < `exclude`) → relevance proxy desc →
evidence count desc → distinct query terms desc → year desc → record_id asc*.
`ranking.k_kept`, `ranking.tie_break` and the number of adjacent ties broken by
secondary keys are reported.

**Step 7 — write the result and a status note.** `result.json` includes queries,
per-record decisions, evidence, conflicts, dedup summary, coverage, `validation`,
honest `status`, `uncertainty` and `changes`. Status is one of `ok`,
`ok_no_keep`, `empty_input`, `partial_contract`, `input_error`. Do not fabricate
papers or an official score.

## Resources

- `scripts/contract_parse.py` — runtime `output_contract` resolver (stdlib only).
- `scripts/screen_rank.py` — screen/dedup/rank engine (stdlib only, offline).
- `scripts/run.py` — entrypoint: skeleton first, then the full result.
- `references/screening-rubric.md` — decision tiers, rubric dimensions, evidence
  locator format, merge/rank rules and when a human must review.
- `references/result-schema.md` — `result.json` keys, `output_contract` shapes,
  status values and validation fields.
- `tests/test_contract_parse.py` — four-shape contract self-test.
- `tests/test_run_skeleton.py` — contract/skeleton/fallback self-test.
- `tests/test_screen_rank.py` — end-to-end engine test on a 9-record fixture.
- `tests/test_regressions.py` — stem-span, tie-break, dedup-order, reason and
  custom-field validation regressions.
- `tests/fixtures/case_rehearsal_9.json` — synthetic rehearsal fixture (NOT an
  organizer case): 9 attributed papers with a version duplicate and a
  conflicting-opinion record, per the documented contract.

## Self-check before finishing

- [ ] `result.json` parses and contains `case_id` + every contract field.
- [ ] Every candidate has a decision, a reason and a source locator.
- [ ] Every non-excluded decision cites a quoted evidence span.
- [ ] `keep` set is ranked with the stated tie-break; `k_kept` reported.
- [ ] Duplicates/version variants and missing metadata are explicitly handled.
- [ ] `status` and `uncertainty` state what is done vs not done, and no official
      score is claimed.
- [ ] `python3 tests/test_screen_rank.py` prints `RESULT: ALL PASS`.
- [ ] `python3 tests/test_regressions.py` prints `RESULT: ALL PASS`.

## Limits

- Relevance is a transparent lexical proxy over the finite snapshot. It is not
  the organizer's `human_review_only` score and not a qrels metric; the official
  grade is manual.
- No live-database recall and no neural/active-learning stage is claimed here;
  those are separate, pre-registered directions.
- If `case.json` carries no resolvable query text, decisions default to
  `uncertain`/`exclude` and the reason says so.
