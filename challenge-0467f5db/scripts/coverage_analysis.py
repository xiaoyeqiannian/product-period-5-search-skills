#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""coverage_analysis.py -- deterministic retrieval-coverage & gap analysis engine.

Skill: search-coverage-gap-matrix (version 0.2.1)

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

SKILL_VERSION = "coverage-matrix-0.2.2"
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
    "review_queue": "closed_loop_review",
    "manual_review": "closed_loop_review",
    "adjudication_queue": "closed_loop_review",
    "identity_conflicts": "identity_conflicts",
    "identity_conflict": "identity_conflicts",
    "identity_conflict_export": "identity_conflicts",
    "conflict_export": "identity_conflicts",
    "conflict_candidates": "identity_conflicts",
    "conflict": "identity_conflicts",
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


def _title_text(rec):
    """Extract a title string from native provider shapes.

    Crossref returns ``title`` as a one-element list, EuropePMC as a plain
    string. Both must normalise to the same token sequence for matching.
    """
    if not isinstance(rec, dict):
        return ""
    t = rec.get("title")
    if isinstance(t, (list, tuple)):
        t = " ".join(str(x) for x in t if x not in (None, "")).strip()
    return str(t).strip() if t not in (None, "") else ""


def _year_of(rec):
    if not isinstance(rec, dict):
        return None
    raw = _get_first(rec, ("year", "publication_year", "pub_year",
                           "published_year", "pubYear", "publicationYear",
                           "year_published", "publication_date", "date"), None)
    y = to_year(raw)
    if y is not None:
        return y
    # native Crossref/publisher date objects: {"date-parts": [[yyyy, m, d]]}
    for k in ("published-print", "published-online", "published",
              "issued", "created", "publishedPrint", "publishedOnline",
              "print", "online", "print-issn", "online-issn"):
        v = rec.get(k)
        if isinstance(v, dict):
            dp = v.get("date-parts") or v.get("dateParts")
            if isinstance(dp, list) and dp:
                first = dp[0]
                if isinstance(first, (list, tuple)) and first:
                    y = to_year(first[0])
                elif first not in (None, ""):
                    y = to_year(first)
                if y is not None:
                    return y
            y = to_year(v.get("date_time")) or to_year(v.get("timestamp"))
            if y is not None:
                return y
    return None


def author_surnames(rec):
    if not isinstance(rec, dict):
        return []
    # EuropePMC ``authorString`` uses "Surname IN, Surname IN, ...": comma/semicolon
    # separates *multiple* authors, so split there. Generic ``authors``/``author``/
    # ``author_names``/``authors_list`` strings may instead use "Surname, Given" for a
    # *single* author — keep those intact so the per-token "Surname, Given" handling
    # below yields the surname instead of splitting the given name into a fake second
    # author. Only the explicit EuropePMC key triggers multi-author splitting.
    if "authorString" in rec or "author_string" in rec:
        authors = _get_first(rec, ("authorString", "author_string"), [])
        if isinstance(authors, str):
            if "," in authors or ";" in authors:
                authors = [s.strip() for s in re.split(r"[,;]", authors) if s.strip()]
            else:
                authors = [authors]
    else:
        authors = _get_first(rec, ("authors", "author", "author_names",
                                   "authors_list"), [])
        if isinstance(authors, str):
            authors = [authors]
    out = []
    for a in _as_list(authors):
        if isinstance(a, dict):
            # Crossref/publisher ``author`` objects: surname is the ``family``
            # field; fall back to a single full-name string when only that exists.
            fam = (a.get("family") or a.get("surname") or a.get("last_name")
                   or a.get("lastName"))
            a = fam if fam else (a.get("name") or a.get("full_name")
                                 or a.get("fullName") or a.get("given") or "")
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
    title = _title_text(r)
    if title:
        r["title"] = title
    r["_title_tokens"] = norm_title_tokens(title)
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


def _conflict_candidate(rec, side):
    """Full provenance snapshot for one side of an identity conflict."""
    if side == "reference":
        return {
            "side": "reference",
            "record_id": rec.get("_id"),
            "title": rec.get("title"),
            "year": rec.get("_year"),
            "doi": rec.get("_doi") or None,
            "pmid": rec.get("_pmid") or None,
            "authors": rec.get("_surnames") or [],
            "source": rec.get("_source"),
            "database": rec.get("_source"),
            "query_id": None,
        }
    return {
        "side": "retrieved",
        "record_id": rec.get("_id"),
        "title": rec.get("title"),
        "year": rec.get("_year"),
        "doi": rec.get("_doi") or None,
        "pmid": rec.get("_pmid") or None,
        "authors": rec.get("_surnames") or [],
        "source": rec.get("_db"),
        "database": rec.get("_db"),
        "query_id": rec.get("_query"),
    }


def _conflict_entry(rec, conflict):
    """Retrieved-side conflict candidate carrying identifiers and provenance."""
    entry = _conflict_candidate(rec, "retrieved")
    entry["conflict"] = conflict
    return entry


def _merge_ref_into(u, r):
    if "_source_rows" not in u:
        u["_source_rows"] = [dict(u)]
    u["_source_rows"].append(dict(r))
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
                conf = _identifier_conflict(u, r)
                cand_u = _conflict_candidate(u, "reference")
                cand_u["conflict"] = conf
                cand_r = _conflict_candidate(r, "reference")
                cand_r["conflict"] = conf
                conflicts.append({
                    "kept": u["_id"], "other": r["_id"],
                    "title": u.get("title"),
                    "year": u.get("_year"),
                    "conflict": conf,
                    "candidates": [cand_u, cand_r],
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
def _search_tokens(text, pattern=False):
    # Preserve explicit terms and phrase positions independently of title dedup.
    return re.findall(r"[a-z0-9*]+" if pattern else r"[a-z0-9]+",
                      _unicode_prepare(text or ""))


_NEAR_SYNTAX_RE = re.compile(
    r"((?:(?!(?:AND|OR|NOT)\b)[A-Za-z0-9_*]+\s+)+)NEAR/(\d+)", re.I)
_EXPR_TOKEN_RE = re.compile(
    r'\s*(?:'
    r'(?P<lparen>\()|'
    r'(?P<rparen>\))|'
    r'(?P<phrase>"[^"]*")(?:\s*~\s*(?P<pdist>\d+))?|'
    r'(?P<near>NEAR/(?P<ndist>\d+))|'
    r'(?P<neg>-(?=[A-Za-z0-9_*]))|'
    r'(?P<word>[A-Za-z0-9_*]+(?:-[A-Za-z0-9_*]+)*)|'
    r'(?P<other>[^\s])'
    r')', re.I)


def _rewrite_near_syntax(text):
    def repl(m):
        words = [w for w in m.group(1).split()
                 if w.upper() not in ("AND", "OR", "NOT")]
        if not words:
            return m.group(0)
        return '"%s"~%s' % (" ".join(words), m.group(2))
    return _NEAR_SYNTAX_RE.sub(repl, text)


def _tokenize_expression(text):
    text = _rewrite_near_syntax(str(text or ""))
    tokens = []
    pos = 0
    while pos < len(text):
        m = _EXPR_TOKEN_RE.match(text, pos)
        if not m:
            pos += 1
            continue
        pos = m.end()
        if m.group("lparen"):
            tokens.append(("LPAREN", None))
        elif m.group("rparen"):
            tokens.append(("RPAREN", None))
        elif m.group("phrase") is not None:
            raw = m.group("phrase")[1:-1]
            dist = int(m.group("pdist") or 0)
            phrase = _search_tokens(raw)
            if phrase:
                tokens.append(("PHRASE", (phrase, dist)))
        elif m.group("near") is not None:
            # A NEAR/N not attached to two preceding terms has no operand.
            continue
        elif m.group("neg"):
            tokens.append(("NOT", None))
        elif m.group("word"):
            w = m.group("word")
            up = w.upper()
            if up in ("AND", "OR", "NOT"):
                tokens.append((up, None))
            else:
                for p in _search_tokens(w, pattern=True):
                    tokens.append(("TERM", p))
        # other punctuation/characters are separators
    return tokens


def _parse_expression_tokens(tokens):
    pos = [0]

    def peek():
        return tokens[pos[0]] if pos[0] < len(tokens) else ("EOF", None)

    def consume():
        tok = peek()
        pos[0] += 1
        return tok

    def parse_unary():
        kind, value = peek()
        if kind == "NOT":
            consume()
            child = parse_unary()
            if child is None:
                return None
            return {"type": "not", "child": child}
        if kind == "LPAREN":
            consume()
            node = parse_or()
            if peek()[0] == "RPAREN":
                consume()
            return node
        if kind == "TERM":
            consume()
            return {"type": "term", "pattern": value}
        if kind == "PHRASE":
            consume()
            phrase, dist = value
            return {"type": "phrase", "phrase": list(phrase),
                    "distance": dist}
        if kind in ("AND", "OR", "RPAREN"):
            consume()
            return None
        return None

    def parse_and():
        nodes = []
        while True:
            kind = peek()[0]
            if kind in ("EOF", "RPAREN", "OR"):
                break
            if kind == "AND":
                consume()
                continue
            node = parse_unary()
            if node is not None:
                nodes.append(node)
        if not nodes:
            return None
        if len(nodes) == 1:
            return nodes[0]
        return {"type": "and", "children": nodes}

    def parse_or():
        nodes = [parse_and()]
        while peek()[0] == "OR":
            consume()
            nodes.append(parse_and())
        nodes = [n for n in nodes if n is not None]
        if not nodes:
            return None
        if len(nodes) == 1:
            return nodes[0]
        return {"type": "or", "children": nodes}

    root = parse_or()
    while pos[0] < len(tokens):
        if peek()[0] == "RPAREN":
            consume()
            continue
        if parse_unary() is None:
            consume()
    return root


def _ast_walk(node, negated=False):
    """Yield (node, negated) for leaf term/phrase nodes."""
    if node is None:
        return
    kind = node.get("type")
    if kind in ("term", "phrase"):
        yield node, negated
    elif kind in ("and", "or"):
        for child in node.get("children", []):
            for item in _ast_walk(child, negated):
                yield item
    elif kind == "not":
        for item in _ast_walk(node.get("child"), not negated):
            yield item


def _ast_positive_clauses(node):
    """Backward-compatible DNF-style positive clause view (for evidence)."""
    if node is None:
        return []
    kind = node.get("type")
    if kind == "term":
        return [[node["pattern"]]]
    if kind == "phrase":
        return [list(node["phrase"])]
    if kind == "not":
        return []
    if kind == "or":
        out = []
        for child in node.get("children", []):
            out.extend(_ast_positive_clauses(child))
        return out
    if kind == "and":
        result = [[]]
        for child in node.get("children", []):
            sub = _ast_positive_clauses(child)
            if not sub:
                continue
            merged = []
            for left in result:
                for right in sub:
                    merged.append(left + right)
            result = merged
        return [list(dict.fromkeys(r)) for r in result] or [[]]
    return []


def parse_expression(expression):
    text = str(expression or "")
    ast = _parse_expression_tokens(_tokenize_expression(text))
    positive, negative, proximity = set(), set(), []
    for node, negated in _ast_walk(ast):
        if node["type"] == "term":
            (negative if negated else positive).add(node["pattern"])
        else:
            proximity.append({"phrase": node["phrase"],
                              "distance": node["distance"]})
            for tok in node["phrase"]:
                (negative if negated else positive).add(tok)
    return {
        "ast": ast,
        "clauses": _ast_positive_clauses(ast),
        "positive_terms": sorted(positive),
        "negative_terms": sorted(negative),
        "proximity": proximity,
        "raw": expression,
    }


def _ast_strip_not(node):
    if node is None:
        return None
    kind = node.get("type")
    if kind == "not":
        return {"type": "true"}
    if kind in ("and", "or"):
        return {"type": kind,
                "children": [_ast_strip_not(c) for c in node.get("children", [])]}
    return node


def _ast_eval(node, token_set, field_groups):
    if node is None:
        return False
    kind = node.get("type")
    if kind == "term":
        pat = node["pattern"]
        return any(_pattern_matches(pat, tok) for tok in token_set)
    if kind == "phrase":
        phrase, dist = node["phrase"], node.get("distance", 0)
        return any(_proximity_ok(group, phrase, dist)
                   for group in field_groups)
    if kind == "and":
        return all(_ast_eval(c, token_set, field_groups)
                   for c in node.get("children", []))
    if kind == "or":
        return any(_ast_eval(c, token_set, field_groups)
                   for c in node.get("children", []))
    if kind == "not":
        return not _ast_eval(node.get("child"), token_set, field_groups)
    if kind == "true":
        return True
    return False


def _ast_to_expression(node):
    if node is None:
        return ""
    kind = node.get("type")
    if kind == "term":
        return node["pattern"]
    if kind == "phrase":
        text = '"%s"' % " ".join(node["phrase"])
        if node.get("distance", 0) > 0:
            text += "~%d" % node["distance"]
        return text
    if kind == "not":
        child = node.get("child")
        inner = _ast_to_expression(child)
        if child is not None and child.get("type") in ("term", "phrase"):
            return "NOT " + inner
        return "NOT (" + inner + ")"
    if kind == "and":
        parts = []
        for child in node.get("children", []):
            text = _ast_to_expression(child)
            if child.get("type") in ("or", "not"):
                text = "(" + text + ")"
            parts.append(text)
        return " AND ".join(parts)
    if kind == "or":
        parts = []
        for child in node.get("children", []):
            text = _ast_to_expression(child)
            if child.get("type") in ("and",):
                text = "(" + text + ")"
            parts.append(text)
        return " OR ".join(parts)
    if kind == "true":
        return "TRUE"
    return ""


def _combined_query_expression(queries):
    exprs = []
    for q in queries:
        text = _ast_to_expression(_as_parsed(q).get("ast"))
        if text and text not in exprs:
            exprs.append(text)
    if not exprs:
        return ""
    if len(exprs) == 1:
        return exprs[0]
    return " OR ".join("(" + e + ")" for e in exprs)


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


def _negated_terms_present(parsed, token_set):
    found = []
    for node, negated in _ast_walk(parsed.get("ast")):
        if not negated:
            continue
        if node["type"] == "term":
            pat = node["pattern"]
            if any(_pattern_matches(pat, tok) for tok in token_set):
                found.append(pat)
        else:
            if all(tok in token_set for tok in node["phrase"]):
                found.append(" ".join(node["phrase"]))
    return sorted(set(found))


def _failed_proximities(node, field_groups):
    failed = []

    def walk(item):
        if item is None:
            return
        kind = item.get("type")
        if kind == "phrase":
            if not any(_proximity_ok(g, item["phrase"],
                                     item.get("distance", 0))
                       for g in field_groups):
                failed.append({"phrase": item["phrase"],
                               "distance": item.get("distance", 0)})
        elif kind in ("and", "or"):
            for child in item.get("children", []):
                walk(child)
        elif kind == "not":
            walk(item.get("child"))

    walk(node)
    return failed


def expression_matches(parsed, tokens, field_groups=None):
    tokens = list(tokens or [])
    token_set = set(tokens)
    if field_groups is None:
        field_groups = [tokens]
    else:
        field_groups = [list(g) for g in field_groups]
    ast = parsed.get("ast")
    if _ast_eval(ast, token_set, field_groups):
        return True, {}
    detail = {}
    # A negation is only causal when dropping NOT would make the positive
    # condition match. "Positive condition never held" is not exclusion, and a
    # matched independent OR branch never reaches this branch.
    stripped = _ast_strip_not(ast)
    if _ast_eval(stripped, token_set, field_groups):
        neg_present = _negated_terms_present(parsed, token_set)
        if neg_present:
            detail["excluded_by_negation"] = True
            detail["negated_term_present"] = neg_present[0]
            detail["negated_terms_present"] = neg_present
    if not detail.get("excluded_by_negation"):
        failed = _failed_proximities(ast, field_groups)
        if failed:
            detail["proximity_failed"] = failed[0]
    return False, detail


def field_token_groups_for_ref(ref, fields):
    fields_l = set(str(f).lower() for f in (fields or ["title"]))
    all_fields = bool(fields_l & {"all", "all_fields", "full_text", "*",
                                  "title_and_abstract", "title+abstract",
                                  "everything"})
    groups = []
    if not fields_l or "title" in fields_l or all_fields:
        groups.append(_search_tokens(ref.get("title")))
    if "abstract" in fields_l or all_fields:
        groups.append(_search_tokens(ref.get("abstract")))
    if fields_l & {"keyword", "keywords", "mesh", "mesh_terms", "subject",
                   "subjects"} or all_fields:
        kw = _get_first(ref, ("keywords", "keyword", "mesh_terms", "subjects"),
                        [])
        if isinstance(kw, str):
            kw = [kw]
        for k in _as_list(kw):
            groups.append(_search_tokens(k))
    return groups


def field_tokens_for_ref(ref, fields):
    tokens = []
    for group in field_token_groups_for_ref(ref, fields):
        tokens += group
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


def _query_matches_ref_with_fields(q, ref, fields):
    parsed = _as_parsed(q)
    groups = field_token_groups_for_ref(ref, fields)
    tokens = [t for group in groups for t in group]
    return expression_matches(parsed, tokens, field_groups=groups)


def _query_matches_ref(q, ref):
    return _query_matches_ref_with_fields(q, ref, q.get("fields"))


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
                    conflict_candidates.append(_conflict_entry(rec, conf))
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
            tay_conflicts.append(_conflict_entry(rec, conf))
            continue
        tay_candidates.append(rec)
    if tay_candidates:
        scored = _pick_best_record(ref, tay_candidates)
        best = scored[0][2]
        ev = {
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
        if tay_conflicts:
            ev["conflicting_candidates_ignored"] = tay_conflicts
        return "strict", best, ev
    # 3) fuzzy title similarity (order-aware, deterministic best candidate)
    fuzzy_candidates, conflict_fuzzy = [], []
    for rec in index["all"]:
        conf = _identifier_conflict(ref, rec)
        if conf:
            if _years_compatible(ref, rec):
                j, bj = _title_similarity(ref["_title_tokens"],
                                          rec["_title_tokens"])
                if j >= fuzzy_title_threshold:
                    entry = _conflict_entry(rec, conf)
                    entry["jaccard"] = round(j, 4)
                    conflict_fuzzy.append(entry)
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


def classify_sources(ref, *args, **kwargs):
    rows = ref.get("_source_rows")
    if not rows:
        return (*classify_gap(ref, *args, **kwargs), ref)
    # Prefer an existing query over a change to fields, terms, year or library.
    priority = ("identifier_anomaly", "source_or_log_incompleteness",
                "field_limitation", "term_variant_miss",
                "time_window_truncation", "source_not_indexed")
    results = []
    for row in sorted(rows, key=lambda r: (r["_source_key"] or "", r["_id"])):
        local = dict(row, _id=ref["_id"], _doi=ref["_doi"])
        reason, evidence = classify_gap(local, *args, **kwargs)
        results.append((reason, evidence, row))
    reason, evidence, row = min(results, key=lambda x:
        priority.index(x[0]) if x[0] in priority else len(priority))
    combined = dict(evidence, source_assessments=[
        dict(record_id=r["_id"], database=r["_source"], year=r["_year"],
             reason=c, evidence=e) for c, e, r in results])
    if reason == "source_or_log_incompleteness":
        combined["query_evidence"] = [
            dict(q, record_id=r["_id"], reference_year=r["_year"])
            for c, e, r in results if c == reason for q in e["query_evidence"]]
        combined["queries_expected_to_match"] = sorted({
            q["query_id"] for q in combined["query_evidence"]})
    return reason, combined, dict(row, _id=ref["_id"], _source_rows=rows)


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
    declared_matched = []
    for q in relevant:
        ok, detail = _query_matches_ref(q, ref)
        if not ok or not query_year_ok(q, ref_year):
            continue
        declared_matched.append((q, detail))
    if declared_matched:
        return "source_or_log_incompleteness", {
            "note": "query design (declared fields, year window, source) should "
                    "have matched this record; retrieval set is incomplete or "
                    "the query/log is missing",
            "queries_expected_to_match": [q["query_id"]
                                          for q, _ in declared_matched],
            "query_evidence": [
                {"query_id": q["query_id"], "database": q["database"],
                 "expression": q["expression"], "fields": q["fields"],
                 "year_from": q.get("year_from"), "year_to": q.get("year_to")}
                for q, _ in declared_matched],
            "reference_source": src_display,
            "reference_year": ref_year,
        }
    nearest = _nearest_query(ref_tokens, relevant)
    uncovered_nearest = _uncovered_terms(ref_tokens, nearest)
    # field limitation (#5): only when extending the original query's fields
    # (with its exact grouping/NOT semantics) actually makes it match.
    field_candidates = []
    extended_aliases = {"abstract", "all", "all_fields", "full_text", "*",
                        "title_and_abstract", "title+abstract", "everything"}
    for q in relevant:
        if not query_year_ok(q, ref_year):
            continue
        fields = list(q.get("fields") or ["title"])
        if {str(f).lower() for f in fields} & extended_aliases:
            continue
        ext_fields = fields + ["abstract"]
        ok_ext, detail_ext = _query_matches_ref_with_fields(q, ref, ext_fields)
        if ok_ext:
            field_candidates.append((q, detail_ext, ext_fields))
    if field_candidates:
        union_pats = []
        for q in relevant:
            union_pats.extend(_as_parsed(q)["positive_terms"])
        abstract_tokens = norm_title_tokens(ref.get("abstract"))
        abstract_overlap = sorted(
            {t for t in abstract_tokens
             if any(_pattern_matches(p, t) for p in union_pats)})
        abstract_covers_missing = [t for t in uncovered_nearest
                                   if t in set(abstract_tokens)]
        q0 = field_candidates[0][0]
        return "field_limitation", {
            "searched_fields": sorted({f for q in relevant
                                       for f in (q.get("fields") or ["title"])}),
            "term_only_in": "abstract",
            "abstract_query_term_overlap": abstract_overlap,
            "uncovered_title_terms_for_nearest_query": uncovered_nearest,
            "nearest_query": nearest["query_id"] if nearest else None,
            "candidate_query_fields": q0.get("fields"),
            "candidate_extension_fields": field_candidates[0][2],
            "queries_expected_to_match_after_field_extension":
                [q["query_id"] for q, _, _ in field_candidates],
            "query_evidence": [
                {"query_id": q["query_id"], "database": q["database"],
                 "expression": q["expression"], "fields": q.get("fields"),
                 "extended_fields": ef}
                for q, _, ef in field_candidates],
            "abstract_contains_missing_terms": abstract_covers_missing,
        }
    # term / boolean / proximity constraint miss (#6): no declared-field
    # match and no field-extension match exist (both checked above).
    ev = {
        "uncovered_title_terms": uncovered_nearest,
        "nearest_query": nearest["query_id"] if nearest else None,
        "nearest_query_expression": nearest["expression"] if nearest else None,
        "searched_fields": sorted({f for q in relevant
                                   for f in (q.get("fields") or ["title"])})
        if relevant else [],
        "reference_source": src_display,
        "reference_year": ref_year,
    }
    # explanatory constraints from the nearest query (causal negation only)
    if nearest:
        parsed = _as_parsed(nearest)
        ok_nearest, detail_nearest = _query_matches_ref(nearest, ref)
        if detail_nearest.get("excluded_by_negation"):
            ev["excluded_by_negation"] = True
            ev["negated_terms_present"] = detail_nearest.get(
                "negated_terms_present", [])
        if detail_nearest.get("proximity_failed"):
            ev["proximity_constraint"] = detail_nearest["proximity_failed"]
            ev["proximity_failed"] = True
        if len(parsed.get("clauses") or []) > 1 and \
                not ev.get("excluded_by_negation") and \
                not ev.get("proximity_failed"):
            ev["boolean_clause_structure"] = parsed["clauses"]
        if not uncovered_nearest and not ev.get("excluded_by_negation") \
                and not ev.get("proximity_failed"):
            ev["note"] = ("all title terms appear across queries but no "
                          "single query/constraint matches this record")
    return "term_variant_miss", ev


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
    if ref.get("_source_rows"):
        failures = set()
        for row in ref["_source_rows"]:
            ok, reasons = _verify_new_query(row, query)
            if ok:
                return True, []
            failures.update(reasons)
        return False, sorted(failures)
    parsed = parse_expression(query.get("expression", ""))
    groups = field_token_groups_for_ref(ref, query.get("fields"))
    tokens = [t for group in groups for t in group]
    ok, detail = expression_matches(parsed, tokens, field_groups=groups)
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
                           year_range, clusters, unusable_ids,
                           action_order="forward"):
    """Offline supplementary-search simulation with net-gain attribution.

    Every non-metadata action is verified against the full residual set of
    unresolved missed references (not only its own gap class).  A reference
    is credited at most once (to the first action that actually matches it);
    references already satisfied by the original query are handled by a
    separate log-verification bucket and never counted as query-change gain;
    identity-pending and unusable records are never counted as new hits.
    """
    missed = {g["reference_id"]: g for g in gap_items}
    unusable_ids = set(unusable_ids)
    identity_pending_ids = {
        rid for rid, g in missed.items() if g.get("reason") == "identifier_anomaly"
    }
    original_satisfied_ids = {
        rid for rid, g in missed.items()
        if g.get("reason") == "source_or_log_incompleteness"
    }
    class_order = [
        "term_variant_miss", "field_limitation", "time_window_truncation",
        "source_not_indexed", "source_or_log_incompleteness",
        "identifier_anomaly",
    ]

    actions = []

    def register_action(cls, db_label, expression, fields, lo, hi, affected,
                        new_query_extra=None, action_note=None):
        actions.append({
            "cls": cls,
            "db_label": db_label,
            "expression": expression,
            "fields": fields,
            "lo": lo,
            "hi": hi,
            "class_targets": sorted(affected),
            "extra": new_query_extra or {},
            "note": action_note,
        })

    # ---- build the fixed action set from the initial gap classification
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
            rtoks = ref.get("_title_tokens") or []
            clause_tokens = list(rtoks)
            if clause_tokens and clause_tokens not in clauses:
                clauses.append(clause_tokens)
        expression = " OR ".join(_clause_text(c) for c in clauses if c)
        fields = _fields_union(rel, default=("title",))
        target_years = [refs_by_id[r].get("_year") for r in group]
        lo, hi = _year_bounds_for_targets(rel, target_years)
        register_action("term_variant_miss", db_label, expression, fields,
                        lo, hi, group)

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
        expression = _combined_query_expression(rel)
        if not expression:
            clauses = _combine_query_clauses(rel)
            if not clauses:
                clauses = [refs_by_id[r].get("_title_tokens") or [] for r in group]
            expression = " OR ".join(_clause_text(c) for c in clauses if c)
        fields = _fields_union(rel, default=("title",))
        if "abstract" not in fields:
            fields.append("abstract")
        target_years = [refs_by_id[r].get("_year") for r in group]
        lo, hi = _year_bounds_for_targets(rel, target_years)
        register_action(
            "field_limitation", db_label, expression, fields, lo, hi, group,
            action_note="offline simulation widens searched fields to include "
                        "abstract while preserving the original query grouping/"
                        "NOT semantics; each new hit is verified on "
                        "title+abstract tokens against the full residual set")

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
            all_years = sorted({y for y in target_years if y is not None} |
                               {y for q in rel for y in (q.get("years") or [])})
            if all_years:
                extra["years"] = all_years
        register_action(
            "time_window_truncation", db_label, expression, fields, lo, hi,
            group, new_query_extra=extra,
            action_note="widen the year window to include the missed "
                        "reference years; each new hit verified on the "
                        "targeted query expression and widened window against "
                        "the full residual set")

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
        register_action(
            "source_not_indexed", db_label, expression, fields, lo, hi, group,
            new_query_extra=extra,
            action_note="replay existing query constraints on the missing "
                        "source; year/field limits preserved, verified against "
                        "the full residual set")

    # ---- source_or_log_incompleteness (log check, not query-change gain)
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
        expression = _combined_query_expression(rel)
        if not expression:
            clauses = _combine_query_clauses(rel)
            if not clauses:
                clauses = [refs_by_id[r].get("_title_tokens") or [] for r in group]
            expression = " OR ".join(_clause_text(c) for c in clauses if c)
        fields = _fields_union(rel, default=("title",))
        target_years = [refs_by_id[r].get("_year") for r in group]
        lo, hi = _year_bounds_for_targets(rel, target_years)
        register_action(
            "source_or_log_incompleteness", db_label, expression, fields,
            lo, hi, group,
            action_note="replay expected queries with original grouping/NOT "
                        "preserved; records already satisfied by the original "
                        "query are listed under log_verification and are NOT "
                        "counted as marginal query-change gain")

    # ---- identifier_anomaly (single zero-gain metadata action; never repeated)
    targets = sorted(rid for rid, g in missed.items()
                     if g["reason"] == "identifier_anomaly"
                     and rid not in unusable_ids)
    if targets:
        register_action(
            "identifier_anomaly", "metadata_repair",
            "repair missing/conflicting identifiers, then re-match",
            ["metadata"], None, None, targets,
            action_note="identifier repair alone creates no retrieved record; "
                        "marginal gain is honestly 0 and this action is not "
                        "repeated in later rounds")

    # Fixed action set: drop byte-identical duplicate conditions (a repeated
    # action with unchanged conditions cannot add hits once run on the full
    # residual set), then optionally apply the requested execution order.
    deduped, seen_conditions = [], set()
    for action in actions:
        sig = (
            action["db_label"], action["expression"],
            json.dumps(action["fields"], sort_keys=True),
            action["lo"], action["hi"],
            json.dumps(action["extra"], sort_keys=True),
        )
        if sig in seen_conditions:
            continue
        seen_conditions.add(sig)
        deduped.append(action)
    actions = deduped
    if action_order == "reverse":
        actions = list(reversed(actions))
    elif action_order not in (None, "", "forward"):
        raise ValueError("unknown supplementary action order: %r" % action_order)

    retrieved_now = set()
    log_verified = set()
    attribution = {}
    log_entries = []
    rounds = []

    for action in actions:
        round_no = len(rounds) + 1
        cls = action["cls"]
        qid = "sup-%d-%s" % (round_no, cls)
        new_query = {
            "query_id": qid,
            "database": action["db_label"],
            "expression": action["expression"],
            "fields": action["fields"],
            "year_from": action["lo"],
            "year_to": action["hi"],
        }
        if action["extra"]:
            new_query.update(action["extra"])
        verified, excluded, round_log = [], [], []
        if cls == "identifier_anomaly":
            affected_round = sorted(action["class_targets"])
            excluded = [{"reference_id": rid,
                         "reasons": ["metadata_repair_only"]}
                        for rid in affected_round]
        else:
            # Recompute over the FULL residual set of unresolved missed refs.
            pool = sorted(set(missed) - retrieved_now - log_verified -
                          unusable_ids)
            affected_round = pool
            for rid in pool:
                ref = refs_by_id.get(rid)
                if ref is None:
                    excluded.append({"reference_id": rid,
                                     "reasons": ["reference_missing"]})
                    continue
                if rid in identity_pending_ids:
                    excluded.append({
                        "reference_id": rid,
                        "reasons": ["identity_pending_not_counted_as_new"],
                    })
                    continue
                ok, reasons = _verify_new_query(ref, new_query)
                if not ok:
                    excluded.append({"reference_id": rid, "reasons": reasons})
                    continue
                if rid in original_satisfied_ids:
                    if cls == "source_or_log_incompleteness":
                        gap = missed.get(rid) or {}
                        ev = gap.get("evidence") or {}
                        entry = {
                            "reference_id": rid,
                            "reason": "original_query_already_matches",
                            "expected_query_ids":
                                ev.get("queries_expected_to_match") or [],
                            "verified_against_new_query": qid,
                        }
                        log_verified.add(rid)
                        round_log.append(entry)
                        log_entries.append(dict(entry, round=round_no,
                                                trigger_gap_class=cls))
                    else:
                        excluded.append({
                            "reference_id": rid,
                            "reasons": [
                                "original_query_already_satisfied_log_check_only"
                            ],
                        })
                    continue
                verified.append(rid)
                retrieved_now.add(rid)
                attribution[rid] = {
                    "round": round_no,
                    "query_id": qid,
                    "trigger_gap_class": cls,
                }
        newly_sorted = sorted(verified)
        log_ids_round = sorted(e["reference_id"] for e in round_log)
        rounds.append({
            "round": round_no,
            "trigger_gap_class": cls,
            "affected_misses": affected_round,
            "new_query": new_query,
            "newly_retrieved": newly_sorted,
            "marginal_gain": len(newly_sorted),
            "log_verification": round_log,
            "log_verification_ids": log_ids_round,
            "cumulative_missed_remaining": sorted(
                set(missed) - retrieved_now - log_verified),
            "verified_new_hits": newly_sorted,
            "excluded_targets": excluded,
            "requires_live_confirmation": True,
            "note": action["note"] or (
                "offline simulation: every newly_retrieved id was verified "
                "against the new query's own expression/fields/year window "
                "using the case reference metadata over the full residual set; "
                "live re-run required"),
        })

    residual_all = sorted(set(missed) - retrieved_now - log_verified)
    residual_actionable = [rid for rid in residual_all
                           if rid not in unusable_ids]
    residual_unusable = [rid for rid in residual_all if rid in unusable_ids]
    residual_classes = sorted({missed[rid]["reason"]
                               for rid in residual_actionable})
    if not residual_actionable:
        stop_code = "no_actionable_residual"
        stop_reason = (
            "no actionable gap class with positive marginal gain remains"
            + ("; unusable records excluded from search remediation"
               if residual_unusable else ""))
    else:
        stop_code = "actionable_residual_unresolved"
        stop_reason = (
            "remaining actionable misses have no positive offline-only "
            "remedy (%s)%s" % (
                ",".join(residual_classes),
                "; unusable records excluded from search remediation"
                if residual_unusable else ""))
    return {
        "rounds": rounds,
        "total_marginal_gain": len(retrieved_now),
        "newly_retrieved_ids": sorted(retrieved_now),
        "newly_retrieved_attribution": attribution,
        "log_verification": log_entries,
        "log_verification_ids": sorted(log_verified),
        "residual_missed": residual_all,
        "residual_actionable": residual_actionable,
        "residual_unusable": residual_unusable,
        "residual_actionable_classes": residual_classes,
        "stop_reason": stop_reason,
        "stop_reason_code": stop_code,
        "supplementary_order": action_order or "forward",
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
            if target == "identity_conflicts":
                items = val.get("items") or []
                if "id" in k:
                    return [x.get("conflict_id") for x in items]
                return items
            if target == "closed_loop_review":
                if any(x in k for x in ("queue", "review", "adjudicat")):
                    return val.get("review_queue") or []
                return val.get("sample") or []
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
            if target == "identity_conflicts":
                return val.get("count")
            if target == "closed_loop_review":
                return len(val.get("review_queue") or [])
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
# complete identity-conflict export
# --------------------------------------------------------------------------
def _conflict_fields_from_candidates(candidates):
    seen, out = set(), []
    for cand in candidates:
        for c in cand.get("conflict") or []:
            key = (c.get("field"), tuple(c.get("values") or []))
            if key in seen:
                continue
            seen.add(key)
            out.append({"field": c.get("field"),
                        "values": list(c.get("values") or [])})
    out.sort(key=lambda x: (str(x.get("field") or ""),
                            tuple(str(v) for v in (x.get("values") or []))))
    return out


def _retrieval_links_for_ref(ref, retrieved):
    links = []
    for rec in retrieved:
        matched_on = []
        if ref.get("_doi") and rec.get("_doi") and ref["_doi"] == rec["_doi"]:
            matched_on.append("doi")
        if ref.get("_pmid") and rec.get("_pmid") and \
                ref["_pmid"] == rec["_pmid"]:
            matched_on.append("pmid")
        if not matched_on and _same_title(ref, rec) and \
                _years_compatible(ref, rec) and _authors_overlap(ref, rec):
            matched_on.append("title_author_year")
        if matched_on:
            links.append({
                "record_id": rec["_id"],
                "database": rec["_db"],
                "query_id": rec["_query"],
                "matched_on": matched_on,
            })
    links.sort(key=lambda x: (str(x.get("record_id")),
                              str(x.get("database")),
                              str(x.get("query_id"))))
    return links


def build_identity_conflicts(reference_conflicts, refs, per_ref, retrieved):
    """Complete deterministic export of every identity conflict candidate.

    Sources: reference-set duplicate conflicts and conflicts surfaced while
    matching a reference against the retrieval set (both ignored conflicts
    next to a retained strict hit and unresolved fuzzy conflict candidates).
    Each candidate keeps all identifiers, database, query_id and source.
    """
    ref_by_id = {r["_id"]: r for r in refs}
    items = []
    # (A) reference-set duplicate conflicts
    for c in reference_conflicts or []:
        cands = []
        for cand in c.get("candidates") or []:
            cc = dict(cand)
            rid = cc.get("record_id")
            ref_rec = ref_by_id.get(rid)
            if ref_rec is not None and cc.get("side") == "reference":
                cc["retrieval_links"] = _retrieval_links_for_ref(
                    ref_rec, retrieved)
            cands.append(cc)
        cands.sort(key=lambda x: (str(x.get("side") or ""),
                                  str(x.get("record_id"))))
        ids = [x for x in (c.get("kept"), c.get("other")) if x]
        statuses = []
        for rid in ids:
            if rid in per_ref:
                statuses.append({"reference_id": rid,
                                 "status": per_ref[rid]["status"]})
            else:
                statuses.append({
                    "reference_id": rid,
                    "status": "conflict_duplicate_excluded_from_coverage",
                })
        strict_ids = [rid for rid in ids
                      if per_ref.get(rid, {}).get("status") == "strict_hit"]
        strict_rec = None
        if strict_ids:
            strict_rec = (per_ref.get(strict_ids[0], {}).get("match")
                          or {}).get("record_id")
        items.append({
            "kind": "reference_pair",
            "contexts": ["reference_set_identifier_conflict"],
            "reference_ids": ids,
            "conflict_fields": _conflict_fields_from_candidates(cands),
            "candidates": cands,
            "requires_human_adjudication": True,
            "strict_hit_preserved": bool(strict_ids),
            "strict_match_record_id": strict_rec,
            "reference_statuses": statuses,
            "coverage_effect": "none",
            "note": "same title/author/year reference records with conflicting "
                    "identifiers were kept separate; both identifiers and "
                    "sources are exported for human adjudication",
        })
    # (B) conflicts surfaced while matching each reference
    for ref in refs:
        entry = per_ref.get(ref["_id"])
        if not entry:
            continue
        ev = entry.get("match") or {}
        raw_cands = []
        contexts = []
        if ev.get("conflicting_candidates_ignored"):
            raw_cands.extend(ev.get("conflicting_candidates_ignored") or [])
            contexts.append("strict_hit_conflicting_candidate")
        if ev.get("conflict_candidates"):
            raw_cands.extend(ev.get("conflict_candidates") or [])
            contexts.append("identifier_conflict_requires_adjudication")
        if not raw_cands:
            continue
        uniq = {}
        keep_keys = ("side", "record_id", "database", "query_id", "title",
                     "year", "doi", "pmid", "authors", "source", "conflict",
                     "jaccard")
        for cand in raw_cands:
            cc = {k: cand.get(k) for k in keep_keys if k in cand}
            if "side" not in cc:
                cc["side"] = "retrieved"
            sig = (cc.get("record_id"),
                   json.dumps(cc.get("conflict") or [], sort_keys=True))
            uniq[sig] = cc
        ref_cand = _conflict_candidate(ref, "reference")
        ref_cand["retrieval_links"] = _retrieval_links_for_ref(ref, retrieved)
        cands = [ref_cand]
        for sig in sorted(uniq, key=lambda x: (str(x[0]), x[1])):
            cands.append(uniq[sig])
        cands.sort(key=lambda x: (str(x.get("side") or ""),
                                  str(x.get("record_id")),
                                  json.dumps(x.get("conflict") or [],
                                             sort_keys=True)))
        strict_preserved = entry.get("status") == "strict_hit"
        items.append({
            "kind": "reference_vs_retrieved",
            "contexts": sorted(set(contexts)),
            "reference_ids": [ref["_id"]],
            "conflict_fields": _conflict_fields_from_candidates(cands),
            "candidates": cands,
            "requires_human_adjudication": True,
            "strict_hit_preserved": strict_preserved,
            "strict_match_record_id": (ev.get("record_id")
                                       if strict_preserved else None),
            "reference_statuses": [{"reference_id": ref["_id"],
                                    "status": entry.get("status")}],
            "coverage_effect": "none",
            "note": "conflict candidates are exported in full; a retained "
                    "strict match keeps its original status and any conflict "
                    "is never counted as a strict hit or supplementary gain",
        })

    def _sort_key(item):
        return (str(item.get("kind") or ""),
                ",".join(str(x) for x in item.get("reference_ids") or []),
                ",".join(str(c.get("record_id"))
                         for c in item.get("candidates") or []))

    items.sort(key=_sort_key)
    for i, item in enumerate(items, 1):
        item["conflict_id"] = "IC-%03d" % i
    ref_conflict_ids = {}
    for item in items:
        for rid in item.get("reference_ids") or []:
            ref_conflict_ids.setdefault(rid, []).append(item["conflict_id"])
    return {
        "schema_version": "identity-conflicts-1",
        "complete": True,
        "count": len(items),
        "items": items,
        "reference_conflict_ids": ref_conflict_ids,
        "definition": "every identity conflict surfaced by reference-set "
                      "deduplication or reference matching; candidates keep "
                      "all identifiers, database, query_id and source; "
                      "conflicts never alter coverage or supplementary gain",
    }


def write_identity_conflicts_csv(path, conflict_export):
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["conflict_id", "kind", "contexts", "reference_ids",
                    "candidate_side", "record_id", "database", "query_id",
                    "doi", "pmid", "title", "year", "authors", "source",
                    "conflict_fields", "strict_hit_preserved",
                    "strict_match_record_id",
                    "requires_human_adjudication"])
        for item in conflict_export.get("items") or []:
            for cand in item.get("candidates") or []:
                w.writerow([
                    item.get("conflict_id"), item.get("kind"),
                    ";".join(item.get("contexts") or []),
                    ";".join(str(x) for x in
                             (item.get("reference_ids") or [])),
                    cand.get("side"), cand.get("record_id"),
                    cand.get("database") or "", cand.get("query_id") or "",
                    cand.get("doi") or "", cand.get("pmid") or "",
                    cand.get("title") or "",
                    "" if cand.get("year") is None else cand.get("year"),
                    ";".join(cand.get("authors") or []),
                    cand.get("source") or "",
                    json.dumps(cand.get("conflict") or [],
                               sort_keys=True, ensure_ascii=False),
                    str(bool(item.get("strict_hit_preserved"))).lower(),
                    item.get("strict_match_record_id") or "",
                    str(bool(item.get("requires_human_adjudication"))).lower(),
                ])


# --------------------------------------------------------------------------
# main
# --------------------------------------------------------------------------
def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--case", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--now", default=None)
    ap.add_argument("--supplementary-order", choices=["forward", "reverse"],
                    default="forward",
                    help="order for executing the fixed supplementary action set"
                         " (default forward; reverse is for order-sensitivity"
                         " self-tests)")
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
    supplement_refs = {r["_id"]: r for r in refs}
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
                    reason, rev, supplement_refs[ref["_id"]] = classify_sources(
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

    conflict_export = build_identity_conflicts(conflicts, refs, per_ref,
                                               retrieved)
    for rid, cids in conflict_export["reference_conflict_ids"].items():
        if rid in per_ref:
            per_ref[rid]["identity_conflict_ids"] = cids
    for entry in per_ref.values():
        entry.setdefault("identity_conflict_ids", [])
    review_queue = []
    queue_ids = set(conflict_export["reference_conflict_ids"])
    for ref in refs:
        if per_ref.get(ref["_id"], {}).get("status") == \
                "fuzzy_hit_needs_adjudication":
            queue_ids.add(ref["_id"])
    for rid in sorted(queue_ids):
        entry = per_ref.get(rid)
        ev = (entry or {}).get("match") or {}
        reasons = []
        if entry and entry.get("status") == "fuzzy_hit_needs_adjudication":
            reasons.append("fuzzy_match_requires_adjudication")
        if ev.get("conflicting_candidates_ignored") or \
                ev.get("conflict_candidates"):
            reasons.append("identifier_conflict_requires_adjudication")
        cids = conflict_export["reference_conflict_ids"].get(rid, [])
        if cids:
            reasons.append("identity_conflict_export")
        candidate_ids = set()
        for c in list(ev.get("conflicting_candidates_ignored") or []) + \
                list(ev.get("conflict_candidates") or []):
            if c.get("record_id"):
                candidate_ids.add(c["record_id"])
        for item in conflict_export["items"]:
            if item["conflict_id"] in cids:
                for c in item.get("candidates") or []:
                    if c.get("record_id"):
                        candidate_ids.add(c["record_id"])
        review_queue.append({
            "reference_id": rid,
            "reference_status": (
                entry.get("status") if entry is not None
                else "conflict_duplicate_excluded_from_coverage"),
            "in_coverage_reference_set": entry is not None,
            "requires_human_adjudication": True,
            "review_reasons": sorted(set(reasons)),
            "identity_conflict_ids": list(cids),
            "match_rule": ev.get("rule"),
            "matched_record_id": ev.get("record_id"),
            "candidate_record_ids": sorted(candidate_ids - {rid}),
        })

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
            gap_items, supplement_refs, queries, retrieved_dbs,
            year_range, clusters, unusable,
            action_order=args.supplementary_order)
    else:
        sup = {
            "rounds": [], "total_marginal_gain": 0,
            "newly_retrieved_ids": [], "newly_retrieved_attribution": {},
            "log_verification": [], "log_verification_ids": [],
            "residual_missed": [], "residual_actionable": [],
            "residual_unusable": [], "residual_actionable_classes": [],
            "stop_reason": "not simulated: coverage not computable"
                           if not computable else "no reference items",
            "stop_reason_code": "not_computed",
            "supplementary_order": args.supplementary_order,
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
        "coverage_after_log_verification_upper_bound": (
            round((strict + gained + len(sup.get("log_verification_ids") or []))
                  / float(denom), 4)
            if computable and denom else None),
        "caveat": "supplementary gain is an offline upper bound computed on "
                  "the case's own reference metadata and verified against "
                  "each new query's own expression/fields/year window over the "
                  "full residual set; records already satisfied by the "
                  "original query are listed under log_verification and are "
                  "not counted in marginal gain or coverage_after_offline_"
                  "upper_bound (only in coverage_after_log_verification_"
                  "upper_bound); everything must be confirmed by an actual "
                  "re-run against a live source before being reported as "
                  "achieved coverage",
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
    ic_csv = os.path.join(args.out, "identity_conflicts.csv")
    write_identity_conflicts_csv(ic_csv, conflict_export)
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
                  "engine": "coverage-analysis-py-0.2.2"},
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
        "identity_conflicts": conflict_export,
        "closed_loop_review": {
            "sample_size": len(sample),
            "sample": sample,
            "review_queue": review_queue,
            "review_queue_size": len(review_queue),
            "human_agreement": None,
            "note": "sample is the fixed every-5th spot check; review_queue "
                    "lists every reference needing human adjudication "
                    "(conflicts and fuzzy matches); human_agreement is filled "
                    "in only after a human adjudicates the sample and is "
                    "never auto-set",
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
        "identity_conflicts_csv": ic_csv,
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
