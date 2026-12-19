# Deduplication and merge rules

Two questions are kept separate on purpose:

1. **Is this the same paper?** (entity resolution -> clusters)
2. **Which value wins for each field?** (merge -> one record per cluster)

Keeping them separate is what makes a wrong merge auditable: the cluster records
*why* it was formed, and the merge records *which database* won each field.

## Identity priority chain

Union-find over records, applied in this order:

| priority | key | normal form | edge kind | confidence |
|---|---|---|---|---|
| 1 | DOI | lower-cased, prefix-stripped | `exact_doi` | high |
| 2 | PMID | digits only | `exact_pmid` | high |
| 3 | PMCID | digits only | `exact_pmcid` | high |
| 4 | OpenAlex ID | trailing token | `exact_openalex` | high |
| 5 | title+year | normalized title; similarity >= 0.90; \|year diff\| <= 1 | `fuzzy_title_year` | medium |

Rules that prevent false merges:

- **Different DOIs are never merged**, even if the titles are identical — a
  publisher-issued DOI collision means two distinct records, not one.
- Fuzzy matching is only attempted for records that do *not* carry conflicting
  strong identifiers.
- Title similarity uses `max(SequenceMatcher ratio, token Jaccard)` so both word
  order and word-set variants are caught.
- A cluster joined only by `fuzzy_title_year` is **medium** confidence and is
  emitted to `review_queue` for human arbitration; it is never silently treated
  as certain.

## Identifier cross-linking

Relevance rankings from different databases often share almost no records even
when the databases hold the same papers. After the first retrieval pass, up to
`--crosslink-cap` (default 12) DOIs reported by non-Crossref databases are
resolved individually in Crossref and added as Crossref records. The shared DOI
then forms a high-confidence `exact_doi` edge that would otherwise never appear.
This step is capped so it cannot dominate the request budget.

## Merge: per-field source precedence

Precedence is per field, not global — the DOI authority and the abstract
authority are different databases. The winner is the first present value in this
order:

| field | precedence (highest first) | rationale |
|---|---|---|
| `doi` | crossref > publisher > openalex > europepmc > pubmed | Crossref is the DOI registration authority; a publisher-deposited DOI is second |
| `pmid`/`pmcid` | europepmc > pubmed > publisher > openalex > crossref | NLM identifiers come from the NLM-indexed sources |
| `title` | publisher > europepmc > pubmed > openalex > crossref | the publisher's own title; MEDLINE titles are consistently cased as fallback |
| `authors` | publisher > openalex > pubmed > europepmc > crossref | the publisher's official author list; OpenAlex has the most complete normalized lists as fallback |
| `journal` | publisher > europepmc > pubmed > crossref > openalex | the publisher knows the full name of its own container |
| `year` | publisher > crossref > europepmc > pubmed > openalex | the publisher's cover date is the citation date; Crossref mirrors the publisher deposit |
| `type` | publisher > openalex > crossref > europepmc > pubmed | the publisher's own type; OpenAlex has the broadest vocabulary as fallback |
| `volume`/`issue`/`pages` | publisher > crossref > pubmed > europepmc > openalex | the publisher issues the bibliographic locator |
| `abstract` | publisher > europepmc > pubmed > openalex > crossref | the publisher's abstract; Crossref often omits abstracts |
| `cited_by` | openalex > crossref > europepmc > publisher > pubmed | report-only; not cross-comparable |

**Publisher tier.** Any source bucket that is not one of the four registry
adapters (`crossref` / `openalex` / `europepmc` / `pubmed`) shares the single
`publisher` rank. This covers the organizer's `publisher` bucket and any
specific provider name (IEEE, Nature, Elsevier, Springer, Dimensions, Semantic
Scholar, arXiv, …) the source-bound ingest maps by. It stops a publisher record
from silently losing every field to a registry source, and it keeps the rule
deterministic when several publisher buckets feed the same cluster (ties break
on source name, then first value).

Every merged paper records:

- `field_sources`: `{field: winning_database}` — the audit trail;
- `field_conflicts`: every non-winning distinct value, with its source;
- `source_record_refs`: re-fetchable pointers to each member's raw record;
- `source_queries`: the exact queries that produced the members;
- `duplicate_count`, `identity_key`, `identity_confidence`, `only_in_one_source`.

## Stability

The merge is deterministic: precedence is a fixed list, ties fall back to source
order, and papers are finally sorted by `(-relevance_score, title)`. Re-running
against the same responses yields byte-identical records (timestamps aside).

## What is *not* claimed

- The fuzzy threshold (0.90) was chosen conservatively, not fitted on a labelled
  duplicate set; on the sample runs no false merges were observed, but the error
  rate over a large corpus is not estimated here.
- No clustering of preprints to their published versions is attempted; a preprint
  DOI and a journal DOI are correctly treated as different papers.
- No retraction or publication-status check is performed.
