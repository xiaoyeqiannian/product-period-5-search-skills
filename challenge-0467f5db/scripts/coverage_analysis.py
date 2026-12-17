#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""coverage_analysis.py -- deterministic retrieval-coverage & gap analysis engine.

Skill: search-coverage-gap-matrix (version 0.2.0)

Given one case file (organizer-provided /input/case.json shape), this engine:
  1. freezes a de-duplicated, conflict-aware reference set (the coverage denominator);
  2. matches the retrieval result set against it with published rules
     (exact identifier / title+author+year -> strict hit; title similarity ->
     fuzzy hit flagged for human adjudication, never silently counted);
  3. classifies every reference item that was not strictly retrieved into an
     actionable miss category, citing the concrete query/database/field/window;
  4. simulates supplementary queries per miss class, verifies every claimed new
     hit against the actual new query expression, reports marginal gain with an
     explicit stop rule (zero-gain actions are executed at most once);
  5. builds a database x time-window x topic-cluster coverage matrix, flags
     empty cells that should not be empty, and renders PNG/PDF previews.

All numbers are recomputable from the case file alone. No network, no LLM.
Offline by construction: resources: none.

Usage:
    python3 coverage_analysis.py --case /input/case.json --out /app/output
    python3 coverage_analysis.py --case examples/fixture_case.json --out run/output
"""
import argparse
import csv
import html
import json
import math
import os
import re
import sys
import unicodedata
import urllib.parse
from collections import Counter

SKILL_VERSION = "coverage-matrix-0.2.0"
MATCHING_RULES_VERSION = "matching-rules-2026-12-17"
FUZZY_TITLE_THRESHOLD = 0.80
FUZZY_ORDER_MIN = 0.25

STOPWORDS = {
    "a", "an", "the", "of", "and", "or", "in", "on", "for", "to", "with",
    "by", "from", "at", "as", "is", "are", "was", "were", "be", "been",
    "using", "used", "based", "study", "studies", "analysis", "results",
    "effect", "effects", "role", "review", "novel", "new",
}

GREEK_MAP = {
    "α": "alpha", "β": "beta", "γ": "gamma", "δ": "delta", "ε": "epsilon",
    "ζ": "zeta", "η": "eta", "θ": "theta", "ι": "iota", "κ": "kappa",
    "λ": "lambda", "μ": "mu", "µ": "mu", "ν": "nu", "ξ": "xi",
    "ο": "omicron", "π": "pi", "ρ": "rho", "σ": "sigma", "ς": "sigma",
    "τ": "tau", "υ": "upsilon", "φ": "phi", "χ": "chi", "ψ": "psi",
    "ω": "omega",
}

DOI_PLACEHOLDERS = {
    "", "none", "null", "n/a", "na", "nan", "unknown", "-", "--", "missing",
    "pending", "tbd", "doi", "nil", "not available", "not_available",
}

MISSING = object()

REFERENCE_KEYS = (
    "reference_set", "known_set", "references", "gold_set", "included_set",
    "reference_items", "known_references", "reference_literature",
)
RETRIEVAL_KEYS = (
    "retrieved", "retrieval_results", "retrieved_records",
    "candidate_literature", "candidates", "records", "search_results",
    "results", "retrieval_set", "retrieved_items", "hits",
)
QUERY_KEYS = (
    "queries", "query_set", "search_queries", "query_records",
    "queries_run", "query_log",
)
GRAPH_KEYS = (
    "reference_graph", "citation_graph", "retained_reference_graph", "graph",
)
CLUSTER_KEYS = ("topic_clusters", "clusters", "themes", "topic_cluster")
CONTRACT_KEYS = ("output_contract", "output_requirements", "contract")

CONTRACT_ALIASES = {
    "coverage": "coverage",
    "coverage_rate": "coverage",
    "coverage_summary": "coverage",
    "coverage_report": "coverage",
    "coverage_statistics": "coverage",
    "summary": "coverage",
    "overview": "coverage",
    "reference_set": "reference_set",
    "known_set": "reference_set",
    "references": "reference_set",
    "included_set": "reference_set",
    "reference_literature": "reference_set",
    "gaps": "gaps",
    "gap_analysis": "gaps",
    "gap_classification": "gaps",
    "missed": "gaps",
    "missing": "gaps",
    "miss_list": "gaps",
    "missed_literature": "gaps",
    "missed_ids": "gaps",
    "omissions": "gaps",
    "omission_analysis": "gaps",
    "unresolved": "gaps",
    "unresolved_ids": "gaps",
    "supplementary_search": "supplementary_search",
    "supplementary": "supplementary_search",
    "supplementary_queries": "supplementary_search",
    "follow_up_search": "supplementary_search",
    "additional_search": "supplementary_search",
    "query_log": "evidence",
    "queries": "evidence",
    "query_records": "evidence",
    "evidence": "evidence",
    "sources": "evidence",
    "source_records": "evidence",
    "evidence_records": "evidence",
    "provenance": "evidence",
    "source_locations": "evidence",
    "traceability": "evidence",
    "change_records": "evidence",
    "changes": "evidence",
    "status": "status",
    "run_status": "status",
    "retrieved": "retrieved",
    "candidates": "retrieved",
    "candidate": "retrieved",
    "candidate_literature": "retrieved",
    "literature": "retrieved",
    "results": "retrieved",
    "candidate_records": "retrieved",
    "retrieval_results": "retrieved",
    "documents": "retrieved",
    "retrieved_records": "retrieved",
    "matrix": "coverage_matrix",
    "coverage_matrix": "coverage_matrix",
    "gap_matrix": "coverage_matrix",
    "hit_matrix": "coverage_matrix",
    "match_matrix": "coverage_matrix",
    "uncertainty": "uncertainty",
    "uncertainties": "uncertainty",
    "limits": "uncertainty",
    "limitations": "uncertainty",
    "closed_loop_review": "closed_loop_review",
    "quality_workflow": "closed_loop_review",
    "review": "closed_loop_review",
    "quality_review": "closed_loop_review",
    "reference_graph": "reference_graph",
    "citation_graph": "reference_graph",
    "graph": "reference_graph",
    "per_reference": "per_reference_view",
    "per_reference_status": "per_reference_view",
    "hit_status": "per_reference_view",
    "match_details": "per_reference_view",
}


# --------------------------------------------------------------------------
# tolerant case loading
# --------------------------------------------------------------------------
def _iter_scopes(raw):
    scopes = [raw]
    seen = {id(raw)}

    def add(d):
        if isinstance(d, dict) and id(d) not in seen:
            seen.add(id(d))
            scopes.append(d)

    for key in ("input", "case", "task", "data", "payload", "materials",
                "artifacts", "search", "retrieval", "query_workflow",
                "reference_workflow", "retrieval_workflow",
                "iteration_workflow", "quality_workflow", "evidence",
                "result", "results"):
        if isinstance(raw.get(key), dict):
            add(raw[key])
    for sc in list(scopes):
        for key in ("input", "case", "task", "data", "payload"):
            if isinstance(sc.get(key), dict):
                add(sc[key])
    return scopes


def _load_case(path):
    with open(path, "r", encoding="utf-8") as fh:
        raw = json.load(fh)
    return raw, _iter_scopes(raw)


def _find_present_any(scopes, names):
    """Return (key, value, containing_dict) for the first present key.

    Explicit empty containers ([] / {}) count as present: a declared empty
    retrieval set must never be silently replaced by an alternative field.
    """
    for name in names:
        for sc in scopes:
            if isinstance(sc, dict) and name in sc:
                return name, sc[name], sc
    return None, MISSING, None


def _pick(scopes, *names, default=None):
    for sc in scopes:
        for n in names:
            if isinstance(sc, dict) and n in sc and sc[n] not in (None, "", [], {}):
                return sc[n]
    return default


def _get_first(rec, names, default=None):
    if not isinstance(rec, dict):
        return default
    for n in names:
        if n in rec and rec[n] is not None and rec[n] != "":
            return rec[n]
    return default


def _as_list(value):
    if value is None or value is MISSING:
        return []
    if isinstance(value, list):
        return value
    if isinstance(value, dict):
        out = []
        for k, v in value.items():
            if isinstance(v, dict):
                v = dict(v)
                v.setdefault("id", k)
                out.append(v)
            else:
                out.append({"id": k, "value": v})
        return out
    return [value]


def _rec_id(rec):
    if isinstance(rec, dict):
        for k in ("id", "record_id", "ref_id", "reference_id", "referenceId",
                  "recordId"):
            if rec.get(k) not in (None, ""):
                return str(rec[k])
        doi = norm_doi(rec.get("doi") or rec.get("DOI"))
        if doi:
            return "doi:" + doi
        pmid = norm_pmid(rec.get("pmid") or rec.get("PMID"))
        if pmid:
            return "pmid:" + pmid
        t = norm_title(rec.get("title"))
        if t:
            return "title:" + t[:60]
        return json.dumps(rec, sort_keys=True, ensure_ascii=False)[:60]
    return str(rec)


# --------------------------------------------------------------------------
# normalisation
# --------------------------------------------------------------------------
def norm_db(value):
    s = str(value or "").strip().lower()
    return s or "unspecified"


def to_year(value):
    """Parse a 4-digit year robustly; reject booleans / decimal years."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if 1000 <= value <= 2999 else None
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value) or not value.is_integer():
            return None
        y = int(value)
        return y if 1000 <= y <= 2999 else None
    s = str(value).strip()
    if not s:
        return None
    m = re.match(r"^(\d{4})(?:$|[-/]|年|T|\s)", s)
    if m:
        y = int(m.group(1))
        return y if 1000 <= y <= 2999 else None
    # full date strings / parenthesised years
    m = re.search(r"\b(1[5-9]\d{2}|20\d{2}|21\d{2})\b", s)
    return int(m.group(1)) if m else None


def norm_pmid(value):
    if value is None or isinstance(value, bool):
        return ""
    s = str(value).strip().lower()
    if not s:
        return ""
    s = re.sub(r"^(?:pmid[:\s]*|pmc[:\s]*)", "", s)
    s = s.strip()
    if s in DOI_PLACEHOLDERS:
        return ""
    if re.match(r"^\d+$", s):
        return s
    return ""


def norm_doi(value):
    if value is None or isinstance(value, bool):
        return ""
    s = str(value).strip()
    if not s:
        return ""
    # decode percent-encoded DOI URLs (e.g. %2F, %2E) before normalisation
    for _ in range(3):
        try:
            unq = urllib.parse.unquote(s)
        except Exception:
            break
        if unq == s:
            break
        s = unq
    s = s.strip().strip("<>").strip()
    s = re.sub(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*|doi\s+)", "",
               s, flags=re.I)
    s = s.strip().lower()
    s = s.split("?", 1)[0].split("#", 1)[0]
    # drop any wrapping prefix before the DOI itself, e.g. "(10.1000/foo)"
    if not s.startswith("10."):
        m = re.search(r"10\.\d+/", s)
        if m:
            s = s[m.start():]
    # strip trailing sentence punctuation but keep balanced DOI parentheses
    while s and s[-1] in ".,;:":
        s = s[:-1]
    while s and s[-1] in ")]":
        closing = s[-1]
        opening = "(" if closing == ")" else "["
        if s.count(closing) > s.count(opening):
            s = s[:-1]
        else:
            break
    s = s.strip().lower()
    if s in DOI_PLACEHOLDERS:
        return ""
    if not s.startswith("10.") or "/" not in s:
        return ""
    return s


def _unicode_prepare(value):
    """NFKD, drop combining marks, map Greek letters to names, casefold."""
    s = html.unescape(str(value))
    s = re.sub(r"<[^>]+>", " ", s)
    s = unicodedata.normalize("NFKD", s)
    out = []
    for ch in s:
        if unicodedata.combining(ch):
            continue
        low = ch.lower()
        if low in GREEK_MAP:
            out.append(" " + GREEK_MAP[low] + " ")
        else:
            out.append(ch)
    return "".join(out).casefold()


def norm_title_tokens(value):
    if not value:
        return []
    s = _unicode_prepare(value)
    s = re.sub(r"[^a-z0-9]+", " ", s)
    toks = []
    for t in s.split():
        if not t:
            continue
        if t in STOPWORDS:
            continue
        if len(t) <= 2 and not any(ch.isdigit() for ch in t):
            continue
        toks.append(t)
    return toks


def norm_title(value):
    return " ".join(norm_title_tokens(value))


def _year_of(rec):
    if not isinstance(rec, dict):
        return None
    raw = _get_first(rec, ("year", "publication_year", "pub_year",
                           "published_year", "publication_date", "date"), None)
    return to_year(raw)


def author_surnames(rec):
    if not isinstance(rec, dict):
        return []
    authors = _get_first(rec, ("authors", "author", "author_names",
                               "authors_list"), [])
    if isinstance(authors, str):
        authors = [authors]
    out = []
    for a in _as_list(authors):
        if isinstance(a, dict):
            a = a.get("name") or a.get("full_name") or a.get("surname") or ""
        s = str(a).strip()
        if not s:
            continue
        if "," in s:
            surname = s.split(",", 1)[0]
        else:
            parts = [p for p in re.split(r"\s+", s) if p]
            if len(parts) == 1:
                surname = parts[0]
            else:
                last = parts[-1].rstrip(".")
                first = parts[0].rstrip(".")
                if len(last) <= 1 or parts[-1].endswith("."):
                    surname = parts[0]
                elif len(first) <= 1 or parts[0].endswith("."):
                    surname = parts[-1]
                else:
                    surname = parts[0]
        surname = re.sub(r"[^a-z]+", "", _unicode_prepare(surname))
        if surname:
            out.append(surname)
    return out


def first_author_surname(rec):
    s = author_surnames(rec)
    return s[0] if s else ""


def _authors_overlap(a, b):
    sa, sb = set(a.get("_surnames") or []), set(b.get("_surnames") or [])
    if not sa or not sb:
        return True  # unknown authors are not a blocker
    return bool(sa & sb)


def _initialise_meta(r):
    """Attach normalised private fields to a record dict."""
    r["_doi"] = norm_doi(_get_first(r, ("doi", "DOI", "Doi")))
    r["_pmid"] = norm_pmid(_get_first(r, ("pmid", "PMID", "pm_id",
                                         "PubMed_ID")))
    r["_title_tokens"] = norm_title_tokens(r.get("title"))
    r["_surnames"] = author_surnames(r)
    r["_year"] = _year_of(r)
    return r


def make_key(rec):
    _initialise_meta(rec)
    if rec["_doi"]:
        return "doi:" + rec["_doi"]
    if rec["_pmid"]:
        return "pmid:" + rec["_pmid"]
    title = norm_title(rec.get("title"))
    author = first_author_surname(rec)
    year = rec["_year"]
    if title and author:
        return "tay:%s|%s|%s" % (title, author, year if year is not None else "")
    if title:
        return "tay:%s||%s" % (title, year if year is not None else "")
    return "id:%s" % _rec_id(rec)


def _unusable_status(rec):
    for k in ("retracted", "is_retracted", "withdrawn", "is_withdrawn"):
        if isinstance(rec.get(k), bool) and rec.get(k):
            return True, "retracted"
    raw = _get_first(rec, ("availability", "usability", "record_status",
                           "status", "availability_status",
                           "full_text_available", "access"), None)
    if isinstance(raw, bool):
        return (not raw), ("not_available" if not raw else "full_text")
    s = str(raw or "").strip()
    low = s.lower()
    markers = ("retract", "withdraw", "unavailable", "no_fulltext",
               "no_full_text", "no full text", "not_available",
               "not available", "no_access", "no access", "inaccessible",
               "paywall", "permission", "embargo", "无法获取", "撤稿",
               "不可用", "无全文")
    if any(m in low for m in markers):
        return True, s
    return False, (s or "unspecified")


# --------------------------------------------------------------------------
# reference / retrieval / query builders
# --------------------------------------------------------------------------
def _prepare_ref(raw, fallback_index, used_ids):
    r = dict(raw) if isinstance(raw, dict) else {"title": str(raw)}
    declared = _get_first(r, ("id", "ref_id", "reference_id", "record_id",
                              "referenceId", "ref"), None)
    rid = str(declared) if declared not in (None, "") else None
    _initialise_meta(r)
    if not rid:
        if r["_doi"]:
            rid = "doi:" + r["_doi"]
        elif r["_pmid"]:
            rid = "pmid:" + r["_pmid"]
        elif r["_title_tokens"]:
            rid = "title:" + "_".join(r["_title_tokens"][:4])
        else:
            rid = "ref-%02d" % (fallback_index + 1)
    if rid in used_ids:
        base = rid
        n = 2
        while "%s#%d" % (base, n) in used_ids:
            n += 1
        rid = "%s#%d" % (base, n)
        r["_id_collision_resolved_from"] = base
    used_ids.add(rid)
    r["_id"] = rid
    unusable, avail_raw = _unusable_status(r)
    r["_unusable"] = unusable
    r["_availability"] = avail_raw
    r["_source"] = _get_first(r, ("source", "database", "db", "source_database",
                                  "index"), None)
    r["_source_key"] = norm_db(r["_source"])
    return r


def _identifier_conflict(a, b):
    conf = []
    if a.get("_doi") and b.get("_doi") and a["_doi"] != b["_doi"]:
        conf.append({"field": "doi", "values": [a["_doi"], b["_doi"]]})
    if a.get("_pmid") and b.get("_pmid") and a["_pmid"] != b["_pmid"]:
        conf.append({"field": "pmid", "values": [a["_pmid"], b["_pmid"]]})
    return conf


def _same_title(a, b):
    ta, tb = a["_title_tokens"], b["_title_tokens"]
    return bool(ta) and bool(tb) and tuple(ta) == tuple(tb)


def _years_compatible(a, b):
    ya, yb = a.get("_year"), b.get("_year")
    if ya is None or yb is None:
        return True
    return ya == yb


def _same_work(a, b):
    if _identifier_conflict(a, b):
        return False
    if a["_doi"] and b["_doi"] and a["_doi"] == b["_doi"]:
        return True
    if a["_pmid"] and b["_pmid"] and a["_pmid"] == b["_pmid"]:
        return True
    if _same_title(a, b) and _years_compatible(a, b) and _authors_overlap(a, b):
        return True
    return False


def _is_conflict_duplicate(a, b):
    return bool(_identifier_conflict(a, b)) and _same_title(a, b) \
        and _years_compatible(a, b) and _authors_overlap(a, b)


def _merge_ref_into(u, r):
    u.setdefault("_duplicate_records", []).append(r["_id"])
    if not u.get("title") and r.get("title"):
        u["title"] = r.get("title")
        u["_title_tokens"] = r["_title_tokens"]
    if not u.get("_doi") and r.get("_doi"):
        u["_doi"] = r["_doi"]
        u["doi"] = r.get("doi")
    if not u.get("_pmid") and r.get("_pmid"):
        u["_pmid"] = r["_pmid"]
        u["pmid"] = r.get("pmid")
    if not u.get("abstract") and r.get("abstract"):
        u["abstract"] = r.get("abstract")
    if not u.get("_surnames") and r.get("_surnames"):
        u["_surnames"] = r["_surnames"]
    if not u.get("_source") and r.get("_source"):
        u["_source"] = r["_source"]
        u["_source_key"] = r["_source_key"]
    if r.get("_unusable") and not u.get("_unusable"):
        u["_unusable"] = True
        u["_availability"] = r.get("_availability") or u.get("_availability")
    if r.get("_year") is not None and u.get("_year") is None:
        u["_year"] = r["_year"]
    if norm_title(r.get("title")) and norm_title(u.get("title")) and \
            norm_title(r.get("title")) != norm_title(u.get("title")):
        u.setdefault("_merged_metadata_conflicts", []).append(
            {"field": "title", "values": [u.get("title"), r.get("title")]})


def build_reference_set(scopes):
    key_name, raw, _ = _find_present_any(scopes, REFERENCE_KEYS)
    if raw is MISSING or raw is None:
        return [], [], [], [], key_name, False
    raw_list = _as_list(raw)
    unique, duplicates, conflicts = [], [], []
    used_ids = set()
    for i, item in enumerate(raw_list):
        r = _prepare_ref(item, i, used_ids)
        merged = False
        for u in unique:
            if _is_conflict_duplicate(u, r):
                conflicts.append({
                    "kept": u["_id"], "other": r["_id"],
                    "title": u.get("title"),
                    "conflict": _identifier_conflict(u, r),
                })
                continue
            if _same_work(u, r):
                reason = "same_identifier"
                if not (u["_doi"] and r["_doi"] and u["_doi"] == r["_doi"]) and \
                        not (u["_pmid"] and r["_pmid"] and u["_pmid"] == r["_pmid"]):
                    if (u["_doi"] and not r["_doi"]) or (r["_doi"] and not u["_doi"]):
                        reason = "title_author_year_duplicate_missing_identifier"
                    elif (u["_pmid"] and not r["_pmid"]) or (r["_pmid"] and not u["_pmid"]):
                        reason = "title_author_year_duplicate_missing_pmid"
                    else:
                        reason = "title_author_year_duplicate_no_identifiers"
                duplicates.append({"kept": u["_id"], "dropped": r["_id"],
                                   "key": make_key(u), "reason": reason})
                _merge_ref_into(u, r)
                merged = True
                break
        if not merged:
            unique.append(r)
    unusable = [r["_id"] for r in unique if r.get("_unusable")]
    return unique, duplicates, unusable, conflicts, key_name, True


def _prepare_retrieved(raw, index, used_ids):
    r = dict(raw) if isinstance(raw, dict) else {"title": str(raw)}
    declared = _get_first(r, ("record_id", "id", "retrieved_id", "hit_id",
                              "result_id", "ref_id", "recordId"), None)
    rid = str(declared) if declared not in (None, "") else None
    _initialise_meta(r)
    if not rid:
        if r["_doi"]:
            rid = "doi:" + r["_doi"]
        elif r["_pmid"]:
            rid = "pmid:" + r["_pmid"]
        elif r["_title_tokens"]:
            rid = "title:" + "_".join(r["_title_tokens"][:4])
        else:
            rid = "rec-%03d" % (index + 1)
    if rid in used_ids:
        base = rid
        n = 2
        while "%s#%d" % (base, n) in used_ids:
            n += 1
        rid = "%s#%d" % (base, n)
        r["_id_collision_resolved_from"] = base
    used_ids.add(rid)
    r["_id"] = rid
    r["_db"] = str(_get_first(r, ("database", "source", "db", "index",
                                  "source_database"), "unspecified"))
    r["_db_key"] = norm_db(r["_db"])
    r["_query"] = str(_get_first(r, ("query_id", "query", "qid", "search_id",
                                     "query_ref"), "unspecified"))
    return r


def build_retrieval_set(scopes):
    key_name, raw, _ = _find_present_any(scopes, RETRIEVAL_KEYS)
    if raw is MISSING or raw is None:
        return [], key_name, False
    out = []
    used_ids = set()
    for i, item in enumerate(_as_list(raw)):
        out.append(_prepare_retrieved(item, i, used_ids))
    return out, key_name, True


def build_queries(scopes):
    key_name, raw, _ = _find_present_any(scopes, QUERY_KEYS)
    qs = _as_list(raw) if raw is not MISSING else []
    out = []
    for i, q in enumerate(qs):
        if not isinstance(q, dict):
            q = {"expression": str(q)}
        expression = _get_first(q, ("expression", "query", "query_string",
                                     "search_expression", "terms", "text"), "")
        qid = _get_first(q, ("query_id", "id", "qid", "name"), None)
        if qid in (None, "") or (expression == qid and "query" in q and "expression" not in q):
            qid = "q%d" % (i + 1)
        fields = _get_first(q, ("fields", "search_fields", "field",
                                "search_field"), ["title"])
        if isinstance(fields, str):
            fields = [f.strip() for f in re.split(r"[,;+]|\band\b", fields)
                      if f.strip()] or ["title"]
        fields = [str(f).strip().lower() for f in _as_list(fields)] or ["title"]
        yf = _get_first(q, ("year_from", "from_year", "start_year",
                            "year_start", "yearFrom"), None)
        yt = _get_first(q, ("year_to", "to_year", "end_year", "year_end",
                            "yearTo"), None)
        yr = _get_first(q, ("year_range", "years_range", "date_range"), None)
        if isinstance(yr, (list, tuple)) and len(yr) >= 2:
            if yf is None:
                yf = yr[0]
            if yt is None:
                yt = yr[1]
        elif isinstance(yr, (list, tuple)) and len(yr) == 1:
            if yf is None:
                yf = yr[0]
            if yt is None:
                yt = yr[0]
        raw_years = _get_first(q, ("years", "year_list"), None)
        years = None
        if raw_years not in (None, "", []):
            years = sorted({y for y in (to_year(x) for x in _as_list(raw_years))
                            if y is not None}) or None
        database = str(_get_first(q, ("database", "source", "db", "index"),
                                  "unspecified"))
        out.append({
            "query_id": str(qid),
            "expression": str(expression),
            "database": database,
            "db_key": norm_db(database),
            "fields": fields,
            "year_from": to_year(yf),
            "year_to": to_year(yt),
            "years": years,
            "raw": q,
        })
    return out, key_name


def build_graph(scopes):
    _, g, _ = _find_present_any(scopes, GRAPH_KEYS)
    if not isinstance(g, dict):
        return {}
    return {str(k): [str(x) for x in _as_list(v)] for k, v in g.items()}


def build_clusters(scopes, queries):
    _, cl, _ = _find_present_any(scopes, CLUSTER_KEYS)
    out = {}
    if isinstance(cl, dict):
        for name, terms in cl.items():
            out[str(name)] = [str(t).lower() for t in _as_list(terms)]
    elif isinstance(cl, list):
        for i, item in enumerate(cl):
            if isinstance(item, dict):
                out[str(item.get("name") or item.get("cluster") or
                        ("C%d" % i))] = [
                    str(t).lower() for t in
                    _as_list(item.get("terms") or item.get("keywords"))]
    if not out:
        for q in queries:
            toks = [t for t in norm_title(q["expression"]).split()
                    if len(t) > 3]
            if toks:
                out["cluster_" + q["query_id"]] = toks[:4]
    if not out:
        out["all"] = []
    return out


# --------------------------------------------------------------------------
# query expression parsing and matching
# --------------------------------------------------------------------------
def _expr_patterns(text):
    s = _unicode_prepare(text)
    s = re.sub(r"[^a-z0-9*]+", " ", s)
    toks = []
    for t in s.split():
        if t in STOPWORDS:
            continue
        if "*" not in t and len(t) <= 2 and not any(ch.isdigit() for ch in t):
            continue
        toks.append(t)
    return toks


def parse_expression(expression):
    text = str(expression or "")
    proximity = []

    def prox_repl(m):
        phrase = m.group(1)
        n = int(m.group(2))
        toks = norm_title_tokens(phrase)
        if toks:
            proximity.append({"phrase": toks, "distance": n})
        return " " + phrase + " "

    text = re.sub(r'"([^"]+)"\s*~\s*(\d+)', prox_repl, text)
    text = re.sub(r"\b([A-Za-z0-9_]+(?:\s+[A-Za-z0-9_]+)+)\s+NEAR/(\d+)",
                  prox_repl, text, flags=re.I)
    neg = []

    def not_paren(m):
        neg.extend(norm_title_tokens(m.group(1)))
        return " "

    text = re.sub(r"\bNOT\b\s*\(([^)]*)\)", not_paren, text, flags=re.I)

    def not_word(m):
        neg.extend(norm_title_tokens(m.group(1)))
        return " "

    text = re.sub(r'\bNOT\b\s*("[^"]+"|[^\s()]+)', not_word, text, flags=re.I)

    def minus_word(m):
        neg.extend(norm_title_tokens(m.group(1)))
        return " "

    text = re.sub(r"(?<![A-Za-z0-9*])-([A-Za-z0-9*_]+)", minus_word, text)
    clauses = []
    for c in re.split(r"\bOR\b", text, flags=re.I):
        pats = []
        for part in re.split(r"\bAND\b", c, flags=re.I):
            pats.extend(_expr_patterns(part))
        if pats:
            clauses.append(list(dict.fromkeys(pats)))
    positive = sorted(set(p for cl in clauses for p in cl))
    return {
        "clauses": clauses,
        "positive_terms": positive,
        "negative_terms": sorted(set(neg)),
        "proximity": proximity,
        "raw": expression,
    }


def _pattern_matches(pattern, tok):
    if not pattern:
        return False
    if "*" in pattern:
        regex = "^" + ".*".join(re.escape(x) for x in pattern.split("*")) + "$"
        return re.match(regex, tok) is not None
    return pattern == tok


def _proximity_ok(tokens, phrase, distance):
    if not phrase:
        return False
    if len(phrase) == 1:
        return phrase[0] in tokens
    for i, t in enumerate(tokens):
        if t != phrase[0]:
            continue
        prev = i
        ok = True
        for tok in phrase[1:]:
            found = None
            for j in range(prev + 1, len(tokens)):
                if tokens[j] == tok:
                    found = j
                    break
            if found is None:
                ok = False
                break
            prev = found
        if ok:
            span = prev - i + 1
            if span - len(phrase) <= distance:
                return True
    return False


def expression_matches(parsed, tokens):
    token_set = set(tokens)
    for p in parsed["negative_terms"]:
        if any(_pattern_matches(p, t) for t in token_set):
            return False, {"excluded_by_negation": True,
                           "negated_term_present": p}
    for pr in parsed["proximity"]:
        if not _proximity_ok(tokens, pr["phrase"], pr["distance"]):
            return False, {"proximity_failed": pr}
    for clause in parsed["clauses"]:
        if all(any(_pattern_matches(p, t) for t in token_set) for p in clause):
            return True, {}
    return False, {}


def field_tokens_for_ref(ref, fields):
    fields_l = set(str(f).lower() for f in (fields or ["title"]))
    all_fields = bool(fields_l & {"all", "all_fields", "full_text", "*",
                                  "title_and_abstract", "title+abstract",
                                  "everything"})
    tokens = []
    if not fields_l or "title" in fields_l or all_fields:
        tokens += ref.get("_title_tokens") or norm_title_tokens(ref.get("title"))
    if "abstract" in fields_l or all_fields:
        tokens += norm_title_tokens(ref.get("abstract"))
    if fields_l & {"keyword", "keywords", "mesh", "mesh_terms", "subject",
                   "subjects"} or all_fields:
        kw = _get_first(ref, ("keywords", "keyword", "mesh_terms", "subjects"),
                        [])
        if isinstance(kw, str):
            kw = [kw]
        for k in _as_list(kw):
            tokens += norm_title_tokens(k)
    return tokens


def query_year_ok(q, y):
    if y is None:
        return True
    if q.get("years"):
        return y in q["years"]
    lo, hi = q.get("year_from"), q.get("year_to")
    if lo is None and hi is None:
        return True
    if lo is not None and y < lo:
        return False
    if hi is not None and y > hi:
        return False
    return True


def _as_parsed(q):
    if "_parsed" not in q:
        q["_parsed"] = parse_expression(q.get("expression", ""))
    return q["_parsed"]


def _query_matches_ref(q, ref):
    parsed = _as_parsed(q)
    tokens = field_tokens_for_ref(ref, q.get("fields"))
    return expression_matches(parsed, tokens)


# --------------------------------------------------------------------------
# matching
# --------------------------------------------------------------------------
def _title_similarity(a_tokens, b_tokens):
    if not a_tokens or not b_tokens:
        return 0.0, 0.0
    sa, sb = set(a_tokens), set(b_tokens)
    j = len(sa & sb) / float(len(sa | sb))
    ba = set(zip(a_tokens, a_tokens[1:]))
    bb = set(zip(b_tokens, b_tokens[1:]))
    if ba or bb:
        union = ba | bb
        bj = len(ba & bb) / float(len(union)) if union else 0.0
    else:
        bj = 1.0 if a_tokens == b_tokens else 0.0
    return j, bj


def _pick_best_record(ref, candidates):
    scored = []
    for rec in candidates:
        j, bj = _title_similarity(ref["_title_tokens"],
                                  rec["_title_tokens"])
        scored.append((round(j, 4), round(bj, 4), rec))
    scored.sort(key=lambda x: (-x[0], -x[1], x[2]["_id"]))
    return scored


def match_reference(ref, index, fuzzy_title_threshold=FUZZY_TITLE_THRESHOLD):
    """Return (kind, matched_record, evidence). kind in strict|fuzzy|miss."""
    # 1) identifier keys present on the reference
    for id_field, prefix in (("_doi", "doi:"), ("_pmid", "pmid:")):
        if ref.get(id_field):
            key = prefix + ref[id_field]
            candidates = index["by_key"].get(key) or []
            if not candidates:
                continue
            compatible, conflict_candidates = [], []
            for rec in candidates:
                conf = _identifier_conflict(ref, rec)
                if conf:
                    conflict_candidates.append({"record_id": rec["_id"],
                                                "conflict": conf})
                else:
                    compatible.append(rec)
            if compatible:
                scored = _pick_best_record(ref, compatible)
                best = scored[0][2]
                ev = {
                    "rule": "identifier_exact_%s" % id_field.lstrip("_"),
                    "key": key,
                    "record_id": best["_id"],
                    "query_id": best["_query"],
                    "database": best["_db"],
                    "title_jaccard": scored[0][0],
                }
                distinct_titles = sorted({norm_title(c.get("title"))
                                          for c in compatible
                                          if norm_title(c.get("title"))})
                if len(distinct_titles) > 1:
                    ev["ambiguous_same_key_candidates"] = [
                        {"record_id": c["_id"], "title": c.get("title")}
                        for c in compatible[:5]]
                if conflict_candidates:
                    ev["conflicting_candidates_ignored"] = conflict_candidates
                return "strict", best, ev
            if conflict_candidates:
                # identifier matches but metadata conflict -> adjudication
                scored = _pick_best_record(ref, candidates)
                best = scored[0][2]
                return "fuzzy", best, {
                    "rule": "identifier_conflict_requires_adjudication",
                    "key": key,
                    "record_id": best["_id"],
                    "query_id": best["_query"],
                    "database": best["_db"],
                    "conflict_candidates": conflict_candidates,
                    "requires_human_adjudication": True,
                }
    # 2) exact title + author + year scan (covers missing identifier on one side)
    tay_candidates, tay_conflicts = [], []
    for rec in index["all"]:
        if not _same_title(ref, rec):
            continue
        if not _years_compatible(ref, rec):
            continue
        if not _authors_overlap(ref, rec):
            continue
        conf = _identifier_conflict(ref, rec)
        if conf:
            tay_conflicts.append({"record_id": rec["_id"], "conflict": conf})
            continue
        tay_candidates.append(rec)
    if tay_candidates:
        scored = _pick_best_record(ref, tay_candidates)
        best = scored[0][2]
        return "strict", best, {
            "rule": "title_author_year_exact",
            "key": "tay:%s|%s|%s" % (norm_title(ref.get("title")),
                                     first_author_surname(ref),
                                     ref.get("_year")),
            "record_id": best["_id"],
            "query_id": best["_query"],
            "database": best["_db"],
            "title_jaccard": scored[0][0],
            "year_available": ref.get("_year") is not None and
            best.get("_year") is not None,
            "identifier_missing_on_one_side": bool(
                (ref.get("_doi") and not best.get("_doi")) or
                (best.get("_doi") and not ref.get("_doi")) or
                (ref.get("_pmid") and not best.get("_pmid")) or
                (best.get("_pmid") and not ref.get("_pmid"))),
        }
    # 3) fuzzy title similarity (order-aware, deterministic best candidate)
    fuzzy_candidates, conflict_fuzzy = [], []
    for rec in index["all"]:
        conf = _identifier_conflict(ref, rec)
        if conf:
            if _years_compatible(ref, rec):
                j, bj = _title_similarity(ref["_title_tokens"],
                                          rec["_title_tokens"])
                if j >= fuzzy_title_threshold:
                    conflict_fuzzy.append({"record_id": rec["_id"],
                                           "jaccard": round(j, 4),
                                           "conflict": conf})
            continue
        if ref.get("_year") is not None and rec.get("_year") is not None and \
                ref["_year"] != rec["_year"]:
            continue
        j, bj = _title_similarity(ref["_title_tokens"], rec["_title_tokens"])
        if j < fuzzy_title_threshold:
            continue
        # order guard: reversed-word titles must not silently merge
        if len(ref["_title_tokens"]) >= 2 and len(rec["_title_tokens"]) >= 2 \
                and bj < FUZZY_ORDER_MIN:
            continue
        fuzzy_candidates.append((round(j, 4), round(bj, 4), rec))
    if fuzzy_candidates:
        fuzzy_candidates.sort(key=lambda x: (-x[0], -x[1], x[2]["_id"]))
        j, bj, best = fuzzy_candidates[0]
        ev = {
            "rule": "title_similarity",
            "jaccard": j,
            "order_bigram_jaccard": bj,
            "record_id": best["_id"],
            "query_id": best["_query"],
            "database": best["_db"],
            "requires_human_adjudication": True,
            "alternatives": [
                {"record_id": rec["_id"], "jaccard": j2,
                 "order_bigram_jaccard": b2}
                for j2, b2, rec in fuzzy_candidates[1:4]
            ],
        }
        return "fuzzy", best, ev
    if conflict_fuzzy:
        conflict_fuzzy.sort(key=lambda x: (-x["jaccard"], x["record_id"]))
        top = conflict_fuzzy[0]
        return "fuzzy", None, {
            "rule": "identifier_conflict_requires_adjudication",
            "jaccard": top["jaccard"],
            "conflict_candidates": conflict_fuzzy,
            "requires_human_adjudication": True,
        }
    return "miss", None, {"rule": "no_match", "key": make_key(ref)}


# --------------------------------------------------------------------------
# gap classification
# --------------------------------------------------------------------------
def _relevant_queries(ref, queries):
    dbk = ref.get("_source_key") or "unspecified"
    if dbk == "unspecified":
        return list(queries)
    rel = [q for q in queries if q["db_key"] == dbk]
    return rel


def _nearest_query(ref_tokens, relevant_queries):
    best, best_score = None, (-1, -1)
    rset = set(ref_tokens)
    for q in relevant_queries:
        parsed = _as_parsed(q)
        pats = parsed["positive_terms"]
        overlap = sum(1 for t in rset if any(_pattern_matches(p, t) for p in pats))
        j = overlap / float(len(rset | set(pats))) if (rset or pats) else 0.0
        key = (overlap, round(j, 4))
        if key > best_score or (key == best_score and best is not None and
                                q["query_id"] < best["query_id"]):
            best, best_score = q, key
    return best


def _uncovered_terms(ref_tokens, query):
    if query is None:
        return list(ref_tokens)
    pats = _as_parsed(query)["positive_terms"]
    return [t for t in ref_tokens if not any(_pattern_matches(p, t) for p in pats)]


def _year_window_evidence(queries):
    return [{"query_id": q["query_id"], "database": q["database"],
             "year_from": q.get("year_from"), "year_to": q.get("year_to"),
             "years": q.get("years")} for q in queries]


def classify_gap(ref, queries, all_dbs, retrieved_dbs, year_range, clusters,
                 identifier_conflicts=None, gap_subtype=None):
    """Deterministic classification; evidence cites query/db/field/window."""
    if ref.get("_unusable"):
        return "record_unusable", {
            "availability": ref.get("_availability"),
            "record_id": ref["_id"],
            "note": "unusable record (retracted / full text unavailable); "
                    "kept in reference set but excluded from hit eligibility",
        }
    src_key = ref.get("_source_key") or "unspecified"
    src_display = ref.get("_source")
    if src_key != "unspecified" and src_key not in all_dbs:
        return "source_not_indexed", {
            "reference_source": src_display,
            "queried_databases": sorted(all_dbs),
        }
    relevant = _relevant_queries(ref, queries)
    ref_year = ref.get("_year")
    if ref_year is not None and relevant:
        if not any(query_year_ok(q, ref_year) for q in relevant):
            return "time_window_truncation", {
                "reference_year": ref_year,
                "query_windows": _year_window_evidence(relevant),
                "queried_year_range": [
                    min([q["year_from"] for q in relevant
                         if q.get("year_from") is not None], default=None),
                    max([q["year_to"] for q in relevant
                         if q.get("year_to") is not None], default=None),
                ],
            }
    # identifier anomaly (taxonomy #4)
    ref_tokens = ref.get("_title_tokens") or []
    conflict_info = None
    if identifier_conflicts:
        for c in identifier_conflicts:
            if c.get("kept") == ref["_id"] or c.get("other") == ref["_id"]:
                conflict_info = c
                break
    if not ref.get("_doi") or conflict_info:
        ev = {"missing": "doi" if not ref.get("_doi") else None,
              "title_key": make_key(ref)}
        if ref.get("_pmid"):
            ev["pmid"] = ref["_pmid"]
        if conflict_info:
            ev["identifier_conflict"] = conflict_info
        if ref.get("_merged_metadata_conflicts"):
            ev["merged_metadata_conflicts"] = ref["_merged_metadata_conflicts"]
        return "identifier_anomaly", ev

    # evaluate actual per-query matches on the reference's own database
    title_only_matched = []
    matched_any_field = []
    for q in relevant:
        ok, detail = _query_matches_ref(q, ref)
        if not ok:
            continue
        if not query_year_ok(q, ref_year):
            continue
        fields = set(q.get("fields") or ["title"])
        extended = bool(fields & {"abstract", "all", "all_fields", "full_text",
                                  "keyword", "keywords", "*"})
        if extended:
            matched_any_field.append((q, detail))
        else:
            title_only_matched.append((q, detail))
    if title_only_matched:
        return "source_or_log_incompleteness", {
            "note": "query design (title fields, year window, source) should "
                    "have matched this record; retrieval set is incomplete or "
                    "the query/log is missing",
            "queries_expected_to_match": [q["query_id"] for q, _ in title_only_matched],
            "query_evidence": [
                {"query_id": q["query_id"], "database": q["database"],
                 "expression": q["expression"], "fields": q["fields"],
                 "year_from": q.get("year_from"), "year_to": q.get("year_to")}
                for q, _ in title_only_matched],
            "reference_source": src_display,
            "reference_year": ref_year,
        }
    # field limitation (#5): title covered by query union, evidence only in abstract
    union_pats = []
    for q in relevant:
        union_pats.extend(_as_parsed(q)["positive_terms"])
    uncovered_union = [t for t in ref_tokens
                       if not any(_pattern_matches(p, t) for p in union_pats)]
    nearest = _nearest_query(ref_tokens, relevant)
    uncovered_nearest = _uncovered_terms(ref_tokens, nearest)
    abstract_tokens = norm_title_tokens(ref.get("abstract"))
    abstract_overlap = sorted(
        {t for t in abstract_tokens
         if any(_pattern_matches(p, t) for p in union_pats)})
    title_covered_by_union = len(uncovered_union) == 0
    abstract_covers_missing = [t for t in uncovered_nearest
                               if t in set(abstract_tokens)]
    if abstract_tokens and abstract_overlap and \
            (title_covered_by_union or abstract_covers_missing):
        searched_fields = sorted({f for q in relevant for f in q["fields"]})
        return "field_limitation", {
            "searched_fields": searched_fields,
            "term_only_in": "abstract",
            "abstract_query_term_overlap": abstract_overlap,
            "uncovered_title_terms_for_nearest_query": uncovered_nearest,
            "nearest_query": nearest["query_id"] if nearest else None,
            "candidate_query_fields": nearest["fields"] if nearest else None,
            "abstract_contains_missing_terms": abstract_covers_missing,
        }
    # term / boolean / proximity constraint miss (#6)
    if uncovered_nearest or not relevant or (nearest and not any(
            _query_matches_ref(q, ref)[0] for q in relevant)):
        ev = {
            "uncovered_title_terms": uncovered_nearest,
            "nearest_query": nearest["query_id"] if nearest else None,
            "nearest_query_expression": nearest["expression"] if nearest else None,
            "searched_fields": sorted({f for q in relevant for f in q["fields"]})
            if relevant else [],
            "reference_source": src_display,
            "reference_year": ref_year,
        }
        # explanatory constraints from the nearest query
        if nearest:
            parsed = _as_parsed(nearest)
            neg_hits = sorted({p for p in parsed["negative_terms"]
                               for t in ref_tokens
                               if _pattern_matches(p, t)})
            if neg_hits:
                ev["excluded_by_negation"] = True
                ev["negated_terms_present"] = neg_hits
            for pr in parsed["proximity"]:
                if _proximity_ok(ref_tokens, pr["phrase"], pr["distance"]):
                    continue
                ev["proximity_constraint"] = pr
                ev["proximity_failed"] = True
            if len(parsed["clauses"]) > 1 and not neg_hits and not ev.get("proximity_failed"):
                ev["boolean_clause_structure"] = parsed["clauses"]
            if not uncovered_nearest and not neg_hits and not ev.get("proximity_failed"):
                ev["note"] = ("all title terms appear across queries but no "
                              "single query/constraint matches this record")
        return "term_variant_miss", ev
    # matched with extended fields (abstract) but still absent from retrieval
    if matched_any_field:
        return "source_or_log_incompleteness", {
            "note": "query design with extended fields should have matched but "
                    "record is absent from the retrieval set",
            "queries_expected_to_match": [q["query_id"] for q, _ in matched_any_field],
            "reference_source": src_display,
            "reference_year": ref_year,
        }
    # all design constraints appear satisfied -> source/log incompleteness (#7)
    candidate_qs = [q["query_id"] for q in relevant] or \
        [q["query_id"] for q in queries]
    return "source_or_log_incompleteness", {
        "note": "query design should have matched this record; retrieval set "
                "is incomplete or the query was not logged",
        "queries_expected_to_match": candidate_qs,
        "reference_source": src_display,
        "reference_year": ref_year,
    }


# --------------------------------------------------------------------------
# supplementary search simulation (offline, verified against new queries)
# --------------------------------------------------------------------------
def _year_bounds_for_targets(existing_queries, target_years):
    lo_vals = [q.get("year_from") for q in existing_queries
               if q.get("year_from") is not None]
    hi_vals = [q.get("year_to") for q in existing_queries
               if q.get("year_to") is not None]
    open_lo = any(q.get("year_from") is None and not q.get("years")
                  for q in existing_queries)
    open_hi = any(q.get("year_to") is None and not q.get("years")
                  for q in existing_queries)
    years = [y for y in target_years if y is not None]
    lo = None if (open_lo or (not lo_vals and not years)) else \
        min(lo_vals + years)
    hi = None if (open_hi or (not hi_vals and not years)) else \
        max(hi_vals + years)
    return lo, hi


def _clause_text(tokens):
    toks = []
    for t in tokens:
        if t and t not in toks:
            toks.append(t)
    return "(" + " AND ".join(toks) + ")" if toks else ""


def _verify_new_query(ref, query):
    """Verify a target reference is actually matched by a new query."""
    parsed = parse_expression(query.get("expression", ""))
    tokens = field_tokens_for_ref(ref, query.get("fields"))
    ok, detail = expression_matches(parsed, tokens)
    reasons = []
    if not ok:
        if detail.get("excluded_by_negation"):
            reasons.append("excluded_by_negation")
        elif detail.get("proximity_failed"):
            reasons.append("proximity_failed")
        else:
            missing = [p for p in parsed["positive_terms"]
                       if not any(_pattern_matches(p, t) for t in tokens)]
            if missing:
                reasons.append("uncovered_terms:" + ",".join(missing[:8]))
            else:
                reasons.append("query_expression_not_satisfied")
    dbq = norm_db(query.get("database"))
    if dbq not in ("all_queried", "any", "unspecified") and \
            ref.get("_source_key") not in (dbq, "unspecified"):
        reasons.append("database_not_matching")
    if not query_year_ok({
            "year_from": to_year(query.get("year_from")),
            "year_to": to_year(query.get("year_to")),
            "years": query.get("years"),
    }, ref.get("_year")):
        reasons.append("year_outside_new_window")
    return (len(reasons) == 0), reasons


def _combine_query_clauses(queries):
    clauses = []
    for q in queries:
        parsed = _as_parsed(q)
        for cl in parsed["clauses"]:
            if cl not in clauses:
                clauses.append(cl)
    return clauses


def _fields_union(queries, default=("title",)):
    fields = []
    for q in queries:
        for f in q.get("fields") or ["title"]:
            if f not in fields:
                fields.append(f)
    return fields or list(default)


def simulate_supplementary(gap_items, refs_by_id, queries, retrieved_dbs,
                           year_range, clusters, unusable_ids):
    missed = {g["reference_id"]: g for g in gap_items}
    unusable_ids = set(unusable_ids)
    retrieved_now = set()
    rounds = []
    class_order = [
        "term_variant_miss", "field_limitation", "time_window_truncation",
        "source_not_indexed", "source_or_log_incompleteness",
        "identifier_anomaly",
    ]

    def add_round(cls, db_label, expression, fields, lo, hi, affected,
                  new_query_extra=None, action_note=None):
        round_no = len(rounds) + 1
        qid = "sup-%d-%s" % (round_no, cls)
        new_query = {
            "query_id": qid,
            "database": db_label,
            "expression": expression,
            "fields": fields,
            "year_from": lo,
            "year_to": hi,
        }
        if new_query_extra:
            new_query.update(new_query_extra)
        verified, excluded = [], []
        if cls == "identifier_anomaly":
            excluded = [{"reference_id": rid, "reasons": ["metadata_repair_only"]}
                        for rid in affected]
        else:
            for rid in affected:
                ref = refs_by_id.get(rid)
                if ref is None:
                    excluded.append({"reference_id": rid,
                                     "reasons": ["reference_missing"]})
                    continue
                ok, reasons = _verify_new_query(ref, new_query)
                if ok:
                    verified.append(rid)
                    retrieved_now.add(rid)
                else:
                    excluded.append({"reference_id": rid, "reasons": reasons})
        rounds.append({
            "round": round_no,
            "trigger_gap_class": cls,
            "affected_misses": sorted(affected),
            "new_query": new_query,
            "newly_retrieved": sorted(verified),
            "marginal_gain": len(verified),
            "cumulative_missed_remaining": sorted(set(missed) - retrieved_now),
            "verified_new_hits": sorted(verified),
            "excluded_targets": excluded,
            "requires_live_confirmation": True,
            "note": action_note or (
                "offline simulation: every newly_retrieved id was verified "
                "against the new query's own expression/fields/year window "
                "using the case reference metadata; live re-run required"),
        })

    # ---- term_variant_miss
    targets = sorted(rid for rid, g in missed.items()
                     if g["reason"] == "term_variant_miss"
                     and rid not in unusable_ids)
    groups = {}
    for rid in targets:
        ref = refs_by_id.get(rid)
        if ref is None:
            continue
        groups.setdefault(ref.get("_source_key") or "unspecified", []).append(rid)
    for dbk in sorted(groups):
        group = groups[dbk]
        ref0 = refs_by_id[group[0]]
        db_label = ref0.get("_source") or ("all_queried" if dbk == "unspecified" else dbk)
        rel = [q for q in queries if q["db_key"] == dbk]
        if not rel and dbk == "unspecified":
            rel = list(queries)
        clauses = []
        for rid in group:
            ref = refs_by_id[rid]
            g = missed[rid]
            ev = g.get("evidence") or {}
            nearest = None
            nq_id = ev.get("nearest_query")
            if nq_id:
                for q in rel:
                    if q["query_id"] == nq_id:
                        nearest = q
                        break
            if nearest is None:
                nearest = _nearest_query(ref.get("_title_tokens") or [], rel)
            rtoks = ref.get("_title_tokens") or []
            # targeted supplementary query: search the missing/metadata title
            # terms actually belonging to this reference (verified below on
            # the new query's own expression, never assumed).
            clause_tokens = list(rtoks)
            if clause_tokens and clause_tokens not in clauses:
                clauses.append(clause_tokens)
        expression = " OR ".join(_clause_text(c) for c in clauses if c)
        fields = _fields_union(rel, default=("title",))
        target_years = [refs_by_id[r].get("_year") for r in group]
        lo, hi = _year_bounds_for_targets(rel, target_years)
        add_round("term_variant_miss", db_label, expression, fields, lo, hi,
                  group)

    # ---- field_limitation
    targets = sorted(rid for rid, g in missed.items()
                     if g["reason"] == "field_limitation"
                     and rid not in unusable_ids)
    groups = {}
    for rid in targets:
        ref = refs_by_id.get(rid)
        if ref is None:
            continue
        groups.setdefault(ref.get("_source_key") or "unspecified", []).append(rid)
    for dbk in sorted(groups):
        group = groups[dbk]
        ref0 = refs_by_id[group[0]]
        db_label = ref0.get("_source") or ("all_queried" if dbk == "unspecified" else dbk)
        rel = [q for q in queries if q["db_key"] == dbk]
        if not rel and dbk == "unspecified":
            rel = list(queries)
        clauses = _combine_query_clauses(rel)
        if not clauses:
            clauses = [refs_by_id[r].get("_title_tokens") or [] for r in group]
        expression = " OR ".join(_clause_text(c) for c in clauses if c)
        fields = _fields_union(rel, default=("title",))
        if "abstract" not in fields:
            fields.append("abstract")
        target_years = [refs_by_id[r].get("_year") for r in group]
        lo, hi = _year_bounds_for_targets(rel, target_years)
        add_round("field_limitation", db_label, expression, fields, lo, hi,
                  group,
                  action_note="offline simulation widens searched fields to "
                              "include abstract; each new hit verified on "
                              "title+abstract tokens")

    # ---- time_window_truncation
    targets = sorted(rid for rid, g in missed.items()
                     if g["reason"] == "time_window_truncation"
                     and rid not in unusable_ids)
    groups = {}
    for rid in targets:
        ref = refs_by_id.get(rid)
        if ref is None:
            continue
        groups.setdefault(ref.get("_source_key") or "unspecified", []).append(rid)
    for dbk in sorted(groups):
        group = groups[dbk]
        ref0 = refs_by_id[group[0]]
        db_label = ref0.get("_source") or ("all_queried" if dbk == "unspecified" else dbk)
        rel = [q for q in queries if q["db_key"] == dbk]
        if not rel and dbk == "unspecified":
            rel = list(queries)
        clauses = []
        for rid in group:
            ct = list(refs_by_id[rid].get("_title_tokens") or [])
            if ct and ct not in clauses:
                clauses.append(ct)
        if not clauses:
            clauses = _combine_query_clauses(rel)
        expression = " OR ".join(_clause_text(c) for c in clauses if c)
        fields = _fields_union(rel, default=("title",))
        target_years = [refs_by_id[r].get("_year") for r in group]
        lo, hi = _year_bounds_for_targets(rel, target_years)
        extra = {}
        if any(q.get("years") for q in rel) and all(y is not None for y in target_years):
            # keep an explicit year list only when every target year is known
            all_years = sorted({y for y in target_years if y is not None} |
                               {y for q in rel for y in (q.get("years") or [])})
            if all_years:
                extra["years"] = all_years
        add_round("time_window_truncation", db_label, expression, fields,
                  lo, hi, group, new_query_extra=extra,
                  action_note="widen the year window to include the missed "
                              "reference years; each new hit verified on the "
                              "targeted query expression and widened window")

    # ---- source_not_indexed
    targets = sorted(rid for rid, g in missed.items()
                     if g["reason"] == "source_not_indexed"
                     and rid not in unusable_ids)
    groups = {}
    for rid in targets:
        ref = refs_by_id.get(rid)
        if ref is None:
            continue
        groups.setdefault(ref.get("_source_key") or "unspecified", []).append(rid)
    for dbk in sorted(groups):
        group = groups[dbk]
        ref0 = refs_by_id[group[0]]
        db_label = ref0.get("_source") or dbk
        clauses = []
        for rid in group:
            ct = list(refs_by_id[rid].get("_title_tokens") or [])
            if ct and ct not in clauses:
                clauses.append(ct)
        if not clauses:
            clauses = _combine_query_clauses(queries)
        expression = " OR ".join(_clause_text(c) for c in clauses if c)
        fields = _fields_union(queries, default=("title",))
        lo_vals = [q.get("year_from") for q in queries
                   if q.get("year_from") is not None]
        hi_vals = [q.get("year_to") for q in queries
                   if q.get("year_to") is not None]
        open_lo = any(q.get("year_from") is None and not q.get("years")
                      for q in queries)
        open_hi = any(q.get("year_to") is None and not q.get("years")
                      for q in queries)
        lo = None if (open_lo or not lo_vals) else min(lo_vals)
        hi = None if (open_hi or not hi_vals) else max(hi_vals)
        extra = {}
        if any(q.get("years") for q in queries):
            ys = sorted({y for q in queries for y in (q.get("years") or [])})
            if ys:
                extra["years"] = ys
        add_round("source_not_indexed", db_label, expression, fields, lo, hi,
                  group, new_query_extra=extra,
                  action_note="replay existing query constraints on the "
                              "missing source; year/field limits preserved")

    # ---- source_or_log_incompleteness
    targets = sorted(rid for rid, g in missed.items()
                     if g["reason"] == "source_or_log_incompleteness"
                     and rid not in unusable_ids)
    groups = {}
    for rid in targets:
        ref = refs_by_id.get(rid)
        if ref is None:
            continue
        groups.setdefault(ref.get("_source_key") or "unspecified", []).append(rid)
    for dbk in sorted(groups):
        group = groups[dbk]
        ref0 = refs_by_id[group[0]]
        db_label = ref0.get("_source") or ("all_queried" if dbk == "unspecified" else dbk)
        rel = [q for q in queries if q["db_key"] == dbk]
        if not rel and dbk == "unspecified":
            rel = list(queries)
        clauses = _combine_query_clauses(rel)
        if not clauses:
            clauses = [refs_by_id[r].get("_title_tokens") or [] for r in group]
        expression = " OR ".join(_clause_text(c) for c in clauses if c)
        fields = _fields_union(rel, default=("title",))
        target_years = [refs_by_id[r].get("_year") for r in group]
        lo, hi = _year_bounds_for_targets(rel, target_years)
        add_round("source_or_log_incompleteness", db_label, expression, fields,
                  lo, hi, group,
                  action_note="replay expected queries / repair query log; "
                              "gain is an offline upper bound")

    # ---- identifier_anomaly (single zero-gain metadata action; never repeated)
    targets = sorted(rid for rid, g in missed.items()
                     if g["reason"] == "identifier_anomaly"
                     and rid not in unusable_ids)
    if targets:
        add_round(
            "identifier_anomaly", "metadata_repair",
            "repair missing/conflicting identifiers, then re-match",
            ["metadata"], None, None, targets,
            action_note="identifier repair alone creates no retrieved record; "
                        "marginal gain is honestly 0 and this action is not "
                        "repeated in later rounds")

    residual_all = sorted(set(missed) - retrieved_now)
    residual_actionable = [rid for rid in residual_all
                           if rid not in unusable_ids]
    residual_unusable = [rid for rid in residual_all if rid in unusable_ids]
    if not residual_actionable:
        stop_reason = (
            "no actionable gap class with positive marginal gain remains"
            + ("; unusable records excluded from search remediation"
               if residual_unusable else ""))
    else:
        rem_classes = sorted({missed[rid]["reason"] for rid in residual_actionable})
        stop_reason = (
            "remaining actionable misses have no positive offline-only "
            "remedy (%s)%s" % (
                ",".join(rem_classes),
                "; unusable records excluded from search remediation"
                if residual_unusable else ""))
    return {
        "rounds": rounds,
        "total_marginal_gain": len(retrieved_now),
        "newly_retrieved_ids": sorted(retrieved_now),
        "residual_missed": residual_all,
        "residual_actionable": residual_actionable,
        "residual_unusable": residual_unusable,
        "stop_reason": stop_reason,
    }


# --------------------------------------------------------------------------
# coverage matrix
# --------------------------------------------------------------------------
def assign_cluster(rec, clusters):
    toks = set(rec.get("_title_tokens") or norm_title_tokens(rec.get("title")))
    best, best_n = None, 0
    for name in sorted(clusters):
        hit = len(toks & set(clusters[name]))
        if hit > best_n:
            best, best_n = name, hit
    return best or "unclassified"


def year_bucket(year, width=5):
    y = to_year(year)
    if y is None:
        return "unknown"
    start = (y // width) * width
    return "%d-%d" % (start, start + width - 1)


def build_matrix(refs, per_ref_status, clusters):
    dbs = sorted({str(r.get("_source") or r.get("database") or "unspecified")
                  for r in refs})
    buckets = sorted({year_bucket(r.get("_year")) for r in refs})
    cnames = sorted(clusters) or ["all"]
    expected = Counter()
    hit = Counter()
    for r in refs:
        db = str(r.get("_source") or r.get("database") or "unspecified")
        b = year_bucket(r.get("_year"))
        c = assign_cluster(r, clusters)
        expected[(db, b, c)] += 1
        if per_ref_status.get(r["_id"], {}).get("status") == "strict_hit":
            hit[(db, b, c)] += 1
    cells, empties = [], []
    for (db, b, c), exp in sorted(expected.items()):
        h = hit[(db, b, c)]
        cell = {"database": db, "year_bucket": b, "topic_cluster": c,
                "expected": exp, "strict_hits": h,
                "coverage": round(h / float(exp), 4) if exp else None}
        cells.append(cell)
        if exp > 0 and h == 0:
            empties.append(cell)
    return {"axes": {"databases": dbs, "year_buckets": buckets,
                     "topic_clusters": cnames},
            "cells": cells,
            "empty_cells_expected_nonzero": empties,
            "definition": "empty cell = reference items exist in this db x "
                          "window x cluster but none were strictly retrieved"}


# --------------------------------------------------------------------------
# rendering
# --------------------------------------------------------------------------
def render_previews(out_dir, matrix, coverage):
    png = os.path.join(out_dir, "coverage_matrix.png")
    pdf = os.path.join(out_dir, "coverage_report.pdf")
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        from matplotlib.backends.backend_pdf import PdfPages
        dbs = list(matrix["axes"]["databases"])
        cls = list(matrix["axes"]["topic_clusters"])
        empty_matrix = (not dbs or not cls or not matrix["cells"])
        if empty_matrix:
            dbs = dbs or ["(no references)"]
            cls = cls or ["(no clusters)"]
        grid = [[None for _ in cls] for _ in dbs]
        if not empty_matrix:
            for cell in matrix["cells"]:
                if cell["database"] in dbs and cell["topic_cluster"] in cls:
                    i = dbs.index(cell["database"])
                    j = cls.index(cell["topic_cluster"])
                    grid[i][j] = cell["coverage"]
        fig, ax = plt.subplots(
            figsize=(max(4, 2.2 * len(cls)), max(2.5, 1.2 * len(dbs))))
        if empty_matrix:
            ax.axis("off")
            ax.text(0.5, 0.5, "No reference items available for coverage matrix",
                    ha="center", va="center", fontsize=10)
        else:
            data = [[(-1 if v is None else v) for v in row] for row in grid]
            im = ax.imshow(data, vmin=-1, vmax=1, cmap="RdYlGn")
            ax.set_xticks(range(len(cls)))
            ax.set_xticklabels(cls, rotation=30, ha="right", fontsize=8)
            ax.set_yticks(range(len(dbs)))
            ax.set_yticklabels(dbs, fontsize=8)
            for i in range(len(dbs)):
                for j in range(len(cls)):
                    v = grid[i][j]
                    ax.text(j, i, "n/a" if v is None else "%.2f" % v,
                            ha="center", va="center", fontsize=8)
            ax.set_title("Strict coverage by database x topic cluster\n"
                         "(grey cells: no expected reference items)", fontsize=9)
            fig.colorbar(im, ax=ax, shrink=0.8)
        fig.tight_layout()
        fig.savefig(png, dpi=150)
        with PdfPages(pdf) as pp:
            pp.savefig(fig)
            fig2, ax2 = plt.subplots(figsize=(8.27, 11.69))
            ax2.axis("off")
            cr = coverage.get("coverage_rate")
            lines = ["Retrieval coverage report",
                     "coverage (strict) = %s" % (
                         "null" if cr is None else "%.4f" % cr),
                     "denominator = %d, strict hits = %d, fuzzy (adjudicate) = %d, "
                     "unusable = %d" % (
                         coverage.get("denominator", 0),
                         coverage.get("strict_hits", 0) or 0,
                         coverage.get("fuzzy_hits", 0) or 0,
                         coverage.get("unusable_count", 0)),
                     "", "Gap taxonomy:"]
            for k, v in sorted(
                    (coverage.get("gap_taxonomy_counts") or {}).items()):
                lines.append("  %-28s %d" % (k, v))
            ax2.text(0.02, 0.98, "\n".join(lines), va="top",
                     family="monospace", fontsize=9)
            pp.savefig(fig2)
            plt.close(fig2)
        plt.close(fig)
        return png, pdf
    except Exception as exc:  # pragma: no cover
        return None, {"render_error": "%s: %s" % (type(exc).__name__, exc)}


# --------------------------------------------------------------------------
# output contract satisfaction
# --------------------------------------------------------------------------
def _normalise_contract_key(key):
    return re.sub(r"[^a-z0-9]+", "_", str(key).lower()).strip("_")


def _contract_type_hint(desc):
    if isinstance(desc, dict):
        t = str(desc.get("type") or "").lower()
        if t in ("array", "list"):
            return "list"
        if t in ("number", "numeric", "integer", "float"):
            return "number"
        if t in ("string", "text"):
            return "string"
        desc = desc.get("description") or ""
    text = str(desc).strip().lower()
    if re.match(r"^(list|array)\b|^\[", text) or "list of" in text or \
            "array of" in text or re.match(r"^(列表|数组)", text):
        return "list"
    if re.match(r"^(number|numeric|float|integer|int|ratio)\b|^(数值|数字)", text) and \
            not re.search(r"\b(list|array|string)\b", text):
        return "number"
    if re.match(r"^(string|text|str)\b|^(字符串|文本)", text) and \
            not re.search(r"\b(list|array|number|object)\b", text):
        return "string"
    return None


def _adapt_contract_value(key, target, val, hint):
    """Shape the canonical section to the declared field type.

    The canonical section keeps full detail; the contract alias gets a
    type-appropriate view (e.g. a list of ids or a bare numeric rate) so a
    declared field type is never violated by a placeholder or a dict.
    """
    k = _normalise_contract_key(key)
    if hint == "list":
        if isinstance(val, list):
            if "id" in k and val and isinstance(val[0], dict) and \
                    "reference_id" in val[0]:
                return [v["reference_id"] for v in val]
            return val
        if isinstance(val, dict):
            if target == "coverage":
                per = val.get("per_reference") or []
                if "id" in k:
                    return [x.get("reference_id") for x in per]
                return per
            if target == "reference_set":
                items = val.get("items") or []
                if "id" in k:
                    return [x.get("id") for x in items]
                return items
            if target == "gaps":
                items = val.get("items") or []
                if "id" in k:
                    return [x.get("reference_id") for x in items]
                return items
            if target == "supplementary_search":
                if "query" in k:
                    return [r.get("new_query") for r in val.get("rounds") or []]
                return val.get("rounds") or []
            if target == "retrieved":
                recs = val.get("records") or []
                if "id" in k:
                    return [r.get("id") for r in recs]
                return recs
            if target == "evidence":
                if "quer" in k or "log" in k:
                    return val.get("queries") or []
                return val.get("queries") or []
            if target == "reference_graph":
                if "edge" in k:
                    return val.get("edge_list") or []
                return [{"source": s, "target": t}
                        for s, tgts in (val.get("adjacency") or {}).items()
                        for t in tgts]
            if target == "status":
                out = []
                out.extend("completed:" + x for x in val.get("completed") or [])
                out.extend("not_completed:" + x
                           for x in val.get("not_completed") or [])
                out.extend("error:" + x for x in val.get("errors") or [])
                return out
        return val
    if hint == "number":
        if isinstance(val, dict):
            if target == "coverage":
                return val.get("coverage_rate")
            if target == "gaps":
                return len(val.get("items") or [])
            if target == "reference_set":
                return val.get("frozen_count")
            if target == "retrieved":
                return val.get("count")
            if target == "supplementary_search":
                return val.get("total_marginal_gain")
        return val
    if hint == "string":
        if isinstance(val, dict):
            if target == "status":
                if val.get("errors"):
                    return "errors: " + " | ".join(
                        str(e) for e in val["errors"])
                return "completed: " + ", ".join(val.get("completed") or [])
            if target == "coverage":
                return str(val.get("coverage_rate"))
            if target == "gaps":
                return ", ".join("%s:%s" % (g.get("reference_id"),
                                            g.get("reason"))
                                 for g in val.get("items") or [])
            return json.dumps(val, ensure_ascii=False, sort_keys=True)
        return val
    return val


def satisfy_contract(result, contract):
    missing, mapped = [], {}
    if isinstance(contract, dict):
        keys = list(contract.keys())
    elif isinstance(contract, list):
        keys = [str(k) for k in contract]
    else:
        keys = []
    for key in keys:
        if key in result:
            mapped[key] = "already_present"
            continue
        target = None
        lk = _normalise_contract_key(key)
        if lk in CONTRACT_ALIASES:
            target = CONTRACT_ALIASES[lk]
        else:
            for alias, sect in CONTRACT_ALIASES.items():
                if alias and (alias in lk or lk in alias):
                    target = sect
                    break
        desc = contract.get(key) if isinstance(contract, dict) else None
        hint = _contract_type_hint(desc)
        if target == "reference_graph":
            val = result.get("evidence", {}).get("reference_graph", {})
            result[key] = _adapt_contract_value(key, target, val, hint)
            mapped[key] = "evidence.reference_graph"
            missing.append(key)
            continue
        if target == "per_reference_view":
            val = result.get("coverage", {}).get("per_reference", [])
            result[key] = _adapt_contract_value(key, target, val, hint)
            mapped[key] = "coverage.per_reference"
            missing.append(key)
            continue
        if target and target in result:
            result[key] = _adapt_contract_value(
                key, target, result[target], hint)
            mapped[key] = target
        else:
            # no alias: use description keywords if possible, else a
            # type-correct placeholder carrying the declaration
            if hint == "list":
                result[key] = []
            elif hint == "number":
                result[key] = 0
            elif hint == "string":
                result[key] = ""
            else:
                result[key] = {
                    "declared_in_output_contract": desc,
                    "note": "no canonical alias matched; see top-level "
                            "canonical sections for the complete result",
                    "canonical_sections": [
                        "case_id", "status", "reference_set", "retrieved",
                        "coverage", "gaps", "supplementary_search",
                        "coverage_matrix", "closed_loop_review", "evidence",
                        "uncertainty"],
                }
            mapped[key] = "placeholder"
        missing.append(key)
    return {"declared_keys": keys, "added_keys": missing,
            "mapping": mapped,
            "unmapped_keys": [k for k, v in mapped.items()
                              if v == "placeholder"]}


# --------------------------------------------------------------------------
# case_id
# --------------------------------------------------------------------------
def resolve_case_id(raw, scopes, case_path):
    for name in ("case_id", "caseId", "caseID", "example_id", "task_id"):
        for sc in scopes:
            if isinstance(sc, dict) and sc.get(name) not in (None, ""):
                return str(sc[name])
    for sc in scopes:
        if isinstance(sc, dict) and sc.get("id") not in (None, ""):
            return str(sc["id"])
    return os.path.splitext(os.path.basename(case_path))[0]


# --------------------------------------------------------------------------
# main
# --------------------------------------------------------------------------
def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--case", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--now", default=None)
    args = ap.parse_args(argv)

    os.makedirs(args.out, exist_ok=True)
    try:
        raw, scopes = _load_case(args.case)
    except Exception as exc:
        result = {
            "case_id": os.path.splitext(os.path.basename(args.case))[0],
            "skill": {"name": "search-coverage-gap-matrix",
                      "version": SKILL_VERSION},
            "status": {"completed": [], "not_completed": ["input_loaded"],
                       "errors": ["cannot load case file: %s: %s" % (
                           type(exc).__name__, exc)]},
            "uncertainty": ["case input could not be read; no measurement"],
        }
        with open(os.path.join(args.out, "result.json"), "w",
                  encoding="utf-8") as fh:
            json.dump(result, fh, ensure_ascii=False, indent=2,
                      sort_keys=True)
        print("ERROR: cannot load case file: %s" % exc, file=sys.stderr)
        return 2

    refs, duplicates, unusable, conflicts, ref_key, refs_present = \
        build_reference_set(scopes)
    retrieved, ret_key, retrieved_present = build_retrieval_set(scopes)
    queries, query_key = build_queries(scopes)
    graph = build_graph(scopes)
    clusters = build_clusters(scopes, queries)
    contract = _pick(scopes, "output_contract", default={})

    all_dbs = {q["db_key"] for q in queries} | {r["_db_key"] for r in retrieved}
    all_dbs.discard("unspecified")
    retrieved_dbs = {r["_db_key"] for r in retrieved} - {"unspecified"}
    year_range = (
        min([q["year_from"] for q in queries
             if q.get("year_from") is not None], default=None),
        max([q["year_to"] for q in queries
             if q.get("year_to") is not None], default=None),
    )

    errors, not_completed = [], []
    if not refs_present:
        errors.append("reference_set field not found in any accepted scope "
                      "(keys tried: %s)" % ", ".join(REFERENCE_KEYS))
        not_completed.append("reference_set_missing")
    elif not refs:
        errors.append("reference_set is explicitly empty")
        not_completed.append("reference_set_empty")
    if refs and not retrieved_present:
        errors.append("retrieval/retrieved field not found in any accepted "
                      "scope (keys tried: %s); coverage cannot be computed "
                      "from a missing retrieval set" % ", ".join(RETRIEVAL_KEYS))
        not_completed.append("retrieval_set_missing")
    retrieval_missing = refs_present and not retrieved_present

    # ---- matching and gap classification
    index = {"by_key": {}, "all": retrieved}
    for rec in retrieved:
        for key in _retrieval_keys(rec):
            index["by_key"].setdefault(key, []).append(rec)

    per_ref, gap_items = {}, []
    if refs and not retrieval_missing:
        for ref in refs:
            ref["_title_tokens"] = norm_title_tokens(ref.get("title"))
            kind, rec, ev = match_reference(ref, index)
            if kind == "strict":
                status = "strict_hit"
            elif kind == "fuzzy":
                status = "fuzzy_hit_needs_adjudication"
            else:
                status = "missed"
            if ref.get("_unusable"):
                # unusable records stay in the reference set but never count
                # in the coverage numerator; still record retrieval evidence
                status = "record_unusable"
            entry = {
                "reference_id": ref["_id"],
                "title": ref.get("title"),
                "year": ref.get("_year"),
                "reference_source": ref.get("_source"),
                "doi": ref.get("_doi") or None,
                "pmid": ref.get("_pmid") or None,
                "availability": ref.get("_availability"),
                "status": status,
                "eligible": not bool(ref.get("_unusable")),
                "cluster": assign_cluster(ref, clusters),
                "year_bucket": year_bucket(ref.get("_year")),
                "match": ev,
            }
            if kind != "miss":
                entry["retrieval_match_kind"] = kind
            per_ref[ref["_id"]] = entry
            if status in ("missed", "record_unusable"):
                if status == "record_unusable":
                    reason = "record_unusable"
                    rev = {
                        "availability": ref.get("_availability"),
                        "retrieved_but_ineligible": kind != "miss",
                        "record_id": rec["_id"] if rec else None,
                        "match_kind": kind,
                        "note": "unusable record (retracted / full text "
                                "unavailable) kept in reference set but "
                                "excluded from hit eligibility",
                    }
                else:
                    reason, rev = classify_gap(
                        ref, queries, all_dbs, retrieved_dbs, year_range,
                        clusters, identifier_conflicts=conflicts)
                entry["gap_reason"] = reason
                entry["gap_evidence"] = rev
                gap_items.append({"reference_id": ref["_id"],
                                  "reason": reason, "evidence": rev})
    elif refs and retrieval_missing:
        for ref in refs:
            per_ref[ref["_id"]] = {
                "reference_id": ref["_id"],
                "title": ref.get("title"),
                "year": ref.get("_year"),
                "reference_source": ref.get("_source"),
                "doi": ref.get("_doi") or None,
                "pmid": ref.get("_pmid") or None,
                "availability": ref.get("_availability"),
                "status": "not_evaluated_retrieval_set_missing",
                "eligible": not bool(ref.get("_unusable")),
                "cluster": assign_cluster(ref, clusters),
                "year_bucket": year_bucket(ref.get("_year")),
                "match": {"rule": "not_evaluated"},
            }

    strict = sum(1 for v in per_ref.values() if v["status"] == "strict_hit")
    fuzzy = sum(1 for v in per_ref.values()
                if v["status"] == "fuzzy_hit_needs_adjudication")
    missed_n = sum(1 for v in per_ref.values() if v["status"] == "missed")
    unusable_n = sum(1 for v in per_ref.values()
                     if v["status"] == "record_unusable")
    denom = len(refs)
    usable = [r for r in refs if not r.get("_unusable")]
    usable_n = len(usable)
    strict_usable = strict  # strict hits are only assigned to usable refs
    computable = bool(denom and not retrieval_missing)

    coverage = {
        "computable": computable,
        "denominator": denom,
        "eligible_denominator": usable_n,
        "strict_hits": strict if computable else None,
        "fuzzy_hits": fuzzy if computable else None,
        "missed_count": missed_n if computable else None,
        "unusable_count": unusable_n,
        "coverage_rate": (round(strict / float(denom), 4)
                          if computable and denom else None),
        "coverage_rate_usable_only": (
            round(strict_usable / float(usable_n), 4)
            if computable and usable_n else None),
        "miss_rate": (round((denom - strict - fuzzy) / float(denom), 4)
                      if computable and denom else None),
        "denominator_definition": "frozen de-duplicated reference set from "
                                  "the case input (NOT derived from retrieval "
                                  "results); unusable records stay in the "
                                  "denominator but never count as hits",
        "per_reference": [per_ref[r["_id"]] for r in refs],
        "gap_taxonomy_counts": dict(Counter(g["reason"] for g in gap_items)),
        "adjudication_note": "fuzzy hits are NOT counted in coverage_rate; "
                             "they require human adjudication",
    }

    # ---- supplementary simulation
    if computable and denom:
        sup = simulate_supplementary(
            gap_items, {r["_id"]: r for r in refs}, queries, retrieved_dbs,
            year_range, clusters, unusable)
    else:
        sup = {
            "rounds": [], "total_marginal_gain": 0,
            "newly_retrieved_ids": [], "residual_missed": [],
            "residual_actionable": [], "residual_unusable": [],
            "stop_reason": "not simulated: coverage not computable"
                           if not computable else "no reference items",
        }
    gained = sup["total_marginal_gain"]
    sup_out = dict(sup)
    sup_out.update({
        "coverage_before": coverage["coverage_rate"],
        "coverage_after_offline_upper_bound": (
            round((strict + gained) / float(denom), 4)
            if computable and denom else None),
        "coverage_after_usable_upper_bound": (
            round((strict + gained) / float(usable_n), 4)
            if computable and usable_n else None),
        "caveat": "supplementary gain is an offline upper bound computed on "
                  "the case's own reference metadata and verified against "
                  "each new query's own expression/fields/year window; it "
                  "must be confirmed by an actual re-run against a live "
                  "source before being reported as achieved coverage",
    })

    matrix = build_matrix(refs, per_ref, clusters)

    # ---- render previews and CSV artifacts
    png, pdf_or_err = render_previews(args.out, matrix, coverage)
    cov_csv = os.path.join(args.out, "coverage_per_reference.csv")
    with open(cov_csv, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["reference_id", "title", "status", "gap_reason",
                    "cluster", "year_bucket", "matched_record_id",
                    "matched_query_id", "reference_source", "doi"])
        for r in refs:
            v = per_ref[r["_id"]]
            m = v.get("match") or {}
            w.writerow([v["reference_id"], v.get("title"), v["status"],
                        v.get("gap_reason", ""), v["cluster"],
                        v["year_bucket"], m.get("record_id", ""),
                        m.get("query_id", ""), v.get("reference_source") or "",
                        v.get("doi") or ""])
    gap_csv = os.path.join(args.out, "gap_classification.csv")
    with open(gap_csv, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["reference_id", "reason", "evidence"])
        for g in gap_items:
            w.writerow([g["reference_id"], g["reason"],
                        json.dumps(g["evidence"], sort_keys=True,
                                   ensure_ascii=False)])
    matrix_csv = os.path.join(args.out, "coverage_matrix.csv")
    with open(matrix_csv, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["database", "year_bucket", "topic_cluster", "expected",
                    "strict_hits", "coverage"])
        for c in matrix["cells"]:
            w.writerow([c["database"], c["year_bucket"], c["topic_cluster"],
                        c["expected"], c["strict_hits"], c["coverage"]])
    png_ok = isinstance(png, str) and os.path.isfile(png)
    pdf_ok = isinstance(pdf_or_err, str) and os.path.isfile(pdf_or_err)

    completed = []
    if refs_present:
        completed.append("reference_set_frozen")
    if computable:
        completed += ["hit_matching", "coverage_computed", "gaps_classified",
                      "supplementary_simulated"]
    if refs:
        completed.append("coverage_matrix_built")
    if png_ok and pdf_ok:
        completed.append("previews_rendered")
    else:
        not_completed.append("previews_rendered")
    completed.append("csv_written")
    if computable:
        not_completed += [
            "human_adjudication_of_fuzzy_hits",
            "live_confirmation_of_supplementary_gain",
        ]
    not_completed.append("forward_citation_coverage")
    if not refs:
        not_completed.append("coverage_measurement")

    sample = [per_ref[refs[i]["_id"]] for i in range(0, len(refs), 5)] \
        if refs else []

    result = {
        "case_id": resolve_case_id(raw, scopes, args.case),
        "skill": {"name": "search-coverage-gap-matrix",
                  "version": SKILL_VERSION,
                  "engine": "coverage-analysis-py-0.2.0"},
        "generated_at": args.now,
        "matching_rules_version": MATCHING_RULES_VERSION,
        "research_question": _pick(scopes, "research_question", "question",
                                   "objective"),
        "search_scope": _pick(scopes, "search_scope", "scope", "constraints"),
        "reference_set": {
            "frozen_count": denom,
            "items": [{
                "id": r["_id"], "title": r.get("title"),
                "year": r.get("_year"), "source": r.get("_source"),
                "doi": r.get("_doi") or None,
                "pmid": r.get("_pmid") or None,
                "availability": r.get("_availability"),
                "unusable": bool(r.get("_unusable")),
                "authors": r.get("_surnames") or [],
            } for r in refs],
            "duplicates_merged": duplicates,
            "unusable_ids": unusable,
            "identifier_conflicts": conflicts,
            "version": _pick(scopes, "reference_set_version",
                             default="from_case_input"),
            "input_key": ref_key,
        },
        "status": {
            "completed": completed,
            "not_completed": not_completed,
            "errors": errors,
            "warnings": [],
        },
        "retrieved": {
            "count": len(retrieved),
            "records": [{
                "id": r["_id"], "database": r["_db"],
                "query_id": r["_query"], "title": r.get("title"),
                "year": r.get("_year"),
                "doi": r.get("_doi") or None,
                "pmid": r.get("_pmid") or None,
                "authors": r.get("_surnames") or [],
            } for r in retrieved],
            "by_database": dict(Counter(r["_db"] for r in retrieved)),
            "input_key": ret_key,
        },
        "coverage": coverage,
        "gaps": {"items": gap_items,
                 "taxonomy_counts": coverage["gap_taxonomy_counts"],
                 "unusable_items": [g for g in gap_items
                                    if g["reason"] == "record_unusable"]},
        "supplementary_search": sup_out,
        "coverage_matrix": matrix,
        "closed_loop_review": {
            "sample_size": len(sample),
            "sample": sample,
            "human_agreement": None,
            "note": "agreement is filled in only after a human adjudicates "
                    "the sample; never auto-set",
        },
        "evidence": {
            "queries": [{
                "query_id": q["query_id"], "database": q["database"],
                "expression": q["expression"], "fields": q["fields"],
                "year_from": q.get("year_from"), "year_to": q.get("year_to"),
                "years": q.get("years"),
            } for q in queries],
            "matching_rules": "exact DOI/normalised-DOI or PMID -> strict; "
                              "else exact title+first-author+year (with no "
                              "identifier conflict) -> strict; title Jaccard "
                              ">= 0.80 with matching year and order guard -> "
                              "fuzzy (human adjudication required); "
                              "everything else missed",
            "gap_rule": "record_unusable -> source_not_indexed -> "
                        "time_window_truncation -> identifier_anomaly -> "
                        "field_limitation -> term_variant_miss -> "
                        "source_or_log_incompleteness",
            "reference_graph_available": bool(graph),
            "reference_graph_edges": sum(len(v) for v in graph.values()),
            "reference_graph": {
                "adjacency": graph,
                "edge_list": [{"source": s, "target": t}
                              for s, tgts in sorted(graph.items())
                              for t in tgts],
            },
            "input_file": os.path.abspath(args.case),
            "input_keys_detected": {
                "reference_set": ref_key,
                "retrieved": ret_key,
                "queries": query_key,
                "top_level_keys": sorted([k for k in raw.keys()])
                if isinstance(raw, dict) else [],
            },
            "year_normalisation": "4-digit years parsed from int/date "
                                  "strings; booleans and decimal years are "
                                  "rejected (treated as unknown)",
            "artifacts": {},
        },
        "uncertainty": [
            "coverage depends on the completeness and correctness of the "
            "case-provided reference set; faults there are inherited",
            "fuzzy matches are reported separately and excluded from "
            "coverage_rate until a human adjudicates them",
            "unusable records (retracted / full text unavailable) remain in "
            "the frozen reference set but never count as strict hits",
            "supplementary marginal gain is an offline upper bound, not a "
            "measured live-retrieval result",
            "no forward citation coverage or cross-database novelty claim is "
            "made: the input provides a retained reference graph (backward) "
            "only",
        ],
        "artifacts": {},
    }

    result["artifacts"] = {
        "coverage_per_reference_csv": cov_csv,
        "gap_classification_csv": gap_csv,
        "coverage_matrix_csv": matrix_csv,
        "coverage_matrix_png": png if png_ok else None,
        "coverage_report_pdf": pdf_or_err if pdf_ok else None,
        "render_error": pdf_or_err if isinstance(pdf_or_err, dict) else None,
    }
    result["evidence"]["artifacts"] = result["artifacts"]
    result["contract_check"] = satisfy_contract(result, contract)

    out_path = os.path.join(args.out, "result.json")
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=2, sort_keys=True)
    print("wrote %s | coverage=%s (%s/%d) | gaps=%s | fuzzy=%s" %
          (out_path, coverage["coverage_rate"], coverage["strict_hits"],
           denom, coverage["gap_taxonomy_counts"],
           coverage["fuzzy_hits"]))
    return 0


def _retrieval_keys(rec):
    keys = []
    if rec.get("_doi"):
        keys.append("doi:" + rec["_doi"])
    if rec.get("_pmid"):
        keys.append("pmid:" + rec["_pmid"])
    t = norm_title(rec.get("title"))
    a = first_author_surname(rec)
    y = rec.get("_year")
    if t and a:
        keys.append("tay:%s|%s|%s" % (t, a, y if y is not None else ""))
    if t:
        keys.append("tay:%s||%s" % (t, y if y is not None else ""))
    if t:
        keys.append("title:%s" % t)
    return keys


if __name__ == "__main__":
    sys.exit(main())
