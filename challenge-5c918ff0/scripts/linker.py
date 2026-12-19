"""Cross-database field normalization, entity resolution and merging.

This module is the scientific core of the Skill and encodes the decisions the
task.md asks us to make explicit:

  1. field standardization -- every source record is rewritten into ONE canonical
     shape before it is compared, so the comparison is between records, not
     between database dialects;
  2. deduplication -- a union-find over a *priority chain* of identity keys
     (DOI > PMID > PMCID > OpenAlex ID > normalized title+year), with every edge
     carrying the key that produced it and a confidence label;
  3. merging -- per-field source precedence, with the winning source recorded for
     every field and losing values kept as conflicts for audit;
  4. human arbitration -- fuzzy merges are emitted to a review queue instead of
     being silently accepted or dropped.

Missing is not the same as empty: a field that no source supplied stays None and
is counted as a coverage gap, never filled with a guess.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from typing import Any, Dict, List, Optional, Tuple

# --------------------------------------------------------------------------- #
# Field normalization
# --------------------------------------------------------------------------- #

_DOI_PREFIX_RE = re.compile(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", re.IGNORECASE)
_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")
_WS_RE = re.compile(r"\s+")


def norm_doi(value: Optional[str]) -> Optional[str]:
    if not value:
        return None
    doi = _DOI_PREFIX_RE.sub("", str(value).strip()).strip()
    return doi.lower().rstrip(".,;") or None


def norm_pmid(value: Optional[str], *, pmc: bool = False) -> Optional[str]:
    """Return the numeric key only for a complete ID in the expected namespace."""
    text = str(value).strip()
    if pmc:
        label = r"(?:PMCID\s*:\s*)?(?:PMC)?"
        path = r"(?:pmc\.ncbi\.nlm\.nih\.gov/articles|www\.ncbi\.nlm\.nih\.gov/pmc/articles)/PMC"
    else:
        label = r"(?:PMID\s*:\s*)?"
        path = r"(?:pubmed\.ncbi\.nlm\.nih\.gov|www\.ncbi\.nlm\.nih\.gov/pubmed)/"
    flags = re.IGNORECASE | re.ASCII
    match = re.fullmatch(label + r"([1-9][0-9]*)", text, flags)
    if not match:
        match = re.fullmatch(r"https?://" + path + r"([1-9][0-9]*)/?(?:[?#]\S*)?", text, flags)
    return match.group(1) if match else None


def norm_openalex_id(value: Optional[str]) -> Optional[str]:
    if not value:
        return None
    return str(value).strip().rsplit("/", 1)[-1].lower() or None


def norm_title(value: Optional[str]) -> Optional[str]:
    if not value:
        return None
    text = _NON_ALNUM_RE.sub(" ", str(value).lower())
    return _WS_RE.sub(" ", text).strip() or None


def title_tokens(value: Optional[str]) -> set:
    normalized = norm_title(value)
    return set(normalized.split()) if normalized else set()


def norm_year(value: Any) -> Optional[int]:
    if value is None:
        return None
    match = re.search(r"(1[6-9]\d{2}|20\d{2}|21\d{2})", str(value))
    return int(match.group(1)) if match else None


def _author_identity_ids(detail: Any) -> set:
    if not isinstance(detail, dict):
        return set()
    ids = detail.get("ids")
    if not isinstance(ids, dict):
        return set()
    return {f"{kind}:{value}" for kind, value in ids.items() if value not in (None, "")}


def norm_authors(value: Any, details: Any = None) -> List[str]:
    """Normalize an ordered author list, keeping homonyms with distinct IDs.

    Plain names (base fixtures, live adapters) are de-duplicated as before. A
    repeated name is kept only when the two entries carry a distinguishing
    identifier (e.g. different ORCID / Scopus / Semantic Scholar / OpenAlex id);
    the source's signature order is never re-sorted.
    """
    if not value:
        return []
    detail_list = details if isinstance(details, list) else []
    authors: List[str] = []
    seen_ids: Dict[str, set] = {}
    for index, author in enumerate(value):
        name = _WS_RE.sub(" ", str(author)).strip()
        if not name:
            continue
        detail = detail_list[index] if index < len(detail_list) else None
        fresh = _author_identity_ids(detail)
        if name in authors:
            prior = seen_ids.get(name) or set()
            if not fresh:
                continue
            if prior and (fresh & prior):
                continue
        authors.append(name)
        seen_ids.setdefault(name, set()).update(fresh)
    return authors


def _clean_text(value: Any) -> Optional[str]:
    if value is None:
        return None
    text = _WS_RE.sub(" ", str(value)).strip()
    return text or None


# Canonical record: the only shape the dedup/merge layer ever sees.
CANONICAL_FIELDS = [
    "title", "authors", "journal", "year", "doi", "pmid", "pmcid",
    "openalex_id", "type", "volume", "issue", "pages", "abstract",
    "cited_by", "references", "mesh", "is_open_access", "in_pubmed",
]


def normalize_record(raw: Dict[str, Any], query: str, retrieved_at: str) -> Dict[str, Any]:
    """Map one source-native record into the canonical schema."""
    source = raw.get("source")
    record = {
        "source": source,
        "source_id": _clean_text(raw.get("source_id")),
        "raw_ref": raw.get("raw_ref") or f"{source}:{raw.get('source_id')}",
        "query": query,
        "ingest_origin": raw.get("ingest_origin") or "response",
        "retrieved_at": retrieved_at,
        "title": _clean_text(raw.get("title")),
        "authors": norm_authors(raw.get("authors"), raw.get("author_details")),
        "author_details": raw.get("author_details") or [],
        "journal": _clean_text(raw.get("journal")),
        "year": norm_year(raw.get("year")),
        "doi": norm_doi(raw.get("doi")),
        "pmid": norm_pmid(raw.get("pmid")),
        "pmcid": norm_pmid(raw.get("pmcid"), pmc=True),
        "openalex_id": norm_openalex_id(raw.get("source_id")) if source == "openalex" else None,
        "type": _clean_text(raw.get("type")),
        "volume": _clean_text(raw.get("volume")),
        "issue": _clean_text(raw.get("issue")),
        "pages": _clean_text(raw.get("pages")),
        "abstract": _clean_text(raw.get("abstract")),
        "cited_by": raw.get("cited_by"),
        "references": raw.get("references") or [],
        "mesh": raw.get("mesh") or [],
        "is_open_access": raw.get("is_open_access"),
        "in_pubmed": raw.get("in_pubmed"),
    }
    if record["ingest_origin"] == "import_state" and raw.get("_prior"):
        record["_prior"] = raw["_prior"]
        record["openalex_id"] = raw.get("openalex_id")
    return record


# --------------------------------------------------------------------------- #
# Identity keys and union-find
# --------------------------------------------------------------------------- #

class UnionFind:
    def __init__(self, n: int):
        self.parent = list(range(n))
        self.rank = [0] * n

    def find(self, x: int) -> int:
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a: int, b: int) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra == rb:
            return
        if self.rank[ra] < self.rank[rb]:
            ra, rb = rb, ra
        self.parent[rb] = ra
        if self.rank[ra] == self.rank[rb]:
            self.rank[ra] += 1


FUZZY_TITLE_THRESHOLD = 0.90
FUZZY_YEAR_TOLERANCE = 1

# Tokens too common to be useful for blocking; kept local so linker.py has no
# dependency on the adapter module.
_BLOCK_STOPWORDS = {
    "study", "studies", "review", "analysis", "using", "based", "results",
    "between", "among", "their", "these", "those", "human", "novel", "toward",
    "towards", "clinical", "patients", "disease",
}


def _strong_keys(record: Dict[str, Any]) -> List[Tuple[str, str]]:
    keys: List[Tuple[str, str]] = []
    if record.get("doi"):
        keys.append(("doi", record["doi"]))
    if record.get("pmid"):
        keys.append(("pmid", record["pmid"]))
    if record.get("pmcid"):
        keys.append(("pmcid", record["pmcid"]))
    if record.get("openalex_id"):
        keys.append(("openalex", record["openalex_id"]))
    return keys


def _title_similarity(a: Dict[str, Any], b: Dict[str, Any]) -> float:
    ta, tb = norm_title(a.get("title")), norm_title(b.get("title"))
    if not ta or not tb:
        return 0.0
    ratio = SequenceMatcher(None, ta, tb).ratio()
    tok_a, tok_b = set(ta.split()), set(tb.split())
    jaccard = len(tok_a & tok_b) / len(tok_a | tok_b) if (tok_a | tok_b) else 0.0
    return max(ratio, jaccard)


@dataclass
class Edge:
    left: int
    right: int
    kind: str          # exact_doi | exact_pmid | exact_pmcid | exact_openalex | fuzzy_title_year
    key: str
    confidence: str    # high | medium
    detail: str


@dataclass
class Cluster:
    members: List[int] = field(default_factory=list)
    edges: List[Edge] = field(default_factory=list)
    identity: str = ""

    @property
    def confidence(self) -> str:
        return "high" if any(e.confidence == "high" for e in self.edges) else "medium"


def resolve(records: List[Dict[str, Any]]) -> Tuple[List[Cluster], List[Edge], List[Dict[str, Any]]]:
    """Cluster canonical records. Returns (clusters, edges, review_queue)."""
    uf = UnionFind(len(records))
    edges: List[Edge] = []
    index_by_key: Dict[Tuple[str, str], int] = {}

    review_queue: List[Dict[str, Any]] = []

    def apply_edges(proposals: List[Edge]) -> None:
        # Inspect the whole proposed component before committing any edge.
        # Otherwise the first DOI to reach an unlabelled bridge wins arbitrarily.
        trial = UnionFind(len(records))
        trial.parent = uf.parent.copy()
        trial.rank = uf.rank.copy()
        for edge in proposals:
            trial.union(edge.left, edge.right)
        groups = {}
        for i in range(len(records)):
            groups.setdefault(trial.find(i), []).append(i)
        ambiguous = set()
        for root, members in groups.items():
            dois = {records[i]["doi"] for i in members if records[i].get("doi")}
            if len(dois) > 1:
                ambiguous.add(root)
                review_queue.append({
                    "cluster_members": [records[i]["raw_ref"] for i in members],
                    "reason": "withheld links across conflicting DOIs: " + ", ".join(sorted(dois)),
                    "titles": [records[i].get("title") for i in members],
                    "years": [records[i].get("year") for i in members],
                    "action": "verify identifiers before linking these records",
                })
        for edge in proposals:
            if trial.find(edge.left) in ambiguous or uf.find(edge.left) == uf.find(edge.right):
                continue
            uf.union(edge.left, edge.right)
            edges.append(edge)

    # Preserve higher-priority links even if weaker evidence is inconsistent.
    by_kind = {kind: [] for kind in ("doi", "pmid", "pmcid", "openalex")}
    for idx, record in enumerate(records):
        for kind, value in _strong_keys(record):
            other = index_by_key.setdefault((kind, value), idx)
            if other != idx:
                by_kind[kind].append(Edge(other, idx, f"exact_{kind}", value,
                                          "high", f"shared {kind.upper()}"))
    for proposals in by_kind.values():
        if proposals:
            apply_edges(proposals)

    # Pass 2: title+year fuzzy, only for records without a *conflicting* identifier.
    # Blocking uses an inverted index over significant tokens, not a title prefix:
    # a prefix bucket splits "tumour ..." from "tumor ..." at the first character,
    # which silently loses exactly the spelling variants this pass exists to catch.
    blocking_index: Dict[str, List[int]] = {}
    for idx, record in enumerate(records):
        seen_tokens = set()
        for token in title_tokens(record.get("title")):
            if len(token) < 5 or token in _BLOCK_STOPWORDS or token in seen_tokens:
                continue
            seen_tokens.add(token)
            blocking_index.setdefault(token, []).append(idx)

    candidate_pairs = set()
    for bucket in blocking_index.values():
        for i_pos in range(len(bucket)):
            for j_pos in range(i_pos + 1, len(bucket)):
                a, b = bucket[i_pos], bucket[j_pos]
                candidate_pairs.add((a, b) if a < b else (b, a))

    fuzzy = []
    for i, j in sorted(candidate_pairs):
        if uf.find(i) == uf.find(j):
            continue
        a, b = records[i], records[j]
        if a.get("doi") and b.get("doi") and a["doi"] != b["doi"]:
            continue  # two different DOIs are never the same paper
        sim = _title_similarity(a, b)
        year_ok = (a.get("year") is None or b.get("year") is None
                   or abs((a.get("year") or 0) - (b.get("year") or 0)) <= FUZZY_YEAR_TOLERANCE)
        if sim >= FUZZY_TITLE_THRESHOLD and year_ok:
            fuzzy.append(Edge(left=i, right=j, kind="fuzzy_title_year",
                              key=f"{norm_title(a.get('title'))[:60]}",
                              confidence="medium",
                              detail=f"title similarity {sim:.3f}, year {a.get('year')}/{b.get('year')}"))

    if fuzzy:
        apply_edges(fuzzy)

    groups: Dict[int, Cluster] = {}
    for idx in range(len(records)):
        root = uf.find(idx)
        cluster = groups.setdefault(root, Cluster())
        cluster.members.append(idx)

    for edge in edges:
        root = uf.find(edge.left)
        if root in groups:
            groups[root].edges.append(edge)

    clusters = []
    for cluster in groups.values():
        kinds = sorted({e.kind for e in cluster.edges})
        cluster.identity = "+".join(kinds) if kinds else "singleton"
        clusters.append(cluster)
        if cluster.identity == "fuzzy_title_year":
            review_queue.append({
                "cluster_members": [records[i]["raw_ref"] for i in cluster.members],
                "reason": "merged by fuzzy title+year only; no shared strong identifier",
                "titles": [records[i].get("title") for i in cluster.members],
                "years": [records[i].get("year") for i in cluster.members],
                "action": "human review required before this merge is treated as final",
            })

    clusters.sort(key=lambda c: (-len(c.members), norm_title(records[c.members[0]].get("title")) or ""))
    return clusters, edges, review_queue


# --------------------------------------------------------------------------- #
# Field precedence and merge
# --------------------------------------------------------------------------- #

# Higher priority = preferred when several sources disagree. This is the
# "conflict resolution rule" the task asks to be stable and repeatable.
#
# Publisher tier. The 2026-12 source-bound cases ship "actual Crossref /
# EuropePMC / publisher responses" (task.md). A publisher is the authority of
# record for the bibliographic citation it issues about its own publication, so
# it ranks first for the citation/language fields it owns. Identifier fields keep
# their registry authorities: Crossref is the DOI registration authority, and the
# NLM-indexed sources (Europe PMC / PubMed) are authoritative for PMID/PMCID.
# cited_by stays with aggregators (OpenAlex) because cross-source citation counts
# are not comparable and publisher-supplied counts vary.
FIELD_PRIORITY: Dict[str, List[str]] = {
    "doi": ["crossref", "publisher", "openalex", "europepmc", "pubmed"],
    "pmid": ["europepmc", "pubmed", "publisher", "openalex", "crossref"],
    "pmcid": ["europepmc", "pubmed", "publisher", "openalex", "crossref"],
    "title": ["publisher", "europepmc", "pubmed", "openalex", "crossref"],
    "authors": ["publisher", "openalex", "pubmed", "europepmc", "crossref"],
    "journal": ["publisher", "europepmc", "pubmed", "crossref", "openalex"],
    "year": ["publisher", "crossref", "europepmc", "pubmed", "openalex"],
    "type": ["publisher", "openalex", "crossref", "europepmc", "pubmed"],
    "volume": ["publisher", "crossref", "pubmed", "europepmc", "openalex"],
    "issue": ["publisher", "crossref", "pubmed", "europepmc", "openalex"],
    "pages": ["publisher", "crossref", "pubmed", "europepmc", "openalex"],
    "abstract": ["publisher", "europepmc", "pubmed", "openalex", "crossref"],
    "cited_by": ["openalex", "crossref", "europepmc", "publisher", "pubmed"],
}

# The four registry adapters. Any other source bucket (publisher, or a specific
# provider name such as ieee/nature/elsevier/springer/dimensions that the
# source-bound ingest may bucket by) shares ONE "publisher" tier instead of
# silently landing after every registry source. This mirrors the organizer's
# three-bucket taxonomy (Crossref / EuropePMC / publisher).
_REGISTRY_SOURCES = {"crossref", "openalex", "europepmc", "pubmed"}


def _priority(field_name: str, source: Optional[str]) -> int:
    order = FIELD_PRIORITY.get(field_name, [])
    rank_source = source if source in _REGISTRY_SOURCES else "publisher"
    try:
        return order.index(rank_source)
    except ValueError:
        return len(order)


def _is_present(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, (list, str, dict)) and len(value) == 0:
        return False
    return True


def merge_cluster(cluster: Cluster, records: List[Dict[str, Any]]) -> Dict[str, Any]:
    members = [records[i] for i in cluster.members]
    merged: Dict[str, Any] = {}
    field_sources: Dict[str, str] = {}
    conflicts: List[Dict[str, Any]] = []

    for field_name in CANONICAL_FIELDS:
        values = []
        for rec in members:
            prior = rec.get("_prior", {})
            source = prior.get("field_sources", {}).get(field_name)
            if source not in prior.get("sources", []):
                source = rec["source"]
            if _is_present(rec.get(field_name)):
                values.append((source, rec[field_name]))
            for conflict in prior.get("field_conflicts") or []:
                if not isinstance(conflict, dict) or conflict.get("field") != field_name:
                    continue
                for alt in conflict.get("alternatives") or []:
                    if isinstance(alt, dict) and alt.get("source") in prior["sources"] and _is_present(alt.get("value")):
                        pair = (alt["source"], alt["value"])
                        if pair not in values:
                            values.append(pair)
        if not values:
            merged[field_name] = [] if field_name in ("authors", "mesh", "references") else None
            continue
        values.sort(key=lambda pair: (_priority(field_name, pair[0]), pair[0] or ""))
        winner_source, winner_value = values[0]
        merged[field_name] = winner_value
        field_sources[field_name] = winner_source
        distinct = {str(value) for _, value in values}
        if len(distinct) > 1:
            conflicts.append({
                "field": field_name,
                "chosen": {"source": winner_source, "value": winner_value},
                "alternatives": [{"source": src, "value": val}
                                 for src, val in values[1:] if str(val) != str(winner_value)],
            })

    merged["source_queries"] = sorted({q for m in members for q in
        ([m.get("query")] + (m.get("_prior", {}).get("source_queries") or []))
        if isinstance(q, str) and q})
    merged["sources"] = sorted({s for m in members
                                for s in m.get("_prior", {}).get("sources", [m["source"]])})
    # A database can update the same pointer. Count each distinct normalized
    # snapshot once, excluding run-dependent fields from its fingerprint.
    snapshots = {}
    for m in members:
        prior = m.get("_prior")
        if prior:
            saved = prior.get("source_snapshots")
            for ref in prior["source_record_refs"]:
                versions = saved.get(ref) if isinstance(saved, dict) else None
                if not isinstance(versions, list) or not versions or not all(
                        isinstance(v, str) and re.fullmatch(r"[0-9a-f]{64}|legacy", v)
                        for v in versions):
                    versions = ["legacy"]
                snapshots.setdefault(ref, set()).update(versions)
        else:
            stable = {k: v for k, v in m.items()
                      if k not in ("query", "retrieved_at", "ingest_origin")}
            digest = hashlib.sha256(json.dumps(stable, sort_keys=True).encode()).hexdigest()
            snapshots.setdefault(m["raw_ref"], set()).add(digest)
    merged["source_record_refs"] = list(snapshots)
    merged["source_snapshots"] = {ref: sorted(values) for ref, values in snapshots.items()}
    merged["duplicate_count"] = sum(map(len, snapshots.values()))
    merged["identity_key"] = cluster.identity
    merged["identity_confidence"] = cluster.confidence
    merged["field_sources"] = field_sources
    merged["field_conflicts"] = conflicts
    merged["only_in_one_source"] = len(merged["sources"]) == 1
    merged["mesh"] = _union_lists(members, "mesh")
    merged["references"] = _union_lists(members, "references")
    # Incremental-import provenance is additive: only emitted when a record in
    # the cluster came from organizer-local import state, so ordinary runs keep
    # their pre-existing output byte-for-byte.
    state_members = [rec for rec in members
                     if rec.get("ingest_origin") == "import_state"]
    if state_members:
        merged["ingest_origins"] = sorted({rec.get("ingest_origin") or "response"
                                           for rec in members})
        merged["import_state_refs"] = list(dict.fromkeys(
            ref for m in state_members for ref in
            m.get("_prior", {}).get("source_record_refs", [m["raw_ref"]])
        ))
    # Author identifiers travel with the winning author list (additive key: only
    # emitted when some source actually supplied identifiers, so plain-name runs
    # keep their pre-existing output byte-for-byte).
    detail_values = [(rec.get("source"), rec.get("author_details")) for rec in members
                     if rec.get("author_details")]
    if detail_values:
        detail_values.sort(key=lambda pair: (_priority("authors", pair[0]), pair[0] or ""))
        names = merged["authors"]
        aligned = []
        for index, name in enumerate(names):
            item = {"name": name, "ids": {}}
            for src, details in detail_values:
                # Homonyms require the winning source's own ordered details.
                if names.count(name) > 1:
                    if src != field_sources.get("authors") or details is not next(
                            m.get("author_details") for m in members
                            if m.get("source") == src and m.get("authors") == names):
                        continue
                    matches = details[index:index + 1]
                else:
                    matches = [d for d in details if isinstance(d, dict) and d.get("name") == name]
                if (len(matches) == 1 and _author_identity_ids(matches[0])
                        and matches[0].get("name") == name):
                    item = matches[0]
                    break
            aligned.append(item)
        if any(_author_identity_ids(d) for d in aligned):
            merged["author_details"] = aligned
    return merged


def _union_lists(members: List[Dict[str, Any]], key: str) -> List[str]:
    out: List[str] = []
    for rec in members:
        for item in rec.get(key) or []:
            if item not in out:
                out.append(item)
    return out


# --------------------------------------------------------------------------- #
# Coverage accounting
# --------------------------------------------------------------------------- #

TRACKED_FIELDS = ["title", "authors", "journal", "year", "doi", "pmid",
                  "type", "abstract", "volume", "issue", "pages", "references"]


def coverage_report(records: List[Dict[str, Any]], merged: List[Dict[str, Any]],
                    sources: List[str]) -> Dict[str, Any]:
    per_source: Dict[str, Any] = {}
    for source in sources:
        source_records = [r for r in records if r.get("source") == source]
        field_presence = {}
        for field_name in TRACKED_FIELDS:
            present = sum(1 for r in source_records if _is_present(r.get(field_name)))
            field_presence[field_name] = {
                "present": present,
                "total": len(source_records),
                "rate": round(present / len(source_records), 4) if source_records else 0.0,
            }
        per_source[source] = {
            "raw_records": len(source_records),
            "field_presence": field_presence,
        }

    # Which merged papers were found by exactly one database -> single-source-only.
    only_one = [m for m in merged if m.get("only_in_one_source")]
    only_one_by_source: Dict[str, int] = {}
    for paper in only_one:
        for source in paper.get("sources", []):
            only_one_by_source[source] = only_one_by_source.get(source, 0) + 1

    systematic_gaps = {}
    for field_name in TRACKED_FIELDS:
        rates = [per_source[s]["field_presence"][field_name]["rate"] for s in sources
                 if per_source[s]["raw_records"]]
        if rates and max(rates) == 0.0:
            systematic_gaps[field_name] = "absent from every responding source"

    return {
        "per_source": per_source,
        "single_source_only": {
            "count": len(only_one),
            "by_source": only_one_by_source,
        },
        "systematic_field_gaps": systematic_gaps,
        "tracked_fields": TRACKED_FIELDS,
    }
