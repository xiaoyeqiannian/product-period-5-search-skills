# Screening and ranking rubric

This file is the concrete specification behind `SKILL.md` Step 4–Step 6. The
engine `scripts/screen_rank.py` implements it with the Python standard library
only; no network and no model calls are made at runtime.

## 1. Inputs and scope

- The only facts are the records in the finite snapshot supplied under `/input`
  (normally `/input/case.json`, with the task statement in `/input/task.md`).
- The Skill never claims live-database recall and never fabricates citations,
  years, venues, abstracts or review decisions.
- Every record in the discovered candidate list is screened. There is no
  truncation at the screening stage; `ranking.k_kept` is the size of the keep
  tier, not a cutoff.

## 2. Query terms

Query-like fields are collected from the case object (and its nested
`input`/`data`/`case`/`materials`/`payload`/`corpus`/`dataset`/`source_data`/
`snapshot` containers) using these key names, case-insensitively:

`query`, `queries`, `research_question`, `question`, `topic`, `objective`, `aim`,
`search_query`, `title`, `prompt`.

Strings and lists of strings are accepted and de-duplicated in first-seen order.
The rubric uses a light, language-agnostic tokenizer and stemmer:

- lowercase `[a-z0-9]+` word tokens;
- drop tokens shorter than 3 characters and English stopwords;
- strip a trailing `ies` → `y`, `es` (except `ses`), `s` (except `ss`), and
  `ing` for longer tokens.

The resulting query-term list is reported in
`changes[0].rubric_query_terms`.

## 3. Decision rubric

For each record, title tokens and abstract tokens are compared with the query
terms. A title hit is stronger evidence than an abstract hit:

- `relevance_proxy = min(1.0, (2 * title_hits + 1 * abstract_hits) / (2 * n_query_terms))`
- `distinct` = union of query terms hit in title or abstract
- `coverage = len(distinct) / n_query_terms`

Decision tiers:

| Decision | Rule |
|---|---|
| `keep` | `coverage >= 0.34` **or** `len(distinct) >= max(2, ceil(0.34 * n_query_terms))` |
| `uncertain` | at least one distinct query term, but below the keep bar; **or** a title-only `keep` (no abstract) is downgraded to `uncertain` and flagged |
| `exclude` | no query term occurs in title or abstract |

Additional rule: if no query text resolves from the case, decisions default to
`uncertain` when the record has a title or abstract and `exclude` otherwise, and
`reason` says the query could not be resolved.

Each screened record carries:

- `rubric_conditions`: which query terms and method/design/population term sets
  were hit (the latter are reported for review; they do not change the tier);
- `relevance_proxy`, `confidence`, `reason`, `ambiguity`;
- `evidence`: quoted spans with field, locator, matched stem and snippet;
- `source_locator`: `case.json::records[<index>]::<title-field>`.

## 4. Evidence spans and locators

A hit is only reported with a real span. `_find_spans` walks word tokens in the
field and compares the light stem of the token with the rubric term, so
inflected forms are locatable (for example `therapies` for the stem `therapy`).
The span uses half-open character offsets into the original field text, and the
snippet is the surrounding text with newlines replaced by spaces. The locator
format is `<field>:<start>-<end>`.

## 5. Deduplication and conflicts

1. Normalize the title: lowercase, remove version words (`preprint`, `pre-print`,
   `accepted manuscript`, `author manuscript`, `early access`, `vN`,
   `version N`, `draft`, `supplementary`, `erratum`, `correction`, `retracted`),
   replace non-alphanumeric runs with spaces, collapse whitespace.
2. Group records with identical normalized titles. Records without a title get
   an isolated group keyed by their input index.
3. Pick one canonical record per group using this exact order:

   **published venue > field completeness > decision tier (keep < uncertain <
   exclude) > first input index**

   A venue containing `preprint`, `biorxiv`, `medrxiv`, `arxiv` or
   `research square` counts as non-published. Field completeness weights:
   abstract 3, year 2, venue 2, DOI 1, authors 1.
4. Record the group key, size, kept/collapsed record ids, the observed
   `decision_variants`, and the merge rule. If members disagree on year, DOI or
   venue, append a `near-duplicate metadata disagreement` entry to `conflicts`
   for human review instead of guessing the correct metadata.
5. Report `deduplication` counts (`input_records`, `canonical_records`,
   `duplicate_groups`, `collapsed`) and the merge list.

## 6. Ranking

All canonical records are returned in one ordered list. The sort key is:

1. decision tier (`keep` < `uncertain` < `exclude`);
2. `relevance_proxy` descending;
3. evidence count descending;
4. number of distinct query terms in the evidence descending;
5. publication year descending (numeric, 0 if unparsable);
6. `record_id` ascending.

The ranking block reports `k_kept`, `n_canonical`, the tie-break text and
`adjacent_ties_broken_by_secondary_keys`.

## 7. Limits and human review

- Relevance is a transparent lexical proxy over the finite snapshot. It is not
  the organizer's `human_review_only` score and not a qrels metric.
- An abstract whose stated population, design or intervention clearly contradicts
  the research question is **not** silently promoted by this deterministic
  rubric; reviewers should use `rubric_conditions`, `reason`, `uncertainty` and
  `conflicts` to decide whether to re-tier it.
- Missing records, missing fields, empty candidate sets and broken input are
  reported in `status`, `uncertainty`, `coverage.missing_metadata` and
  `validation`; a gap is never filled with a fabricated value.

## 8. Reusing this rubric

To adapt the Skill to a new domain, keep the decision/evidence/output contract
and adjust the term sets (`METHOD_TERMS`, `DESIGN_TERMS`, `POPULATION_TERMS`) and
the coverage threshold only with a documented reason. Re-run
`tests/test_screen_rank.py` and `tests/test_regressions.py` after any change.
