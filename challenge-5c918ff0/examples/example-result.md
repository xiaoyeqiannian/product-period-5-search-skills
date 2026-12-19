# Worked example (ILLUSTRATIVE — not a case result)

> **This is a hand-sized example of the interface and output shape, not a run
> result.** It uses two invented records so the merge can be shown in a few
> lines. The real, reproducible self-test is
> `joinsearch.py --input examples/example-case.json --offline`, which runs against
> `examples/offline-fixture.json`.

## Input — `examples/example-case.json` (excerpt)

```json
{
  "case_id": "rehearsal-mdb-001",
  "research_question": "single-cell transcriptomics pancreatic ductal adenocarcinoma tumour microenvironment",
  "databases": ["openalex", "crossref", "europepmc"],
  "max_results": 25
}
```

## Call

```bash
python3 scripts/joinsearch.py \
    --input examples/example-case.json \
    --out   /tmp/out --work /tmp/work --offline
```

## Illustrative output — the one record two databases shared

`result.json` -> `records[0]`, abbreviated:

```json
{
  "record_id": "rec-001",
  "title": "Single-cell atlas of the pancreatic ductal adenocarcinoma microenvironment",
  "year": 2021,
  "doi": "10.5555/rehearsal.0001",
  "sources": ["crossref", "europepmc", "openalex"],
  "source_record_refs": [
    "openalex:works/W9990000001",
    "crossref:works/10.5555/rehearsal.0001",
    "europepmc:MED/99000001"
  ],
  "duplicate_count": 3,
  "identity_key": "exact_doi",
  "identity_confidence": "high",
  "field_sources": {
    "title": "europepmc",
    "authors": "openalex",
    "doi": "crossref",
    "abstract": "europepmc",
    "mesh": "europepmc"
  },
  "field_conflicts": [
    {
      "field": "journal",
      "chosen": {"source": "europepmc", "value": "Journal of Rehearsal Oncology"},
      "alternatives": [{"source": "crossref", "value": "J. Rehearsal Oncol."}]
    }
  ],
  "relevance": {
    "relevance_score": 13.5,
    "title_term_hits": ["single-cell", "pancreatic", "ductal", "adenocarcinoma", "microenvironment"],
    "method": "transparent term overlap (title x3, MeSH x2, abstract x1) + cross-source agreement + coarse recency; no learned ranker and no gold labels, so this is a screening aid, not a validated IR metric"
  }
}
```

## How to read it

- Three raw records from three databases became **one** paper because they shared
  the normalized DOI (`identity_key: exact_doi`).
- Each field is attributed: the title and abstract came from Europe PMC, the DOI
  from Crossref, the authors from OpenAlex — `field_sources` is the audit trail.
- The journal disagreement is not discarded; the losing Crossref spelling stays in
  `field_conflicts`.
- `source_record_refs` lets a reviewer re-fetch each raw member record.

The offline fixture additionally contains a **fuzzy-only** duplicate pair
(`Tumour` vs `Tumor` spelling, same year, no shared identifier). It merges with
`identity_confidence: medium` and is emitted to `review_queue` for human
arbitration instead of being accepted silently.
