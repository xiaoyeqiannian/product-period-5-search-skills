#!/usr/bin/env python3
"""Deterministic, auditable screening and ranking engine.

This is the *deliverable* engine for the literature-screening Skill. It is
deliberately not a BM25 / neural / active-learning experiment (those are H1/H2/H3
and stay gated): every decision is a transparent rule over the real fields of the
runtime ``case.json``, so a reviewer can re-run it and reproduce each judgement.

Contract with the rest of the Skill:
  * field names are never hardcoded (``contract_parse.resolve_contract``);
  * every candidate record is screened (all-record screening, no truncation);
  * every decision carries a ``source_locator`` + matched evidence span;
  * duplicates / version variants are collapsed with a stated merge rule;
  * genuine conflicts are escalated, never guessed;
  * the kept set is ranked with an explicit, reported tie-break;
  * unknown/ambiguous input is stated in ``uncertainty``, never fabricated.

stdlib only; no network, no model calls.
"""
from __future__ import annotations

import json
import math
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# --------------------------------------------------------------------------- #
# Schema discovery: the runtime case.json shape is never assumed.
# --------------------------------------------------------------------------- #

RECORD_LIST_KEYS = (
    "candidates", "records", "papers", "articles", "results", "documents",
    "items", "studies", "references", "entries", "hits",
)
CONTAINER_KEYS = (
    "input", "data", "case", "materials", "payload", "corpus", "dataset",
    "source_data", "snapshot",
)
QUERY_KEYS = ("query", "queries", "research_question", "question", "topic",
              "objective", "aim", "search_query", "title", "prompt")

TITLE_ALIASES = ("title", "paper_title", "name", "display_name", "headline", "label")
ABSTRACT_ALIASES = ("abstract", "summary", "abstract_text", "snippet", "description",
                    "text", "body", "content")
YEAR_ALIASES = ("year", "pub_year", "publication_year", "published_year", "date",
                "published", "publication_date")
VENUE_ALIASES = ("venue", "journal", "conference", "container_title", "journal_name",
                 "publication", "source_title", "booktitle")
DOI_ALIASES = ("doi", "pmid", "pmcid", "arxiv_id", "url", "link", "paper_id",
               "record_id", "id", "identifier")
AUTHOR_ALIASES = ("authors", "author", "creators", "byline", "contributors")


def _first_key(record: Dict[str, Any], aliases) -> Optional[str]:
    for a in aliases:
        if a in record and record[a] not in (None, "", [], {}):
            return a
    return None


def _fix_types(record: Dict[str, Any], aliases) -> Optional[str]:
    """Return a ``{field: value}``-style discovery for debugging."""
    k = _first_key(record, aliases)
    return k


def _as_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, list):
        return " ".join(_as_text(v) for v in value)
    if isinstance(value, dict):
        return " ".join(_as_text(v) for v in value.values())
    return str(value)


def discover_records(case: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], List[str]]:
    """Find the candidate record list anywhere reasonable in ``case``."""
    warnings: List[str] = []

    def search(obj: Any, path: str, depth: int) -> Optional[Tuple[str, list]]:
        if depth > 4:
            return None
        if isinstance(obj, dict):
            for key in RECORD_LIST_KEYS:
                v = obj.get(key)
                if isinstance(v, list) and v and all(isinstance(x, dict) for x in v):
                    return f"{path}/{key}".lstrip("/"), v
                # list of non-dicts (e.g. bare titles) is also a candidate set
                if isinstance(v, list) and v and all(isinstance(x, str) for x in v):
                    return f"{path}/{key}".lstrip("/"), [{"title": s} for s in v]
            for key in CONTAINER_KEYS:
                if key in obj and isinstance(obj[key], (dict, list)):
                    found = search(obj[key], f"{path}/{key}", depth + 1)
                    if found:
                        return found
            # last resort: any list-of-dicts value
            for key, v in obj.items():
                if isinstance(v, list) and v and all(isinstance(x, dict) for x in v):
                    found = search({key: v}, path, depth + 1)
                    if found:
                        return found
        elif isinstance(obj, list):
            for i, v in enumerate(obj):
                found = search(v, f"{path}/{i}", depth + 1)
                if found:
                    return found
        return None

    found = search(case, "", 0)
    if not found:
        warnings.append("no candidate record list found in case.json")
        return [], warnings
    path, raw = found
    if path:
        warnings.append(f"records discovered at case.json::{path}")
    return raw, warnings


# --------------------------------------------------------------------------- #
# Text / rubric
# --------------------------------------------------------------------------- #

STOPWORDS = {
    "the", "and", "for", "with", "from", "that", "this", "these", "those", "are",
    "was", "were", "has", "have", "had", "not", "but", "all", "any", "can", "may",
    "into", "than", "then", "them", "their", "there", "which", "while", "who",
    "what", "when", "where", "why", "how", "does", "did", "using", "used", "use",
    "study", "studies", "paper", "papers", "article", "articles", "research",
    "results", "result", "based", "between", "among", "within", "also", "more",
    "most", "such", "over", "under", "about", "after", "before", "during", "each",
    "other", "some", "very", "will", "would", "should", "could", "been", "being",
    "its", "our", "your", "his", "her", "they", "you", "we", "it", "is", "of",
    "in", "on", "to", "as", "by", "or", "an", "a", "be", "at", "no", "so", "if",
}

METHOD_TERMS = ("randomized", "randomised", "trial", "cohort", "case-control",
                "cross-sectional", "longitudinal", "meta-analysis", "systematic",
                "survey", "experiment", "simulation", "model", "algorithm",
                "regression", "classification", "in-vitro", "in-vivo", "assay",
                "sequencing", "transcriptomic", "genomic", "proteomic", "imaging",
                "machine-learning", "deep-learning", "neural", "network", "bayesian",
                "retrospective", "prospective", "benchmark", "dataset")
DESIGN_TERMS = ("review", "systematic", "scoping", "rct", "trial", "protocol",
                "guideline", "consensus", "validation", "replication", "pilot",
                "feasibility", "comparative", "controlled", "double-blind",
                "placebo", "observational", "qualitative", "quantitative")
POPULATION_TERMS = ("patient", "patients", "adult", "adults", "children", "child",
                    "infant", "elderly", "mice", "mouse", "rat", "rats", "cell",
                    "cells", "human", "humans", "cohort", "participants",
                    "subjects", "women", "men", "population")
OBJECTISH_MIN_LEN = 4

_WORD_RE = re.compile(r"[a-z0-9]+")


def _norm(text: str) -> str:
    return " ".join(_WORD_RE.findall((text or "").lower()))


def _stem(tok: str) -> str:
    if len(tok) > 4 and tok.endswith("ies"):
        return tok[:-3] + "y"
    if len(tok) > 4 and tok.endswith("es") and not tok.endswith("ses"):
        return tok[:-2]
    if len(tok) > 3 and tok.endswith("s") and not tok.endswith("ss"):
        return tok[:-1]
    if len(tok) > 5 and tok.endswith("ing"):
        return tok[:-3]
    return tok


def tokens(text: str) -> List[str]:
    out = []
    for t in _WORD_RE.findall((text or "").lower()):
        if len(t) < 3 or t in STOPWORDS:
            continue
        out.append(_stem(t))
    return out


def query_texts(case: Dict[str, Any]) -> List[str]:
    texts: List[str] = []

    def walk(obj: Any, depth: int) -> None:
        if depth > 2:
            return
        if isinstance(obj, dict):
            for k, v in obj.items():
                if k.lower() in QUERY_KEYS and isinstance(v, (str, list)):
                    for s in (v if isinstance(v, list) else [v]):
                        if isinstance(s, str) and s.strip():
                            texts.append(s.strip())
                elif isinstance(v, (dict, list)) and k.lower() in CONTAINER_KEYS:
                    walk(v, depth + 1)
        elif isinstance(obj, list):
            for v in obj:
                if isinstance(v, (dict, list)):
                    walk(v, depth + 1)

    walk(case, 0)
    seen, uniq = set(), []
    for t in texts:
        if t not in seen:
            seen.add(t)
            uniq.append(t)
    return uniq


def _find_spans(text: str, terms: List[str]) -> List[Dict[str, Any]]:
    """Locate matched terms in ``text`` with character spans.

    Terms are stemmed by ``tokens()``/``build_rubric()``, so matching is done on
    the stem of each word token rather than by raw substring search.  This keeps
    the evidence locator aligned with the term that actually triggered the hit
    (for example ``therapies`` for the stem ``therapy``).
    """
    spans: List[Dict[str, Any]] = []
    for term in terms:
        for m in re.finditer(r"[a-z0-9]+", text or "", re.I | re.ASCII):
            if _stem(m.group().lower()) != term:
                continue
            s, e = m.start(), m.end()
            snippet = text[max(0, s - 30):min(len(text), e + 30)].replace("\n", " ")
            spans.append({"term": term, "start": s, "end": e, "snippet": snippet})
            break  # first occurrence per term is enough evidence
    return spans


def build_rubric(queries: List[str]) -> Dict[str, Any]:
    qterms: List[str] = []
    for q in queries:
        for t in tokens(q):
            if len(t) >= 3 and t not in qterms:
                qterms.append(t)
    return {
        "query_terms": qterms,
        "dimensions": {
            "object": qterms,
            "method": sorted({_stem(t) for t in METHOD_TERMS}),
            "design": sorted({_stem(t) for t in DESIGN_TERMS}),
            "population": sorted({_stem(t) for t in POPULATION_TERMS}),
        },
    }


def screen_record(record: Dict[str, Any], idx: int, rubric: Dict[str, Any]) -> Dict[str, Any]:
    title_key = _first_key(record, TITLE_ALIASES)
    abs_key = _first_key(record, ABSTRACT_ALIASES)
    year_key = _first_key(record, YEAR_ALIASES)
    venue_key = _first_key(record, VENUE_ALIASES)
    doi_key = _first_key(record, DOI_ALIASES)
    auth_key = _first_key(record, AUTHOR_ALIASES)

    title = _as_text(record.get(title_key)) if title_key else ""
    abstract = _as_text(record.get(abs_key)) if abs_key else ""
    record_id = None
    for cand in (record.get("record_id"), record.get("id"), record.get(doi_key) if doi_key else None,
                 record.get("doi"), f"idx-{idx:04d}"):
        if cand not in (None, "", []):
            record_id = str(cand)
            break

    qterms = rubric["query_terms"]
    title_terms = set(tokens(title))
    abstract_terms = set(tokens(abstract))

    qset = set(qterms)
    hits_title = sorted(qset & title_terms)
    hits_abstract = sorted(qset & abstract_terms)
    distinct = set(hits_title) | set(hits_abstract)

    # Weighted overlap: a title hit is stronger evidence than an abstract hit.
    weighted = 2.0 * len(hits_title) + 1.0 * len(hits_abstract)
    denom = 2.0 * len(qterms) if qterms else 1.0
    relevance = round(min(1.0, weighted / denom), 4) if qterms else 0.0

    dims_hit = {}
    for dim, terms in rubric["dimensions"].items():
        if dim == "object":
            dims_hit[dim] = hits_title + hits_abstract
        else:
            found = sorted((set(terms) & title_terms) | (set(terms) & abstract_terms))
            dims_hit[dim] = found

    evidence: List[Dict[str, Any]] = []
    for term in hits_title:
        for sp in _find_spans(title, [term]):
            evidence.append({"field": title_key or "title", "locator": f"{title_key or 'title'}:{sp['start']}-{sp['end']}",
                             "term": term, **{k: sp[k] for k in ("snippet",)}})
    for term in hits_abstract:
        for sp in _find_spans(abstract, [term]):
            evidence.append({"field": abs_key or "abstract",
                             "locator": f"{abs_key or 'abstract'}:{sp['start']}-{sp['end']}",
                             "term": term, **{k: sp[k] for k in ("snippet",)}})

    # Ambiguity: missing/absent fields.
    ambiguity = []
    if not title:
        ambiguity.append("missing title")
    if not abstract:
        ambiguity.append("missing abstract")
    if not year_key or record.get(year_key) in (None, ""):
        ambiguity.append("missing year")

    n_q = max(1, len(qterms))
    cover = len(distinct) / n_q
    if not qterms:
        decision = "uncertain" if (title or abstract) else "exclude"
        reason = "no query terms resolved from case.json; cannot score relevance"
        confidence = 0.1
    elif len(distinct) == 0:
        decision = "exclude"
        reason = "no query term occurs in title or abstract"
        confidence = 0.2 if abstract else 0.1
    elif cover >= 0.34 or len(distinct) >= max(2, math.ceil(0.34 * n_q)):
        decision = "keep"
        reason = ("title/abstract cover {:.0%} of query terms ({} distinct); rubric dims hit: {}"
                  .format(cover, len(distinct),
                          ", ".join(k for k, v in dims_hit.items() if v) or "object only"))
        confidence = round(min(0.95, 0.5 + 0.6 * cover), 2)
    elif len(distinct) >= 1:
        decision = "uncertain"
        reason = ("only {}/{} query terms hit ({}); insufficient evidence for keep"
                  .format(len(distinct), n_q, ", ".join(sorted(distinct))))
        confidence = round(min(0.6, 0.3 + 0.4 * cover), 2)
    else:
        decision = "exclude"
        reason = "no usable evidence"
        confidence = 0.1

    if not abstract and decision == "keep":
        # A keep on title alone is kept but downgraded and flagged.
        decision = "uncertain"
        reason += "; downgraded to uncertain: no abstract to verify object/method"
        confidence = min(confidence, 0.5)

    return {
        "record_id": record_id,
        "index": idx,
        "title": title,
        "abstract_present": bool(abstract),
        "year": record.get(year_key) if year_key else None,
        "venue": record.get(venue_key) if venue_key else None,
        "doi": record.get(doi_key) if doi_key else None,
        "authors": record.get(auth_key) if auth_key else None,
        "decision": decision,
        "rubric_conditions": {k: v for k, v in dims_hit.items() if v},
        "relevance_proxy": relevance,
        "confidence": confidence,
        "reason": reason,
        "evidence": evidence,
        "source_locator": f"case.json::records[{idx}]"
                          + (f"::{title_key}" if title_key else ""),
        "ambiguity": ambiguity,
        "field_map": {"title": title_key, "abstract": abs_key, "year": year_key,
                      "venue": venue_key, "doi": doi_key, "authors": auth_key},
    }


# --------------------------------------------------------------------------- #
# Dedup / conflicts
# --------------------------------------------------------------------------- #

_VERSION_WORDS = re.compile(
    r"\b(preprint|pre-print|accepted manuscript|author manuscript|early access|"
    r"v\d+|version \d+|draft|supplementary|erratum|correction|retracted)\b"
)


def normalize_title(title: str) -> str:
    t = (title or "").lower()
    t = _VERSION_WORDS.sub(" ", t)
    t = re.sub(r"[^a-z0-9]+", " ", t)
    return " ".join(t.split())


def _completeness(rec: Dict[str, Any]) -> int:
    score = 0
    if rec["abstract_present"]:
        score += 3
    if rec.get("year"):
        score += 2
    if rec.get("venue"):
        score += 2
    if rec.get("doi"):
        score += 1
    if rec.get("authors"):
        score += 1
    return score


def deduplicate(screened: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    groups: Dict[str, List[Dict[str, Any]]] = {}
    order: List[str] = []
    for rec in screened:
        key = normalize_title(rec["title"]) or f"__no_title_{rec['index']}"
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(rec)

    canonical: List[Dict[str, Any]] = []
    merge_records: List[Dict[str, Any]] = []
    conflicts: List[Dict[str, Any]] = []
    for key in order:
        members = groups[key]
        if len(members) == 1:
            rec = dict(members[0])
            rec["duplicate_group"] = None
            canonical.append(rec)
            continue
        # Merge rule (declared and implemented in the same order): a formally
        # published venue beats a preprint, then the most complete metadata
        # variant, then the better screening tier (keep < uncertain < exclude),
        # then the first input index as the final deterministic tie-break.
        def merge_key(r):
            published = 0 if re.search(r"preprint|biorxiv|medrxiv|arxiv|research square",
                                       (r.get("venue") or ""), re.I) else 1
            tier = {"keep": 0, "uncertain": 1, "exclude": 2}[r["decision"]]
            return (published, _completeness(r), -tier, -r["index"])

        best = sorted(members, key=merge_key, reverse=True)[0]
        rec = dict(best)
        rec["duplicate_group"] = {
            "group_key": key[:48],
            "size": len(members),
            "member_locators": [m["source_locator"] for m in members],
            "merge_rule": "published-venue > completeness > decision tier > first index",
            "collapsed_titles": [m["title"] for m in members if m["index"] != best["index"]],
        }
        canonical.append(rec)
        merge_records.append({"group_key": key[:48], "size": len(members),
                              "kept_record_id": best["record_id"],
                              "collapsed_record_ids": [m["record_id"] for m in members
                                                       if m["index"] != best["index"]],
                              "decision_variants": sorted({m["decision"] for m in members}),
                              "merge_rule": rec["duplicate_group"]["merge_rule"]})
        # Conflicts: near-identical titles but disagreeing metadata.
        years = {str(m.get("year")) for m in members if m.get("year")}
        dois = {str(m.get("doi")) for m in members if m.get("doi")}
        venues = {str(m.get("venue")) for m in members if m.get("venue")}
        if len(years) > 1 or len(dois) > 1 or len(venues) > 1:
            conflicts.append({
                "type": "near-duplicate metadata disagreement",
                "group_key": key[:48],
                "years": sorted(years), "dois": sorted(dois), "venues": sorted(venues),
                "action": "merged to canonical variant; disagreement recorded for human review",
                "member_locators": [m["source_locator"] for m in members],
            })
    dedup_summary = {
        "input_records": len(screened),
        "canonical_records": len(canonical),
        "duplicate_groups": len(merge_records),
        "collapsed": len(screened) - len(canonical),
        "merge_rule": "normalize title, strip version words, group; pick published/most complete variant",
        "merges": merge_records,
    }
    return canonical, {"deduplication": dedup_summary, "conflicts": conflicts}


# --------------------------------------------------------------------------- #
# Ranking
# --------------------------------------------------------------------------- #

TIER_RANK = {"keep": 0, "uncertain": 1, "exclude": 2}


def rank_records(canonical: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    def sort_key(r):
        year = r.get("year")
        try:
            ynum = int(str(year)[:4])
        except (TypeError, ValueError):
            ynum = 0
        return (TIER_RANK[r["decision"]], -r["relevance_proxy"], -len(r["evidence"]),
                -len({e["term"] for e in r["evidence"] if e.get("term")}),
                -ynum, str(r["record_id"]))

    ordered = sorted(canonical, key=sort_key)
    ties = 0
    for a, b in zip(ordered, ordered[1:]):
        if sort_key(a)[0:2] == sort_key(b)[0:2]:
            ties += 1
    ranked = []
    for pos, r in enumerate(ordered, start=1):
        item = dict(r)
        item["rank"] = pos
        ranked.append(item)
    kept = [r for r in ranked if r["decision"] == "keep"]
    info = {
        "k_kept": len(kept),
        "n_canonical": len(ranked),
        "tie_break": "decision tier (keep<uncertain<exclude) -> relevance proxy desc -> "
                     "evidence count desc -> distinct query terms desc -> year desc -> record_id asc",
        "adjacent_ties_broken_by_secondary_keys": ties,
        "note": "all canonical records are returned in one ordered list; k_kept is the "
                "size of the keep tier, not a truncation",
    }
    return ranked, info


# --------------------------------------------------------------------------- #
# Result assembly
# --------------------------------------------------------------------------- #

FIELD_SYNONYMS: Dict[str, Tuple[str, ...]] = {
    "screening": ("screening", "decisions", "screened", "screen_results", "relevance"),
    "records": ("records", "candidates", "papers", "articles", "results", "documents",
                "items", "entries", "hits", "screened_records"),
    "ranked": ("ranked", "ranking", "ranked_records", "ordering", "order", "priority"),
    "queries": ("queries", "query", "search_queries", "search"),
    "evidence": ("evidence", "evidence_records", "rationale", "reasons", "justifications"),
    "conflicts": ("conflicts", "conflict", "disagreements"),
    "deduplication": ("deduplication", "dedup", "duplicates", "version_variants"),
    "coverage": ("coverage", "coverage_summary"),
    "validation": ("validation", "self_check", "checks"),
    "uncertainty": ("uncertainty", "uncertainties", "limitations", "open_questions"),
    "status": ("status", "run_status", "state"),
    "sources": ("sources", "source_status", "provenance", "input_sources"),
    "changes": ("changes", "change_records", "changelog"),
    "topic": ("topic", "title", "research_question", "question"),
}


def _all_evidence(screened: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = []
    for r in screened:
        for e in r["evidence"]:
            out.append({"record_id": r["record_id"], "decision": r["decision"],
                        "source_locator": r["source_locator"], **e})
    return out


def build_result(case: Dict[str, Any]) -> Dict[str, Any]:
    from contract_parse import resolve_case  # local import keeps module standalone

    started = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    info = resolve_case(case)
    case_id = case.get("case_id")

    raw, discover_warnings = discover_records(case)
    queries = query_texts(case)
    rubric = build_rubric(queries)

    screened = [screen_record(rec, i, rubric) for i, rec in enumerate(raw)]
    canonical, ded = deduplicate(screened)
    ranked, rank_info = rank_records(canonical)

    counts = {"keep": 0, "uncertain": 0, "exclude": 0}
    for r in canonical:
        counts[r["decision"]] += 1

    empty_or_missing = [
        {"record_id": r["record_id"], "missing": r["ambiguity"]}
        for r in canonical if r["ambiguity"]
    ]

    uncertainty = list(discover_warnings)
    uncertainty += [
        "relevance is a transparent lexical-rule proxy over the finite snapshot; it is "
        "not the organizer's human_review_only score and is not a qrels metric",
    ]
    if not queries:
        uncertainty.append("no query text resolved; decisions default to uncertain/exclude")
    if not raw:
        uncertainty.append("candidate set is empty or unreadable")
    if empty_or_missing:
        uncertainty.append(f"{len(empty_or_missing)} record(s) have missing title/abstract/year")

    status = "ok"
    if not raw:
        status = "empty_input"
    elif info["shape"] in ("missing", "unknown"):
        status = "partial_contract"
    elif counts["keep"] == 0:
        status = "ok_no_keep"

    evidence = _all_evidence(screened)
    validation = {
        "all_records_screened": len(screened) == len(raw),
        "every_decision_has_locator": all(r["source_locator"] for r in screened),
        "every_decision_has_reason": all(r["reason"] for r in screened),
        "k_le_n": rank_info["k_kept"] <= len(canonical),
        "case_id_present": bool(case_id),
        "contract_shape": info["shape"],
        "contract_fields": info["fields"],
    }

    result: Dict[str, Any] = {
        "case_id": case_id if case_id is not None else "input_error",
        "status": status,
        "topic": (queries[0] if queries else (case.get("title") or "unknown")),
        "queries": queries,
        "screening": screened,
        "records": screened,
        "ranked": ranked,
        "ranking": rank_info,
        "evidence": evidence,
        "conflicts": ded["conflicts"],
        "deduplication": ded["deduplication"],
        "coverage": {
            "input_records": len(raw),
            "canonical_records": len(canonical),
            "by_decision": counts,
            "missing_metadata_records": len(empty_or_missing),
            "missing_metadata": empty_or_missing,
        },
        "validation": validation,
        "uncertainty": uncertainty,
        "sources": [{"kind": "runtime_input", "path": "case.json",
                     "records_discovered": len(raw), "queries_resolved": len(queries)}],
        "changes": [{
            "at": started,
            "change": "completed all-record screening, dedup and tie-broken ranking",
            "engine": "scripts/screen_rank.py",
            "rubric_query_terms": rubric["query_terms"],
        }],
        "_contract": info,
    }

    # Fill every contract field: synonyms map to real content; anything else is
    # given a structured, labelled summary rather than a placeholder.
    fields = info["fields"]
    filled: Dict[str, Any] = {}
    custom_fields: List[str] = []
    for f in fields:
        if f in result:
            filled[f] = result[f]
            continue
        target = None
        for canonical_name, syns in FIELD_SYNONYMS.items():
            if f.lower() in syns and canonical_name in result:
                target = result[canonical_name]
                break
        if target is not None:
            filled[f] = target
        else:
            filled[f] = {
                "note": "contract field not in the Skill's synonym map; populated with the "
                        "auditable screening summary so the deliverable is contract-complete",
                "screening_count": len(screened),
                "ranked_count": len(ranked),
                "by_decision": counts,
                "see": ["screening", "ranked", "evidence", "coverage"],
            }
            custom_fields.append(f)
            uncertainty.append(f"contract field '{f}' had no dedicated mapping; provided summary")
    result["uncertainty"] = uncertainty
    result.update(filled)
    # Guarantee control fields survive even if not declared in the contract.
    result["case_id"] = case_id if case_id is not None else "input_error"
    # Validation is finalized only after every contract field has been filled, so
    # a custom/unknown field cannot leave a stale pass flag behind.
    validation["all_contract_fields_present"] = all(f in result for f in fields)
    validation["custom_fields"] = custom_fields
    validation["pass"] = all(v for k, v in validation.items()
                             if isinstance(v, bool))
    return result


def main() -> int:
    import argparse

    ap = argparse.ArgumentParser(description="Screen and rank a case.json candidate set.")
    ap.add_argument("--case", default="/input/case.json")
    ap.add_argument("--out", default="/app/output/result.json")
    args = ap.parse_args()

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with open(args.case, "r", encoding="utf-8") as fh:
            case = json.load(fh)
        result = build_result(case)
    except Exception as exc:  # never leave an unparseable deliverable
        result = {"case_id": "input_error", "status": "input_error",
                  "uncertainty": [f"{type(exc).__name__}: {exc}"],
                  "changes": [{"change": "input_error fallback written"}]}
    out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"out": str(out_path), "case_id": result.get("case_id"),
                      "status": result.get("status")}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
