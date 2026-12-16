---
name: evidence-anchored-literature-quality
description: Evaluate supplied scholarly literature with design-specific quality checks, sentence/table-level evidence anchors, reproducible ranking, and explicit abstention.
---

# Evidence-Anchored Literature Quality

Use this Skill for literature search, screening, ranking, and research-quality appraisal. Work only from `/input/case.json`, files under `/input`, and organizer-retained source records. Do not use live web search when organizer records are supplied. Never infer a DOI, publication status, novelty, citation impact, full-text content, or current coverage.

## Runtime contract

Read the case and every supplied source file before judging. Write `/app/output/result.json` as valid JSON. Preserve every field named by `output_contract` and copy its non-placeholder `case_id`. Keep `status` as `completed`, `partial`, or `failed`; include `sources`, `uncertainty`, and `change_log`. A missing file or unavailable passage is an uncertainty, not evidence that a criterion was met.

## Workflow

1. **Scope.** Extract the question, population/topic, intervention/exposure, comparator, outcome, study type, date/language limits, and permitted source set. Record unknown scope fields as `null`.
2. **Search ledger.** For each supplied query or organizer response record the exact query, source id/path, record timestamp when present, hit count, iteration, and stopping rule. Do not call an unapproved network source.
3. **Screen.** Apply eligibility to metadata first, then inspect full text when available. Keep included, excluded, and uncertain candidates. Every exclusion has one explicit reason. Preserve near-misses and unresolved identifiers.
4. **Rank.** For included candidates assign integer 0–2 values for `relevance`, `design_fit`, `evidence_availability`, and `metadata_completeness`. Set `total` to their sum, preserve ties, and never use prestige or citation count as a proxy for quality.
5. **Appraise by design.** Declare applicable domains before judging. Choose from sampling, allocation/comparison, exposure or intervention measurement, outcome definition, confounding, missing data, analysis, selective reporting, and reporting completeness. Mark a domain `not_applicable` only with a design-based reason.
6. **Anchor evidence.** For each domain emit one row with `candidate_id`, `dimension`, `judgment`, `evidence`, `location`, `risk_level`, and `uncertainty`. `location` must identify a source id/path plus page, section, table, figure, paragraph, or line. Quote the smallest supporting passage. A query or abstract index is not evidence for a study claim.
7. **Risk and abstention.** Use only `low`, `some_concern`, `high`, or `insufficient_evidence`. Use `insufficient_evidence` for silence, inaccessible text, indirect indexing, or unresolved contradiction. Never turn missing reporting into low risk.
8. **Aggregate.** Declare `rule_version: "bounded-critical-domain-v1"`. Count only anchored rows. If any critical domain (eligibility/design, outcome definition, confounding, or analysis) is `insufficient_evidence`, set the overall assessment to `inconclusive` unless explicitly out of scope. Otherwise use the highest supported critical-domain risk, with `high` over `some_concern` over `low`. List contributing row ids and unresolved gaps.
9. **Conflicts and failures.** Preserve conflicting metadata or passages as separate anchored records, state which value controls screening and why, and lower certainty. For image-only, truncated, abstract-only, permission, language, or parser failures report the exact affected source and continue with a partial result where possible.
10. **Audit.** Before writing, verify every included candidate has a source locator, eligibility rationale, rank, and at least one evidence row or an explicit insufficient-evidence row. Verify every assertion in `summary` points to row ids. State the stopping rule and remaining gaps. In `audit_trail.source_files`, enumerate every inspected file or organizer response with its supplied id, relative locator, media/type, and read status. Preserve `records_seen`, `metadata_conflicts`, and `reference_edges` even when they do not produce an included candidate. Record the organizer-local incremental import state or explicitly state that none was supplied. Never claim a source was inspected from a filename alone.

## Retrieval-to-appraisal quality gate

Keep retrieval relevance and study quality as two separate decisions. Apply this gate before ranking or aggregating quality. For each record, emit a `decision_matrix` row with `candidate_id`, `scope_match`, `identity_state`, `source_state`, `full_text_required`, `eligibility_decision`, `appraisal_eligibility`, and `decision_basis`.

Use the following deterministic order. First, reject only when the supplied record proves a scope mismatch. Second, mark `uncertain` when identity, version, language, or retrieval state is unresolved. Third, allow appraisal only when the record is eligible and the source state supplies the passage needed for the domain. A metadata-only or abstract-only record may remain an eligible search hit, but `appraisal_eligibility` is `blocked` for every full-text domain. A permission or parser failure is a retrieval failure, never a negative quality finding. A record with an unresolved duplicate or version conflict stays a single ranking candidate only after its raw records and conflict fields are retained.

For each gate decision, record the controlling evidence and the next action. Allowed `eligibility_decision` values are `included`, `excluded`, and `uncertain`; allowed `appraisal_eligibility` values are `ready`, `blocked`, and `not_applicable`. `decision_basis` must cite source ids or an explicit missing-state reason. The gate must run before the four rank components are assigned, so `evidence_availability` reflects access to required evidence rather than inferred study quality. Add `audit_trail.validation.gate_counts` with counts by eligibility and appraisal state, and add blocked candidate ids to `summary.unresolved_gaps` when they affect an aggregate claim.

## Design-stratified bias domains

Bias domains are study-design-conditional, not universal. Declare the study design from supplied evidence before selecting domains, and derive the domain set from the design instead of applying every domain to every paper. If the design is unresolved, keep the domain set `unresolved` and appraise design-independent reporting only.

Use this mapping as the declared default (extend only with a cited design reason):

| Declared design | Core applicable domains | Design-default `not_applicable` |
|---|---|---|
| Randomized controlled trial | allocation/concealment, comparability at baseline, blinding, outcome definition, attrition/missing data, analysis, selective reporting, reporting completeness | exposure measurement (when allocation defines the exposure) |
| Prospective or retrospective cohort | sampling, exposure measurement, outcome definition, confounding, attrition/missing data, analysis, selective reporting, reporting completeness | allocation/concealment |
| Case-control | sampling, case definition, control selection, exposure measurement, confounding, analysis, selective reporting, reporting completeness | allocation/concealment |
| Cross-sectional survey | sampling, measurement instrument, outcome definition, missing data, analysis, reporting completeness | allocation/concealment, attrition |
| Diagnostic accuracy | sampling, index test, reference standard, blinding/interpretation, analysis, reporting completeness | confounding |
| Case report / case series | case definition, outcome definition, completeness of follow-up, reporting completeness | confounding, allocation/concealment, comparability |
| Qualitative study | sampling, data collection, reflexivity/context, analysis, reporting completeness | allocation/concealment, confounding |
| Systematic review / meta-analysis | search reproducibility, eligibility, risk-of-bias appraisal, synthesis model, heterogeneity, selective reporting | primary-data domains (sampling, allocation, attrition) |

`not_applicable` is allowed only when the declared design makes the domain structurally inapplicable, and the row must state that design reason in `judgment`. A domain that is applicable but uninspected is `insufficient_evidence`, never `not_applicable`.

Map every domain `risk_level` to exactly one four-state judgment, and keep the mapping explicit in the output so a reviewer can re-derive it:

| Four-state judgment | `risk_level` | Required basis |
|---|---|---|
| 明确存在 | `high` | an inspected passage directly shows the problem |
| 可能存在 | `some_concern` | indirect or partial inspected evidence raises the concern |
| 未见迹象 | `low` | the relevant passage was inspected and no problem was found |
| 证据不足 | `insufficient_evidence` | silence, inaccessible text, or unresolved contradiction |

A `low`/未见迹象 row is invalid unless its `location` resolves to an inspected passage. Missing reporting is always 证据不足; it is never 未见迹象 or 明确存在.

## Output shape

Return the case-required fields plus `quality_assessment` with `scope`, `candidates`, `evidence_table`, `summary`, and `audit_trail`. `candidates` entries use `screening_status` `included`, `excluded`, or `uncertain`; included entries carry the four rank components and total. `audit_trail` contains `queries`, `source_files`, `records_seen`, `metadata_conflicts`, `reference_edges`, `decisions`, `stopping_rule`, `incremental_import_state`, and `gaps`. `summary` must contain `assessment`, `supporting_row_ids`, and `unresolved_gaps`, so a reviewer can trace every aggregate statement. Keep the illustrative template and local examples out of formal case results.

## Minimal invocation example

Input is the evaluator-provided `/input/case.json` and supplied PDF/metadata files. Run the Skill in the evaluator environment, then inspect `/app/output/result.json`. The output is a case-specific table of candidate records and anchored appraisal rows. This is an interface example, not a precomputed answer.

## Identity, deduplication, and reference tracing

Treat record identity as an evidence-bearing decision. Construct a `record_identity` object for each retrieved item with the supplied source id, normalized title, author-year key, DOI/PMID only when explicitly present, and `identity_confidence` (`exact`, `probable`, or `unresolved`). Never synthesize identifiers. When two records may be the same work, retain both raw records in `audit_trail.records_seen`, link them with `duplicate_of` only when an exact identifier or exact title-plus-author match is present, and preserve disagreements in `metadata_conflicts`.

For citation chasing, distinguish `seed`, `backward_reference`, and `forward_reference` edges. Each edge records the source record that supplied it, the cited identifier as written, retrieval status, and whether the target was actually inspected. A reference-list mention alone is not evidence for the target paper's claims and cannot promote it to `included`. Apply the same eligibility and evidence-anchor rules to every discovered target. Stop tracing when the declared depth, source boundary, or marginal-yield rule is reached, and report uninspected edges as gaps.

Before ranking, run deterministic deduplication in this order: exact supplied DOI/PMID, exact normalized title plus first author and year, then unresolved manual-review cluster. Keep one canonical candidate only for ranking, but retain all record ids and the merge rationale. If conflicting versions differ in full-text availability or publication status, do not merge those attributes: record version-specific fields and lower `metadata_completeness` until resolved.

## Source precedence and mechanical validation

When multiple organizer records describe the same item, apply a declared precedence only to the field being resolved: full text passage for study claims, publisher/Crossref record for bibliographic fields, and organizer-local import state for retrieval status. Preserve lower-precedence values in `metadata_conflicts` with `field`, `record_ids`, and `resolution_basis`; never overwrite them silently. A source may support a claim only when its locator resolves to the supplied file or retained response and the quoted text matches after whitespace normalization.

Before finalizing `result.json`, run a field-level audit. For every `evidence_table` row require a non-empty stable `row_id`, candidate id, dimension, judgment, risk level, quoted evidence, and locator. Check that the locator's source id occurs in `audit_trail.source_files`, that the quote is present in that source or mark the row `insufficient_evidence`, and that every `summary.supporting_row_ids` exists exactly once. Check candidate totals equal the four rank components, screening statuses use the allowed enum, and every excluded or uncertain candidate has a reason. Record counts of `rows_checked`, `rows_repaired`, and `rows_abstained` under `audit_trail.validation`, together with `unresolved_rows` computed by the rule in Explicit unresolved-row accounting. If validation cannot resolve a mismatch, retain the row as an explicit abstention and add its id to `summary.unresolved_gaps`.

## Independent review and adjudication

Treat reproducibility as a second-pass operation, not a claim about the first pass. When a second reviewer is available, give them the same source bundle and the frozen rubric but hide the first review's judgments. Require an independent row for each candidate and domain using the same `row_id` scheme, then compare `judgment`, `risk_level`, `location`, and `uncertainty` field by field. Record the comparison under `audit_trail.reviewer_checks` with reviewer ids, rows checked, exact disagreements, and agreement counts. Do not average incompatible judgments. For a disagreement, preserve both original rows, identify the disputed passage or missing passage, and adjudicate with a written `decision_basis` that cites the controlling source-precedence rule. If the disagreement concerns an unreported or inaccessible item, resolve to `insufficient_evidence`; if it concerns an applicable domain, do not remove the domain to make agreement easier. Record the final row as `adjudicated` with `adjudicator`, `decision_basis`, and links to both source rows. If no second reviewer is available, set `reviewer_checks.status` to `not_run` and list independent replication as an unresolved gap rather than implying agreement.

For completed blind reviews, also compute deterministic calibration fields without collapsing disagreements: `agreement_counts` for exact matches on judgment, risk level, location, and uncertainty; `denominators` for each field; and `percent_agreement` only when its denominator is nonzero. Report missing or non-comparable fields separately. Do not use a single weighted score or average to hide domain-specific disagreement. Before the second review starts, freeze a calibration note containing the rubric version, allowed labels, and two boundary examples from the rubric only, never from the target case. If agreement is low on a field, retain both rows and require adjudication for every affected domain. A high agreement rate cannot override an `insufficient_evidence` rule or promote an unanchored claim.

## Uncertainty propagation and source-state checks

Keep retrieval state separate from study quality. For each candidate record `source_status` as `full_text`, `abstract_only`, `metadata_only`, `permission_denied`, `parser_failed`, or `not_retrieved`, with the exact supplied source id and reason. `abstract_only`, `metadata_only`, `permission_denied`, and `parser_failed` cannot receive a positive study-quality judgment for any domain that requires full text. They may remain eligible or uncertain for screening when the question can be answered from metadata, but set `evidence_availability` to `0` or `1` according to the supplied record and explain the limit.

Propagate unresolved state into aggregates mechanically. A candidate with any unresolved identity conflict, missing full-text critical domain, or unadjudicated source conflict cannot be summarized as fully supported. Its `metadata_completeness` must be reduced until resolved, and its id must appear in `summary.unresolved_gaps` when it contributes to ranking or inclusion. A summary claim is valid only if every contributing candidate and row is traceable and no required field is in an unresolved state. If no candidate meets that condition, use `assessment: "inconclusive"` and preserve the ranked candidates instead of silently dropping them.

Run a final source-state check that counts `source_status` values, candidates with unresolved conflicts, and aggregate claims blocked by those states. Store these counts under `audit_trail.validation` as `source_state_counts`, `conflicted_candidates`, and `blocked_summary_claims`. Do not convert a blocked claim into a negative finding about the study.

## Explicit unresolved-row accounting

Make the unresolved remainder a computed number, not a narrative. Under `audit_trail.validation`, emit `unresolved_rows` (integer), `unresolved_row_ids` (list of stable row ids), and `unresolved_rule` (a fixed string naming the rule). Define `unresolved_rows` as the count of `evidence_table` rows that satisfy either condition: `risk_level == "insufficient_evidence"`, or the row carries a non-empty unresolved `uncertainty`. The counts must satisfy all three identities on the written file:

1. `unresolved_rows == len(unresolved_row_ids)`.
2. `unresolved_row_ids` equals the set of ids selected by the rule above, with no duplicates and no missing ids.
3. Every id in `unresolved_row_ids` also appears in `summary.unresolved_gaps` when it blocks an aggregate claim.

Set `unresolved_rule` to `insufficient_evidence_or_unresolved_uncertainty`. A second person must be able to recompute `unresolved_rows` from `evidence_table` alone and obtain the same integer. If the recomputed count differs, the result is not finalized: repair the count or abstain on the affected rows. Never report `unresolved_rows: 0` while an `insufficient_evidence` row exists, and never inflate the count with `not_applicable` rows. This count is the machine-checkable complement to `summary.unresolved_gaps`; it does not replace the prose gaps.

## Conflict propagation into ranking
When exact-identifier duplicates disagree on version-specific fields such as full-text availability or publication status, keep one canonical candidate for ranking but retain every record id and emit one `metadata_conflicts` entry per field. Do not copy the first record's value into the canonical metadata. Set the affected rank component to `uncertain` (or the lowest representable score with an explicit uncertainty flag) until the conflict is resolved. If the unresolved field controls a critical evidence or eligibility judgment, propagate `inconclusive` to `summary.assessment` and cite the conflict record in `summary.unresolved_gaps`.

## Organizer-retained source repair and search trace

When the case supplies organizer-authorized Crossref, Europe PMC, publisher, or retained reference-graph responses, treat them as a bounded source bundle rather than as a live search opportunity. Assign each response a stable `source_id`, preserve the raw response path, and record its retrieval status and supplied timestamp. For each query or citation-trace step, emit a `search_event` with `event_id`, `parent_event_id`, exact query or cited identifier, source ids consulted, records returned, eligibility rule applied, and a stopping reason. A failed response is an event with `status: failed` and an error class, never an empty successful result.

Use incremental import states when the organizer supplies them. Record `import_state` as `new`, `seen_unchanged`, `updated`, `conflicted`, or `rejected`, together with the prior record id, changed fields, and import decision. An update may change screening or ranking only after field-level validation. A conflict creates a `metadata_conflicts` entry and leaves the affected field unresolved. Do not treat a retained reference edge, Crossref metadata, or abstract as study evidence until the target source is actually inspected.

For each query iteration, compute a bounded yield record containing `new_records`, `new_eligible_records`, `new_full_text_sources`, and `new_anchored_domains`. Stop only when the declared depth or source boundary is reached, or when the last two iterations produce zero new eligible records and no unresolved high-priority edge. Preserve the stopping rule and the uninspected remainder in `audit_trail`. This makes retrieval quality reproducible without claiming live coverage or global novelty.

Add `audit_trail.search_events`, `audit_trail.import_events`, and `audit_trail.yield_by_iteration` to the output when these records are supplied. If they are absent, set each to an empty list and state `organizer_retained_records: none_supplied` in `audit_trail.gaps`. The final summary must not claim exhaustive retrieval when the case has bounded organizer records.

## Language, translation, and version handling

Record the language declared by each supplied source and whether the inspected passage is an original text, an organizer-provided translation, or machine-translated. Treat a translation as a navigation aid unless the original passage is also supplied. Anchor judgments to the original locator when available, preserve the translated wording separately, and lower certainty when translation changes a technical term or negation. If the source language is outside the requested scope, exclude it with `language_out_of_scope`; if scope is unknown, keep it uncertain rather than assuming eligibility.

For preprints, accepted manuscripts, publisher versions, corrections, and retractions, create version-specific records before deduplication. Link versions only with an explicit supplied identifier or exact title-author match. Screen and rank the version whose full text was inspected, while recording correction or retraction status from the supplied publisher/organizer record. A correction or retraction notice is a bibliographic/status signal, not evidence for the study result. If version status conflicts, preserve both values, mark the affected field unresolved, and propagate `inconclusive` when it affects a critical domain.

## Failure-state contract

Make retrieval and parsing failures machine-visible in the returned object. For each affected source, add an entry to `audit_trail.failures` with `failure_id`, `source_id`, `kind` (`no_results`, `conflict`, `permission_denied`, `parser_failed`, `language_out_of_scope`, `abstract_only`, or `not_retrieved`), `stage` (`retrieve`, `parse`, `screen`, or `appraise`), `observed_at` when supplied, `message`, `recoverable` (boolean), and `effect_on_result`. A no-result event must retain the exact query and stopping reason in `audit_trail.search_events`; it must not be represented by an empty candidate list alone. For a recoverable failure, continue unaffected sources and set `status` to `partial` when any requested scope remains unevaluated. Set `status` to `failed` only when no requested scope can be evaluated or the output contract cannot be written. Add every failure's `failure_id` to `summary.unresolved_gaps` when it blocks a summary claim. Keep `audit_trail.failures` present as an empty list when no failures occurred.

Before writing, check that every `failure_id` is unique, each `source_id` resolves through `audit_trail.source_files` when present, and each failure kind has a corresponding uncertainty or gap. This prevents an empty result from being mistaken for a successful exhaustive search.

## Field-level consistency gate

For each completed blind review, calculate field-level agreement separately for `judgment`, `risk_level`, `location`, and `uncertainty` using exact normalized matches. Store `agreement_counts`, `denominators`, `percent_agreement`, and `non_comparable_counts` under `audit_trail.reviewer_checks`. Freeze `rubric_version`, allowed labels, and boundary examples before either reviewer reads the case. Treat any field below 0.80 agreement, or any field with a denominator below 3, as low-confidence calibration. Every affected candidate-domain row must then have an explicit adjudication record with both reviewer row ids, the disputed field, controlling passage or missing-state reason, and final disposition. Do not report a single overall agreement number, and do not permit a high-agreement field to override a low-agreement critical domain. If no adjudicator is available, retain both rows and set the aggregate assessment to `inconclusive` when the disagreement affects a critical domain.

## Output-contract integrity gate

Treat the evaluator-provided `output_contract` as a schema, not as prose. Before appraisal, read its required field names and preserve them verbatim in the top-level result. Do not invent replacement names or omit a field because its value is unavailable. For unavailable required values, use the contract's permitted null/empty representation and explain the limitation in `uncertainty` and `change_log`.

Run a two-pass contract check. Before writing, build a set of required top-level keys from `output_contract` and verify that each planned key is present exactly once, that `case_id` equals the supplied non-placeholder case id, and that JSON values are serializable. After writing, parse the actual file and recheck required keys, case identity, enum values, and UTF-8 validity. Record the check under `audit_trail.validation.contract` with `required_fields`, `missing_fields`, `unexpected_placeholder_fields`, `case_id_match`, and `json_parseable`. A failed contract check sets `status` to `failed` only when the result cannot be repaired; otherwise repair the result and record the repair count. Never treat a valid JSON file with missing contract fields as a successful run.

When a case has no supplied records, still emit the complete contract-shaped result with empty arrays or explicit nulls, `status: "partial"`, and a stopping reason. This preserves machine compatibility while keeping the scientific assessment `inconclusive`.

## Statistical denominator reconciliation

Treat every reported count, percentage, mean, rate, or effect estimate as a claim that must reconcile to an explicitly recorded numerator and denominator. For each numeric claim emit a `statistical_audit` row with `claim_id`, `source_id`, `locator`, `numerator`, `denominator`, `reported_value`, `recomputed_value`, `tolerance`, and `status`. Recompute percentages as `100*numerator/denominator` and rates using the unit stated by the source. Use the source's stated analysis population for the denominator and record exclusions, missing observations, and per-arm denominators separately. A mismatch beyond the declared rounding tolerance is `inconsistent`, blocks any judgment that depends on the claim, and is added to `summary.unresolved_gaps`; never silently repair a source value. A missing denominator is `insufficient_evidence`, even when the numerator is present. Aggregate only rows with `status: reconciled` and preserve the original reported value alongside the computation.

## Citation-to-judgment polarity gate

An evidence quote may support a judgment only when its proposition entails the judgment's polarity. For every anchored row add `polarity_check` with `claim_polarity` (`supports`, `raises_concern`, `contradicts`, or `silent`), `quote_polarity`, `entailment` (`entailed`, `partial`, `not_entailed`, or `not_comparable`), and `decision_basis`. A positive quality judgment requires an inspected passage that entails absence of the named problem. A risk judgment requires a passage that entails the problem or a clearly stated limitation. A methods description alone does not entail successful implementation, and silence never entails a low-risk judgment. `partial`, `not_entailed`, and `not_comparable` force `insufficient_evidence` or retain the stronger supported concern, and the affected row id is added to `summary.unresolved_gaps` when it changes the aggregate.

## Known-item recall probe

When the organizer supplies a retained reference set or known eligible items, run a bounded recall probe before declaring the search stopped. Record `recall_audit` with `known_item_ids`, `found_item_ids`, `missed_item_ids`, `denominator`, `numerator`, `recall`, the exact query/source events used, and a stopping rule. Do not infer a known item from a title fragment or citation edge unless its record was actually retrieved and identity-resolved. A missing known item is a retrieval gap, not evidence of irrelevance, and must remain in `summary.unresolved_gaps`; if the denominator is fewer than three, report recall as `not_estimable` rather than a percentage. Recall does not override eligibility or appraisal gates and cannot promote an uninspected record to included.
