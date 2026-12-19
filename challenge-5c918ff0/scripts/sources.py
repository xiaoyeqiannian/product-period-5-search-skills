"""Per-database adapters for the multi-database literature search Skill.

Design rule (from task.md §1): do NOT copy one query string into every database.
Each adapter receives the same *research intent* but translates it into that
database's own syntax, field names and paging model, and returns a normalized
envelope. Every envelope records the exact request URL, HTTP status, attempt
count and a raw-response reference so the merge layer can be audited.

Sources are addressed by capability, not by hard-coded availability:
  openalex   -- /works, boolean+phrase search, rich identifiers, cursor paging
  crossref   -- /works, bibliographic query, no abstract for most records
  europepmc  -- REST search, has PMID/MeSH/abstract, MEDLINE subset via SRC:MED
  pubmed     -- NCBI E-utilities esearch+efetch, PMID-native, strict rate limit

Nothing here invents data: if a source fails, the envelope says so and the
downstream report lists it as a coverage gap.
"""

from __future__ import annotations

import json
import os
import socket
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional

USER_AGENT = "multi-db-literature-search/1.0 (skill; contact: skill-operator@example.org)"
DEFAULT_TIMEOUT = 20.0
MAX_ATTEMPTS = 2


@dataclass
class SourceEnvelope:
    """Normalized per-source result plus everything needed to audit it."""

    source: str
    ok: bool
    status: str  # "ok" | "partial" | "failed" | "skipped"
    query: str
    request_url: str
    http_status: Optional[int] = None
    attempts: int = 0
    records: List[Dict[str, Any]] = field(default_factory=list)
    hit_count: Optional[int] = None
    error: Optional[str] = None
    notes: List[str] = field(default_factory=list)

    def to_audit(self) -> Dict[str, Any]:
        return {
            "source": self.source,
            "status": self.status,
            "ok": self.ok,
            "query": self.query,
            "request_url": self.request_url,
            "http_status": self.http_status,
            "attempts": self.attempts,
            "returned": len(self.records),
            "reported_hits": self.hit_count,
            "error": self.error,
            "notes": self.notes,
        }


def _http_get_json(url: str, timeout: float = DEFAULT_TIMEOUT,
                   headers: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    req_headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, headers=req_headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 (fixed https hosts)
        body = resp.read()
        return {"status": resp.status, "json": json.loads(body.decode("utf-8", "replace")),
                "bytes": len(body)}


def _with_retry(url: str, sleep_base: float = 0.8, attempts: int = MAX_ATTEMPTS,
                timeout: float = DEFAULT_TIMEOUT) -> Dict[str, Any]:
    """Bounded retry: honour Retry-After, and never retry an exhausted budget."""
    last: Dict[str, Any] = {"status": None, "error": "no attempt"}
    for attempt in range(1, attempts + 1):
        try:
            got = _http_get_json(url, timeout=timeout)
            got["attempts"] = attempt
            return got
        except urllib.error.HTTPError as exc:  # type: ignore[attr-defined]
            detail = ""
            try:
                detail = exc.read().decode("utf-8", "replace")[:400]
            except Exception:  # noqa: BLE001
                pass
            last = {"status": exc.code, "error": f"HTTP {exc.code}: {detail}", "attempts": attempt}
            # An exhausted shared daily budget does not recover on a 1 s retry:
            # fail fast and let the report name the database as a coverage gap.
            if exc.code == 429 and "insufficient budget" in detail.lower():
                break
            retry_after = exc.headers.get("Retry-After") if exc.headers else None
            if attempt < attempts:
                time.sleep(min(float(retry_after or sleep_base * attempt), 5.0))
        except (urllib.error.URLError, socket.timeout, TimeoutError) as exc:  # type: ignore[attr-defined]
            last = {"status": None, "error": f"network: {exc}", "attempts": attempt}
            if attempt < attempts:
                time.sleep(sleep_base * attempt)
        except json.JSONDecodeError as exc:
            last = {"status": None, "error": f"invalid JSON: {exc}", "attempts": attempt}
            break
    return last


# --------------------------------------------------------------------------- #
# Query translation
# --------------------------------------------------------------------------- #

STOPWORDS = {
    "the", "a", "an", "of", "and", "or", "for", "in", "on", "to", "with", "by",
    "from", "as", "at", "is", "are", "be", "this", "that", "these", "those",
    "we", "our", "study", "studies", "review", "using", "based",
}


def key_terms(intent: str, limit: int = 8) -> List[str]:
    """Deterministic term extraction used for the fallback query variants."""
    cleaned = "".join(ch if (ch.isalnum() or ch in "-_ ") else " " for ch in intent.lower())
    terms: List[str] = []
    for token in cleaned.split():
        if len(token) < 3 or token in STOPWORDS:
            continue
        if token not in terms:
            terms.append(token)
    return terms[:limit]


def _phrase(intent: str) -> str:
    return " ".join(intent.split())


def build_query_plan(intent: str, queries: Optional[Iterable[str]] = None) -> List[str]:
    """One canonical natural-language query plus genuinely distinct caller variants.

    Near-duplicate variants are dropped: on the platform budget an extra variant
    costs one request per database and adds no independent evidence, so a variant
    that shares >70% of its content terms with one already in the plan is noise.
    """
    plan = [_phrase(intent)]
    plan_tokens = [set(key_terms(plan[0], limit=30))]
    for extra in queries or []:
        extra = " ".join(str(extra).split())
        if not extra:
            continue
        tokens = set(key_terms(extra, limit=30))
        if any(_jaccard(tokens, seen) > 0.7 for seen in plan_tokens):
            continue
        if extra.lower() in {p.lower() for p in plan}:
            continue
        plan.append(extra)
        plan_tokens.append(tokens)
    return plan[:4]


def _jaccard(a: set, b: set) -> float:
    return len(a & b) / len(a | b) if (a | b) else 0.0


# --------------------------------------------------------------------------- #
# OpenAlex
# --------------------------------------------------------------------------- #

def search_openalex(query: str, per_page: int = 25, mailto: Optional[str] = None,
                    api_key: Optional[str] = None) -> SourceEnvelope:
    params = {
        "search": query,
        "per-page": str(per_page),
        "select": "id,doi,title,display_name,publication_year,publication_date,"
                  "authorships,primary_location,type,ids,referenced_works_count,"
                  "cited_by_count,abstract_inverted_index",
    }
    if mailto:
        params["mailto"] = mailto
    if api_key:
        params["api_key"] = api_key
    url = "https://api.openalex.org/works?" + urllib.parse.urlencode(params)
    got = _with_retry(url)
    env = SourceEnvelope(source="openalex", ok=False, status="failed", query=query,
                         request_url=url, http_status=got.get("status"),
                         attempts=int(got.get("attempts") or 0))
    if "json" not in got:
        env.error = got.get("error", "unknown failure")
        return env
    payload = got["json"]
    env.hit_count = payload.get("meta", {}).get("count")
    for work in payload.get("results", []) or []:
        authors = []
        for authorship in work.get("authorships", []) or []:
            name = (authorship.get("author") or {}).get("display_name")
            if name:
                authors.append(name)
        loc = work.get("primary_location") or {}
        src = (loc.get("source") or {}) if isinstance(loc, dict) else {}
        ids = work.get("ids") or {}
        env.records.append({
            "source": "openalex",
            "source_id": work.get("id"),
            "doi": work.get("doi") or ids.get("doi"),
            "pmid": ids.get("pmid"),
            "title": work.get("title") or work.get("display_name"),
            "authors": authors,
            "journal": src.get("display_name"),
            "year": work.get("publication_year"),
            "date": work.get("publication_date"),
            "type": work.get("type"),
            "volume": (loc.get("biblio") or {}).get("volume") if isinstance(loc, dict) else None,
            "issue": (loc.get("biblio") or {}).get("issue") if isinstance(loc, dict) else None,
            "pages": _join_pages((loc.get("biblio") or {}) if isinstance(loc, dict) else {}),
            "abstract": _invert_abstract(work.get("abstract_inverted_index")),
            "cited_by": work.get("cited_by_count"),
            "raw_ref": f"openalex:works/{str(work.get('id', '')).rsplit('/', 1)[-1]}",
        })
    env.status = "ok" if env.records else "partial"
    env.ok = True
    if not env.records:
        env.notes.append("query returned zero records; treated as an empty result, not an error")
    return env


def _join_pages(biblio: Dict[str, Any]) -> Optional[str]:
    first, last = biblio.get("first_page"), biblio.get("last_page")
    if first and last:
        return f"{first}-{last}"
    return first or last or None


def _invert_abstract(index: Optional[Dict[str, List[int]]]) -> Optional[str]:
    """OpenAlex ships abstracts as an inverted index; rebuild the text."""
    if not index:
        return None
    slots: List[tuple] = []
    for word, positions in index.items():
        for pos in positions or []:
            slots.append((pos, word))
    if not slots:
        return None
    slots.sort(key=lambda pair: pair[0])
    return " ".join(word for _, word in slots)


# --------------------------------------------------------------------------- #
# Crossref
# --------------------------------------------------------------------------- #

def search_crossref(query: str, rows: int = 25, mailto: Optional[str] = None) -> SourceEnvelope:
    params = {
        "query.bibliographic": query,
        "rows": str(rows),
        "select": "DOI,title,author,issued,container-title,type,volume,issue,page,"
                  "abstract,is-referenced-by-count,ISSN,published-print,published-online,subject",
    }
    if mailto:
        params["mailto"] = mailto
    url = "https://api.crossref.org/works?" + urllib.parse.urlencode(params)
    got = _with_retry(url)
    env = SourceEnvelope(source="crossref", ok=False, status="failed", query=query,
                         request_url=url, http_status=got.get("status"),
                         attempts=int(got.get("attempts") or 0))
    if "json" not in got:
        env.error = got.get("error", "unknown failure")
        return env
    message = (got["json"].get("message") or {})
    env.hit_count = message.get("total-results")
    for item in message.get("items", []) or []:
        authors = []
        for author in item.get("author", []) or []:
            name = " ".join(p for p in [author.get("given"), author.get("family")] if p)
            if name:
                authors.append(name.strip())
        issued = item.get("issued", {}).get("date-parts", [[None]])[0]
        year = issued[0] if issued else None
        titles = item.get("title") or []
        env.records.append({
            "source": "crossref",
            "source_id": item.get("DOI"),
            "doi": item.get("DOI"),
            "pmid": None,
            "title": titles[0] if titles else None,
            "authors": authors,
            "journal": (item.get("container-title") or [None])[0],
            "year": year,
            "date": "-".join(str(p).zfill(2) for p in issued) if issued and issued[0] else None,
            "type": item.get("type"),
            "volume": item.get("volume"),
            "issue": item.get("issue"),
            "pages": item.get("page"),
            "abstract": _strip_jats(item.get("abstract")),
            "cited_by": item.get("is-referenced-by-count"),
            "raw_ref": f"crossref:works/{item.get('DOI')}",
        })
    env.status = "ok" if env.records else "partial"
    env.ok = True
    if not env.records:
        env.notes.append("query returned zero records; treated as an empty result, not an error")
    return env


def _strip_jats(text: Optional[str]) -> Optional[str]:
    if not text:
        return None
    import re
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", text)).strip() or None


# --------------------------------------------------------------------------- #
# Europe PMC
# --------------------------------------------------------------------------- #

def search_europepmc(query: str, page_size: int = 25,
                     broad_fallback: bool = True) -> SourceEnvelope:
    # Measured on the live REST service (2026-11-20): Europe PMC latency scales
    # with result-set breadth. Free-text relevance over the topic returned in
    # ~14 s with 4553 hits, a selective TITLE_ABS phrase-AND in ~6 s with 905,
    # while a 6-way field OR or an over-literal quoted phrase was 30-55 s. We
    # take recall first (free text) under a bounded timeout, and fall back to
    # the selective phrase-AND only when free text yields nothing or times out.
    params = {
        "query": query,
        "format": "json",
        "pageSize": str(page_size),
        "resultType": "core",
    }
    url = "https://www.ebi.ac.uk/europepmc/webservices/rest/search?" + urllib.parse.urlencode(params)
    got = _with_retry(url, attempts=1, timeout=65.0)
    env = SourceEnvelope(source="europepmc", ok=False, status="failed", query=query,
                         request_url=url, http_status=got.get("status"),
                         attempts=int(got.get("attempts") or 0))
    env.notes.append(f"query mode: free-text relevance (recall-first); pageSize={page_size}")
    if "json" in got:
        env = _consume_europepmc(env, got["json"])
        if env.records:
            return env
    else:
        env.error = got.get("error", "unknown failure")

    if not broad_fallback:
        return env
    return _europepmc_selective_fallback(query, page_size, env)


def _europepmc_selective_fallback(query: str, page_size: int,
                                  previous: SourceEnvelope) -> SourceEnvelope:
    """Selective TITLE_ABS phrase-AND; short timeout, no retry."""
    narrow = _epmc_syntax(query)
    params = {"query": narrow, "format": "json", "pageSize": str(page_size),
              "resultType": "core"}
    url = ("https://www.ebi.ac.uk/europepmc/webservices/rest/search?"
           + urllib.parse.urlencode(params))
    try:
        got = _http_get_json(url, timeout=25.0)
    except Exception:  # noqa: BLE001 - the earlier failure is already recorded
        return previous
    env = SourceEnvelope(source="europepmc", ok=False, status="failed", query=narrow,
                         request_url=url, http_status=got.get("status"),
                         attempts=previous.attempts + 1)
    env.error = previous.error
    env.notes.append("free-text query returned nothing; used selective TITLE_ABS phrase-AND fallback")
    return _consume_europepmc(env, got["json"])


def _consume_europepmc(env: SourceEnvelope, payload: Dict[str, Any]) -> SourceEnvelope:
    env.hit_count = payload.get("hitCount")
    for item in (payload.get("resultList") or {}).get("result", []) or []:
        journal_info = item.get("journalInfo") or {}
        journal = (journal_info.get("journal") or {}).get("title") \
            or (journal_info.get("journal") or {}).get("medlineAbbreviation")
        authors = []
        for author in (item.get("authorList") or {}).get("author", []) or []:
            name = author.get("fullName") or " ".join(
                p for p in [author.get("firstName"), author.get("lastName")] if p)
            if name:
                authors.append(name.strip())
        env.records.append({
            "source": "europepmc",
            "source_id": item.get("id"),
            "doi": item.get("doi"),
            "pmid": item.get("pmid"),
            "pmcid": item.get("pmcid"),
            "title": item.get("title"),
            "authors": authors,
            "journal": journal,
            "year": item.get("pubYear"),
            "date": item.get("firstPublicationDate"),
            "type": _epmc_type(item),
            "volume": journal_info.get("volume"),
            "issue": journal_info.get("issue"),
            "pages": item.get("pageInfo"),
            "abstract": item.get("abstractText"),
            "cited_by": item.get("citedByCount"),
            "mesh": [m.get("descriptorName") for m in
                     (item.get("meshHeadingList") or {}).get("meshHeading", []) or []
                     if m.get("descriptorName")],
            "is_open_access": item.get("isOpenAccess"),
            "in_pubmed": item.get("source") == "MED",
            "raw_ref": f"europepmc:{item.get('source')}/{item.get('id')}",
        })
    env.status = "ok" if env.records else "partial"
    env.ok = True
    if not env.records:
        env.notes.append("query returned zero records; treated as an empty result, not an error")
    env.notes.append("Europe PMC indexes MEDLINE/PubMed (source=MED); in_pubmed marks those records")
    return env


def _epmc_type(item: Dict[str, Any]) -> Optional[str]:
    types = (item.get("pubTypeList") or {}).get("pubType") or []
    if types:
        return str(types[0]).lower().replace(" ", "_")
    return item.get("source")


def _epmc_syntax(query: str) -> str:
    """Phrase-scoped AND over the most specific content terms.

    Empirically the latency of Europe PMC scales with the size of the result set:
    a broad OR/implicit query over a long topic costs 30-55 s, while a 2-3
    TITLE_ABS phrase AND returns in 2-4 s. Longer terms are usually the
    domain-specific ones, so they act as a cheap specificity heuristic.
    """
    terms = sorted(key_terms(query, limit=10), key=len, reverse=True)[:3]
    if not terms:
        return f'"{query}"'
    if len(terms) == 1:
        return f'TITLE_ABS:"{terms[0]}"'
    return " AND ".join(f'TITLE_ABS:"{term}"' for term in terms)


# --------------------------------------------------------------------------- #
# PubMed (NCBI E-utilities) — optional fourth adapter
# --------------------------------------------------------------------------- #

def search_pubmed(query: str, retmax: int = 25, api_key: Optional[str] = None) -> SourceEnvelope:
    terms = key_terms(query, limit=8)
    term_expr = " AND ".join(terms) if terms else query
    esearch_params = {"db": "pubmed", "term": term_expr, "retmode": "json", "retmax": str(retmax)}
    if api_key:
        esearch_params["api_key"] = api_key
    esearch_url = ("https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi?"
                   + urllib.parse.urlencode(esearch_params))
    got = _with_retry(esearch_url)
    env = SourceEnvelope(source="pubmed", ok=False, status="failed", query=term_expr,
                         request_url=esearch_url, http_status=got.get("status"),
                         attempts=int(got.get("attempts") or 0))
    if "json" not in got:
        env.error = got.get("error", "unknown failure")
        return env
    result = got["json"].get("esearchresult") or {}
    pmids = result.get("idlist") or []
    env.hit_count = int(result.get("count") or 0)
    if not pmids:
        env.status = "partial"
        env.ok = True
        env.notes.append("esearch returned no PMIDs")
        return env

    efetch_params = {"db": "pubmed", "id": ",".join(pmids), "retmode": "xml"}
    if api_key:
        efetch_params["api_key"] = api_key
    efetch_url = ("https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi?"
                  + urllib.parse.urlencode(efetch_params))
    # efetch returns XML, so it needs a raw-body fetch (the JSON helper would reject it).
    xml_bytes = b""
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            req = urllib.request.Request(efetch_url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=DEFAULT_TIMEOUT) as resp:  # noqa: S310
                xml_bytes = resp.read()
                env.http_status = resp.status
                env.attempts += 1
            break
        except Exception as exc:  # noqa: BLE001
            env.error = f"efetch failed (attempt {attempt}): {exc}"
            env.attempts += 1
            if attempt < MAX_ATTEMPTS:
                time.sleep(0.8 * attempt)
    if not xml_bytes:
        return env
    env.records = _parse_pubmed_xml(xml_bytes, pmids)
    env.status = "ok" if env.records else "partial"
    env.ok = True
    return env


def _parse_pubmed_xml(xml_bytes: bytes, pmids: List[str]) -> List[Dict[str, Any]]:
    import xml.etree.ElementTree as ET
    records: List[Dict[str, Any]] = []
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError:
        return records
    for article in root.findall(".//PubmedArticle"):
        pmid = article.findtext(".//PMID")
        art = article.find(".//Article")
        if art is None:
            continue
        title = "".join(art.find("ArticleTitle").itertext()) if art.find("ArticleTitle") is not None else None
        journal = art.findtext(".//Journal/Title")
        year = art.findtext(".//JournalIssue/PubDate/Year") or art.findtext(".//JournalIssue/PubDate/MedlineDate")
        authors = []
        for author in art.findall(".//AuthorList/Author"):
            name = " ".join(p for p in [author.findtext("ForeName"), author.findtext("LastName")] if p)
            if name:
                authors.append(name.strip())
        doi = None
        for aid in article.findall(".//ArticleId"):
            if (aid.get("IdType") or "").lower() == "doi":
                doi = (aid.text or "").strip() or None
        abstract = " ".join("".join(node.itertext()) for node in art.findall(".//AbstractText")) or None
        records.append({
            "source": "pubmed",
            "source_id": pmid,
            "doi": doi,
            "pmid": pmid,
            "title": title,
            "authors": authors,
            "journal": journal,
            "year": year,
            "date": None,
            "type": "journal_article",
            "volume": art.findtext(".//JournalIssue/Volume"),
            "issue": art.findtext(".//JournalIssue/Issue"),
            "pages": art.findtext(".//Pagination/MedlinePgn"),
            "abstract": abstract,
            "cited_by": None,
            "raw_ref": f"pubmed:{pmid}",
        })
    return records


ADAPTERS = {
    "openalex": search_openalex,
    "crossref": search_crossref,
    "europepmc": search_europepmc,
    "pubmed": search_pubmed,
}

DEFAULT_SOURCES = ["openalex", "crossref", "europepmc"]


# --------------------------------------------------------------------------- #
# Identifier cross-linking (entity resolution across databases)
# --------------------------------------------------------------------------- #

def fetch_crossref_by_doi(doi: str, mailto: Optional[str] = None) -> Optional[SourceEnvelope]:
    """Resolve one DOI in Crossref.

    This is the cross-link step that makes identifier-based dedup fire even when
    two databases' *relevance* rankings share no records: a DOI that Europe PMC
    reported is resolved in Crossref and then merged on the shared DOI.
    """
    url = "https://api.crossref.org/works/" + urllib.parse.quote(doi, safe="")
    if mailto:
        url += "?" + urllib.parse.urlencode({"mailto": mailto})
    env = SourceEnvelope(source="crossref", ok=False, status="failed", query=f"doi:{doi}",
                         request_url=url)
    got = _with_retry(url, attempts=1, timeout=15.0)
    env.http_status = got.get("status")
    env.attempts = int(got.get("attempts") or 0)
    if "json" not in got:
        env.error = got.get("error", "unknown failure")
        return env
    item = (got["json"].get("message") or {})
    authors = []
    for author in item.get("author", []) or []:
        name = " ".join(p for p in [author.get("given"), author.get("family")] if p)
        if name:
            authors.append(name.strip())
    issued = ((item.get("issued") or {}).get("date-parts") or [[None]])[0]
    titles = item.get("title") or []
    env.records.append({
        "source": "crossref",
        "source_id": item.get("DOI"),
        "doi": item.get("DOI"),
        "pmid": None,
        "title": titles[0] if titles else None,
        "authors": authors,
        "journal": (item.get("container-title") or [None])[0],
        "year": issued[0] if issued else None,
        "date": "-".join(str(p).zfill(2) for p in issued) if issued and issued[0] else None,
        "type": item.get("type"),
        "volume": item.get("volume"),
        "issue": item.get("issue"),
        "pages": item.get("page"),
        "abstract": _strip_jats(item.get("abstract")),
        "cited_by": item.get("is-referenced-by-count"),
        "raw_ref": f"crossref:works/{item.get('DOI')} (cross-linked from DOI)",
    })
    env.status = "ok"
    env.ok = True
    env.notes.append("identifier cross-link: resolved from a DOI reported by another database")
    return env
