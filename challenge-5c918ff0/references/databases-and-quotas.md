# Databases: endpoints, syntax, quotas and blind spots

The Skill talks to four public scholarly APIs. Nothing requires an account; the
optional keys only raise rate limits. Each adapter translates one research intent
into the database's own syntax rather than re-sending a literal string.

## Default three

### OpenAlex — `https://api.openalex.org/works`
- **Syntax:** `search=` relevance over title, abstract, fulltext and keywords;
  boolean, phrase and exact-match forms are supported
  (<https://help.openalex.org/api/searching/>).
- **Paging:** `per-page` (max 200) and cursor. This Skill requests `per-page`
  and `select=` to keep payloads small.
- **Abstracts** arrive as an `abstract_inverted_index`; the Skill rebuilds the
  text and records that it did so.
- **Quota:** polite pool via `mailto`; anonymous requests share a daily IP budget
  that can be exhausted. The Skill reads `OPENALEX_API_KEY` when present and
  otherwise reports HTTP 429 as a coverage gap.
- **Blind spot:** coverage of non-STEM and non-English venues is uneven; totals
  (`meta.count`) include records with no usable identifier.

### Crossref — `https://api.crossref.org/works`
- **Syntax:** `query.bibliographic=` (bibliographic relevance), plus `filter=`
  and `select=`. Semantic Scholar-style field queries do not exist
  (<https://www.crossref.org/documentation/retrieve-metadata/rest-api/>).
- **Paging:** `rows` (max 1000) and `offset` / deep cursor.
- **Quota:** polite pool via `mailto`; no key needed.
- **Blind spot:** most records have **no abstract**, and `query.bibliographic`
  matches broadly, so top-ranked items are not always the most relevant. The
  Skill therefore also uses Crossref as the DOI authority for cross-linking.

### Europe PMC — `https://www.ebi.ac.uk/europepmc/webservices/rest/search`
- **Syntax:** free text (recall-first) or field-scoped `TITLE_ABS:"..."`,
  `AUTH:`, `JOURNAL:`, `SRC:MED`, combined with `AND`/`OR`
  (<https://europepmc.org/RestfulWebService>).
- **Paging:** `pageSize` + `cursorMark`.
- **Latency (measured 2026-11-20):** latency tracks result-set breadth, not query
  complexity — free text over a topic ~14 s / 4553 hits, a selective `TITLE_ABS`
  phrase-AND ~6 s / 905 hits, a 6-way field `OR` 30-55 s. The Skill takes
  free text first under a 50 s bounded timeout and falls back to the selective
  phrase-AND.
- **Blind spot:** it indexes MEDLINE/PubMed plus PMC and agricola; records carry
  `source` (`MED` = PubMed, `PMC`, `PPR` = preprint). Preprints are marked by
  `PPR` and are not presented as peer-reviewed articles.

## Optional fourth

### PubMed (NCBI E-utilities) — `esearch.fcgi` + `efetch.fcgi`
- **Syntax:** Entrez term language, `db=pubmed`
  (<https://www.ncbi.nlm.nih.gov/books/NBK25500/>).
- **Quota:** 3 requests/second without a key, 10 with `NCBI_API_KEY`.
- **Why optional:** Europe PMC already exposes the MEDLINE subset (`source=MED`)
  with PMID, MeSH and abstract in one request, so PubMed is used only when the
  case explicitly names it or when a PMID-native confirmation is wanted.

## Coverage semantics

- A database that returns HTTP 200 with zero records is `partial`, not `failed`:
  an empty result is a finding.
- A database that errors or times out is `failed` with its URL, status and error
  text retained; its exclusive holdings are recorded as *unknown*, never as
  *absent*.
- `coverage.single_source_only` counts papers only one database returned: these
  are exactly the records a single-database search would have missed.
- `coverage.systematic_field_gaps` names fields absent from every responding
  database — a real gap, not a per-record accident.

## Ethics and scope

The Skill only performs documented metadata searches over public endpoints,
respects rate limits with bounded retries, downloads no full text, bypasses no
access control, and sends no data to unapproved services.
