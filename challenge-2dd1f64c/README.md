# Literature screening & intelligent ranking — Skill candidate

Challenge `challenge-2dd1f64c` · edition 2026-12 · candidate `att-8245f415ef`
(consolidated from the frozen baseline and the two succeeded round-1
improvement attempts).

Runnable Skill that screens every candidate in a finite literature snapshot
against a research question, collapses duplicates/version variants, escalates
conflicts, and ranks the kept set with an explicit tie-break — writing a
contract-complete `/app/output/result.json` from the first step.

The engine is deterministic, offline and standard-library only. It is an
auditable baseline, not a black-box ranker: the same `case.json` always yields
the same `result.json`, and every number traces back to a matched term in a real
field.

## Files

| File | Role |
|---|---|
| `SKILL.md` | Skill frontmatter + screening/ranking procedure, hard rules, limits |
| `scripts/contract_parse.py` | Resolves `output_contract` into field names (stdlib only) |
| `scripts/screen_rank.py` | Screen / dedup / rank engine (stdlib only, offline) |
| `scripts/run.py` | Entrypoint: contract-complete skeleton first, then full result |
| `references/screening-rubric.md` | Exact decision tiers, stem/span rules, dedup and ranking rules |
| `references/result-schema.md` | `result.json` keys, contract shapes, statuses, validation |
| `tests/test_contract_parse.py` | Four-shape + boundary contract resolver self-test |
| `tests/test_run_skeleton.py` | Contract/skeleton/input-error fallback self-test |
| `tests/test_screen_rank.py` | End-to-end engine test on the 9-record fixture |
| `tests/test_regressions.py` | Stem-span, tie-break, dedup-order, reason, custom-field regressions |
| `tests/fixtures/case_rehearsal_9.json` | Synthetic rehearsal fixture (not an organizer case) |

## Changes in this consolidated candidate

1. **Stem-aware evidence spans** (from `att-2232c9ada3`): `_find_spans` now
   matches the light stem of each word token, so inflected forms such as
   `therapies` are located for the stem `therapy` instead of producing a hit
   without a span.
2. **Evidence-first ranking tie-break** (from `att-229f60478b`): after relevance
   proxy and evidence count, the ranker uses distinct query terms before year
   and record id, reducing reliance on input-order/recency tie-breaks.
3. **Dedup merge order fixed**: the implemented merge key now matches the declared
   rule `published venue > completeness > decision tier > first index` (the old
   key compared decision tier before completeness), and merged groups record
   their observed `decision_variants`.
4. **Validation finalized after field mapping**: `validation.pass` is computed
   only after every contract field is filled, and `all_contract_fields_present`
   plus `custom_fields` make custom-contract handling auditable.
5. **Complete uncertain reasons**: the matched-term list in an `uncertain`
   reason is no longer sliced to five characters.
6. **Delivery artifacts**: added `SUBMISSION.md`, two reusable reference
   documents, regression tests, and a live `GITHUB_URL.txt` link to the public
   work directory.

## Verification (re-runnable, all exit 0)

```
cd attempts/att-8245f415ef/candidate
python3 tests/test_screen_rank.py
python3 tests/test_contract_parse.py
python3 tests/test_run_skeleton.py
python3 tests/test_regressions.py
```

All tests are self-contained: the fatal assertions use the bundled synthetic
fixtures, so they pass on any machine and read no author-personal paths.

`tests/test_screen_rank.py` runs the real engine and `run.py` and asserts:
`case_id` copied exactly; every contract field present; 9/9 records screened;
every decision has decision+reason+locator; all three tiers produced; off-topic
record excluded; the version duplicate collapsed (9→8) and its metadata
disagreement escalated to `conflicts`; ranks form a 1..n sequence with keep
before uncertain before exclude; `k_kept` reported; evidence spans present; no
official score claimed; empty input → `empty_input`; broken JSON → `input_error`;
deterministic across runs.

## Limits / open

- The organizer's real `case.json` files are only supplied at evaluation time;
  the engine is validated on the synthetic fixture and on general schema shapes.
- Relevance is a transparent lexical proxy over the finite snapshot, not the
  organizer's score and not a qrels metric. The official grade is external.
- No live-database recall and no neural/active-learning stage is claimed.
- The Skill does not fabricate an official score; any platform score is
  recorded separately from this deliverable.
