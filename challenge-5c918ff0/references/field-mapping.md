# Cross-database field mapping

Every source record is rewritten into the canonical schema **before** any
comparison, so dedup and merge compare records, not database dialects. Values are
normalized, never invented: a field no database supplied stays `null` and is
counted as a coverage gap.

## Canonical fields

| canonical field | meaning | rule |
|---|---|---|
| `source` | reporting database | adapter name (`openalex`/`crossref`/`europepmc`/`pubmed`) |
| `source_id` | native id in that database | kept verbatim; OpenAlex URL reduced to the trailing id |
| `raw_ref` | re-fetchable pointer | e.g. `openalex:works/W123`, `crossref:works/10.1/x`, `europepmc:MED/123` |
| `query` | the exact query that returned it | per-database syntax, not the shared intent |
| `retrieved_at` | UTC timestamp | one per run |
| `title` | paper title | whitespace collapsed; markup stripped |
| `authors` | ordered author names | `Given Family` / source order; identical names collapse only without distinguishing IDs (two homonyms with different ORCID/Scopus/S2/OpenAlex ids are both kept) |
| `author_details` | per-author identifiers (additive) | emitted only when a source supplies IDs; aligned with `authors` order; `{name, ids:{orcid, scopus, ...}}` |
| `journal` | container title | source's own spelling; not normalized to an abbreviation |
| `year` | 4-digit year | first 4-digit run matching 1600-2199 |
| `doi` | DOI | lower-cased, `https://doi.org/` and `doi:` prefixes stripped, trailing punctuation trimmed |
| `pmid` | PubMed id | digits only |
| `pmcid` | PMC id | digits only (from `PMC123` form) |
| `openalex_id` | OpenAlex work id | trailing token, lower-cased |
| `type` | publication type | source vocabulary, not harmonized to a thesaurus |
| `volume`/`issue`/`pages` | bibliographic locator | strings kept as printed |
| `abstract` | abstract text | JATS/markup stripped; OpenAlex inverted index rebuilt |
| `cited_by` | citation count | source-reported; not comparable across sources |
| `references` | outbound reference/citation list | unioned across merged members; entries as strings (DOI/PMID/id/citation) |
| `mesh` | MeSH descriptors | Europe PMC/PubMed only; unioned across members |
| `is_open_access` | OA flag | OpenAlex `open_access.is_oa` or Europe PMC `isOpenAccess`; explicit `false` is preserved |
| `in_pubmed` | came from MEDLINE | Europe PMC `source == "MED"` |

## Source-native -> canonical

| canonical | OpenAlex | Crossref | Europe PMC | PubMed |
|---|---|---|---|---|
| `title` | `title`/`display_name` | `title[0]` + distinct `subtitle[]` | `title` | `ArticleTitle` |
| `authors` | `authorships[].author.display_name`, else `raw_author_name`/`author.name`; author ids preserved | `author[].given/family`, group `name`, suffix, ORCID in `author_details` | `authorList.` fullName/firstName+lastName, else `authorString` | `AuthorList/Author` |
| `journal` | `primary_location.source.display_name`, else `host_venue.display_name` | `container-title[0]` | `journalInfo.journal.title`/`medlineAbbreviation`, `journalTitle`, `journal.title` | `Journal/Title` |
| `year` | `publication_year` | first of `issued`/`published-print`/`published-online`/`published`/`created` date-parts | `pubYear`, else year in `firstPublicationDate`/`electronicPublicationDate` | `PubDate/Year` or `MedlineDate` |
| `doi` | `doi` or `ids.doi` | `DOI` | `doi` | `ArticleId[@IdType=doi]` |
| `pmid` | `ids.pmid` | — | `pmid`, else numeric `id` when `source == "MED"` | `PMID` |
| `volume`/`issue`/`pages` | `biblio` (work level or `primary_location.biblio`) | `volume`/`issue`/`page`, else `article-number` | `journalInfo.volume`/`issue`, else flat `volume`/`issue`; `pageInfo` | `JournalIssue`/`Pagination` |
| `abstract` | `abstract_inverted_index` (rebuilt) | `abstract` (JATS stripped) | `abstractText` | `AbstractText` |
| `type` | `type` | `type` | `pubTypeList.pubType[0]` or `pubType` | `journal_article` |
| `cited_by` | `cited_by_count` | `is-referenced-by-count` | `citedByCount` | — |
| `references` | `referenced_works` | `reference[]` (DOI/unstructured/key) | `referenceList.reference[]` (citation.doi/pmid/id/title) | — |

## Publisher / generic responses (source-bound)

The 2026-12 source-bound cases also ship **actual publisher responses** next to
Crossref / Europe PMC. These are consumed by `scripts/import_responses.py`
network-free and grouped under source **`publisher`** (the organizer's taxonomy:
"Crossref/EuropePMC/publisher"). Mapping is by **named alias only**; nothing is
invented, and a dict with neither an identifier nor a title is not a record.

Recognized wrapper/envelope shapes (record list found, then each record mapped
generically):

| provider / shape | record-list location |
|---|---|
| IEEE Xplore | `articles[]` |
| Elsevier ScienceDirect / Scopus | `search-results.entry[]` / `searchResults.entry[]` |
| Springer Nature | `records[]` |
| Dimensions | `publications[]` |
| Semantic Scholar | `data[]` |
| arXiv | `entries[]` |
| PubMed esummary | `result.uids[]` → `result[<id>]` |
| Elasticsearch-style doc store | `hits.hits[]._source` (or `hits[]`) |
| nested page envelope | `data.documents[]` / `data.records[]` / `data.items[]` |

Field aliases resolved for each publisher record (prioritised order): identifiers
(`doi`/`DOI`/`prism:doi`/`externalIds.DOI`/`articleids[doi]`, `pmid`, `pmcid`
similarly), title (`title`/`dc:title`/`articleTitle`/`headline`/…), authors
(`authors`/`author`/`creators`/`dc:creator`/`contributors`; entries accept
`full_name`, `given/family`, `given-name/surname`, `creator`, a nested
single-author object, or a `";"`-joined / `"Family, Given"` string; signature
order is preserved, a repeated name is kept when ORCID/Scopus/Semantic Scholar/
OpenAlex ids differ, suffixes are retained on the name, and those ids are carried
in `author_details`; an institution/affiliation label is never substituted for
the author name), journal (`dc:source`/`publicationName`/`venue`/…), year/date
(`publicationDate`/`prism:coverDate`/`pubdate`/`published`/`issued`), volume /
issue / pages (`prism:pageRange` or `start_page`–`end_page`), references
(`references`/`reference`/`citations`/`cited_references`/`reference_list`, kept
as a list of strings). Explicit falsy metadata (`cited_by: 0`,
`is_open_access: false`) is kept as supplied rather than replaced by a fallback.

`publication_title` is **not a blanket alias** for either field — Elsevier/
ScienceDirect uses it as the *article* title (`publicationName` is the journal)
while IEEE Xplore uses it as the *venue* (`article_title`/`title` is the article).
It is resolved by the provider's other specific keys: a specific title key and no
specific journal key → `publication_title` fills `journal` (IEEE); a specific
journal key and no specific title key → `publication_title` fills `title`
(Elsevier); neither → kept as `title`; both → the specific keys win and the
redundant alias is ignored. The value is never dropped or copied into both fields.

Provenance: each merged record keeps `raw_ref = publisher:<id|doi|title>` and the
ingest bucket records per-file provenance, so a field can still be traced to the
source file even though all publishers share the `publisher` category.

**Material discovery when the case does not declare the six material keys:**
`import_responses.ingest_case` falls back to `discover_local_material`:
(1) generic case keys (`materials`/`resources`/`files`/`inputs`/`documents`/
`attachments`/`local_responses`/`raw_responses`) resolved as paths relative to
`/input`; (2) the `environment/resources.yaml` manifest (PyYAML if available,
otherwise a tolerant `key: value` / `- item` scan) resolved relative to the
manifest directory and `/input`; (3) a bounded JSON/JSONL scan of the input
tree. Only documents that classify into records are kept, files are de-duplicated
by absolute path, and errors are recorded in `_errors`; no network call is made
once any local response is found.

**Incremental import state (`import_state`):** prior organizer-local records
under `import_state`/`import_states`/`incremental_import_state`/
`previous_import`/`existing_records`/`delta` (embedded list, bucket map, raw
response envelope, or path) are ingested alongside the new batch. Each state
record is tagged `ingest_origin=import_state`; `normalize_record` keeps that
provenance, and a merged record carries additive `ingest_origins` /
`import_state_refs` only when at least one member came from state. State and
new-batch records with the same DOI/PMID/title identity collapse in the link
phase, so re-importing a batch is idempotent; `summary.incremental_import`
records `existing_records`, `imported_records`, `merged_records` and
`state_merged_records`.

These are recorded as limitations rather than papered over:

- **journal names are not canonicalized.** `Br J Cancer` and `British Journal of
  Cancer` remain distinct strings. Canonicalizing would need an ISSN/ISO mapping
  table; instead the ISSN is not fabricated from the title.
- **`title` casing is preserved** for display; only a separate normalized key
  (lower-cased alphanumerics) is used for fuzzy comparison.
- **`cited_by` is not comparable across databases** because each counts a
  different corpus at a different time.
- **missing != zero.** A `null` field means no responding database supplied it;
  `coverage.systematic_field_gaps` names fields absent from *every* source.
